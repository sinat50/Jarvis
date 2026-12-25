# Launch an installed Steam game by (partial) name, e.g. -Name "skyrim"
param([Parameter(Mandatory=$true)][string]$Name, [switch]$CheckOnly)

$steam = (Get-ItemProperty -Path "HKCU:\Software\Valve\Steam" -ErrorAction SilentlyContinue).SteamPath
if (-not $steam) { Write-Output "Steam is not installed."; exit 1 }
$steam = $steam -replace '/', '\'

$libraries = @("$steam\steamapps")
$vdf = "$steam\steamapps\libraryfolders.vdf"
if (Test-Path $vdf) {
    Select-String -Path $vdf -Pattern '"path"\s+"(.+?)"' | ForEach-Object {
        $libraries += ($_.Matches[0].Groups[1].Value -replace '\\\\', '\') + "\steamapps"
    }
}

$games = foreach ($lib in ($libraries | Select-Object -Unique)) {
    Get-ChildItem -Path $lib -Filter "appmanifest_*.acf" -ErrorAction SilentlyContinue | ForEach-Object {
        $text = Get-Content $_.FullName -Raw
        if ($text -match '"appid"\s+"(\d+)"') { $id = $Matches[1] } else { return }
        if ($text -match '"name"\s+"(.+?)"') { $n = $Matches[1] } else { return }
        [pscustomobject]@{ AppId = $id; Name = $n }
    }
}

$match = $games | Where-Object { $_.Name -like "*$Name*" } | Sort-Object { $_.Name.Length } | Select-Object -First 1
if (-not $match) {
    Write-Output "No installed Steam game matches '$Name'. Installed: $((($games | ForEach-Object Name) -join ', '))"
    exit 1
}
if ($CheckOnly) { Write-Output "FOUND $($match.Name)"; exit 0 }
Start-Process "steam://rungameid/$($match.AppId)"
Write-Output "Launching $($match.Name)."
