# Point the user's Stremio shortcuts (desktop, Start menu, taskbar) at StremioJarvis.exe, so
# Stremio always starts with Jarvis's player connection. Originals are backed up first.
# -Undo puts the backed-up originals back.
param([switch]$Undo)
$root = Split-Path $PSScriptRoot -Parent
$launcher = Join-Path $root "StremioJarvis.exe"
$backup = Join-Path $root "cache\shortcut_backup"
New-Item -ItemType Directory -Force -Path $backup | Out-Null
$sh = New-Object -ComObject WScript.Shell
$folders = @(
    [Environment]::GetFolderPath("Desktop"),
    [Environment]::GetFolderPath("CommonDesktopDirectory"),
    [Environment]::GetFolderPath("Programs"),
    [Environment]::GetFolderPath("CommonPrograms"),
    "$env:APPDATA\Microsoft\Internet Explorer\Quick Launch\User Pinned\TaskBar",
    "$env:APPDATA\Microsoft\Internet Explorer\Quick Launch"
) | Where-Object { $_ -and (Test-Path $_) } | Select-Object -Unique

if ($Undo) {
    Get-ChildItem $backup -Filter *.lnk | ForEach-Object {
        $orig = Get-Content ($_.FullName + ".path") -ErrorAction SilentlyContinue
        if ($orig) { try { Copy-Item $_.FullName $orig -Force; Write-Output "restored $orig" } catch { Write-Output "couldn't restore $orig" } }
    }
    exit 0
}

foreach ($f in $folders) {
    Get-ChildItem -Path $f -Filter *.lnk -Recurse -ErrorAction SilentlyContinue | ForEach-Object {
        $lnk = $sh.CreateShortcut($_.FullName)
        $t = $lnk.TargetPath
        if (-not $t -or $t -like "*StremioJarvis.exe") { return }
        if ($t -notlike "*\stremio-shell-ng.exe") { return }
        $name = ($_.FullName -replace '[\\/:]', '_')
        $bk = Join-Path $backup $name
        if (-not (Test-Path $bk)) {
            Copy-Item $_.FullName $bk
            Set-Content -Path ($bk + ".path") -Value $_.FullName
        }
        try {
            if (-not $lnk.IconLocation -or $lnk.IconLocation -like ",*") { $lnk.IconLocation = "$t,0" }
            $lnk.TargetPath = $launcher
            $lnk.WorkingDirectory = $root
            $lnk.Save()
            Write-Output "updated $($_.FullName)"
        } catch {
            Write-Output "skipped (needs admin) $($_.FullName)"
        }
    }
}
