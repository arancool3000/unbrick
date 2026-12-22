<#
Unbrick: the stick finishes itself (Windows; Windows PowerShell 5.1 or later).

A stick copied from a phone holds only what fits in a small download. The first time it runs on a computer with
internet, this fetches the rest from the official sources listed in ScanAndFix\components.json, most important
first (virus definitions first). Every file is checked against its official SHA-256 and only put in place once it
is complete and checked, so a repair that is already running is never disturbed: it uses the new files next time.
Broken downloads carry on where they stopped (even one started on a Mac or Linux computer).

  powershell -ExecutionPolicy Bypass -File finish-stick.ps1                      what's there, what's missing
  powershell -ExecutionPolicy Bypass -File finish-stick.ps1 plan                 what would be downloaded now
  powershell -ExecutionPolicy Bypass -File finish-stick.ps1 fetch                download what's missing
  powershell -ExecutionPolicy Bypass -File finish-stick.ps1 fetch -Background    the same, hidden, low priority
  powershell -ExecutionPolicy Bypass -File finish-stick.ps1 stop                 stop a background download (to eject)
Options: -Stick PATH, -Manifest FILE, -Only ID, -Quiet
Results: Reports\stick-finishing.txt (plain English) and .unbrick-finish\status.json (for the app).
Same rules as finish-stick.sh (Mac and Linux): FAT32's 4 GB limit, small sticks, no internet, never raw errors.
A file already on the stick is never replaced (it may be a newer version from a release); only missing files are added.
For tests only: UNBRICK_FS, UNBRICK_FAT_LIMIT, UNBRICK_STICK_BYTES, UNBRICK_RESERVE_MB, UNBRICK_FRESHCLAM,
UNBRICK_RETRY_WAIT.
#>
param(
  [Parameter(Position = 0)][string]$Command = 'status',
  [string]$Stick = '',
  [string]$Manifest = '',
  [string]$Only = '',
  [switch]$Background,
  [switch]$Quiet
)
Set-StrictMode -Off
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'

$OnWindows = $true
if ((Test-Path variable:IsWindows) -and -not $IsWindows) { $OnWindows = $false }
$HostKind = 'windows'
if (-not $OnWindows) { if ($IsMacOS) { $HostKind = 'mac' } else { $HostKind = 'linux' } }
$Sep = [IO.Path]::DirectorySeparatorChar
$NoBom = New-Object System.Text.UTF8Encoding($false)
$script:LogFile = $null

$script:Quiet = [bool]$Quiet
function Say([string]$t) { if (-not $script:Quiet) { Write-Host $t } }
function Log([string]$t) {
  if (-not $script:LogFile) { return }
  try { [IO.File]::AppendAllText($script:LogFile, $t + "`n", $NoBom) } catch { }
}
function Human([double]$b) {
  if ($b -ge 1e9) { return ('{0:0.0} GB' -f ($b / 1e9)) }
  if ($b -ge 1e6) { return ('{0:0} MB' -f ($b / 1e6)) }
  if ($b -ge 1e3) { return ('{0:0} KB' -f ($b / 1e3)) }
  return ('{0:0} bytes' -f $b)
}
function Native([string]$rel) { return ($rel -replace '/', [string]$Sep) }
function OnStick([string]$rel) { return [IO.Path]::Combine($script:StickPath, (Native $rel)) }
function FileLen([string]$p) { if (Test-Path -LiteralPath $p -PathType Leaf) { return [long](Get-Item -LiteralPath $p -Force).Length }; return [long]0 }
function IsNum($v) { return ($null -ne $v -and "$v" -match '^[0-9]+$') }
function EnvOr([string]$name, $dflt) { $v = [Environment]::GetEnvironmentVariable($name); if ($v) { return $v }; return $dflt }
function WriteText([string]$path, [string]$text) {
  $tmp = $path + '.tmp'
  [IO.File]::WriteAllText($tmp, $text, $NoBom)
  if (Test-Path -LiteralPath $path) { Remove-Item -LiteralPath $path -Force }
  Move-Item -LiteralPath $tmp -Destination $path -Force
}

