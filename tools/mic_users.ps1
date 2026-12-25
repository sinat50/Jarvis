# Prints which programs are recording from a microphone right now ("discord,pythonw"), one line
# whenever that changes. Runs until the program with -ParentPid exits (Jarvis starts it).
param([int]$ParentPid = 0, [double]$Every = 2)
Add-Type -TypeDefinition @"
using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;

[Guid("A95664D2-9614-4F35-A746-DE8DB63617E6"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
interface IMMDeviceEnumeratorM {
    int EnumAudioEndpoints(int dataFlow, int stateMask, out IMMDeviceCollectionM devices);
}
[Guid("0BD7A1BE-7A1A-44DB-8397-CC5392387B5E"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
interface IMMDeviceCollectionM {
    int GetCount(out uint count);
    int Item(uint index, out IMMDeviceM device);
}
[Guid("D666063F-1587-4E43-81F1-B948E807363F"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
interface IMMDeviceM {
    int Activate(ref Guid iid, int clsCtx, IntPtr activationParams, [MarshalAs(UnmanagedType.IUnknown)] out object iface);
}
[Guid("77AA99A0-1BD6-484F-8BC7-2C654C9A9B6F"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
interface IAudioSessionManager2M {
    int NotImpl1(); int NotImpl2();
    int GetSessionEnumerator(out IAudioSessionEnumeratorM e);
}
[Guid("E2F5BB11-0570-40CA-ACDD-3AA01277DEE8"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
interface IAudioSessionEnumeratorM {
    int GetCount(out int count);
    int GetSession(int index, [MarshalAs(UnmanagedType.IUnknown)] out object session);
}
[Guid("bfb7ff88-7239-4fc9-8fa2-07c950be9c6d"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
interface IAudioSessionControl2M {
    int GetState(out int state);
    int GetDisplayName([MarshalAs(UnmanagedType.LPWStr)] out string name);
    int SetDisplayName(); int GetIconPath(); int SetIconPath(); int GetGroupingParam(); int SetGroupingParam();
    int RegisterAudioSessionNotification(); int UnregisterAudioSessionNotification();
    int GetSessionIdentifier([MarshalAs(UnmanagedType.LPWStr)] out string id);
    int GetSessionInstanceIdentifier([MarshalAs(UnmanagedType.LPWStr)] out string id);
    int GetProcessId(out uint pid);
}

public static class JarvisMicUsers {
    // PIDs with an active (running) recording session on any microphone
    public static List<uint> Active() {
        var list = new List<uint>();
        var en = (IMMDeviceEnumeratorM)Activator.CreateInstance(Type.GetTypeFromCLSID(new Guid("BCDE0395-E52F-467C-8E3D-C4579291692E")));
        IMMDeviceCollectionM devs; en.EnumAudioEndpoints(1, 1, out devs);   // capture, active devices
        uint n; devs.GetCount(out n);
        Guid iid = typeof(IAudioSessionManager2M).GUID;
        for (uint i = 0; i < n; i++) {
            IMMDeviceM d; devs.Item(i, out d);
            object o; if (d.Activate(ref iid, 23, IntPtr.Zero, out o) != 0) continue;
            IAudioSessionEnumeratorM se; if (((IAudioSessionManager2M)o).GetSessionEnumerator(out se) != 0) continue;
            int c; se.GetCount(out c);
            for (int k = 0; k < c; k++) {
                object s; se.GetSession(k, out s);
                var ctl = (IAudioSessionControl2M)s;
                int state; ctl.GetState(out state);
                uint pid; ctl.GetProcessId(out pid);
                if (state == 1 && pid != 0 && !list.Contains(pid)) list.Add(pid);   // 1 = active
            }
            Marshal.ReleaseComObject(se); Marshal.ReleaseComObject(o);
        }
        return list;
    }
}
"@ -ErrorAction SilentlyContinue

$last = $null
while ($true) {
    if ($ParentPid -and -not (Get-Process -Id $ParentPid -ErrorAction SilentlyContinue)) { exit 0 }
    try {
        $names = @([JarvisMicUsers]::Active() | ForEach-Object {
            $p = Get-Process -Id $_ -ErrorAction SilentlyContinue
            if ($p) { $p.ProcessName.ToLower() } }) | Sort-Object -Unique
        $now = ($names -join ",")
    } catch { $now = "error: $($_.Exception.Message)" }
    if ($now -ne $last) { [Console]::Out.WriteLine("users:" + $now); [Console]::Out.Flush(); $last = $now }
    Start-Sleep -Milliseconds ([int]($Every * 1000))
}
