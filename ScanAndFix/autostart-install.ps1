# Auto-start on plug-in, for Windows (Mac and Linux: autostart-install.sh).
#
#   powershell -ExecutionPolicy Bypass -File autostart-install.ps1 install [-Yes]   one-time set-up, from the stick to trust
#   powershell -ExecutionPolicy Bypass -File autostart-install.ps1 uninstall
#   powershell -ExecutionPolicy Bypass -File autostart-install.ps1 status
#
# After install, plugging in a stick named "Unbrick" with MANIFEST.sha256 at its root starts
# windows-scan-fix.ps1 -Mode auto with no clicks, and shows the logged-in user a notification.
# A scheduled task (runs as SYSTEM) is triggered by the "disk arrived" events Windows logs.
#
# Security: only a stick whose repair files match the fingerprints recorded at install time is run.
# The files are copied to a folder only administrators can write, checked there and run from there,
# so nothing on the stick (which any user can write to) can change after the check. A different
# stick that is merely named Unbrick runs nothing.
#
# Internal actions: "run" (the scheduled task) and "toast" (shows the notification in the user's session).
param([Parameter(Position = 0)][string]$Action = '', [switch]$Yes,
      [Parameter(ValueFromRemainingArguments = $true)][string[]]$Rest)
if ($Rest -and ($Rest | Where-Object { $_ -match '^(--yes|-y|/y)$' })) { $Yes = [switch]$true }

$ErrorActionPreference = 'Stop'
if (-not $env:ProgramData -or -not $env:SystemRoot) { Write-Host 'This is the Windows auto-start. On a Mac or Linux, use autostart-install.sh instead.'; exit 1 }
$Base       = Join-Path $env:ProgramData 'Unbrick-AutoStart'
$Bin        = Join-Path $Base 'unbrick-autostart.ps1'
$Trusted    = Join-Path $Base 'trusted.sha256'
$StageRoot  = Join-Path $Base 'stage'
$LogFile    = Join-Path $Base 'autostart.log'
$NoticeFile = Join-Path $Base 'notice.txt'
$TaskName   = 'Unbrick Auto-Start'
$NoticeTask = 'Unbrick Auto-Start Notice'
$ScanRel    = 'ScanAndFix/windows-scan-fix.ps1'
# the parts of the stick that run during an automatic repair; everything else is only read as data
$Scope      = @('ScanAndFix', 'Tools/Windows/clamav', 'Tools/Windows/testdisk', 'Tools/Windows/7zr.exe', 'Tools/Windows/python')
$Channels   = @(@{ Log = 'Microsoft-Windows-Partition/Diagnostic'; Id = 1006 },
                @{ Log = 'Microsoft-Windows-DriverFrameworks-UserMode/Operational'; Id = 2003 })
$PowerShell = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
$Step = 'starting'

function Say($t) { Write-Host $t }
function Log($t) {
  try { Add-Content -LiteralPath $LogFile -Value ('{0} {1}' -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $t) -Encoding UTF8 } catch { }
}
function Trim-Log {
  try { if ((Test-Path -LiteralPath $LogFile) -and (Get-Item -LiteralPath $LogFile).Length -gt 262144) {
    $keep = Get-Content -LiteralPath $LogFile -Tail 1000; Set-Content -LiteralPath $LogFile -Value $keep -Encoding UTF8 } } catch { }
}
function Is-Admin {
  ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}
