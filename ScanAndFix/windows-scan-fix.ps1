# Scan & Fix for Windows. Run from "Windows - Scan and Fix.bat" (or the app). Windows PowerShell 5.1.
#   -Mode auto : safe fixes run by themselves; anything risky is only reported
#   -Mode scan : look only, change nothing
#   -Mode ask  : ask before each fix (default)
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
# Ask before a fix. -Risky fixes are never done automatically, only after a person says yes.
function Ask([string]$q, [switch]$Risky) {
  if ($Mode -eq 'scan') { Say "  $q -> skipped (scan only)"; return $false }
  if ($Mode -eq 'auto' -and -not $Risky) { Say "  $q -> yes (automatic)"; return $true }
  if ($Mode -eq 'auto') { Say "  $q -> not done automatically. Run again and choose 'ask me before each fix' to do it."; return $false }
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
  try { foreach ($f in (New-Object System.IO.DirectoryInfo $Path).EnumerateFileSystemInfos('*', 'AllDirectories')) { if ([int]$f.Attributes -band 0x441000) { return $true } } } catch {}
  return $false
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
  foreach ($d in $disks) {
    $line = "  {0}: {1} ({2})" -f $d.FriendlyName, $d.HealthStatus, $d.OperationalStatus
    try {
      $r = $d | Get-StorageReliabilityCounter -ErrorAction Stop
      if ($r.Wear -ne $null -and $r.Wear -gt 0) { $line += ", $($r.Wear)% worn" }
      if ($r.Temperature) { $line += ", $($r.Temperature) C" }
      if ($r.ReadErrorsUncorrected -gt 0) { Warn "$($d.FriendlyName) has $($r.ReadErrorsUncorrected) read errors it could not correct. Back up your files soon." }
      if ($r.Wear -ge 90) { Warn "$($d.FriendlyName) is $($r.Wear)% worn out. Back up and plan a replacement." }
    } catch {}
    Say $line
    if ("$($d.HealthStatus)" -notin 'Healthy', '0', 'Unknown', '5', '') { $script:DiskBad = $true; Warn "$($d.FriendlyName) reports its health as '$($d.HealthStatus)'. Back up your files now." }
  }
  try {
    $smart = @(Get-CimInstance -Namespace root\wmi -ClassName MSStorageDriver_FailurePredictStatus -ErrorAction Stop | Where-Object PredictFailure)
    if ($smart) { $script:DiskBad = $true; Alert "a disk is warning that it will fail soon (SMART). Copy your files to another drive today." }
  } catch {}
}

