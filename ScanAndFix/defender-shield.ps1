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
function IsAdmin { ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole('Administrators') }
function Status {
  $s = Get-MpComputerStatus; $p = Get-MpPreference
  if (-not $s) { Say 'Microsoft Defender is not running here (another antivirus may be in charge).'; return }
  Say ("Real-time protection: " + $(if ($s.RealTimeProtectionEnabled) { 'on' } else { 'OFF' }))
  Say ("Tamper Protection (stops anything changing Defender): " + $(if ($s.IsTamperProtected) { 'on' } else { 'OFF - turn it on: Windows Security > Virus & threat protection > Manage settings > Tamper Protection' }))
  $on = 0; for ($i = 0; $i -lt $p.AttackSurfaceReductionRules_Ids.Count; $i++) { if ($ASR.Contains($p.AttackSurfaceReductionRules_Ids[$i].ToLower()) -and $p.AttackSurfaceReductionRules_Actions[$i] -eq 1) { $on++ } }
  Say "Attack-blocking rules on: $on of $($ASR.Count)"
  Say ("Watcher: " + $(if (Get-ScheduledTask -TaskName 'Unbrick Defender shield' -ErrorAction SilentlyContinue) { 'on' } else { 'off' }))
}
function Install {
  $p = Get-MpPreference
  New-Item -ItemType Directory -Force $ShieldDir | Out-Null
  icacls $ShieldDir /inheritance:r /grant:r 'SYSTEM:(OI)(CI)F' 'Administrators:(OI)(CI)F' | Out-Null
  @{ ex = @(@($p.ExclusionPath) + @($p.ExclusionProcess) + @($p.ExclusionExtension) | Where-Object { $_ });
     asrIds = @($p.AttackSurfaceReductionRules_Ids); asrActs = @($p.AttackSurfaceReductionRules_Actions) } | ConvertTo-Json | Set-Content $Base
  foreach ($id in $ASR.Keys) { Add-MpPreference -AttackSurfaceReductionRules_Ids $id -AttackSurfaceReductionRules_Actions Enabled; Say "blocking $($ASR[$id])" }
  Set-MpPreference -DisableRealtimeMonitoring $false -PUAProtection Enabled -EnableNetworkProtection Enabled
  $me = Join-Path $ShieldDir 'defender-shield.ps1'; Copy-Item $PSCommandPath $me -Force
  $act = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$me`" check"
  # runs when Defender logs a settings change (event 5007) or protection being switched off (5001), and every 10 minutes
  $cls = Get-CimClass -ClassName MSFT_TaskEventTrigger -Namespace Root/Microsoft/Windows/TaskScheduler
  $ev = New-CimInstance -CimClass $cls -ClientOnly; $ev.Enabled = $true
  $ev.Subscription = '<QueryList><Query Id="0" Path="Microsoft-Windows-Windows Defender/Operational"><Select Path="Microsoft-Windows-Windows Defender/Operational">*[System[(EventID=5007 or EventID=5001 or EventID=5010 or EventID=5012)]]</Select></Query></QueryList>'
  $rep = New-ScheduledTaskTrigger -Once -At (Get-Date) -RepetitionInterval (New-TimeSpan -Minutes 10)
  Register-ScheduledTask -TaskName 'Unbrick Defender shield' -Action $act -Trigger @($ev, $rep) -User 'SYSTEM' -RunLevel Highest -Force | Out-Null
  Note 'installed'; Say "$(Get-Date -Format HH:mm:ss) FIXED Defender shield is on: attack-blocking rules on, and changes to Defender are undone within seconds."
  if (-not (Get-MpComputerStatus).IsTamperProtected) { Say 'WARNING: Tamper Protection is off. Turn it on: Windows Security > Virus & threat protection > Manage settings > Tamper Protection.' }
}
function Check {
  $b = Get-Content $Base -Raw | ConvertFrom-Json; $p = Get-MpPreference; $s = Get-MpComputerStatus
  if ($s -and -not $s.RealTimeProtectionEnabled) { Set-MpPreference -DisableRealtimeMonitoring $false; Note 'real-time protection was switched off: switched back on' }
  foreach ($e in @($p.ExclusionPath)) { if ($e -and $b.ex -notcontains $e) { Remove-MpPreference -ExclusionPath $e; Note "removed new exclusion: $e" } }
  foreach ($e in @($p.ExclusionProcess)) { if ($e -and $b.ex -notcontains $e) { Remove-MpPreference -ExclusionProcess $e; Note "removed new exclusion: $e" } }
  foreach ($e in @($p.ExclusionExtension)) { if ($e -and $b.ex -notcontains $e) { Remove-MpPreference -ExclusionExtension $e; Note "removed new exclusion: $e" } }
  for ($i = 0; $i -lt $p.AttackSurfaceReductionRules_Ids.Count; $i++) {
    $id = $p.AttackSurfaceReductionRules_Ids[$i].ToLower()
    if ($ASR.Contains($id) -and $p.AttackSurfaceReductionRules_Actions[$i] -ne 1) { Add-MpPreference -AttackSurfaceReductionRules_Ids $id -AttackSurfaceReductionRules_Actions Enabled; Note "attack-blocking rule $id was weakened: put back" } }
}
function Uninstall {
  Unregister-ScheduledTask -TaskName 'Unbrick Defender shield' -Confirm:$false
  if (Test-Path $Base) { $b = Get-Content $Base -Raw | ConvertFrom-Json
    foreach ($id in $ASR.Keys) { $i = [array]::IndexOf(@($b.asrIds), $id); $a = if ($i -ge 0) { [int]$b.asrActs[$i] } else { 0 }
      Add-MpPreference -AttackSurfaceReductionRules_Ids $id -AttackSurfaceReductionRules_Actions $a } }
  Note 'uninstalled'; Say "$(Get-Date -Format HH:mm:ss) FIXED Defender shield is off; Defender's rules are back as they were."
}
if ($Action -ne 'status' -and -not (IsAdmin)) { Say 'The Defender shield needs administrator rights. Open Unbrick as administrator.'; exit 1 }
try { switch ($Action) { 'install' { Install } 'check' { Check } 'uninstall' { Uninstall } default { Status } } }
catch { Say 'The Defender shield hit something unexpected; nothing more was changed.'; Note $_.Exception.Message; exit 1 }
