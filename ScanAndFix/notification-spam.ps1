# Fake "virus found!" pop-ups (Windows). These come from websites that were allowed to send browser
# notifications, not from real malware, which is why antivirus ignores them. This lists every site allowed
# to notify in Chrome, Edge and Brave (every user on this PC), flags suspicious ones and removes them:
#   auto : removes only the suspicious sites, and only from browsers that are closed
#   ask  : asks first (and asks before closing an open browser)
#   scan : lists only
# Each browser settings file is backed up next to itself before it is changed.
param([string]$Mode = 'ask', [string]$Report)
$ErrorActionPreference = 'Stop'
$Mode = "$Mode".Trim().ToLower(); if ($Mode -notin 'auto', 'scan', 'ask') { $Mode = 'ask' }
if (-not $Report) { $Report = Join-Path $env:TEMP 'unbrick-notification-spam.txt' }
function Say([string]$t) { Write-Host $t; try { Add-Content -LiteralPath $Report -Value $t -Encoding UTF8 } catch {} }
function Now { Get-Date -Format 'HH:mm:ss' }
function Ask([string]$q) {
  if ($Mode -ne 'ask' -or [Console]::IsInputRedirected) { return $false }
  try { return ((Read-Host "  $q [y/N]") -match '^\s*[yY]') } catch { return $false }
}

# one everyday word ("news", "security", "windows") proves nothing: it takes two, or a cheap throw-away address with one (same as the Mac check)
$words = 'virus|malware|antivir|defend|protect|secur|clean|alert|warn|threat|scan|repair|prize|winner|reward|gift|captcha|robot|verif|allow|push|notif|click|tube|news'
$cheap = '\.(top|xyz|icu|buzz|click|monster|work|cfd|sbs|quest|rest|cyou|bond|site|online|live|club|space|website|fun|link|life)$'
function Host-Of([string]$s) { ((($s -split ',')[0] -replace '^[a-z-]+://', '' -split '/')[0] -replace ':\d+$', '').Replace('[*.]', '').ToLowerInvariant() }
function Is-Scam([string]$s) {
  $h = Host-Of $s; $k = @([regex]::Matches($h, $words) | ForEach-Object { $_.Value } | Sort-Object -Unique).Count
  $k -ge 2 -or ($k -ge 1 -and $h -match $cheap)
}
Say "`n[pop-ups] Sites allowed to send notifications"
try {
  Add-Type -AssemblyName System.Web.Extensions
  $js = New-Object System.Web.Script.Serialization.JavaScriptSerializer
  $js.MaxJsonLength = [int]::MaxValue; $js.RecursionLimit = 1000
} catch { Say "  This check could not run on this PC (a Windows component is missing), so it was skipped."; return }

$browsers = @(
  @{ Name = 'Chrome'; Dir = 'AppData\Local\Google\Chrome\User Data'; Proc = 'chrome' },
  @{ Name = 'Edge';   Dir = 'AppData\Local\Microsoft\Edge\User Data'; Proc = 'msedge' },
  @{ Name = 'Brave';  Dir = 'AppData\Local\BraveSoftware\Brave-Browser\User Data'; Proc = 'brave' }
)
$homes = @(Get-ChildItem -LiteralPath "$env:SystemDrive\Users" -Directory -Force -ErrorAction SilentlyContinue |
           Where-Object { $_.Name -notin 'Public', 'Default', 'Default User', 'All Users' -and -not ($_.Attributes -band [IO.FileAttributes]::ReparsePoint) })
$found = 0; $removed = 0; $unread = 0

