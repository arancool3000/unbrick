<#
  Unbrick apps fixer for Windows: everyday app and feature repairs. Windows PowerShell 5.1.

    powershell -NoProfile -ExecutionPolicy Bypass -File apps-windows.ps1 [-Mode auto|scan|ask] [-Only a,b] [-Force a,b] [-NoReport]
    powershell -NoProfile -ExecutionPolicy Bypass -File apps-windows.ps1 -Undo last|<run id>
    powershell -NoProfile -ExecutionPolicy Bypass -File apps-windows.ps1 -List

  Areas: browsers proxy update store office printers audio bluetooth wifi search shell iconcache startup clock
  Each area detects first, fixes only if the problem is there (or it is named in -Force), then checks again.
  Nothing is deleted: files are moved to Quarantine\apps\<run>\files (big system folders are renamed in place),
  registry values and keys are saved first, and every change is written to Quarantine\apps\<run>\restore.log
  BEFORE it is made. -Undo reverses a whole run. Output is plain English; errors never show as red text.
#>
param(
  [string]$Mode = 'auto',
  [string]$Only = '',
  [string]$Force = '',
  [string]$Undo = '',
  [switch]$List,
  [switch]$NoReport
)

$ErrorActionPreference = 'Continue'
trap {   # last safety net: one plain line, the details go to the log
  try { Detail "stopped: $($_.Exception.Message) $($_.InvocationInfo.PositionMessage)" } catch {}
  [Console]::Out.WriteLine('  WARNING: apps: the apps check stopped unexpectedly; nothing more was changed. Anything already changed is in the undo log.')
  exit 3
}
$ProgressPreference = 'SilentlyContinue'
$Here  = Split-Path -Parent $MyInvocation.MyCommand.Path
$Stick = if ($env:UNBRICK_STICK) { $env:UNBRICK_STICK } else { (Resolve-Path (Join-Path $Here '..\..\..')).Path }
$Stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$Utf8  = New-Object System.Text.UTF8Encoding $false
$script:Found = 0; $script:FixedN = 0; $script:Left = 0
$script:RunDir = $null; $script:RunId = $null; $script:RunN = 0
if ($Mode -notin 'auto', 'scan', 'ask') { $Mode = 'ask' }
$StuckMin = 30; if ($env:APPS_STUCK_MIN) { $StuckMin = [int]$env:APPS_STUCK_MIN }

# ---------------------------------------------------------------- output

$Report = $null
if (-not $NoReport) {
  try { New-Item -ItemType Directory -Force -Path (Join-Path $Stick 'Reports') -ErrorAction Stop | Out-Null; $Report = Join-Path $Stick "Reports\apps-windows-$Stamp.txt" } catch { $Report = $null }
}
$DLog = $null
try { New-Item -ItemType Directory -Force -Path (Join-Path $Stick 'Reports\details') -ErrorAction Stop | Out-Null; $DLog = Join-Path $Stick "Reports\details\apps-windows-$Stamp.log" } catch { $DLog = $null }

function Line([string]$t) {
  [Console]::Out.WriteLine($t)
  if ($Report) { try { [IO.File]::AppendAllText($Report, $t + "`r`n", $Utf8) } catch {} }
}
function Ok([string]$a, [string]$t)      { Line "  OK ${a}: $t" }
function Found([string]$a, [string]$t)   { $script:Found++;  Line "  FOUND ${a}: $t" }
function Fixed([string]$a, [string]$t)   { $script:FixedN++; Line ("  {0} FIXED {1}: {2}" -f (Get-Date -Format 'HH:mm:ss'), $a, $t) }
function Warn([string]$a, [string]$t)    { $script:Left++;   Line "  WARNING: ${a}: $t" }
function Skipped([string]$a, [string]$t) { Line "  SKIPPED ${a}: $t" }
function Detail([string]$t) {
  if (-not $DLog) { return }
  $t = $t -replace '(?i)([a-z]:\\users\\)[^\\\s]+', '$1~'
  try { [IO.File]::AppendAllText($DLog, (Get-Date -Format 'HH:mm:ss ') + $t + "`r`n", $Utf8) } catch {}
}

function Want([string]$a)   { if (-not $Only) { return $true }; return ((',' + $Only + ',') -like "*,$a,*") }
function Forced([string]$a) { return ((',' + $Force + ',') -like "*,$a,*") -or ((',' + $Force + ',') -like '*,all,*') }
function MayFix([string]$a, [string]$q) {
  if ($Mode -eq 'auto') { return $true }
  if ($Mode -eq 'scan') { return $false }
  $ans = ''
  try { if ([Environment]::UserInteractive -and $Host.UI.RawUI) { $ans = Read-Host "  $q [y/N]" } } catch { $ans = '' }
  if ($ans -match '^(y|yes)$') { return $true }
  Skipped $a 'left as it is (you said no, or there was no one to ask)'
  return $false
}

# quiet native command: output as text, errors to the details log, never on screen
function Native([string]$exe, [string[]]$argv, [int]$timeoutSec = 120) {
  try {
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = $exe
    $psi.Arguments = ($argv | ForEach-Object {
        if ($_ -match '^([A-Za-z][\w-]*)=(.*[\s"].*)$') { $Matches[1] + '="' + ($Matches[2] -replace '"', '') + '"' }   # netsh style: name="My Wi-Fi"
        elseif ($_ -match '[\s"]') { '"' + ($_ -replace '"', '\"') + '"' } else { $_ } }) -join ' '
    $psi.UseShellExecute = $false; $psi.RedirectStandardOutput = $true; $psi.RedirectStandardError = $true; $psi.CreateNoWindow = $true
    $p = [Diagnostics.Process]::Start($psi)
    $outTask = $p.StandardOutput.ReadToEndAsync(); $errTask = $p.StandardError.ReadToEndAsync()
    if (-not $p.WaitForExit($timeoutSec * 1000)) { try { $p.Kill() } catch {}; Detail "$exe timed out"; $script:NativeRc = -1; return '' }
    $script:NativeRc = $p.ExitCode
    $e = $errTask.Result; if ($e) { Detail "$exe : $e" }
    return $outTask.Result
  } catch { Detail "$exe could not run: $($_.Exception.Message)"; $script:NativeRc = -2; return '' }
}

function Area([string]$name, [scriptblock]$body) {
  if (-not (Want $name)) { return }
  try {
    # non-terminating errors go to the details log (never red text on screen); stray output is dropped
    & $body 2>&1 | ForEach-Object { if ($_ -is [Management.Automation.ErrorRecord]) { Detail "$name : $($_.Exception.Message)" } }
  } catch {
    Detail "$name : $($_.Exception.Message) $($_.InvocationInfo.PositionMessage)"
    Warn $name 'this check stopped unexpectedly; nothing more was changed in this part. Anything already changed is in the undo log.'
  }
}

# ---------------------------------------------------------------- users, tokens, run folder, restore log

