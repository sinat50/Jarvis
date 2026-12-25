# Shared fuzzy name matching, tolerant of small speech-recognition errors
# ("Stremia" -> Stremio). Returns 0 (no match) to 3 (exact).
function Get-MatchScore([string]$query, [string]$candidate) {
    if (-not $candidate -or -not $query) { return 0 }
    $q = $query.Trim().ToLower(); $qs = $q -replace '[^a-z0-9]', ''
    $c = $candidate.ToLower();    $cs = $c -replace '[^a-z0-9]', ''
    if (-not $qs -or -not $cs -or $qs.Length -lt 3) { return 0 }
    if ($c -eq $q -or $cs -eq $qs) { return 3 }
    if ($c.StartsWith($q) -or $cs.StartsWith($qs)) { return 2 }
    if ($c.Contains($q) -or ($qs.Length -ge 3 -and $cs.Contains($qs))) { return 1 }
    # tolerate a wrong ending: compare the first 5 letters (or all but the last 1-2)
    $n = [Math]::Max(4, [Math]::Min(5, $qs.Length - 1))
    if ($qs.Length -ge 5 -and $cs.Length -ge $n -and $cs.Contains($qs.Substring(0, $n))) { return 1 }
    # any word in the candidate that starts with the query
    foreach ($w in ($c -split '[^a-z0-9]+')) { if ($w.Length -ge 4 -and $qs.Length -ge 4 -and $w.StartsWith($qs.Substring(0,4))) { return 1 } }
    return 0
}