foreach ($b in $browsers) {
  foreach ($h in $homes) {
    $root = Join-Path $h.FullName $b.Dir
    if (-not (Test-Path -LiteralPath $root)) { continue }
    foreach ($pf in @(Get-ChildItem -LiteralPath $root -Filter 'Preferences' -File -Recurse -Depth 1 -ErrorAction SilentlyContinue)) {
      try {
        $p = $pf.FullName
        $j = $js.DeserializeObject([IO.File]::ReadAllText($p))
        $n = $null
        try { $n = $j['profile']['content_settings']['exceptions']['notifications'] } catch {}
        if (-not $n -or $n.Count -eq 0) { continue }
        $allowed = @($n.Keys | Where-Object { try { [int]$n[$_]['setting'] -eq 1 } catch { $false } })
        if (-not $allowed) { continue }
        $scam = @($allowed | Where-Object { Is-Scam $_ }); $found += $allowed.Count
        $show = @($scam) + @($allowed | Where-Object { $_ -notin $scam })   # suspicious ones first
        foreach ($s in @($show | Select-Object -First ([math]::Max(10, $scam.Count)))) { Say ("  {0}: {1}{2}" -f $b.Name, ($s -replace ',\*$', ''), $(if ($s -in $scam) { '  <-- looks like a scam' } else { '' })) }
        if ($show.Count -gt [math]::Max(10, $scam.Count)) { Say "  $($b.Name): and $($show.Count - [math]::Max(10, $scam.Count)) more ordinary-looking site(s)" }
        if ($Mode -eq 'scan') { if ($scam) { Say "  $(Now) WARNING $($scam.Count) site(s) that look like scams can show pop-ups in $($b.Name). Repair takes that away." }; continue }

        # what to remove: auto = only the scam-looking ones; ask = the scam ones, then optionally the rest
        $drop = @()
        if ($Mode -eq 'auto') { $drop = $scam }
        else {
          if ($scam -and (Ask "Stop the $($scam.Count) suspicious site(s) above from sending $($b.Name) pop-ups?")) { $drop += $scam }
          $rest = @($allowed | Where-Object { $_ -notin $scam })
          if ($rest -and (Ask "Also remove the other $($rest.Count) site(s)? (they can ask again; say no if you want their notifications)")) { $drop += $rest }
        }
        if (-not $drop) { continue }

        # the browser rewrites this file when it closes, so it must be closed first
        $running = @(Get-Process -Name $b.Proc -ErrorAction SilentlyContinue)
        if ($running) {
          if ($Mode -eq 'auto') { Say "  $(Now) WARNING $($b.Name) is open, so $($scam.Count) site(s) that look like scams can still show pop-ups. Close $($b.Name) and run this again."; continue }
          if (-not (Ask "$($b.Name) is open and must be closed to do this. Close it now? (it reopens your tabs next time)")) { Say "  left unchanged"; continue }
          foreach ($pr in $running) { try { [void]$pr.CloseMainWindow() } catch {} }
          Start-Sleep -Seconds 5
          Get-Process -Name $b.Proc -ErrorAction SilentlyContinue | ForEach-Object { try { $_.Kill() } catch {} }
          Start-Sleep -Seconds 2
          $j = $js.DeserializeObject([IO.File]::ReadAllText($p)); $n = $j['profile']['content_settings']['exceptions']['notifications']
        }

        $bak = "$p.bak-unbrick-$(Get-Date -Format yyyyMMdd-HHmmss)"
        Copy-Item -LiteralPath $p -Destination $bak -Force
        foreach ($s in $drop) { if ($n.ContainsKey($s)) { [void]$n.Remove($s) } }
        $text = $js.Serialize($j)
        [void]$js.DeserializeObject($text)   # must read back cleanly before it replaces anything
        [IO.File]::WriteAllText($p, $text, (New-Object System.Text.UTF8Encoding $false))   # no BOM: browsers expect plain UTF-8
        $removed += $drop.Count
        Say "  $(Now) FIXED removed $($drop.Count) site(s) from $($b.Name) notifications (backup: $(Split-Path $bak -Leaf))"
      } catch {
        $unread++; Say "  could not read or change one $($b.Name) profile's settings, so it was left as it was."
      }
    }
  }
}

$ff = @($homes | ForEach-Object { Get-ChildItem -LiteralPath (Join-Path $_.FullName 'AppData\Roaming\Mozilla\Firefox\Profiles') -Filter permissions.sqlite -Recurse -Depth 1 -ErrorAction SilentlyContinue })
foreach ($f in $ff) {
  $has = $false
  try {
    $fs = [IO.File]::Open($f.FullName, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]::ReadWrite)
    try { $buf = New-Object byte[] ([math]::Min($fs.Length, 20MB)); [void]$fs.Read($buf, 0, $buf.Length) } finally { $fs.Close() }
    $has = [Text.Encoding]::ASCII.GetString($buf).Contains('desktop-notification')
  } catch { $has = $true }
  if ($has) { $found++; Say "  Firefox: this can't see which sites may show pop-ups. Look in its Settings > Privacy & Security > Permissions > Notifications > Settings, and remove any you don't know."; break }
}
if ($found -eq 0 -and -not $unread) { Say "  none: no website can send pop-ups in Chrome, Edge, Brave or Firefox" }
Say "  Tip: when a site asks 'Allow notifications?', choose Block. Real antivirus warnings never come from a website."
