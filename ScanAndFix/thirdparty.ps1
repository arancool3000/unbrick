# Unbrick: third-party tools (works in the Windows boot menu / Windows PE and in normal Windows).
# Lists the free repair tools in thirdparty.json with what each does and how to use it, fetches one from its maker's
# site when it isn't on the stick yet, and starts it.  Usage: thirdparty.ps1 [-Fetch all]
param([string]$Fetch = '')
$ErrorActionPreference = 'Continue'
$ProgressPreference = 'SilentlyContinue'   # in Windows PowerShell the moving bar makes a download many times slower
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$cat = (Get-Content -Raw "$here\thirdparty.json" | ConvertFrom-Json).tools
$inPE = Test-Path 'X:\Windows\System32\wpeinit.exe'
function Say($t, $c = 'Gray') { Write-Host "  $t" -ForegroundColor $c }

function StickToolsDir {
  # prefer the Unbrick stick (so a fetched tool stays for next time); fall back to the RAM disk in Windows PE
  foreach ($d in (Get-PSDrive -PSProvider FileSystem | Where-Object { $_.Root -ne 'X:\' })) {
    foreach ($s in "$($d.Root)System files", $d.Root.TrimEnd('\')) {
      if (Test-Path "$s\ScanAndFix\thirdparty.json") { return "$s\Tools\3rdparty" } } }
  $up = Split-Path -Parent $here
  if (-not $inPE) { return "$up\Tools\3rdparty" }
  return 'X:\Unbrick\Tools\3rdparty' }
$dir = StickToolsDir
New-Item -ItemType Directory -Force $dir | Out-Null

function Online { try { $null = Invoke-WebRequest -UseBasicParsing -Uri 'https://www.msftconnecttest.com/connecttest.txt' -TimeoutSec 6; $true } catch { $false } }

function Get-Tool($t) {
  if ($t.manual -or $t.page) { throw "this one can't be fetched automatically; download it from $($t.page)" }
  $to = Join-Path $dir $t.id; New-Item -ItemType Directory -Force $to | Out-Null
  $url = $t.url
  if ($t.github) {
    $rel = Invoke-RestMethod -UseBasicParsing -Uri "https://api.github.com/repos/$($t.github)/releases/latest" -Headers @{ 'User-Agent' = 'Unbrick' }
    $a = $rel.assets | Where-Object { $_.name -match $t.asset } | Select-Object -First 1
    if (-not $a) { throw "no download found in the latest release of $($t.github)" }
    $url = $a.browser_download_url }
  $name = if ($t.save) { $t.save } else { [IO.Path]::GetFileName(([uri]$url).AbsolutePath) }
  $f = Join-Path $to $name
  Say "Downloading $($t.name) from $(([uri]$url).Host) ... a big one can take a few minutes."
  $ErrorActionPreference = 'Stop'
  $ua = if ($url -match 'sourceforge\.net/') { 'Unbrick/1.0' } else { 'Mozilla/5.0 Unbrick' }   # SourceForge gives browsers a web page, not the file
  Invoke-WebRequest -UseBasicParsing -Uri $url -OutFile "$f.part" -Headers @{ 'User-Agent' = $ua }
  $first = (Get-Content -LiteralPath "$f.part" -TotalCount 1 -ErrorAction SilentlyContinue) -join ''
  if ($first -match '^\s*<(!doctype|html|head)') { Remove-Item -LiteralPath "$f.part"; throw "the website sent a web page instead of the file, so it wasn't kept" }
  if ($t.sha256 -and (Get-FileHash -Algorithm SHA256 -LiteralPath "$f.part").Hash -ne $t.sha256) { Remove-Item -LiteralPath "$f.part"; throw "the download isn't the file Unbrick expects, so it wasn't kept" }
  Move-Item -Force -LiteralPath "$f.part" $f   # half a download must never count as [on stick]
  if ($f -match '\.zip$') { Expand-Archive -Force $f $to; Remove-Item $f }
  $exe = Find-Exe $t
  if (-not $exe) { throw "its download has changed and no longer holds $(Split-Path -Leaf $t.run)" }
  $h = (Get-FileHash -Algorithm SHA256 -LiteralPath $exe).Hash
  Add-Content "$dir\fetched.txt" "$(Get-Date -Format s)  $($t.id)  $url  sha256=$h"
  Say "Got it." 'Green' }

function Find-Exe($t) {
  $p = Join-Path (Join-Path $dir $t.id) $t.run
  if (Test-Path $p) { return $p }
  $hit = Get-ChildItem -Recurse -File (Join-Path $dir $t.id) -ErrorAction SilentlyContinue | Where-Object Name -eq (Split-Path -Leaf $t.run) | Select-Object -First 1
  if ($hit) { return $hit.FullName } else { return $null } }

if ($Fetch -eq 'all') {
  foreach ($t in $cat) { if (-not $t.manual -and -not $t.page -and -not (Find-Exe $t)) { try { Get-Tool $t } catch { Say "$($t.name): $_" 'Yellow' } } }
  exit 0 }

while ($true) {
  Clear-Host
  Write-Host "`n  UNBRICK  Third-party repair tools`n" -ForegroundColor Cyan
  Say "Free tools from their makers. [on stick] = ready, [fetch] = downloads first (needs internet), [web page] = get it from the maker's site yourself."
  if ($inPE) { Say "Marked * = needs the PC's own Windows running; the rest work right here." 'DarkGray' }
  $i = 0; $last = ''
  foreach ($t in $cat) {
    $i++
    if ($t.cat -ne $last) { Write-Host "`n  $($t.cat)" -ForegroundColor Yellow; $last = $t.cat }
    $st = if (Find-Exe $t) { '[on stick]' } elseif ($t.manual -or $t.page) { '[web page]' } else { '[fetch]' }
    $star = if ($inPE -and -not $t.pe) { '*' } else { ' ' }
    Write-Host ("  {0,2}{1} {2,-38} {3}" -f $i, $star, $t.name, $st) }
  Write-Host "`n   A  Fetch every tool onto the stick now`n   0  Back`n"
  $c = Read-Host '  Choose a number'
  if ($c -eq '0' -or $c -eq '') { break }
  if ($c -eq 'A' -or $c -eq 'a') {
    if (-not (Online)) { Say 'No internet. Connect (Wi-Fi: netsh wlan connect name=...) or plug in a cable.' 'Red' }
    else { foreach ($t in $cat) { if (-not $t.manual -and -not $t.page -and -not (Find-Exe $t)) { try { Get-Tool $t } catch { Say "$($t.name): $_" 'Yellow' } } } }
    Read-Host "`n  Press Enter" | Out-Null; continue }
  $n = 0; if (-not [int]::TryParse($c, [ref]$n) -or $n -lt 1 -or $n -gt $cat.Count) { continue }
  $t = $cat[$n - 1]
  Clear-Host
  Write-Host "`n  $($t.name)`n" -ForegroundColor Cyan
  Say $t.what 'White'; Write-Host ''
  Say 'How to use it:' 'Yellow'
  foreach ($s in $t.how) { Say " - $s" }
  if ($inPE -and -not $t.pe) { Write-Host ''; Say "Note: this one needs the PC's own Windows running. You can fetch it now and run it later from the stick." 'Yellow' }
  $exe = Find-Exe $t
  if (-not $exe -and ($t.manual -or $t.page)) {
    Write-Host ''; Say "Get it from its maker's page: $($t.page)" 'Cyan'
    Say "Save it to $(Join-Path $dir $t.id) (unzip it there) and it shows as [on stick]." 'DarkGray'
    if (-not $inPE) { $a = Read-Host "`n  Open that page now? (Y/N)"; if ($a -match '^[Yy]') { Start-Process $t.page } } }
  elseif (-not $exe) {
    $a = Read-Host "`n  Not on the stick yet. Download it now? (Y/N)"
    if ($a -match '^[Yy]') {
      if (-not (Online)) { Say 'No internet here. Connect first, or fetch all tools on another computer (Start Unbrick > Third-party tools).' 'Red' }
      else { try { Get-Tool $t; $exe = Find-Exe $t } catch { Say "Download failed: $_" 'Red' } } } }
  if ($exe) {
    $a = Read-Host "`n  Start it now? (Y/N)"
    if ($a -match '^[Yy]') { Start-Process -FilePath $exe -WorkingDirectory (Split-Path -Parent $exe) } }
  Read-Host "`n  Press Enter to go back" | Out-Null
}
