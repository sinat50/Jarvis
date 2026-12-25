# Move an app's window to the TV (the other screen) or the main screen, like Win+Shift+Arrow:
# same size and relative position, still maximized if it was. -Maximize forces full size.
#   -Name "steam" -Screen tv|main [-Maximize]
# If the TV isn't active as a screen, Windows is switched to "extend" first.
param([Parameter(Mandatory=$true)][string]$Name, [ValidateSet("tv","main")][string]$Screen = "tv", [switch]$Maximize,
      [switch]$FrontOnly)   # -FrontOnly: don't move it, just bring it in front of everything
Add-Type -AssemblyName System.Windows.Forms
Add-Type -TypeDefinition @"
using System;
using System.Text;
using System.Collections.Generic;
using System.Runtime.InteropServices;
public static class JarvisMove2 {
    [StructLayout(LayoutKind.Sequential)] public struct RECT { public int Left, Top, Right, Bottom; }
    [StructLayout(LayoutKind.Sequential)] public struct WINDOWPLACEMENT { public int length, flags, showCmd; public int minX, minY, maxX, maxY; public RECT normal; }
    public delegate bool EnumProc(IntPtr h, IntPtr l);
    [DllImport("user32.dll")] public static extern bool EnumWindows(EnumProc cb, IntPtr l);
    [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr h);
    [DllImport("user32.dll")] public static extern IntPtr GetWindow(IntPtr h, uint cmd);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern int GetWindowText(IntPtr h, StringBuilder sb, int n);
    [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr h, out uint pid);
    [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, out RECT r);
    [DllImport("user32.dll")] public static extern bool GetWindowPlacement(IntPtr h, ref WINDOWPLACEMENT p);
    [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr h, int cmd);
    [DllImport("user32.dll")] public static extern bool SetWindowPos(IntPtr h, IntPtr after, int x, int y, int cx, int cy, uint flags);
    [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr h);
    [DllImport("user32.dll")] public static extern bool BringWindowToTop(IntPtr h);
    [DllImport("user32.dll")] public static extern void keybd_event(byte vk, byte scan, uint flags, UIntPtr extra);
    // Put a window in front of everything, including a full-screen player on the same screen.
    public static void Front(IntPtr h) {
        ShowWindow(h, 5);
        keybd_event(0x12, 0, 0, UIntPtr.Zero); keybd_event(0x12, 0, 2, UIntPtr.Zero);  // lets Windows hand over focus
        SetWindowPos(h, (IntPtr)(-1), 0, 0, 0, 0, 0x0043);   // topmost for a moment...
        SetWindowPos(h, (IntPtr)(-2), 0, 0, 0, 0, 0x0043);   // ...then normal again, but now on top
        BringWindowToTop(h);
        SetForegroundWindow(h);
    }
    public class Win { public IntPtr H; public uint Pid; public string Title; public int Area; }
    public static List<Win> Windows() {
        var list = new List<Win>();
        EnumWindows((h, l) => {
            if (!IsWindowVisible(h) || GetWindow(h, 4) != IntPtr.Zero) return true;   // skip owned popups
            var sb = new StringBuilder(300); GetWindowText(h, sb, 300);
            RECT r; GetWindowRect(h, out r);
            int area = Math.Max(0, r.Right - r.Left) * Math.Max(0, r.Bottom - r.Top);
            if (area < 20000) return true;                                          // ignore tiny/helper windows
            uint pid; GetWindowThreadProcessId(h, out pid);
            list.Add(new Win { H = h, Pid = pid, Title = sb.ToString(), Area = area });
            return true;
        }, IntPtr.Zero);
        return list;
    }
}
"@ -ErrorAction SilentlyContinue
. "$PSScriptRoot\match.ps1"

# the desk monitor's model name (config.json: desk_monitor_model, e.g. "VG249"); any other screen is the TV
$DeskMonitor = ""
try { $DeskMonitor = (Get-Content (Join-Path (Split-Path $PSScriptRoot) "config.json") -Raw | ConvertFrom-Json).desk_monitor_model } catch {}

function Desk-Is-On {
    if (-not $DeskMonitor) { return $true }   # not set up: assume the usual desk + TV setup
    try {
        foreach ($m in (Get-CimInstance -Namespace root\wmi -ClassName WmiMonitorID -ErrorAction Stop | Where-Object Active)) {
            $n = -join ($m.UserFriendlyName | Where-Object { $_ -ne 0 } | ForEach-Object { [char]$_ })
            if ($n -like "*$DeskMonitor*") { return $true }
        }
        return $false
    } catch { return $true }   # can't tell: assume the usual desk + TV setup
}

