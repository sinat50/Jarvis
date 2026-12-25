# Click a button in Stremio by its name, through Windows UI Automation (like a screen
# reader would) - works in the background, no mouse movement.  -Button "next"
param([string]$Button = "next")
. "$PSScriptRoot\match.ps1"
Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes
$p = Get-Process | Where-Object { $_.MainWindowHandle -ne 0 -and ((Get-MatchScore "stremio" $_.ProcessName) -gt 0) } | Select-Object -First 1
if (-not $p) { Write-Output "Stremio isn't open."; exit 1 }

$root = [System.Windows.Automation.AutomationElement]::FromHandle($p.MainWindowHandle)
$want = $Button.ToLower()
$cond = New-Object System.Windows.Automation.OrCondition(
    (New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::ControlTypeProperty, [System.Windows.Automation.ControlType]::Button)),
    (New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::ControlTypeProperty, [System.Windows.Automation.ControlType]::Hyperlink)),
    (New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::ControlTypeProperty, [System.Windows.Automation.ControlType]::Group)),
    (New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::ControlTypeProperty, [System.Windows.Automation.ControlType]::Custom)))

$found = $null; $names = @()
for ($try = 0; $try -lt 3 -and -not $found; $try++) {   # first call can wake Chromium's accessibility
    $all = $root.FindAll([System.Windows.Automation.TreeScope]::Descendants, $cond)
    foreach ($el in $all) {
        $n = "$($el.Current.Name) $($el.Current.HelpText) $($el.Current.AutomationId)".Trim()
        if ($n) { $names += $n }
        $nl = $n.ToLower()
        if ($want -eq "next" -and ($nl -match 'next (video|episode)' -or $nl -match '^next$' -or $nl -match 'watch now')) { $found = $el; break }
        if ($want -ne "next" -and $nl.Contains($want)) { $found = $el; break }
    }
    if (-not $found) { Start-Sleep -Milliseconds 400 }
}
if (-not $found) {
    $list = ($names | Select-Object -Unique | Select-Object -First 40) -join ' | '
    Write-Output "No '$Button' button found. Seen: $list"
    exit 1
}
try {
    $inv = $found.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern)
    $inv.Invoke()
    Write-Output "Clicked '$($found.Current.Name)' in Stremio."
    exit 0
} catch {
    Write-Output "Found '$($found.Current.Name)' but couldn't click it: $($_.Exception.Message)"
    exit 1
}
