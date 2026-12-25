# Volume control. -Set 0-100 | -Up N | -Down N | -Mute | -Unmute | -Get
#   -Device "<partial name>": change THAT output's own volume (e.g. "LG TV", "Speakers")
#   without touching which output is the default. Without it: the default output.
param([int]$Set = -1, [int]$Up = 0, [int]$Down = 0, [switch]$Mute, [switch]$Unmute, [switch]$Get, [string]$Device = "")
Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
[Guid("5CDF2C82-841E-4546-9722-0CF74078229A"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
interface IAudioEndpointVolume {
    int f(); int g(); int h(); int i();
    int SetMasterVolumeLevelScalar(float fLevel, Guid pguidEventContext);
    int j();
    int GetMasterVolumeLevelScalar(out float pfLevel);
    int k(); int l(); int m(); int n();
    int SetMute([MarshalAs(UnmanagedType.Bool)] bool bMute, Guid pguidEventContext);
    int GetMute(out bool pbMute);
}
[Guid("D666063F-1587-4E43-81F1-B948E807363F"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
interface IMMDevice { int Activate(ref Guid id, int clsCtx, int activationParams, out IAudioEndpointVolume aev); }
[Guid("A95664D2-9614-4F35-A746-DE8DB63617E6"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
interface IMMDeviceEnumerator { int f(); int GetDefaultAudioEndpoint(int dataFlow, int role, out IMMDevice endpoint);
    int GetDevice([MarshalAs(UnmanagedType.LPWStr)] string id, out IMMDevice endpoint); }
[ComImport, Guid("BCDE0395-E52F-467C-8E3D-C4579291692E")] class MMDeviceEnumeratorComObject { }
public static class JarvisVolume {
    public static string DeviceId = null;   // null = the default output
    static IAudioEndpointVolume Vol() {
        // (created this way, not with "new", so it still works after audio_devices.ps1 has made one)
        var enumerator = (IMMDeviceEnumerator)Activator.CreateInstance(Type.GetTypeFromCLSID(new Guid("BCDE0395-E52F-467C-8E3D-C4579291692E")));
        IMMDevice dev;
        if (string.IsNullOrEmpty(DeviceId)) Marshal.ThrowExceptionForHR(enumerator.GetDefaultAudioEndpoint(0, 1, out dev));
        else Marshal.ThrowExceptionForHR(enumerator.GetDevice(DeviceId, out dev));
        IAudioEndpointVolume epv; var iid = typeof(IAudioEndpointVolume).GUID;
        Marshal.ThrowExceptionForHR(dev.Activate(ref iid, 23, 0, out epv));
        return epv;
    }
    public static float Volume {
        get { float v; Marshal.ThrowExceptionForHR(Vol().GetMasterVolumeLevelScalar(out v)); return v; }
        set { Marshal.ThrowExceptionForHR(Vol().SetMasterVolumeLevelScalar(value, Guid.Empty)); }
    }
    public static bool Mute {
        get { bool m; Marshal.ThrowExceptionForHR(Vol().GetMute(out m)); return m; }
        set { Marshal.ThrowExceptionForHR(Vol().SetMute(value, Guid.Empty)); }
    }
}
"@ -ErrorAction SilentlyContinue

$what = "Volume"
[JarvisVolume]::DeviceId = $null
if ($Device) {
    . "$PSScriptRoot\audio_devices.ps1"
    $d = Find-JarvisPlaybackDevice $Device
    if (-not $d) { Write-Output "No output called '$Device' right now."; exit 3 }
    [JarvisVolume]::DeviceId = $d.ID
    $what = ($d.Name -replace '\s*\(.*$', '') + " volume"
}
trap {
    $e = $_.Exception; while ($e.InnerException) { $e = $e.InnerException }
    Write-Output ("Windows refused to change {0}: {1} (0x{2:X8})" -f $what, $e.Message, $e.HResult); exit 1
}
$now = [Math]::Round([JarvisVolume]::Volume * 100)
if ($Get) { Write-Output "$what is at $now percent$(if ([JarvisVolume]::Mute) {' (muted)'})."; exit 0 }
if ($Mute) { [JarvisVolume]::Mute = $true; Write-Output "Muted."; exit 0 }
if ($Unmute) { [JarvisVolume]::Mute = $false; Write-Output "Unmuted."; exit 0 }
$target = $now
if ($Set -ge 0) { $target = $Set }
if ($Up) { $target = $now + $Up }
if ($Down) { $target = $now - $Down }
$target = [Math]::Max(0, [Math]::Min(100, $target))
try { if ([JarvisVolume]::Mute) { [JarvisVolume]::Mute = $false } } catch {}   # some outputs (HDMI monitors) have no mute switch
[JarvisVolume]::Volume = $target / 100.0
$after = [Math]::Round([JarvisVolume]::Volume * 100)
[Console]::Error.WriteLine("device=$([JarvisVolume]::DeviceId) before=$now target=$target after=$after")
if ($after -ne $target) { Write-Output "Windows didn't change $what (it's at $after percent)."; exit 1 }
Write-Output "$what set to $target percent."
