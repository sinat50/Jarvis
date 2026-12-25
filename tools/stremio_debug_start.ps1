# Restart Stremio with WebView2's local debugging port on (127.0.0.1 only), so Jarvis can
# talk to its player directly.  -Port 9223
#   -Ensure: like -IfNotRunning, but if Stremio is open and its connection has stopped answering
#            (it can go dead after the PC sleeps), restart it with the connection.
param([int]$Port = 9223, [switch]$IfNotRunning, [switch]$Force, [switch]$Ensure)
# Already running with the port on (and answering)? Nothing to do.
if (-not $Force) {
    for ($try = 0; $try -lt 2; $try++) {
        try {
            $r = Invoke-WebRequest -UseBasicParsing -TimeoutSec 2 "http://127.0.0.1:$Port/json/list"
            if ($r.StatusCode -eq 200 -and $r.Content -match '"type":\s*"page"') { Write-Output "Stremio is already connected."; exit 0 }
        } catch {}
    }
}
if (($IfNotRunning -or $Ensure) -and -not $Force -and (Get-Process -Name "stremio-shell-ng", "stremio" -ErrorAction SilentlyContinue)) {
    if (-not $Ensure) { Write-Output "Stremio is running without the Jarvis connection."; exit 3 }
    Write-Output "Stremio's connection had stopped answering: restarting it."
}
$running = Get-Process -Name "stremio-shell-ng", "stremio" -ErrorAction SilentlyContinue
$exe = $null
if ($running) { $exe = ($running | Where-Object { $_.Path } | Select-Object -First 1).Path }
if (-not $exe) {
    foreach ($c in @("$env:LOCALAPPDATA\Programs\Stremio\stremio-shell-ng.exe",
                     "$env:LOCALAPPDATA\Programs\LNV\Stremio-4\stremio.exe")) { if (Test-Path $c) { $exe = $c; break } }
}
if (-not $exe) { Write-Output "Couldn't find Stremio."; exit 1 }
if ($running) {
    $running | ForEach-Object { [void]$_.CloseMainWindow() }
    for ($i = 0; $i -lt 20 -and (Get-Process -Name "stremio-shell-ng", "stremio" -ErrorAction SilentlyContinue); $i++) { Start-Sleep -Milliseconds 250 }
    Get-Process -Name "stremio-shell-ng", "stremio" -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
    Start-Sleep -Seconds 1
}
$env:WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS = "--remote-debugging-port=$Port --remote-allow-origins=http://127.0.0.1:$Port"
Start-Process -FilePath $exe -WorkingDirectory (Split-Path $exe)
for ($i = 0; $i -lt 30; $i++) {   # wait (up to 15 s) until Jarvis can actually talk to it
    Start-Sleep -Milliseconds 500
    try {
        $r = Invoke-WebRequest -UseBasicParsing -TimeoutSec 1 "http://127.0.0.1:$Port/json/version"
        if ($r.StatusCode -eq 200) { Write-Output "Started $exe with debugging on port $Port."; exit 0 }
    } catch {}
}
Write-Output "Stremio started, but its player connection didn't come up."
exit 4
