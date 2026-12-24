# Guardian for Windows: protection that STAYS on the computer after the stick is removed. Run as admin.
#   install     : harden Microsoft Defender, add a ransomware tripwire, and fill the stick's Vault
#   reconnect   : after a tripwire alarm (and a clean-up), turn the network back on and re-arm the tripwire
#   uninstall   : remove the tripwire and put Defender's settings back the way they were before
#   freeze-test : prove the freeze-and-dump step works here, on a small test program it opens (changes nothing else)
# It doesn't replace Defender: it switches on the strongest protections Defender ships with (mostly
# off by default) and adds a tripwire. When the tripwire's hidden bait files are encrypted it freezes the
# program writing the most, cuts the network and saves that program's memory to the stick (its encryption keys
# may be in there). The program stays frozen, not ended: it is a best guess, and reconnect can un-freeze it.
param([string]$Action = 'install', [string]$Report)
$ErrorActionPreference = 'Stop'
$Action = "$Action".Trim().ToLower()
if ($Action -notin 'install', 'uninstall', 'reconnect', 'freeze-test') { Write-Host "Unknown action '$Action'. Use install, reconnect, uninstall or freeze-test."; exit 1 }
$Stick = Split-Path -Parent $PSScriptRoot
$Home2 = Join-Path $env:ProgramData 'RepairStickGuardian'
$Task = 'RepairStick Tripwire'
$BaitName = '!0000-do-not-touch'
if (-not $Report) {
  $Report = Join-Path $env:TEMP 'unbrick-guardian.txt'
  try { $d = Join-Path $Stick 'Reports'; New-Item -ItemType Directory -Force -Path $d | Out-Null; $Report = Join-Path $d "$env:COMPUTERNAME-$(Get-Date -Format yyyy-MM-dd_HHmm)-guardian.txt" } catch {}
}
function Say([string]$t) { Write-Host $t; try { Add-Content -LiteralPath $Report -Value $t -Encoding UTF8 } catch {} }
function Now { Get-Date -Format 'HH:mm:ss' }
function Fixed([string]$t) { Say "  $(Now) FIXED $t" }
function Warn([string]$t) { Say "  $(Now) WARNING $t" }
function Run([string]$Exe, [string[]]$ArgList = @()) {
  $old = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
  try { & $Exe @ArgList 2>&1 | Out-Null; $code = $LASTEXITCODE } catch { $code = -1 } finally { $ErrorActionPreference = $old }
  $code
}
function Profiles {
  Get-ChildItem -LiteralPath "$env:SystemDrive\Users" -Directory -Force -ErrorAction SilentlyContinue |
    Where-Object { $_.Name -notin 'Public', 'Default', 'Default User', 'All Users', 'defaultuser0' -and -not ($_.Attributes -band [IO.FileAttributes]::ReparsePoint) }
}
$isAdmin = $false
try { $isAdmin = (New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator) } catch {}
if (-not $isAdmin) {
  Write-Host "Guardian needs administrator rights. Open Unbrick again and choose Yes when Windows asks."; exit 1
}

# Attack Surface Reduction rules (Microsoft's documented IDs). 1 = block, 2 = audit only.
$ASR = [ordered]@{
  'c1db55ab-c21a-4637-bb3f-a12568109d35' = 1  # advanced protection against ransomware
  '9e6c4e1f-7d60-472f-ba1a-a39ef669e4b2' = 1  # block stealing passwords from LSASS
  'be9ba2d9-53ea-4cdc-84e5-9b1eeee46550' = 1  # block programs arriving by email
  'd4f940ab-401b-4efc-aadc-ad5f3c50688a' = 1  # block Office apps starting other programs
  '5beb7efe-fd9a-4556-801d-275e5ffc04cc' = 1  # block obfuscated scripts
  'd3e037e1-3eb8-44c8-a917-57927947596d' = 1  # block JS/VBS launching downloads
  'e6db77e5-3df2-4cf1-b95a-636979351e5b' = 1  # block WMI persistence
  '01443614-cd74-433a-b99e-2ecdc07bfc25' = 2  # unknown/new programs: audit only (blocking breaks some apps)
}
# Defender settings Guardian changes; their old values are saved at install so uninstall can put them back.
$MpKeys = 'EnableControlledFolderAccess', 'PUAProtection', 'CloudBlockLevel', 'CloudExtendedTimeout', 'MAPSReporting', 'SubmitSamplesConsent', 'EnableNetworkProtection'

# ---------------------------------------------------------------------------------------------------------
# The tripwire. Saved to ProgramData and run every minute as SYSTEM, so it works with the stick unplugged.
$Tripwire = @'
# Unbrick Guardian tripwire. Runs every minute as SYSTEM (scheduled task "RepairStick Tripwire").
# Ransomware encrypts every file it finds, including hidden bait files that nothing else touches. When a bait
# file is changed or renamed: freeze the program writing the most, cut the network, save its memory to the
# stick (Quarantine\<computer>-memory, the encryption keys may be in it), warn the user, scan. It is only
# ended if it can't be frozen.
#   -TestPid <id> : run only the freeze-and-dump step on that process (used by "guardian.ps1 freeze-test")
#   -Resume : un-freeze what an alarm froze (used by "guardian.ps1 reconnect")
param([int]$TestPid = 0, [switch]$Resume)
$ErrorActionPreference = 'SilentlyContinue'
$H = Join-Path $env:ProgramData 'RepairStickGuardian'
function Log([string]$t) {
  if ($TestPid) { Write-Host "  $t"; return }
  try { Add-Content -LiteralPath (Join-Path $H 'alerts.log') -Value ('{0}  {1}' -f (Get-Date -Format s), $t) } catch {}
}

