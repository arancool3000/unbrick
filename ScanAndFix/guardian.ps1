# Guardian for Windows: protection that STAYS on the computer after the stick is removed. Run as admin.
#   install   : harden Microsoft Defender, add a ransomware tripwire, and fill the stick's Vault
#   uninstall : remove the tripwire and put Defender's optional settings back
# It doesn't replace Defender: it switches on the strongest protections Defender ships with (mostly
# off by default) and adds a tripwire that cuts the network the moment files start being encrypted.
param([ValidateSet('install','uninstall')][string]$Action = 'install', [string]$Report = "$env:TEMP\guardian.txt")
$Stick = Split-Path -Parent $PSScriptRoot
$Home2 = "$env:ProgramData\RepairStickGuardian"
function Say($t) { Write-Host $t; Add-Content -Path $Report -Value $t }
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

if ($Action -eq 'uninstall') {
  Unregister-ScheduledTask -TaskName 'RepairStick Tripwire' -Confirm:$false -ErrorAction SilentlyContinue
  Remove-MpPreference -AttackSurfaceReductionRules_Ids @($ASR.Keys) -ErrorAction SilentlyContinue
  Set-MpPreference -EnableControlledFolderAccess Disabled -PUAProtection Disabled
  Remove-Item $Home2 -Recurse -Force -ErrorAction SilentlyContinue
  Say "Guardian removed."; return
}

Say "`n[guardian] Hardening Microsoft Defender"
Set-MpPreference -EnableControlledFolderAccess Enabled          # ransomware shield for Documents, Desktop, Pictures...
Set-MpPreference -PUAProtection Enabled                          # adware, fake cleaners, bundled junk
Set-MpPreference -CloudBlockLevel High -CloudExtendedTimeout 50 -MAPSReporting Advanced -SubmitSamplesConsent SendSafeSamples
Set-MpPreference -EnableNetworkProtection Enabled                # blocks scam/malware sites in every browser
Set-MpPreference -DisableRealtimeMonitoring $false -DisableBehaviorMonitoring $false -DisableIOAVProtection $false
Add-MpPreference -AttackSurfaceReductionRules_Ids @($ASR.Keys) -AttackSurfaceReductionRules_Actions @($ASR.Values)
Say "  ransomware shield, unwanted-app blocking, high cloud blocking, network protection and $($ASR.Count) attack rules ON"
Say "  Tamper Protection can only be turned on by you: Windows Security > Virus & threat protection > Manage settings."

Say "`n[guardian] Ransomware tripwire"
New-Item -ItemType Directory -Force $Home2 | Out-Null
$bait = @("$env:USERPROFILE\Documents\!0000-do-not-touch.docx", "$env:USERPROFILE\Desktop\!0000-do-not-touch.xlsx", "$env:USERPROFILE\Pictures\!0000-do-not-touch.jpg")
foreach ($b in $bait) { if (-not (Test-Path $b)) { [IO.File]::WriteAllBytes($b, [byte[]](1..4096 | ForEach-Object { Get-Random -Max 256 })); (Get-Item $b).Attributes = 'Hidden' } }
$bait | ForEach-Object { (Get-FileHash $_).Hash + '|' + $_ } | Set-Content "$Home2\bait.txt"
@'
# Runs every minute. Ransomware encrypts everything it finds, including these bait files, which nothing else touches.
$changed = Get-Content "$env:ProgramData\RepairStickGuardian\bait.txt" | Where-Object {
  $h, $p = $_ -split '\|', 2; -not (Test-Path $p) -or (Get-FileHash $p).Hash -ne $h }
if ($changed) {
  Get-NetAdapter | Where-Object Status -eq 'Up' | Disable-NetAdapter -Confirm:$false     # stop it spreading or phoning home
  Start-MpScan -ScanType QuickScan
  Add-Content "$env:ProgramData\RepairStickGuardian\alerts.log" "$(Get-Date)  bait files changed: $changed"
  msg * "RANSOMWARE WARNING: files are being encrypted. The network has been cut. Shut down the PC now and boot the repair stick."
}
'@ | Set-Content "$Home2\tripwire.ps1"
$act = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$Home2\tripwire.ps1`""
$trg = New-ScheduledTaskTrigger -Once -At (Get-Date) -RepetitionInterval (New-TimeSpan -Minutes 1)
Register-ScheduledTask -TaskName 'RepairStick Tripwire' -Action $act -Trigger $trg -User 'SYSTEM' -RunLevel Highest -Force | Out-Null
Say "  3 hidden bait files placed; checked every minute. If they change: network cut, scan started, warning shown."

Say "`n[guardian] Vault: reference copies for decrypting later"
$vault = Join-Path $Stick "Vault\$env:COMPUTERNAME"; New-Item -ItemType Directory -Force $vault | Out-Null
$types = '*.docx','*.xlsx','*.pdf','*.jpg','*.png','*.txt','*.pptx','*.zip'
$picks = foreach ($t in $types) { Get-ChildItem "$env:USERPROFILE\Documents","$env:USERPROFILE\Desktop","$env:USERPROFILE\Pictures" -Filter $t -Recurse -File -ErrorAction SilentlyContinue | Where-Object Length -lt 20MB | Get-Random -Count 3 }
$list = "$env:TEMP\vault-list.txt"; $picks.FullName | Set-Content $list
$picks | ForEach-Object { "$((Get-FileHash $_.FullName).Hash)  $($_.FullName)" } | Set-Content "$vault\originals.sha256"
$sz = Join-Path $Stick 'Tools\Windows\7zr.exe'
& $sz a -t7z "$vault\originals.7z" "@$list" -pRepairStickVault -mhe=on | Out-Null
Say "  $($picks.Count) sample files copied to the stick (Vault\$env:COMPUTERNAME, password RepairStickVault)."
Say "  If ransomware strikes, analyze-ransomware.py compares them with their encrypted versions to look for a way to decrypt."
Say "  Keep the stick UNPLUGGED when not in use. A plugged-in stick can be encrypted too; a password doesn't stop that."
