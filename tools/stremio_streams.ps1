# Read or click entries in Stremio's stream list through UI Automation (background, no mouse).
#   -Mode list            -> JSON array of {i, name} for every candidate entry
#   -Mode click -Index N [-Name "<exact name from the list>"]  -> invoke that entry. With -Name the
#   entry is found by its text, so streams that load in between can't make it click the wrong one.
param([ValidateSet("list","click")][string]$Mode = "list", [int]$Index = -1, [string]$Name = "", [int]$WaitSeconds = 15)
. "$PSScriptRoot\match.ps1"
Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes
$p = Get-Process | Where-Object { $_.MainWindowHandle -ne 0 -and ((Get-MatchScore "stremio" $_.ProcessName) -gt 0) } | Select-Object -First 1
if (-not $p) { Write-Output "[]"; exit 1 }
$root = [System.Windows.Automation.AutomationElement]::FromHandle($p.MainWindowHandle)
$CT = [System.Windows.Automation.ControlType]
$P = [System.Windows.Automation.AutomationElement]::ControlTypeProperty
$cond = New-Object System.Windows.Automation.OrCondition(
    (New-Object System.Windows.Automation.PropertyCondition($P, $CT::Hyperlink)),
    (New-Object System.Windows.Automation.PropertyCondition($P, $CT::ListItem)),
    (New-Object System.Windows.Automation.PropertyCondition($P, $CT::Button)),
    (New-Object System.Windows.Automation.PropertyCondition($P, $CT::Group)))

function Get-Candidates {
    $list = @()
    foreach ($el in $root.FindAll([System.Windows.Automation.TreeScope]::Descendants, $cond)) {
        $n = $el.Current.Name
        if (-not $n) {
            # some entries only expose text in their children
            $kids = $el.FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Condition]::TrueCondition)
            $n = (($kids | ForEach-Object { $_.Current.Name } | Where-Object { $_ }) -join ' ')
        }
        $sizes = ([regex]::Matches($n, '\d+(\.\d+)?\s*(GB|MB)')).Count
        if ($sizes -gt 1) { continue }   # a container holding several streams, not one stream
        if ($sizes -eq 1 -or $n -match '(2160p|4k|1080p|720p|480p)') {
            $list += [pscustomobject]@{ El = $el; Name = ($n -replace '\s+', ' ').Trim() }
        }
    }
    return $list
}

$c = @()
$deadline = (Get-Date).AddSeconds($WaitSeconds)
do {
    $c = @(Get-Candidates)
    if ($c.Count -gt 0) { Start-Sleep -Milliseconds 1500; $c = @(Get-Candidates); break }  # let the list finish loading
    Start-Sleep -Milliseconds 700
} while ((Get-Date) -lt $deadline)

if ($Mode -eq "list") {
    $out = for ($i = 0; $i -lt $c.Count; $i++) { [pscustomobject]@{ i = $i; name = $c[$i].Name } }
    [Console]::OutputEncoding = [System.Text.Encoding]::UTF8
    Write-Output (ConvertTo-Json @($out) -Compress)
    exit 0
}
$el = $null
if ($Name) {
    $want = ($Name -replace '\s+', ' ').Trim()
    $hit = @($c | Where-Object { $_.Name -eq $want }) | Select-Object -First 1
    if ($hit) { $el = $hit.El } else { Write-Output "That stream isn't in the list any more."; exit 1 }
} else {
    if ($Index -lt 0 -or $Index -ge $c.Count) { Write-Output "No stream $Index (found $($c.Count))."; exit 1 }
    $el = $c[$Index].El
}
try {
    $el.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern).Invoke()
} catch {
    try { $el.GetCurrentPattern([System.Windows.Automation.SelectionItemPattern]::Pattern).Select() }
    catch { Write-Output "Couldn't click it: $($_.Exception.Message)"; exit 1 }
}
Write-Output "Clicked the stream."