$cs = @"
using System;
using System.IO;
using System.Runtime.InteropServices;
public static class UnbrickFreeze {
  [DllImport("kernel32.dll", SetLastError = true)] static extern IntPtr OpenProcess(uint access, bool inherit, int pid);
  [DllImport("kernel32.dll", SetLastError = true)] static extern bool CloseHandle(IntPtr handle);
  [DllImport("ntdll.dll")] static extern int NtSuspendProcess(IntPtr process);
  [DllImport("ntdll.dll")] static extern int NtResumeProcess(IntPtr process);
  [DllImport("dbghelp.dll", SetLastError = true)] static extern bool MiniDumpWriteDump(IntPtr process, uint pid, IntPtr file, uint dumpType, IntPtr exceptionParam, IntPtr userStreamParam, IntPtr callbackParam);
  const uint PROCESS_SUSPEND_RESUME = 0x0800, PROCESS_QUERY_INFORMATION = 0x0400, PROCESS_VM_READ = 0x0010, PROCESS_DUP_HANDLE = 0x0040;
  static string Ntcall(int pid, bool suspend) {
    IntPtr h = OpenProcess(PROCESS_SUSPEND_RESUME, false, pid);
    if (h == IntPtr.Zero) return "cannot open process, error " + Marshal.GetLastWin32Error();
    try { int status = suspend ? NtSuspendProcess(h) : NtResumeProcess(h); return status == 0 ? null : "status 0x" + status.ToString("X8"); }
    finally { CloseHandle(h); }
  }
  public static string Suspend(int pid) { return Ntcall(pid, true); }
  public static string Resume(int pid) { return Ntcall(pid, false); }
  public static string Dump(int pid, string path, uint dumpType) {
    IntPtr h = OpenProcess(PROCESS_QUERY_INFORMATION | PROCESS_VM_READ | PROCESS_DUP_HANDLE, false, pid);
    if (h == IntPtr.Zero) return "cannot open process, error " + Marshal.GetLastWin32Error();
    try {
      using (FileStream fs = new FileStream(path, FileMode.Create, FileAccess.ReadWrite, FileShare.None)) {
        if (!MiniDumpWriteDump(h, (uint)pid, fs.SafeFileHandle.DangerousGetHandle(), dumpType, IntPtr.Zero, IntPtr.Zero, IntPtr.Zero))
          return "dump failed, error 0x" + Marshal.GetLastWin32Error().ToString("X8");
      }
      return null;
    } finally { CloseHandle(h); }
  }
}
"@

# Where frozen memory goes: the stick if it's plugged in (any drive with Unbrick's ScanAndFix folder), else here.
function Dump-Folder {
  foreach ($d in @(Get-CimInstance Win32_LogicalDisk | Where-Object { $_.DriveType -eq 2 -or $_.DriveType -eq 3 })) {
    foreach ($r in "$($d.DeviceID)\", "$($d.DeviceID)\System files") {   # where the tools are depends on how the stick is laid out
      if (Test-Path -LiteralPath (Join-Path $r 'ScanAndFix\guardian.ps1')) { return (Join-Path $r "Quarantine\$env:COMPUTERNAME-memory") }
    }
  }
  if ($TestPid) { return (Join-Path $env:TEMP 'unbrick-memory-test') }
  return (Join-Path $H 'memory')
}

# The process writing the most right now (sampled over 3 seconds), plus other copies of the same program.
function Top-Writers {
  $skip = 'System', 'Idle', 'Registry', 'smss', 'csrss', 'wininit', 'winlogon', 'services', 'lsass', 'LsaIso', 'svchost',
          'fontdrvhost', 'dwm', 'Memory Compression', 'MsMpEng', 'NisSrv', 'MsSense', 'MpDefenderCoreService',
          'SecurityHealthService', 'SgrmBroker', 'TrustedInstaller', 'TiWorker', 'audiodg', 'conhost', 'explorer', 'SearchIndexer', 'vmmem', 'vmmemWSL'
  $mine = @($PID); try { $mine += [int](Get-CimInstance Win32_Process -Filter "ProcessId=$PID").ParentProcessId } catch {}
  $a = @{}; foreach ($p in @(Get-CimInstance Win32_Process)) { $a[[int]$p.ProcessId] = [double]$p.WriteTransferCount }
  Start-Sleep -Seconds 3
  $rows = foreach ($p in @(Get-CimInstance Win32_Process)) {
    $id = [int]$p.ProcessId
    # a Windows name only counts for Windows' own program: ransomware likes to call itself svchost.exe too
    $own = -not $p.ExecutablePath -or $p.ExecutablePath -match '^[A-Z]:\\(ProgramData\\Microsoft|Program Files)\\Windows Defender' -or ($p.ExecutablePath -like "$env:SystemRoot\*" -and $p.ExecutablePath -notlike "$env:SystemRoot\Temp\*")
    if ($id -le 4 -or $id -in $mine -or ($own -and ($p.Name -replace '\.exe$', '') -in $skip)) { continue }
    $before = 0; if ($a.ContainsKey($id)) { $before = $a[$id] }
    New-Object psobject -Property @{ Id = $id; Name = $p.Name; Path = $p.ExecutablePath; Delta = [double]$p.WriteTransferCount - $before }
  }
  $top = $rows | Where-Object { $_.Delta -ge 1MB } | Sort-Object Delta -Descending | Select-Object -First 1
  if (-not $top) { return }
  $top
  if ($top.Path) { $rows | Where-Object { $_.Path -eq $top.Path -and $_.Id -ne $top.Id } }
}

# When a process started: process numbers are used again, so a number alone doesn't say which program it is.
function Get-Began([int]$id) { try { "$((Get-Process -Id $id -ErrorAction Stop).StartTime.ToFileTimeUtc())" } catch { '' } }

# A program's memory can hold passwords: on this PC only administrators may open the folder.
function New-Private([string]$dir) {
  New-Item -ItemType Directory -Force -Path $dir | Out-Null
  if ($dir -like "$H*") { & icacls.exe $dir /inheritance:r /grant:r '*S-1-5-18:(OI)(CI)F' '*S-1-5-32-544:(OI)(CI)F' 2>&1 | Out-Null }
}

