# Unbrick hardware workarounds for Windows (PowerShell 5.1). Same commands as hwfix.sh:
#   hwfix.ps1 [scan] | display | display-fix tdr | ram | ram-fence 0xADDR ... | disk | battery | power-check
#             | heat [SECONDS] | clock | undo [RUN] | runs
# scan changes nothing (MODE=auto also applies the safe, undoable fixes). Every change is backed up first and
# logged; 'undo' puts it back. Output is plain English, never raw errors.
$ErrorActionPreference = 'Stop'
# messages go to the screen (Write-Host), so functions return only their real answers (Ask returns a clean true/false)
$Mode  = if ($env:MODE) { $env:MODE.ToLower() } else { 'ask' }
$Cmd   = if ($args.Count -gt 0) { [string]$args[0] } else { 'scan' }
$Rest  = @(); if ($args.Count -gt 1) { $Rest = @($args[1..($args.Count - 1)]) }
$Stick = if ($env:UNBRICK_STICK) { $env:UNBRICK_STICK } else { Split-Path -Parent (Split-Path -Parent (Split-Path -Parent $PSScriptRoot)) }
$script:Run = $null; $script:QBase = $null

function Say($t)   { Write-Host $t }
$script:Hits = @(); $script:Seen = 0
function Found($t) { $script:Hits += $t; Write-Host "FOUND: $t" }
function Fixed($t) { Write-Host ("{0} FIXED {1}" -f (Get-Date -Format 'HH:mm:ss'), $t) }
function Warn($t)  { Write-Host ("{0} WARNING {1}" -f (Get-Date -Format 'HH:mm:ss'), $t) }
function Note($t)  { Write-Host "  $t" }
function Tip($t)   { Write-Host "  TIP: $t" }
function Hint($t)  { if ($Cmd -ne 'scan' -or $script:Hits.Count -gt $script:Seen) { Tip $t } }      # in the full check: only where something was found
function Step($t)  { $script:Seen = $script:Hits.Count; Write-Host ""; Write-Host "[hardware] $t" }
function Closing {   # one last line: what was found and the best next step
  $n = $script:Hits.Count; Say ""
  if ($n -eq 0) { Say $(if (IsAdmin) { "Result: nothing wrong found with the hardware Unbrick can check." } else { "Result: nothing wrong seen, but this isn't an all-clear: some checks need administrator rights." }) }
  elseif ($n -eq 1) { Say "Result: 1 thing found. $($script:Hits[0])." }
  else { Say "Result: $n things found. Start with this one: $($script:Hits[0])." } }
function Ask($q, [bool]$autoOk) {
  if ($Mode -eq 'scan') { Note "$q -> skipped (scan only)"; return $false }
  if ($Mode -eq 'auto') { if ($autoOk) { Note "$q -> yes (automatic, can be undone)"; return $true }; Note "$q -> skipped (a person has to say yes to this one)"; return $false }
  try { return ((Read-Host "  $q [y/N]") -match '^[yY]') } catch { return $false } }
function IsAdmin { try { ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator) } catch { $false } }
function Events($log, $ids, $days, $provider) {
  try {
    $f = @{ LogName = $log; StartTime = (Get-Date).AddDays(-$days) }
    if ($ids) { $f.Id = $ids }
    if ($provider) { $f.ProviderName = $provider }
    return @(Get-WinEvent -FilterHashtable $f -MaxEvents 2000 -ErrorAction Stop)
  } catch { return @() } }

# ------------------------------------------------------------------ undo log
function QBase {
  if ($script:QBase) { return $script:QBase }
  foreach ($d in @((Join-Path $Stick 'Quarantine\gadgets-hw'), (Join-Path $env:USERPROFILE 'Unbrick\Quarantine\gadgets-hw'))) {
    try { New-Item -ItemType Directory -Force -Path $d | Out-Null; $t = Join-Path $d '.w'; Set-Content -Path $t -Value 'ok'; Remove-Item $t; $script:QBase = $d; return $d } catch {} }
  return $null }
function Session {
  if ($script:Run) { return $true }
  $b = QBase; if (-not $b) { Warn "there's nowhere to keep a backup, so nothing will be changed"; return $false }
  $script:Run = (Get-Date -Format 'yyyy-MM-dd_HHmmss') + "-$PID"
  New-Item -ItemType Directory -Force -Path (Join-Path $b $script:Run) | Out-Null
  Say "UNDO: everything this run changes can be put back with:  ScanAndFix\fixers\gadgets\gadgets.bat hw undo $($script:Run)"; return $true }
