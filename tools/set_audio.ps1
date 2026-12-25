# Switch the default playback device. -Name is a partial device name, e.g. "TV" or "Speakers".
# Run with -List to see device names.
param([string]$Name, [switch]$List)
try { Import-Module AudioDeviceCmdlets -ErrorAction Stop } catch { Write-Output "The AudioDeviceCmdlets module is missing (run setup.ps1)."; exit 1 }
$devices = @()
try { $devices = Get-AudioDevice -List | Where-Object { $_.Type -eq "Playback" } } catch {}
if ($List -or -not $Name) {
    $devices | ForEach-Object { Write-Output "$($_.Name)$(if ($_.Default) {' (current)'})" }
    exit 0
}
$match = $devices | Where-Object { $_.Name -like "*$Name*" } | Select-Object -First 1
if (-not $match) {
    . "$PSScriptRoot\audio_devices.ps1"   # AudioDeviceCmdlets can miss devices: ask Windows directly
    $match = Find-JarvisPlaybackDevice $Name
}
if (-not $match) {
    . "$PSScriptRoot\audio_devices.ps1"
    $names = (Get-JarvisPlaybackDevices | ForEach-Object { $_.Name }) -join "; "
    Write-Output "No playback device matches '$Name'. Outputs right now: $names"; exit 3
}
Set-AudioDevice -ID $match.ID | Out-Null
Write-Output "Audio output set to $($match.Name)."
