# Send ONE app's sound to a specific output (like Settings > Volume mixer), leaving the
# system default alone. -App "stremio" -Device "NVIDIA" (partial names). -Reset puts the app
# back on the system default.
param([Parameter(Mandatory=$true)][string]$App, [string]$Device, [switch]$Reset)

Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;

[Guid("ab3d4648-e242-459f-b02f-541c70306324")]
[InterfaceType(ComInterfaceType.InterfaceIsIInspectable)]
public interface IAudioPolicyConfigFactory {
    int a1(); int a2(); int a3(); int a4(); int a5(); int a6(); int a7(); int a8(); int a9(); int a10();
    int a11(); int a12(); int a13(); int a14(); int a15(); int a16(); int a17(); int a18(); int a19();
    [PreserveSig] int SetPersistedDefaultAudioEndpoint(uint processId, int flow, int role, IntPtr deviceId);
    [PreserveSig] int GetPersistedDefaultAudioEndpoint(uint processId, int flow, int role, out IntPtr deviceId);
    [PreserveSig] int ClearAllPersistedApplicationDefaultEndpoints();
}

public static class JarvisAppAudio {
    [DllImport("combase.dll", PreserveSig = false)]
    static extern void RoGetActivationFactory(IntPtr classId, ref Guid iid, [MarshalAs(UnmanagedType.IInspectable)] out object factory);
    [DllImport("combase.dll", PreserveSig = false)]
    static extern void WindowsCreateString([MarshalAs(UnmanagedType.LPWStr)] string src, int length, out IntPtr hstring);
    [DllImport("combase.dll", PreserveSig = false)]
    static extern void WindowsDeleteString(IntPtr hstring);

    static IAudioPolicyConfigFactory Factory() {
        IntPtr name;
        string cls = "Windows.Media.Internal.AudioPolicyConfig";
        WindowsCreateString(cls, cls.Length, out name);
        try {
            Guid iid = typeof(IAudioPolicyConfigFactory).GUID;
            object f;
            RoGetActivationFactory(name, ref iid, out f);
            return (IAudioPolicyConfigFactory)f;
        } finally { WindowsDeleteString(name); }
    }

    // deviceId: full "\\?\SWD#MMDEVAPI#{...}#{e6327cad-...}" string, or null to reset
    public static int Set(uint pid, string deviceId) {
        var f = Factory();
        IntPtr h = IntPtr.Zero;
        if (!string.IsNullOrEmpty(deviceId)) WindowsCreateString(deviceId, deviceId.Length, out h);
        try {
            int hr = f.SetPersistedDefaultAudioEndpoint(pid, 0, 0, h);   // render, console
            if (hr != 0) return hr;
            return f.SetPersistedDefaultAudioEndpoint(pid, 0, 1, h);     // render, multimedia
        } finally { if (h != IntPtr.Zero) WindowsDeleteString(h); }
    }
}
"@ -ErrorAction SilentlyContinue

. "$PSScriptRoot\match.ps1"
# Only the process that actually plays audio can be moved (others are rejected by Windows),
# so find apps' audio sessions using the mixer code from app_volume.ps1.
$src = Get-Content "$PSScriptRoot\app_volume.ps1" -Raw
$m = [regex]::Match($src, '(?s)@"\r?\n(.*?)\r?\n"@')
Add-Type -TypeDefinition $m.Groups[1].Value -ErrorAction SilentlyContinue
# which output (checked first, so a missing TV is reported as such)
$deviceId = $null
$deviceName = "the default output"
if (-not $Reset) {
    if (-not $Device) { Write-Output "Say which device."; exit 1 }
    . "$PSScriptRoot\audio_devices.ps1"
    $dev = Find-JarvisPlaybackDevice $Device
    if (-not $dev) {
        try {
            Import-Module AudioDeviceCmdlets -ErrorAction Stop
            $dev = Get-AudioDevice -List | Where-Object { $_.Type -eq "Playback" -and $_.Name -like "*$Device*" } | Select-Object -First 1
        } catch {}
    }
    if (-not $dev) {
        $names = (Get-JarvisPlaybackDevices | ForEach-Object { $_.Name }) -join "; "
        Write-Output "No playback device matches '$Device'. Outputs right now: $names"; exit 3
    }
    $deviceId = "\\?\SWD#MMDEVAPI#$($dev.ID)#{e6327cad-dcec-4949-ae8a-991e976a79d2}"
    $deviceName = $dev.Name
}


$audioPids = @()
try { $audioPids = @([JarvisMixer]::Sessions() | ForEach-Object { [int]$_.Pid } | Select-Object -Unique) } catch {}

$procs = @(Get-Process | Where-Object {
    $audioPids -contains $_.Id -and ((Get-MatchScore $App $_.ProcessName) -gt 0 -or ($_.MainWindowHandle -ne 0 -and (Get-MatchScore $App $_.MainWindowTitle) -gt 0))
})
if (-not $procs) {
    # not playing anything yet: try every process of that app (some may be accepted)
    $procs = @(Get-Process | Where-Object { (Get-MatchScore $App $_.ProcessName) -gt 0 })
}
if (-not $procs) { Write-Output "$App isn't running."; exit 4 }

$ok = 0; $lastErr = 0
foreach ($p in $procs) {
    $hr = [JarvisAppAudio]::Set([uint32]$p.Id, $deviceId)
    if ($hr -eq 0) { $ok++ } else { $lastErr = $hr }
}
if ($ok -eq 0) { Write-Output ("Couldn't change {0}'s audio (error 0x{1:X8}). Is it playing anything?" -f $App, $lastErr); exit 2 }
Write-Output "$App audio now goes to $deviceName."
# exit codes: 0 done, 1 bad request, 2 Windows refused (app not playing anything yet),
#             3 no such output device (e.g. TV off), 4 app isn't running