function Native {   # run a Windows tool quietly; returns its exit code (its error text is never shown)
  $exe, $rest = $args
  $old = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
  try { & $exe @rest 2>&1 | Out-Null; return $LASTEXITCODE } catch { return 1 } finally { $ErrorActionPreference = $old }
}
function Get-Sha($path) { (Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash.ToLowerInvariant() }
function Win-Path($root, $rel) { Join-Path $root ($rel -replace '/', '\') }
function Is-Junk($rel) {
  $name = ($rel -split '/')[-1]
  if ($name -eq '.DS_Store' -or $name -like '._*' -or $name -eq 'Thumbs.db' -or $name -eq 'desktop.ini') { return $true }
  return ("/$rel/" -like '*/__pycache__/*')
}
function Is-SafeRel($rel) {
  if (-not $rel -or $rel.StartsWith('/') -or $rel.Contains('\') -or $rel.Contains(':')) { return $false }
  foreach ($part in ($rel -split '/')) { if ($part -eq '' -or $part -eq '.' -or $part -eq '..') { return $false } }
  return $true
}
function Is-ScopeRoot($rel) { foreach ($s in $Scope) { if ($rel -eq $s) { return $true } }; return $false }
function Is-ScopeParent($rel) { foreach ($s in $Scope) { if ($s.StartsWith("$rel/", [StringComparison]::OrdinalIgnoreCase)) { return $true } }; return $false }   # e.g. Tools, Tools/Windows
function Is-Link($path) {
  try { return [bool]([IO.File]::GetAttributes($path) -band [IO.FileAttributes]::ReparsePoint) } catch { return $false }
}
function Read-Manifest($file) {   # "hash  path" lines (sha256sum style) -> hashtable path -> hash (Windows paths ignore case)
  $map = @{}
  foreach ($line in [IO.File]::ReadAllLines($file)) {
    $l = $line.TrimEnd("`r")
    if ($l.Length -lt 66 -or $l[64] -ne ' ' -or $l.Substring(0, 64) -notmatch '^[0-9a-fA-F]{64}$') { continue }
    $p = if ($l[65] -eq ' ' -or $l[65] -eq '*') { $l.Substring(66) } else { $l.Substring(65) }
    $p = ($p -replace '\\', '/') -replace '^\./', ''
    $map[$p] = $l.Substring(0, 64).ToLowerInvariant()
  }
  return $map
}
function List-Scope($stick) {
  $root = $stick.TrimEnd('\')
  $out = New-Object System.Collections.Generic.List[string]
  foreach ($s in $Scope) {
    $p = Win-Path $stick $s
    if (Test-Path -LiteralPath $p -PathType Leaf) { if (-not (Is-Link $p)) { $out.Add($s) } }
    elseif (Test-Path -LiteralPath $p -PathType Container) {
      Get-ChildItem -LiteralPath $p -Recurse -File -Force -ErrorAction SilentlyContinue |
        Where-Object { -not ($_.Attributes -band [IO.FileAttributes]::ReparsePoint) } |
        ForEach-Object { $rel = $_.FullName.Substring($root.Length + 1) -replace '\\', '/'; if (-not (Is-Junk $rel)) { $out.Add($rel) } }
    }
  }
  return ($out | Sort-Object)
}
function Copy-Plain($src, $dst) {   # content only: no alternate streams, no "downloaded from the internet" mark
  $in = [IO.File]::OpenRead($src)
  try { $o = [IO.File]::Create($dst); try { $in.CopyTo($o) } finally { $o.Close() } } finally { $in.Close() }
}
function Lock-Folder($dir) {   # SYSTEM and administrators may change it; users may only read
  if ((Test-Path -LiteralPath $dir) -and (Is-Link $dir)) { [IO.Directory]::Delete($dir) }
  if (-not (Test-Path -LiteralPath $dir)) { New-Item -ItemType Directory -Path $dir -Force | Out-Null }
  [void](Native icacls.exe $dir /setowner '*S-1-5-32-544' /T /C /Q)
  if ((Native icacls.exe $dir /inheritance:r /grant:r '*S-1-5-18:(OI)(CI)F' '*S-1-5-32-544:(OI)(CI)F' '*S-1-5-32-545:(OI)(CI)RX' /Q) -ne 0) { throw 'acl' }
  [void](Native icacls.exe (Join-Path $dir '*') /reset /T /C /Q)
}
function Write-Utf8($path, $lines) { [IO.File]::WriteAllLines($path, [string[]]$lines, (New-Object Text.UTF8Encoding $false)) }

# ---------- staging: copy, check, run from a folder only administrators can write ----------
function Stage-Files($stick, $stage) {   # 'ok', 'untrusted' or 'unreadable'
  $n = 0
  foreach ($line in [IO.File]::ReadAllLines($Trusted)) {
    $i = $line.IndexOf('  '); if ($i -ne 64) { continue }
    $h = $line.Substring(0, 64); $rel = $line.Substring(66)
    if (-not (Is-SafeRel $rel)) { return 'untrusted' }
    $src = Win-Path $stick $rel; $dst = Win-Path $stage $rel
    if (-not (Test-Path -LiteralPath $src -PathType Leaf) -or (Is-Link $src)) { Log "not run: the stick is missing a trusted file ($rel)"; return 'untrusted' }
    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $dst) | Out-Null
    try { Copy-Plain $src $dst } catch { Log "not run: a file on the stick couldn't be read ($rel)"; return 'unreadable' }
    if ((Get-Sha $dst) -ne $h) { Log "not run: a file on the stick differs from the trusted copy ($rel)"; return 'untrusted' }
    $n++
  }
  if ($n -eq 0 -or -not (Test-Path -LiteralPath (Win-Path $stage $ScanRel))) { Log 'not run: no trusted repair script'; return 'untrusted' }
  Log "checked $n files against the trusted fingerprints: all match"
  return 'ok'
}
function Add-Link($link, $target, $isDir) {
  try {
    if ($isDir) { New-Item -ItemType Junction -Path $link -Target $target | Out-Null }
    else { New-Item -ItemType SymbolicLink -Path $link -Target $target | Out-Null }
  } catch { }
}
function Link-Overlay($src, $dst, $pre) {   # make the working folder look like the stick: everything not staged links to the stick
  foreach ($e in (Get-ChildItem -LiteralPath $src -Force -ErrorAction SilentlyContinue)) {
    $r = "$pre$($e.Name)"
    if ((Is-ScopeRoot $r) -or $r -eq 'Prepared' -or $r -eq 'System Volume Information' -or $r -eq '$RECYCLE.BIN') { continue }
    $d = Join-Path $dst $e.Name
    if ((Is-ScopeParent $r) -and $e.PSIsContainer -and -not (Is-Link $e.FullName)) {   # never link a folder that holds a scope folder:
      if (-not (Test-Path -LiteralPath $d)) { New-Item -ItemType Directory -Path $d | Out-Null }   # one missing at install would show through it
      if (-not (Is-Link $d)) { Link-Overlay $e.FullName $d "$r/" }
      continue
    }
    if (Test-Path -LiteralPath $d) {
      if ($e.PSIsContainer -and -not (Is-Link $d) -and (Test-Path -LiteralPath $d -PathType Container)) { Link-Overlay $e.FullName $d "$r/" }
      continue
    }
    Add-Link $d $e.FullName $e.PSIsContainer
  }
}
function Remove-Links($dir) {   # remove links without ever following them into the stick
  foreach ($c in [IO.Directory]::GetFileSystemEntries($dir)) {
    $a = [IO.File]::GetAttributes($c)
    if ($a -band [IO.FileAttributes]::ReparsePoint) {
      if ($a -band [IO.FileAttributes]::Directory) { [IO.Directory]::Delete($c) } else { [IO.File]::Delete($c) }
    } elseif ($a -band [IO.FileAttributes]::Directory) { Remove-Links $c }
  }
}
function Remove-Stage($stage) {
  if (-not $stage -or -not $stage.StartsWith($StageRoot + '\') -or -not (Test-Path -LiteralPath $stage)) { return }
  try { Remove-Links $stage; [IO.Directory]::Delete($stage, $true) } catch { Log "couldn't remove a working folder" }
}
function Start-Hidden($exe, $arguments, $dir, $seconds) {   # exit code, or $null when it ran out of time
  $psi = New-Object Diagnostics.ProcessStartInfo
  $psi.FileName = $exe; $psi.Arguments = $arguments; $psi.WorkingDirectory = $dir
  $psi.UseShellExecute = $false; $psi.CreateNoWindow = $true
  $p = [Diagnostics.Process]::Start($psi)
  if (-not $p.WaitForExit($seconds * 1000)) { if ((Native taskkill.exe /PID $p.Id /T /F) -ne 0) { try { $p.Kill() } catch { } }; return $null }   # its scanners too, or they'd run on for hours
  return $p.ExitCode
}
function Find-Python($stage) {
  $p = Win-Path $stage 'Tools/Windows/python/python.exe'   # the stick's own Python, just checked against the fingerprints
  if (Test-Path -LiteralPath $p) { return $p }
  foreach ($d in @($env:ProgramFiles, ${env:ProgramFiles(x86)})) {   # an all-users install (normal users can't change it)
    if (-not $d) { continue }
    $c = Get-ChildItem -Path (Join-Path $d 'Python3*\python.exe') -ErrorAction SilentlyContinue | Sort-Object FullName -Descending | Select-Object -First 1
    if ($c) { return $c.FullName }
  }
  return $null
}
function Run-SelfCheck($stage, $stick) {   # the stick's own check (selfcheck.py), from the verified copy; $true = go ahead
  $sc = Win-Path $stage 'ScanAndFix/selfcheck.py'
  if (-not (Test-Path -LiteralPath $sc)) { return $true }
  $py = Find-Python $stage
  if (-not $py) { Log 'self-check skipped: no Python'; return $true }
  $rc = Start-Hidden $py "-I -B `"$sc`" verify --stick `"$($stick.TrimEnd('\'))/`"" $stage 900   # "E:/" (a trailing \ would swallow the quote)
  # selfcheck.py verify: 0 all good, 1 something outside the repair scripts differs, 2 can't check, 3 repair scripts altered
  if ($null -eq $rc) { Log 'stick self-check took too long; skipped (the repair files were already checked)'; return $true }
  switch ($rc) {
    0 { Log 'stick self-check passed' }
    1 { Log 'stick self-check: some files outside the repair scripts differ (going ahead; the repair files were checked)' }
    3 { Log "not run: the stick's self-check found altered repair scripts"; return $false }
    default { Log "stick self-check couldn't finish; skipped (the repair files were already checked)" }
  }
  return $true
}

# ---------- notifications ----------
function Notify($text) {
  Log "message: $text"
  try {
    Write-Utf8 $NoticeFile @($text)
    Start-ScheduledTask -TaskName $NoticeTask
  } catch {
    try { $m = Join-Path $env:SystemRoot 'System32\msg.exe'; if (Test-Path $m) { [void](Native $m '*' '/TIME:120' "Unbrick: $text") } } catch { }
  }
}
function Show-Toast {   # runs in the logged-in user's session
  $text = 'Unbrick'
  try { $text = (Get-Content -LiteralPath $NoticeFile -Raw -Encoding UTF8).Trim() } catch { }
  try {
    [void][Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime]
    $x = [Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent([Windows.UI.Notifications.ToastTemplateType]::ToastText02)
    $t = $x.GetElementsByTagName('text')
    [void]$t.Item(0).AppendChild($x.CreateTextNode('Unbrick'))
    [void]$t.Item(1).AppendChild($x.CreateTextNode($text))
    $toast = New-Object Windows.UI.Notifications.ToastNotification $x
    [Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe').Show($toast)
  } catch {
    try { [void](New-Object -ComObject WScript.Shell).Popup($text, 60, 'Unbrick', 64) } catch { }
  }
}

# ---------- one plugged-in stick ----------
function Process-Stick($stick) {
  if (Test-Path -LiteralPath (Join-Path $stick 'System files\MANIFEST.sha256')) { $stick = Join-Path $stick 'System files' }
  if (-not (Test-Path -LiteralPath (Join-Path $stick 'MANIFEST.sha256'))) { Log 'ignored a stick named Unbrick without MANIFEST.sha256'; return }
  $stage = Join-Path $StageRoot ([Guid]::NewGuid().ToString('N'))
  New-Item -ItemType Directory -Force -Path $stage | Out-Null
  try {
    $r = Stage-Files $stick $stage
    if ($r -eq 'untrusted') { Notify "This Unbrick stick isn't the one auto-start was set up with, so nothing was run. To trust it, run autostart-install from this stick."; return }
    if ($r -ne 'ok') { Notify "Unbrick couldn't read the stick. Unplug it and plug it in again."; return }
    foreach ($d in @('Reports', 'Quarantine', 'Recovered')) {   # folders the repair writes to must be on the stick
      $p = Join-Path $stick $d
      if (-not (Test-Path -LiteralPath $p)) { try { New-Item -ItemType Directory -Force -Path $p | Out-Null } catch { } }
    }
    Link-Overlay $stick $stage ''
    # the repair quarantines files and in auto mode removes the originals: only start when its copies can be saved
    $probe = Join-Path $stick 'Reports\.unbrick-write-test'
    try { [IO.File]::WriteAllText($probe, 'x'); [IO.File]::Delete($probe) }
    catch { Log 'not run: the stick cannot be written to'; Notify "Unbrick can't save anything on this stick (it's locked or read-only), so nothing was run. Check the stick's lock switch, then plug it in again."; return }
    $free = $null; try { $free = (New-Object IO.DriveInfo ($stick.Substring(0, 1))).AvailableFreeSpace } catch { }
    if ($null -ne $free -and $free -lt 256MB) { Log 'not run: less than 256 MB free on the stick'; Notify 'The Unbrick stick is nearly full, so nothing was run. Free at least 256 MB on it (old Reports or Quarantine), then plug it in again.'; return }
    if (-not (Run-SelfCheck $stage $stick)) { Notify 'This Unbrick stick failed its self-check, so nothing was run. Open Unbrick by hand to check the stick.'; return }
    Notify "Unbrick is checking and repairing this computer. Leave the stick plugged in; you'll get a message when it's done."
    Log 'repair started'
    $scan = Win-Path $stage $ScanRel
    $rc = Start-Hidden $PowerShell "-NoProfile -NonInteractive -ExecutionPolicy Bypass -File `"$scan`" -Mode auto" $stage 14400
    # the scan's last report line names the folder it ran from, which is unique to this run
    $done = Get-ChildItem -Path (Join-Path $stick 'Reports\*.txt') -ErrorAction SilentlyContinue |
      Select-String -SimpleMatch -Pattern "Done. Report saved to $stage\" -List -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($done) { Log 'repair finished: report complete' } else { Log "repair stopped before the end (exit code $rc)" }
    foreach ($e in (Get-ChildItem -LiteralPath $stage -Force)) {   # anything saved outside the linked folders goes back to the stick
      if ($e.Name -eq 'ScanAndFix' -or $e.Name -eq 'Tools' -or (Is-Link $e.FullName)) { continue }
      try { Copy-Item -LiteralPath $e.FullName -Destination $stick -Recurse -Force; Log "saved $($e.Name) to the stick" } catch { }
    }
    if ($done) { Notify 'Unbrick finished. The report is on the stick, in the Reports folder.' }
    else { Notify 'Unbrick stopped before the end. The report on the stick shows how far it got; run Scan and Fix by hand to try again.' }
  } finally { Remove-Stage $stage }
}
function Get-UnbrickVolumes {
  @(Get-CimInstance -ClassName Win32_Volume -ErrorAction SilentlyContinue |
    Where-Object { $_.DriveLetter -and $_.Label -eq 'Unbrick' -and $_.DriveLetter -ne $env:SystemDrive -and
                   # FAT32 and exFAT only: they can't hold links or junctions, so nothing on the stick can point the repair at system folders
                   @('FAT32', 'exFAT', 'FAT') -contains [string]$_.FileSystem })
}
function Run-Watch {
  if (-not (Test-Path -LiteralPath $Trusted)) { return }
  Trim-Log
  foreach ($old in (Get-ChildItem -LiteralPath $StageRoot -Directory -ErrorAction SilentlyContinue)) { Remove-Stage $old.FullName }
  $handled = @{}
  $grace = 10   # the drive letter can arrive a few seconds after the event
  while ($true) {
    $vols = Get-UnbrickVolumes
    foreach ($v in $vols) {
      if ($handled.ContainsKey($v.DeviceID)) { continue }
      $handled[$v.DeviceID] = $true
      Log "stick plugged in ($($v.DriveLetter))"
      Process-Stick ($v.DriveLetter + '\')
    }
    $now = @(Get-UnbrickVolumes | ForEach-Object { $_.DeviceID })
    foreach ($k in @($handled.Keys)) { if ($now -notcontains $k) { $handled.Remove($k) } }   # unplugged: next plug-in runs again
    if ($handled.Count -eq 0) { if ($grace -le 0) { return }; $grace-- ; Start-Sleep -Seconds 2; continue }
    Start-Sleep -Seconds 5
  }
}

# ---------- install / uninstall / status ----------
function Task-Xml($triggers, $principal, $arguments, $limit, $policy) {
@"
<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo><Description>Unbrick auto-start: repairs this computer when a trusted Unbrick stick is plugged in.</Description></RegistrationInfo>
  <Triggers>$triggers</Triggers>
  <Principals><Principal id="Author">$principal</Principal></Principals>
  <Settings>
    <MultipleInstancesPolicy>$policy</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <AllowStartOnDemand>true</AllowStartOnDemand>
    <Enabled>true</Enabled>
    <ExecutionTimeLimit>$limit</ExecutionTimeLimit>
    <Priority>7</Priority>
  </Settings>
  <Actions Context="Author"><Exec><Command>$PowerShell</Command><Arguments>$arguments</Arguments></Exec></Actions>
</Task>
"@
}
function Esc($s) { [Security.SecurityElement]::Escape($s) }

function Do-Install {
  $script:Step = 'checking the stick'
  $stick = Split-Path -Parent $PSScriptRoot
  if (-not $stick -or -not (Test-Path -LiteralPath (Join-Path $stick 'MANIFEST.sha256')) -or -not (Test-Path -LiteralPath (Win-Path $stick $ScanRel))) {
    Say 'Run this from the Unbrick stick (its ScanAndFix folder), and make sure the stick has MANIFEST.sha256 at its top.'; exit 1 }
  if (-not (Is-Admin)) {
    $a = "-NoProfile -ExecutionPolicy Bypass -File `"$PSCommandPath`" install"; if ($Yes) { $a += ' -Yes' }
    try { $p = Start-Process -FilePath $PowerShell -ArgumentList $a -Verb RunAs -Wait -PassThru
      # the administrator window closes by itself: say here how it went
      if ($p.ExitCode) { Say 'Auto-start was not turned on. To see why, open PowerShell as administrator and run this again.' }
      elseif (Test-Path -LiteralPath $Trusted) { Say 'Auto-start is on. Unplug the stick; next time it is plugged in, the repair starts by itself.' } else { Say 'Nothing changed.' }
      exit $p.ExitCode }
    catch { Say 'Nothing changed: auto-start needs an administrator to say yes.'; exit 1 }
  }
  Say 'Auto-start: whenever this Unbrick stick is plugged into this computer, it checks the computer and'
  Say 'applies the safe repairs by itself, with no clicks. Anything risky is still left for a person.'
  if (-not $Yes) {
    if (-not [Environment]::UserInteractive) { Say 'Add -Yes to turn auto-start on without the question.'; exit 1 }
    $ans = Read-Host 'Turn on auto-start? [y/N]'
    if ($ans -notmatch '^[yY]') { Say 'Nothing changed.'; exit 0 }
  }
  $letter = $stick.Substring(0, 2)
  $vol = Get-CimInstance -ClassName Win32_Volume -ErrorAction SilentlyContinue | Where-Object { $_.DriveLetter -eq $letter } | Select-Object -First 1
  if (-not $vol -or $vol.Label -ne 'Unbrick') { Say "Note: this stick isn't named Unbrick. Auto-start only reacts to sticks named Unbrick, so rename it." }
  if ($vol -and @('FAT32', 'exFAT', 'FAT') -notcontains [string]$vol.FileSystem) { Say "Note: this stick isn't formatted FAT32 or exFAT. Auto-start only runs from those, so rebuild it with build.sh." }

  $script:Step = 'reading the fingerprints'
  Say 'Reading every repair file on the stick, so that only this stick is trusted. This can take a few minutes...'
  $manifest = Read-Manifest (Join-Path $stick 'MANIFEST.sha256')
  $lines = New-Object System.Collections.Generic.List[string]; $bad = 0
  foreach ($rel in (List-Scope $stick)) {
    if (-not (Is-SafeRel $rel)) { continue }
    $h = Get-Sha (Win-Path $stick $rel)
    if ($manifest.ContainsKey($rel) -and $manifest[$rel] -ne $h) { $bad++ }
    $lines.Add("$h  $rel")
  }
  if ($bad -gt 0) { Say "This stick's files don't match its own fingerprint list (MANIFEST.sha256), so auto-start was not turned on. Re-copy or rebuild the stick, then try again."; exit 1 }
  if (-not ($lines | Where-Object { $_.EndsWith("  $ScanRel") })) { Say 'The repair script is missing from this stick. Re-copy the stick, then try again.'; exit 1 }

  $script:Step = 'saving the files'
  if (Test-Path -LiteralPath $Base) {   # anyone may make folders in ProgramData: never adopt one that a user made (and could still change)
    $own = $null; try { $own = (Get-Acl -LiteralPath $Base).GetOwner([Security.Principal.SecurityIdentifier]).Value } catch { }
    if ((Is-Link $Base) -or ($own -ne 'S-1-5-32-544' -and $own -ne 'S-1-5-18')) {
      if (Is-Link $Base) { [IO.Directory]::Delete($Base) } else { Remove-Links $Base; [IO.Directory]::Delete($Base, $true) }
    }
  }
  Lock-Folder $Base
  New-Item -ItemType Directory -Force -Path $StageRoot | Out-Null
  Write-Utf8 $Trusted $lines
  Copy-Plain (Join-Path $stick 'MANIFEST.sha256') (Join-Path $Base 'manifest.sha256')
  Write-Utf8 (Join-Path $Base 'installed.txt') @("Set up: $(Get-Date -Format 'yyyy-MM-dd HH:mm')", "Trusted files: $($lines.Count)")
  Copy-Plain $PSCommandPath $Bin
  Lock-Folder $Base   # again, so the new files get the same protection

  $script:Step = 'turning on the plug-in events'
  $trig = ''; $enabled = @()
  foreach ($c in $Channels) {
    $log = $null; try { $log = Get-WinEvent -ListLog $c.Log -ErrorAction Stop } catch { }
    if (-not $log) { continue }
    if (-not $log.IsEnabled) {
      if ((Native wevtutil.exe sl $c.Log /e:true) -ne 0) { continue }
      $enabled += $c.Log
    }
    $q = "<QueryList><Query Id=`"0`" Path=`"$($c.Log)`"><Select Path=`"$($c.Log)`">*[System[(EventID=$($c.Id))]]</Select></Query></QueryList>"
    $trig += "<EventTrigger><Enabled>true</Enabled><Subscription>$(Esc $q)</Subscription></EventTrigger>"
  }
  if (-not $trig) { Say "This version of Windows doesn't report plugged-in drives, so auto-start can't work here. Start Unbrick by hand."; exit 1 }
  $el = Join-Path $Base 'enabled-logs.txt'   # set up again: keep the logs switched on the first time, so uninstall still puts them back
  if (Test-Path -LiteralPath $el) { $enabled = @(@([IO.File]::ReadAllLines($el)) + $enabled | Where-Object { $_ } | Sort-Object -Unique) }
  Write-Utf8 $el $enabled

  $script:Step = 'creating the scheduled tasks'
  $runArgs = Esc "-NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$Bin`" run"
  $xml = Task-Xml $trig '<UserId>S-1-5-18</UserId><RunLevel>HighestAvailable</RunLevel>' $runArgs 'PT6H' 'IgnoreNew'
  Register-ScheduledTask -TaskName $TaskName -Xml $xml -Force | Out-Null
  $toastArgs = Esc "-NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$Bin`" toast"
  $xml = Task-Xml '' '<GroupId>S-1-5-32-545</GroupId><RunLevel>LeastPrivilege</RunLevel>' $toastArgs 'PT2M' 'Parallel'
  Register-ScheduledTask -TaskName $NoticeTask -Xml $xml -Force | Out-Null

  Log "auto-start turned on ($($lines.Count) trusted files)"
  Say 'Auto-start is on. Unplug the stick; next time it is plugged in, the repair starts by itself.'
  Say "To turn it off: powershell -ExecutionPolicy Bypass -File `"$PSCommandPath`" uninstall"
}

function Do-Uninstall {
  $script:Step = 'turning auto-start off'
  if (-not (Is-Admin)) {
    try { $p = Start-Process -FilePath $PowerShell -ArgumentList "-NoProfile -ExecutionPolicy Bypass -File `"$PSCommandPath`" uninstall" -Verb RunAs -Wait -PassThru
      if (Test-Path -LiteralPath $Base) { Say 'Auto-start is still set up. To see why, open PowerShell as administrator and run this again.' } else { Say 'Auto-start is off. Plugging in the stick no longer starts anything.' }
      exit $p.ExitCode }
    catch { Say 'Nothing changed: turning auto-start off needs an administrator to say yes.'; exit 1 }
  }
  $t = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
  $busy = Get-ChildItem -LiteralPath $StageRoot -Directory -ErrorAction SilentlyContinue
  if ($t -and $t.State -eq 'Running' -and $busy) { Say 'A repair is running right now. Wait until it finishes, then try again.'; exit 1 }
  if ($t) { Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue; Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false }
  if (Get-ScheduledTask -TaskName $NoticeTask -ErrorAction SilentlyContinue) { Unregister-ScheduledTask -TaskName $NoticeTask -Confirm:$false }
  $el = Join-Path $Base 'enabled-logs.txt'   # put event logs back the way they were
  if (Test-Path -LiteralPath $el) { foreach ($l in [IO.File]::ReadAllLines($el)) { if ($l) { [void](Native wevtutil.exe sl $l /e:false) } } }
  foreach ($old in (Get-ChildItem -LiteralPath $StageRoot -Directory -ErrorAction SilentlyContinue)) { Remove-Stage $old.FullName }
  if (Test-Path -LiteralPath $Base) { Remove-Links $Base; [IO.Directory]::Delete($Base, $true) }
  Say 'Auto-start is off. Plugging in the stick no longer starts anything.'
}

function Do-Status {
  $t = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
  $f = Test-Path -LiteralPath $Trusted
  if ($t -and $f) {
    Say 'Auto-start is ON.'
    if ($t.State -eq 'Running') { Say '  A stick is plugged in and being handled right now.' }
    try { Get-Content -LiteralPath (Join-Path $Base 'installed.txt') | ForEach-Object { Say "  $_" } } catch { }
  } elseif ($f -and -not (Is-Admin)) { Say 'Auto-start was set up on this computer. Run this as administrator to see whether it is working.' }   # Windows hides the task from everyone else
  elseif ($t -or $f) { Say 'Auto-start is only partly set up. Run install again, or uninstall.' }
  else { Say 'Auto-start is OFF.' }
  if (Test-Path -LiteralPath $LogFile) { Say 'Last events:'; Get-Content -LiteralPath $LogFile -Tail 6 | ForEach-Object { Say "  $_" } }
}

try {
  switch ($Action.ToLowerInvariant()) {
    'install'   { Do-Install }
    'uninstall' { Do-Uninstall }
    'status'    { $script:Step = 'reading the status'; Do-Status }
    'run'       { $script:Step = 'handling a plugged-in stick'; Run-Watch }
    'toast'     { Show-Toast }
    default     { Say 'Usage: powershell -ExecutionPolicy Bypass -File autostart-install.ps1 install | uninstall | status' }
  }
} catch {
  Log "unexpected problem while $Step"
  Say "Auto-start hit an unexpected problem while $Step. Run it again; if it keeps happening, start Unbrick by hand."
  exit 1
}