function LogUndo($obj) { Add-Content -Path (Join-Path (Join-Path (QBase) $script:Run) 'undo.jsonl') -Value ($obj | ConvertTo-Json -Compress) }

function Do-Undo($r) {
  $b = QBase; if (-not $b) { Say "  Nothing to undo."; return }
  if (-not $r) { $r = Get-ChildItem $b -Directory | Where-Object { (Test-Path (Join-Path $_.FullName 'undo.jsonl')) -and -not (Test-Path (Join-Path $_.FullName 'undone')) } | Sort-Object Name | Select-Object -Last 1 -ExpandProperty Name }
  $f = if ($r) { Join-Path (Join-Path $b $r) 'undo.jsonl' } else { $null }
  if (-not $f -or -not (Test-Path $f)) { Say "  Nothing to undo."; return }
  if (-not (IsAdmin)) { Warn "putting these settings back needs administrator rights, so nothing was changed yet; run Unbrick as administrator"; return }
  $lines = @(Get-Content $f); [array]::Reverse($lines); $bad = 0
  foreach ($l in $lines) {
    try {
      $a = $l | ConvertFrom-Json
      switch ($a.t) {
        'reg' { if ($null -eq $a.old) { Remove-ItemProperty -Path $a.path -Name $a.name -ErrorAction SilentlyContinue } else { Set-ItemProperty -Path $a.path -Name $a.name -Value ([int]$a.old) -Type DWord }; Note "put back a graphics setting" }
        'bcd' { if ($a.old) { & bcdedit /set '{badmemory}' badmemorylist $a.old.Split(' ') | Out-Null; if ($LASTEXITCODE -ne 0) { throw 'bcdedit' } } else { & bcdedit /deletevalue '{badmemory}' badmemorylist | Out-Null; if ((& bcdedit /enum '{badmemory}' | Out-String) -match 'badmemorylist') { throw 'bcdedit' } }; Note "put back the bad-memory list" }
      }
    } catch { $bad++ } }
  if ($bad -eq 0) { New-Item -ItemType File -Force -Path (Join-Path (Join-Path $b $r) 'undone') | Out-Null; Fixed "every change from run $r was put back" }
  else { Warn "$bad change(s) could not be put back (run as administrator)" } }

# ------------------------------------------------------------------ display
function Display-Check {
  Step "Screen going black or flickering"
  $tdr = @(Events 'System' 4101 30 $null).Count
  $wer = 0
  foreach ($d in @("$env:ProgramData\Microsoft\Windows\WER\ReportArchive", "$env:ProgramData\Microsoft\Windows\WER\ReportQueue")) {
    try { $wer += @(Get-ChildItem $d -Directory -ErrorAction Stop | Where-Object { $_.Name -match 'LiveKernelEvent|Kernel_(141|117|1a1|1a8)_' -and $_.LastWriteTime -gt (Get-Date).AddDays(-30) }).Count } catch {} }
  $dumps = 0; try { $dumps = @(Get-ChildItem "$env:SystemRoot\LiveKernelReports\WATCHDOG" -Filter *.dmp -ErrorAction Stop | Where-Object { $_.LastWriteTime -gt (Get-Date).AddDays(-30) }).Count } catch {}
  Note "last 30 days: graphics driver stopped and recovered $tdr time(s); graphics hang reports $wer; watchdog dumps $dumps"
  $gpus = @(); try { $gpus = @(Get-CimInstance Win32_VideoController -ErrorAction Stop) } catch {}
  foreach ($g in $gpus) { $dd = ''; try { $dd = ([datetime]$g.DriverDate).ToString('yyyy-MM-dd') } catch {}; Note ("graphics: {0}, driver {1} {2}" -f $g.Name, $g.DriverVersion, $dd) }
  $older = 0
  try { $pn = (& pnputil /enum-drivers 2>$null | Out-String); $older = ([regex]::Matches($pn, '(?im)^\s*Class Name:\s*Display')).Count - $gpus.Count } catch {}
  if ($tdr -gt 0 -or $wer -gt 0) {
    Found "the graphics driver stopped responding $([math]::Max($tdr, $wer)) time(s) (screen goes black for a moment or stays black)"
    if ($older -gt 0) { Tip "An earlier graphics driver is still on this PC: Device Manager > Display adapters > (your graphics) > Properties > Driver > Roll Back Driver." }
    Tip "Or install the newest driver from the graphics maker (Intel, AMD or NVIDIA) or the laptop maker's support page."
    $cur = $null; try { $cur = (Get-ItemProperty 'HKLM:\SYSTEM\CurrentControlSet\Control\GraphicsDrivers' -Name TdrDelay -ErrorAction Stop).TdrDelay } catch {}
    if ($null -eq $cur -or $cur -lt 8) {
      if (Ask "Give the graphics driver 8 seconds instead of 2 before Windows resets it (Microsoft's TdrDelay setting)? (undo puts it back)" $true) { Display-Fix 'tdr' } }
  } else { Note "no graphics driver crashes recorded" }
  Tip "Laptops with two graphics chips: Settings > System > Display > Graphics lets you put a crashing program on the other chip."
  Tip "External screen: try another cable or port, and a lower refresh rate." }

