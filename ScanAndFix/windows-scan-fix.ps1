# Scan & Fix for Windows. Run from "Windows - Scan and Fix.bat".
# Safe fixes run automatically; anything risky asks first. Viruses are quarantined, never auto-deleted.
param([ValidateSet('auto','scan','ask')][string]$Mode = 'ask')
$ErrorActionPreference = 'Continue'
$env:MODE = $Mode
$Stick  = Split-Path -Parent $PSScriptRoot
$Stamp  = Get-Date -Format 'yyyy-MM-dd_HHmm'
$Report = Join-Path $Stick "Reports\$env:COMPUTERNAME-$Stamp.txt"
$QDir   = Join-Path $Stick "Quarantine\$env:COMPUTERNAME-$Stamp"
function Say($t) { Write-Host $t; Add-Content -Path $Report -Value $t }
function Ask($q) {
  if ($Mode -eq 'auto') { Say "$q -> yes (automatic)"; return $true }
  if ($Mode -eq 'scan') { Say "$q -> skipped (scan only)"; return $false }
  (Read-Host "$q [y/N]") -match '^[yY]' }

Say "=== Scan & Fix: $env:COMPUTERNAME, $(Get-Date) ==="

Say "`n[1/7] Disk health"
Get-PhysicalDisk | ForEach-Object { Say ("  {0}: {1} ({2})" -f $_.FriendlyName, $_.HealthStatus, $_.OperationalStatus) }
$vol = Get-Volume -DriveLetter $env:SystemDrive[0]
Say ("  System drive {0}: {1:N1} GB free of {2:N1} GB" -f $env:SystemDrive, ($vol.SizeRemaining/1GB), ($vol.Size/1GB))

Say "`n[2/7] File system check (read-only scan)"
$c = chkdsk $env:SystemDrive /scan 2>&1 | Out-String
if ($c -match 'found no problems') { Say "  OK" } else {
  Say "  Problems found:"; Say $c
  if (Ask "Schedule a full repair at next restart?") { cmd /c "echo Y| chkdsk $env:SystemDrive /f /r" | Out-Null; Say "  Repair scheduled for next restart" } }

if ($Mode -eq 'scan') { Say "`n(scan only: skipping DISM and SFC repairs)" } else {
Say "`n[3/7] Windows system image (DISM)"
DISM /Online /Cleanup-Image /RestoreHealth 2>&1 | Select-Object -Last 3 | ForEach-Object { Say "  $_" }

Say "`n[4/7] Windows system files (SFC)"
sfc /scannow 2>&1 | Select-String -Pattern 'did not find|successfully repaired|unable to fix' | ForEach-Object { Say "  $_" }
}

Say "`n[5/7] Recent blue screens (BSOD)"
$bsod = Get-WinEvent -FilterHashtable @{LogName='System'; Id=1001,41} -MaxEvents 10 -ErrorAction SilentlyContinue
if ($bsod) { $bsod | ForEach-Object { Say ("  {0}  {1}" -f $_.TimeCreated, ($_.Message -split "`n")[0]) }
  $dumps = Get-ChildItem "$env:SystemRoot\Minidump" -ErrorAction SilentlyContinue
  if ($dumps) { Say "  Crash dumps in C:\Windows\Minidump. Open them with Tools\Windows\BlueScreenView for the driver at fault." } }
else { Say "  None in the log" }

Say "`n[6/7] Startup programs and broken services"
Get-CimInstance Win32_StartupCommand | ForEach-Object { Say ("  startup: {0} -> {1}" -f $_.Name, $_.Command) }
Get-Service | Where-Object { $_.StartType -eq 'Automatic' -and $_.Status -ne 'Running' } |
  ForEach-Object { Say "  stopped automatic service: $($_.Name)"; try { Start-Service $_.Name -ErrorAction Stop; Say "    restarted" } catch { Say "    could not restart" } }

Say "`n[extra] Battery and network"
powercfg /batteryreport /output "$Stick\Reports\$env:COMPUTERNAME-$Stamp-battery.html" 2>$null | Out-Null
if (Test-Path "$Stick\Reports\$env:COMPUTERNAME-$Stamp-battery.html") { Say "  battery report saved to Reports" }
try {
  $design = (Get-CimInstance -Namespace root\wmi -ClassName BatteryStaticData -ErrorAction Stop | Select-Object -First 1).DesignedCapacity
  $full   = (Get-CimInstance -Namespace root\wmi -ClassName BatteryFullChargedCapacity -ErrorAction Stop | Select-Object -First 1).FullChargedCapacity
  $cyc    = (Get-CimInstance -Namespace root\wmi -ClassName BatteryCycleCount -ErrorAction SilentlyContinue | Select-Object -First 1).CycleCount
  if ($design -gt 0) { $h = [math]::Round(100 * $full / $design)
    Say "  battery: $h% of its original capacity$(if($cyc){", $cyc charge cycles"})"
    if ($h -lt 80 -or $cyc -gt 1000) { Say "  WARNING: the battery is worn. This laptop may shut down suddenly away from the charger. Plan a battery replacement." } }
} catch { Say "  no battery (desktop PC)" }
if (-not (Test-Connection 1.1.1.1 -Count 1 -Quiet -ErrorAction SilentlyContinue)) {
  Say "  no internet connection"
  if (Ask "  Reset the network settings (Winsock, DNS cache, IP)?") { netsh winsock reset | Out-Null; ipconfig /flushdns | Out-Null; ipconfig /release | Out-Null; ipconfig /renew | Out-Null; Say "  network reset (restart to finish)" } }
else { Say "  internet OK" }

& (Join-Path $PSScriptRoot 'notification-spam.ps1') -Mode $Mode -Report $Report
& (Join-Path $PSScriptRoot 'ransomware.ps1') -Mode $Mode -Report $Report

Say "`n[7/7] Virus scan (ClamAV + Microsoft Defender)"
$clam = Join-Path $Stick 'Tools\Windows\clamav'
$db   = Join-Path $Stick 'Tools\clamav-db'
if (Test-Path "$clam\clamscan.exe") {
  New-Item -ItemType Directory -Force -Path $QDir | Out-Null
  $hits = & "$clam\clamscan.exe" --database="$db" -r -i --no-summary "$env:SystemDrive\Users" "$env:SystemDrive\ProgramData" "$env:SystemRoot\Temp" 2>$null
  foreach ($h in $hits) {
    if ($h -match '^(.*): (.*) FOUND$') { $f = $Matches[1]; $sig = $Matches[2]
      Say "  FOUND: $sig in $f"
      & (Join-Path $PSScriptRoot 'quarantine.ps1') -File $f -Signature $sig -QDir $QDir -Report $Report } }
  if (-not $hits) { Say "  ClamAV: nothing found" }
} else { Say "  ClamAV not on the stick" }
try { Start-MpScan -ScanType QuickScan; Get-MpThreatDetection | ForEach-Object { Say "  Defender: $($_.ThreatID) $($_.Resources)" } } catch { Say "  Defender not available" }

Say "`nDone. Report saved to $Report"
