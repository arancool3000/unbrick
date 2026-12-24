# Scan & Fix for Windows. Run from "Windows - Scan and Fix.bat" (or the app). Windows PowerShell 5.1.
#   -Mode auto : safe fixes run by themselves; anything risky is only reported
#   -Mode scan : look only, change nothing
#   -Mode ask  : ask before each fix (default)
# The last line says what was found and the one thing to do next. ClamAV gets 15 minutes in a check and 2 hours in a repair.
# Viruses are quarantined, never deleted without asking. Nothing here shows a raw error: every step is
# wrapped, and a failure prints one plain line and the scan carries on.
param([string]$Mode = 'ask')
$ErrorActionPreference = 'Stop'
$Mode = "$Mode".Trim().ToLower()
if ($Mode -notin 'auto', 'scan', 'ask') { Write-Host "Unknown mode '$Mode', so using 'ask' (asks before each fix)."; $Mode = 'ask' }
$env:MODE = $Mode
try { (Get-Process -Id $PID).PriorityClass = 'BelowNormal' } catch {}   # the PC stays usable: every tool started below inherits this
$N = 10   # number of [n/N] steps

# ---------- helpers ----------
$Stick = Split-Path -Parent $PSScriptRoot
$Stamp = Get-Date -Format 'yyyy-MM-dd_HHmm'
$Report = $null
foreach ($dir in (Join-Path $Stick 'Reports'), (Join-Path $env:TEMP 'Unbrick-Reports')) {
  try { New-Item -ItemType Directory -Force -Path $dir | Out-Null; $Report = Join-Path $dir "$env:COMPUTERNAME-$Stamp.txt"
        Add-Content -LiteralPath $Report -Value '' -Encoding UTF8; break } catch { $Report = $null }
}
$QDir = Join-Path $Stick "Quarantine\$env:COMPUTERNAME-$Stamp"