$ProfileList = 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\ProfileList'
$script:Homes = @()
foreach ($k in (Get-ChildItem $ProfileList -ErrorAction SilentlyContinue)) {
  $sid = $k.PSChildName
  if ($sid -notmatch '^S-1-(5-21|12-1)-') { continue }
  $p = [Environment]::ExpandEnvironmentVariables([string](Get-ItemProperty $k.PSPath -Name ProfileImagePath -ErrorAction SilentlyContinue).ProfileImagePath)
  if ($p -and (Test-Path -LiteralPath $p)) { $script:Homes += [pscustomobject]@{ Sid = $sid; Home = $p.TrimEnd('\') } }
}
$script:Homes = @($script:Homes | Sort-Object { -$_.Home.Length })
$MySid = ''; try { $MySid = ([Security.Principal.WindowsIdentity]::GetCurrent()).User.Value } catch {}

function Tok([string]$path) {
  foreach ($h in $script:Homes) {
    if ($path -ieq $h.Home -or $path.StartsWith($h.Home + '\', [StringComparison]::OrdinalIgnoreCase)) {
      return ('~sid=' + $h.Sid + $path.Substring($h.Home.Length)).Replace('\', '/')
    }
  }
  return $path.Replace('\', '/')
}
function Untok([string]$t) {
  if ($t -match '^~sid=([^/]+)(.*)$') {
    $sid = $Matches[1]; $rest = $Matches[2]
    $p = (Get-ItemProperty (Join-Path $ProfileList $sid) -Name ProfileImagePath -ErrorAction SilentlyContinue).ProfileImagePath
    if (-not $p) { return $null }
    return ([Environment]::ExpandEnvironmentVariables($p) + $rest).Replace('/', '\')
  }
  return $t.Replace('/', '\')
}

function EnsureRun {
  if ($script:RunDir) { return $true }
  $script:RunId = "windows-$Stamp"; $k = 1
  while (Test-Path -LiteralPath (Join-Path $Stick "Quarantine\apps\$($script:RunId)")) { $k++; $script:RunId = "windows-$Stamp-$k" }   # two runs in one second
  $d = Join-Path $Stick "Quarantine\apps\$($script:RunId)"
  try {
    New-Item -ItemType Directory -Force -Path (Join-Path $d 'files') -ErrorAction Stop | Out-Null
    [IO.File]::AppendAllText((Join-Path $d 'restore.log'), '', $Utf8)
    $script:RunDir = $d; return $true
  } catch { return $false }
}
function NeedRun([string]$a) {
  if (EnsureRun) { return $true }
  Warn $a "the stick can't be written to, so nothing was changed (there is nowhere to keep the backup)."
  return $false
}
function Record([string[]]$fields) {
  foreach ($f in $fields) { if ($f -match "[`t`r`n]") { throw 'odd name' } }
  [IO.File]::AppendAllText((Join-Path $script:RunDir 'restore.log'), (($fields -join "`t") + "`n"), $Utf8)
}
function SafeName([string]$n) { $n = ($n -replace '[^A-Za-z0-9._() -]', '_'); if ($n.Length -gt 60) { $n = $n.Substring(0, 60) }; return $n }

function NextSlot {   # next unused files\N folder (browsers.py writes into the same run folder)
  $script:RunN++
  while (Test-Path -LiteralPath (Join-Path $script:RunDir "files\$($script:RunN)")) { $script:RunN++ }
}
function QMove([string]$path) {
  if (-not (Test-Path -LiteralPath $path)) { return $false }
  NextSlot
  $rel = "files/$($script:RunN)/" + (SafeName (Split-Path -Leaf $path))
  $dst = Join-Path $script:RunDir ($rel.Replace('/', '\'))
  New-Item -ItemType Directory -Force -Path (Split-Path -Parent $dst) | Out-Null
  Record @('MOVED', (Tok $path), $rel, '', '')
  try { Move-Item -LiteralPath $path -Destination $dst -Force -ErrorAction Stop; return $true }
  catch {
    Detail "move failed: $($_.Exception.Message)"
    if (-not (Test-Path -LiteralPath $path)) { return $true }
    # the original is still here: a copy on the stick can only be partial (stick full). Set it aside so undo
    # never puts it back over the intact original.
    if (Test-Path -LiteralPath $dst) { try { Rename-Item -LiteralPath $dst -NewName ((Split-Path -Leaf $dst) + '.part') -ErrorAction Stop } catch {} }
    return $false
  }
}
function MoveBack([string]$src, [string]$dst) {   # undo: stick -> computer. Windows PowerShell 5.1 can't Move-Item a folder to another drive
  try { Move-Item -LiteralPath $src -Destination $dst -ErrorAction Stop; return }
  catch { if (-not (Test-Path -LiteralPath $src -PathType Container) -or (Test-Path -LiteralPath $dst)) { throw } }
  $tmp = "$dst.unbrick-restoring"
  Copy-Item -LiteralPath $src -Destination $tmp -Recurse -Force -ErrorAction Stop   # complete copy first ...
  Rename-Item -LiteralPath $tmp -NewName (Split-Path -Leaf $dst) -ErrorAction Stop  # ... then it takes the real name
  Remove-Item -LiteralPath $src -Recurse -Force -ErrorAction SilentlyContinue        # the stick copy is now a duplicate
}
function QRename([string]$path) {
  if (-not (Test-Path -LiteralPath $path)) { return $false }
  $new = "$path.unbrick-$Stamp"
  Record @('RENAMED', (Tok $path), (Tok $new))
  try { Rename-Item -LiteralPath $path -NewName (Split-Path -Leaf $new) -ErrorAction Stop; return $true }
  catch { Detail "rename failed: $($_.Exception.Message)"; return $false }
}
function QCopy([string]$path) {
  NextSlot
  $rel = "files/$($script:RunN)/" + (SafeName (Split-Path -Leaf $path))
  $dst = Join-Path $script:RunDir ($rel.Replace('/', '\'))
  New-Item -ItemType Directory -Force -Path (Split-Path -Parent $dst) | Out-Null
  Copy-Item -LiteralPath $path -Destination $dst -Recurse -Force -ErrorAction Stop
  return $rel
}

# registry: values are saved (type + data) before any change; whole keys are exported with reg.exe
function RegNative([string]$psPath) {   # HKLM:\X -> HKLM\X, Registry::HKEY_USERS\S-1-.. -> HKU\S-1-..
  $p = $psPath -replace '^Registry::', ''
  $p = $p -replace '^HKLM:\\', 'HKLM\' -replace '^HKCU:\\', 'HKCU\' -replace '^HKEY_LOCAL_MACHINE\\', 'HKLM\' -replace '^HKEY_USERS\\', 'HKU\' -replace '^HKEY_CURRENT_USER\\', 'HKCU\'
  return $p
}
function SaveRegValue([string]$key, [string]$name) {
  $kind = 'ABSENT'; $data = ''
  try {
    $k = Get-Item -LiteralPath $key -ErrorAction Stop
    if ($k.GetValueNames() -contains $name) {
      $kind = [string]$k.GetValueKind($name)
      $v = $k.GetValue($name, $null, 'DoNotExpandEnvironmentNames')
      if ($v -is [byte[]]) { $data = [Convert]::ToBase64String($v) }
      elseif ($v -is [string[]]) { $data = [Convert]::ToBase64String($Utf8.GetBytes(($v -join "`0"))) }
      else { $data = [Convert]::ToBase64String($Utf8.GetBytes([string]$v)) }
    }
  } catch {}
  Record @('REGVAL', (RegNative $key), $name, $kind, $data)
}
function SaveRegKey([string]$key) {
  NextSlot
  $rel = "files/$($script:RunN)/key.reg"
  $dst = Join-Path $script:RunDir ($rel.Replace('/', '\'))
  New-Item -ItemType Directory -Force -Path (Split-Path -Parent $dst) | Out-Null
  Native 'reg.exe' @('export', (RegNative $key), $dst, '/y') | Out-Null
  if ($script:NativeRc -ne 0 -or -not (Test-Path -LiteralPath $dst)) { return $false }
  Record @('REG_KEY', (RegNative $key), $rel)
  return $true
}
function SaveService([string]$name) {
  $s = Get-CimInstance Win32_Service -Filter "Name='$name'" -ErrorAction SilentlyContinue
  if ($s) { Record @('SVC_START', $name, [string]$s.StartMode) }
}

function UserHives {   # loaded user registry hives: @{Sid; Key} (HKU\<sid>)
  $out = @()
  foreach ($k in (Get-ChildItem 'Registry::HKEY_USERS' -ErrorAction SilentlyContinue)) {
    $sid = $k.PSChildName
    if ($sid -match '^S-1-(5-21|12-1)-[\d-]+$') { $out += [pscustomobject]@{ Sid = $sid; Key = "Registry::HKEY_USERS\$sid" } }
  }
  return $out
}

function TcpOpen([string]$h, [int]$port, [int]$ms = 3000) {
  try {
    $c = New-Object Net.Sockets.TcpClient
    $iar = $c.BeginConnect($h, $port, $null, $null)
    $okc = $iar.AsyncWaitHandle.WaitOne($ms) -and $c.Connected
    $c.Close(); return [bool]$okc
  } catch { return $false }
}

function Managed {
  try { if ((Get-CimInstance Win32_ComputerSystem -ErrorAction Stop).PartOfDomain) { return $true } } catch {}
  $ds = Native "$env:SystemRoot\System32\dsregcmd.exe" @('/status') 20
  if ($ds -match 'AzureAdJoined\s*:\s*YES') { return $true }
  foreach ($e in (Get-ChildItem 'HKLM:\SOFTWARE\Microsoft\Enrollments' -ErrorAction SilentlyContinue)) {
    $v = Get-ItemProperty $e.PSPath -ErrorAction SilentlyContinue
    if ($v.ProviderID -and $v.EnrollmentState -eq 1 -and $v.ProviderID -ne 'MS DM Server') { return $true }
    if ($v.ProviderID -eq 'MS DM Server' -and $v.EnrollmentState -eq 1 -and $v.UPN) { return $true }
  }
  return $false
}

function RecentEvents([string]$log, [string]$provider, [int[]]$ids, [int]$days, [int]$level = 0) {
  $f = @{ LogName = $log; StartTime = (Get-Date).AddDays(-$days) }
  if ($provider) { $f.ProviderName = $provider }
  if ($ids) { $f.Id = $ids }
  if ($level) { $f.Level = $level }
  try { return @(Get-WinEvent -FilterHashtable $f -MaxEvents 500 -ErrorAction Stop) } catch { return @() }
}
function AppCrashes([string]$exe, [int]$days) {   # Application Error (1000) events for one program
  return @(RecentEvents 'Application' 'Application Error' @(1000) $days | Where-Object { $_.Properties.Count -gt 0 -and ([string]$_.Properties[0].Value) -ieq $exe })
}
function FaultModule($ev) { try { return [string]$ev.Properties[3].Value } catch { return '' } }

function InternetUtc {
  try {
    $r = [Net.WebRequest]::Create('http://www.msftconnecttest.com/connecttest.txt')
    $r.Method = 'HEAD'; $r.Timeout = 6000
    $resp = $r.GetResponse(); $d = $resp.Headers['Date']; $resp.Close()
    if ($d) { return [DateTime]::Parse($d, [Globalization.CultureInfo]::InvariantCulture, [Globalization.DateTimeStyles]::AdjustToUniversal) }
  } catch {}
  return $null
}

# ---------------------------------------------------------------- undo

function UndoRun([string]$id) {
  $base = Join-Path $Stick 'Quarantine\apps'
  if ($id -eq 'last' -or -not $id) {
    $id = Get-ChildItem -LiteralPath $base -Directory -ErrorAction SilentlyContinue |
      Where-Object { $_.Name -match '^windows-\d{8}-\d{6}(-\d+)?$' -and -not (Test-Path (Join-Path $_.FullName 'UNDONE')) } |
      Sort-Object { $_.Name.Substring(0, 23) }, { if ($_.Name.Length -gt 23) { [int]$_.Name.Substring(24) } else { 0 } } | Select-Object -Last 1 -ExpandProperty Name
  }
  if (-not $id -or $id -notmatch '^[A-Za-z0-9-]+$') { Line '  WARNING: undo: there is no earlier run to undo.'; return 2 }
  $dir = Join-Path $base $id
  $log = Join-Path $dir 'restore.log'
  if (-not (Test-Path -LiteralPath $log)) { Line "  WARNING: undo: run $id was not found on this stick."; return 2 }
  if (Test-Path (Join-Path $dir 'UNDONE')) { Line "  OK undo: run $id was already undone."; return 0 }
  $lines = @([IO.File]::ReadAllLines($log, $Utf8))
  $nums = @(1..$lines.Count); [array]::Reverse($lines); [array]::Reverse($nums)
  $progFile = Join-Path $dir 'undo.progress'
  $done = @{}; try { foreach ($x in [IO.File]::ReadAllLines($progFile)) { $done[$x] = 1 } } catch {}
  # a browser that is open would write its own settings over the ones put back
  $open = @(); $all = $lines -join "`n"
  foreach ($b in @(@('Google/Chrome/User Data', 'chrome'), @('Microsoft/Edge/User Data', 'msedge'), @('Brave-Browser/User Data', 'brave'), @('Mozilla/Firefox', 'firefox'))) {
    if ($all -match ('MOVED\t[^\n\t]*' + [regex]::Escape($b[0])) -and (Get-Process -Name $b[1] -ErrorAction SilentlyContinue)) { $open += $b[1] }
  }
  if ($open.Count) { Line "  WARNING: undo: close this browser first (all its windows), then run undo again: $($open -join ', '). Nothing was changed."; return 2 }
  # services that must be stopped while their folders are put back
  $text = $lines -join "`n"
  $stop = @()
  if ($text -match 'SoftwareDistribution|catroot2') { $stop += 'wuauserv', 'UsoSvc', 'bits', 'cryptsvc' }
  if ($text -match 'spool/PRINTERS') { $stop += 'Spooler' }
  if ($text -match 'Search/Data/Applications') { $stop += 'WSearch' }
  foreach ($s in $stop) { try { Stop-Service -Name $s -Force -ErrorAction Stop } catch { Detail "stop $s : $($_.Exception.Message)" } }
  $n = 0; $bad = 0
  for ($li = 0; $li -lt $lines.Count; $li++) {
    $l = $lines[$li]; $lnum = [string]$nums[$li]
    if ($done.ContainsKey($lnum)) { continue }
    $f = $l.Split("`t")
    $bad0 = $bad
    try {
      switch ($f[0]) {
        'MOVED' {
          $dst = Untok $f[1]; $src = Join-Path $dir ($f[2].Replace('/', '\'))
          if (-not $dst) { $bad++; break }
          if (-not (Test-Path -LiteralPath $src)) { break }
          if (Test-Path -LiteralPath $dst) { Rename-Item -LiteralPath $dst -NewName ((Split-Path -Leaf $dst) + ".unbrick-new-$Stamp") -ErrorAction Stop }
          New-Item -ItemType Directory -Force -Path (Split-Path -Parent $dst) | Out-Null
          MoveBack $src $dst; $n++
        }
        'RENAMED' {
          $o = Untok $f[1]; $nw = Untok $f[2]
          if (-not (Test-Path -LiteralPath $nw)) { break }
          if (Test-Path -LiteralPath $o) { Rename-Item -LiteralPath $o -NewName ((Split-Path -Leaf $o) + ".unbrick-new-$Stamp") -ErrorAction Stop }
          Rename-Item -LiteralPath $nw -NewName (Split-Path -Leaf $o) -ErrorAction Stop; $n++
        }
        'REGVAL' {
          $key = 'Registry::' + ($f[1] -replace '^HKLM\\', 'HKEY_LOCAL_MACHINE\' -replace '^HKU\\', 'HKEY_USERS\' -replace '^HKCU\\', 'HKEY_CURRENT_USER\')
          if ($f[3] -eq 'ABSENT') { Remove-ItemProperty -LiteralPath $key -Name $f[2] -ErrorAction SilentlyContinue }
          else {
            if (-not (Test-Path -LiteralPath $key)) { New-Item -Path $key -Force | Out-Null }
            $raw = [Convert]::FromBase64String($f[4])
            switch ($f[3]) {
              'Binary'      { $val = $raw }
              'DWord'       { $val = [int]$Utf8.GetString($raw) }
              'QWord'       { $val = [long]$Utf8.GetString($raw) }
              'MultiString' { $val = $Utf8.GetString($raw).Split([char]0) }
              default       { $val = $Utf8.GetString($raw) }
            }
            New-ItemProperty -LiteralPath $key -Name $f[2] -PropertyType $f[3] -Value $val -Force | Out-Null
          }
          $n++
        }
        'REG_KEY' {
          $file = Join-Path $dir ($f[2].Replace('/', '\'))
          Native 'reg.exe' @('import', $file) | Out-Null
          if ($script:NativeRc -eq 0) { $n++ } else { $bad++ }
        }
        'SVC_START' {
          $t = switch ($f[2]) { 'Auto' { 'Automatic' } 'Manual' { 'Manual' } 'Disabled' { 'Disabled' } default { $null } }
          if ($t) { Set-Service -Name $f[1] -StartupType $t -ErrorAction Stop; if ($t -eq 'Disabled') { Stop-Service -Name $f[1] -Force -ErrorAction SilentlyContinue } }
          $n++
        }
        'WINHTTP' {
          if ($f[1]) { Native "$env:SystemRoot\System32\netsh.exe" @('winhttp', 'set', 'proxy', "proxy-server=$($f[1])", "bypass-list=$($f[2])") | Out-Null }
          $n++
        }
        'WLAN_PROFILE' {   # a profile that was forgotten and re-added: make sure it is there
          $file = Join-Path $dir ($f[2].Replace('/', '\'))
          $have = Native "$env:SystemRoot\System32\netsh.exe" @('wlan', 'show', 'profiles')
          if ($have -notmatch [regex]::Escape($f[1])) { Native "$env:SystemRoot\System32\netsh.exe" @('wlan', 'add', 'profile', "filename=$file", 'user=all') | Out-Null }
          $n++
        }
        'NETADAPTER_DISABLE' { Disable-NetAdapter -Name $f[1] -Confirm:$false -ErrorAction Stop; $n++ }
        'AUDIO_VOL' { if (LoadAudio) { [UnbrickAudio.Audio]::SetLevel([float]$f[1]); if ($f[2] -eq 'True') { [UnbrickAudio.Audio]::SetMute($true) } }; $n++ }
        'AUDIO_DEFAULT' { if ($f[1] -and (LoadAudio)) { [UnbrickAudio.Audio]::SetDefault($f[1]) }; $n++ }
        'NOTE' { }
        'BACKUP' { }
        default { }
      }
    } catch { $bad++; Detail "undo $($f[0]) : $($_.Exception.Message)" }
    if ($bad -eq $bad0) { try { [IO.File]::AppendAllText($progFile, "$lnum`r`n", $Utf8) } catch {} }
  }
  foreach ($s in ($stop | Select-Object -Unique)) { try { Start-Service -Name $s -ErrorAction Stop } catch {} }
  if ($bad -eq 0) { Set-Content -LiteralPath (Join-Path $dir 'UNDONE') -Value (Get-Date).ToString('s') -ErrorAction SilentlyContinue }
  if ($bad -eq 0) { Line ("  {0} FIXED undo: run {1} put back ({2} change(s) reversed)." -f (Get-Date -Format 'HH:mm:ss'), $id, $n); return 0 }
  Line "  WARNING: undo: $n change(s) reversed, $bad could not be (they are still in Quarantine\apps\$id; run the same undo again later to retry just those)."
  return 2
}

# ---------------------------------------------------------------- Core Audio helper (default device, mute, volume)

$AudioCs = @'
using System;
using System.Runtime.InteropServices;
namespace UnbrickAudio {
  [ComImport, Guid("A95664D2-9614-4F35-A746-DE8DB63617E6"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
  interface IMMDeviceEnumerator {
    [PreserveSig] int EnumAudioEndpoints(int dataFlow, int stateMask, out IMMDeviceCollection devices);
    [PreserveSig] int GetDefaultAudioEndpoint(int dataFlow, int role, out IMMDevice endpoint);
    [PreserveSig] int GetDevice([MarshalAs(UnmanagedType.LPWStr)] string id, out IMMDevice device);
    [PreserveSig] int RegisterEndpointNotificationCallback(IntPtr client);
    [PreserveSig] int UnregisterEndpointNotificationCallback(IntPtr client);
  }
  [ComImport, Guid("0BD7A1BE-7A1A-44DB-8397-CC5392387B5E"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
  interface IMMDeviceCollection {
    [PreserveSig] int GetCount(out int count);
    [PreserveSig] int Item(int index, out IMMDevice device);
  }
  [ComImport, Guid("D666063F-1587-4E43-81F1-B948E807363F"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
  interface IMMDevice {
    [PreserveSig] int Activate(ref Guid iid, int clsCtx, IntPtr activationParams, [MarshalAs(UnmanagedType.IUnknown)] out object iface);
    [PreserveSig] int OpenPropertyStore(int access, out IntPtr store);
    [PreserveSig] int GetId([MarshalAs(UnmanagedType.LPWStr)] out string id);
    [PreserveSig] int GetState(out int state);
  }
  [ComImport, Guid("5CDF2C82-841E-4546-9722-0CF74078229A"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
  interface IAudioEndpointVolume {
    [PreserveSig] int RegisterControlChangeNotify(IntPtr notify);
    [PreserveSig] int UnregisterControlChangeNotify(IntPtr notify);
    [PreserveSig] int GetChannelCount(out int count);
    [PreserveSig] int SetMasterVolumeLevel(float levelDB, ref Guid ctx);
    [PreserveSig] int SetMasterVolumeLevelScalar(float level, ref Guid ctx);
    [PreserveSig] int GetMasterVolumeLevel(out float levelDB);
    [PreserveSig] int GetMasterVolumeLevelScalar(out float level);
    [PreserveSig] int SetChannelVolumeLevel(uint ch, float levelDB, ref Guid ctx);
    [PreserveSig] int SetChannelVolumeLevelScalar(uint ch, float level, ref Guid ctx);
    [PreserveSig] int GetChannelVolumeLevel(uint ch, out float levelDB);
    [PreserveSig] int GetChannelVolumeLevelScalar(uint ch, out float level);
    [PreserveSig] int SetMute([MarshalAs(UnmanagedType.Bool)] bool mute, ref Guid ctx);
    [PreserveSig] int GetMute([MarshalAs(UnmanagedType.Bool)] out bool mute);
  }
  [ComImport, Guid("F8679F50-850A-41CF-9C72-430F290290C8"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
  interface IPolicyConfig {
    [PreserveSig] int GetMixFormat(IntPtr a, IntPtr b);
    [PreserveSig] int GetDeviceFormat(IntPtr a, int b, IntPtr c);
    [PreserveSig] int ResetDeviceFormat(IntPtr a);
    [PreserveSig] int SetDeviceFormat(IntPtr a, IntPtr b, IntPtr c);
    [PreserveSig] int GetProcessingPeriod(IntPtr a, int b, IntPtr c, IntPtr d);
    [PreserveSig] int SetProcessingPeriod(IntPtr a, IntPtr b);
    [PreserveSig] int GetShareMode(IntPtr a, IntPtr b);
    [PreserveSig] int SetShareMode(IntPtr a, IntPtr b);
    [PreserveSig] int GetPropertyValue(IntPtr a, IntPtr b, IntPtr c);
    [PreserveSig] int SetPropertyValue(IntPtr a, IntPtr b, IntPtr c);
    [PreserveSig] int SetDefaultEndpoint([MarshalAs(UnmanagedType.LPWStr)] string id, int role);
    [PreserveSig] int SetEndpointVisibility(IntPtr a, int b);
  }
  [ComImport, Guid("BCDE0395-E52F-467C-8E3D-C4579291692E")] class MMDeviceEnumeratorCo { }
  [ComImport, Guid("870AF99C-171D-4F9E-AF0D-E63DF40C2BC9")] class PolicyConfigCo { }
  public static class Audio {
    static IMMDeviceEnumerator E() { return (IMMDeviceEnumerator)(new MMDeviceEnumeratorCo()); }
    public static string DefaultId() {
      IMMDevice d; if (E().GetDefaultAudioEndpoint(0, 1, out d) != 0 || d == null) return "";
      string id; d.GetId(out id); return id ?? "";
    }
    public static string[] Active() {
      IMMDeviceCollection c; if (E().EnumAudioEndpoints(0, 1, out c) != 0 || c == null) return new string[0];
      int n; c.GetCount(out n); string[] r = new string[n];
      for (int i = 0; i < n; i++) { IMMDevice d; c.Item(i, out d); string id; d.GetId(out id); r[i] = id; }
      return r;
    }
    public static void SetDefault(string id) {
      IPolicyConfig p = (IPolicyConfig)(new PolicyConfigCo());
      for (int role = 0; role < 3; role++) p.SetDefaultEndpoint(id, role);
    }
    static IAudioEndpointVolume V() {
      IMMDevice d; if (E().GetDefaultAudioEndpoint(0, 1, out d) != 0 || d == null) return null;
      Guid iid = typeof(IAudioEndpointVolume).GUID; object o;
      if (d.Activate(ref iid, 23, IntPtr.Zero, out o) != 0) return null;
      return (IAudioEndpointVolume)o;
    }
    public static bool Muted() { IAudioEndpointVolume v = V(); bool m = false; if (v != null) v.GetMute(out m); return m; }
    public static float Level() { IAudioEndpointVolume v = V(); float l = -1; if (v != null) v.GetMasterVolumeLevelScalar(out l); return l; }
    public static void SetMute(bool m) { IAudioEndpointVolume v = V(); Guid g = Guid.Empty; if (v != null) v.SetMute(m, ref g); }
    public static void SetLevel(float l) { IAudioEndpointVolume v = V(); Guid g = Guid.Empty; if (v != null) v.SetMasterVolumeLevelScalar(l, ref g); }
  }
}
'@
function LoadAudio {
  if ('UnbrickAudio.Audio' -as [type]) { return $true }
  try { Add-Type -TypeDefinition $AudioCs -Language CSharp -ErrorAction Stop; return $true } catch { Detail "audio helper: $($_.Exception.Message)"; return $false }
}

# ---------------------------------------------------------------- start

if ($List) {
  Get-ChildItem -LiteralPath (Join-Path $Stick 'Quarantine\apps') -Directory -ErrorAction SilentlyContinue | Where-Object { $_.Name -like 'windows-*' } | ForEach-Object {
    $c = @(Get-Content -LiteralPath (Join-Path $_.FullName 'restore.log') -ErrorAction SilentlyContinue).Count
    $s = if (Test-Path (Join-Path $_.FullName 'UNDONE')) { 'already undone' } else { 'can be undone' }
    Line "  $($_.Name)  ($c change(s), $s)"
  }
  exit 0
}

$IsAdmin = $false
try { $IsAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator) } catch {}
if ($Undo) {
  if (-not $IsAdmin) { Line '  WARNING: undo: needs administrator rights (right-click, Run as administrator).'; exit 2 }
  exit (UndoRun $Undo)
}
if (-not $IsAdmin -and $Mode -ne 'scan') { Line '  SKIPPED apps: needs administrator rights to repair (right-click, Run as administrator). Checking only.'; $Mode = 'scan' }

Line ("=== Apps and features (Windows), {0}, mode: {1} ===" -f (Get-Date -Format 'dd MMM yyyy HH:mm'), $Mode)
$IsManaged = Managed

# ---------------------------------------------------------------- browsers

$PolicyRoots = @(
  @{ Name = 'Chrome';   Rel = 'SOFTWARE\Policies\Google\Chrome' },
  @{ Name = 'Edge';     Rel = 'SOFTWARE\Policies\Microsoft\Edge' },
  @{ Name = 'Brave';    Rel = 'SOFTWARE\Policies\BraveSoftware\Brave' },
  @{ Name = 'Chromium'; Rel = 'SOFTWARE\Policies\Chromium' },
  @{ Name = 'Firefox';  Rel = 'SOFTWARE\Policies\Mozilla\Firefox' }
)
function HostOf([string]$u) { if ($u -match '^[a-zA-Z][a-zA-Z0-9+.-]*://(?:[^@/]*@)?([^/:?#]+)') { return $Matches[1].ToLower() }; return '' }
# well-known search hijackers: only these (or a hijacker's tracking code) are proof; the rest may be the person's own choice
$Hijacker = 'searchmine|search-?baron|searchmarquis|mysearchdial|mysearch\d|yessearch|websearches|nationzoom|qvo6|delta-search|delta-homes|babylon\.com|conduit\.com|snap\.do|chromesearch|weknow\.ac|sweet-page|omiga-plus|istartsurf|trovi\.com|trovigo|mystartsearch|(^|\.)v9\.com|awesomehp|hohosearch|oursurfing|safefinder|searchpulse'
function PageBad([string]$u) {
  if (-not $u -or $u -match '^(about:|chrome://|edge://|file:)') { return $false }
  $h = HostOf $u; if (-not $h) { return $false }
  if ($u -match '(hspart=|[?&]fr=yhs|/yhs/|[?&]ptag=|[?&]affid=)') { return $true }
  return ($h -match $Hijacker)
}
function SearchBad([string]$u) {
  if (-not $u -or $u -match '^\{google:baseURL\}') { return $false }
  $h = HostOf $u; if (-not $h) { return $false }
  if ($u -match '(hspart=|[?&]fr=yhs|/yhs/|[?&]ptag=|[?&]affid=)') { return $true }
  return ($h -match $Hijacker)
}

function PolicyProblems([string]$key, [string]$browser) {   # returns @(@{What; Kind; Name})  Kind: subkey | value
  $out = @()
  if (-not (Test-Path -LiteralPath $key)) { return $out }
  $k = Get-Item -LiteralPath $key
  $vals = @{}; foreach ($n in $k.GetValueNames()) { $vals[$n] = $k.GetValue($n) }
  if ($browser -eq 'Firefox') {
    foreach ($sk in 'Extensions\Install', 'Extensions\Locked') {
      if ((Test-Path -LiteralPath "$key\$sk") -and (Get-Item -LiteralPath "$key\$sk").ValueCount -gt 0) { $out += @{ What = 'forces add-ons that cannot be removed'; Kind = 'subkey'; Name = $sk } }
    }
    if ($vals.ContainsKey('ExtensionSettings') -and [string]$vals['ExtensionSettings'] -match 'force_installed|normal_installed') { $out += @{ What = 'forces add-ons through extension settings'; Kind = 'value'; Name = 'ExtensionSettings' } }
    if ((Test-Path -LiteralPath "$key\Homepage") -and (PageBad ([string](Get-ItemProperty -LiteralPath "$key\Homepage" -ErrorAction SilentlyContinue).URL))) { $out += @{ What = 'locks the home page to a search-redirect site'; Kind = 'subkey'; Name = 'Homepage' } }
    if ((Test-Path -LiteralPath "$key\Proxy") -and ([string](Get-ItemProperty -LiteralPath "$key\Proxy" -ErrorAction SilentlyContinue).Mode -match 'manual|autoConfig')) { $out += @{ What = 'forces all browsing through a proxy'; Kind = 'subkey'; Name = 'Proxy' } }
    return $out
  }
  if ((Test-Path -LiteralPath "$key\ExtensionInstallForcelist") -and (Get-Item -LiteralPath "$key\ExtensionInstallForcelist").ValueCount -gt 0) {
    $n = (Get-Item -LiteralPath "$key\ExtensionInstallForcelist").ValueCount
    $out += @{ What = "forces $n extension(s) that cannot be removed"; Kind = 'subkey'; Name = 'ExtensionInstallForcelist' }
  }
  if ($vals.ContainsKey('ExtensionSettings') -and [string]$vals['ExtensionSettings'] -match 'force_installed|normal_installed') { $out += @{ What = 'forces extensions through extension settings'; Kind = 'value'; Name = 'ExtensionSettings' } }
  if ($vals.ContainsKey('HomepageLocation') -and (PageBad ([string]$vals['HomepageLocation']))) { $out += @{ What = 'locks the home page to a search-redirect site'; Kind = 'value'; Name = 'HomepageLocation' } }
  if ($vals.ContainsKey('NewTabPageLocation') -and (PageBad ([string]$vals['NewTabPageLocation']))) { $out += @{ What = 'locks the new-tab page to a search-redirect site'; Kind = 'value'; Name = 'NewTabPageLocation' } }
  if ($vals.ContainsKey('DefaultSearchProviderSearchURL') -and (SearchBad ([string]$vals['DefaultSearchProviderSearchURL']))) { $out += @{ What = "locks the search engine to $(HostOf ([string]$vals['DefaultSearchProviderSearchURL']))"; Kind = 'value'; Name = 'DefaultSearchProviderSearchURL' } }
  if (Test-Path -LiteralPath "$key\RestoreOnStartupURLs") {
    $rk = Get-Item -LiteralPath "$key\RestoreOnStartupURLs"
    if (@($rk.GetValueNames() | Where-Object { PageBad ([string]$rk.GetValue($_)) }).Count) { $out += @{ What = 'locks the start-up page to a search-redirect site'; Kind = 'subkey'; Name = 'RestoreOnStartupURLs' } }
  }
  foreach ($p in 'ProxyServer', 'ProxyPacUrl', 'ProxySettings') { if ($vals.ContainsKey($p)) { $out += @{ What = 'forces all browsing through a proxy'; Kind = 'value'; Name = $p } } }
  if ($vals.ContainsKey('ProxyMode') -and [string]$vals['ProxyMode'] -match 'fixed_servers|pac_script') { $out += @{ What = 'forces all browsing through a proxy'; Kind = 'value'; Name = 'ProxyMode' } }
  return $out
}

function FindPython {
  $c = @((Join-Path $Stick 'Tools\Windows\python\python.exe'))
  foreach ($n in 'python.exe', 'py.exe') { $g = Get-Command $n -ErrorAction SilentlyContinue; if ($g -and $g.Source -notmatch 'WindowsApps') { $c += $g.Source } }
  foreach ($p in $c) { if ($p -and (Test-Path -LiteralPath $p)) { return $p } }
  return $null
}

Area 'browsers' {
  # 1. policies in the registry (machine and every loaded user)
  $roots = @(@{ Key = 'HKLM:\'; Who = 'all users' }) + @(UserHives | ForEach-Object { @{ Key = "$($_.Key)\"; Who = 'one user' } })
  $polFixed = 0; $polFound = 0
  foreach ($r in $roots) {
    foreach ($pr in $PolicyRoots) {
      $key = $r.Key + $pr.Rel
      $probs = @(PolicyProblems $key $pr.Name)
      if (-not $IsManaged -and -not (Forced 'browsers')) {   # forced extensions and proxies: parental controls, antivirus, schools and work do this too
        $aside = @($probs | Where-Object { $_.What -like 'forces*' }); $probs = @($probs | Where-Object { $_.What -notlike 'forces*' })
        if ($aside.Count) { Ok 'browsers' "$($pr.Name) policy ($($r.Who)): $(($aside | ForEach-Object { $_.What } | Select-Object -Unique) -join '; '). Normal for work, school, parental controls or an antivirus, so it was left alone. If it is none of those, run the virus scan." }
      }
      if (-not $probs.Count) { continue }
      $what = ($probs | ForEach-Object { $_.What } | Select-Object -Unique) -join '; '
      if ($IsManaged) { Ok 'browsers' "$($pr.Name) policy ($($r.Who)): $what (this PC is managed by an organisation, so it was left alone)"; continue }
      $polFound++
      Found 'browsers' "$($pr.Name) is locked by a policy ($($r.Who)): $what"
      if (-not (MayFix 'browsers' "Remove the $($pr.Name) policies that lock it (they are saved first)?")) { continue }
      if (-not (NeedRun 'browsers')) { continue }
      if (-not (SaveRegKey $key)) { Warn 'browsers' "the $($pr.Name) policy could not be backed up, so it was left alone."; continue }
      foreach ($p in $probs) {
        if ($p.Kind -eq 'subkey') { Remove-Item -LiteralPath "$key\$($p.Name)" -Recurse -Force -ErrorAction SilentlyContinue }
        else { Remove-ItemProperty -LiteralPath $key -Name $p.Name -ErrorAction SilentlyContinue }
      }
      if (@(PolicyProblems $key $pr.Name | Where-Object { $_.What -notlike 'forces*' -or (Forced 'browsers') }).Count -eq 0) { $polFixed++; Fixed 'browsers' "$($pr.Name) policy lock removed (saved; undo puts it back). Restart $($pr.Name) to see it." }
      else { Warn 'browsers' "$($pr.Name) policy came back at once. Run the virus scan; something keeps re-creating it." }
    }
  }
  # 2. local Group Policy files that re-create those policies after every restart
  if (-not $IsManaged -and $polFound) {
    foreach ($pol in "$env:SystemRoot\System32\GroupPolicy\Machine\Registry.pol", "$env:SystemRoot\System32\GroupPolicy\User\Registry.pol") {
      if (-not (Test-Path -LiteralPath $pol)) { continue }
      $txt = [Text.Encoding]::Unicode.GetString([IO.File]::ReadAllBytes($pol))
      if ($txt -match 'Policies\\(Google\\Chrome|Microsoft\\Edge|Mozilla\\Firefox|BraveSoftware)') {
        # that one file holds every local policy on the PC, also ones set on purpose, so it is never moved
        Warn 'browsers' 'a local Group Policy may put the browser lock back after a restart. If it does, press Win+R, type gpedit.msc and look under Administrative Templates for the browser''s name.'
      }
    }
  }
  # 3. profiles (home page, search, extensions, damaged settings, Firefox proxy) via browsers.py
  $py = FindPython
  if (-not $py) { Skipped 'browsers' 'the profile check needs the stick''s Python (Tools\Windows\python); policies were still checked'; return }
  $act = 'scan'; $argv = @('-I', (Join-Path $Here 'browsers.py'))
  if ($Mode -eq 'auto' -and (EnsureRun)) { $act = 'fix' }
  $argv += $act; if ($act -eq 'fix') { $argv += '--run-dir', $script:RunDir }
  $argv += '--managed', $(if ($IsManaged) { 'yes' } else { 'no' })
  if (Forced 'browsers') { $argv += '--force' }
  $out = Native $py $argv 900
  foreach ($l in ($out -split "`r?`n")) {
    if (-not $l) { continue }
    Line $l
    if ($l -match ' FOUND ') { $script:Found++ } elseif ($l -match ' FIXED ') { $script:FixedN++ } elseif ($l -match 'WARNING:') { $script:Left++ }
  }
  if ($Mode -eq 'ask' -and $out -match ' FOUND ' -and (MayFix 'browsers' 'Reset the affected browser profiles (bookmarks, passwords and history are kept)?') -and (EnsureRun)) {
    $out = Native $py @('-I', (Join-Path $Here 'browsers.py'), 'fix', '--run-dir', $script:RunDir, '--managed', $(if ($IsManaged) { 'yes' } else { 'no' })) 900
    foreach ($l in ($out -split "`r?`n")) { if ($l -and $l -notmatch ' FOUND ') { Line $l; if ($l -match ' FIXED ') { $script:FixedN++ } } }
  }
}

# ---------------------------------------------------------------- proxy (Windows settings and WinHTTP)

Area 'proxy' {
  $bad = @(); $alive = @(); $away = @()
  foreach ($u in (UserHives)) {
    $key = "$($u.Key)\Software\Microsoft\Windows\CurrentVersion\Internet Settings"
    $v = Get-ItemProperty -LiteralPath $key -ErrorAction SilentlyContinue
    if (-not $v) { continue }
    if ($v.ProxyEnable -eq 1 -and $v.ProxyServer) {
      $first = ([string]$v.ProxyServer -split ';')[0] -replace '^[a-z]+=', ''
      $hp = $first -split ':'; $port = 80; if ($hp.Count -gt 1) { $port = [int]$hp[-1] }
      if ((TcpOpen $hp[0] $port) -and -not (Forced 'proxy')) {
        $who = ''
        if ($hp[0] -match '^(127\.|localhost)') {
          $c = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
          if ($c) { $who = ' by ' + (Get-Process -Id $c.OwningProcess -ErrorAction SilentlyContinue).ProcessName }
        }
        $alive += "$first$who"
      } elseif ($hp[0] -notmatch '^(127\.|localhost)' -and -not (Forced 'proxy')) { $away += $first
      } else { $bad += @{ Key = $key; Name = 'ProxyEnable'; Value = 0; What = "proxy $first doesn't answer" } }
    }
    if ($v.AutoConfigURL) {
      $h = HostOf ([string]$v.AutoConfigURL)
      if (Forced 'proxy') { $bad += @{ Key = $key; Name = 'AutoConfigURL'; Value = $null; What = "a proxy script from $h" } }
      else { $alive += "script from $h" }
    }
  }
  # WinHTTP (system services) proxy: read from the registry so it works in every Windows language
  $whServer = ''; $whBypass = ''
  $wb = (Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Internet Settings\Connections' -Name WinHttpSettings -ErrorAction SilentlyContinue).WinHttpSettings
  if ($wb -is [byte[]] -and $wb.Count -ge 16 -and ($wb[8] -band 2)) {
    $len = [BitConverter]::ToInt32($wb, 12)
    if ($len -gt 0 -and 16 + $len -le $wb.Count) {
      $whServer = [Text.Encoding]::ASCII.GetString($wb, 16, $len)
      $o = 16 + $len
      if ($o + 4 -le $wb.Count) { $bl = [BitConverter]::ToInt32($wb, $o); if ($bl -gt 0 -and $o + 4 + $bl -le $wb.Count) { $whBypass = [Text.Encoding]::ASCII.GetString($wb, $o + 4, $bl) } }
    }
  }
  if ($whServer) {
    $first = ($whServer -split ';')[0] -replace '^[a-z]+=', ''; $hp = $first -split ':'; $port = 80; if ($hp.Count -gt 1) { $port = [int]$hp[-1] }
    $up = TcpOpen $hp[0] $port
    if (-not $up -and $hp[0] -notmatch '^(127\.|localhost)' -and -not (Forced 'proxy')) { $away += $first }
    elseif (-not $up -or (Forced 'proxy')) { $bad += @{ WinHttp = $true; What = "system (WinHTTP) proxy $first doesn't answer" } } else { $alive += "WinHTTP $first" }
  }
  if ($away.Count) { Warn 'proxy' "a proxy is set that can't be reached from here ($(($away | Select-Object -Unique) -join ', ')). It was left alone, because work and school proxies only answer on their own network or VPN. If it isn't yours, switch it off in Settings > Network & internet > Proxy." }
  if (-not $bad.Count) {
    if ($away.Count) { return }
    if ($alive.Count) { Ok 'proxy' "a proxy is set ($(($alive | Select-Object -Unique) -join ', ')). Normal for work, school, a VPN or an ad blocker. If it is none of those, switch it off in Settings > Network & internet > Proxy." }
    else { Ok 'proxy' 'no proxy set; connections go straight out' }
    return
  }
  Found 'proxy' (($bad | ForEach-Object { $_.What } | Select-Object -Unique) -join '; ')
  if (-not (MayFix 'proxy' 'Switch the broken or unknown proxy off (saved first)?')) { return }
  if (-not (NeedRun 'proxy')) { return }
  foreach ($b in $bad) {
    if ($b.WinHttp) { Record @('WINHTTP', $whServer, $whBypass); Native "$env:SystemRoot\System32\netsh.exe" @('winhttp', 'reset', 'proxy') | Out-Null; continue }
    SaveRegValue $b.Key $b.Name
    if ($null -eq $b.Value) { Remove-ItemProperty -LiteralPath $b.Key -Name $b.Name -ErrorAction SilentlyContinue }
    else { Set-ItemProperty -LiteralPath $b.Key -Name $b.Name -Value $b.Value -Type DWord -ErrorAction SilentlyContinue }
  }
  $still = 0
  foreach ($b in $bad) {
    if ($b.WinHttp) { $wb2 = (Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Internet Settings\Connections' -Name WinHttpSettings -ErrorAction SilentlyContinue).WinHttpSettings; if ($wb2 -is [byte[]] -and $wb2.Count -gt 8 -and ($wb2[8] -band 2)) { $still++ }; continue }
    $now = (Get-ItemProperty -LiteralPath $b.Key -ErrorAction SilentlyContinue).($b.Name)
    if (($b.Name -eq 'ProxyEnable' -and $now -ne 0) -or ($b.Name -eq 'AutoConfigURL' -and $now)) { $still++ }
  }
  if (-not $still) { Fixed 'proxy' 'proxy switched off (old settings saved; undo puts them back). Restart open programs to use the direct connection.' }
  else { Warn 'proxy' 'the proxy came back. Run the virus scan; a program keeps setting it.' }
}

# ---------------------------------------------------------------- Windows Update

Area 'update' {
  $svcBad = @()
  foreach ($n in 'wuauserv', 'bits', 'cryptsvc', 'UsoSvc') {
    $s = Get-CimInstance Win32_Service -Filter "Name='$n'" -ErrorAction SilentlyContinue
    if ($s -and $s.StartMode -eq 'Disabled') { $svcBad += $n }
  }
  $fails = @(RecentEvents 'System' 'Microsoft-Windows-WindowsUpdateClient' @(20) 30)
  $pendingReboot = Test-Path 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\WindowsUpdate\Auto Update\RebootRequired'
  if (-not $svcBad.Count -and $fails.Count -lt 3 -and -not (Forced 'update')) {
    if ($pendingReboot) { Warn 'update' 'updates are waiting for a restart. Restart the computer to finish them.' }
    else { Ok 'update' "Windows Update services are on; $($fails.Count) failed install(s) in the last 30 days" }
    return
  }
  if ($svcBad.Count) { Found 'update' "Windows Update is switched off ($($svcBad -join ', ') disabled)" }
  if ($fails.Count -ge 3) { Found 'update' "$($fails.Count) updates failed to install in the last 30 days" }
  if (-not (MayFix 'update' 'Reset Windows Update (old folders are kept, renamed)?')) { return }
  if (-not (NeedRun 'update')) { return }
  $defaults = @{ wuauserv = 'Manual'; bits = 'Manual'; cryptsvc = 'Automatic'; UsoSvc = 'Automatic' }
  foreach ($n in $svcBad) { SaveService $n; Set-Service -Name $n -StartupType $defaults[$n] -ErrorAction SilentlyContinue }
  $stop = 'wuauserv', 'UsoSvc', 'DoSvc', 'bits', 'cryptsvc'
  foreach ($n in $stop) { try { Stop-Service -Name $n -Force -ErrorAction Stop } catch { Detail "stop $n : $($_.Exception.Message)" } }
  Start-Sleep -Seconds 2
  $renamed = 0
  foreach ($p in "$env:SystemRoot\SoftwareDistribution", "$env:SystemRoot\System32\catroot2") { if (QRename $p) { $renamed++ } }
  foreach ($n in 'cryptsvc', 'bits', 'wuauserv', 'UsoSvc') { try { Start-Service -Name $n -ErrorAction Stop } catch { Detail "start $n : $($_.Exception.Message)" } }
  # component store: clean up only when Windows itself recommends it (updates stay uninstallable: no /ResetBase)
  $an = Native "$env:SystemRoot\System32\dism.exe" @('/Online', '/Cleanup-Image', '/AnalyzeComponentStore', '/English') 1800
  $cleaned = ''
  if ($an -match 'Cleanup Recommended\s*:\s*Yes') {
    Record @('NOTE', 'DISM StartComponentCleanup ran (Windows maintenance; installed updates can still be removed)')
    Native "$env:SystemRoot\System32\dism.exe" @('/Online', '/Cleanup-Image', '/StartComponentCleanup', '/English') 3600 | Out-Null
    if ($script:NativeRc -eq 0) { $cleaned = '; leftover update files cleaned up by Windows'' own maintenance' }
  }
  # verify: services run and a search for updates works (only when online)
  $running = @('cryptsvc', 'bits', 'wuauserv' | Where-Object { (Get-Service -Name $_ -ErrorAction SilentlyContinue).Status -eq 'Running' }).Count
  $online = TcpOpen 'www.msftconnecttest.com' 80
  $verify = ''
  if ($online) {
    $job = Start-Job { try { $s = New-Object -ComObject Microsoft.Update.Session; $r = $s.CreateUpdateSearcher().Search("IsInstalled=0 and Type='Software'"); 'OK ' + $r.Updates.Count } catch { 'ERR ' + ('{0:X8}' -f $_.Exception.HResult) } }
    if (Wait-Job $job -Timeout 300) { $verify = [string](Receive-Job $job) } else { $verify = 'SLOW' }
    Remove-Job $job -Force -ErrorAction SilentlyContinue
  }
  if ($running -ge 2 -and ($verify -like 'OK*' -or -not $online -or $verify -eq 'SLOW')) {
    $extra = if ($verify -like 'OK*') { "; it can check for updates again ($($verify.Substring(3)) waiting)" } elseif ($verify -eq 'SLOW') { '; the first check is still running' } else { '; connect to the internet and open Settings > Windows Update' }
    Fixed 'update' "Windows Update reset ($renamed old folder(s) kept, renamed .unbrick-$Stamp)$extra$cleaned"
  } else {
    Warn 'update' "Windows Update was reset but still can't check for updates ($verify). Restart the computer and try Settings > Windows Update again."
  }
}

# ---------------------------------------------------------------- Microsoft Store and built-in apps

Area 'store' {
  $important = 'Microsoft.WindowsStore', 'Microsoft.DesktopAppInstaller', 'Microsoft.Windows.Photos', 'Microsoft.WindowsCalculator', 'Microsoft.WindowsNotepad', 'Microsoft.WindowsTerminal', 'Microsoft.ScreenSketch', 'Microsoft.Windows.StartMenuExperienceHost', 'Microsoft.Windows.ShellExperienceHost', 'MicrosoftWindows.Client.CBS', 'Microsoft.SecHealthUI'
  $mine = @(Get-AppxPackage -ErrorAction SilentlyContinue)
  if (-not $mine.Count) { Skipped 'store' 'app list unavailable here (Windows Server or a very old Windows)'; return }
  $broken = @($mine | Where-Object { $_.Status -and [string]$_.Status -ne 'Ok' -and $_.SignatureKind -ne 'Developer' })
  $missing = @()
  if (-not ($mine | Where-Object { $_.Name -eq 'Microsoft.WindowsStore' })) {
    $other = Get-AppxPackage -AllUsers -Name 'Microsoft.WindowsStore' -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($other) { $missing += $other }
  }
  $storeCache = Join-Path $env:LOCALAPPDATA 'Packages\Microsoft.WindowsStore_8wekyb3d8bbwe\LocalCache'
  if (-not $broken.Count -and -not $missing.Count -and -not (Forced 'store')) { Ok 'store' "Microsoft Store and $($mine.Count) installed apps are registered correctly"; return }
  foreach ($b in $broken) { Found 'store' "$($b.Name) is damaged ($($b.Status))" }
  if ($missing.Count) { Found 'store' 'the Microsoft Store is missing for this user' }
  if (-not (MayFix 'store' 'Re-register the damaged apps (nothing is removed)?')) { return }
  if (-not (NeedRun 'store')) { return }
  Record @('NOTE', 'apps re-registered (nothing removed, nothing to undo)')
  $okN = 0
  foreach ($p in @($broken + $missing)) {
    $man = Join-Path $p.InstallLocation 'AppxManifest.xml'
    if (-not (Test-Path -LiteralPath $man)) { continue }
    try { Add-AppxPackage -DisableDevelopmentMode -Register $man -ErrorAction Stop; $okN++ } catch { Detail "re-register $($p.Name): $($_.Exception.Message)" }
  }
  if ((Forced 'store') -and (Test-Path -LiteralPath $storeCache)) { QRename $storeCache | Out-Null }
  $after = @(Get-AppxPackage -ErrorAction SilentlyContinue | Where-Object { $_.Status -and [string]$_.Status -ne 'Ok' -and $_.SignatureKind -ne 'Developer' })
  $storeBack = [bool](Get-AppxPackage -Name 'Microsoft.WindowsStore' -ErrorAction SilentlyContinue)
  if (-not $after.Count -and ($storeBack -or -not $missing.Count)) { Fixed 'store' "$okN app(s) re-registered; the Store and built-in apps open again$(if (Forced 'store') { '; Store cache reset' })" }
  else { Warn 'store' "$($after.Count) app(s) are still damaged. Open Settings > Apps > Installed apps, pick the app, Advanced options, Repair." }
}

# ---------------------------------------------------------------- Outlook and Office

Area 'office' {
  $c2r = Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Office\ClickToRun\Configuration' -ErrorAction SilentlyContinue
  $apps = 'OUTLOOK.EXE', 'WINWORD.EXE', 'EXCEL.EXE', 'POWERPNT.EXE', 'ONENOTE.EXE'
  $crash = @{}; foreach ($a in $apps) { $c = @(AppCrashes $a 14); if ($c.Count) { $crash[$a] = $c } }
  $disabled = @()
  foreach ($u in (UserHives)) {
    foreach ($ver in '16.0', '15.0') {
      $rk = "$($u.Key)\Software\Microsoft\Office\$ver\Outlook\Resiliency\DisabledItems"
      if (Test-Path -LiteralPath $rk) { $n = (Get-Item -LiteralPath $rk).ValueCount; if ($n) { $disabled += $n } }
    }
  }
  $worst = @($crash.Keys | Where-Object { $crash[$_].Count -ge 2 })
  if (-not $c2r -and -not $worst.Count) {
    if (Get-ChildItem "$env:ProgramFiles\Microsoft Office", "${env:ProgramFiles(x86)}\Microsoft Office" -ErrorAction SilentlyContinue) { Ok 'office' 'Office is installed and not crashing' } else { Skipped 'office' 'Microsoft Office is not installed' }
    return
  }
  if (-not $worst.Count -and -not (Forced 'office')) { Ok 'office' 'Office apps are not crashing'; return }
  foreach ($a in $worst) { Found 'office' "$a crashed $($crash[$a].Count) times in the last 2 weeks (faulting part: $(FaultModule $crash[$a][0]))" }
  if (-not (MayFix 'office' 'Repair Office (switch off a crashing add-in, run Office Quick Repair)?')) { return }
  if (-not (NeedRun 'office')) { return }
  $done = @()
  # 1. a crashing add-in -> switch it off (LoadBehavior 2), saved for undo
  $mods = @($worst | ForEach-Object { FaultModule $crash[$_][0] } | Where-Object { $_ -and $_ -notmatch '^(outlook|winword|excel|powerpnt|mso\d*|mso20win32client|olmapi32|ntdll|kernelbase|ucrtbase|vcruntime\d+|combase|ole32|clr|coreclr)\.(exe|dll)$' } | Select-Object -Unique)
  if ($mods.Count) {
    $addinRoots = @('HKLM:\SOFTWARE\Microsoft\Office', 'HKLM:\SOFTWARE\WOW6432Node\Microsoft\Office') + @(UserHives | ForEach-Object { "$($_.Key)\Software\Microsoft\Office" })
    foreach ($root in $addinRoots) {
      foreach ($app in 'Outlook', 'Word', 'Excel', 'PowerPoint') {
        foreach ($ad in (Get-ChildItem -LiteralPath "$root\$app\Addins" -ErrorAction SilentlyContinue)) {
          $clsid = (Get-ItemProperty -LiteralPath "Registry::HKEY_CLASSES_ROOT\$($ad.PSChildName)\CLSID" -ErrorAction SilentlyContinue).'(default)'
          if (-not $clsid) { continue }
          $dll = (Get-ItemProperty -LiteralPath "Registry::HKEY_CLASSES_ROOT\CLSID\$clsid\InprocServer32" -ErrorAction SilentlyContinue).'(default)'
          if (-not $dll) { $dll = (Get-ItemProperty -LiteralPath "Registry::HKEY_CLASSES_ROOT\WOW6432Node\CLSID\$clsid\InprocServer32" -ErrorAction SilentlyContinue).'(default)' }
          if ($dll -and ($mods -contains (Split-Path -Leaf $dll))) {
            SaveRegValue $ad.PSPath 'LoadBehavior'
            Set-ItemProperty -LiteralPath $ad.PSPath -Name 'LoadBehavior' -Value 2 -Type DWord -ErrorAction SilentlyContinue
            $done += "add-in $($ad.PSChildName) switched off"
          }
        }
      }
    }
  }
  # 2. Outlook: rebuild the offline mail cache (.ost; mail stays on the server). .pst files are never touched.
  # Only when asked for: with IMAP accounts the same file also holds contacts and calendars that exist on this computer only.
  if (Forced 'office') {
    if (Get-Process -Name OUTLOOK -ErrorAction SilentlyContinue) { Warn 'office' 'Outlook is open, so its mail cache was not rebuilt. Close Outlook and run this again.' }
    else {
      foreach ($h in $script:Homes) {
        foreach ($ost in (Get-ChildItem -LiteralPath (Join-Path $h.Home 'AppData\Local\Microsoft\Outlook') -Filter *.ost -ErrorAction SilentlyContinue)) {
          if (QRename $ost.FullName) { $done += 'Outlook mail cache set to rebuild (downloads again from the server)' }
        }
      }
    }
  }
  # 3. Office Quick Repair (offline, keeps settings and files)
  $c2rExe = "$env:CommonProgramFiles\Microsoft Shared\ClickToRun\OfficeClickToRun.exe"
  if ($c2r -and (Test-Path -LiteralPath $c2rExe) -and -not (Get-Process -Name OUTLOOK, WINWORD, EXCEL, POWERPNT -ErrorAction SilentlyContinue)) {
    Record @('NOTE', 'Office Quick Repair ran (restores Office program files only; nothing to undo)')
    $plat = if ($c2r.Platform) { $c2r.Platform } else { 'x64' }
    $cult = if ($c2r.ClientCulture) { $c2r.ClientCulture } else { 'en-us' }
    Native $c2rExe @('scenario=Repair', "platform=$plat", "culture=$cult", 'RepairType=QuickRepair', 'forceappshutdown=False', 'DisplayLevel=False') 2400 | Out-Null
    if ($script:NativeRc -eq 0) { $done += 'Office Quick Repair finished' } else { Detail "quick repair rc $($script:NativeRc)" }
  }
  if ($done.Count) { Fixed 'office' ((($done | Select-Object -Unique) -join '; ') + '. Open the app to check; if Outlook still fails, start it in safe mode: press Win+R, type outlook.exe /safe') }
  else { Warn 'office' 'nothing could be repaired automatically. Close all Office apps, then Settings > Apps > Microsoft 365 > Modify > Online Repair.' }
}

# ---------------------------------------------------------------- printers

Area 'printers' {
  $sp = Get-Service -Name Spooler -ErrorAction SilentlyContinue
  if (-not $sp) { Skipped 'printers' 'the print service is not installed'; return }
  $svc = Get-CimInstance Win32_Service -Filter "Name='Spooler'" -ErrorAction SilentlyContinue
  $crashes = @(RecentEvents 'System' 'Service Control Manager' @(7031, 7034) 7 | Where-Object { $_.Properties.Count -and ([string]$_.Properties[0].Value) -eq $sp.DisplayName }).Count
  $spool = "$env:SystemRoot\System32\spool\PRINTERS"
  $old = @(Get-ChildItem -LiteralPath $spool -File -ErrorAction SilentlyContinue | Where-Object { $_.LastWriteTime -lt (Get-Date).AddMinutes(-$StuckMin) })
  $errJobs = @()
  try { $errJobs = @(Get-Printer -ErrorAction Stop | ForEach-Object { Get-PrintJob -PrinterObject $_ -ErrorAction SilentlyContinue } | Where-Object { [string]$_.JobStatus -match 'Error|Blocked|Deleting' -or $_.SubmittedTime -lt (Get-Date).AddMinutes(-$StuckMin) }) } catch {}
  $problems = @()
  if ($svc.StartMode -eq 'Disabled') { $problems += 'the print service is switched off' }
  elseif ($sp.Status -ne 'Running') { $problems += 'the print service is not running' }
  if ($crashes -ge 2) { $problems += "the print service crashed $crashes times this week" }
  if ($old.Count -or $errJobs.Count) { $problems += "$([Math]::Max([int]($old.Count / 2), $errJobs.Count)) print job(s) stuck for more than $StuckMin minutes" }
  if (-not $problems.Count -and -not (Forced 'printers')) { Ok 'printers' 'print service running, no stuck print jobs'; return }
  foreach ($p in $problems) { Found 'printers' $p }
  if (-not (MayFix 'printers' 'Clear the stuck print queue (jobs are kept) and restart the print service?')) { return }
  if (-not (NeedRun 'printers')) { return }
  if ($svc.StartMode -eq 'Disabled') { SaveService 'Spooler'; Set-Service -Name Spooler -StartupType Automatic }
  try { Stop-Service -Name Spooler -Force -ErrorAction Stop } catch { Detail "stop spooler: $($_.Exception.Message)" }
  Start-Sleep -Seconds 2
  $moved = 0
  foreach ($f in (Get-ChildItem -LiteralPath $spool -File -ErrorAction SilentlyContinue)) { if (QMove $f.FullName) { $moved++ } }
  try { Start-Service -Name Spooler -ErrorAction Stop } catch { Detail "start spooler: $($_.Exception.Message)" }
  Start-Sleep -Seconds 3
  $left = @(Get-ChildItem -LiteralPath $spool -File -ErrorAction SilentlyContinue | Where-Object { $_.LastWriteTime -lt (Get-Date).AddMinutes(-$StuckMin) }).Count
  if ((Get-Service -Name Spooler).Status -eq 'Running' -and -not $left) { Fixed 'printers' "print queue cleared ($moved spool file(s) kept on the stick; undo puts the jobs back), print service running" }
  else { Warn 'printers' 'the print service still has trouble. Restart the computer; if it keeps crashing, remove and re-add the printer in Settings > Printers.' }
}

# ---------------------------------------------------------------- audio

Area 'audio' {
  $problems = @()
  foreach ($n in 'AudioEndpointBuilder', 'Audiosrv') {
    $s = Get-CimInstance Win32_Service -Filter "Name='$n'" -ErrorAction SilentlyContinue
    if ($s -and ($s.State -ne 'Running')) { $problems += "svc:$n" }
  }
  $render = 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\MMDevices\Audio\Render'
  $active = @(Get-ChildItem -LiteralPath $render -ErrorAction SilentlyContinue | Where-Object { (Get-ItemProperty -LiteralPath $_.PSPath -Name DeviceState -ErrorAction SilentlyContinue).DeviceState -eq 1 })
  $badDev = @(Get-PnpDevice -Class AudioEndpoint, MEDIA -ErrorAction SilentlyContinue | Where-Object { $_.Status -eq 'Error' })
  $haveCore = LoadAudio
  $def = ''; $muted = $false; $level = -1
  if ($haveCore -and $active.Count) { try { $def = [UnbrickAudio.Audio]::DefaultId(); if ($def) { $muted = [UnbrickAudio.Audio]::Muted(); $level = [UnbrickAudio.Audio]::Level() } } catch { Detail "audio read: $($_.Exception.Message)" } }
  $what = @()
  if ($problems.Count) { $what += 'the sound service is not running' }
  if ($badDev.Count) { $what += 'the sound device has a driver error' }
  elseif (-not $active.Count) { $what += 'no speakers or headphones are connected or switched on' }
  elseif ($haveCore -and -not $def) { $what += 'no output is chosen for sound' }
  elseif ($muted) { $what += 'sound is muted' }
  elseif ($level -ge 0 -and $level -lt 0.01) { $what += 'the volume is at zero' }
  if (-not $what.Count -and -not (Forced 'audio')) { Ok 'audio' "sound service running, $($active.Count) output(s), not muted"; return }
  foreach ($w in $what) { Found 'audio' $w }
  if (-not (MayFix 'audio' 'Repair sound (restart the sound service, choose an output, unmute)?')) { return }
  if (-not (NeedRun 'audio')) { return }
  foreach ($n in 'AudioEndpointBuilder', 'Audiosrv') {
    $s = Get-CimInstance Win32_Service -Filter "Name='$n'" -ErrorAction SilentlyContinue
    if ($s.StartMode -eq 'Disabled') { SaveService $n; Set-Service -Name $n -StartupType Automatic }
  }
  if ($problems.Count -or (Forced 'audio')) { try { Restart-Service -Name Audiosrv -Force -ErrorAction Stop } catch { try { Start-Service AudioEndpointBuilder, Audiosrv -ErrorAction Stop } catch { Detail "audio svc: $($_.Exception.Message)" } } }
  foreach ($d in $badDev) { Native "$env:SystemRoot\System32\pnputil.exe" @('/restart-device', $d.InstanceId) 60 | Out-Null }
  Start-Sleep -Seconds 3
  if ($haveCore) {
    try {
      $ids = @([UnbrickAudio.Audio]::Active())
      if (-not [UnbrickAudio.Audio]::DefaultId() -and $ids.Count) { Record @('AUDIO_DEFAULT', ''); [UnbrickAudio.Audio]::SetDefault($ids[0]) }
      if ([UnbrickAudio.Audio]::DefaultId()) {
        $m = [UnbrickAudio.Audio]::Muted(); $l = [UnbrickAudio.Audio]::Level()
        if ($m -or ($l -ge 0 -and $l -lt 0.01)) { Record @('AUDIO_VOL', [string]$l, [string]$m); [UnbrickAudio.Audio]::SetMute($false); if ($l -lt 0.01) { [UnbrickAudio.Audio]::SetLevel(0.5) } }
      }
    } catch { Detail "audio fix: $($_.Exception.Message)" }
  }
  $okSvc = (Get-Service Audiosrv -ErrorAction SilentlyContinue).Status -eq 'Running'
  $okDef = (-not $haveCore) -or ([UnbrickAudio.Audio]::DefaultId() -and -not [UnbrickAudio.Audio]::Muted())
  if ($okSvc -and $okDef) { Fixed 'audio' 'sound service running, an output is chosen and it is not muted' }
  else { Warn 'audio' 'sound is still missing. Check the speaker cable or Bluetooth headphones; in Settings > System > Sound pick your output; restart if none is listed.' }
}

# ---------------------------------------------------------------- Bluetooth

Area 'bluetooth' {
  $radios = @(Get-PnpDevice -Class Bluetooth -ErrorAction SilentlyContinue | Where-Object { $_.Present })
  if (-not $radios.Count) { Skipped 'bluetooth' 'this computer has no Bluetooth'; return }
  $bad = @($radios | Where-Object { $_.Status -eq 'Error' })
  $svc = Get-CimInstance Win32_Service -Filter "Name='bthserv'" -ErrorAction SilentlyContinue
  $what = @()
  if ($svc -and $svc.StartMode -eq 'Disabled') { $what += 'the Bluetooth service is switched off' }
  if ($bad.Count) { $what += "$($bad.Count) Bluetooth part(s) have a driver error" }
  if (-not $what.Count -and -not (Forced 'bluetooth')) { Ok 'bluetooth' 'Bluetooth adapter and service healthy'; return }
  foreach ($w in $what) { Found 'bluetooth' $w }
  if (-not (MayFix 'bluetooth' 'Restart Bluetooth (paired devices are kept)?')) { return }
  if (-not (NeedRun 'bluetooth')) { return }
  if ($svc.StartMode -eq 'Disabled') { SaveService 'bthserv'; Set-Service -Name bthserv -StartupType Manual }
  try { Restart-Service -Name bthserv -Force -ErrorAction Stop } catch { try { Start-Service bthserv -ErrorAction Stop } catch { Detail "bthserv: $($_.Exception.Message)" } }
  foreach ($d in (@($bad) + $(if (Forced 'bluetooth') { @($radios | Where-Object { $_.FriendlyName -match 'Bluetooth' -and $_.InstanceId -match '^USB|^PCI' }) } else { @() }))) {
    Native "$env:SystemRoot\System32\pnputil.exe" @('/restart-device', $d.InstanceId) 60 | Out-Null
  }
  Start-Sleep -Seconds 4
  $still = @(Get-PnpDevice -Class Bluetooth -ErrorAction SilentlyContinue | Where-Object { $_.Present -and $_.Status -eq 'Error' }).Count
  if (-not $still -and (Get-Service bthserv).Status -eq 'Running') { Fixed 'bluetooth' 'Bluetooth restarted; paired devices kept' }
  else { Warn 'bluetooth' 'Bluetooth still has a driver error. Shut down fully (hold Shift while clicking Shut down), start again, then update the Bluetooth driver from the maker''s website.' }
}

# ---------------------------------------------------------------- Wi-Fi

function WifiAdapter { Get-NetAdapter -Physical -ErrorAction SilentlyContinue | Where-Object { $_.NdisPhysicalMedium -eq 9 -or $_.PhysicalMediaType -match '802\.11' } | Select-Object -First 1 }
function Online { return [bool](Get-NetConnectionProfile -ErrorAction SilentlyContinue | Where-Object { [string]$_.IPv4Connectivity -eq 'Internet' }) }

Area 'wifi' {
  $ad = WifiAdapter
  if (-not $ad) { Skipped 'wifi' 'this computer has no Wi-Fi'; return }
  $netsh = "$env:SystemRoot\System32\netsh.exe"
  $wlan = Get-CimInstance Win32_Service -Filter "Name='WlanSvc'" -ErrorAction SilentlyContinue
  if ($wlan -and $wlan.State -ne 'Running') {
    Found 'wifi' 'the Wi-Fi service (WLAN AutoConfig) is not running'
    if (-not (MayFix 'wifi' 'Start the Wi-Fi service?')) { return }
    if (-not (NeedRun 'wifi')) { return }
    if ($wlan.StartMode -eq 'Disabled') { SaveService 'WlanSvc'; Set-Service WlanSvc -StartupType Automatic }
    try { Start-Service WlanSvc -ErrorAction Stop } catch { Detail "wlansvc: $($_.Exception.Message)" }
    Start-Sleep -Seconds 5
    if ((Get-Service WlanSvc).Status -eq 'Running') { Fixed 'wifi' 'Wi-Fi service started' } else { Warn 'wifi' 'the Wi-Fi service will not start. Restart the computer.'; return }
  }
  $ad = WifiAdapter
  if ($ad.Status -eq 'Disabled') {
    if ((Online) -and -not (Forced 'wifi')) { Ok 'wifi' 'Wi-Fi is switched off, but this computer is online another way'; return }
    Found 'wifi' 'the Wi-Fi adapter is switched off and this computer is offline'
    if (-not (MayFix 'wifi' 'Switch Wi-Fi on?')) { return }
    if (-not (NeedRun 'wifi')) { return }
    Record @('NETADAPTER_DISABLE', $ad.Name)
    Enable-NetAdapter -Name $ad.Name -Confirm:$false -ErrorAction SilentlyContinue
    Start-Sleep -Seconds 12; $ad = WifiAdapter
  }
  if ($ad.Status -eq 'Up' -and ((Online) -or -not (Forced 'wifi'))) {
    if (Online) { Ok 'wifi' 'Wi-Fi connected and online' } else { Ok 'wifi' 'Wi-Fi connected (no internet behind it right now; check the router)' }
    return
  }
  if ((Online) -and -not (Forced 'wifi')) { Ok 'wifi' 'Wi-Fi is not connected, but this computer is online another way'; return }
  # disconnected: is a saved network in range?  Profiles are exported first (encrypted, never as plain text)
  $tmp = Join-Path $env:TEMP "unbrick-wlan-$Stamp"; New-Item -ItemType Directory -Force -Path $tmp | Out-Null
  Native $netsh @('wlan', 'export', 'profile', "folder=$tmp") | Out-Null
  $saved = @(); foreach ($x in (Get-ChildItem -LiteralPath $tmp -Filter *.xml -ErrorAction SilentlyContinue)) { try { $xml = [xml][IO.File]::ReadAllText($x.FullName); $saved += [pscustomobject]@{ Name = $xml.WLANProfile.name; Ssid = $xml.WLANProfile.SSIDConfig.SSID.name; File = $x.FullName } } catch {} }
  $vis = @((Native $netsh @('wlan', 'show', 'networks')) -split "`r?`n" | Where-Object { $_ -match '^SSID \d+ : (.+)$' } | ForEach-Object { ($_ -replace '^SSID \d+ : ', '').Trim() })
  $pick = $saved | Where-Object { $vis -contains $_.Ssid } | Select-Object -First 1
  if (-not $pick) { Remove-Item -LiteralPath $tmp -Recurse -Force -ErrorAction SilentlyContinue; Ok 'wifi' 'Wi-Fi is on; none of your saved networks is in range right now'; return }
  Found 'wifi' 'a saved Wi-Fi network is in range but not connected'
  if (-not (MayFix 'wifi' 'Reconnect (forget and re-join the network; its saved password is kept)?')) { Remove-Item -LiteralPath $tmp -Recurse -Force -ErrorAction SilentlyContinue; return }
  if (-not (NeedRun 'wifi')) { return }
  Native $netsh @('wlan', 'connect', "name=$($pick.Name)") | Out-Null
  Start-Sleep -Seconds 12
  if ((WifiAdapter).Status -ne 'Up') {
    # forget and re-join: the exported profile (with its encrypted password) is kept on the stick and re-added at once
    $rel = QCopy $pick.File
    Record @('WLAN_PROFILE', $pick.Name, $rel)
    Native $netsh @('wlan', 'delete', 'profile', "name=$($pick.Name)") | Out-Null
    Native $netsh @('wlan', 'add', 'profile', "filename=$($pick.File)", 'user=all') | Out-Null
    Native $netsh @('wlan', 'connect', "name=$($pick.Name)") | Out-Null
    Start-Sleep -Seconds 15
  }
  Remove-Item -LiteralPath $tmp -Recurse -Force -ErrorAction SilentlyContinue
  $back = (Native $netsh @('wlan', 'show', 'profiles')) -match [regex]::Escape($pick.Name)
  if ((WifiAdapter).Status -eq 'Up') { Fixed 'wifi' "reconnected to your saved Wi-Fi network (all saved networks kept$(if (-not $back) { '; WARNING the network profile needs re-adding' }))" }
  else { Warn 'wifi' 'could not reconnect. Your saved networks are kept. Restart the router, then click the Wi-Fi icon and pick your network.' }
}

# ---------------------------------------------------------------- Windows Search index

Area 'search' {
  $s = Get-CimInstance Win32_Service -Filter "Name='WSearch'" -ErrorAction SilentlyContinue
  if (-not $s) { Skipped 'search' 'Windows Search is not installed'; return }
  if ($s.StartMode -eq 'Disabled' -and -not (Forced 'search')) { Ok 'search' 'Windows Search is switched off (on purpose?). Run with -Force search to switch it on.'; return }
  $errs = @(RecentEvents 'Application' 'Microsoft-Windows-Search' $null 7 2).Count
  $what = @()
  if ($s.StartMode -eq 'Disabled') { $what += 'Windows Search is switched off' }
  elseif ($s.State -ne 'Running') { $what += 'the search service is not running' }
  if ($errs -ge 5) { $what += "the search index reported $errs errors this week" }
  if (-not $what.Count -and -not (Forced 'search')) { Ok 'search' 'search service running, index healthy'; return }
  foreach ($w in $what) { Found 'search' $w }
  if (-not (MayFix 'search' 'Rebuild the search index (the old one is kept, renamed)?')) { return }
  if (-not (NeedRun 'search')) { return }
  if ($s.StartMode -eq 'Disabled') { SaveService 'WSearch'; Set-Service WSearch -StartupType Automatic }
  $rebuild = ($errs -ge 5) -or (Forced 'search')
  if ($rebuild) {
    try { Stop-Service WSearch -Force -ErrorAction Stop } catch { Detail "wsearch stop: $($_.Exception.Message)" }
    Start-Sleep -Seconds 2
    $idx = "$env:ProgramData\Microsoft\Search\Data\Applications\Windows"
    QRename $idx | Out-Null
    SaveRegValue 'HKLM:\SOFTWARE\Microsoft\Windows Search' 'SetupCompletedSuccessfully'
    Set-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows Search' -Name SetupCompletedSuccessfully -Value 0 -Type DWord -ErrorAction SilentlyContinue
  }
  try { Start-Service WSearch -ErrorAction Stop } catch { Detail "wsearch start: $($_.Exception.Message)" }
  Start-Sleep -Seconds 5
  if ((Get-Service WSearch).Status -eq 'Running') { Fixed 'search' $(if ($rebuild) { 'search index is rebuilding in the background (searches are slower for a while; old index kept, renamed)' } else { 'search service started' }) }
  else { Warn 'search' 'the search service won''t start. Restart the computer and run this again.' }
}

# ---------------------------------------------------------------- Explorer, icon and thumbnail caches

Area 'shell' {
  $ex = @(AppCrashes 'explorer.exe' 7)
  $running = [bool](Get-Process -Name explorer -ErrorAction SilentlyContinue)
  if ($ex.Count -lt 3 -and $running -and -not (Forced 'shell')) { Ok 'shell' "File Explorer and the taskbar are not crashing ($($ex.Count) crash(es) this week)"; return }
  if (-not $running) { Found 'shell' 'File Explorer and the taskbar are not running' }
  if ($ex.Count -ge 3) { Found 'shell' "File Explorer crashed $($ex.Count) times this week (faulting part: $(FaultModule $ex[0]))" }
  if (-not (MayFix 'shell' 'Restart Explorer and rebuild its icon and thumbnail caches?')) { return }
  if (-not (NeedRun 'shell')) { return }
  $blocked = ''
  $mod = FaultModule $ex[0]
  if ($mod -and $mod -notmatch '^(explorer\.exe|ntdll|kernelbase|shell32|windows\.storage|twinui|combase|ucrtbase|msvcrt|user32|ExplorerFrame)' ) {
    # a third-party shell extension: block it (saved; undo unblocks)
    $hit = Get-ChildItem 'Registry::HKEY_LOCAL_MACHINE\SOFTWARE\Classes\CLSID' -ErrorAction SilentlyContinue | Where-Object {
      $d = (Get-ItemProperty -LiteralPath "$($_.PSPath)\InprocServer32" -ErrorAction SilentlyContinue).'(default)'; $d -and ((Split-Path -Leaf $d) -ieq $mod) } | Select-Object -First 1
    if ($hit) {
      $bk = 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Shell Extensions\Blocked'
      if (-not (Test-Path $bk)) { New-Item -Path $bk -Force | Out-Null }
      SaveRegValue $bk $hit.PSChildName
      New-ItemProperty -LiteralPath $bk -Name $hit.PSChildName -Value '' -PropertyType String -Force | Out-Null
      $blocked = "; add-on $mod (a third-party Explorer extension) blocked"
    }
  }
  $script:Force = "$Force,iconcache"
  if (-not $running) { Start-Process explorer.exe; Start-Sleep -Seconds 3 }
  Fixed 'shell' "Explorer repaired$blocked; icon and thumbnail caches rebuild next"
}

Area 'iconcache' {
  $me = $script:Homes | Where-Object { $_.Sid -eq $MySid } | Select-Object -First 1
  if (-not $me) { Skipped 'iconcache' 'the icon cache can only be rebuilt for the account running Unbrick'; return }
  $dir = Join-Path $me.Home 'AppData\Local\Microsoft\Windows\Explorer'
  $files = @(Get-ChildItem -LiteralPath $dir -Filter '*cache_*.db' -File -ErrorAction SilentlyContinue) + @(Get-Item -LiteralPath (Join-Path $me.Home 'AppData\Local\IconCache.db') -ErrorAction SilentlyContinue)
  $size = ($files | Measure-Object Length -Sum).Sum
  $huge = $size -gt 2GB
  if (-not $huge -and -not (Forced 'iconcache')) { Ok 'iconcache' 'icon and thumbnail caches look normal (run with -Force iconcache if icons are blank or wrong)'; return }
  if ($huge) { Found 'iconcache' ("the thumbnail cache has grown to {0:N1} GB" -f ($size / 1GB)) }
  if (-not (MayFix 'iconcache' 'Rebuild the icon and thumbnail caches (Explorer restarts for a moment)?')) { return }
  if (-not (NeedRun 'iconcache')) { return }
  Stop-Process -Name explorer -Force -ErrorAction SilentlyContinue
  Start-Sleep -Seconds 2
  $n = 0
  foreach ($f in $files) { if ($f -and (Test-Path -LiteralPath $f.FullName)) { if ($size -gt 500MB) { if (QRename $f.FullName) { $n++ } } else { if (QMove $f.FullName) { $n++ } } } }
  Start-Process explorer.exe
  Start-Sleep -Seconds 3
  Native "$env:SystemRoot\System32\ie4uinit.exe" @('-show') 30 | Out-Null
  if (Get-Process -Name explorer -ErrorAction SilentlyContinue) { Fixed 'iconcache' "$n icon/thumbnail cache file(s) set aside; Windows builds fresh ones (old ones kept; undo puts them back)" }
  else { Warn 'iconcache' 'Explorer did not come back. Press Ctrl+Shift+Esc, File > Run new task, type explorer and press Enter.' }
}

# ---------------------------------------------------------------- slow start-up: measured, ranked, switched off reversibly

$KeepStartup = 'SecurityHealth|Windows ?Defender|MsMpEng|Realtek|RtkAud|Waves|MaxxAudio|Synaptics|ETD|Elan|Alps|igfx|Intel|NVIDIA|AMD|Radeon|OneDrive|Dropbox|Google ?Drive|iCloud|1Password|Bitwarden|LastPass|KeePass|VPN|WireGuard|Tailscale|Backup|Unbrick|Avast|AVG|Norton|McAfee|Kaspersky|ESET|Bitdefender|Malwarebytes|Sophos|Trend|Webroot|Logitech|Logi|Razer|Corsair|Wacom|Bluetooth|Touchpad|Pen|Qustodio|NetNanny|Net Nanny|Covenant|Securly|GoGuardian|Lightspeed|SmoothWall|Family|AdGuard|TeamViewer|AnyDesk|RustDesk|Splashtop|ScreenConnect|AutoHotkey|\.(bat|cmd|ps1|vbs|ahk|py)\b'

Area 'startup' {
  $perf = 'Microsoft-Windows-Diagnostics-Performance/Operational'
  $boots = @(); $slowApps = @{}
  try {
    foreach ($e in (Get-WinEvent -LogName $perf -FilterXPath '*[System[(EventID=100 or EventID=101)]]' -MaxEvents 300 -ErrorAction Stop)) {
      $x = [xml]$e.ToXml(); $d = @{}; foreach ($n in $x.Event.EventData.Data) { $d[$n.Name] = $n.'#text' }
      if ($e.Id -eq 100 -and $d.BootTime) { $boots += [int]$d.BootTime }
      if ($e.Id -eq 101 -and $d.Name) { $k = ([string]$d.Name).ToLower(); if (-not $slowApps[$k]) { $slowApps[$k] = 0 }; $slowApps[$k] += [int]$d.DegradationTime }
    }
  } catch { Detail "perf log: $($_.Exception.Message)" }
  $avgBoot = 0; if ($boots.Count) { $avgBoot = [int](($boots | Select-Object -First 5 | Measure-Object -Average).Average / 1000) }
  # start-up entries
  $entries = @()
  $runKeys = @(@{ K = 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Run'; A = 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run' },
               @{ K = 'HKLM:\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Run'; A = 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run32' })
  foreach ($u in (UserHives)) { $runKeys += @{ K = "$($u.Key)\Software\Microsoft\Windows\CurrentVersion\Run"; A = "$($u.Key)\Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run" } }
  foreach ($rk in $runKeys) {
    $k = Get-Item -LiteralPath $rk.K -ErrorAction SilentlyContinue; if (-not $k) { continue }
    foreach ($n in $k.GetValueNames()) {
      $cmd = [string]$k.GetValue($n)
      $exe = if ($cmd -match '^\s*"([^"]+)"') { $Matches[1] } else { ($cmd -split '\s+')[0] }
      $state = (Get-ItemProperty -LiteralPath $rk.A -Name $n -ErrorAction SilentlyContinue).$n
      $off = ($state -is [byte[]]) -and $state.Count -gt 0 -and ($state[0] % 2 -eq 1)
      $entries += [pscustomobject]@{ Name = $n; Exe = [Environment]::ExpandEnvironmentVariables($exe); Approved = $rk.A; Off = $off }
    }
  }
  foreach ($sf in @("$env:ProgramData\Microsoft\Windows\Start Menu\Programs\StartUp") + @($script:Homes | ForEach-Object { Join-Path $_.Home 'AppData\Roaming\Microsoft\Windows\Start Menu\Programs\Startup' })) {
    foreach ($f in (Get-ChildItem -LiteralPath $sf -File -ErrorAction SilentlyContinue | Where-Object { $_.Name -ne 'desktop.ini' })) {
      $target = $f.FullName
      if ($f.Extension -eq '.lnk') { try { $target = (New-Object -ComObject WScript.Shell).CreateShortcut($f.FullName).TargetPath } catch {} }
      $appr = if ($sf -like "$env:ProgramData*") { 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\StartupFolder' } else {
        $sid = ($script:Homes | Where-Object { $sf.StartsWith($_.Home, [StringComparison]::OrdinalIgnoreCase) } | Select-Object -First 1).Sid
        "Registry::HKEY_USERS\$sid\Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\StartupFolder" }
      $state = (Get-ItemProperty -LiteralPath $appr -Name $f.Name -ErrorAction SilentlyContinue).($f.Name)
      $off = ($state -is [byte[]]) -and $state.Count -gt 0 -and ($state[0] % 2 -eq 1)
      $entries += [pscustomobject]@{ Name = $f.Name; Exe = $target; Approved = $appr; Off = $off }
    }
  }
  $entries = @($entries | Where-Object { -not $_.Off })
  # measure: start-up delay Windows recorded (event 101) + average CPU and disk use of the running program
  $procs = @(Get-CimInstance Win32_Process -ErrorAction SilentlyContinue)
  foreach ($e in $entries) {
    $leaf = if ($e.Exe) { (Split-Path -Leaf $e.Exe).ToLower() } else { '' }
    $delay = 0; if ($leaf -and $slowApps.ContainsKey($leaf)) { $delay = $slowApps[$leaf] }
    $cpu = 0.0; $io = 0
    foreach ($p in ($procs | Where-Object { $_.ExecutablePath -and $_.ExecutablePath -ieq $e.Exe })) {
      $age = ((Get-Date) - $p.CreationDate).TotalSeconds; if ($age -lt 1) { $age = 1 }
      $cpu += (($p.KernelModeTime + $p.UserModeTime) / 1e7) / $age * 100
      $io += ($p.ReadTransferCount + $p.WriteTransferCount)
    }
    $e | Add-Member -NotePropertyName DelayMs -NotePropertyValue $delay
    $e | Add-Member -NotePropertyName Cpu -NotePropertyValue ([Math]::Round($cpu, 1))
    $e | Add-Member -NotePropertyName IoMB -NotePropertyValue ([int]($io / 1MB))
    $e | Add-Member -NotePropertyName Score -NotePropertyValue ($delay / 1000 + $cpu * 2 + $io / 100MB)
  }
  $ranked = @($entries | Sort-Object Score -Descending)
  if (-not $ranked.Count) { Ok 'startup' 'no start-up programs'; return }
  Line ('  start-up took about {0}s (average of the last starts). Heaviest start-up programs (measured): {1}' -f $(if ($avgBoot) { $avgBoot } else { '?' }), (($ranked | Select-Object -First 5 | ForEach-Object { '{0} (delay {1:N1}s, CPU {2}%, disk {3} MB)' -f $_.Name, ($_.DelayMs / 1000), $_.Cpu, $_.IoMB }) -join ', '))
  if ($IsManaged -and -not (Forced 'startup')) { Ok 'startup' 'this PC is managed by an organisation, so its start-up programs were left alone'; return }
  $slow = $avgBoot -ge 90 -or (Forced 'startup')
  $heavy = @($ranked | Where-Object { ($_.Name + ' ' + $_.Exe) -notmatch $KeepStartup -and $_.Exe -notmatch '\\Windows\\' -and ($_.DelayMs -ge 3000 -or $_.Cpu -ge 5) } | Select-Object -First 3)
  if (-not $slow -or -not $heavy.Count) { Ok 'startup' $(if ($slow) { 'start-up is slow, but nothing safe to switch off stands out; see the list above' } else { "start-up time is normal ($avgBoot s)" }); return }
  Found 'startup' "start-up is slow ($avgBoot s); heaviest: $(($heavy | ForEach-Object { $_.Name }) -join ', ')"
  if (-not (MayFix 'startup' 'Stop these starting automatically (they stay installed; same as Task Manager > Startup > Disable)?')) { return }
  if (-not (NeedRun 'startup')) { return }
  $n = 0
  foreach ($h in $heavy) {
    if (-not (Test-Path -LiteralPath $h.Approved)) { New-Item -Path $h.Approved -Force | Out-Null }
    SaveRegValue $h.Approved $h.Name
    $bytes = [byte[]](@(3, 0, 0, 0) + [BitConverter]::GetBytes((Get-Date).ToFileTime()))
    New-ItemProperty -LiteralPath $h.Approved -Name $h.Name -PropertyType Binary -Value $bytes -Force | Out-Null
    $chk = (Get-ItemProperty -LiteralPath $h.Approved -Name $h.Name -ErrorAction SilentlyContinue).($h.Name)
    if ($chk -is [byte[]] -and $chk[0] -eq 3) { $n++ }
  }
  if ($n -eq $heavy.Count) { Fixed 'startup' "$n heavy start-up program(s) switched off for the next start (still installed; turn them back on in Task Manager > Startup, or undo)" }
  else { Warn 'startup' 'some start-up programs could not be switched off.' }
}

# ---------------------------------------------------------------- clock and time zone

Area 'clock' {
  $tz = (Get-TimeZone).Id
  $par = 'HKLM:\SYSTEM\CurrentControlSet\Services\W32Time\Parameters'
  $type = (Get-ItemProperty $par -Name Type -ErrorAction SilentlyContinue).Type
  $net = InternetUtc
  $skew = $null; if ($net) { $skew = [Math]::Abs(((Get-Date).ToUniversalTime() - $net).TotalSeconds) }
  $autoOff = ($type -eq 'NoSync')
  if (-not $autoOff -and ($null -eq $skew -or $skew -lt 120) -and -not (Forced 'clock')) {
    Ok 'clock' ("clock {0}, set automatically, time zone {1}" -f $(if ($null -ne $skew) { "is right (within $([int]$skew)s of internet time)" } else { 'not compared (offline)' }), $tz); return
  }
  if ($null -ne $skew -and $skew -ge 120) {
    $hint = if ([Math]::Abs($skew - [Math]::Round($skew / 3600) * 3600) -lt 90 -and $skew -ge 3500) { ' (a whole number of hours: often another system on this PC, like Linux, storing the time differently)' } else { '' }
    Found 'clock' ("the clock is wrong by {0} minute(s){1}; websites and updates can fail because of it" -f [int]($skew / 60), $hint)
  }
  if ($autoOff) { Found 'clock' 'set time automatically is switched off' }
  if (-not (MayFix 'clock' 'Switch automatic time on and correct the clock?')) { return }
  if (-not (NeedRun 'clock')) { return }
  if ($autoOff) { SaveRegValue $par 'Type'; Set-ItemProperty $par -Name Type -Value 'NTP' -ErrorAction SilentlyContinue }
  $w = Get-CimInstance Win32_Service -Filter "Name='W32Time'" -ErrorAction SilentlyContinue
  if ($w.StartMode -eq 'Disabled') { SaveService 'W32Time'; Set-Service W32Time -StartupType Manual }
  try { Restart-Service W32Time -Force -ErrorAction Stop } catch { try { Start-Service W32Time -ErrorAction Stop } catch { Detail "w32time: $($_.Exception.Message)" } }
  Native "$env:SystemRoot\System32\w32tm.exe" @('/config', '/update') 30 | Out-Null
  Native "$env:SystemRoot\System32\w32tm.exe" @('/resync', '/force') 60 | Out-Null
  Start-Sleep -Seconds 3
  $net = InternetUtc
  if ($net -and [Math]::Abs(((Get-Date).ToUniversalTime() - $net).TotalSeconds) -ge 120) {
    Record @('NOTE', 'clock set from internet time')
    try { Set-Date -Date $net.ToLocalTime() -ErrorAction Stop | Out-Null } catch { Detail "set-date: $($_.Exception.Message)" }
    $net = InternetUtc
  }
  if (-not $net) { Warn 'clock' "the clock couldn't be compared because this PC is offline. Check it once you're online." }
  elseif ([Math]::Abs(((Get-Date).ToUniversalTime() - $net).TotalSeconds) -lt 120) { Fixed 'clock' "automatic time on, clock correct (time zone $tz; if the hour is wrong, pick your zone in Settings > Time & language)" }
  else { Warn 'clock' 'the clock could not be corrected. If it resets after every power-off, the small battery on the main board is flat.' }
}

# ---------------------------------------------------------------- end

if ($script:RunDir -and (Test-Path -LiteralPath (Join-Path $script:RunDir 'restore.log'))) {
  if ((Get-Item -LiteralPath (Join-Path $script:RunDir 'restore.log')).Length -gt 0) {
    Line "  UNDO: to put back every change from this run: powershell -NoProfile -ExecutionPolicy Bypass -File ScanAndFix\fixers\apps\apps-windows.ps1 -Undo $($script:RunId)"
  } else {
    Remove-Item -LiteralPath (Join-Path $script:RunDir 'restore.log') -Force -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath (Join-Path $script:RunDir 'files') -Force -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath $script:RunDir -Force -ErrorAction SilentlyContinue
  }
}
Line "  APPS-SUMMARY: found $($script:Found), fixed $($script:FixedN), needs you $($script:Left)"
if ($script:Left -gt 0) { exit 2 }
if ($script:Found -gt 0) { exit 1 }
exit 0
