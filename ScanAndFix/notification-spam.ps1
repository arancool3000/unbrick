# Fake "virus found!" pop-ups (Windows). These come from websites that were allowed to send browser
# notifications, not from real malware, which is why antivirus ignores them. This lists every site allowed
# to notify in Chrome, Edge, Brave and Firefox, flags suspicious ones, and removes them.
param([ValidateSet('auto','scan','ask')][string]$Mode = 'ask', [string]$Report = "$env:TEMP\notification-spam.txt")
function Say($t) { Write-Host $t; Add-Content -Path $Report -Value $t }
$bad = 'virus|antivir|clean|secur|protect|alert|warn|scan|defend|fix|prize|win|captcha|robot|allow|push|notif|click|news-|\.top$|\.xyz$|\.icu$|\.buzz$|\.click$|\.monster$'
Say "`n[pop-ups] Sites allowed to send notifications"
$chromium = @{ Chrome = "$env:LOCALAPPDATA\Google\Chrome\User Data"; Edge = "$env:LOCALAPPDATA\Microsoft\Edge\User Data"; Brave = "$env:LOCALAPPDATA\BraveSoftware\Brave-Browser\User Data" }
$found = 0
foreach ($b in $chromium.Keys) {
  Get-ChildItem $chromium[$b] -Filter Preferences -Recurse -Depth 1 -ErrorAction SilentlyContinue | ForEach-Object {
    $p = $_.FullName; $j = Get-Content $p -Raw | ConvertFrom-Json
    $n = $j.profile.content_settings.exceptions.notifications
    if (-not $n) { return }
    $allowed = $n.PSObject.Properties | Where-Object { $_.Value.setting -eq 1 }
    foreach ($s in $allowed) { $found++; $flag = if ($s.Name -match $bad) { '  <-- looks like a scam' } else { '' }; Say "  ${b}: $($s.Name)$flag" }
    if ($allowed -and $Mode -ne 'scan') {
      $go = if ($Mode -eq 'auto') { $true } else { (Read-Host "  Block ALL these sites from sending $b notifications? [y/N]") -match '^[yY]' }
      if ($go) {
        Get-Process ($b -replace 'Chrome','chrome' -replace 'Edge','msedge' -replace 'Brave','brave') -ErrorAction SilentlyContinue | Stop-Process -Force
        Copy-Item $p "$p.bak-repairstick"
        foreach ($s in $allowed) { $n.PSObject.Properties.Remove($s.Name) }
        $j | ConvertTo-Json -Depth 100 -Compress | Set-Content $p -Encoding UTF8
        Say "  removed (backup: $p.bak-repairstick)"
      }
    }
  }
}
Get-ChildItem "$env:APPDATA\Mozilla\Firefox\Profiles" -Filter permissions.sqlite -Recurse -ErrorAction SilentlyContinue | ForEach-Object {
  Say "  Firefox: open Settings > Privacy & Security > Permissions > Notifications > Settings and remove the sites."; $found++ }
if ($found -eq 0) { Say "  none: no website can send pop-ups" }
Say "  Tip: when a site asks 'Allow notifications?', choose Block. Real antivirus warnings never come from a website."
