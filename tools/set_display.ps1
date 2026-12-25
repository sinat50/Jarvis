# Switch displays instantly (same as Win+P, but without the panel).
# -Mode tv | pc | both | extend
#   tv     = second screen only   (Win+P "Second screen only")
#   pc     = PC screen only       (Win+P "PC screen only")
#   both   = duplicate
#   extend = extend
param([Parameter(Mandatory=$true)][ValidateSet("tv","pc","both","extend","duplicate","external","internal")][string]$Mode)

Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
public static class JarvisDisplay {
    [DllImport("user32.dll")]
    public static extern int SetDisplayConfig(uint numPathArrayElements, IntPtr pathArray,
        uint numModeInfoArrayElements, IntPtr modeInfoArray, uint flags);
}
"@ -ErrorAction SilentlyContinue

$SDC_APPLY = 0x80
$topology = @{
    pc = 0x1; internal = 0x1
    both = 0x2; duplicate = 0x2
    extend = 0x4
    tv = 0x8; external = 0x8
}[$Mode]

$result = [JarvisDisplay]::SetDisplayConfig(0, [IntPtr]::Zero, 0, [IntPtr]::Zero, ($topology -bor $SDC_APPLY))
if ($result -ne 0) {
    Write-Output "Display change failed (error $result). Is the TV turned on?"
    exit 1
}
Write-Output "Display mode set to $Mode."