function Say([string]$t) {
  Write-Host $t
  if ($script:Report) { try { Add-Content -LiteralPath $script:Report -Value $t -Encoding UTF8 } catch { $script:Report = $null } }
}
function Now { Get-Date -Format 'HH:mm:ss' }
function Fixed([string]$t) { Say "  $(Now) FIXED $t" }
function Warn([string]$t)  { Say "  $(Now) WARNING $t" }
function Alert([string]$t) { Say "  $(Now) ALERT $t" }
# What the person should do next. Only one is shown, at the very end: the one with the lowest number.
$Todo = @{}
function Next-Step([int]$rank, [string]$t) { if (-not $script:Todo[$rank]) { $script:Todo[$rank] = $t } }
$ByHand = "open 'Windows - Start Here' (in ScanAndFix on the stick) and choose 3"
# Hours of reading can finish off a disk that is already failing.
function Disk-Failing { if ($script:DiskBad) { Say "  skipped: this PC's disk may be failing, and hours of reading could finish it off. Copy your files to another drive first." }; [bool]$script:DiskBad }
# Ask before a fix. -Risky fixes are never done automatically, only after a person says yes.
function Ask([string]$q, [switch]$Risky) {
  if ($Mode -eq 'scan') { Say "  $q -> skipped (scan only)"; return $false }
  if ($Mode -eq 'auto' -and -not $Risky) { Say "  $q -> yes (automatic)"; return $true }
  if ($Mode -eq 'auto') { Say "  $q -> not done automatically. To do it, $ByHand."; return $false }
  if ([Console]::IsInputRedirected) { Say "  $q -> skipped (no one here to answer)"; return $false }
  try { $a = Read-Host "  $q [y/N]" } catch { $a = '' }
  $yes = "$a" -match '^\s*[yY]'
  if ($script:Report) { try { Add-Content -LiteralPath $script:Report -Value ("  $q -> " + $(if ($yes) { 'yes' } else { 'no' })) -Encoding UTF8 } catch {} }
  return $yes
}
# Keep a short private note of what went wrong (for whoever improves this script); names are blanked out.
function Note-Failure($err, [string]$where) {
  try {
    $m = "$($err.Exception.Message -replace '\s+', ' ') (line $($err.InvocationInfo.ScriptLineNumber))"
    foreach ($s in $env:USERNAME, $env:COMPUTERNAME, $env:USERDOMAIN) { if ($s) { $m = $m.Replace($s, '<name>') } }
    Add-Content -LiteralPath (Join-Path $env:TEMP 'unbrick-debug.log') -Value "$(Get-Date -Format s) windows-scan-fix [$where] $m"
  } catch {}
}
# Run one step; if anything in it fails, say so in plain words and carry on with the next step.
function Step([int]$i, [string]$title, [scriptblock]$body) {
  if ($i -gt 0) { Say "`n[$i/$N] $title" } else { Say "`n[extra] $title" }
  try { & $body } catch { Note-Failure $_ $title; Say "  This check could not finish on this PC, so it was skipped. The rest of the scan carries on." }
}
# Run a Windows program and collect its output, without ever letting its error text escape.
function Run([string]$Exe, [string[]]$ArgList = @()) {
  $old = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
  try { $out = @(& $Exe @ArgList 2>&1 | ForEach-Object { ("$_" -replace "`0", '').TrimEnd() }); $code = $LASTEXITCODE }
  catch { $out = @(); $code = -1 }
  finally { $ErrorActionPreference = $old }
  New-Object psobject -Property @{ Out = @($out | Where-Object { $_ -and $_.Trim() }); Code = $code }
}
# Files under a folder (optionally only ones not changed for N days). Skips links and folders it can't open.
function Get-Files([string]$Path, [int]$OlderThanDays = 0) {
  if (-not $Path -or -not (Test-Path -LiteralPath $Path)) { return }
  $cut = (Get-Date).AddDays(-$OlderThanDays)
  $stack = New-Object System.Collections.Stack
  $stack.Push((New-Object System.IO.DirectoryInfo $Path))
  while ($stack.Count -gt 0) {
    $d = $stack.Pop()
    try { $kids = $d.GetFileSystemInfos() } catch { continue }
    foreach ($k in $kids) {
      if ($k.Attributes -band [IO.FileAttributes]::ReparsePoint) { continue }
      if ($k -is [IO.DirectoryInfo]) { $stack.Push($k) }
      elseif ($OlderThanDays -le 0 -or ($k.LastWriteTime -lt $cut -and $k.CreationTime -lt $cut)) { $k }   # unpacked files keep an old date, so check when they arrived too
    }
  }
}
function Size-Of($files) { $s = 0; foreach ($f in $files) { $s += $f.Length }; [double]$s }
# Does a cloud folder hold online-only files? Opening one downloads it, so a virus scan would fetch them all.
function Has-OnlineOnly([string]$Path) {
  $stack = New-Object System.Collections.Stack; $stack.Push((New-Object System.IO.DirectoryInfo $Path))
  while ($stack.Count) {
    try { $kids = $stack.Pop().GetFileSystemInfos() } catch { continue }
    foreach ($k in $kids) { if ([int]$k.Attributes -band 0x441000) { return $true }; if ($k -is [IO.DirectoryInfo] -and $k.LinkType -notin 'Junction', 'SymbolicLink') { $stack.Push($k) } }
  }
  return $false
}
# Every folder on this PC that a cloud service keeps in step (OneDrive, iCloud, Dropbox and others register them with Windows).
function Cloud-Folders {
  $all = @(foreach ($p in Profiles) { Get-ChildItem -LiteralPath $p.FullName -Directory -Force -Filter 'OneDrive*' -ErrorAction SilentlyContinue | ForEach-Object { $_.FullName } })
  try { foreach ($k in Get-ChildItem 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Explorer\SyncRootManager\*\UserSyncRoots' -ErrorAction Stop) { foreach ($n in $k.GetValueNames()) { $all += "$($k.GetValue($n))".TrimEnd('\') } } } catch {}
  $all | Where-Object { $_ -and (Test-Path -LiteralPath $_ -PathType Container) } | Sort-Object -Unique
}
# ClamAV options that leave out only the parts of the cloud folders that are online: the rest is still scanned.
function Skip-Online {
  foreach ($root in Cloud-Folders) {
    if (-not (Has-OnlineOnly $root)) { continue }
    $parts = @(); try { $parts = @(foreach ($k in (New-Object System.IO.DirectoryInfo $root).GetFileSystemInfos()) { if (([int]$k.Attributes -band 0x441000) -or ($k -is [IO.DirectoryInfo] -and (Has-OnlineOnly $k.FullName))) { $k } }) } catch {}
    if (-not $parts -or $parts.Count -gt 40) { $parts = @(New-Object System.IO.DirectoryInfo $root) }
    Say "  leaving out $(if ($parts[0].FullName -eq $root) { "all of $root" } else { "$($parts.Count) item(s) in $root" }): they are partly online only, and scanning would download them"
    foreach ($k in $parts) { "--exclude$(if ($k -is [IO.DirectoryInfo]) { '-dir' })=^$([regex]::Escape($k.FullName) -replace '[^\x00-\x7F]+', '[^\\]+')$" }
  }
}
function GB([double]$b) { '{0:N1} GB' -f ($b / 1GB) }
function Profiles {
  Get-ChildItem -LiteralPath "$env:SystemDrive\Users" -Directory -Force -ErrorAction SilentlyContinue |
    Where-Object { $_.Name -notin 'Public', 'Default', 'Default User', 'All Users', 'defaultuser0' -and -not ($_.Attributes -band [IO.FileAttributes]::ReparsePoint) }
}

# ---------- admin rights ----------
$isAdmin = $false
try { $isAdmin = (New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator) } catch {}
if (-not $isAdmin) {
  Write-Host "Scan & Fix needs administrator rights. Close this window, double-click 'Windows - Scan and Fix.bat' and choose Yes when Windows asks."
  exit 1
}
if (-not $Report) { Write-Host "(The report could not be saved: the stick may be full or read-only. The scan still runs.)" }

Say "=== Scan & Fix: $env:COMPUTERNAME, $(Get-Date) (mode: $Mode) ==="

# ---------- 1. disk health ----------
Step 1 'Disk health' {
  $disks = @(Get-PhysicalDisk -ErrorAction SilentlyContinue)
  if (-not $disks) { Say "  Windows did not report any disk health details." }
  $sys = $null; try { $sys = "$((Get-Partition -DriveLetter $env:SystemDrive[0] -ErrorAction Stop).DiskNumber)" } catch {}   # the disk Windows is on
  foreach ($d in $disks) {
    $line = "  {0}: {1} ({2})" -f $d.FriendlyName, $d.HealthStatus, $d.OperationalStatus
    try {
      $r = $d | Get-StorageReliabilityCounter -ErrorAction Stop
      if ($r.Wear -ne $null -and $r.Wear -gt 0) { $line += ", $($r.Wear)% worn" }
      if ($r.Temperature) { $line += ", $($r.Temperature) C" }
      if ($r.ReadErrorsUncorrected -gt 0) { Warn "$($d.FriendlyName) has $($r.ReadErrorsUncorrected) read errors it could not correct. Back up your files soon."; Next-Step 35 "back up your files soon: $($d.FriendlyName) is starting to fail" }
      if ($r.Wear -ge 90) { Warn "$($d.FriendlyName) is $($r.Wear)% worn out. Back up and plan a replacement."; Next-Step 36 "back up your files and plan a new disk: $($d.FriendlyName) is worn out" }
    } catch {}
    Say $line
    if ("$($d.HealthStatus)" -notin 'Healthy', '0', 'Unknown', '5', '') {
      if (-not $sys -or "$($d.DeviceId)" -eq $sys) { $script:DiskBad = $true }
      Warn "$($d.FriendlyName) reports its health as '$($d.HealthStatus)'. Back up your files now."; Next-Step 20 "copy your files to another drive today, because $($d.FriendlyName) may be failing"
    }
  }
  try {
    $smart = @(Get-CimInstance -Namespace root\wmi -ClassName MSStorageDriver_FailurePredictStatus -ErrorAction Stop | Where-Object PredictFailure)
    foreach ($m in $smart) {
      $which = @(Get-CimInstance Win32_DiskDrive -ErrorAction SilentlyContinue | Where-Object { $_.PNPDeviceID -and "$($m.InstanceName)".StartsWith($_.PNPDeviceID, 'OrdinalIgnoreCase') })
      if (-not $sys -or -not $which -or "$($which[0].Index)" -eq $sys) { $script:DiskBad = $true }
      Alert "$(if ($which) { "the disk $($which[0].Model)" } else { 'a disk' }) is warning that it will fail soon. Copy your files to another drive today."; Next-Step 15 'copy your files to another drive today, because a disk is about to fail'
    }
  } catch {}
}

# ---------- 2. free space ----------
Step 2 'Free space' {
  $ld = Get-CimInstance Win32_LogicalDisk -Filter "DeviceID='$env:SystemDrive'"
  $free = [double]$ld.FreeSpace; $size = [double]$ld.Size
  $pct = if ($size -gt 0) { [math]::Round(100 * $free / $size) } else { 0 }
  Say ("  System drive {0} {1} free of {2} ({3}%)" -f $env:SystemDrive, (GB $free), (GB $size), $pct)
  if ($free -ge 10GB -and ($pct -ge 10 -or $free -ge 50GB)) { Say "  OK"; return }
  Warn ("the system drive is nearly full ({0} free). Windows slows down and updates fail when it gets this low." -f (GB $free)); Next-Step 60 'free up space on this PC: the tips under Free space say how'

  # Safe to clear: temporary files and old update downloads (not your files; Windows recreates what it needs).
  $temps = @("$env:SystemRoot\Temp") + @(Profiles | ForEach-Object { Join-Path $_.FullName 'AppData\Local\Temp' })
  $tempFiles = @($temps | ForEach-Object { Get-Files $_ 7 })
  $wuFiles = @(Get-Files "$env:SystemRoot\SoftwareDistribution\Download" 7)
  $doBytes = 0; foreach ($p in "$env:SystemRoot\ServiceProfiles\NetworkService\AppData\Local\Microsoft\Windows\DeliveryOptimization\Cache", "$env:SystemRoot\SoftwareDistribution\DeliveryOptimization") { $doBytes += Size-Of (Get-Files $p) }
  $tb = Size-Of $tempFiles; $wb = Size-Of $wuFiles
  Say ("  temporary files older than a week: {0}" -f (GB $tb))
  Say ("  old Windows Update downloads: {0}" -f (GB $wb))
  Say ("  update sharing cache (Delivery Optimization): {0}" -f (GB $doBytes))

  # Only suggested: these are yours, or useful, so a person decides.
  $tips = @()
  $bin = Size-Of (Get-Files "$env:SystemDrive\`$Recycle.Bin"); if ($bin -gt 500MB) { $tips += "empty the Recycle Bin if nothing in it is needed ($(GB $bin))" }
  $dl = 0; foreach ($p in Profiles) { $dl += Size-Of (Get-Files (Join-Path $p.FullName 'Downloads')) }; if ($dl -gt 2GB) { $tips += "look through the Downloads folders for old installers and videos ($(GB $dl))" }
  if (Test-Path -LiteralPath "$env:SystemDrive\Windows.old") { $tips += "remove the previous Windows copy (Windows.old) in Settings > System > Storage > Temporary files, once you're sure nothing from it is missing" }
  try { $hib = Get-Item -LiteralPath "$env:SystemDrive\hiberfil.sys" -Force -ErrorAction Stop; if ($hib.Length -gt 2GB) { $tips += "if you never use Hibernate, the command 'powercfg /h off' frees $(GB $hib.Length) (it also turns off Fast Startup)" } } catch {}
  try { $md = Get-Item -LiteralPath "$env:SystemRoot\MEMORY.DMP" -Force -ErrorAction Stop; if ($md.Length -gt 500MB) { $tips += "the crash dump MEMORY.DMP ($(GB $md.Length)) can go once any blue screens are sorted out" } } catch {}
  $tips += "Settings > System > Storage > Storage Sense can keep temporary files cleared from now on"
  foreach ($t in $tips) { Say "  tip: $t" }

  if (($tb + $wb + $doBytes) -lt 100MB -or (Disk-Failing)) { return }
  if (Ask ("Delete temporary files and old update downloads ({0})? They are not your files." -f (GB ($tb + $wb + $doBytes)))) {
    $gone = 0
    foreach ($f in @($tempFiles) + @($wuFiles)) { try { $len = $f.Length; $f.Delete(); $gone += $len } catch {} }   # files in use are skipped
    try { Delete-DeliveryOptimizationCache -Force -ErrorAction Stop; $gone += $doBytes } catch {}
    if ($gone -gt 0) { Fixed ("cleared {0} of temporary files and old update downloads" -f (GB $gone)) } else { Say "  nothing could be cleared: the files are in use. Restart the PC and run this again." }
    if (Ask "Also let Windows tidy its own component store (safe, takes a few minutes)?") {
      $r = Run 'dism.exe' @('/Online', '/Cleanup-Image', '/StartComponentCleanup')
      if ($r.Code -eq 0) { Fixed "Windows component store tidied" } else { Say "  Windows could not tidy its component store this time (it may be busy). Try again after a restart." }
    }
    $ld = Get-CimInstance Win32_LogicalDisk -Filter "DeviceID='$env:SystemDrive'"
    Say ("  now {0} free" -f (GB $ld.FreeSpace))
  }
}

# ---------- 3. file system ----------
Step 3 'File system check (read-only scan)' {
  Say "  checking (a few minutes, longer on a big hard disk)..."
  $r = Run 'chkdsk.exe' $(if ($Mode -eq 'scan') { $env:SystemDrive, '/scan', '/forceofflinefix' } else { $env:SystemDrive, '/scan' })   # scan only: note problems, repair nothing
  # chkdsk exit codes: 0 = no errors, 1 = errors found and fixed, 2 = clean-up done/needed, 3 = errors left or could not check
  if ($r.Code -eq 0) { Say "  OK: no file system problems" }
  elseif ($Mode -eq 'scan' -and $r.Code -in 1, 2) { Warn "the file system on $env:SystemDrive has problems. Repair mends them."; Next-Step 50 'run the repair' }
  elseif ($r.Code -eq 2) { Say "  OK: no errors, only some tidying up that Windows does by itself" }
  elseif ($r.Code -eq 1) { Fixed "chkdsk found small file system problems and repaired them" }
  elseif ($r.Code -ne 3) { Say "  Windows could not check the file system right now (it may be busy). Restart and run this again." }
  else {
    # 3 also means "could not check" (no room for a snapshot, for one), so ask Windows whether it knows of any damage
    $v = $null; try { $v = Get-Volume -DriveLetter $env:SystemDrive[0] -ErrorAction Stop } catch {}
    if ($v -and "$($v.HealthStatus)" -in 'Healthy', '0') { Say "  Windows could not finish this check, but it has no damage on record for $env:SystemDrive. Restart and run this again."; return }
    Warn "the file system on $env:SystemDrive has errors that need a repair at the next restart."
    if ($script:DiskBad) { Say "  This disk may be failing, and a repair could make that worse. Copy your files to another drive first."; return }
    if (Ask "Schedule a full disk repair at the next restart? (the restart takes longer than usual)") {
      $old = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
      try { 'Y' | & chkdsk.exe $env:SystemDrive /f 2>&1 | Out-Null } catch {} finally { $ErrorActionPreference = $old }
      $boot = ''; try { $boot = ((Get-ItemProperty 'HKLM:\SYSTEM\CurrentControlSet\Control\Session Manager').BootExecute) -join ' ' } catch {}
      if ($boot -match [regex]::Escape($env:SystemDrive)) { Fixed "disk repair scheduled for the next restart. It can take an hour or more on a big hard disk: let it finish"; Next-Step 40 'restart the PC, so Windows can finish repairing itself' }
      else { Say "  The repair could not be scheduled. Open Command Prompt as administrator and type: chkdsk $env:SystemDrive /f" }
    }
  }
}

# ---------- 4. Windows system image ----------
Step 4 'Windows system image (DISM)' {
  if ($Mode -eq 'scan') {
    $r = Run 'dism.exe' @('/Online', '/Cleanup-Image', '/CheckHealth', '/English')
    $t = $r.Out -join ' '
    if ($t -match 'No component store corruption') { Say "  OK: no damage recorded" }
    elseif ($t -match 'repairable') { Warn "the Windows system image is damaged but repairable. Repair mends it."; Next-Step 50 'run the repair' }
    elseif ($r.Code -ne 0) { Say "  Windows could not check its system image right now." }
    else { Say "  checked (scan only: no repair attempted)" }
    return
  }
  if (Disk-Failing) { return }
  Say "  checking and repairing (this can take 10 to 20 minutes)..."
  $r = Run 'dism.exe' @('/Online', '/Cleanup-Image', '/RestoreHealth')
  if ($r.Code -ne 0) {
    # No internet or Windows Update broken: use the Windows install image on the stick, if there is one.
    $iso = Join-Path $Stick 'Windows-install.iso'
    if (Test-Path -LiteralPath $iso) {
      Say "  online repair didn't work; trying the Windows install image on the stick"
      try {
        $vol = Mount-DiskImage -ImagePath $iso -PassThru | Get-Volume
        $src = Get-ChildItem -LiteralPath "$($vol.DriveLetter):\sources" -File | Where-Object { $_.Name -in 'install.wim', 'install.esd' } | Select-Object -First 1
        if ($src) {
          $ed = (Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion').EditionID; $idx = 1
          try { foreach ($im in Get-WindowsImage -ImagePath $src.FullName) { if ((Get-WindowsImage -ImagePath $src.FullName -Index $im.ImageIndex).EditionId -eq $ed) { $idx = $im.ImageIndex; break } } } catch {}
          $kind = if ($src.Extension -eq '.esd') { 'ESD' } else { 'WIM' }
          $r = Run 'dism.exe' @('/Online', '/Cleanup-Image', '/RestoreHealth', "/Source:$($kind):$($src.FullName):$idx", '/LimitAccess')
        }
      } catch {} finally { try { Dismount-DiskImage -ImagePath $iso | Out-Null } catch {} }
    }
  }
  if ($r.Code -eq 0) { Say "  Windows system image checked: repaired where needed" }
  elseif ($r.Code -eq -2146498529) { Warn "Windows could not find the files it needs to repair itself. Connect to the internet and run this again."; Next-Step 45 'connect this PC to the internet and run the repair again' }
  else { Warn "Windows could not repair its system image (code $($r.Code)). Restart the PC and run this again."; Next-Step 40 'restart the PC, then run the repair again' }
}

# ---------- 5. Windows system files ----------
Step 5 'Windows system files (SFC)' {
  if ($Mode -eq 'scan') { Say "  skipped (scan only: the system file check also repairs, so it only runs during a repair)"; return }
  if (Disk-Failing) { return }
  Say "  checking every Windows system file (10 to 20 minutes)..."
  $r = Run 'sfc.exe' @('/scannow')
  $t = ($r.Out -join ' ') -replace '\s+', ' '
  if ($t -match 'did not find any integrity violations') { Say "  OK: all system files match" }
  elseif ($t -match 'successfully repaired') { Fixed "damaged Windows system files were repaired" }
  elseif ($t -match 'unable to fix') { Warn "some damaged Windows system files could not be repaired. Run this again after a restart; if it still fails, 'Reinstall (keeping your files)' in Unbrick can mend it."; Next-Step 40 'restart the PC, then run the repair again' }
  elseif ($t -match 'pending') { Warn "a Windows repair is waiting for a restart. Restart the PC, then run this again."; Next-Step 40 'restart the PC, then run the repair again' }
  elseif ($t -match 'could not perform') { Warn "the system file check could not run. Restart the PC and run this again."; Next-Step 40 'restart the PC, then run the repair again' }
  else { Say "  finished, but this could not read the answer Windows gave (details in C:\Windows\Logs\CBS\CBS.log)" }
}

# ---------- 6. system clock ----------
# Internet time from a plain-http Date header: a wrong clock breaks https, so the check can't use it.
function Get-InternetTimeUtc {
  foreach ($u in 'http://www.msftconnecttest.com/connecttest.txt', 'http://www.google.com/generate_204') {
    try {
      $req = [Net.WebRequest]::Create($u); $req.Timeout = 6000
      $resp = $req.GetResponse(); try { $d = $resp.Headers['Date'] } finally { $resp.Close() }
      if ($d) { return [DateTime]::Parse($d, [Globalization.CultureInfo]::InvariantCulture, [Globalization.DateTimeStyles]'AdjustToUniversal,AssumeUniversal') }
    } catch {}
  }
  return $null
}
Step 6 'System clock' {
  $net = Get-InternetTimeUtc
  $now = (Get-Date).ToUniversalTime()
  if (-not $net) {
    $last = $null; try { $last = (Get-WinEvent -LogName System -MaxEvents 1 -ErrorAction Stop).TimeCreated } catch {}
    if ($now.Year -lt 2024) { Warn "the clock says $(Get-Date -Format 'yyyy-MM-dd'), which is wrong. The battery that keeps the clock (a coin cell on the motherboard) may be flat." }
    elseif ($last -and $last.ToUniversalTime() -gt $now.AddHours(1)) { Warn "the clock has gone backwards (the event log has entries from the future). Check the date and time." }
    else { Say "  no internet to compare with; the date looks plausible ($(Get-Date -Format 'yyyy-MM-dd HH:mm'))" }
    return
  }
  $off = ($now - $net).TotalSeconds
  $tz = ''; try { $tz = (Get-TimeZone).DisplayName } catch {}
  if ([math]::Abs($off) -lt 120) { Say ("  OK: correct to within {0:N0} seconds. Time zone: {1}" -f [math]::Abs($off), $tz); return }
  $how = if ([math]::Abs($off) -ge 86400) { '{0:N0} days' -f ([math]::Abs($off) / 86400) } elseif ([math]::Abs($off) -ge 3600) { '{0:N1} hours' -f ([math]::Abs($off) / 3600) } else { '{0:N0} minutes' -f ([math]::Abs($off) / 60) }
  $dir = if ($off -gt 0) { 'fast' } else { 'slow' }
  Warn "the clock is $how $dir. A wrong clock breaks websites (certificate errors), Windows Update and sign-ins."
  if (-not (Ask "Set the clock from internet time?")) { Next-Step 50 'run the repair, which sets the clock'; return }
  $domain = $false; try { $domain = [bool](Get-CimInstance Win32_ComputerSystem).PartOfDomain } catch {}
  try { $s = Get-Service w32time; if ($s.StartType -eq 'Disabled') { Set-Service w32time -StartupType Manual }; if ($s.Status -ne 'Running') { Start-Service w32time } } catch {}
  $r = Run 'w32tm.exe' @('/resync', '/rediscover')
  if ($r.Code -ne 0 -and -not $domain) {
    Run 'w32tm.exe' @('/config', '/manualpeerlist:time.windows.com,0x9', '/syncfromflags:manual', '/update') | Out-Null
    Run 'w32tm.exe' @('/resync', '/rediscover') | Out-Null
  }
  $net2 = Get-InternetTimeUtc
  if ($net2 -and [math]::Abs(((Get-Date).ToUniversalTime() - $net2).TotalSeconds) -ge 120 -and -not $domain) {
    # Windows refuses to jump the clock a long way by itself; set it directly from the internet time.
    try { Set-Date -Date $net2.ToLocalTime() | Out-Null } catch {}
  }
  $net3 = Get-InternetTimeUtc
  if ($net3 -and [math]::Abs(((Get-Date).ToUniversalTime() - $net3).TotalSeconds) -lt 120) {
    Fixed "clock set to the correct time"
    if ([math]::Abs($off) -ge 86400) { Say "  If it goes wrong again after the PC has been unplugged, replace the motherboard's clock battery (usually a CR2032 coin cell)." }
  } elseif ($domain) { Say "  This PC takes its time from a work network (domain). Connect to that network, or ask its IT people." }
  else { Warn "the clock could not be set. Set it by hand: Settings > Time & language > Date & time."; Next-Step 55 'set the clock: Settings > Time & language > Date & time' }
  if ($tz) { Say "  time zone: $tz (if the hour is still wrong, the time zone is the cause: Settings > Time & language)" }
}

# ---------- 7. Windows Update ----------
Step 7 'Windows Update' {
  $bad = @()
  foreach ($n in 'wuauserv', 'bits', 'cryptsvc') {
    $s = Get-Service -Name $n -ErrorAction SilentlyContinue
    if (-not $s) { $bad += "the $n service is missing"; continue }
    if ("$($s.StartType)" -eq 'Disabled') { $bad += "the $($s.DisplayName) service is switched off" ; continue }
    if ($Mode -ne 'scan' -and $n -ne 'wuauserv' -and $s.Status -ne 'Running') {
      try { Start-Service -Name $n; $s.WaitForStatus('Running', [TimeSpan]::FromSeconds(15)) } catch { $bad += "the $($s.DisplayName) service won't start" }
    }
  }
  $fails = @()
  try { $fails = @(Get-WinEvent -FilterHashtable @{ LogName = 'System'; ProviderName = 'Microsoft-Windows-WindowsUpdateClient'; Id = 20; StartTime = (Get-Date).AddDays(-30) } -ErrorAction Stop) } catch {}
  if ($fails.Count -ge 3) {
    $code = ''; if ($fails[0].Message -match '0x[0-9A-Fa-f]{8}') { $code = " (latest error $($Matches[0]))" }
    $bad += "$($fails.Count) updates failed to install in the last 30 days$code"
  }
  $lastFix = $null; try { $lastFix = Get-HotFix -ErrorAction Stop | Where-Object InstalledOn | Sort-Object InstalledOn | Select-Object -Last 1 } catch {}
  if ($lastFix) { Say ("  last update installed: {0:yyyy-MM-dd}" -f $lastFix.InstalledOn) }
  if ($lastFix -and $lastFix.InstalledOn -lt (Get-Date).AddDays(-90)) { $bad += "no update has installed for over 3 months" }
  if (-not $bad) { Say "  OK: update services are working"; return }
  foreach ($b in $bad) { Warn "Windows Update: $b" }
  Next-Step 58 "restart the PC and check for updates; if they still fail, $ByHand to reset Windows Update"
  if (-not (Ask "Reset Windows Update? (stops its services, keeps the old update folders as backups, switches the services back on)" -Risky)) { return }

  $stop = 'wuauserv', 'UsoSvc', 'DoSvc', 'bits', 'cryptsvc'
  $defaults = @{ wuauserv = 'Manual'; bits = 'Manual'; cryptsvc = 'Automatic' }
  foreach ($n in $defaults.Keys) { try { if ("$((Get-Service $n).StartType)" -eq 'Disabled') { Set-Service -Name $n -StartupType $defaults[$n] } } catch {} }
  $moved = 0; $paths = "$env:SystemRoot\SoftwareDistribution", "$env:SystemRoot\System32\catroot2"
  foreach ($p in $paths) {
    if (-not (Test-Path -LiteralPath $p)) { continue }
    $new = '{0}.bak-unbrick-{1}' -f (Split-Path $p -Leaf), $Stamp
    for ($try = 1; $try -le 3; $try++) {   # the services restart on their own, so stop them right before each try
      foreach ($n in $stop) { try { Stop-Service -Name $n -Force -ErrorAction Stop } catch {} }
      Start-Sleep -Seconds 2
      try { Rename-Item -LiteralPath $p -NewName $new; $moved++; break } catch {}
    }
  }
  foreach ($n in 'cryptsvc', 'bits', 'wuauserv') { try { Start-Service -Name $n } catch {} }
  if ($moved -eq $paths.Count) {
    Fixed "Windows Update reset. Old folders kept as SoftwareDistribution.bak-unbrick-$Stamp and catroot2.bak-unbrick-$Stamp (delete them in a few weeks if updates work)."
    Say "  Now open Settings > Windows Update and click Check for updates. The first check can take a while."
  } else { Warn "Windows Update could not be fully reset because Windows was using its files. Restart the PC and run this again." }
}

# ---------- 8. blue screens ----------
Step 8 'Recent blue screens (BSOD)' {
  $ev = @()
  try { $ev = @(Get-WinEvent -FilterHashtable @{ LogName = 'System'; Id = 1001, 41; StartTime = (Get-Date).AddDays(-30) } -MaxEvents 10 -ErrorAction Stop |
                Where-Object { $_.Id -eq 41 -or $_.ProviderName -match 'WER-SystemErrorReporting|BugCheck' }) } catch {}
  if (-not $ev) { Say "  None in the last 30 days"; return }
  foreach ($e in $ev | Select-Object -First 5) {
    $what = if ($e.Id -eq 41) { 'shut down unexpectedly (crash, power cut or held power button)' } else { ($e.Message -split "`n")[0].Trim() }
    Say ("  {0:yyyy-MM-dd HH:mm}  {1}" -f $e.TimeCreated, $what)
  }
  if ($ev.Count -gt 5) { Say "  and $($ev.Count - 5)$(if ($ev.Count -ge 10) { ' or' }) more" }
  if (@($ev | Where-Object Id -ne 41).Count -ge 2) { Warn "Windows has crashed with a blue screen more than once this month."; Next-Step 56 "open 'Explain what went wrong' in Unbrick to see what is crashing this PC" }
  if (Test-Path -LiteralPath "$env:SystemRoot\Minidump") {
    if (Get-ChildItem -LiteralPath "$env:SystemRoot\Minidump" -File -ErrorAction SilentlyContinue) {
      Say "  Windows kept a record of each crash in $env:SystemRoot\Minidump, for someone who helps you with this PC."
    }
  }
}

# ---------- 9. startup programs and services ----------
Step 9 'Startup programs and broken services' {
  $start = @(Get-CimInstance Win32_StartupCommand -ErrorAction SilentlyContinue)
  if ($start) { Say "  starts with Windows: $(@($start | ForEach-Object { $_.Name } | Sort-Object -Unique) -join ', ')" }
  foreach ($s in $start) {
    if ("$($s.Command)" -match '\\(Temp|AppData\\Local\\Temp)\\|\\Users\\Public\\') { Warn "startup item '$($s.Name)' runs from a temporary or public folder, a common trick of malware. Check it in Task Manager > Startup."; Next-Step 32 "check the startup item '$($s.Name)' in Task Manager > Startup, and switch it off if you don't know it" }
  }
  # Automatic services that stopped with an error. Services started on demand ("trigger start") and ones that
  # finished cleanly (exit code 0) or never needed to start (1077) are normal and left alone.
  $svcs = @(Get-CimInstance Win32_Service -Filter "StartMode='Auto' AND State='Stopped'" -ErrorAction SilentlyContinue |
            Where-Object { $_.ExitCode -ne 0 -and $_.ExitCode -ne 1077 -and -not (Test-Path -LiteralPath "HKLM:\SYSTEM\CurrentControlSet\Services\$($_.Name)\TriggerInfo") })
  if (-not $svcs) { Say "  OK: no automatic service has crashed" }
  foreach ($s in $svcs) {
    Say "  stopped automatic service: $($s.DisplayName)"
    if ($Mode -eq 'scan') { continue }
    try { Start-Service -Name $s.Name; (Get-Service -Name $s.Name).WaitForStatus('Running', [TimeSpan]::FromSeconds(15)); Fixed "$($s.DisplayName) had stopped: running again" }
    catch { Say "    it would not start. If the program it belongs to works, ignore this." }
  }
}

# ---------- extra: battery and network ----------
Step 0 'Battery and network' {
  $html = if ($Report) { Join-Path (Split-Path $Report) "$env:COMPUTERNAME-$Stamp-battery.html" } else { $null }
  if ($html) { Run 'powercfg.exe' @('/batteryreport', '/output', $html) | Out-Null; if (Test-Path -LiteralPath $html) { Say "  battery report saved to Reports" } }
  try {
    $design = (Get-CimInstance -Namespace root\wmi -ClassName BatteryStaticData -ErrorAction Stop | Select-Object -First 1).DesignedCapacity
    $full   = (Get-CimInstance -Namespace root\wmi -ClassName BatteryFullChargedCapacity -ErrorAction Stop | Select-Object -First 1).FullChargedCapacity
    $cyc = $null; try { $cyc = (Get-CimInstance -Namespace root\wmi -ClassName BatteryCycleCount -ErrorAction Stop | Select-Object -First 1).CycleCount } catch {}
    if ($design -gt 0) {
      $h = [math]::Round(100 * $full / $design)
      Say "  battery: $h% of its original capacity$(if ($cyc) { ", $cyc charge cycles" })"
      if ($h -lt 80 -or $cyc -gt 1000) { Say "  WARNING: the battery is worn. This laptop may shut down suddenly away from the charger. Plan a battery replacement."; Next-Step 70 'plan a new battery for this laptop' }
    }
  } catch {
    if (Get-CimInstance Win32_Battery -ErrorAction SilentlyContinue) { Say "  this PC does not report how worn its battery is" } else { Say "  no battery (desktop PC)" }
  }

  $online = $false
  foreach ($ip in '1.1.1.1', '8.8.8.8') { try { if (Test-Connection $ip -Count 1 -Quiet -ErrorAction Stop) { $online = $true; break } } catch {} }
  if (-not $online) { try { $req = [Net.WebRequest]::Create('http://www.msftconnecttest.com/connecttest.txt'); $req.Timeout = 6000; $req.GetResponse().Close(); $online = $true } catch {} }
  if ($online) { Say "  internet OK"; return }
  Say "  no internet connection"; Next-Step 57 'check the Wi-Fi or cable, and that the router has internet'
  if (Ask "Refresh the network connection (clear the DNS cache, ask the router for a new address)?") {
    Run 'ipconfig.exe' @('/flushdns') | Out-Null; Run 'ipconfig.exe' @('/renew') | Out-Null
    Start-Sleep -Seconds 3
    try { $req = [Net.WebRequest]::Create('http://www.msftconnecttest.com/connecttest.txt'); $req.Timeout = 6000; $req.GetResponse().Close(); Fixed "internet connection is back"; $script:Todo.Remove(57); return } catch {}
    if (Ask "Still offline. Reset Windows' network settings too (Winsock and IP; a restart finishes it; VPN apps and any fixed IP address will need setting up again)?" -Risky) {
      $r = Run 'netsh.exe' @('winsock', 'reset'); Run 'netsh.exe' @('int', 'ip', 'reset') | Out-Null
      if ($r.Code -eq 0) { Fixed "network settings reset: restart the PC to finish"; Next-Step 40 'restart the PC to finish the network repair' } else { Warn "Windows could not reset its network settings. Restart the PC and run this again." }
    } else { Say "  Check the Wi-Fi or cable, and that the router has internet." }
  }
}

# ---------- pop-ups and ransomware (their own scripts, same report) ----------
foreach ($sub in 'notification-spam.ps1', 'ransomware.ps1') {
  try { & (Join-Path $PSScriptRoot $sub) -Mode $Mode -Report $Report }
  catch { Note-Failure $_ $sub; Say "  The $($sub -replace '\.ps1$','') check could not finish, so it was skipped." }
}

# ---------- 10. viruses ----------
Step 10 'Virus scan (ClamAV + Microsoft Defender)' {
  $since = Get-Date   # Defender can also step in while ClamAV is reading files: its finds from now on belong to this scan
  $clam = Join-Path $Stick 'Tools\Windows\clamav\clamscan.exe'
  $db   = Join-Path $Stick 'Tools\clamav-db'
  $dbFiles = @(Get-ChildItem -LiteralPath $db -File -Recurse -ErrorAction SilentlyContinue | Where-Object { $_.Extension -in '.cvd', '.cld' })
  # ClamAV keeps its virus list in memory, about 6 times its size: with less than half of that free, the whole PC grinds to a halt
  $need = 6 * (Size-Of $dbFiles); $mem = 0; try { $mem = 1KB * [double](Get-CimInstance Win32_OperatingSystem -ErrorAction Stop).FreePhysicalMemory } catch {}
  if (-not (Test-Path -LiteralPath $clam)) { Say "  ClamAV, the second virus scanner, is not on this stick. Update the stick in Unbrick: Settings > Check the stick." }
  elseif (-not $dbFiles) { Warn "ClamAV could not run: its virus list (Tools\clamav-db) is missing from the stick. Update the stick in Unbrick: Settings > Check the stick." }
  elseif ($mem -gt 0 -and $mem -lt $need / 2) { Say "  ClamAV was left out: this PC has too little free memory for it ($(GB $mem)). Close programs and run this again to include it." }
  elseif (Disk-Failing) { }
  else {
    # a check gives the likeliest places a quarter of an hour; a repair goes on through everything
    $limit = if ($Mode -eq 'scan') { 15 } else { 120 }
    Say "  ClamAV is scanning, likeliest places first (up to $(if ($Mode -eq 'scan') { '15 minutes' } else { '2 hours' }); you can keep using the PC)..."
    $hits = 0; $broken = $false; $stale = $false; $late = $false; $left = 0; $done = @{}
    $ok = New-Object 'System.Collections.Generic.HashSet[int]'; $unread = New-Object 'System.Collections.Generic.HashSet[int]'   # a set, as the likeliest places come round twice
    $places = @(foreach ($p in Profiles) { foreach ($d in 'Downloads', 'Desktop', 'AppData\Local\Temp', 'AppData\Roaming') { Join-Path $p.FullName $d } }) + "$env:SystemRoot\Temp" + "$env:ProgramData" + "$env:SystemDrive\Users"
    $opts = @("--database=$db", '-r', '--no-summary', '--exclude=\.unbrick-quarantined(-[0-9]+-[0-9]+)?$') + @(Skip-Online) + @($places | Where-Object { Test-Path -LiteralPath $_ })
    $si = New-Object System.Diagnostics.ProcessStartInfo
    $si.FileName = $clam; $si.Arguments = ($opts | ForEach-Object { "`"$_`"" }) -join ' '; $si.UseShellExecute = $false; $si.CreateNoWindow = $true
    $si.RedirectStandardOutput = $true; $si.RedirectStandardError = $true
    $si.StandardOutputEncoding = [Text.Encoding]::UTF8; $si.StandardErrorEncoding = [Text.Encoding]::UTF8   # ClamAV writes file names in UTF-8
    $proc = $null; $clock = [Diagnostics.Stopwatch]::StartNew(); $beat = 1
    try {
      $proc = [Diagnostics.Process]::Start($si)
      $pipes = @($proc.StandardOutput, $proc.StandardError); $reads = @($pipes[0].ReadLineAsync(), $pipes[1].ReadLineAsync())
      while ($reads[0] -or $reads[1]) {
        $min = $clock.Elapsed.TotalMinutes
        if ($min -ge $limit) { $late = $true; break }
        if ($min -ge $beat) { Write-Host ("  still scanning: {0:N0} files checked in {1} min" -f $ok.Count, $beat); $beat = 5 * [math]::Floor($beat / 5) + 5 }
        $n = if ($reads[0] -and $reads[0].IsCompleted) { 0 } elseif ($reads[1] -and $reads[1].IsCompleted) { 1 } else { -1 }
        if ($n -lt 0) { [void][Threading.Tasks.Task]::WaitAny([Threading.Tasks.Task[]]@($reads | Where-Object { $_ }), 5000); continue }
        $l = $reads[$n].Result; $reads[$n] = if ($null -ne $l) { $pipes[$n].ReadLineAsync() }
        if (-not $l) { continue }
        if ($l.EndsWith(': OK')) { [void]$ok.Add($l.GetHashCode()); continue }
        if ($l -match '^(.*): (.+) FOUND$') {
          $f = $Matches[1]; $sig = $Matches[2]
          if ($done[$f]) { continue }   # the likeliest places come round again as part of the whole
          $done[$f] = $true; $hits++
          if ($hits -eq 11) { Say "  more files were found: $(if ($Mode -eq 'scan') { 'only the first ten are listed' } else { 'the rest are listed in the report' })" }
          if ($hits -gt 10 -and $Mode -eq 'scan') { continue }
          $clock.Stop(); $r = 'left'   # time spent answering a question doesn't count
          try { $r = & (Join-Path $PSScriptRoot 'quarantine.ps1') -File $f -Signature $sig -QDir $QDir -Report $Report -Mode $Mode -Brief:($hits -gt 10) }
          catch { Note-Failure $_ 'quarantine'; Alert "$sig in $f could not be quarantined, so it was left in place." }
          $clock.Start(); if ("$r" -eq 'left') { $left++ }
        } elseif ($l -match 'LibClamAV Error: *(cl_load|cli_load|cl_cvd|cli_cvd|Malformed|Can.t load)|No supported database|Malformed database|^ERROR: [^\\]*(database|engine|CVD)') { $broken = $true }
        elseif ($l -match 'Can.t (open|access|read)|denied| ERROR$') { [void]$unread.Add($l.GetHashCode()) }   # files in use or private: normal on a running PC
        elseif ($l -match 'older than') { $stale = $true }
      }
      if (-not $late) {
        $proc.WaitForExit()
        if ($proc.ExitCode -notin 0, 1, 2 -or ($hits + $ok.Count + $unread.Count) -eq 0) { $broken = $true }   # looked at nothing: that is no all-clear
      }
    } catch { Note-Failure $_ 'clamav'; $broken = $true } finally { if ($proc) { try { if (-not $proc.HasExited) { $proc.Kill() } } catch {} } }
    $some = "$('{0:N0}' -f $ok.Count) files checked$(if ($unread.Count) { ", $($unread.Count) in use or locked" })"
    if ($broken) { Warn "ClamAV could not run properly or stopped early, so its scan doesn't count: its virus list may be out of date or damaged. Update the stick in Unbrick: Settings > Check the stick." }
    elseif ($late) { Say "  ClamAV: $(if ($hits) { 'stopped' } else { 'nothing found so far' }) after $(if ($Mode -eq 'scan') { '15 minutes' } else { '2 hours' }) ($some). The likeliest places were done first$(if ($Mode -eq 'scan') { '; Repair goes on for longer' })." }
    elseif ($hits -eq 0) { Say "  ClamAV: nothing found ($some)" }
    if ($hits -gt 10) { Say "  $hits suspicious files in total" }
    if ($hits -gt $left) { if ($Mode -eq 'scan') { Next-Step 25 'run Repair, which locks the suspicious files away' } else { Next-Step 42 'restart the PC and run Repair once more, to be sure nothing suspicious is left' } }
    if ($left) { Next-Step 43 "look at the suspicious files that were left in place. If you don't know one, $ByHand to remove it" }
    if ($stale) { Say "  note: ClamAV's virus list is more than a week old. Update the stick when you can." }
  }

  $mp = $null; try { $mp = Get-MpComputerStatus -ErrorAction Stop } catch {}
  if (-not $mp -or -not $mp.AntivirusEnabled) {
    $av = $null; try { $av = @(Get-CimInstance -Namespace root\SecurityCenter2 -ClassName AntiVirusProduct -ErrorAction Stop) } catch {}
    $on = @($av | Where-Object { $_ -and ([int]$_.productState -band 0xF000) -eq 0x1000 } | ForEach-Object { "$($_.displayName)" } | Sort-Object -Unique); $other = @($on -notmatch 'Defender')
    if ($other) { Say "  $($other -join ' and ') protects this PC, so Microsoft Defender was not used. Run a full scan in $($other[0]) too." }
    elseif ($null -ne $av -and -not $on) { Warn "no antivirus is switched on. Open Windows Security > Virus & threat protection and turn on Microsoft Defender."; Next-Step 22 'turn on Microsoft Defender: Windows Security > Virus & threat protection' }
    else { Say "  Microsoft Defender is off or not answering on this PC (another antivirus may be in charge), so it was not used." }
    return
  }
  # only reported: Defender's extra shield stays on the PC and removes exclusions added later, so a person chooses it in the app
  if (-not $mp.RealTimeProtectionEnabled) { Warn "Microsoft Defender's real-time protection is off. Turn it on: Windows Security > Virus & threat protection > Manage settings."; Next-Step 24 'turn on real-time protection: Windows Security > Virus & threat protection > Manage settings' }
  if ($mp.IsTamperProtected -eq $false) { Say "  tip: turn on Tamper Protection so malware can't switch Defender off (Windows Security > Virus & threat protection > Manage settings)" }
  if ($Mode -eq 'scan') {      # a check changes nothing, and that goes for Defender itself too
    $age = -1; try { if ($null -ne $mp.AntivirusSignatureAge) { $age = [int]$mp.AntivirusSignatureAge } } catch {}
    if ($age -gt 7) { Warn "Microsoft Defender's virus list is $age days old. Windows Security > Virus & threat protection > Check for updates."; Next-Step 26 "update Microsoft Defender: Windows Security > Virus & threat protection > Check for updates" }
    elseif ($age -ge 0) { Say "  Defender's virus list is $(if ($age -eq 0) { "from today" } elseif ($age -eq 1) { '1 day old' } else { "$age days old" })." }
  } else {
    Say "  Updating Microsoft Defender's virus list..."
    try { Update-MpSignature -ErrorAction Stop; Say "  Defender is up to date." } catch { Say "  Defender couldn't update right now (no internet?); scanning with what it has." }
  }
  Say "  Microsoft Defender quick scan (a few minutes)..."
  $ran = $true; try { Start-MpScan -ScanType QuickScan -ErrorAction Stop } catch { $ran = $false; Say "  Defender could not start a scan right now. Restart the PC and run this again." }
  $asked = $true; $new = @(); try { $new = @(Get-MpThreatDetection -ErrorAction Stop | Where-Object { $_.InitialDetectionTime -ge $since.AddMinutes(-1) }) } catch { $asked = $false }
  if (-not $asked) { Say "  Defender did not give its results. Open Windows Security > Virus & threat protection to see them." }
  elseif ($ran -and -not $new) { Say "  Defender: nothing found" }
  foreach ($g in $new | Group-Object ThreatID) {
    $name = "threat $($g.Name)"; try { $name = (Get-MpThreat -ThreatID $g.Name -ErrorAction Stop).ThreatName } catch {}
    if (@($g.Group | Where-Object { -not $_.ActionSuccess }).Count -eq 0) { Fixed "Defender dealt with $name" }
    else { Alert "Defender found $name and has not removed it yet. Open Windows Security > Virus & threat protection to remove it."; Next-Step 21 "remove what Defender found: Windows Security > Virus & threat protection" }
  }
}

# ---------- the answer: one line saying what was found and the one thing to do next ----------
$log = @(); try { $log = @(Get-Content -LiteralPath $Report -Encoding UTF8 -ErrorAction Stop) } catch {}
$from = 0; for ($i = 0; $i -lt $log.Count; $i++) { if ($log[$i].StartsWith('=== Scan & Fix:')) { $from = $i } }   # two runs in the same minute share a report
$log = @($log | Select-Object -Skip $from)
$fixed = @($log -cmatch '^ *\d\d:\d\d:\d\d FIXED ').Count; $bad = @($log -cmatch $(if ($Mode -eq 'auto') { '^ *(\d\d:\d\d:\d\d (ALERT|WARNING) |WARNING: )' } else { '^ *(\d\d:\d\d:\d\d (ALERT|WARNING) |FOUND: |WARNING: )' })).Count   # auto: FOUND files were locked away and count as fixed
if ($log -cmatch 'ALERT this looks like ransomware') { Next-Step 1 'unplug this PC from the network, then follow the ransomware steps above in order' }
$next = $Todo.Keys | Sort-Object | Select-Object -First 1
$found = @($(if ($fixed) { "$fixed thing$(if ($fixed -gt 1) { 's' }) fixed" }), $(if ($bad) { "$bad to look at" }) | Where-Object { $_ }) -join ', '
Say "`nDone.$(if ($Report) { " Report saved to $Report" })"
Say "Result: $(if ($found) { $found } elseif ($log -match 'could not (finish|check|start)|was skipped|was left out|^  skipped: ') { 'no problems found, but not every check could run' } else { 'no problems found' }). $(if ($next) { "Do this next: $($Todo[$next])." } elseif ($bad) { 'Do this next: read the marked lines above.' } else { 'There is nothing you need to do.' })"
