# -Action sleep | lock | screenoff | shutdown | restart | cancel
param([Parameter(Mandatory=$true)][ValidateSet("sleep","lock","screenoff","shutdown","restart","cancel")][string]$Action)
switch ($Action) {
    "shutdown" { shutdown.exe /s /t 10 /c "Jarvis is shutting down the PC. Say 'Hey Jarvis, cancel shutdown' to stop it."; Write-Output "Shutting down in 10 seconds." }
    "restart"  { shutdown.exe /r /t 10 /c "Jarvis is restarting the PC. Say 'Hey Jarvis, cancel shutdown' to stop it."; Write-Output "Restarting in 10 seconds." }
    "cancel"   { shutdown.exe /a 2>$null; Write-Output "Cancelled." }
    "lock"  { rundll32.exe user32.dll,LockWorkStation; Write-Output "Locked." }
    "sleep" {
        Add-Type -AssemblyName System.Windows.Forms
        Write-Output "Going to sleep."
        [void][System.Windows.Forms.Application]::SetSuspendState("Suspend", $false, $false)
    }
    "screenoff" {
        Add-Type -TypeDefinition @"
using System; using System.Runtime.InteropServices;
public static class JarvisMon { [DllImport("user32.dll")] public static extern IntPtr SendMessage(IntPtr h, uint m, IntPtr w, IntPtr l); }
"@ -ErrorAction SilentlyContinue
        [void][JarvisMon]::SendMessage([IntPtr]0xffff, 0x0112, [IntPtr]0xF170, [IntPtr]2)
        Write-Output "Screens off."
    }
}