# ---------- checks on the list itself (same rules as finish-stick.sh) ----------
function SafeUrl([string]$u) {
  if (-not $u) { return $false }
  if ($u -notmatch '^https://.+' -and $u -notmatch '^http://(127\.0\.0\.1|localhost)[:/]') { return $false }
  if ($u -match '[\s"''`$\\<>|;]') { return $false }
  return $true
}
function SafeRel([string]$r) {
  if (-not $r) { return $false }
  if ($r.StartsWith('/') -or $r.Contains('..') -or $r.Contains('\') -or $r.Contains('//') -or $r.Contains(':') -or $r.EndsWith('/')) { return $false }
  if ($r -notmatch '^[A-Za-z0-9._/+ -]+$') { return $false }
  if ($r -match '^Tools/.+') { return $true }
  if ($r.Contains('/')) { return $false }
  return ($r -match '\.(exe|zip)$')
}
function SafeInto([string]$r) {
  if (-not (SafeRel $r)) { return $false }
  if ($r -notmatch '^Tools/[^/]+/.+') { return $false }
  if ($r -match '^Tools/(clamav-db|Mac/clamav|Windows/clamav)(/|$)' -or $r -match '^Tools/Linux/clamav-') { return $false }
  return $true
}

# ---------- the stick ----------
function StickSpace {
  $t = [long]0; $f = [long]0; $fmt = 'unknown'
  try {
    $root = $script:StickPath
    if ($OnWindows) { $root = [IO.Path]::GetPathRoot($script:StickPath) }
    $d = New-Object System.IO.DriveInfo($root)
    $t = [long]$d.TotalSize; $f = [long]$d.AvailableFreeSpace; $fmt = [string]$d.DriveFormat
  } catch { Log "drive info: $($_.Exception.Message)" }
  return @{ Total = $t; Free = $f; Format = $fmt }
}

# ---------- downloading ----------
$script:Why = ''
$script:Wait = [int](EnvOr 'UNBRICK_RETRY_WAIT' 3)
function Gone { return (-not (Test-Path -LiteralPath (OnStick 'ScanAndFix'))) }
function StickFull { $s = StickSpace; return ($s.Free -lt 50000000) }
function Grab([string]$url, [string]$out, [long]$want, [long]$start) {
  # Download $want bytes into $out: the whole file ($start -lt 0) or one piece starting at $start. Carries on from
  # whatever $out already holds. Returns $true when $out holds exactly $want bytes.
  for ($try = 1; $try -le 5; $try++) {
    $have = FileLen $out
    if ($have -gt $want) { Remove-Item -LiteralPath $out -Force; $have = 0 }
    if ($have -eq $want) { return $true }
    $whole = ($start -lt 0)
    if ($whole) { $from = $have; $to = $want - 1 } else { $from = $start + $have; $to = $start + $want - 1 }
    Log "+ get $url bytes $from-$to"
    $resp = $null; $in = $null; $fs = $null; $diskFail = $false
    try {
      $req = [System.Net.HttpWebRequest]::Create($url)
      $req.UserAgent = 'Unbrick-stick'; $req.Timeout = 30000; $req.ReadWriteTimeout = 60000; $req.AllowAutoRedirect = $true
      if ($from -gt 0 -or -not $whole) { $req.AddRange([long]$from, [long]$to) }
      $resp = $req.GetResponse()
      $code = [int]$resp.StatusCode
      if ($url.StartsWith('https://') -and $resp.ResponseUri.Scheme -ne 'https') {
        $script:Why = "the website sent the download over an insecure connection, so it wasn't trusted"; return $false
      }
      if ($code -ne 206 -and ($from -gt 0 -or -not $whole)) {
        if ($whole) { $resp.Close(); $resp = $null; Remove-Item -LiteralPath $out -Force -ErrorAction SilentlyContinue; continue }   # start again from the beginning
        $script:Why = "the website won't send this file in pieces, and it's too big for this stick's format in one"; return $false
      }
      if ($resp.ContentLength -gt ($to - $from + 1)) {
        Remove-Item -LiteralPath $out -Force -ErrorAction SilentlyContinue
        $script:Why = "the file on the website is bigger than expected, so it wasn't trusted"; return $false
      }
      $in = $resp.GetResponseStream()
      $diskFail = $true
      $fs = New-Object System.IO.FileStream($out, [IO.FileMode]::Append, [IO.FileAccess]::Write, [IO.FileShare]::Read)
      $diskFail = $false
      $buf = New-Object byte[] 1048576
      $left = [long]($to - $from + 1)
      while ($left -gt 0) {
        $n = $in.Read($buf, 0, [int][Math]::Min([long]$buf.Length, $left))
        if ($n -le 0) { break }
        $diskFail = $true; $fs.Write($buf, 0, $n); $diskFail = $false
        $left -= $n
      }
      $diskFail = $true; $fs.Close(); $fs = $null; $diskFail = $false
      Log "  now $(FileLen $out) of $want bytes"
      if ((FileLen $out) -eq $want) { return $true }
    } catch {
      $web = $null; $x = $_.Exception
      while ($x) { if ($x -is [System.Net.WebException]) { $web = $x; break }; $x = $x.InnerException }
      Log "  problem: $($_.Exception.Message)"
      if ($fs) { try { $fs.Dispose() } catch { }; $fs = $null }
      if (Gone) { $script:Why = 'the stick was unplugged; it carries on next time'; return $false }
      if ($diskFail) {
        if (StickFull) {
          Remove-Item -LiteralPath $out -Force -ErrorAction SilentlyContinue
          $script:Why = 'the stick filled up, so the download was stopped and its space given back'; return $false
        }
        $script:Why = "the stick couldn't be written to (it may be locked or failing)"; return $false
      }
      if ($web) {
        $sc = 0
        if ($web.Response) { try { $sc = [int]$web.Response.StatusCode } catch { } }
        $st = [string]$web.Status
        if ($sc -eq 416) { Remove-Item -LiteralPath $out -Force -ErrorAction SilentlyContinue; continue }
        if ($sc -eq 404 -or $sc -eq 410) { $script:Why = "the official website no longer has this file (the stick's list needs an update)"; return $false }
        if ($sc -ge 400 -and $sc -notin @(408, 425, 429, 500, 502, 503, 504)) { $script:Why = "the official website refused the download (error $sc); it will be tried again next time"; return $false }
        if ($sc -eq 0 -and $st -in @('NameResolutionFailure', 'ConnectFailure', 'ProxyNameResolutionFailure')) {
          $script:Why = "the internet connection or the website isn't reachable right now; it carries on next time"; return $false
        }
        if ($st -in @('TrustFailure', 'SecureChannelFailure')) {
          $script:Why = "a secure connection to the website couldn't be made (check this computer's date and time)"; return $false
        }
      }
    } finally {
      if ($fs) { try { $fs.Dispose() } catch { } }
      if ($in) { try { $in.Close() } catch { } }
      if ($resp) { try { $resp.Close() } catch { } }
    }
    if ($script:Wait -gt 0) { Start-Sleep -Seconds $script:Wait }
  }
  $script:Why = 'the download kept breaking off; what was downloaded is kept and it carries on next time'
  return $false
}
function ShaOf([string[]]$files) {
  $sha = [System.Security.Cryptography.SHA256]::Create()
  $buf = New-Object byte[] 1048576
  foreach ($p in $files) {
    $fs = [IO.File]::OpenRead($p)
    try { while (($n = $fs.Read($buf, 0, $buf.Length)) -gt 0) { [void]$sha.TransformBlock($buf, 0, $n, $null, 0) } } finally { $fs.Close() }
  }
  [void]$sha.TransformFinalBlock($buf, 0, 0)
  return (-join ($sha.Hash | ForEach-Object { $_.ToString('x2') }))
}

# ---------- read the list ----------
function LoadList {
  $raw = [IO.File]::ReadAllText($script:ManifestPath, [Text.Encoding]::UTF8)
  $m = $raw | ConvertFrom-Json
  $script:Reserve = 300; if (IsNum $m.reserve_mb) { $script:Reserve = [long]$m.reserve_mb }
  $script:OnlineUrl = 'https://github.com'; if (SafeUrl ([string]$m.online_check)) { $script:OnlineUrl = [string]$m.online_check }
  $items = @(); $i = 0
  foreach ($c in @($m.components)) {
    if ($null -eq $c) { continue }
    $it = [ordered]@{
      Index = $i; Id = [string]$c.id; Name = [string]$c.name; For = [string]$c.needed_for; Pri = 9; Sys = 'any'
      Method = 'files'; Dest = [string]$c.dest; Mirror = [string]$c.mirror; Age = 7; Min = 0; Size = [long]0
      Bad = ''; State = ''; Note = ''; Act = ''; Need = [long]0; Files = @()
    }
    if (-not $it.Name) { $it.Name = $it.Id }
    if (IsNum $c.priority) { $it.Pri = [int]$c.priority }
    if ($c.systems) { $it.Sys = (@($c.systems) -join ',') }
    if ($c.method) { $it.Method = [string]$c.method }
    if (IsNum $c.max_age_days) { $it.Age = [int]$c.max_age_days }
    if (IsNum $c.min_stick_gb) { $it.Min = [int]$c.min_stick_gb }
    if (IsNum $c.size) { $it.Size = [long]$c.size }
    if ($it.Id -notmatch '^[a-z0-9-]+$') { $it.Bad = 'its name in the list is not valid' }
    if ($it.Method -eq 'freshclam') {
      if (-not (SafeRel $it.Dest)) { $it.Bad = 'its folder in the list is not allowed' }
      if ($it.Mirror -and $it.Mirror -ne 'database.clamav.net' -and $it.Mirror -notmatch '^http://(127\.0\.0\.1|localhost):') { $it.Bad = "its download server in the list is not ClamAV's" }
    } elseif ($it.Method -ne 'files') { $it.Bad = "the list asks for a download method this stick doesn't know" }
    elseif (@($c.files).Count -eq 0 -or $null -eq $c.files) { $it.Bad = 'the list has no files for it' }
    $files = @()
    foreach ($f in @($c.files)) {
      if ($null -eq $f) { continue }
      $fe = [ordered]@{ Url = [string]$f.url; Save = [string]$f.save_as; Size = [long]0; Sha = ([string]$f.sha256).ToLower()
        Unpack = [string]$f.unpack; Into = [string]$f.into; Strip = ("$($f.strip)" -eq '1' -or $f.strip -eq $true)
        USize = [long]0; Check = [string]$f.check; Big = [string]$f.over_4gb; Split = $false }
      $why = ''
      if (-not (SafeUrl $fe.Url)) { $why = 'a download address in the list is not a secure official one' }
      if ((IsNum $f.size) -and [long]$f.size -gt 0) { $fe.Size = [long]$f.size } else { $why = 'a file in the list has no size' }
      if ($fe.Sha -notmatch '^[0-9a-f]{64}$') { $why = 'a file in the list has no checksum' }
      if ($fe.Unpack -eq 'zip') {
        if (-not (SafeInto $fe.Into)) { $why = 'a folder in the list is not allowed' }
        if ($fe.Check -and -not (SafeRel $fe.Check)) { $why = 'a folder in the list is not allowed' }
        if (IsNum $f.unpacked_size) { $fe.USize = [long]$f.unpacked_size } else { $fe.USize = 3 * $fe.Size }
      } elseif ($fe.Unpack) { $why = "the list asks for an unpacking method this stick doesn't know" }
      elseif (-not (SafeRel $fe.Save)) { $why = 'a place on the stick in the list is not allowed' }
      if ($why -and -not $it.Bad) { $it.Bad = $why }
      $files += , $fe
    }
    $it.Files = $files
    $items += , $it
    $i++
  }
  return , $items
}

# ---------- what's already there ----------
function PartName($it, $fe) { return [IO.Path]::Combine($script:Work, 'partial', ($it.Id + '-' + $fe.Sha.Substring(0, 16))) }
function PieceCount($fe) { return [long][Math]::Ceiling($fe.Size / [double]$script:Piece) }
function PiecesPresent($fe) {
  $base = OnStick $fe.Save
  if (-not (Test-Path -LiteralPath ($base + '.001'))) { return $false }
  $tot = [long]0
  for ($k = 1; $k -le (PieceCount $fe); $k++) { $p = $base + ('.{0:000}' -f $k); if (-not (Test-Path -LiteralPath $p)) { return $false }; $tot += FileLen $p }
  return ($tot -eq $fe.Size)
}
function FilePresent($fe) {
  if ($fe.Unpack -eq 'zip') {
    if ($fe.Check) { return (Test-Path -LiteralPath (OnStick $fe.Check)) }
    $d = OnStick $fe.Into
    return ((Test-Path -LiteralPath $d -PathType Container) -and @(Get-ChildItem -LiteralPath $d -Force).Count -gt 0)
  }
  $p = OnStick $fe.Save
  # a file already there counts, whatever its size: it may be a newer version that came with the stick (the phone zip
  # carries the latest app), and putting the list's older one over it would undo that. Only empty files are refilled.
  if ((FileLen $p) -gt 0) { return $true }
  return (PiecesPresent $fe)
}
function PartialHave($it, $fe) {
  $p = PartName $it $fe; $tot = FileLen $p
  for ($k = 1; $k -le 999; $k++) { $q = $p + ('.{0:000}' -f $k); if (-not (Test-Path -LiteralPath $q)) { break }; $tot += FileLen $q }
  return $tot
}
function DefsState($it) {
  $d = OnStick $it.Dest
  $hasMain = (Test-Path -LiteralPath (Join-Path $d 'main.cvd')) -or (Test-Path -LiteralPath (Join-Path $d 'main.cld'))
  $hasDaily = (Test-Path -LiteralPath (Join-Path $d 'daily.cvd')) -or (Test-Path -LiteralPath (Join-Path $d 'daily.cld'))
  if (-not ($hasMain -and $hasDaily)) { return 'missing' }
  $t = [DateTime]::MinValue
  foreach ($f in @((Join-Path $d 'daily.cvd'), (Join-Path $d 'daily.cld'), (Join-Path $script:Work 'definitions-checked'))) {
    if (Test-Path -LiteralPath $f) { $m = (Get-Item -LiteralPath $f -Force).LastWriteTime; if ($m -gt $t) { $t = $m } }
  }
  if (((Get-Date) - $t).TotalDays -ge $it.Age) { return 'stale' }
  return 'ready'
}
function HostRank($it) { if ((',' + $it.Sys + ',') -match (',(any|' + $HostKind + '),')) { return 0 }; return 1 }

function Survey($items) {
  foreach ($it in $items) {
    if ($it.Bad) { $it.State = 'broken'; $it.Note = "Can't be added: $($it.Bad)." }
    elseif ($it.Method -eq 'freshclam') { $it.State = DefsState $it }
    else {
      $it.State = 'ready'
      foreach ($fe in $it.Files) { if (-not (FilePresent $fe)) { $it.State = 'missing' } }
    }
    $nf = [IO.Path]::Combine($script:Work, 'notes', $it.Id)
    if ($it.State -eq 'missing' -or $it.State -eq 'stale') {
      if (Test-Path -LiteralPath $nf) { $it.Note = 'Last try: ' + (@(Get-Content -LiteralPath $nf -Encoding UTF8)[0]) }
    } elseif ($it.State -ne 'broken' -and (Test-Path -LiteralPath $nf)) { Remove-Item -LiteralPath $nf -Force -ErrorAction SilentlyContinue }
  }
  $sel = @($items | Where-Object { -not $Only -or $_.Id -eq $Only })
  return , @($sel | Sort-Object @{ Expression = { $_.Pri } }, @{ Expression = { HostRank $_ } }, @{ Expression = { $_.Index } })
}

function Plan($order) {
  $free = [long]$script:Space.Free - [long](EnvOr 'UNBRICK_RESERVE_MB' $script:Reserve) * 1000000
  foreach ($it in $order) {
    $it.Act = 'none'
    if ($it.State -ne 'missing' -and $it.State -ne 'stale') { continue }
    if ($it.Min -gt 0 -and $script:Total -lt ([long]$it.Min * 900000000)) { $it.Act = 'skip'; $it.Note = "Left off: only for sticks of $($it.Min) GB or more."; continue }
    $need = [long]0; $keep = [long]0
    if ($it.Method -eq 'freshclam') {
      $need = $it.Size; if ($it.State -eq 'stale') { $need = [long]($need / 4) }; $keep = $need
    } else {
      $big = $false
      foreach ($fe in $it.Files) {
        if (FilePresent $fe) { continue }
        $fe.Split = $false
        if ($script:IsFat -and $fe.Unpack -ne 'zip' -and $fe.Size -gt $script:FatLimit) { if ($fe.Big -eq 'split') { $fe.Split = $true } else { $big = $true } }
        $need += $fe.Size - (PartialHave $it $fe) + $fe.USize
        if ($fe.Unpack -eq 'zip') { $keep += $fe.USize } else { $keep += $fe.Size }
      }
      if ($big) { $it.Act = 'skip'; $it.Note = "Left off: a file in it is bigger than 4 GB, which this stick's format ($($script:FsName)) can't hold."; continue }
    }
    $it.Need = $need
    if ($need -gt $free) {
      $it.Act = 'skip'
      if ($free -gt 0) { $it.Note = "Left off: not enough room on the stick (needs $(Human $need), $(Human $free) free)." } else { $it.Note = 'Left off: the stick is full.' }
      continue
    }
    $it.Act = 'fetch'; $free -= $keep
  }
}

# ---------- status for the app, report for people ----------
$script:Running = $false; $script:Online = 'unknown'
function StateWord([string]$s) {
  switch ($s) { 'ready' { 'Ready' } 'done' { 'Ready' } 'stale' { 'Old' } 'working' { 'Getting' } 'failed' { 'Not yet' } 'broken' { 'Problem' } default { 'Missing' } }
}
function WriteStatus($order) {
  if (-not $script:CanWrite) { return }
  try {
    $sp = StickSpace
    $list = @()
    foreach ($it in $order) {
      $sz = $it.Size; if ($it.Method -eq 'files') { $sz = [long]0; foreach ($fe in $it.Files) { $sz += $fe.Size } }
      $st = $it.State; if (-not $st) { $st = 'missing' }
      $list += , ([ordered]@{ id = $it.Id; name = $it.Name; priority = $it.Pri; state = $st; size = $sz; needed_for = $it.For; note = $it.Note })
    }
    $obj = [ordered]@{ updated = (Get-Date -Format 'yyyy-MM-ddTHH:mm:ss'); running = $script:Running; online = $script:Online; host = $HostKind
      stick = [ordered]@{ total = $script:Total; free = $sp.Free; format = $script:FsName }; items = $list }
    WriteText $script:StatusFile (ConvertTo-Json $obj -Depth 5 -Compress)
    $nl = [Environment]::NewLine
    $sb = New-Object System.Text.StringBuilder
    $where = 'a Windows PC'; if ($HostKind -eq 'mac') { $where = 'a Mac' } elseif ($HostKind -eq 'linux') { $where = 'a Linux computer' }
    [void]$sb.Append("Unbrick: extras on this stick ($(Get-Date -Format 'dd MMM yyyy HH:mm'), checked on $where)$nl$nl")
    $missing = 0
    foreach ($it in $order) { if ($it.State -eq 'ready' -or $it.State -eq 'done') { [void]$sb.Append(('  {0,-9} {1}' -f 'Ready', $it.Name) + $nl) } }
    foreach ($it in $order) {
      if ($it.State -eq 'ready' -or $it.State -eq 'done') { continue }
      $missing++
      $line = '  {0,-9} {1}' -f (StateWord $it.State), $it.Name
      if ($it.For) { $line += ", for $($it.For)" }
      [void]$sb.Append($line + $nl)
      if ($it.Note) { [void]$sb.Append("            $($it.Note)$nl") }
    }
    [void]$sb.Append($nl)
    if ($missing -eq 0) { [void]$sb.Append("Everything is on the stick.$nl") }
    else {
      [void]$sb.Append("Repairs work without these; only the parts named above wait for them.$nl")
      if ($script:Online -eq 'no') { [void]$sb.Append("Connect this computer to the internet and start Unbrick again to add them.$nl") }
      if ($script:Running) { [void]$sb.Append("Still downloading in the background. If the computer says the stick is in use when you eject it, that's this download: stop it first (finish-stick stop), or wait. It carries on next time.$nl") }
    }
    [void]$sb.Append("Stick: $(Human $sp.Free) free of $(Human $script:Total) ($($script:FsName)).$nl")
    WriteText $script:ReportFile $sb.ToString()
  } catch { Log "status: $($_.Exception.Message)" }
}

# ---------- putting files in place ----------
function UnpackZip($it, $fe, [string]$zip) {
  $stage = [IO.Path]::Combine($script:Work, 'unpack', $it.Id)
  if (Test-Path -LiteralPath $stage) { Remove-Item -LiteralPath $stage -Recurse -Force }
  [void](New-Item -ItemType Directory -Path $stage -Force)
  try { Add-Type -AssemblyName System.IO.Compression.FileSystem -ErrorAction Stop } catch { }
  $za = $null
  try {
    $za = [System.IO.Compression.ZipFile]::OpenRead($zip)
    $root = [IO.Path]::GetFullPath($stage).TrimEnd([char]$Sep) + $Sep
    foreach ($e in $za.Entries) {
      $n = $e.FullName
      if ($n.StartsWith('/') -or $n.StartsWith('\') -or $n -match '(^|[/\\])\.\.([/\\]|$)' -or $n -match '^[A-Za-z]:') {
        $za.Dispose(); $za = $null
        Remove-Item -LiteralPath $zip -Force -ErrorAction SilentlyContinue; Remove-Item -LiteralPath $stage -Recurse -Force -ErrorAction SilentlyContinue
        $script:Why = 'the downloaded archive contains unsafe file names, so it was not unpacked'; return $false
      }
    }
    foreach ($e in $za.Entries) {
      $target = [IO.Path]::GetFullPath([IO.Path]::Combine($stage, ($e.FullName -replace '[/\\]', [string]$Sep)))
      if (-not $target.StartsWith($root)) { continue }
      if ($e.FullName.EndsWith('/') -or $e.FullName.EndsWith('\')) { [void](New-Item -ItemType Directory -Path $target -Force); continue }
      $dir = [IO.Path]::GetDirectoryName($target)
      if (-not (Test-Path -LiteralPath $dir)) { [void](New-Item -ItemType Directory -Path $dir -Force) }
      [System.IO.Compression.ZipFileExtensions]::ExtractToFile($e, $target, $true)
    }
  } catch {
    Log "unpack: $($_.Exception.Message)"
    if ($za) { $za.Dispose(); $za = $null }
    Remove-Item -LiteralPath $stage -Recurse -Force -ErrorAction SilentlyContinue
    $script:Why = "it couldn't be unpacked (the stick may be full)"; return $false
  } finally { if ($za) { $za.Dispose() } }
  $src = $stage
  if ($fe.Strip) {
    $top = @(Get-ChildItem -LiteralPath $stage -Force | Where-Object { -not $_.Name.StartsWith('._') })
    if ($top.Count -eq 1 -and $top[0].PSIsContainer) { $src = $top[0].FullName }
  }
  $dest = OnStick $fe.Into
  try {
    $parent = [IO.Path]::GetDirectoryName($dest)
    if (-not (Test-Path -LiteralPath $parent)) { [void](New-Item -ItemType Directory -Path $parent -Force) }
    if (Test-Path -LiteralPath $dest) { Remove-Item -LiteralPath $dest -Recurse -Force }
    Move-Item -LiteralPath $src -Destination $dest -Force
  } catch {
    Log "place: $($_.Exception.Message)"
    Remove-Item -LiteralPath $stage -Recurse -Force -ErrorAction SilentlyContinue
    $script:Why = "it couldn't be put in place on the stick"; return $false
  }
  Remove-Item -LiteralPath $stage -Recurse -Force -ErrorAction SilentlyContinue
  Remove-Item -LiteralPath $zip -Force -ErrorAction SilentlyContinue
  RecordUnpacked $it $fe
  return $true
}
function RecordUnpacked($it, $fe) {
  # fingerprints of what an archive unpacked, so selfcheck.py can tell them from files added later (same layout as the Mac/Linux one)
  try {
    $dir = Join-Path $script:Work 'unpacked'
    if (-not (Test-Path -LiteralPath $dir)) { [void](New-Item -ItemType Directory -Path $dir -Force) }
    $list = Join-Path $dir ([IO.Path]::GetFileName((PartName $it $fe)) + '.sha256')
    $root = OnStick $fe.Into
    $sb = New-Object System.Text.StringBuilder
    foreach ($f in @(Get-ChildItem -LiteralPath $root -Recurse -Force -File -ErrorAction SilentlyContinue | Where-Object { -not $_.Name.StartsWith('._') })) {
      $rel = $fe.Into + '/' + ($f.FullName.Substring($root.Length).TrimStart([char]$Sep) -replace '\\', '/')
      [void]$sb.Append((ShaOf @($f.FullName)) + '  ' + $rel + "`n")
    }
    WriteText $list $sb.ToString()
  } catch { Log "record: $($_.Exception.Message)" }
}
function Place($it, $fe) {
  $p = PartName $it $fe
  if ($fe.Unpack -eq 'zip') { return (UnpackZip $it $fe $p) }
  $d = OnStick $fe.Save
  try {
    $dir = [IO.Path]::GetDirectoryName($d)
    if (-not (Test-Path -LiteralPath $dir)) { [void](New-Item -ItemType Directory -Path $dir -Force) }
    if ($fe.Split) {
      $n = PieceCount $fe; $names = @()
      for ($k = 1; $k -le $n; $k++) {
        $suffix = '.{0:000}' -f $k
        if (Test-Path -LiteralPath ($d + $suffix)) { Remove-Item -LiteralPath ($d + $suffix) -Force }
        Move-Item -LiteralPath ($p + $suffix) -Destination ($d + $suffix) -Force
        $names += ('"' + [IO.Path]::GetFileName($d) + $suffix + '"')
      }
      $b = [IO.Path]::GetFileName($d); $nl = [Environment]::NewLine
      WriteText ($d + '.pieces.txt') ("$b was too big for this stick's format (FAT32 holds files up to 4 GB), so it is stored in $n pieces.$nl" +
        "To use it, join the pieces on a computer with room:$nl" +
        "  Mac or Linux:  cat `"$b`".0* > `"$b`"$nl" +
        "  Windows:       copy /b $($names -join '+') `"$b`"$nl")
      return $true
    }
    if (Test-Path -LiteralPath $d) { Remove-Item -LiteralPath $d -Force }
    Move-Item -LiteralPath $p -Destination $d -Force
    return $true
  } catch { Log "place: $($_.Exception.Message)"; $script:Why = "it couldn't be put in place on the stick"; return $false }
}
function GetFile($it, $fe) {
  $p = PartName $it $fe
  for ($round = 1; $round -le 2; $round++) {
    $script:Why = ''
    if ($fe.Split) {
      if ((PartialHave $it $fe) -eq 0) {   # will the website send pieces at all?
        $ok = $false
        try {
          $req = [System.Net.HttpWebRequest]::Create($fe.Url); $req.UserAgent = 'Unbrick-stick'; $req.Timeout = 20000; $req.AddRange([long]0, [long]0)
          $r = $req.GetResponse(); $ok = ([int]$r.StatusCode -eq 206); $r.Close()
        } catch { Log "range check: $($_.Exception.Message)" }
        if (-not $ok) { $script:Why = "it's too big for this stick's format in one piece, and the website won't send it in pieces"; return $false }
      }
      $n = PieceCount $fe; $parts = @()
      for ($k = 1; $k -le $n; $k++) {
        $start = [long]($k - 1) * $script:Piece; $len = [long]$script:Piece
        if ($start + $len -gt $fe.Size) { $len = $fe.Size - $start }
        $q = $p + ('.{0:000}' -f $k)
        if (-not (Grab $fe.Url $q $len $start)) { return $false }
        $parts += $q
      }
      if ((ShaOf $parts) -eq $fe.Sha) { return (Place $it $fe) }
      foreach ($q in $parts) { Remove-Item -LiteralPath $q -Force -ErrorAction SilentlyContinue }
    } else {
      if (-not (Grab $fe.Url $p $fe.Size -1)) { return $false }
      if ((ShaOf @($p)) -eq $fe.Sha) { return (Place $it $fe) }
      Remove-Item -LiteralPath $p -Force -ErrorAction SilentlyContinue
    }
    Log "  checksum mismatch for $($fe.Url) (round $round)"
    $script:Why = 'the download arrived damaged twice, so it was thrown away; it will be tried again next time'
  }
  return $false
}
function GetDefinitions($it) {
  # The virus definitions change every day: ClamAV's own updater fetches them and checks their digital signature.
  $fc = EnvOr 'UNBRICK_FRESHCLAM' ''
  if (-not $fc) {
    $home_ = OnStick 'Tools/Windows/clamav'
    $exe = Join-Path $home_ 'freshclam.exe'
    if (Test-Path -LiteralPath $exe) {
      $fc = $exe
      foreach ($c in @((Join-Path $home_ 'certs'), (Join-Path (Join-Path $home_ 'etc') 'certs'))) { if (Test-Path -LiteralPath $c) { $env:CVD_CERTS_DIR = $c; break } }
    } else {
      $cmd = Get-Command freshclam -ErrorAction SilentlyContinue
      if ($cmd) { $fc = $cmd.Source }
    }
  }
  if (-not $fc) { $script:Why = "the stick's virus scanner for Windows is missing, so they'll be fetched on another computer"; return $false }
  $db = OnStick $it.Dest
  try { if (-not (Test-Path -LiteralPath $db)) { [void](New-Item -ItemType Directory -Path $db -Force) } } catch { $script:Why = "the stick couldn't be written to"; return $false }
  $conf = Join-Path $script:Work 'freshclam.conf'; $out = Join-Path $script:Work 'freshclam.out'; $err = Join-Path $script:Work 'freshclam.err'
  $lines = @("DatabaseDirectory $db")
  if ($it.Mirror -match '^http://') { $lines += "PrivateMirror $($it.Mirror)" } else { $lines += 'DatabaseMirror database.clamav.net' }
  if (-not $OnWindows) { $lines += "DatabaseOwner $([Environment]::UserName)" }
  $lines += 'ConnectTimeout 30'; $lines += 'MaxAttempts 3'
  [IO.File]::WriteAllText($conf, (($lines -join "`n") + "`n"), $NoBom)   # no byte-order mark: freshclam can't read one
  $rc = -1; $timedOut = $false
  try {
    $p = Start-Process -FilePath $fc -ArgumentList @("--config-file=`"$conf`"", '--stdout') -NoNewWindow -PassThru -RedirectStandardOutput $out -RedirectStandardError $err
    $null = $p.Handle
    if (-not $p.WaitForExit(1800000)) { $timedOut = $true; try { $p.Kill() } catch { } }
    else { $p.WaitForExit(); $rc = $p.ExitCode }
  } catch { Log "freshclam: $($_.Exception.Message)"; $script:Why = "ClamAV's updater couldn't start on this computer"; return $false }
  $text = ''
  foreach ($f in @($out, $err)) { if (Test-Path -LiteralPath $f) { $text += [IO.File]::ReadAllText($f); Remove-Item -LiteralPath $f -Force -ErrorAction SilentlyContinue } }
  Log $text
  if ($rc -eq 0 -or $rc -eq 1) { [IO.File]::WriteAllText((Join-Path $script:Work 'definitions-checked'), '', $NoBom); return $true }
  if ($timedOut) { $script:Why = 'the download took too long and was stopped; it carries on next time' }
  elseif ($text -match '(?i)cool-down|429|rate limit|too many') { $script:Why = "ClamAV's server asked us to wait; they'll be fetched in a few hours" }
  elseif ($text -match "(?i)resolve|can't connect|connection|timeout|timed out|no servers") { $script:Why = "ClamAV's server isn't reachable right now; it carries on next time" }
  elseif ($text -match "(?i)space|can't create|can't write|permission|read-only") { $script:Why = "they couldn't be saved on the stick (full or locked?)" }
  else { $script:Why = "ClamAV's updater couldn't fetch them right now; it will try again next time" }
  return $false
}

# ---------- one at a time ----------
function UnixNow { return [long]([DateTime]::UtcNow - (New-Object DateTime 1970, 1, 1, 0, 0, 0, ([DateTimeKind]::Utc))).TotalSeconds }
function MachineId { $h = [System.Security.Cryptography.SHA256]::Create().ComputeHash($NoBom.GetBytes([Environment]::MachineName)); return (-join ($h[0..5] | ForEach-Object { $_.ToString('x2') })) }
function LockOwnerAlive {
  $L = Join-Path $script:Work 'lock'
  if (-not (Test-Path -LiteralPath $L)) { return $false }
  $o = Join-Path $L 'owner'
  if (-not (Test-Path -LiteralPath $o)) { return (((Get-Date) - (Get-Item -LiteralPath $L -Force).LastWriteTime).TotalSeconds -lt 30) }
  $parts = ([IO.File]::ReadAllText($o)).Trim() -split '\s+'
  if ($parts.Count -lt 3 -or $parts[2] -ne (MachineId)) { return $false }
  $age = (UnixNow) - [long]$parts[1]
  if ($age -ge 43200) { return $false }
  return ($null -ne (Get-Process -Id ([int]$parts[0]) -ErrorAction SilentlyContinue))
}
function RemoveLock {
  # file by file: on a FAT32 stick a Mac keeps "._" side files that vanish with their file, which upsets a recursive delete
  $L = Join-Path $script:Work 'lock'
  for ($i = 0; $i -lt 3 -and (Test-Path -LiteralPath $L); $i++) {
    foreach ($f in @(Get-ChildItem -LiteralPath $L -Force -ErrorAction SilentlyContinue)) { Remove-Item -LiteralPath $f.FullName -Force -ErrorAction SilentlyContinue }
    try { [IO.Directory]::Delete($L, $true) } catch { }
  }
}
function TakeLock {
  $L = Join-Path $script:Work 'lock'
  if (Test-Path -LiteralPath $L) {
    if (LockOwnerAlive) { return $false }
    RemoveLock
  }
  try { [void](New-Item -ItemType Directory -Path $L -ErrorAction Stop) } catch { return $false }
  [IO.File]::WriteAllText((Join-Path $L 'owner'), "$PID $((UnixNow)) $(MachineId)`n", $NoBom)
  $script:Locked = $true
  return $true
}

function StopFetch {
  # stop a download running in the background on this computer, so the stick can be ejected; it carries on next time
  $L = Join-Path $script:Work 'lock'; $o = Join-Path $L 'owner'
  $proc = $null
  if (Test-Path -LiteralPath $o) {
    $parts = ([IO.File]::ReadAllText($o)).Trim() -split '\s+'
    if ($parts.Count -ge 3 -and $parts[2] -eq (MachineId) -and (IsNum $parts[0])) {
      $proc = Get-Process -Id ([int]$parts[0]) -ErrorAction SilentlyContinue
      if ($proc -and $proc.ProcessName -notmatch '^(powershell|pwsh)$') { $proc = $null }   # that number now belongs to something else
    }
  }
  if (-not $proc) { Say 'Nothing is downloading in the background.'; return }
  try { Stop-Process -Id $proc.Id -Force -ErrorAction Stop } catch {
    Log "stop: $($_.Exception.Message)"
    Say "The background download couldn't be stopped from here (the administrator started it). It's safe to wait for it."; return
  }
  try { [void]$proc.WaitForExit(10000) } catch { }
  RemoveLock
  Say 'Stopped the background download. The stick can be ejected now; it carries on next time.'
}
function IsOnline {
  try {
    $req = [System.Net.HttpWebRequest]::Create($script:OnlineUrl)
    $req.Method = 'HEAD'; $req.Timeout = 10000; $req.UserAgent = 'Unbrick-stick'
    $r = $req.GetResponse(); $r.Close(); return $true
  } catch [System.Net.WebException] {
    if ($_.Exception.Response) { return $true }   # the website answered, even if with an error
    Log "online check: $($_.Exception.Message)"; return $false
  } catch { Log "online check: $($_.Exception.Message)"; return $false }
}

# ---------- go ----------
function Main {
  if ($Command -notin @('status', 'plan', 'fetch', 'stop')) { Say "Unknown choice: $Command. Use: status, plan, fetch [-Background], or stop"; return }
  if ($Background) { $script:Cmd = 'fetch' } else { $script:Cmd = $Command }
  if (-not $Stick) { $Stick = EnvOr 'UNBRICK_STICK' (Split-Path -Parent $PSScriptRoot) }
  try { $script:StickPath = (Resolve-Path -LiteralPath $Stick).ProviderPath.TrimEnd([char]$Sep); if ($script:StickPath -match '^[A-Za-z]:$') { $script:StickPath += $Sep } } catch { $script:StickPath = '' }
  if (-not $script:StickPath -or -not (Test-Path -LiteralPath (Join-Path $script:StickPath 'ScanAndFix'))) {
    Say "This doesn't look like an Unbrick stick (there's no ScanAndFix folder), so nothing was checked."; return
  }
  if ($Manifest) { $script:ManifestPath = $Manifest } else { $script:ManifestPath = OnStick 'ScanAndFix/components.json' }
  try { [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12 } catch { }

  $script:Work = OnStick '.unbrick-finish'; $script:CanWrite = $true; $script:TmpWork = $null
  try {
    [void](New-Item -ItemType Directory -Path (Join-Path $script:Work 'partial') -Force)
    $probe = Join-Path $script:Work '.w'; [IO.File]::WriteAllText($probe, ''); Remove-Item -LiteralPath $probe -Force
    try { (Get-Item -LiteralPath $script:Work -Force).Attributes = 'Hidden,Directory' } catch { }
  } catch {
    $script:CanWrite = $false
    $script:TmpWork = Join-Path ([IO.Path]::GetTempPath()) ('unbrick-finish-' + [Guid]::NewGuid().ToString('N').Substring(0, 8))
    [void](New-Item -ItemType Directory -Path $script:TmpWork -Force); $script:Work = $script:TmpWork
  }
  $script:LogFile = Join-Path $script:Work 'log.txt'
  if ((FileLen $script:LogFile) -gt 2000000) { Move-Item -LiteralPath $script:LogFile -Destination ($script:LogFile + '.old') -Force -ErrorAction SilentlyContinue }
  Log "---- $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') $($script:Cmd) on $HostKind (PowerShell $($PSVersionTable.PSVersion))"
  $rdir = OnStick 'Reports'
  try { if (-not (Test-Path -LiteralPath $rdir)) { [void](New-Item -ItemType Directory -Path $rdir -Force) } } catch { }
  $script:ReportFile = Join-Path $rdir 'stick-finishing.txt'; if (-not $script:CanWrite) { $script:ReportFile = Join-Path $script:Work 'stick-finishing.txt' }
  $script:StatusFile = Join-Path $script:Work 'status.json'
  if ($script:Cmd -eq 'stop') { StopFetch; $script:Cmd = 'status'; $script:Quiet = $true }

  $script:Space = StickSpace
  $script:Total = [long](EnvOr 'UNBRICK_STICK_BYTES' $script:Space.Total)
  $fs = EnvOr 'UNBRICK_FS' $script:Space.Format
  $script:IsFat = ($fs -match '^(?i)(fat|fat12|fat16|fat32|msdos|msdosfs|vfat)$')
  $script:FsName = $fs; if ($script:IsFat) { $script:FsName = 'FAT32' } elseif ($fs -match '^(?i)exfat$') { $script:FsName = 'exFAT' }
  $script:FatLimit = [long](EnvOr 'UNBRICK_FAT_LIMIT' 4294967295)
  $script:Piece = $script:FatLimit - ($script:FatLimit % 1048576); if ($script:Piece -le 0) { $script:Piece = $script:FatLimit }

  try { $items = LoadList } catch {
    Log "list: $($_.Exception.Message)"
    Say "The stick's list of extras (ScanAndFix\components.json) can't be read, so nothing was added. Repairs still work."; return
  }
  if ($Only -and -not ($items | Where-Object { $_.Id -eq $Only })) { Say "There's no extra called `"$Only`" in the stick's list."; return }
  $order = Survey $items
  Plan $order
  $todo = @($order | Where-Object { $_.Act -eq 'fetch' })
  $nothing = {
    $n = @($order | Where-Object { $_.Act -eq 'skip' }).Count
    if ($n -eq 0) { Say 'Nothing to download: everything is already on the stick.' }
    else { Say "Nothing to download now. $n extra(s) can't go on this stick (too little room, or too big for its format); Reports\stick-finishing.txt says which." }
  }

  if ($script:Cmd -ne 'fetch') {
    Say 'Unbrick extras on this stick:'
    foreach ($it in $order) {
      if ($it.State -eq 'ready') { Say "  Ready      $($it.Name)"; continue }
      if ($it.Act -eq 'fetch') { $extra = ''; if ($it.State -eq 'stale') { $extra = ', an update' }; Say "  To get     $($it.Name) ($(Human $it.Need))$extra"; if ($it.Note) { Say "             $($it.Note)" }; continue }
      Say ('  {0,-10} {1}' -f (StateWord $it.State), $it.Name)
      if ($it.Note) { Say "             $($it.Note)" }
    }
    Say "  Stick: $(Human $script:Space.Free) free of $(Human $script:Total) ($($script:FsName))."
    if ($script:Cmd -eq 'plan' -and $todo.Count -eq 0) { Say '  Nothing to download now.' }
    if ($script:Cmd -eq 'status' -and $todo.Count -gt 0) { Say "  To add them: powershell -ExecutionPolicy Bypass -File `"$PSCommandPath`" fetch" }
    WriteStatus $order; return
  }
  if (-not $script:CanWrite) { Say "The stick can't be written to (it may be locked or full), so nothing can be added. Repairs still run."; return }
  if ($todo.Count -eq 0) { WriteStatus $order; & $nothing; return }

  if ($Background) {   # hand over to a hidden, low-priority copy and return at once, so repairs start now
    if (LockOwnerAlive) { Say 'The stick is already fetching its extras in the background.'; return }
    $exe = (Get-Process -Id $PID).Path
    $a = @('-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass')
    if ($OnWindows) { $a += @('-WindowStyle', 'Hidden') }
    $sp = $script:StickPath -replace '\\$', '\\'   # "E:\" in quotes would swallow the closing quote and the rest of the line
    $a += @('-File', "`"$PSCommandPath`"", 'fetch', '-Quiet', '-Stick', "`"$sp`"", '-Manifest', "`"$($script:ManifestPath)`"")
    if ($Only) { $a += @('-Only', $Only) }
    if ($OnWindows) { $p = Start-Process -FilePath $exe -ArgumentList $a -WindowStyle Hidden -PassThru }
    else { $p = Start-Process -FilePath $exe -ArgumentList $a -PassThru -RedirectStandardOutput (Join-Path $script:Work 'background.out') -RedirectStandardError (Join-Path $script:Work 'background.err') }
    try { $p.PriorityClass = [Diagnostics.ProcessPriorityClass]::BelowNormal } catch { }
    Say 'Missing extras are being downloaded in the background. Repairs can start now; they use the new files next time.'
    return
  }

  if (-not (TakeLock)) { Say 'The stick is already fetching its extras (another window is doing it).'; return }
  # look again now that this copy has the stick to itself: another copy may have finished some of it meanwhile
  $order = Survey $items; Plan $order
  $todo = @($order | Where-Object { $_.Act -eq 'fetch' })
  if ($todo.Count -eq 0) { WriteStatus $order; & $nothing; return }
  # partial downloads left by an older list are of no use any more
  $keep = @{}
  foreach ($it in $items) { foreach ($fe in $it.Files) { if ($fe.Sha.Length -ge 16) { $keep[[IO.Path]::GetFileName((PartName $it $fe))] = 1 } } }
  foreach ($f in @(Get-ChildItem -LiteralPath (Join-Path $script:Work 'partial') -Force -ErrorAction SilentlyContinue)) {
    $base = $f.Name -replace '\.[0-9]{3}$', ''
    if (-not $keep.ContainsKey($base)) { Remove-Item -LiteralPath $f.FullName -Force -ErrorAction SilentlyContinue }
  }

  if (IsOnline) { $script:Online = 'yes' } else { $script:Online = 'no' }
  if ($script:Online -eq 'no') {
    foreach ($it in $todo) { $it.Note = 'Needs the internet.' }
    WriteStatus $order
    Say "No internet connection, so nothing was downloaded. Repairs still run with what's on the stick."
    Say 'Missing for now:'
    foreach ($it in $todo) { $f = ''; if ($it.For) { $f = " (for $($it.For))" }; Say "  - $($it.Name)$f" }
    return
  }

  $script:Running = $true
  $script:Order = $order
  Say "Getting what's missing, most important first. Repairs don't wait for this."
  $nOk = 0; $nBad = 0
  foreach ($it in $todo) {
    if (Gone) { Say 'The stick was unplugged, so the download stopped. It carries on next time.'; return }
    $it.State = 'working'; $it.Note = ''; WriteStatus $order
    Say "  $($it.Name) ($(Human $it.Need))..."
    $ok = $true; $script:Why = ''
    if ($it.Method -eq 'freshclam') { $ok = GetDefinitions $it }
    else { foreach ($fe in $it.Files) { if (-not (FilePresent $fe)) { if (-not (GetFile $it $fe)) { $ok = $false; break } } } }
    if (Gone) { continue }   # the check at the top of the loop, or after it, says so
    $nf = [IO.Path]::Combine($script:Work, 'notes', $it.Id)
    if ($ok) {
      $it.State = 'done'; $it.Note = 'Downloaded and checked.'; $nOk++; Say '    done, checked'
      Remove-Item -LiteralPath $nf -Force -ErrorAction SilentlyContinue
    } else {
      $it.State = 'failed'; $it.Note = "Not added yet: $($script:Why)."; $nBad++; Say "    not added yet: $($script:Why)"
      try { [void](New-Item -ItemType Directory -Path (Split-Path -Parent $nf) -Force); [IO.File]::WriteAllText($nf, "$($script:Why) ($(Get-Date -Format 'dd MMM HH:mm')).`n", $NoBom) } catch { }
    }
    WriteStatus $order
  }
  if (Gone) { Say 'The stick was unplugged, so the download stopped. It carries on next time.'; return }
  $script:Running = $false; WriteStatus $order
  $more = ''; if ($nBad -gt 0) { $more = ", $nBad to try again next time" }
  Say "Finished: $nOk added$more. Details: Reports\stick-finishing.txt"
}

$script:Locked = $false
try { Main }
catch {
  Log "unexpected: $($_.Exception.Message) $($_.InvocationInfo.PositionMessage)"
  Say "Something unexpected stopped the stick from fetching its extras. Repairs still work; it tries again next time."
  if ($script:Order) {
    foreach ($it in $script:Order) { if ($it.State -eq 'working') { $it.State = 'failed'; $it.Note = "Stopped part-way; it carries on next time." } }
    $script:Running = $false; WriteStatus $script:Order
  }
}
finally {
  if ($script:Locked) { RemoveLock }
  if ($script:TmpWork) { Remove-Item -LiteralPath $script:TmpWork -Recurse -Force -ErrorAction SilentlyContinue }
}
exit 0
