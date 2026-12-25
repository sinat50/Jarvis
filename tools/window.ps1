# Minimize / maximize / restore an app's window by (partial) name.
param(
    [Parameter(Mandatory=$true)][ValidateSet("minimize","maximize","restore")][string]$Action,
    [Parameter(Mandatory=$true)][string]$Name
)
Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
public static class JarvisWin2 {
    [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr h, int cmd);
    [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr h);
    [DllImport("user32.dll")] public static extern void keybd_event(byte vk, byte scan, uint flags, UIntPtr extra);
}
"@ -ErrorAction SilentlyContinue
. "$PSScriptRoot\match.ps1"
$best = Get-Process | Where-Object { $_.MainWindowHandle -ne 0 } | ForEach-Object {
    $s = [Math]::Max((Get-MatchScore $Name $_.ProcessName), (Get-MatchScore $Name $_.MainWindowTitle))
    if ($s -gt 0) { [pscustomobject]@{ P = $_; S = $s } }
} | Sort-Object S -Descending | Select-Object -First 1
if (-not $best) { Write-Output "Nothing called '$Name' is open."; exit 1 }
$cmd = @{ minimize = 6; maximize = 3; restore = 9 }[$Action]
[void][JarvisWin2]::ShowWindow($best.P.MainWindowHandle, $cmd)
if ($Action -ne "minimize") {
    [JarvisWin2]::keybd_event(0x12, 0, 0, [UIntPtr]::Zero); [JarvisWin2]::keybd_event(0x12, 0, 2, [UIntPtr]::Zero)
    [void][JarvisWin2]::SetForegroundWindow($best.P.MainWindowHandle)
}
Write-Output "$Action $($best.P.ProcessName) done."
