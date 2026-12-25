# Quick snapshot of what's going on, given to Claude with each request.
$ErrorActionPreference = "SilentlyContinue"
Add-Type -AssemblyName System.Windows.Forms
$screens = [System.Windows.Forms.Screen]::AllScreens
Write-Output ("Screens active: {0} ({1})" -f $screens.Count, (($screens | ForEach-Object { "$($_.Bounds.Width)x$($_.Bounds.Height)$(if ($_.Primary) {' main'})" }) -join ', '))
try {
    Import-Module AudioDeviceCmdlets
    $d = Get-AudioDevice -Playback
    Write-Output "Default sound output: $($d.Name)"
} catch {}
$v = & "$PSScriptRoot\volume.ps1" -Get
Write-Output "System volume: $v"
$media = & "$PSScriptRoot\media_control.ps1" -Action status
Write-Output "Media sessions: $(($media | Where-Object { $_ }) -join '; ')"
$apps = & "$PSScriptRoot\app_volume.ps1" -List
Write-Output "Apps making sound (app: volume on device): $(($apps | Where-Object { $_ }) -join '; ')"
$st = Get-Process | Where-Object { $_.MainWindowHandle -ne 0 -and $_.ProcessName -like "*stremio*" } | Select-Object -First 1
if ($st) { Write-Output "Stremio window title: $($st.MainWindowTitle)" }