function Display-Fix($what) {
  if ($what -ne 'tdr') { Say "  Use: display-fix tdr"; return }
  if (-not (IsAdmin)) { Warn "changing this needs administrator rights"; return }
  if (-not (Session)) { return }
  $p = 'HKLM:\SYSTEM\CurrentControlSet\Control\GraphicsDrivers'
  $old = $null; try { $old = (Get-ItemProperty $p -Name TdrDelay -ErrorAction Stop).TdrDelay } catch {}
  try { & reg export 'HKLM\SYSTEM\CurrentControlSet\Control\GraphicsDrivers' (Join-Path (Join-Path (QBase) $script:Run) 'GraphicsDrivers.reg') /y 2>$null | Out-Null } catch {}
  LogUndo @{ t = 'reg'; path = $p; name = 'TdrDelay'; old = $old }
  try {
    Set-ItemProperty -Path $p -Name TdrDelay -Value 8 -Type DWord
    if ((Get-ItemProperty $p -Name TdrDelay).TdrDelay -eq 8) { Fixed "the graphics driver now gets 8 seconds before a reset (takes effect after a restart)" }
  } catch { Warn "the setting could not be changed" } }

# ------------------------------------------------------------------ memory
function Ram-Check {
  Step "Memory (RAM)"
  $md = @(Events 'System' @(1101, 1102, 1201, 1202) 365 'Microsoft-Windows-MemoryDiagnostics-Results')
  if ($md.Count -gt 0) {
    $last = $md | Sort-Object TimeCreated -Descending | Select-Object -First 1
    if ($last.Id -in 1102, 1202) { Found "Windows Memory Diagnostic found errors on $($last.TimeCreated.ToString('yyyy-MM-dd')): a memory module is failing" }
    else { Note "last Windows Memory Diagnostic ($($last.TimeCreated.ToString('yyyy-MM-dd'))): no errors" } }
  # 17 is left out: a corrected PCIe hiccup, which healthy PCs log by the hundred
  $whea = @(Events 'System' @(18, 19, 20, 47) 30 'Microsoft-Windows-WHEA-Logger').Count
  Note "hardware error reports (WHEA) in the last 30 days: $whea"
  if ($whea -gt 0) { Found "the processor reported $whea hardware error(s): often memory, sometimes the CPU, overheating or unstable overclock/XMP settings" }
  $bl = ''; try { $bl = (& bcdedit /enum '{badmemory}' 2>$null | Out-String) } catch {}
  if ($bl -match 'badmemorylist') { Note "bad memory is already fenced off (bcdedit badmemorylist)" }
  Hint "Test: run 'Windows Memory Diagnostic' (mdsched) or boot this stick and choose MemTest86+ (2 passes)."
  Hint "MemTest86+ shows the failing addresses; gadgets hw ram-fence 0x<address> ... tells Windows to avoid them until the memory is replaced." }