function Get-Target {
    $screens = @([System.Windows.Forms.Screen]::AllScreens)
    if ($Screen -eq "main") { return ($screens | Where-Object Primary | Select-Object -First 1) }
    if ($screens.Count -eq 1) {
        # one screen: it's the TV only when the desk monitor is off (e.g. after gamer mode)
        if (-not (Desk-Is-On)) { return $screens[0] }
        return $null
    }
    return ($screens | Where-Object { -not $_.Primary } | Select-Object -First 1)
}
$target = if ($FrontOnly) { [System.Windows.Forms.Screen]::PrimaryScreen } else { Get-Target }
if (-not $target -and $Screen -eq "tv") {
    & "$PSScriptRoot\set_display.ps1" -Mode extend | Out-Null
    for ($i = 0; $i -lt 10 -and -not $target; $i++) { Start-Sleep -Milliseconds 500; $target = Get-Target }
}
if (-not $target) { Write-Output "I can't find the TV as a screen. Is it turned on?"; exit 3 }

# find the app's biggest visible window (Steam's real window belongs to steamwebhelper, for example)
$best = $null
for ($i = 0; $i -lt 20 -and -not $best; $i++) {
    $best = [JarvisMove2]::Windows() | ForEach-Object {
        $pn = (Get-Process -Id $_.Pid -ErrorAction SilentlyContinue).ProcessName
        $sc = [Math]::Max((Get-MatchScore $Name $pn), (Get-MatchScore $Name $_.Title))
        if ($sc -gt 0) { [pscustomobject]@{ W = $_; S = $sc; P = $pn } }
    } | Sort-Object S, { $_.W.Area } -Descending | Select-Object -First 1
    if (-not $best) { Start-Sleep -Milliseconds 500 }
}
if (-not $best) { Write-Output "$Name isn't open."; exit 1 }
$h = $best.W.H
if ($FrontOnly) {
    $wp0 = New-Object JarvisMove2+WINDOWPLACEMENT; $wp0.length = [System.Runtime.InteropServices.Marshal]::SizeOf($wp0)
    [void][JarvisMove2]::GetWindowPlacement($h, [ref]$wp0)
    if ($wp0.showCmd -eq 2) { [void][JarvisMove2]::ShowWindow($h, 9) }   # un-minimize
    [JarvisMove2]::Front($h)
    Write-Output "Brought $($best.P) to the front."
    exit 0
}

$wp = New-Object JarvisMove2+WINDOWPLACEMENT
$wp.length = [System.Runtime.InteropServices.Marshal]::SizeOf($wp)
[void][JarvisMove2]::GetWindowPlacement($h, [ref]$wp)
$wasMax = ($wp.showCmd -eq 3)
$r = New-Object JarvisMove2+RECT
[void][JarvisMove2]::GetWindowRect($h, [ref]$r)
$src = [System.Windows.Forms.Screen]::FromHandle($h)
if ($src.DeviceName -eq $target.DeviceName) { [JarvisMove2]::Front($h); Write-Output "$($best.P) is already on that screen."; exit 0 }

$sw = $src.WorkingArea; $tw = $target.WorkingArea
if ($wasMax -or $Maximize) {
    [void][JarvisMove2]::ShowWindow($h, 9)
    [void][JarvisMove2]::SetWindowPos($h, [IntPtr]::Zero, $tw.X + 40, $tw.Y + 40, [Math]::Min(1280, $tw.Width - 80), [Math]::Min(720, $tw.Height - 80), 0x0014)
    Start-Sleep -Milliseconds 150
    [void][JarvisMove2]::ShowWindow($h, 3)
} else {
    # keep size (scaled if the screens differ) and relative position, like Win+Shift+Arrow
    $w = $r.Right - $r.Left; $hh = $r.Bottom - $r.Top
    $sx = $tw.Width / [double]$sw.Width; $sy = $tw.Height / [double]$sw.Height
    $nw = [int][Math]::Min($tw.Width, $w * $sx); $nh = [int][Math]::Min($tw.Height, $hh * $sy)
    $nx = [int]($tw.X + ($r.Left - $sw.X) * $sx); $ny = [int]($tw.Y + ($r.Top - $sw.Y) * $sy)
    $nx = [Math]::Max($tw.X, [Math]::Min($nx, $tw.Right - $nw)); $ny = [Math]::Max($tw.Y, [Math]::Min($ny, $tw.Bottom - $nh))
    [void][JarvisMove2]::SetWindowPos($h, [IntPtr]::Zero, $nx, $ny, $nw, $nh, 0x0014)
}
Start-Sleep -Milliseconds 100
[JarvisMove2]::Front($h)
$where = if ($Screen -eq "tv") { "the TV" } else { "your monitor" }
Write-Output "Moved $($best.P) to $where."
