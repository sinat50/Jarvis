# Jarvis setup. Right-click > "Run with PowerShell", or run:
#   powershell -ExecutionPolicy Bypass -File .\setup.ps1
# Safe to run again: it skips what's already done and keeps your config.json.
$ErrorActionPreference = "Stop"
[Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $here
Start-Transcript -Path "$here\setup.log" -Force | Out-Null
trap {
    Write-Host "`nSETUP FAILED: $_" -ForegroundColor Red
    Stop-Transcript | Out-Null
    Read-Host "Press Enter to close"
    exit 1
}

function Refresh-Path {
    $env:Path = [Environment]::GetEnvironmentVariable("Path","Machine") + ";" +
                [Environment]::GetEnvironmentVariable("Path","User") + ";" +
                "$env:USERPROFILE\.local\bin"
}
function Step($msg) { Write-Host "`n==> $msg" -ForegroundColor Cyan }
function Write-Utf8($path, $text) { [IO.File]::WriteAllText($path, $text, (New-Object System.Text.UTF8Encoding($false))) }   # no BOM
function Download($url, $dest, $sha256) {
    if ((Test-Path $dest) -and (Get-FileHash $dest -Algorithm SHA256).Hash -eq $sha256.ToUpper()) {
        Write-Host "  already have $(Split-Path $dest -Leaf)"; return
    }
    Write-Host "  downloading $(Split-Path $dest -Leaf)..."
    Invoke-WebRequest -UseBasicParsing -Uri $url -OutFile "$dest.part"
    if ((Get-FileHash "$dest.part" -Algorithm SHA256).Hash -ne $sha256.ToUpper()) {
        throw "$(Split-Path $dest -Leaf) didn't match its expected checksum, so it wasn't used. Try again later."
    }
    Move-Item "$dest.part" $dest -Force
}

# ---------------------------------------------------------------------------
Step "Checking Python 3.12"
function Find-Python {
    foreach ($c in @("$env:LOCALAPPDATA\Programs\Python\Python312\python.exe", "$env:ProgramFiles\Python312\python.exe")) {
        if (Test-Path $c) { return $c }
    }
    if (Get-Command py -ErrorAction SilentlyContinue) {
        try {
            $p = (& py -3.12 -c "import sys; print(sys.executable)" 2>$null)
            if ($LASTEXITCODE -eq 0 -and $p) { return "$p".Trim() }
        } catch {}
    }
    return $null
}
$py = Find-Python
if (-not $py) {
    Write-Host "Installing Python 3.12..."
    winget install -e --id Python.Python.3.12 --scope user --accept-source-agreements --accept-package-agreements
    Refresh-Path
    $py = Find-Python
}
if (-not $py) { throw "Python 3.12 could not be found or installed." }
Write-Host "Using $py"

Step "Checking Git (Claude Code on Windows needs Git Bash)"
if (-not (Get-Command git -ErrorAction SilentlyContinue)) {
    winget install -e --id Git.Git --accept-source-agreements --accept-package-agreements
    Refresh-Path
}

Step "Checking Claude Code"
Refresh-Path
if (-not (Get-Command claude -ErrorAction SilentlyContinue)) {
    Invoke-RestMethod https://claude.ai/install.ps1 | Invoke-Expression
    Refresh-Path
}

# ---------------------------------------------------------------------------
Step "Creating the Python environment and installing packages (a few minutes)"
if (-not (Test-Path "$here\.venv\Scripts\python.exe")) { & $py -m venv "$here\.venv" }
$vpy = "$here\.venv\Scripts\python.exe"
if (-not (Test-Path $vpy)) { throw "Could not create the Python environment." }
& $vpy -m pip install --upgrade pip
& $vpy -m pip install -r "$here\requirements.txt"
if ($LASTEXITCODE -ne 0) { throw "Installing Python packages failed (see above)." }

$nvidia = Get-CimInstance Win32_VideoController | Where-Object { $_.Name -like "*NVIDIA*" }
if ($nvidia) {
    Step "NVIDIA graphics card found: installing GPU support (about 1.5 GB)"
    & $vpy -m pip uninstall -y onnxruntime
    & $vpy -m pip install "onnxruntime-gpu[cuda,cudnn]==1.32.0" "nvidia-cublas-cu12==12.9.2.10" "nvidia-cudnn-cu12==9.29.0.40"
    if ($LASTEXITCODE -ne 0) {
        Write-Host "GPU packages failed; using the processor instead." -ForegroundColor Yellow
        & $vpy -m pip install onnxruntime
    }
} else {
    Write-Host "No NVIDIA card found: Jarvis will run on the processor (a bit slower to understand you)."
}

# ---------------------------------------------------------------------------
Step "Downloading models"
New-Item -ItemType Directory -Force -Path "$here\models" | Out-Null
& $vpy -c "import openwakeword.utils as u; u.download_models()"
Download "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/kokoro-v1.0.onnx" "$here\models\kokoro-v1.0.onnx" "7d5df8ecf7d4b1878015a32686053fd0eebe2bc377234608764cc0ef3636a6c5"
Download "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/voices-v1.0.bin" "$here\models\voices-v1.0.bin" "bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d"
Download "https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-recongition-models/wespeaker_en_voxceleb_resnet34.onnx" "$here\models\speaker_id.onnx" "6928c40c3b5c695352998c261cb6f2250c4e52a991e324c0f63c2e10fe7c31f8"
& $vpy -c "from faster_whisper import download_model; download_model('small.en'); print('speech model ready')"

Step "Installing the audio switching module"
if (-not (Get-Module -ListAvailable AudioDeviceCmdlets)) {
    Install-PackageProvider -Name NuGet -MinimumVersion 2.8.5.201 -Scope CurrentUser -Force | Out-Null
    Install-Module -Name AudioDeviceCmdlets -Scope CurrentUser -Force
}

# ---------------------------------------------------------------------------
Step "Safety guard for Claude (never delete or overwrite anything)"
New-Item -ItemType Directory -Force -Path "$here\.claude" | Out-Null
$fwd = $here -replace '\\', '/'
Write-Utf8 "$here\.claude\settings.json" ((Get-Content "$here\settings.template.json" -Raw).Replace("{{JARVIS}}", $fwd))
Write-Host "  wrote .claude\settings.json"

# ---------------------------------------------------------------------------
Step "Your setup (config.json)"
$cfgPath = "$here\config.json"
if (Test-Path $cfgPath) {
    Write-Host "  config.json already exists; keeping it. Edit it any time."
} else {
    $cfg = Get-Content "$here\config.example.json" -Raw | ConvertFrom-Json
    Write-Host "`nYour sound outputs right now:" -ForegroundColor Yellow
    powershell -NoProfile -ExecutionPolicy Bypass -File "$here\tools\set_audio.ps1" -List
    Write-Host "`nType PART of a name from the list above (e.g. 'LG TV'), or just press Enter to skip.`n"
    $cfg.owner.name = Read-Host "Your first name (so Jarvis knows who you are)"
    $cfg.location = Read-Host "Your town and region, for weather (e.g. 'Leeds, UK')"
    $cfg.audio_devices.tv = Read-Host "Your TV's sound output"
    $cfg.audio_devices.desk_speakers = Read-Host "Your desk speakers' sound output"
    $cfg.audio_devices.monitor = Read-Host "Your desk monitor's own speakers"
    $cfg.audio_devices.headphones = Read-Host "Your headphones"
    $cfg.audio_devices.jarvis_voice = Read-Host "Where Jarvis's voice should play (blank = the default output)"
    $cfg.desk_monitor_model = Read-Host "Your desk monitor's model name, if you also use a TV as a screen (e.g. 'VG249')"
    Write-Utf8 $cfgPath ($cfg | ConvertTo-Json -Depth 5)
    Write-Host "  saved config.json"
}

# ---------------------------------------------------------------------------
Step "Shortcuts (Desktop, Start menu, and start with Windows)"
$shell = New-Object -ComObject WScript.Shell
foreach ($dir in @([Environment]::GetFolderPath("Desktop"), [Environment]::GetFolderPath("Programs"), [Environment]::GetFolderPath("Startup"))) {
    $lnk = $shell.CreateShortcut((Join-Path $dir "Jarvis.lnk"))
    if (Test-Path "$here\Jarvis.exe") { $lnk.TargetPath = "$here\Jarvis.exe"; $lnk.Arguments = "" }
    else { $lnk.TargetPath = "$here\.venv\Scripts\pythonw.exe"; $lnk.Arguments = "`"$here\jarvis.py`"" }
    $lnk.WorkingDirectory = $here
    if (Test-Path "$here\jarvis.ico") { $lnk.IconLocation = "$here\jarvis.ico,0" }
    $lnk.Description = "Jarvis voice assistant"
    $lnk.Save()
}

Write-Host "`nAlmost done:" -ForegroundColor Green
Write-Host " 1. Open a terminal, run 'claude' once and sign in with your Claude account, then type /exit."
Write-Host " 2. Optional, Spotify Premium: put your own Spotify app's client ID in spotify_config.json"
Write-Host "    as {""client_id"": ""...""} (see README), then run spotify_login.bat."
Write-Host " 3. Start Jarvis from the Desktop shortcut. Say 'Hey Jarvis, learn my voice' first."
Stop-Transcript | Out-Null
Read-Host "`nPress Enter to close"
