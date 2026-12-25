# Prints the programs keeping the graphics card busy: "pid|name|percent" per line, busiest first.
# Uses the 3D engine counters (what games render with). Programs in -Ignore are skipped.
param([string]$Ignore = "", [double]$Min = 5)
$skip = @{}
foreach ($n in ($Ignore -split ",")) { if ($n.Trim()) { $skip[$n.Trim().ToLower() -replace '\.exe$',''] = 1 } }
try {
    $samples = (Get-Counter '\GPU Engine(*engtype_3D)\Utilization Percentage' -ErrorAction SilentlyContinue).CounterSamples
} catch { exit 0 }
if ($Min -le 0) { "samples|$(@($samples).Count)|0" }
$byPid = @{}
foreach ($s in $samples) {
    if ($s.InstanceName -match 'pid_(\d+)_') {
        $p = [int]$Matches[1]
        $byPid[$p] = [double]$byPid[$p] + [double]$s.CookedValue
    }
}
$inv = [System.Globalization.CultureInfo]::InvariantCulture
$byPid.GetEnumerator() | Where-Object { $_.Value -ge $Min } | Sort-Object Value -Descending | ForEach-Object {
    $proc = Get-Process -Id $_.Key -ErrorAction SilentlyContinue
    if ($proc -and -not $skip.ContainsKey($proc.ProcessName.ToLower())) {
        [string]::Format($inv, "{0}|{1}|{2:F0}", $_.Key, $proc.ProcessName, $_.Value)
    }
}
