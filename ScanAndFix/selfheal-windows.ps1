# Unbrick self-repair for Windows: Windows checks and repairs its own system files by itself, so damage is fixed
# before it turns into crashes. Uses only Windows' own tools: SFC (System File Checker) and DISM (repairs the store
# SFC repairs from).
#   selfheal-windows.ps1 install     run a check every day when the PC is idle, and after any crash or sudden shutdown
#   selfheal-windows.ps1 run         check now; repair only if something is damaged (what the schedule runs)
#   selfheal-windows.ps1 status      last result
#   selfheal-windows.ps1 uninstall   stop the schedule
param([string]$Action = 'status')
$ErrorActionPreference = 'SilentlyContinue'
$Dir = Join-Path $env:ProgramData 'UnbrickSelfHeal'; $Log = Join-Path $Dir 'selfheal.log'; $Task = 'Unbrick self-repair'
function Say($t) { Write-Host "  $t" }
function Note($t) { New-Item -ItemType Directory -Force $Dir | Out-Null; Add-Content $Log ((Get-Date -Format s) + " $t") }
function IsAdmin { ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator) }

function RunCheck {
  Say 'Checking Windows system files (look-only, 5 to 15 minutes)...'
  $v = & sfc.exe /verifyonly 2>&1 | Out-String
  $v = $v -replace "`0", ''
  if ($v -match 'did not find any integrity violations') { Say 'All system files are intact.'; Note 'ok'; return 0 }
  if ($v -notmatch 'found integrity violations') {   # busy, waiting for a restart, or not in English: no proof of damage, so no repair
    Say "Windows gave no clear answer about its system files (it may be waiting for a restart, or isn't in English). Nothing was changed."; Note 'no clear answer'; return 1 }
  Say 'Damaged system files found. Repairing them (20 to 40 minutes)...'
  Note 'damage found: repairing'
  & DISM.exe /Online /Cleanup-Image /RestoreHealth | Out-Null
  $r = & sfc.exe /scannow 2>&1 | Out-String; $r = $r -replace "`0", ''
  if ($r -match 'successfully repaired|did not find any integrity violations') {
    Say "$(Get-Date -Format HH:mm:ss) FIXED Windows repaired its damaged system files (details: C:\Windows\Logs\CBS\CBS.log)."; Note 'repaired'; return 0 }
  Say 'WARNING: some system files could not be repaired from here. Restart the PC and run Repair in Unbrick.'
  Note 'NOT fully repaired'; return 1
}

function Install {
  if ([Globalization.CultureInfo]::InstalledUICulture.TwoLetterISOLanguageName -ne 'en') {   # SFC only answers in Windows' own language
    Say "WARNING: self-repair can only read the answers of an English Windows for now, so it was not switched on here. Run Repair now and then instead."; exit 1 }
  New-Item -ItemType Directory -Force $Dir | Out-Null
  # what runs as SYSTEM may only be changed by SYSTEM and administrators (IDs, not names: they work in every language)
  icacls $Dir /setowner '*S-1-5-32-544' /T /C 2>&1 | Out-Null
  icacls $Dir /inheritance:r /grant:r '*S-1-5-18:(OI)(CI)F' '*S-1-5-32-544:(OI)(CI)F' '*S-1-5-32-545:(OI)(CI)RX' 2>&1 | Out-Null
  $me = Join-Path $Dir 'selfheal-windows.ps1'; Copy-Item $PSCommandPath $me -Force
  $act = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$me`" run"
  $daily = New-ScheduledTaskTrigger -Daily -At 3am
  # also after a crash or sudden power loss: Kernel-Power 41, BugCheck 1001
  $cls = Get-CimClass -ClassName MSFT_TaskEventTrigger -Namespace Root/Microsoft/Windows/TaskScheduler
  $ev = New-CimInstance -CimClass $cls -ClientOnly; $ev.Enabled = $true; $ev.Delay = 'PT10M'
  $ev.Subscription = '<QueryList><Query Id="0" Path="System"><Select Path="System">*[System[(EventID=41 or EventID=1001)]]</Select></Query></QueryList>'
  $set = New-ScheduledTaskSettingsSet -RunOnlyIfIdle -IdleDuration (New-TimeSpan -Minutes 10) -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Hours 3)
  Register-ScheduledTask -TaskName $Task -Action $act -Trigger @($daily, $ev) -Settings $set -User 'SYSTEM' -RunLevel Highest -Force | Out-Null
  if (-not (Get-ScheduledTask -TaskName $Task) -or -not (Test-Path -LiteralPath $me)) { Say 'WARNING: Windows would not let self-repair be scheduled, so it is not on.'; Note 'install failed'; exit 1 }
  Note 'installed'; Say "$(Get-Date -Format HH:mm:ss) FIXED Self-repair is on: Windows checks its system files daily when idle, and after any crash."
}

if ($Action -ne 'status' -and -not (IsAdmin)) { Say 'Self-repair needs administrator rights. Open Unbrick as administrator.'; exit 1 }
try {
  switch ($Action) {
    'install'   { Install }
    'run'       { exit (RunCheck) }
    'uninstall' { Unregister-ScheduledTask -TaskName $Task -Confirm:$false; if (Get-ScheduledTask -TaskName $Task) { Say 'WARNING: Windows would not remove the self-repair schedule.'; exit 1 }
                  Remove-Item $Dir -Recurse -Force; if (Test-Path $Dir) { Say "The folder $Dir could not be removed. It does nothing by itself, and you can delete it." }      # its copy and its log
                  Say "$(Get-Date -Format HH:mm:ss) FIXED Self-repair schedule removed." }
    default     { $t = Get-ScheduledTask -TaskName $Task; Say ("Self-repair: " + $(if ($t) { 'on' } else { 'off' }))
                  if (Test-Path $Log) { Say ('Last result: ' + (Get-Content $Log -Tail 1)) } }
  }
} catch { Say 'Self-repair hit something unexpected; nothing more was changed.'; Note $_.Exception.Message; exit 1 }
