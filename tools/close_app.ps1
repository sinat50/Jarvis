# Close an app by (partial) name, politely (like clicking the X).
# Only the single best-matching app is closed; window titles count only on an exact match,
# so "close spotify" never closes a browser tab about Spotify. Windows' own shell and Jarvis
# are never closed.
param([Parameter(Mandatory=$true)][string]$Name)
. "$PSScriptRoot\match.ps1"
$never = @("explorer", "dwm", "pythonw", "python", "jarvis", "shellexperiencehost", "startmenuexperiencehost",
           "searchhost", "textinputhost", "lockapp", "winlogon", "csrss", "systemsettings")
$cands = Get-Process | Where-Object { $_.MainWindowHandle -ne 0 -and $never -notcontains $_.ProcessName.ToLower() } | ForEach-Object {
    $s = Get-MatchScore $Name $_.ProcessName
    if ((Get-MatchScore $Name $_.MainWindowTitle) -eq 3) { $s = [Math]::Max($s, 3) }
    if ($s -gt 0) { [pscustomobject]@{ P = $_; S = $s } }
}
if (-not $cands) { Write-Output "Nothing called '$Name' is open."; exit 1 }
$best = ($cands | Measure-Object S -Maximum).Maximum
$top = @($cands | Where-Object { $_.S -eq $best })
$names = @($top | ForEach-Object { $_.P.ProcessName } | Select-Object -Unique)
if ($names.Count -gt 1) { Write-Output "Which one: $($names -join ', ')?"; exit 1 }
foreach ($c in $top) { [void]$c.P.CloseMainWindow() }
Write-Output "Closed $($names[0])."
