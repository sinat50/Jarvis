# Dot-source this: Get-JarvisPlaybackDevices lists active outputs as @{ID; Name}, read straight
# from Windows (doesn't depend on AudioDeviceCmdlets, which can miss devices).
Add-Type -TypeDefinition @"
using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;

[StructLayout(LayoutKind.Sequential)]
public struct JPropKey { public Guid fmtid; public uint pid; }
[StructLayout(LayoutKind.Sequential)]
public struct JPropVariant { public ushort vt; public ushort r1; public ushort r2; public ushort r3; public IntPtr p; public IntPtr p2; }

[Guid("886d8eeb-8cf2-4446-8d02-cdba1dbdcf99"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
interface IJPropertyStore {
    int GetCount(out uint count);
    int GetAt(uint index, out JPropKey key);
    int GetValue(ref JPropKey key, out JPropVariant value);
}
[Guid("A95664D2-9614-4F35-A746-DE8DB63617E6"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
interface IJDeviceEnumerator {
    int EnumAudioEndpoints(int dataFlow, int stateMask, out IJDeviceCollection devices);
}
[Guid("0BD7A1BE-7A1A-44DB-8397-CC5392387B5E"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
interface IJDeviceCollection {
    int GetCount(out uint count);
    int Item(uint index, out IJDevice device);
}
[Guid("D666063F-1587-4E43-81F1-B948E807363F"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
interface IJDevice {
    int Activate(ref Guid iid, int clsCtx, IntPtr activationParams, [MarshalAs(UnmanagedType.IUnknown)] out object iface);
    int OpenPropertyStore(int access, out IJPropertyStore store);
    int GetId([MarshalAs(UnmanagedType.LPWStr)] out string id);
}

public class JarvisEndpoint { public string ID; public string Name; }

public static class JarvisEndpoints {
    public static List<JarvisEndpoint> Playback() {
        var list = new List<JarvisEndpoint>();
        var en = (IJDeviceEnumerator)Activator.CreateInstance(Type.GetTypeFromCLSID(new Guid("BCDE0395-E52F-467C-8E3D-C4579291692E")));
        IJDeviceCollection devs; en.EnumAudioEndpoints(0, 1, out devs);   // render, active
        uint n; devs.GetCount(out n);
        var key = new JPropKey { fmtid = new Guid("a45c254e-df1c-4efd-8020-67d146a850e0"), pid = 14 };  // friendly name
        for (uint i = 0; i < n; i++) {
            try {
                IJDevice d; devs.Item(i, out d);
                string id; d.GetId(out id);
                string name = "";
                IJPropertyStore ps;
                if (d.OpenPropertyStore(0, out ps) == 0) {
                    JPropVariant v;
                    if (ps.GetValue(ref key, out v) == 0 && v.vt == 31 && v.p != IntPtr.Zero) name = Marshal.PtrToStringUni(v.p);
                }
                list.Add(new JarvisEndpoint { ID = id, Name = name });
            } catch { }
        }
        return list;
    }
}
"@ -ErrorAction SilentlyContinue

function Get-JarvisPlaybackDevices { [JarvisEndpoints]::Playback() }

function Find-JarvisPlaybackDevice([string]$Like) {
    Get-JarvisPlaybackDevices | Where-Object { $_.Name -like "*$Like*" } | Select-Object -First 1
}