# ---------- 2. free space ----------
Step 2 'Free space' {
  $ld = Get-CimInstance Win32_LogicalDisk -Filter "DeviceID='$env:SystemDrive'"
  $free = [double]$ld.FreeSpace; $size = [double]$ld.Size
  $pct = if ($size -gt 0) { [math]::Round(100 * $free / $size) } else { 0 }
  Say ("  System drive {0} {1} free of {2} ({3}%)" -f $env:SystemDrive, (GB $free), (GB $size), $pct)
  if ($free -ge 10GB -and ($pct -ge 10 -or $free -ge 50GB)) { Say "  OK"; return }
  Warn ("the system drive is nearly full ({0} free). Windows slows down and updates fail when it gets this low." -f (GB $free))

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

  if (($tb + $wb + $doBytes) -lt 100MB) { return }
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
  $r = Run 'chkdsk.exe' $(if ($Mode -eq 'scan') { $env:SystemDrive, '/scan', '/forceofflinefix' } else { $env:SystemDrive, '/scan' })   # scan only: note problems, repair nothing
  # chkdsk exit codes: 0 = no errors, 1 = errors found and fixed, 2 = clean-up done/needed, 3 = errors left or could not check
  if ($r.Code -eq 0) { Say "  OK: no file system problems" }
  elseif ($Mode -eq 'scan' -and $r.Code -in 1, 2) { Warn "the file system on $env:SystemDrive has problems. Run again in auto or ask mode to repair them." }
  elseif ($r.Code -eq 2) { Say "  OK: no errors, only some tidying up that Windows does by itself" }
  elseif ($r.Code -eq 1) { Fixed "chkdsk found small file system problems and repaired them" }
  elseif ($r.Code -ne 3) { Say "  Windows could not check the file system right now (it may be busy). Restart and run this again." }
  else {
    Warn "the file system on $env:SystemDrive has errors that need a repair at the next restart."
    if ($script:DiskBad) { Say "  This disk may be failing, and a repair could make that worse. Copy your files to another drive first."; return }
    if (Ask "Schedule a full disk repair at the next restart? (the restart takes longer than usual)") {
      $old = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
      try { 'Y' | & chkdsk.exe $env:SystemDrive /f 2>&1 | Out-Null } catch {} finally { $ErrorActionPreference = $old }
      $boot = ''; try { $boot = ((Get-ItemProperty 'HKLM:\SYSTEM\CurrentControlSet\Control\Session Manager').BootExecute) -join ' ' } catch {}
      if ($boot -match [regex]::Escape($env:SystemDrive)) { Fixed "disk repair scheduled: restart the PC to run it" }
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
    elseif ($t -match 'repairable') { Warn "the Windows system image is damaged but repairable. Run again in auto or ask mode to repair it." }
    elseif ($r.Code -ne 0) { Say "  Windows could not check its system image right now." }
    else { Say "  checked (scan only: no repair attempted)" }
    return
  }
  Say "  checking and repairing (this can take 10-20 minutes)..."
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
  elseif ($r.Code -eq -2146498529) { Warn "Windows could not find the files it needs to repair itself. Connect to the internet and run again, or put a Windows install image on the stick (build.sh 32 with WIN_ISO)." }
  else { Warn "Windows could not repair its system image (code $($r.Code)). Restart the PC and run this again." }
}

# ---------- 5. Windows system files ----------
Step 5 'Windows system files (SFC)' {
  if ($Mode -eq 'scan') { Say "  skipped (scan only: the system file check also repairs, so it only runs in auto or ask mode)"; return }
  Say "  checking every Windows system file (10-20 minutes)..."
  $r = Run 'sfc.exe' @('/scannow')
  $t = ($r.Out -join ' ') -replace '\s+', ' '
  if ($t -match 'did not find any integrity violations') { Say "  OK: all system files match" }
  elseif ($t -match 'successfully repaired') { Fixed "damaged Windows system files were repaired" }
  elseif ($t -match 'unable to fix') { Warn "some damaged Windows system files could not be repaired. Run this again after a restart; if it still fails, use the stick's Windows install image to repair Windows." }
  elseif ($t -match 'repair pending|pending') { Warn "a Windows repair is waiting for a restart. Restart the PC, then run this again." }
  elseif ($t -match 'could not perform') { Warn "the system file check could not run. Restart the PC and run this again." }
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
  if (-not (Ask "Set the clock from internet time?")) { return }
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
  else { Warn "the clock could not be set. Set it by hand: Settings > Time & language > Date & time." }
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
  foreach ($e in $ev) {
    $what = if ($e.Id -eq 41) { 'shut down unexpectedly (crash, power cut or held power button)' } else { ($e.Message -split "`n")[0].Trim() }
    Say ("  {0:yyyy-MM-dd HH:mm}  {1}" -f $e.TimeCreated, $what)
  }
  if (@($ev | Where-Object Id -ne 41).Count -ge 2) { Warn "Windows has crashed with a blue screen more than once this month." }
  if (Test-Path -LiteralPath "$env:SystemRoot\Minidump") {
    if (Get-ChildItem -LiteralPath "$env:SystemRoot\Minidump" -File -ErrorAction SilentlyContinue) {
      Say "  Crash dumps are in $env:SystemRoot\Minidump. BlueScreenView (in Hiren's BootCD PE on this stick) shows which driver caused them."
    }
  }
}

# ---------- 9. startup programs and services ----------
Step 9 'Startup programs and broken services' {
  foreach ($s in @(Get-CimInstance Win32_StartupCommand -ErrorAction SilentlyContinue)) {
    Say ("  startup: {0}" -f $s.Name)
    if ("$($s.Command)" -match '\\(Temp|AppData\\Local\\Temp)\\|\\Users\\Public\\') { Warn "startup item '$($s.Name)' runs from a temporary or public folder, a common trick of malware. Check it in Task Manager > Startup." }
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
    catch { Say "    could not restart $($s.DisplayName)" }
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
      if ($h -lt 80 -or $cyc -gt 1000) { Say "  WARNING: the battery is worn. This laptop may shut down suddenly away from the charger. Plan a battery replacement." }
    }
  } catch {
    if (Get-CimInstance Win32_Battery -ErrorAction SilentlyContinue) { Say "  this PC does not report how worn its battery is" } else { Say "  no battery (desktop PC)" }
  }

  $online = $false
  foreach ($ip in '1.1.1.1', '8.8.8.8') { try { if (Test-Connection $ip -Count 1 -Quiet -ErrorAction Stop) { $online = $true; break } } catch {} }
  if (-not $online) { try { $req = [Net.WebRequest]::Create('http://www.msftconnecttest.com/connecttest.txt'); $req.Timeout = 6000; $req.GetResponse().Close(); $online = $true } catch {} }
  if ($online) { Say "  internet OK"; return }
  Say "  no internet connection"
  if (Ask "Refresh the network connection (clear the DNS cache, ask the router for a new address)?") {
    Run 'ipconfig.exe' @('/flushdns') | Out-Null; Run 'ipconfig.exe' @('/renew') | Out-Null
    Start-Sleep -Seconds 3
    try { $req = [Net.WebRequest]::Create('http://www.msftconnecttest.com/connecttest.txt'); $req.Timeout = 6000; $req.GetResponse().Close(); Fixed "internet connection is back"; return } catch {}
    if (Ask "Still offline. Reset Windows' network settings too (Winsock and IP; a restart finishes it; VPN apps and any fixed IP address will need setting up again)?" -Risky) {
      $r = Run 'netsh.exe' @('winsock', 'reset'); Run 'netsh.exe' @('int', 'ip', 'reset') | Out-Null
      if ($r.Code -eq 0) { Fixed "network settings reset: restart the PC to finish" } else { Warn "Windows could not reset its network settings. Restart the PC and run this again." }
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
  $clam = Join-Path $Stick 'Tools\Windows\clamav\clamscan.exe'
  $db   = Join-Path $Stick 'Tools\clamav-db'
  if (-not (Test-Path -LiteralPath $clam)) { Say "  ClamAV is not on the stick (run build.sh to add it)" }
  elseif (-not (Get-ChildItem -LiteralPath $db -Include '*.cvd', '*.cld' -Recurse -ErrorAction SilentlyContinue)) {
    Say "  WARNING: the virus scan could not run: the stick's virus database (Tools\clamav-db) is missing. Rebuild the stick or copy fresh definitions."
  } else {
    Say "  scanning user folders and program data (this can take a long time)..."
    $hits = 0; $broken = $false; $stale = $false; $unread = 0; $skipDirs = @()
    foreach ($p in Profiles) {
      foreach ($o in @(Get-ChildItem -LiteralPath $p.FullName -Directory -Force -Filter 'OneDrive*' -ErrorAction SilentlyContinue)) {
        if (Has-OnlineOnly $o.FullName) { $skipDirs += "--exclude-dir=^$([regex]::Escape($o.FullName))$"; Say "  skipping $($o.FullName): some of its files are only online, and scanning would download them all" }
      }
    }
    $old = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
    try {
      & $clam "--database=$db" -r -i --no-summary @skipDirs "$env:SystemDrive\Users" "$env:ProgramData" "$env:SystemRoot\Temp" 2>&1 | ForEach-Object {
        $l = "$_"
        if ($l -match '^(.*): (.+) FOUND$') {
          $hits++; $f = $Matches[1]; $sig = $Matches[2]
          if ($hits -eq 11) { Say "  more files were found: the rest are listed briefly" }
          if ($hits -gt 10 -and $Mode -eq 'scan') { return }
          Say "  FOUND: $sig in $f"
          try { & (Join-Path $PSScriptRoot 'quarantine.ps1') -File $f -Signature $sig -QDir $QDir -Report $Report -Mode $Mode -Brief:($hits -gt 10) }
          catch { Note-Failure $_ 'quarantine'; Say "    could not quarantine this file. Defender will be asked to deal with it." }
        } elseif ($l -match 'LibClamAV Error: *(cl_load|cli_load|cl_cvd|cli_cvd|Malformed|Can.t load)|No supported database|Malformed database|ERROR: .*(database|engine)') { $broken = $true }
        elseif ($l -match 'Can.t (open|access|read)|denied| ERROR$') { $unread++ }   # files in use or private: normal on a running PC
        elseif ($l -match 'older than') { $stale = $true }
      }
      if (($LASTEXITCODE -eq 2 -and $hits -eq 0 -and $unread -eq 0) -or $LASTEXITCODE -notin 0, 1, 2) { $broken = $true }
    } catch { $broken = $true } finally { $ErrorActionPreference = $old }
    if ($broken) { Say "  WARNING: the virus scan could not run properly or stopped early: the stick's virus database may be out of date or damaged." }
    elseif ($hits -eq 0) { Say "  ClamAV: nothing found$(if ($unread) { " ($unread files were in use or locked, so ClamAV could not read them)" })" }
    if ($hits -gt 10) { Say "  FOUND: $hits files in total" }
    if ($stale) { Say "  note: the stick's virus definitions are more than a week old. Refresh them when you can." }
  }

  $mp = $null; try { $mp = Get-MpComputerStatus -ErrorAction Stop } catch {}
  if (-not $mp -or -not $mp.AntivirusEnabled) { Say "  Microsoft Defender is off on this PC (another antivirus may be in charge), so it was not used."; return }
  $sh = Join-Path $PSScriptRoot 'defender-shield.ps1'
  # only its status: switching it on stays on this PC and removes Defender exclusions added later, so a person chooses that in the app
  if (Test-Path -LiteralPath $sh) { & powershell -NoProfile -ExecutionPolicy Bypass -File $sh status | ForEach-Object { Say $_ } }
  Say "  Updating Microsoft Defender's virus definitions..."
  try { Update-MpSignature -ErrorAction Stop; Say "  Defender is up to date." } catch { Say "  Defender couldn't update right now (no internet?); scanning with what it has." }
  Say "  Microsoft Defender quick scan..."
  $start = Get-Date
  try { Update-MpSignature -ErrorAction Stop | Out-Null } catch {}   # fine if offline
  try { Start-MpScan -ScanType QuickScan -ErrorAction Stop } catch { Say "  Defender could not start a scan right now."; return }
  $asked = $true; $new = @(); try { $new = @(Get-MpThreatDetection -ErrorAction Stop | Where-Object { $_.InitialDetectionTime -ge $start.AddMinutes(-1) }) } catch { $asked = $false }
  if (-not $asked) { Say "  Defender finished, but did not give its results. Open Windows Security > Virus & threat protection to see them." }
  elseif (-not $new) { Say "  Defender: nothing found" }
  foreach ($d in $new) {
    $name = "threat $($d.ThreatID)"; try { $name = (Get-MpThreat -ThreatID $d.ThreatID -ErrorAction Stop).ThreatName } catch {}
    if ($d.ActionSuccess) { Fixed "Defender removed $name" }
    else { Say "  FOUND: Defender found $name. Open Windows Security > Virus & threat protection to remove it." }
  }
}

Say "`nDone.$(if ($Report) { " Report saved to $Report" })"
