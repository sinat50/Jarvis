# Per-app volume (like the Windows volume mixer).
#   -List                         every app making sound, its volume and output device
#   -App "spotify" -Set 40        set that app's volume (0-100, relative to the master volume)
#   -App "spotify" -Up 10 / -Down 10
#   -App "discord" -Mute / -Unmute
param([string]$App, [int]$Set = -1, [int]$Up = 0, [int]$Down = 0, [switch]$Mute, [switch]$Unmute, [switch]$List)
. "$PSScriptRoot\match.ps1"
Add-Type -TypeDefinition @"
using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;

[Guid("A95664D2-9614-4F35-A746-DE8DB63617E6"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
interface IMMDeviceEnumeratorX {
    int EnumAudioEndpoints(int dataFlow, int stateMask, out IMMDeviceCollectionX devices);
}
[Guid("0BD7A1BE-7A1A-44DB-8397-CC5392387B5E"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
interface IMMDeviceCollectionX {
    int GetCount(out uint count);
    int Item(uint index, out IMMDeviceX device);
}
[Guid("D666063F-1587-4E43-81F1-B948E807363F"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
interface IMMDeviceX {
    int Activate(ref Guid iid, int clsCtx, IntPtr activationParams, [MarshalAs(UnmanagedType.IUnknown)] out object iface);
    int OpenPropertyStore(int access, out IntPtr store);
    int GetId([MarshalAs(UnmanagedType.LPWStr)] out string id);
}
[Guid("77AA99A0-1BD6-484F-8BC7-2C654C9A9B6F"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
interface IAudioSessionManager2X {
    int NotImpl1(); int NotImpl2();
    int GetSessionEnumerator(out IAudioSessionEnumeratorX e);
}
[Guid("E2F5BB11-0570-40CA-ACDD-3AA01277DEE8"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
interface IAudioSessionEnumeratorX {
    int GetCount(out int count);
    int GetSession(int index, [MarshalAs(UnmanagedType.IUnknown)] out object session);
}
[Guid("bfb7ff88-7239-4fc9-8fa2-07c950be9c6d"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
interface IAudioSessionControl2X {
    int GetState(out int state);
    int GetDisplayName([MarshalAs(UnmanagedType.LPWStr)] out string name);
    int SetDisplayName(); int GetIconPath(); int SetIconPath(); int GetGroupingParam(); int SetGroupingParam();
    int RegisterAudioSessionNotification(); int UnregisterAudioSessionNotification();
    int GetSessionIdentifier([MarshalAs(UnmanagedType.LPWStr)] out string id);
    int GetSessionInstanceIdentifier([MarshalAs(UnmanagedType.LPWStr)] out string id);
    int GetProcessId(out uint pid);
}
[Guid("87CE5498-68D6-44E5-9215-6DA47EF883D8"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
interface ISimpleAudioVolumeX {
    int SetMasterVolume(float level, ref Guid ctx);
    int GetMasterVolume(out float level);
    int SetMute(bool mute, ref Guid ctx);
    int GetMute(out bool mute);
}

public class JarvisSession { public uint Pid; public string DeviceId; public float Volume; public bool Muted; public object Raw; }

public static class JarvisMixer {
    public static List<JarvisSession> Sessions() {
        var list = new List<JarvisSession>();
        var en = (IMMDeviceEnumeratorX)Activator.CreateInstance(Type.GetTypeFromCLSID(new Guid("BCDE0395-E52F-467C-8E3D-C4579291692E")));
        IMMDeviceCollectionX devs; en.EnumAudioEndpoints(0, 1, out devs);   // render, active
        uint n; devs.GetCount(out n);
        Guid iid = typeof(IAudioSessionManager2X).GUID;
        for (uint i = 0; i < n; i++) {
            IMMDeviceX d; devs.Item(i, out d);
            string id; d.GetId(out id);
            object o; if (d.Activate(ref iid, 23, IntPtr.Zero, out o) != 0) continue;
            var mgr = (IAudioSessionManager2X)o;
            IAudioSessionEnumeratorX se; if (mgr.GetSessionEnumerator(out se) != 0) continue;
            int c; se.GetCount(out c);
            for (int k = 0; k < c; k++) {
                object s; se.GetSession(k, out s);
                var ctl = (IAudioSessionControl2X)s;
                uint pid; ctl.GetProcessId(out pid);
                if (pid == 0) continue;
                var vol = (ISimpleAudioVolumeX)s;
                float v; vol.GetMasterVolume(out v); bool m; vol.GetMute(out m);
                list.Add(new JarvisSession { Pid = pid, DeviceId = id, Volume = v, Muted = m, Raw = s });
            }
        }
        return list;
    }
    public static void SetVolume(object s, float v) { Guid g = Guid.Empty; ((ISimpleAudioVolumeX)s).SetMasterVolume(Math.Max(0f, Math.Min(1f, v)), ref g); }
    public static void SetMute(object s, bool m) { Guid g = Guid.Empty; ((ISimpleAudioVolumeX)s).SetMute(m, ref g); }
}
"@ -ErrorAction SilentlyContinue

$devNames = @{}
try {
    Import-Module AudioDeviceCmdlets -ErrorAction Stop
    Get-AudioDevice -List | Where-Object Type -eq "Playback" | ForEach-Object { $devNames[$_.ID] = $_.Name }
} catch {}
function DevName($id) {
    foreach ($k in $devNames.Keys) { if ($id -like "*$k*") { return ($devNames[$k] -replace '\s*\(.*$', '') } }
    return "unknown device"
}

$all = [JarvisMixer]::Sessions() | ForEach-Object {
    $proc = Get-Process -Id $_.Pid -ErrorAction SilentlyContinue
    [pscustomobject]@{ S = $_; Name = $(if ($proc) { $proc.ProcessName } else { "pid $($_.Pid)" });
                       Title = $(if ($proc) { $proc.MainWindowTitle } else { "" }) }
}

if ($List -or -not $App) {
    if (-not $all) { Write-Output "No apps are using audio right now."; exit 0 }
    $all | Group-Object Name | ForEach-Object {
        $f = $_.Group[0].S
        Write-Output ("{0}: {1}%{2} on {3}" -f $_.Name, [Math]::Round($f.Volume * 100), $(if ($f.Muted) { " (muted)" } else { "" }), (DevName $f.DeviceId))
    }
    exit 0
}

$mine = @($all | Where-Object { (Get-MatchScore $App $_.Name) -gt 0 -or (Get-MatchScore $App $_.Title) -gt 0 })
if (-not $mine) { Write-Output "$App isn't making any sound right now."; exit 1 }
$name = $mine[0].Name
$now = [Math]::Round($mine[0].S.Volume * 100)
if ($Mute -or $Unmute) {
    foreach ($m in $mine) { [JarvisMixer]::SetMute($m.S.Raw, [bool]$Mute) }
    Write-Output "$name $(if ($Mute) { 'muted' } else { 'unmuted' })."; exit 0
}
$target = $now
if ($Set -ge 0) { $target = $Set }
if ($Up) { $target = $now + $Up }
if ($Down) { $target = $now - $Down }
$target = [Math]::Max(0, [Math]::Min(100, $target))
foreach ($m in $mine) { [JarvisMixer]::SetMute($m.S.Raw, $false); [JarvisMixer]::SetVolume($m.S.Raw, $target / 100.0) }
Write-Output "$name volume at $target."