# Freeze every target first (no more files get locked), then save each one's memory, then stop it.
function Freeze-Dump-Stop($targets, [scriptblock]$BetweenFreezeAndDump) {
  if (-not ('UnbrickFreeze' -as [type])) {
    try { Add-Type -TypeDefinition $cs -Language CSharp -ErrorAction Stop } catch { Log 'could not load the freeze helper; stopping the program instead'; }
  }
  $frozen = @()
  $haveHelper = [bool]('UnbrickFreeze' -as [type])
  foreach ($t in $targets) {
    if ($haveHelper) { $e = [UnbrickFreeze]::Suspend($t.Id); if ($e) { Log "could not freeze $($t.Name) ($($t.Id)): $e" } else { $frozen += $t.Id; if (-not $TestPid) { Add-Content -LiteralPath (Join-Path $H 'frozen.txt') -Value "$($t.Id)|$(Get-Began $t.Id)|$($t.Name)" -Encoding UTF8 }; Log "froze $($t.Name) ($($t.Id))" } }
  }
  if ($BetweenFreezeAndDump) { & $BetweenFreezeAndDump }
  $out = Dump-Folder; New-Private $out
  $saved = @()
  foreach ($t in $targets) {
    if ($haveHelper) {
      $file = Join-Path $out ('{0}-{1}-{2}.dmp' -f ($t.Name -replace '\.exe$', '' -replace '[^\w.-]', '_'), $t.Id, (Get-Date -Format yyyyMMdd-HHmmss))
      # Full memory if the drive has room for it, otherwise just the program's private writable memory (where keys live).
      $type = 0x1806   # FullMemory | HandleData | FullMemoryInfo | ThreadInfo
      try {
        $need = [double](Get-Process -Id $t.Id).PrivateMemorySize64 * 1.5 + 200MB
        $di = New-Object IO.DriveInfo ([IO.Path]::GetPathRoot($out))
        if ([double]$di.AvailableFreeSpace -lt $need -or ($di.DriveFormat -like 'FAT*' -and $need -ge 4GB)) { $type = 0x1204 }   # PrivateReadWriteMemory | HandleData | ThreadInfo
      } catch {}
      $e = [UnbrickFreeze]::Dump($t.Id, $file, $type)
      if ($e -and -not $TestPid) {   # the stick is full or was pulled out: once more, on this PC
        Log "could not save it to ${out}: $e"; Remove-Item -LiteralPath $file -Force -ErrorAction SilentlyContinue
        $here = Join-Path $H 'memory'; New-Private $here
        $file = Join-Path $here (Split-Path $file -Leaf); $e = [UnbrickFreeze]::Dump($t.Id, $file, 0x1204)
      }
      if ($e) { Log "could not save the memory of $($t.Name) ($($t.Id)): $e"; Remove-Item -LiteralPath $file -Force -ErrorAction SilentlyContinue }
      else { $mb = [math]::Round((Get-Item -LiteralPath $file).Length / 1MB); Log "saved $mb MB of $($t.Name)'s memory to $file"; $saved += $file }
    }
    # frozen is enough: it can't write any more, and if the guess was wrong nobody's open work is lost
    if (-not $TestPid -and $t.Id -in $frozen) { continue }
    try { Stop-Process -Id $t.Id -Force -ErrorAction Stop; Log "stopped $($t.Name) ($($t.Id))" } catch { Log "could not stop $($t.Name) ($($t.Id))" }
  }
  $saved
}

if ($Resume) {
  if (-not ('UnbrickFreeze' -as [type])) { try { Add-Type -TypeDefinition $cs -Language CSharp -ErrorAction Stop } catch { return } }
  foreach ($line in @(Get-Content -LiteralPath (Join-Path $H 'frozen.txt'))) {
    $id, $began, $name = $line -split '\|', 3   # the same process still, not another one that got its number later
    if ($began -and $began -eq (Get-Began $id) -and -not [UnbrickFreeze]::Resume([int]$id)) { $name }
  }
  Remove-Item -LiteralPath (Join-Path $H 'frozen.txt') -Force
  return
}
if ($TestPid -gt 0) {
  $p = Get-CimInstance Win32_Process -Filter "ProcessId=$TestPid"
  if (-not $p) { 'no such process'; return }
  Freeze-Dump-Stop @((New-Object psobject -Property @{ Id = $TestPid; Name = $p.Name; Path = $p.ExecutablePath }))
  return
}

# how random a file's contents are: 8 is fully random, which is how encrypted files look
function Get-Entropy([string]$f) {
  try { $b = [IO.File]::ReadAllBytes($f) } catch { return 0 }
  $c = New-Object int[] 256; foreach ($x in $b) { $c[$x]++ }
  $e = 0.0; foreach ($k in $c) { if ($k) { $p = $k / $b.Length; $e -= $p * [math]::Log($p, 2) } }
  $e
}
if (Test-Path -LiteralPath (Join-Path $H 'tripped')) { return }   # already fired; "guardian.ps1 reconnect" re-arms it
$followed = @{}; $changed = @(); $missing = @(); $swapped = @(); $seen = @(Get-Content -LiteralPath (Join-Path $H 'seen.txt'))   # encrypted copies left from an earlier alarm
foreach ($line in @(Get-Content -LiteralPath (Join-Path $H 'bait.txt'))) {
  $hash, $path = $line -split '\|', 2
  if (-not $path) { continue }
  if (Test-Path -LiteralPath $path) {
    # kept only online by OneDrive: reading it would download it, and scrambling it would bring it back first
    if ([int](Get-Item -LiteralPath $path -Force).Attributes -band 0x400000) { continue }
    $now = $null; try { $now = (Get-FileHash -LiteralPath $path -Algorithm SHA256 -ErrorAction Stop).Hash } catch {}
    if ($now -and $now -ne $hash) { $changed += $path }   # unreadable (a backup or virus scan has it open) proves nothing: look again in a minute
  } else {
    # renamed (bait.docx -> bait.docx.locked) means encrypted, and so does a new scrambled file of the same size
    # in its place (counted only when that happened to two or more);
    # simply gone, even several at once, is someone tidying up, a removed account or OneDrive moving the folder
    $kids = @(Get-ChildItem -LiteralPath (Split-Path $path) -File -Force -ErrorAction SilentlyContinue)
    $renamed = @($kids | Where-Object { $_.Name -like ((Split-Path $path -Leaf) + '?*') -and "$($_.FullName)|$($_.LastWriteTimeUtc.Ticks)" -notin $seen })
    if ($renamed) { $changed += $path; continue }
    # OneDrive's backup moves whole folders: when the bait went along unharmed, watch it where it is now
    $leaf = Split-Path $path -Leaf
    $moved = $null
    $moved = Get-ChildItem -Path (Join-Path (Split-Path (Split-Path $path)) "OneDrive*\*\$leaf") -File -Force -ErrorAction SilentlyContinue |
      Where-Object { ([int]$_.Attributes -band 0x400000) -or (Get-FileHash -LiteralPath $_.FullName -Algorithm SHA256).Hash -eq $hash } | Select-Object -First 1
    if ($moved) { $followed[$line] = "$hash|$($moved.FullName)"; continue }
    $missing += $path
    if (@($kids | Where-Object { $_.Length -ge 70696 -and $_.Length -le 71800 -and $_.LastWriteTime -gt (Get-Date).AddMinutes(-10) -and (Get-Entropy $_.FullName) -gt 7.9 }).Count) { $swapped += $path }
  }
}
if ($swapped.Count -ge 2) { $changed += $swapped }
if ($followed.Count) {
  $bf = Join-Path $H 'bait.txt'
  Set-Content -LiteralPath $bf -Encoding UTF8 -Value @(Get-Content -LiteralPath $bf | ForEach-Object { if ($followed[$_]) { $followed[$_] } else { $_ } } | Select-Object -Unique)
  Log "$($followed.Count) bait file(s) were moved by OneDrive; they are watched in their new place"
}
if (-not $changed) {
  $mf = Join-Path $H 'missing.txt'   # noted once, not every minute
  if ($missing -and "$(Get-Content -LiteralPath $mf)" -ne "$($missing.Count)") { Set-Content -LiteralPath $mf -Value $missing.Count; Log "$($missing.Count) bait file(s) were deleted (probably by hand); run Guardian install again to put them back" }
  return
}

