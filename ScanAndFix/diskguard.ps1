<#
  Disk guard for Windows: is the drive healthy enough for a heavy repair (DISM, sfc, chkdsk)?
    powershell -ExecutionPolicy Bypass -File diskguard.ps1 gate "System file repair (sfc)"
    powershell -ExecutionPolicy Bypass -File diskguard.ps1 auto
  Uses diskguard.py with the stick's own Python when it is there (full check, Emergency grab, image).
  Without Python it still checks the system disk (Windows' own health status and error counters, and the
  System log's bad-block errors) and pauses the repair if the disk is failing.
  Exit 0 = go ahead, 1 = worn (go ahead), 3 = paused: the disk is failing,
  4 = 'check' couldn't tell. Plain words only, never raw errors.
  Windows PowerShell 5.1.
#>
param([string]$Action = 'gate', [string]$What = 'this repair')
$ErrorActionPreference = 'SilentlyContinue'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$stick = Split-Path -Parent $here
$py = Join-Path $stick 'Tools\Windows\python\python.exe'
if (-not (Test-Path $py)) { $c = Get-Command python.exe -ErrorAction SilentlyContinue; if ($c) { $py = $c.Source } else { $py = $null } }
# Windows ships a fake python.exe that only opens the Store: make sure it really runs before relying on it
if ($py) { & $py -c "import sys; sys.exit(0 if sys.version_info[0] == 3 else 1)" 2>$null | Out-Null; if ($LASTEXITCODE -ne 0) { $py = $null } }
if ($py) {
  $args2 = @((Join-Path $here 'diskguard.py'), $Action)
  if ($Action -eq 'gate') { $args2 += $What }
  & $py @args2
  exit $LASTEXITCODE
}

# ---- no Python: a smaller check of the system disk
function Say($t) { Write-Output $t }
if ($Action -notin 'gate', 'check', 'auto') {
  Say "  Nothing was done: this part of Unbrick needs the stick's own Python, which is missing. Copy your files to another drive by hand, or update the stick."
  exit 1
}
$n = $null
try { $n = (Get-Partition -DriveLetter ($env:SystemDrive.Substring(0,1)) | Select-Object -First 1).DiskNumber } catch {}
if ($null -eq $n) { Say "  Drive health couldn't be checked. Going ahead with $What."; if ($Action -eq 'check') { exit 4 }; exit 0 }
$bad = @(); $worn = @()
$pd = Get-PhysicalDisk | Where-Object { "$($_.DeviceId)" -eq "$n" } | Select-Object -First 1
if ($pd) {
  if ("$($pd.HealthStatus)" -eq 'Unhealthy' -or "$($pd.OperationalStatus)" -match 'Predictive Failure') { $bad += "Windows rates the disk as failing" }
  elseif ("$($pd.HealthStatus)" -eq 'Warning') { $worn += "Windows rates the disk's health as 'Warning'" }
  $r = $pd | Get-StorageReliabilityCounter
  if ($r) {
    $unc = [int64]$r.ReadErrorsUncorrected + [int64]$r.WriteErrorsUncorrected
    if ($unc -gt 0) { $bad += "the disk has $unc errors it couldn't correct" }
    if ($r.Wear -gt 90) { $worn += "the SSD has used $($r.Wear)% of its rated life" }
  }
}
$since = (Get-Date).AddDays(-7)
$ev = @(Get-WinEvent -FilterHashtable @{LogName='System'; ProviderName='disk'; Id=7; StartTime=$since} -MaxEvents 500 |
        Where-Object { $_.Message -match "Harddisk$n\\" })
if ($ev.Count -gt 0) { $bad += "the System log shows $($ev.Count) bad-block errors from this disk in the last week" }
$known = $pd -and "$($pd.HealthStatus)" -in 'Healthy', 'Warning', 'Unhealthy'
$state = if ($bad.Count) { 'failing' } elseif ($worn.Count) { 'worn' } elseif ($known) { 'healthy' } else { "couldn't tell (it doesn't report its health)" }
if ($Action -ne 'gate') {
  Say "  disk $n (the system disk): $state"
  foreach ($x in $bad + $worn) { Say "   - $x" }
}
if ($state -eq 'failing') {
  if ($Action -ne 'gate') {
    Say ("{0} ALERT This computer's main drive is failing. Copy your files to another drive now, then replace it. Don't repair it first: a repair writes a lot and could finish it off." -f (Get-Date -Format 'HH:mm:ss'))
    exit 3
  }
  $msg = "{0} WARNING PAUSED {1}: the system disk is failing ({2}). This repair writes a lot and could finish it off. " -f (Get-Date -Format 'HH:mm:ss'), $What, ($bad -join '; ')
  Say ($msg + "Copy your files to another drive first, then replace the disk.")
  exit 3
}
if ($state -eq 'worn') { Say ("  This computer's main drive is wearing out ($($worn -join '; ')). " + $(if ($Action -eq 'gate') { 'Going ahead; back' } else { 'Back' }) + " up your files soon."); exit 1 }
if ($Action -eq 'check' -and $state -ne 'healthy') { exit 4 }
exit 0
