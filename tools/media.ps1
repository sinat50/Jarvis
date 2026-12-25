# Media keys: -Key playpause | next | previous | stop
param([Parameter(Mandatory=$true)][ValidateSet("playpause","next","previous","stop")][string]$Key)
Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
public static class JarvisKeys {
    [DllImport("user32.dll")] public static extern void keybd_event(byte vk, byte scan, uint flags, UIntPtr extra);
    public static void Tap(byte vk) { keybd_event(vk, 0, 1, UIntPtr.Zero); keybd_event(vk, 0, 3, UIntPtr.Zero); }
}
"@ -ErrorAction SilentlyContinue
$vk = @{ playpause = 0xB3; next = 0xB0; previous = 0xB1; stop = 0xB2 }[$Key]
[JarvisKeys]::Tap([byte]$vk)
Write-Output "Pressed $Key."
