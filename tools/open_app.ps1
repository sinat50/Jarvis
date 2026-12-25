# Open any app by (partial) name. If it's already running, bring its window to the front.
# Looks in: running windows, Start menu + desktop shortcuts, Store apps, Steam games.
# -CheckOnly: just say if it exists.  -Strict: no loose guesses (for "play X", which may be a song:
# "play thunderstruck" must not open Thunderbird)
param([Parameter(Mandatory=$true)][string]$Name, [switch]$CheckOnly, [switch]$Strict)

Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
public static class JarvisWin {
    [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr h);
    [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr h, int cmd);
    [DllImport("user32.dll")] public static extern bool IsIconic(IntPtr h);
    [DllImport("user32.dll")] public static extern void keybd_event(byte vk, byte scan, uint flags, UIntPtr extra);
    public static void Focus(IntPtr h) {
        if (IsIconic(h)) ShowWindow(h, 9); else ShowWindow(h, 5);  // restore / show
        keybd_event(0x12, 0, 0, UIntPtr.Zero);       // tap Alt so Windows allows the focus change
        keybd_event(0x12, 0, 2, UIntPtr.Zero);
        SetForegroundWindow(h);
    }
}
"@ -ErrorAction SilentlyContinue

. "$PSScriptRoot\match.ps1"
function Score([string]$candidate) {
    $s = Get-MatchScore $Name $candidate
    if ($Strict -and $s -lt 2) { return 0 }
    return $s
}

# 1. Already running? Bring it to the front.
# (window titles only on an exact match: a browser tab about Skyrim isn't Skyrim)
$running = Get-Process | Where-Object { $_.MainWindowHandle -ne 0 } | ForEach-Object {
    $s = Score $_.ProcessName
    if ($s -lt 2 -and (Get-MatchScore $Name $_.MainWindowTitle) -eq 3) { $s = 3 }
    if ($s -ge 2) { [pscustomobject]@{ P = $_; S = $s } }
} | Sort-Object S -Descending | Select-Object -First 1
if ($running -and $CheckOnly) { Write-Output "FOUND running"; exit 0 }
if ($running) {
    [JarvisWin]::Focus($running.P.MainWindowHandle)
    Write-Output "Switched to $($running.P.ProcessName)."
    exit 0
}

# 1a. Stremio: start it with Jarvis's player connection on
if ((Get-MatchScore $Name "stremio") -gt 0 -or (Get-MatchScore "stremio" $Name) -gt 1) {
    if ($CheckOnly) { Write-Output "FOUND stremio"; exit 0 }
    & "$PSScriptRoot\stremio_debug_start.ps1" -Ensure | Out-Null   # (re)connects it if needed
    Start-Sleep -Milliseconds 300
    $s = Get-Process -Name "stremio-shell-ng", "stremio" -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowHandle -ne 0 } | Select-Object -First 1
    if ($s) { [JarvisWin]::Focus($s.MainWindowHandle) }
    Write-Output "Opening Stremio."
    exit 0
}

# 1b. Your own overrides (app_overrides.json), e.g. Skyrim -> skse64_loader.exe
$ovPath = Join-Path (Split-Path $PSScriptRoot -Parent) "app_overrides.json"
if (Test-Path $ovPath) {
    $ov = Get-Content $ovPath -Raw | ConvertFrom-Json
    $qn = ($Name.ToLower() -replace '[^a-z0-9]', '')
    foreach ($prop in $ov.PSObject.Properties) {
        if ($prop.Name.StartsWith("_")) { continue }
        $kn = ($prop.Name.ToLower() -replace '[^a-z0-9]', '')
        if ($kn -and $qn.Length -ge 3 -and ($qn.Contains($kn) -or $kn.Contains($qn)) -and (Test-Path $prop.Value)) {
            if ($CheckOnly) { Write-Output "FOUND override"; exit 0 }
            Start-Process -FilePath $prop.Value -WorkingDirectory (Split-Path $prop.Value -Parent)
            Write-Output "Launching $($prop.Name) via $(Split-Path $prop.Value -Leaf)."
            exit 0
        }
    }
}

# 2. Start menu and desktop shortcuts.
$dirs = @(
    "$env:ProgramData\Microsoft\Windows\Start Menu\Programs",
    "$env:APPDATA\Microsoft\Windows\Start Menu\Programs",
    [Environment]::GetFolderPath("Desktop"),
    "$env:PUBLIC\Desktop"
)
$shortcut = Get-ChildItem -Path $dirs -Include *.lnk,*.url -Recurse -ErrorAction SilentlyContinue |
    Where-Object { $_.BaseName -notmatch 'uninstall|readme|help|website|documentation' } |
    ForEach-Object { $s = Score $_.BaseName; if ($s -gt 0) { [pscustomobject]@{ F = $_; S = $s } } } |
    Sort-Object S, { -$_.F.BaseName.Length } -Descending | Select-Object -First 1
if ($shortcut -and $CheckOnly) { Write-Output "FOUND shortcut"; exit 0 }
if ($shortcut) {
    Start-Process -FilePath $shortcut.F.FullName
    Write-Output "Opening $($shortcut.F.BaseName)."
    exit 0
}

# 3. Store / built-in apps.
$app = Get-StartApps | ForEach-Object { $s = Score $_.Name; if ($s -gt 0) { [pscustomobject]@{ A = $_; S = $s } } } |
    Sort-Object S -Descending | Select-Object -First 1
if ($app -and $CheckOnly) { Write-Output "FOUND store app"; exit 0 }
if ($app) {
    Start-Process "explorer.exe" "shell:AppsFolder\$($app.A.AppID)"
    Write-Output "Opening $($app.A.Name)."
    exit 0
}

# 4. Steam games.
if ($CheckOnly) { & "$PSScriptRoot\launch_game.ps1" -Name $Name -CheckOnly } else { & "$PSScriptRoot\launch_game.ps1" -Name $Name }
exit $LASTEXITCODE
