# Stremio player shortcuts.  -Action next | previous | forward | back | fullscreen
#   next = Shift+N (next episode), previous = Shift+P (previous episode), forward/back = Right/Left arrow (short seek), fullscreen = F
param([Parameter(Mandatory=$true)][ValidateSet("next","previous","forward","back","fullscreen")][string]$Action,
      [int]$Count = 1)   # forward/back: how many presses
. "$PSScriptRoot\match.ps1"
Add-Type -TypeDefinition @"
using System;
using System.Text;
using System.Runtime.InteropServices;
public static class StremioKey {
    public delegate bool EnumProc(IntPtr h, IntPtr l);
    [DllImport("user32.dll")] public static extern bool EnumChildWindows(IntPtr parent, EnumProc cb, IntPtr l);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern int GetClassName(IntPtr h, StringBuilder sb, int n);
    [DllImport("user32.dll")] public static extern bool PostMessage(IntPtr h, uint msg, IntPtr w, IntPtr l);
    [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr h);
    [DllImport("user32.dll")] public static extern bool IsIconic(IntPtr h);
    [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr h, int cmd);
    [DllImport("user32.dll")] public static extern void keybd_event(byte vk, byte scan, uint flags, UIntPtr extra);
    public static IntPtr FindWeb(IntPtr top) {
        IntPtr found = IntPtr.Zero;
        EnumChildWindows(top, (h, l) => {
            var sb = new StringBuilder(256); GetClassName(h, sb, 256);
            if (found == IntPtr.Zero && sb.ToString() == "Chrome_RenderWidgetHostHWND") found = h;
            return true;
        }, IntPtr.Zero);
        return found;
    }
    public static void Post(IntPtr h, int vk, int scan, bool extended) {
        int ext = extended ? 0x01000000 : 0;
        PostMessage(h, 0x0100, (IntPtr)vk, (IntPtr)(0x00000001 | (scan << 16) | ext));
        System.Threading.Thread.Sleep(40);
        PostMessage(h, 0x0101, (IntPtr)vk, unchecked((IntPtr)(int)(0xC0000001u | (uint)((scan << 16) | ext))));
    }
    public static void Key(byte vk, bool down) { keybd_event(vk, 0, down ? 0u : 2u, UIntPtr.Zero); }

    [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr h, IntPtr pid);
    [DllImport("kernel32.dll")] public static extern uint GetCurrentThreadId();
    [DllImport("user32.dll")] public static extern bool AttachThreadInput(uint a, uint b, bool attach);
    [DllImport("user32.dll")] public static extern bool GetKeyboardState(byte[] state);
    [DllImport("user32.dll")] public static extern bool SetKeyboardState(byte[] state);

    // Shift+key in the background: make the target thread believe Shift is held
    // (so the page sees shiftKey = true), then post the key messages to it.
    public static void PostShifted(IntPtr h, int vk, int scan) {
        uint target = GetWindowThreadProcessId(h, IntPtr.Zero);
        uint me = GetCurrentThreadId();
        bool attached = AttachThreadInput(me, target, true);
        byte[] saved = new byte[256]; GetKeyboardState(saved);
        byte[] st = (byte[])saved.Clone(); st[0x10] = 0x80; st[0xA0] = 0x80;
        SetKeyboardState(st);
        PostMessage(h, 0x0100, (IntPtr)0x10, (IntPtr)(0x00000001 | (0x2A << 16)));        // Shift down
        PostMessage(h, 0x0100, (IntPtr)vk, (IntPtr)(0x00000001 | (scan << 16)));          // key down
        System.Threading.Thread.Sleep(60);
        PostMessage(h, 0x0101, (IntPtr)vk, unchecked((IntPtr)(int)(0xC0000001u | (uint)(scan << 16))));  // key up
        PostMessage(h, 0x0101, (IntPtr)0x10, unchecked((IntPtr)(int)(0xC0000001u | (uint)(0x2A << 16)))); // Shift up
        System.Threading.Thread.Sleep(250);   // let Stremio handle it while Shift still reads as held
        SetKeyboardState(saved);
        if (attached) AttachThreadInput(me, target, false);
    }
}
"@ -ErrorAction SilentlyContinue

$p = Get-Process | Where-Object { $_.MainWindowHandle -ne 0 -and ((Get-MatchScore "stremio" $_.ProcessName) -gt 0) } | Select-Object -First 1
if (-not $p) { Write-Output "Stremio isn't open."; exit 1 }
$h = $p.MainWindowHandle
$web = [StremioKey]::FindWeb($h)

# Keys without modifiers: send straight to Stremio's web view (no focus change)
$plain = @{ forward = @(0x27, 0x4D, $true); back = @(0x25, 0x4B, $true); fullscreen = @(0x46, 0x21, $false) }
if ($plain.ContainsKey($Action) -and $web -ne [IntPtr]::Zero) {
    $k = $plain[$Action]
    $n = [Math]::Max(1, [Math]::Min($Count, 400))
    for ($i = 0; $i -lt $n; $i++) {
        [StremioKey]::Post($web, $k[0], $k[1], $k[2])
        if ($n -gt 1) { Start-Sleep -Milliseconds 35 }
    }
    Write-Output "Sent $Action x$n to Stremio."
    exit 0
}

if (($Action -eq "next" -or $Action -eq "previous") -and $web -ne [IntPtr]::Zero) {
    if ($Action -eq "next") { [StremioKey]::PostShifted($web, 0x4E, 0x31) } else { [StremioKey]::PostShifted($web, 0x50, 0x19) }   # Shift+N / Shift+P = next / previous episode
    Write-Output "Sent $Action (Shift+key) to Stremio's web view."
    exit 0
}

# No web view found: briefly focus Stremio, press the keys, give focus back
$prev = [StremioKey]::GetForegroundWindow()
if ([StremioKey]::IsIconic($h)) { [void][StremioKey]::ShowWindow($h, 9) }
[StremioKey]::Key(0x12, $true); [StremioKey]::Key(0x12, $false)
[void][StremioKey]::SetForegroundWindow($h)
Start-Sleep -Milliseconds 150
$times = if ($Action -eq "forward" -or $Action -eq "back") { [Math]::Max(1, [Math]::Min($Count, 400)) } else { 1 }
for ($i = 0; $i -lt $times; $i++) {
switch ($Action) {
    "next"       { [StremioKey]::Key(0x10, $true); [StremioKey]::Key(0x4E, $true); [StremioKey]::Key(0x4E, $false); [StremioKey]::Key(0x10, $false) }
    "previous"   { [StremioKey]::Key(0x10, $true); [StremioKey]::Key(0x50, $true); [StremioKey]::Key(0x50, $false); [StremioKey]::Key(0x10, $false) }
    "forward"    { [StremioKey]::Key(0x27, $true); [StremioKey]::Key(0x27, $false) }
    "back"       { [StremioKey]::Key(0x25, $true); [StremioKey]::Key(0x25, $false) }
    "fullscreen" { [StremioKey]::Key(0x46, $true); [StremioKey]::Key(0x46, $false) }
}
if ($times -gt 1) { Start-Sleep -Milliseconds 35 }
}
Start-Sleep -Milliseconds 100
if ($prev -ne [IntPtr]::Zero -and $prev -ne $h) { [StremioKey]::Key(0x12, $true); [StremioKey]::Key(0x12, $false); [void][StremioKey]::SetForegroundWindow($prev) }
Write-Output "Sent $Action to Stremio."
