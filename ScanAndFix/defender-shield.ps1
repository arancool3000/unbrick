# Unbrick Defender shield (Windows, run as administrator). Stops malware switching Microsoft Defender off or hiding from it.
#   defender-shield.ps1 install     turn on Defender's attack-blocking rules, remember the current settings, and
#                                   start a watcher that undoes unauthorised changes within seconds
#   defender-shield.ps1 status      what's on, and whether Tamper Protection (Windows' own lock) is on
#   defender-shield.ps1 check       (used by the watcher) put back protection and remove exclusions added since install
#   defender-shield.ps1 uninstall   remove the watcher and put the attack-blocking rules back as they were
param([string]$Action = 'status')
$ErrorActionPreference = 'SilentlyContinue'
$ShieldDir = Join-Path $env:ProgramData 'UnbrickShield'; $Base = Join-Path $ShieldDir 'baseline.json'; $Log = Join-Path $ShieldDir 'shield.log'
function Say($t) { Write-Host "  $t" }
function Note($t) { New-Item -ItemType Directory -Force $ShieldDir | Out-Null; Add-Content $Log ((Get-Date -Format s) + " $t") }
# Microsoft's attack surface reduction rules (documented IDs). 1 = block.
$ASR = [ordered]@{
  '5beb7efe-fd9a-4556-801d-275e5ffc04cc' = 'scripts that hide what they do (obfuscated)'
  'd3e037e1-3eb8-44c8-a917-57927947596d' = 'scripts launching downloaded programs'
  '9e6c4e1f-7d60-472f-ba1a-a39ef669e4b2' = 'password theft from Windows memory (LSASS)'
  'c1db55ab-c21a-4637-bb3f-a12568109d35' = 'ransomware-like behaviour (advanced protection)'
  'e6db77e5-3df2-4cf1-b95a-636979351e5b' = 'hidden start-up through WMI'
  '56a863a9-875e-4185-98a7-b882c64b5ce5' = 'abuse of vulnerable signed drivers'
  'd4f940ab-401b-4efc-aadc-ad5f3c50688a' = 'Office apps starting other programs'
  'be9ba2d9-53ea-4cdc-84e5-9b1eeee46550' = 'dangerous email attachments'
}
function IsAdmin { ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator) }
function Status {
  $s = Get-MpComputerStatus; $p = Get-MpPreference
  if (-not $s -or -not $s.AntivirusEnabled) { Say 'Microsoft Defender is not running here. If another antivirus is in charge, that is normal. If not, turn Defender on: Windows Security > Virus & threat protection.'; return }
  Say ("Real-time protection: " + $(if ($s.RealTimeProtectionEnabled) { 'on' } else { 'OFF' }))
  Say ("Tamper Protection (stops anything changing Defender): " + $(if ($s.IsTamperProtected) { 'on' } else { 'OFF - turn it on: Windows Security > Virus & threat protection > Manage settings > Tamper Protection' }))
  $on = 0; for ($i = 0; $i -lt $p.AttackSurfaceReductionRules_Ids.Count; $i++) { if ($ASR.Contains($p.AttackSurfaceReductionRules_Ids[$i].ToLower()) -and $p.AttackSurfaceReductionRules_Actions[$i] -eq 1) { $on++ } }
  Say "Attack-blocking rules on: $on of $($ASR.Count)"
  $task = Get-ScheduledTask -TaskName 'Unbrick Defender shield' -ErrorAction SilentlyContinue
  Say ("Watcher (puts Defender's settings back if something changes them): " + $(if ($task) { 'on' } else { 'off' }))
  Say ('Result: ' + $(if (-not $s.RealTimeProtectionEnabled) { "Defender's real-time protection is off. Do this next: Windows Security > Virus & threat protection > Manage settings, and switch it on." }
    elseif (-not $s.IsTamperProtected) { 'Defender is on, but malware could switch it off. Do this next: turn on Tamper Protection (see above).' }
    elseif (-not $task -or $on -lt $ASR.Count) { "Defender is on. For extra blocking, press Fix. Undo puts everything back." } else { 'everything is on. There is nothing you need to do.' }))
}
function RuleAction($p, $id) {   # what a rule is set to now, or $null when it isn't set
  $ids = @($p.AttackSurfaceReductionRules_Ids | ForEach-Object { "$_".ToLower() }); $i = [array]::IndexOf($ids, $id)
  if ($i -ge 0) { [int]@($p.AttackSurfaceReductionRules_Actions)[$i] }
}
function Install {
  $p = Get-MpPreference; $s = Get-MpComputerStatus
  if (-not $p -or -not $s -or -not $s.AntivirusEnabled) { Say 'Microsoft Defender is not running here (another antivirus may be in charge), so nothing was changed.'; exit 1 }
  if (Test-Path 'HKLM:\SOFTWARE\Policies\Microsoft\Windows Defender\Windows Defender Exploit Guard\ASR\Rules') { Say 'Your organisation manages these Defender rules on this PC, so nothing was changed. Ask its IT people.'; exit 1 }
  New-Item -ItemType Directory -Force $ShieldDir | Out-Null
  icacls $ShieldDir /setowner '*S-1-5-32-544' /T /C 2>&1 | Out-Null   # IDs, not names: they work in every language
  icacls $ShieldDir /inheritance:r /grant:r '*S-1-5-18:(OI)(CI)F' '*S-1-5-32-544:(OI)(CI)F' 2>&1 | Out-Null
  $was = $null; if (Test-Path $Base) { $was = Get-Content $Base -Raw | ConvertFrom-Json }   # installed before: the first settings are the ones to go back to
  @{ ex = @(@($p.ExclusionPath) + @($p.ExclusionProcess) + @($p.ExclusionExtension) | Where-Object { $_ });
     asrIds = @(if ($was) { $was.asrIds } else { $p.AttackSurfaceReductionRules_Ids }); asrActs = @(if ($was) { $was.asrActs } else { $p.AttackSurfaceReductionRules_Actions });
     pua = $(if ($was) { $was.pua } else { [int]$p.PUAProtection }); net = $(if ($was) { $was.net } else { [int]$p.EnableNetworkProtection }) } | ConvertTo-Json | Set-Content $Base
  foreach ($id in $ASR.Keys) { Add-MpPreference -AttackSurfaceReductionRules_Ids $id -AttackSurfaceReductionRules_Actions Enabled }
  $now = Get-MpPreference; $on = 0
  foreach ($id in $ASR.Keys) { if ((RuleAction $now $id) -eq 1) { $on++; Say "blocking $($ASR[$id])" } else { Say "WARNING: Windows would not switch on blocking of $($ASR[$id])" } }
  Set-MpPreference -DisableRealtimeMonitoring $false -PUAProtection Enabled -EnableNetworkProtection Enabled
  $me = Join-Path $ShieldDir 'defender-shield.ps1'; Copy-Item $PSCommandPath $me -Force
  $act = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$me`" check"
  # runs when Defender logs a settings change (event 5007) or protection being switched off (5001), and every 10 minutes
  $cls = Get-CimClass -ClassName MSFT_TaskEventTrigger -Namespace Root/Microsoft/Windows/TaskScheduler
  $ev = New-CimInstance -CimClass $cls -ClientOnly; $ev.Enabled = $true
  $ev.Subscription = '<QueryList><Query Id="0" Path="Microsoft-Windows-Windows Defender/Operational"><Select Path="Microsoft-Windows-Windows Defender/Operational">*[System[(EventID=5007 or EventID=5001 or EventID=5010 or EventID=5012)]]</Select></Query></QueryList>'
  $rep = New-ScheduledTaskTrigger -Once -At (Get-Date) -RepetitionInterval (New-TimeSpan -Minutes 10)
  $set = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable   # laptops too
  Register-ScheduledTask -TaskName 'Unbrick Defender shield' -Action $act -Trigger @($ev, $rep) -Settings $set -User 'SYSTEM' -RunLevel Highest -Force | Out-Null
  if (-not $on -or -not (Get-ScheduledTask -TaskName 'Unbrick Defender shield')) { Say 'WARNING: the Defender shield could not be fully switched on (see above). Try again after a restart.'; Note 'install incomplete'; exit 1 }
  Say 'If you add a Defender exclusion yourself later, the watcher removes it. To keep one: switch the shield off, add it, then switch the shield on again.'
  Note 'installed'; Say "$(Get-Date -Format HH:mm:ss) FIXED Defender shield is on: $on of $($ASR.Count) attack-blocking rules on, and changes to Defender are undone within seconds."
  if (-not (Get-MpComputerStatus).IsTamperProtected) { Say 'WARNING: Tamper Protection is off. Turn it on: Windows Security > Virus & threat protection > Manage settings > Tamper Protection.' }
}
function Check {
  $b = Get-Content $Base -Raw | ConvertFrom-Json; $p = Get-MpPreference; $s = Get-MpComputerStatus
  if (-not $b -or -not $p) { Note 'could not read the saved settings: nothing changed'; return }   # without them every exclusion would look new
  if ($s -and $s.AntivirusEnabled -and -not $s.RealTimeProtectionEnabled) { Set-MpPreference -DisableRealtimeMonitoring $false; Note 'real-time protection was switched off: switched back on' }
  foreach ($e in @($p.ExclusionPath)) { if ($e -and $b.ex -notcontains $e) { Remove-MpPreference -ExclusionPath $e; Note "removed new exclusion: $e" } }
  foreach ($e in @($p.ExclusionProcess)) { if ($e -and $b.ex -notcontains $e) { Remove-MpPreference -ExclusionProcess $e; Note "removed new exclusion: $e" } }
  foreach ($e in @($p.ExclusionExtension)) { if ($e -and $b.ex -notcontains $e) { Remove-MpPreference -ExclusionExtension $e; Note "removed new exclusion: $e" } }
  for ($i = 0; $i -lt $p.AttackSurfaceReductionRules_Ids.Count; $i++) {
    $id = $p.AttackSurfaceReductionRules_Ids[$i].ToLower()
    if ($ASR.Contains($id) -and $p.AttackSurfaceReductionRules_Actions[$i] -ne 1) { Add-MpPreference -AttackSurfaceReductionRules_Ids $id -AttackSurfaceReductionRules_Actions Enabled; Note "attack-blocking rule $id was weakened: put back" } }
}
function Uninstall {
  Unregister-ScheduledTask -TaskName 'Unbrick Defender shield' -Confirm:$false
  if (Get-ScheduledTask -TaskName 'Unbrick Defender shield') { Say 'WARNING: Windows would not remove the watcher, so the shield is still on.'; exit 1 }
  $b = $null; if (Test-Path $Base) { $b = Get-Content $Base -Raw | ConvertFrom-Json }
  if (-not $b) { Remove-Item $ShieldDir -Recurse -Force; Say 'The watcher is off. No saved settings were found, so Defender was left as it is.'; return }
  $old = @{ AttackSurfaceReductionRules_Ids = @($b.asrIds); AttackSurfaceReductionRules_Actions = @($b.asrActs) }; $bad = 0
  foreach ($id in $ASR.Keys) { $a = RuleAction $old $id
    if ($null -eq $a) { Remove-MpPreference -AttackSurfaceReductionRules_Ids $id } else { Add-MpPreference -AttackSurfaceReductionRules_Ids $id -AttackSurfaceReductionRules_Actions $a } }
  if ($null -ne $b.pua) { Set-MpPreference -PUAProtection $b.pua }
  if ($null -ne $b.net) { Set-MpPreference -EnableNetworkProtection $b.net }
  $now = Get-MpPreference; foreach ($id in $ASR.Keys) { if ([int](RuleAction $now $id) -ne [int](RuleAction $old $id)) { $bad++ } }
  if ($bad) { Say "WARNING: the watcher is off, but Windows would not put $bad Defender rule(s) back. Check Windows Security."; Note 'uninstall incomplete'; exit 1 }
  Remove-Item $ShieldDir -Recurse -Force   # its copy, its log and the saved settings: the next install remembers the settings of that day
  if (Test-Path $ShieldDir) { Remove-Item $Base -Force; Say "The folder $ShieldDir could not be removed. It does nothing by itself, and you can delete it." }
  Say "$(Get-Date -Format HH:mm:ss) FIXED Defender shield is off; Defender's rules are back as they were."
}
if ($Action -ne 'status' -and -not (IsAdmin)) { Say 'The Defender shield needs administrator rights. Open Unbrick as administrator.'; exit 1 }
try { switch ($Action) { 'install' { Install } 'check' { Check } 'uninstall' { Uninstall } default { Status } } }
catch { Say 'The Defender shield hit something unexpected; nothing more was changed.'; Note $_.Exception.Message; exit 1 }
