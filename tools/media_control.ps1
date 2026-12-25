# Pause / play media precisely, using Windows' media sessions (the same thing the volume
# flyout's play/pause buttons use).
#   -Action pause|play|toggle|status   [-App "stremio"]
# Without -App: pause = pause everything playing; play = resume the most recent paused thing.
# With -App: only that app. If the app has no media session, falls back to pressing Space
# in its window (then puts focus back where it was).
param(
    [Parameter(Mandatory=$true)][ValidateSet("pause","play","toggle","status")][string]$Action,
    [string]$App
)
. "$PSScriptRoot\match.ps1"

$sessions = @()
try {
    Add-Type -AssemblyName System.Runtime.WindowsRuntime
    $asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
        $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and
        $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
    function Await($op, [Type]$type) {
        $t = $asTaskGeneric.MakeGenericMethod($type).Invoke($null, @($op))
        [void]$t.Wait(5000); $t.Result
    }
    [void][Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager, Windows.Media.Control, ContentType = WindowsRuntime]
    $mgr = Await ([Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager]::RequestAsync()) `
                 ([Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager])
    $sessions = @($mgr.GetSessions())
} catch {
    $sessions = @()
}

function Status($s) { "$($s.GetPlaybackInfo().PlaybackStatus)" }
function AppName($s) { ($s.SourceAppUserModelId -split '[\\!]')[-1] -replace '\.exe$', '' }

if ($Action -eq "status") {
    if (-not $sessions) { Write-Output "No media sessions."; exit 0 }
    $sessions | ForEach-Object { Write-Output "$(AppName $_): $(Status $_)" }
    exit 0
}

$targets = $sessions
if ($App) {
    $targets = @($sessions | Where-Object {
        (Get-MatchScore $App $_.SourceAppUserModelId) -gt 0 -or (Get-MatchScore $App (AppName $_)) -gt 0 })
}

if ($targets.Count -gt 0) {
    $done = @()
    if ($Action -eq "pause") {
        foreach ($s in ($targets | Where-Object { (Status $_) -eq "Playing" })) {
            if (Await ($s.TryPauseAsync()) ([bool])) { $done += AppName $s }
        }
        if (-not $done) { Write-Output "Nothing is playing$(if ($App) { " in $App" })."; exit 0 }
        Write-Output "Paused $($done -join ', ')."; exit 0
    }
    if ($Action -eq "play") {
        $s = $null
        if (-not $App) { $s = $mgr.GetCurrentSession() }
        if (-not $s -or (Status $s) -eq "Playing") { $s = ($targets | Where-Object { (Status $_) -eq "Paused" } | Select-Object -First 1) }
        if (-not $s) { Write-Output "Nothing is paused$(if ($App) { " in $App" })."; exit 0 }
        [void](Await ($s.TryPlayAsync()) ([bool]))
        Write-Output "Playing $(AppName $s)."; exit 0
    }
    $s = $targets[0]
    [void](Await ($s.TryTogglePlayPauseAsync()) ([bool]))
    Write-Output "Toggled $(AppName $s)."; exit 0
}

if (-not $App) {
    # no media sessions at all: fall back to the media key
    & "$PSScriptRoot\media.ps1" -Key playpause | Out-Null
    Write-Output "Pressed play/pause."; exit 0
}

# App without a media session (e.g. Stremio): send Space straight to its web view, without
# focusing it (focus + key press made Stremio toggle twice). Falls back to focus + Space.
Add-Type -TypeDefinition @"
using System;
using System.Text;
using System.Collections.Generic;
using System.Runtime.InteropServices;
public static class JarvisKey {
    public delegate bool EnumProc(IntPtr h, IntPtr l);
    [DllImport("user32.dll")] public static extern bool EnumChildWindows(IntPtr parent, EnumProc cb, IntPtr l);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern int GetClassName(IntPtr h, StringBuilder sb, int n);
    [DllImport("user32.dll")] public static extern bool PostMessage(IntPtr h, uint msg, IntPtr w, IntPtr l);
    [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr h);
    [DllImport("user32.dll")] public static extern bool IsIconic(IntPtr h);
    [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr h, int cmd);
    [DllImport("user32.dll")] public static extern void keybd_event(byte vk, byte scan, uint flags, UIntPtr extra);
    public static List<string> Classes = new List<string>();
    public static IntPtr FindWeb(IntPtr top) {
        IntPtr found = IntPtr.Zero; Classes.Clear();
        EnumChildWindows(top, (h, l) => {
            var sb = new StringBuilder(256); GetClassName(h, sb, 256);
            string c = sb.ToString(); Classes.Add(c);
            if (found == IntPtr.Zero && c == "Chrome_RenderWidgetHostHWND") found = h;
            return true;
        }, IntPtr.Zero);
        return found;
    }
    public static void PostSpace(IntPtr h) {
        PostMessage(h, 0x0100, (IntPtr)0x20, (IntPtr)0x00390001);              // WM_KEYDOWN Space
        System.Threading.Thread.Sleep(40);
        PostMessage(h, 0x0101, (IntPtr)0x20, unchecked((IntPtr)0xC0390001));   // WM_KEYUP Space
    }
    public static void Alt() { keybd_event(0x12, 0, 0, UIntPtr.Zero); keybd_event(0x12, 0, 2, UIntPtr.Zero); }
    public static void Tap(byte vk) { keybd_event(vk, 0, 0, UIntPtr.Zero); keybd_event(vk, 0, 2, UIntPtr.Zero); }
}
"@ -ErrorAction SilentlyContinue
$best = Get-Process | Where-Object { $_.MainWindowHandle -ne 0 } | ForEach-Object {
    $sc = [Math]::Max((Get-MatchScore $App $_.ProcessName), (Get-MatchScore $App $_.MainWindowTitle))
    if ($sc -gt 0) { [pscustomobject]@{ P = $_; S = $sc } }
} | Sort-Object S -Descending | Select-Object -First 1
if (-not $best) { Write-Output "$App isn't open."; exit 1 }
$h = $best.P.MainWindowHandle

$web = [JarvisKey]::FindWeb($h)
if ($web -ne [IntPtr]::Zero) {
    [JarvisKey]::PostSpace($web)
    Write-Output "Toggled $($best.P.ProcessName) (sent Space to its web view)."
    exit 0
}

$prev = [JarvisKey]::GetForegroundWindow()
if ([JarvisKey]::IsIconic($h)) { [void][JarvisKey]::ShowWindow($h, 9) }
[JarvisKey]::Alt(); [void][JarvisKey]::SetForegroundWindow($h)
Start-Sleep -Milliseconds 150
[JarvisKey]::Tap(0x20)
Start-Sleep -Milliseconds 100
if ($prev -ne [IntPtr]::Zero -and $prev -ne $h) { [JarvisKey]::Alt(); [void][JarvisKey]::SetForegroundWindow($prev) }
Write-Output "Toggled $($best.P.ProcessName) (focused it and pressed Space; child windows: $(([JarvisKey]::Classes | Select-Object -Unique) -join ', '))."