function Ram-Fence($addrs) {
  if (-not $addrs -or $addrs.Count -eq 0) { Say "  Use: ram-fence 0xADDRESS [0xADDRESS ...]"; return }
  if (-not (IsAdmin)) { Warn "this needs administrator rights"; return }
  $pfns = @()
  foreach ($a in $addrs) {
    $s = ([string]$a).ToLower() -replace '^badram=', '' -replace ',.*$', ''
    if ($s -notmatch '^0x[0-9a-f]{1,16}$') { Warn "'$a' is not a memory address (use 0x... as MemTest86+ shows it)"; return }
    $v = [Convert]::ToUInt64($s.Substring(2), 16)
    $first = [math]::Floor($v / 1MB) * 256          # fence the 1 MB around it: 256 pages of 4 KB
    for ($i = 0; $i -lt 256; $i++) { $pfns += ('0x{0:x}' -f ([uint64]$first + $i)) } }
  $old = ''; try { $m = [regex]::Match((& bcdedit /enum '{badmemory}' 2>$null | Out-String), '(?ms)badmemorylist\s+(.+?)(\r?\n\S|\z)'); if ($m.Success) { $old = ($m.Groups[1].Value -replace '\s+', ' ').Trim() } } catch {}
  # areas fenced off by an earlier run stay fenced: the new list is the old one plus the new pages
  $oldp = @(); if ($old) { $oldp = @($old.Split(' ') | Where-Object { $_ } | ForEach-Object { '0x{0:x}' -f [Convert]::ToUInt64(($_ -replace '^0x', ''), 16) }) }
  $all = @(@($oldp) + @($pfns) | Select-Object -Unique)
  $new = @($pfns | Where-Object { $oldp -notcontains $_ })
  if ($new.Count -eq 0) { Note "those memory areas are already fenced off"; return }
  # bcdedit takes the list on its command line (32 KB at most): about 12 areas of 1 MB
  if ($all.Count -gt 3072) { Warn "too many bad areas: the memory module needs replacing, fencing won't be reliable"; return }
  if (-not (Ask "Tell Windows to avoid $([math]::Ceiling($new.Count / 256)) more bad memory area(s) of 1 MB from the next start? (undo puts it back)" $true)) { return }
  if (-not (Session)) { return }
  try { & bcdedit /export (Join-Path (Join-Path (QBase) $script:Run) 'bcd-backup') | Out-Null } catch {}
  LogUndo @{ t = 'bcd'; old = $old }
  & bcdedit /set '{badmemory}' badmemorylist $all | Out-Null
  if ($LASTEXITCODE -eq 0 -and (& bcdedit /enum '{badmemory}' 2>$null | Out-String) -match 'badmemorylist') { Fixed "Windows will avoid the bad memory from the next restart" } else { Warn "Windows did not accept the bad-memory list" } }

# ------------------------------------------------------------------ disks
function Disk-Check {
  Step "Disks"
  try {
    foreach ($d in @(Get-PhysicalDisk -ErrorAction Stop)) {
      $rc = $null; try { $rc = $d | Get-StorageReliabilityCounter -ErrorAction Stop } catch {}
      $extra = ''; if ($rc) { if ($rc.Wear) { $extra += ", wear $($rc.Wear)%" }; if ($rc.ReadErrorsUncorrected) { $extra += ", $($rc.ReadErrorsUncorrected) unreadable" }; if ($rc.Temperature) { $extra += ", $($rc.Temperature) C" } }
      Note ("{0}: {1}{2}" -f $d.FriendlyName, $d.HealthStatus, $extra)
      if ($d.HealthStatus -ne 'Healthy' -or ($rc -and ($rc.ReadErrorsUncorrected -gt 0 -or $rc.Wear -ge 90))) {
        Found "$($d.FriendlyName) is failing: copy it before repairing anything (boot this stick > Rescuezilla or SystemRescue, then: gadgets hw clone)" } }
  } catch { Note "disk health isn't available on this Windows" }
  $ev = @(Events 'System' @(7, 51, 153) 30 $null | Where-Object { $_.ProviderName -match 'disk|Ntfs|stor' })
  $bad = @($ev | Where-Object { $_.Id -eq 7 }).Count; $slow = $ev.Count - $bad
  if ($bad -gt 0) { Found "Windows logged $bad damaged spot(s) on a disk in the last 30 days: copy the disk first, then repair the copy" }
  # 51 and 153 are retries: pulling out a USB stick makes a few, so only a pile of them counts
  elseif ($slow -ge 10) { Found "Windows had to ask a disk again $slow times in the last 30 days: copy your files off, then check the disk's cable" }
  else { Note "no disk errors to worry about in the event log" }
  Hint "A failing disk gets worse with every read: copy first (boot this stick > SystemRescue > gadgets hw clone), repair the copy, never the original." }