# A warning on everyone's screen (short: msg.exe is only sure of about 250 letters). Home editions have no msg.exe.
function Tell([string]$text) {
  $msg = Join-Path $env:SystemRoot 'System32\msg.exe'
  if (Test-Path -LiteralPath $msg) { & $msg * /TIME:86400 $text; return }
  try {
    $act = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument ("-NoProfile -WindowStyle Hidden -Command `"[void](New-Object -ComObject WScript.Shell).Popup('" + ($text -replace "'", "''") + "', 0, 'Unbrick Guardian', 4144)`"")
    $who = New-ScheduledTaskPrincipal -GroupId 'S-1-5-32-545' -RunLevel Limited
    $set = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -MultipleInstances Parallel   # laptops on battery too, and a second box while the first is open
    Register-ScheduledTask -TaskName 'RepairStick Alert' -Action $act -Principal $who -Settings $set -Force -ErrorAction Stop | Out-Null
    Start-ScheduledTask -TaskName 'RepairStick Alert' -ErrorAction Stop
  } catch { Log 'the warning could not be shown on screen' }
}

Set-Content -LiteralPath (Join-Path $H 'tripped') -Value (Get-Date -Format s)
Log "RANSOMWARE TRIPWIRE: $($changed.Count) bait file(s) changed"
$targets = @(Top-Writers); $script:told = $false
if (-not $targets) { Log 'no program is writing heavily right now (it may have finished)' }
$cut = {
  $up = @(Get-NetAdapter | Where-Object Status -eq 'Up')
  $up | ForEach-Object { $_.Name } | Add-Content -LiteralPath (Join-Path $H 'cut-adapters.txt') -Encoding UTF8   # added to, so one still off from last time isn't forgotten
  $up | Disable-NetAdapter -Confirm:$false
  Log "network cut ($($up.Count) adapter(s))"
  if ($frozen) {   # saving its memory can take minutes: say why the internet went off before that, not after
    $name = "$($targets[0].Name)" -replace '[^\w .-]', '_'; if ($name.Length -gt 40) { $name = $name.Substring(0, 40) }
    Tell "RANSOMWARE WARNING from Unbrick: files here were being scrambled. '$name' was frozen and the internet is off. Leave the PC on: a second message says when to shut down. If none comes in 15 minutes, shut down anyway."
    $script:told = $true
  }
}
if ($targets) { $saved = @(Freeze-Dump-Stop $targets $cut) } else { & $cut }

$text = 'RANSOMWARE WARNING from Unbrick: files here were being scrambled, so the internet is off. Shut down this PC now, then start it from the Unbrick stick and run a repair.'
if ($script:told) { $text = "From Unbrick: now shut down this PC, start it from the Unbrick stick and run a repair. Sure it was a false alarm? On the stick, open Windows - Start Here and choose 'Guardian: turn the network back on'." }
Tell $text
$mpc = Join-Path $env:ProgramFiles 'Windows Defender\MpCmdRun.exe'
if (Test-Path -LiteralPath $mpc) { Start-Process -FilePath $mpc -ArgumentList '-Scan', '-ScanType', '1' -WindowStyle Hidden }
'@
# ---------------------------------------------------------------------------------------------------------

# Everyone's Documents, Desktop and Pictures, wherever they are now: OneDrive moves them, and so do people with a second drive.
function Person-Folders {
  $names = @(@('Documents', '.docx', 'Personal'), @('Desktop', '.xlsx', 'Desktop'), @('Pictures', '.jpg', 'My Pictures'))
  $found = @()
  foreach ($p in Profiles) {
    $tops = @($p.FullName) + @(Get-ChildItem -LiteralPath $p.FullName -Directory -Filter 'OneDrive*' -Force -ErrorAction SilentlyContinue | ForEach-Object { $_.FullName })
    foreach ($top in $tops) { foreach ($n in $names) { $found += New-Object psobject -Property @{ Who = $p.FullName; Dir = (Join-Path $top $n[0]); Ext = $n[1] } } }
  }
  # signed-in people: what Windows itself says about where they are now (also right when the folder has another name, like OneDrive\Dokumente)
  foreach ($h in @(Get-ChildItem 'Registry::HKEY_USERS' -ErrorAction SilentlyContinue | Where-Object { $_.PSChildName -match '^S-1-(5-21|12-1)-[\d-]+$' })) {
    $root = "Registry::HKEY_USERS\$($h.PSChildName)"
    $who = ''; try { $who = [string](Get-Item -LiteralPath "$root\Volatile Environment" -ErrorAction Stop).GetValue('USERPROFILE') } catch {}
    $key = $null; try { $key = Get-Item -LiteralPath "$root\Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders" -ErrorAction Stop } catch {}
    foreach ($n in $names) {
      $dir = ''; if ($key) { $dir = [string]$key.GetValue($n[2], '', 'DoNotExpandEnvironmentNames') }
      if ($who) { $dir = $dir -replace '(?i)^%USERPROFILE%', $who.Replace('$', '$$') }
      if ($dir -match '^[A-Za-z]:\\[^%]+$' -and $dir -notin @($found | ForEach-Object { $_.Dir })) { $found += New-Object psobject -Property @{ Who = $who; Dir = $dir; Ext = $n[1] } }   # not a network folder: the tripwire can't see those
    }
  }
  $found | Where-Object { Test-Path -LiteralPath $_.Dir } | Sort-Object Dir -Unique
}

# Bait files: one per Documents / Desktop / Pictures of every user. Same content everywhere, and a plain copy
# goes in the stick's Vault, so unlock.py can compare an encrypted bait with its original.
function Bait-Bytes([string]$ext) {
  $note = [Text.Encoding]::ASCII.GetBytes("UNBRICK GUARDIAN BAIT FILE - PLEASE LEAVE IT ALONE. It is hidden, contains nothing personal and lets Unbrick notice ransomware.`r`n")
  $seed = 0; foreach ($c in $ext.ToCharArray()) { $seed = $seed * 31 + [int]$c }
  $rnd = New-Object Random ($seed % 2147483647)   # fixed seed per type: the same bytes every time
  $body = New-Object byte[] 65536; $rnd.NextBytes($body)
  [byte[]]($note * 40 + $body)
}
function Place-Baits {
  $lines = @(); $seen = @(); $blocked = 0; $made = @{}
  $vault = Join-Path $Stick "Vault\$env:COMPUTERNAME"
  try { New-Item -ItemType Directory -Force -Path $vault | Out-Null } catch { $vault = $null }
  foreach ($f in @(Person-Folders)) {
    $name = $BaitName + $f.Ext; $file = Join-Path $f.Dir $name
    if (-not $made[$f.Ext]) { $made[$f.Ext] = Bait-Bytes $f.Ext }
    # an encrypted copy left from an alarm (bait.docx.locked) stays for unlock.py, but must not set the tripwire off again
    foreach ($o in @(Get-ChildItem -LiteralPath $f.Dir -Force -ErrorAction SilentlyContinue | Where-Object { $_.Name -like "$name?*" })) {
      $seen += "$($o.FullName)|$($o.LastWriteTimeUtc.Ticks)"
    }
    try {
      if (-not (Test-Path -LiteralPath $file)) { [IO.File]::WriteAllBytes($file, $made[$f.Ext]) }
      $it = Get-Item -LiteralPath $file -Force
      if (-not ($it.Attributes -band [IO.FileAttributes]::Hidden)) { try { $it.Attributes = $it.Attributes -bor [IO.FileAttributes]::Hidden } catch {} }
      $lines += (Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash + '|' + $file
    } catch { $blocked++ }
    if ($vault) { try { $ref = Join-Path $vault $name; if (-not (Test-Path -LiteralPath $ref)) { [IO.File]::WriteAllBytes($ref, $made[$f.Ext]) } } catch {} }
  }
  Set-Content -LiteralPath (Join-Path $Home2 'bait.txt') -Value $lines -Encoding UTF8
  Set-Content -LiteralPath (Join-Path $Home2 'seen.txt') -Value $seen -Encoding UTF8
  Remove-Item -LiteralPath (Join-Path $Home2 'missing.txt') -Force -ErrorAction SilentlyContinue
  New-Object psobject -Property @{ Count = $lines.Count; Blocked = $blocked }
}
# Windows' ransomware shield also stops this script writing into Documents, and it is never switched off here to get round that.
function Say-Blocked([int]$n) {
  if ($n) { Warn "$n folder(s) could not be given a bait file, so ransomware could go unnoticed there. Windows' own ransomware shield is probably in the way. Once this PC is clean: switch off Controlled folder access in Windows Security > Virus & threat protection > Ransomware protection, then install Guardian again, which switches it back on." }
}
# Programs an alarm froze that are still there (a restart ends them).
function Still-Frozen {
  foreach ($line in @(Get-Content -LiteralPath (Join-Path $Home2 'frozen.txt') -ErrorAction SilentlyContinue)) {
    $id, $began, $name = $line -split '\|', 3
    try { $g = Get-Process -Id ([int]$id) -ErrorAction Stop; if ("$($g.StartTime.ToFileTimeUtc())" -eq $began) { New-Object psobject -Property @{ Name = $name; Path = "$($g.Path)" } } } catch {}
  }
}
# Put back what an alarm switched off: the network adapters, and (only when the person knows the program) the frozen programs.
function Undo-Alarm {
  $list = Join-Path $Home2 'cut-adapters.txt'
  $names = @(); if (Test-Path -LiteralPath $list) { $names = @(Get-Content -LiteralPath $list | Where-Object { $_ } | Sort-Object -Unique) }
  $held = @(Still-Frozen)
  if (-not $names -and -not $held -and $Action -eq 'reconnect') { Say "  Guardian did not cut the network, so nothing to turn back on." }
  $left = @()
  foreach ($n in $names) {
    try { Enable-NetAdapter -Name $n -Confirm:$false; Fixed "network adapter '$n' switched back on" }
    catch {
      $there = $true; try { $there = [bool]@(Get-NetAdapter -IncludeHidden | Where-Object { $_.Name -eq $n }) } catch {}
      if ($there) { $left += $n; Warn "'$n' could not be switched back on: do it in Settings > Network & internet." } else { Say "  '$n' is not on this PC any more, so it was skipped" }
    }
  }
  if ($left) { Set-Content -LiteralPath $list -Value $left -Encoding UTF8 } elseif ($names) { Remove-Item -LiteralPath $list -Force -ErrorAction SilentlyContinue }
  if ($held) {   # asked first: if it was ransomware after all, letting it go on would scramble the rest
    Say "  Still frozen since the alarm:"
    foreach ($h in $held) { Say "    $($h.Name)  $($h.Path)" }
    $yes = ''; try { $yes = Read-Host "  Let it run again? Only say yes if you know this program and trust it. [y/N]" } catch {}
    if ($yes -match '^\s*y') {
      $tw = Join-Path $Home2 'tripwire.ps1'; Set-Content -LiteralPath $tw -Value $Tripwire -Encoding UTF8   # an older copy may not know how to un-freeze
      $back = @(& $tw -Resume); if ($back) { Fixed "running again: $($back -join ', ')" } else { Say "  It could not be started again. Restart the PC to close it." }
    } else { Say "  Left frozen. It closes when you restart the PC." }
  } else { Remove-Item -LiteralPath (Join-Path $Home2 'frozen.txt') -Force -ErrorAction SilentlyContinue }
}
function Lock-Folder {
  # Only SYSTEM and administrators may change what the SYSTEM task runs; everyone else can only read. Any program may make
  # folders in ProgramData, so one that is a link, or somebody else's from before Guardian was ever here, is not used.
  if (Test-Path -LiteralPath $Home2) {
    $it = Get-Item -LiteralPath $Home2 -Force; $own = ''
    try { $own = (Get-Acl -LiteralPath $Home2).GetOwner([Security.Principal.SecurityIdentifier]).Value } catch {}
    if ($it.Attributes -band [IO.FileAttributes]::ReparsePoint) { [IO.Directory]::Delete($Home2) }
    elseif ($own -notin 'S-1-5-18', 'S-1-5-32-544' -and -not (Get-ScheduledTask -TaskName $Task -ErrorAction SilentlyContinue)) { Rename-Item -LiteralPath $Home2 -NewName "RepairStickGuardian-not-ours-$(Get-Date -Format yyyyMMddHHmmss)" }
  }
  New-Item -ItemType Directory -Force -Path $Home2 | Out-Null
  Run 'icacls.exe' @($Home2, '/setowner', '*S-1-5-32-544', '/T', '/C', '/Q') | Out-Null
  Run 'icacls.exe' @($Home2, '/reset', '/T', '/C', '/Q') | Out-Null
  if ((Run 'icacls.exe' @($Home2, '/inheritance:r', '/grant:r', '*S-1-5-18:(OI)(CI)F', '*S-1-5-32-544:(OI)(CI)F', '*S-1-5-32-545:(OI)(CI)RX')) -ne 0) { throw 'the folder could not be locked' }
  $mem = Join-Path $Home2 'memory'   # a program's memory can hold passwords: administrators only
  if (Test-Path -LiteralPath $mem) { Run 'icacls.exe' @($mem, '/inheritance:r', '/grant:r', '*S-1-5-18:(OI)(CI)F', '*S-1-5-32-544:(OI)(CI)F') | Out-Null }
}
function Defender-On {
  try { $s = Get-MpComputerStatus -ErrorAction Stop; return [bool]$s.AntivirusEnabled } catch { return $false }
}

try {
# ---------------------------------------------------------------------------------------------------------
if ($Action -eq 'freeze-test') {
  Say "`n[guardian] Freeze-and-dump test (on a small program opened just for this)"
  $tw = Join-Path $env:TEMP "unbrick-tripwire-test-$PID.ps1"; Set-Content -LiteralPath $tw -Value $Tripwire -Encoding UTF8
  $np = Start-Process -FilePath 'ping.exe' -ArgumentList '-n', '120', '127.0.0.1' -PassThru -WindowStyle Hidden   # not Notepad: on Windows 11 that hands over to another process
  Start-Sleep -Seconds 2
  $saved = @(& $tw -TestPid $np.Id)
  $file = $saved | Where-Object { $_ -and (Test-Path -LiteralPath $_) } | Select-Object -First 1
  if ($file) {
    Fixed ("froze the test program, saved its memory ({0:N1} MB), then stopped it: the freeze-and-dump step works on this PC" -f ((Get-Item -LiteralPath $file).Length / 1MB))
    Remove-Item -LiteralPath $file -Force -ErrorAction SilentlyContinue   # only a test copy of that program's memory
  } else { Warn "the freeze-and-dump step did not work on this PC (see the lines above). The tripwire will still cut the network and stop the program." }
  if (Get-Process -Id $np.Id -ErrorAction SilentlyContinue) { try { Stop-Process -Id $np.Id -Force } catch {} }
  Remove-Item -LiteralPath $tw -Force -ErrorAction SilentlyContinue
  return
}

# ---------------------------------------------------------------------------------------------------------
if ($Action -eq 'reconnect') {
  Say "`n[guardian] Turning the network back on"
  Undo-Alarm
  if (Test-Path -LiteralPath (Join-Path $Home2 'tripwire.ps1')) {
    $b = Place-Baits
    Say-Blocked $b.Blocked
    if ($b.Count) { Remove-Item -LiteralPath (Join-Path $Home2 'tripped') -Force -ErrorAction SilentlyContinue; Fixed "tripwire watching again ($($b.Count) bait files)" }
    else { Warn "the ransomware tripwire is not watching: no bait files could be put in place." }
    Say "  Next: if this PC has not been cleaned yet, shut it down now, start it from the stick and run a repair. The ransomware may still be there."
  }
  return
}

# ---------------------------------------------------------------------------------------------------------
if ($Action -eq 'uninstall') {
  Say "`n[guardian] Removing Guardian"
  if (-not (Test-Path -LiteralPath $Home2) -and -not (Get-ScheduledTask -TaskName $Task -ErrorAction SilentlyContinue)) { Say "  Guardian is not on this PC, so there was nothing to remove."; return }
  foreach ($t in $Task, 'RepairStick Alert') { try { Unregister-ScheduledTask -TaskName $t -Confirm:$false -ErrorAction Stop } catch {} }
  if (Get-ScheduledTask -TaskName $Task -ErrorAction SilentlyContinue) { Warn "Windows would not remove the tripwire's schedule, so Guardian was left in place. Restart the PC and try again."; return }
  Undo-Alarm
  if (Defender-On) {
    $before = $null; $bj = Join-Path $Home2 'defender-before.json'
    if (Test-Path -LiteralPath $bj) { try { $before = Get-Content -LiteralPath $bj -Raw | ConvertFrom-Json } catch {} }
    $ok = $true
    if ($before) {
      foreach ($k in $MpKeys) { if ($before.$k -ne $null) { try { $h = @{ $k = $before.$k }; Set-MpPreference @h } catch { $ok = $false } } }
      $keep = @($before.AsrIds)
      $drop = @($ASR.Keys | Where-Object { $_ -notin $keep })
      if ($drop) { try { Remove-MpPreference -AttackSurfaceReductionRules_Ids $drop } catch { $ok = $false } }
      for ($i = 0; $i -lt $keep.Count; $i++) {   # rules that were already set go back to what they were (off, audit or block)
        if ($keep[$i] -in $ASR.Keys -and $before.AsrActs) { try { Add-MpPreference -AttackSurfaceReductionRules_Ids $keep[$i] -AttackSurfaceReductionRules_Actions @($before.AsrActs)[$i] } catch { $ok = $false } }
      }
    }
    if (-not $before) { Say "  No record of Defender's earlier settings was found, so they were left as they are. Check Windows Security if you want to change them." }
    elseif ($ok) { Say "  Defender settings put back as they were before Guardian"
      if ($before.WasOff) { Say "  Except one: real-time protection was off before Guardian, and it was left on, because it keeps this PC safe. The switch is in Windows Security > Virus & threat protection > Manage settings." } } else { Say "  Some Defender settings could not be put back (Tamper Protection may block it). Check Windows Security." }
  }
  # after Defender, because its ransomware shield stops files in Documents being deleted
  # bait files are Guardian's own (fixed name), never anyone's documents
  $stuck = @(); $baitList = Join-Path $Home2 'bait.txt'
  if (Test-Path -LiteralPath $baitList) {
    foreach ($line in @(Get-Content -LiteralPath $baitList)) {
      $path = ($line -split '\|', 2)[1]
      if (-not $path -or (Split-Path $path -Leaf) -notlike "$BaitName.*") { continue }
      for ($i = 0; $i -lt 4 -and (Test-Path -LiteralPath $path); $i++) { try { Remove-Item -LiteralPath $path -Force } catch { if ($i -lt 3) { Start-Sleep -Milliseconds 700 } } }   # the shield takes a moment to let go
      if (Test-Path -LiteralPath $path) { $stuck += $path }
    }
  }
  if ($stuck) { Say "  $($stuck.Count) hidden bait file(s) could not be deleted. They are harmless, and you can delete them yourself:"; $stuck | Select-Object -First 6 | ForEach-Object { Say "    $_" } }
  # keep any alarm log and saved memory: move them aside instead of deleting
  $evidence = @(Get-ChildItem -LiteralPath $Home2 -Force -ErrorAction SilentlyContinue | Where-Object { $_.Name -in 'alerts.log', 'memory' })
  if ($evidence) {
    $keepDir = Join-Path $env:ProgramData "Unbrick-Guardian-history-$(Get-Date -Format yyyyMMdd-HHmm)"
    try { New-Item -ItemType Directory -Force -Path $keepDir | Out-Null; $evidence | Move-Item -Destination $keepDir; Say "  alarm history kept in $keepDir" } catch {}
  }
  try { Remove-Item -LiteralPath $Home2 -Recurse -Force } catch { Say "  (the folder $Home2 could not be fully removed; it is harmless)" }
  Fixed "Guardian removed. Nothing of it runs on this PC any more."
  return
}

# ---------------------------------------------------------------------------------------------------------
# install
Say "`n[guardian] Ransomware tripwire"
Lock-Folder
$cut = @(Get-Content -LiteralPath (Join-Path $Home2 'cut-adapters.txt') -ErrorAction SilentlyContinue)
$alarm = $cut -and @(Get-NetAdapter -ErrorAction SilentlyContinue | Where-Object { $_.Name -in $cut -and "$($_.Status)" -eq 'Disabled' })   # still off since an alarm (not switched on by hand since)
$tripOn = $false
# Bait first: once the ransomware shield is on, it would block this script from writing into Documents.
$b = Place-Baits
Say-Blocked $b.Blocked
Set-Content -LiteralPath (Join-Path $Home2 'tripwire.ps1') -Value $Tripwire -Encoding UTF8
Remove-Item -LiteralPath (Join-Path $Home2 'tripped') -Force -ErrorAction SilentlyContinue
try {
  $act = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument "-NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$Home2\tripwire.ps1`""
  $trg = @((New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 1)), (New-ScheduledTaskTrigger -AtStartup))
  $set = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 30)
  $who = New-ScheduledTaskPrincipal -UserId 'SYSTEM' -LogonType ServiceAccount -RunLevel Highest
  Register-ScheduledTask -TaskName $Task -Action $act -Trigger $trg -Settings $set -Principal $who -Force | Out-Null
  if ($b.Count) {
    $tripOn = $true
    Fixed "tripwire on: $($b.Count) hidden bait files, checked every minute. If ransomware scrambles them, Guardian freezes the program most likely doing it, cuts the network and warns you."
  }
} catch { Warn "the tripwire could not be scheduled on this PC (Task Scheduler refused). The rest of Guardian still works." }

Say "`n[guardian] Turning up Microsoft Defender"
if (-not (Defender-On)) {
  Say "  Microsoft Defender is off on this PC (another antivirus is in charge), so its settings were left alone."
} else {
  $bj = Join-Path $Home2 'defender-before.json'
  $pref = $null; try { $pref = Get-MpPreference } catch {}
  $have = @{}; $ids = @($pref.AttackSurfaceReductionRules_Ids | Where-Object { $_ }); $acts = @($pref.AttackSurfaceReductionRules_Actions | Where-Object { $null -ne $_ } | ForEach-Object { [int]$_ })
  for ($i = 0; $i -lt $ids.Count; $i++) { $have["$($ids[$i])"] = $acts[$i] }
  if ($pref -and -not (Test-Path -LiteralPath $bj)) {
    try {
      $o = [ordered]@{}
      foreach ($k in $MpKeys) { $o[$k] = $pref.$k }
      $o['WasOff'] = [bool]($pref.DisableRealtimeMonitoring -or $pref.DisableBehaviorMonitoring -or $pref.DisableIOAVProtection)
      $o['AsrIds'] = $ids; $o['AsrActs'] = $acts
      (New-Object psobject -Property $o) | ConvertTo-Json | Set-Content -LiteralPath $bj -Encoding UTF8
    } catch {}
  }
  # only ever up: a rule or a cloud level that is already stricter stays as it is (rule actions: 1 block, 2 only note, 6 warn)
  $add = @($ASR.Keys | Where-Object { $have[$_] -ne 1 -and -not ($ASR[$_] -eq 2 -and $have[$_] -eq 6) })
  # name = how to switch it on, how to see that it really is on (Windows can take the order and still ignore it)
  $steps = [ordered]@{
    'ransomware shield' = { Set-MpPreference -EnableControlledFolderAccess Enabled }, { [int]$p.EnableControlledFolderAccess -eq 1 }
    'blocking of unwanted apps' = { Set-MpPreference -PUAProtection Enabled }, { [int]$p.PUAProtection -eq 1 }
    'stricter cloud checks' = { if ([int]$pref.CloudBlockLevel -lt 2) { Set-MpPreference -CloudBlockLevel High }; Set-MpPreference -CloudExtendedTimeout 50 -MAPSReporting Advanced -SubmitSamplesConsent SendSafeSamples }, { [int]$p.CloudBlockLevel -ge 2 -and [int]$p.MAPSReporting -eq 2 }
    'blocking of dangerous websites' = { Set-MpPreference -EnableNetworkProtection Enabled }, { [int]$p.EnableNetworkProtection -eq 1 }
    'real-time protection' = { Set-MpPreference -DisableRealtimeMonitoring $false -DisableBehaviorMonitoring $false -DisableIOAVProtection $false }, { -not $p.DisableRealtimeMonitoring }
    "$($ASR.Count) rules against common attacks" = { if ($add) { Add-MpPreference -AttackSurfaceReductionRules_Ids $add -AttackSurfaceReductionRules_Actions @($add | ForEach-Object { $ASR[$_] }) } }, { @($ASR.Keys | Where-Object { $_ -notin $p.AttackSurfaceReductionRules_Ids }).Count -eq 0 }
  }
  if (-not (Test-Path -LiteralPath $bj)) { Warn "Defender's current settings could not be saved, so they were not changed (there would be no way back)." }
  else {
    foreach ($k in $steps.Keys) { try { & $steps[$k][0] } catch {} }
    $off = @($steps.Keys)
    for ($i = 0; $off -and $i -lt 3; $i++) {
      if ($i) { Start-Sleep -Seconds 1 }
      $p = $null; try { $p = Get-MpPreference } catch {}
      if ($p) { $off = @($off | Where-Object { -not (& $steps[$_][1]) }) }
    }
    $on = @($steps.Keys | Where-Object { $_ -notin $off })
    if ($on) { Fixed ("Defender now has: " + ($on -join ', ')) }
    if ($off) { Say ("  could not switch on: " + ($off -join ', ') + " (this Windows edition, or a company or school that manages the PC, doesn't allow it)") }
    if ('ransomware shield' -in $on) { Say "  If a program you trust can't save files any more, allow it in Windows Security > Virus & threat protection > Ransomware protection." }
  }
  $tp = $false; try { $tp = [bool](Get-MpComputerStatus).IsTamperProtected } catch {}
  if (-not $tp) { Say "  One thing only you can do: switch on Tamper Protection in Windows Security > Virus & threat protection > Manage settings." }
}

Say "`n[guardian] Copying a few of your files to the stick, to help unlock files after an attack"
$vault = Join-Path $Stick "Vault\$env:COMPUTERNAME"
$sz = Join-Path $Stick 'Tools\Windows\7zr.exe'
$zip = Join-Path $vault 'originals.7z'
try { New-Item -ItemType Directory -Force -Path $vault | Out-Null } catch { $vault = $null }
if (-not $vault) { Say "  The stick can't be written to (full or read-only), so this was skipped." }
elseif (-not (Test-Path -LiteralPath $sz)) { Say "  7zr.exe is missing from the stick, so only copies of the bait files were kept. Settings > Check the stick > Update puts it back." }
elseif (Test-Path -LiteralPath $zip) { Say "  Copies from an earlier install are already there and were left as they are (newer ones could be damaged copies)." }
else {
  $me = if ($env:UNBRICK_HOME) { $env:UNBRICK_HOME } else { $env:USERPROFILE }
  $types = '.docx', '.xlsx', '.pdf', '.jpg', '.png', '.txt', '.pptx', '.zip'
  # one look through each folder, at most 3000 files, and nothing that is only online (reading it would download it)
  $some = @(foreach ($f in @(Person-Folders | Where-Object { $_.Who -eq $me })) {
    Get-ChildItem -LiteralPath $f.Dir -Recurse -File -ErrorAction SilentlyContinue |
      Where-Object { $_.Extension -in $types -and $_.Length -gt 0 -and $_.Length -lt 20MB -and $_.Name -notlike "$BaitName*" -and -not ([int]$_.Attributes -band 0x400000) } | Select-Object -First 3000
  })
  $picks = @($some | Group-Object Extension | ForEach-Object { $_.Group | Get-Random -Count 3 })
  if (-not $picks) { Say "  No documents or photos were found to copy. Copies of the bait files were kept." }
  else {
    $list = Join-Path $env:TEMP "unbrick-vault-$PID.txt"
    try {
      [IO.File]::WriteAllLines($list, [string[]]@($picks | ForEach-Object { $_.FullName }), (New-Object System.Text.UTF8Encoding $false))
      $sums = @($picks | ForEach-Object { try { "$((Get-FileHash -LiteralPath $_.FullName -Algorithm SHA256).Hash)  $($_.FullName)" } catch {} })   # one that is open in another program is only left out
      [IO.File]::WriteAllLines((Join-Path $vault 'originals.sha256'), [string[]]$sums, (New-Object System.Text.UTF8Encoding $false))
      $code = Run $sz @('a', '-t7z', $zip, "@$list", '-scsUTF-8', '-spf2', '-pRepairStickVault', '-mhe=on', '-y')
      if ($code -eq 0) { Fixed "$($picks.Count) of your files copied to the stick (Vault\$env:COMPUTERNAME, password RepairStickVault)" }
      elseif ($code -eq 1) { Fixed "most of $($picks.Count) of your files copied to the stick (Vault\$env:COMPUTERNAME, password RepairStickVault); the rest were open in another program" }
      else { Remove-Item -LiteralPath $zip -Force -ErrorAction SilentlyContinue; Say "  Your files could not be copied to the stick (is it full?). Free some space on it and install Guardian again." }   # half an archive would stop the next try
    } finally { Remove-Item -LiteralPath $list -Force -ErrorAction SilentlyContinue }
  }
}
Say ""
if ($alarm) { Warn "the internet is still off since an earlier alarm. Once this PC has been cleaned, open Windows - Start Here on the stick and choose 'Guardian: turn the network back on'." }
elseif ($tripOn) { Fixed "Guardian is on. Next: unplug the stick and keep it somewhere safe, because a stick left plugged in can be scrambled too." }
else { Warn "Guardian is only partly on: the ransomware tripwire is not running. Next: restart the PC and install Guardian again." }
} catch {
  try { Add-Content -LiteralPath $Report -Value "  (detail: $($_.Exception.Message))" -Encoding UTF8 } catch {}
  Warn "Guardian could not finish on this PC, so it stopped here. Restart the PC and try again."
  exit 1
}
