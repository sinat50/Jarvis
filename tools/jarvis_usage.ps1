# How much CPU / GPU / memory is Jarvis using (his own process plus everything he started,
# e.g. the Claude sessions)? -Root <pid of Jarvis>  -Seconds 3
param([Parameter(Mandatory=$true)][int]$Root, [int]$Seconds = 3)
$all = Get-CimInstance Win32_Process -Property ProcessId, ParentProcessId, Name
$ids = New-Object System.Collections.Generic.HashSet[int]; [void]$ids.Add($Root)
do { $added = 0; foreach ($p in $all) { if ($ids.Contains([int]$p.ParentProcessId) -and $ids.Add([int]$p.ProcessId)) { $added++ } } } while ($added)
$names = @{}; foreach ($p in $all) { if ($ids.Contains([int]$p.ProcessId)) { $names[[int]$p.ProcessId] = $p.Name } }

function CpuTimes { $t = @{}; foreach ($id in $ids) { $pr = Get-Process -Id $id -ErrorAction SilentlyContinue; if ($pr) { $t[$id] = $pr.TotalProcessorTime.TotalSeconds } }; $t }
$a = CpuTimes; Start-Sleep -Seconds $Seconds; $b = CpuTimes
$cores = [Environment]::ProcessorCount
$cpuJ = 0.0; $cpuC = 0.0; $memJ = 0; $memC = 0
foreach ($id in $b.Keys) {
    if (-not $a.ContainsKey($id)) { continue }
    $pct = ($b[$id] - $a[$id]) / $Seconds / $cores * 100
    $mem = (Get-Process -Id $id -ErrorAction SilentlyContinue).WorkingSet64
    if ($names[$id] -match 'claude|node') { $cpuC += $pct; $memC += $mem } else { $cpuJ += $pct; $memJ += $mem }
}
$gpu = 0.0; $vram = 0
try {
    $pidPat = ($ids | ForEach-Object { "pid_$($_)_" }) -join '|'
    $u = (Get-Counter '\GPU Engine(*)\Utilization Percentage' -ErrorAction Stop).CounterSamples | Where-Object { $_.InstanceName -match $pidPat }
    $gpu = [double](($u | Measure-Object CookedValue -Sum).Sum)
    $m = (Get-Counter '\GPU Process Memory(*)\Dedicated Usage' -ErrorAction Stop).CounterSamples | Where-Object { $_.InstanceName -match $pidPat }
    $vram = [double](($m | Measure-Object CookedValue -Sum).Sum)
} catch {}
$inv = [System.Globalization.CultureInfo]::InvariantCulture
[string]::Format($inv, "{0:F1}|{1:F1}|{2:F0}|{3:F0}|{4:F1}|{5:F0}|{6}", [double]$cpuJ, [double]$cpuC, [double]($memJ/1MB), [double]($memC/1MB), [double]$gpu, [double]($vram/1MB), $cores)