# ------------------------------------------------------------------ battery and power
function Battery-Info {
  $o = @{ pct = $null; ac = $null; health = $null; cyc = $null }
  try { $b = Get-CimInstance Win32_Battery -ErrorAction Stop | Select-Object -First 1
    if ($b) { $o.pct = $b.EstimatedChargeRemaining; $o.ac = ($b.BatteryStatus -in 2, 6, 7, 8, 9) } } catch {}
  try { $des = (Get-CimInstance -Namespace root\wmi -ClassName BatteryStaticData -ErrorAction Stop | Select-Object -First 1).DesignedCapacity
        $full = (Get-CimInstance -Namespace root\wmi -ClassName BatteryFullChargedCapacity -ErrorAction Stop | Select-Object -First 1).FullChargedCapacity
        if ($des -gt 0) { $o.health = [math]::Round($full * 100 / $des) } } catch {}
  try { $o.cyc = (Get-CimInstance -Namespace root\wmi -ClassName BatteryCycleCount -ErrorAction Stop | Select-Object -First 1).CycleCount } catch {}
  return $o }

function Power-Check([bool]$quiet) {
  $b = Battery-Info
  if ($null -eq $b.pct) { if (-not $quiet) { Note "no battery: this PC runs from mains power" }; return $true }
  if (-not $quiet) { Say ("POWER: battery {0}%, {1}" -f $b.pct, $(if ($b.ac) { 'charger connected' } else { 'on battery' })) }
  if ($b.ac) { return $true }
  if ($b.pct -ge 50 -and ($null -eq $b.health -or $b.health -ge 60)) { return $true }
  if (-not $quiet) { Warn "plug in the charger before a long repair: a worn or low battery can switch the PC off halfway" }
  return $false }

function Battery-Check {
  Step "Battery"
  $b = Battery-Info
  if ($null -eq $b.pct) { Note "no battery (desktop PC)"; return }
  Note ("charge {0}%, {1}; holds {2}% of its original capacity{3}" -f $b.pct, $(if ($b.ac) { 'charger connected' } else { 'on battery' }), $(if ($b.health) { $b.health } else { '?' }), $(if ($b.cyc) { " after $($b.cyc) charge cycles" } else { '' }))
  if ($b.health -and $b.health -lt 80) { Found "the battery is worn ($($b.health)% of original): keep long repairs on the charger and plan a replacement" }
  if (-not $b.ac) { Warn "on battery now: connect the charger before long repairs" }
  Hint "Many laptops can stop charging at 80% to slow wear: look for 'battery care', 'conservation mode' or 'battery health charging' in the maker's app (Lenovo Vantage, MyASUS, Dell Power Manager, HP) or the BIOS."
  Hint "A swollen battery (case or touchpad pushed up) is dangerous: stop using the laptop on battery and have it replaced." }

# ------------------------------------------------------------------ heat
function Heat($secs) {
  $n = 20; if ($secs -match '^\d+$') { $n = [math]::Min([int]$secs, 600) }
  Step "Temperatures for $n seconds"
  $csv = $null; try { New-Item -ItemType Directory -Force -Path (Join-Path $Stick 'Reports') | Out-Null; $csv = Join-Path $Stick ("Reports\heat-{0}.csv" -f (Get-Date -Format 'yyyy-MM-dd_HHmmss')); Set-Content $csv 'time,sensor,celsius' } catch { $csv = $null }
  $max = 0
  for ($i = 0; $i -lt $n; $i++) {
    if ($i -gt 0) { Start-Sleep -Seconds 1 }
    try { foreach ($z in @(Get-CimInstance -Namespace root\wmi -ClassName MSAcpi_ThermalZoneTemperature -ErrorAction Stop)) {
        $c = [math]::Round($z.CurrentTemperature / 10 - 273.15); if ($c -gt $max -and $c -lt 150) { $max = $c }
        if ($csv) { Add-Content $csv ("{0},{1},{2}" -f (Get-Date -Format 'HH:mm:ss'), ($z.InstanceName -replace '[^A-Za-z0-9_]', ''), $c) } } } catch {}
    if ($max -eq 0) { break } }      # no sensor answers here: waiting won't change that
  if ($csv -and $max -eq 0) { Remove-Item $csv -ErrorAction SilentlyContinue }
  if ($max -gt 0) { Note "hottest reading: $max C" } else { Note "this PC doesn't report temperatures to Windows tools (the maker's app or the BIOS shows them)" }
  if ($max -ge 90) { Found "the PC reaches $max C: it is overheating" } elseif ($max -ge 80) { Warn "the PC runs hot ($max C)" }
  # one entry per processor core, and healthy laptops write a few on battery: it counts when it happens on most days
  $thr = @(Events 'System' 37 7 'Microsoft-Windows-Kernel-Processor-Power' | ForEach-Object { $_.TimeCreated.Date } | Select-Object -Unique).Count
  if ($thr -ge 4) { Found "the PC slowed its processor down on $thr of the last 7 days: usually heat or a charger that is too weak" }
  elseif ($thr -gt 0) { Note "the PC slowed its processor down on $thr of the last 7 days (normal now and then on battery)" }
  Note "busiest programs (processor time since they started):"
  try { Get-Process | Sort-Object CPU -Descending | Select-Object -First 5 | ForEach-Object { Note ("  {0}" -f $_.ProcessName) } } catch {}
  if ($max -ge 80 -or $thr -ge 4) {
    Tip "Close or update a program that stays near 100% in Task Manager. Clean the vents and fan (compressed air, PC off); keep laptops off soft surfaces."
    Tip "Older PCs: dried thermal paste after 5+ years; a repair shop can replace it." } }

# ------------------------------------------------------------------ clock (CMOS battery)
function Clock-Check {
  Step "Clock (CMOS battery)"
  if ((Get-Date).Year -lt 2024) { Found "the clock says $((Get-Date).Year): it was reset. Websites and updates fail with a wrong date" }
  $back = 0
  foreach ($e in @(Events 'System' 1 90 'Microsoft-Windows-Kernel-General')) {
    try { $x = [xml]$e.ToXml(); $nt = [datetime]($x.Event.EventData.Data | Where-Object { $_.Name -eq 'NewTime' }).'#text'; $ot = [datetime]($x.Event.EventData.Data | Where-Object { $_.Name -eq 'OldTime' }).'#text'
      if (($nt - $ot).TotalDays -gt 1) { $back++ } } catch {} }
  if ($back -gt 0) { Found "the clock was more than a day behind $back time(s) in 90 days and had to be corrected: the CMOS battery is probably flat" } else { Note "no clock resets found" }
  Hint "A flat CMOS battery (a coin cell, often CR2032) makes the PC forget the date and BIOS settings at every power cut. It is cheap to replace; until then keep the PC plugged in and let Windows set the time from the internet." }

# ------------------------------------------------------------------ main
try {
  switch ($Cmd) {
    'scan'        { Display-Check; Ram-Check; Disk-Check; Battery-Check; Heat 5; Clock-Check; Closing }
    'display'     { Display-Check; Closing }
    'display-fix' { Display-Fix ($Rest | Select-Object -First 1) }
    'ram'         { Ram-Check; Closing }
    'ram-fence'   { Ram-Fence $Rest }
    'disk'        { Disk-Check; Closing }
    'clone'       { Say "  Copying a failing disk is done from the stick's rescue system: restart, boot the stick, choose SystemRescue, then run: gadgets hw clone /dev/<disk> <file on another disk>" }
    'battery'     { Battery-Check; Closing }
    'power-check' { if (Power-Check $false) { exit 0 } else { exit 1 } }
    'heat'        { Heat ($Rest | Select-Object -First 1); Closing }
    'clock'       { Clock-Check; Closing }
    'undo'        { Do-Undo ($Rest | Select-Object -First 1) }
    'runs'        { $b = QBase; if ($b) { Get-ChildItem $b -Directory | Select-Object -Last 20 | ForEach-Object { Note $_.Name } } }
    default       { Say "  Unknown: $Cmd. Use: scan, display, display-fix tdr, ram, ram-fence, disk, battery, power-check, heat, clock, undo" }
  }
} catch {
  Say "  Something unexpected went wrong in the hardware check, so it stopped. Anything already changed can be put back with: gadgets hw undo"
}
exit 0
