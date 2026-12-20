# Logic tests for ScanAndFix/encryption.ps1 with mocked BitLocker state (no real drives touched).
# Runs in Windows PowerShell 5.1 or PowerShell 7 (pwsh, also on a Mac):  pwsh -NoProfile -File tests/test_encryption.ps1
$ErrorActionPreference = 'Stop'
$script:fails = 0; $script:passes = 0
function Check([bool]$ok, [string]$what) { if ($ok) { $script:passes++ } else { $script:fails++; Write-Output "FAIL: $what" } }

$Mode = 'auto'; $Notes = 'callers own variable'
. (Join-Path $PSScriptRoot '..\ScanAndFix\encryption.ps1')
Check ($Mode -eq 'auto' -and $Notes -eq 'callers own variable') 'dot-sourcing leaves the caller''s variables alone'

# ---------- manage-bde parsing (English output, as Windows prints it) ----------
$osOn = @'
BitLocker Drive Encryption: Configuration Tool version 10.0.22621
Copyright (C) 2013 Microsoft Corporation. All rights reserved.

Volume C: [Windows]
[OS Volume]

    Size:                 475.69 GB
    BitLocker Version:    2.0
    Conversion Status:    Used Space Only Encrypted
    Percentage Encrypted: 100.0%
    Encryption Method:    XTS-AES 128
    Protection Status:    Protection On
    Lock Status:          Unlocked
    Identification Field: Unknown
    Key Protectors:
        TPM
        Numerical Password
'@ -split "`r?`n"
$p = ConvertFrom-UbManageBde $osOn
Check ($p.Encrypted -and $p.OsVolume -and $p.Protection -eq 'on' -and $p.Locked -eq $false -and $p.HasRecovery -and $p.HasTpm) 'manage-bde: OS volume, protection on'

$dataLocked = @'
Volume D: []
[Data Volume]

    Size:                 Unknown GB
    BitLocker Version:    2.0
    Conversion Status:    Unknown
    Percentage Encrypted: Unknown%
    Encryption Method:    XTS-AES 128
    Protection Status:    Unknown
    Lock Status:          Locked
    Identification Field: Unknown
    Automatic Unlock:     Disabled
    Key Protectors:
        Numerical Password
        Password
'@ -split "`r?`n"
$p = ConvertFrom-UbManageBde $dataLocked
Check ($p.Locked -and $p.Encrypted -and -not $p.OsVolume -and $p.Protection -eq 'unknown' -and -not $p.HasTpm) 'manage-bde: locked data volume'

$plain = @'
Volume E: [USB]
[Data Volume]

    Size:                 28.65 GB
    BitLocker Version:    None
    Conversion Status:    Fully Decrypted
    Percentage Encrypted: 0.0%
    Encryption Method:    None
    Protection Status:    Protection Off
    Lock Status:          Unlocked
    Identification Field: None
    Automatic Unlock:     Disabled
    Key Protectors:       None Found
'@ -split "`r?`n"
$p = ConvertFrom-UbManageBde $plain
Check (-not $p.Encrypted -and $p.Protection -eq 'off' -and $p.HasRecovery -eq $false) 'manage-bde: not encrypted'

# ---------- volume names: only a drive letter or a volume path reach WMI; anything else is "couldn't check" ----------
Check ((Get-UbVolumeFilter 'c') -eq "DriveLetter='c:'" -and (Get-UbVolumeFilter 'D:\') -eq "DriveLetter='D:'") 'filter: drive letters'
Check ((Get-UbVolumeFilter '\\?\Volume{0a1b2c3d-1111-2222-3333-444455556666}\') -eq "DeviceID='\\\\?\\Volume{0a1b2c3d-1111-2222-3333-444455556666}\\'") 'filter: volume path, escaped for WQL'
Check (-not (Get-UbVolumeFilter "C:' OR DriveLetter LIKE '%") -and -not (Get-UbVolumeFilter 'D:\Mount\Data') -and -not (Get-UbVolumeFilter '')) 'filter: anything else (incl. a WQL injection) gives no filter'
$st = Get-UbBitLockerState 'D:\Mount\Data'
Check ($st.Error -eq 'not-a-volume' -and $st.Source -eq 'none') 'a folder path is "couldn''t check", not "not encrypted"'
$g = Invoke-EncryptionGate -Volume 'D:\Mount\Data' -RepairKind boot -Mode auto -Quiet
Check ($g.Verdict -eq 'skip') 'boot repair on a volume that can''t be looked up: skip'
Check ((Suspend-UbBitLocker "C:' OR '1'='1") -eq $false) 'pausing BitLocker never runs with a bad volume name'

# ---------- WMI answers only half (access denied part-way, or no conversion status): never "not encrypted" ----------
$savedRoot = $env:SystemRoot; $env:SystemRoot = Join-Path ([IO.Path]::GetTempPath()) "ub-nowin-$PID"
function Get-CimInstance { [pscustomobject]@{ VolumeType = 0; ProtectionStatus = 1 } }
function Invoke-CimMethod { throw 'Access denied' }
$st = Get-UbBitLockerState 'C:'
Check ($st.Source -eq 'none' -and -not $st.Found) 'WMI fails part-way and manage-bde is missing: "couldn''t check"'
Check ((Invoke-EncryptionGate -Volume 'C:' -RepairKind boot -Mode auto -Quiet).Verdict -eq 'skip') 'that same case before a boot repair: skip, not proceed'
function Invoke-CimMethod { param($InputObject, $MethodName, $Arguments)
  switch ($MethodName) { 'GetLockStatus' { [pscustomobject]@{ LockStatus = 0 } } 'GetConversionStatus' { $null }
                         'GetKeyProtectors' { if ($Arguments.KeyProtectorType -eq 1) { [pscustomobject]@{ VolumeKeyProtectorID = '{TPM}' } } } } }
$st = Get-UbBitLockerState 'C:'
Check ($st.Encrypted -and $st.HasTpm -and $st.Protection -eq 'on') 'no conversion status, but protection on + TPM protector: encrypted'
Remove-Item Function:\Get-CimInstance, Function:\Invoke-CimMethod; $env:SystemRoot = $savedRoot

$suspended = $osOn -replace 'Protection On', 'Protection Off'
Check ((ConvertFrom-UbManageBde $suspended).Protection -eq 'off') 'manage-bde: suspended'

# ---------- recovery key shape ----------
$good = (1234, 5678, 9012, 3456, 7890, 1111, 2222, 3333 | ForEach-Object { '{0:D6}' -f ($_ * 11) }) -join '-'
Check ((Test-UbBitLockerKeyShape ($good -replace '-', ' ')).Key -eq $good) 'key shape: spaces become dashes'
Check ((Test-UbBitLockerKeyShape ($good.Substring(0, 54) + "9")).Problem -match "Block 8") 'key shape: typo in block 8 caught'
Check ((Test-UbBitLockerKeyShape '12345').Problem -match '48 digits') 'key shape: too short'
Check (-not (Test-UbBitLockerKeyShape 'my pass phrase').Numeric) 'key shape: a password is passed as typed'

# ---------- the gate, with mocked BitLocker ----------
function New-State($o) {
  $s = [pscustomobject]@{ Found = $true; Encrypted = $true; Locked = $false; Protection = 'on'; OsVolume = $true
                          RecoveryIds = @('{A1B2C3D4-0000-1111-2222-333344445555}'); HasRecovery = $true; HasTpm = $true; Source = 'cim'; Error = '' }
  foreach ($k in $o.Keys) { $s.$k = $o[$k] }
  return $s
}
$script:State = $null; $script:Backed = 'unknown'; $script:Keys = @(); $script:Yes = $false; $script:SuspendOk = $true
$script:Log = New-Object System.Collections.ArrayList; $script:VC = $false
function Get-UbBitLockerState([string]$Volume) { [void]$script:Log.Add('state'); return $script:State }
function Test-UbKeyBackedUp($St) { return $script:Backed }
function Suspend-UbBitLocker([string]$Volume) { [void]$script:Log.Add("suspend $Volume"); return $script:SuspendOk }
function Read-UbKey([string]$Mode, [bool]$FromStdin) { if ($Mode -eq 'scan' -or -not $script:Keys.Count) { return $null }; $k = $script:Keys[0]; $script:Keys = @($script:Keys | Select-Object -Skip 1); return $k }
function Confirm-UbYes([string]$Question, [string]$Mode, [bool]$Confirmed) { [void]$script:Log.Add("ask $Question"); if ($Mode -eq 'scan') { return $false }; if ($Confirmed) { return $true }; return ($Mode -eq 'ask' -and $script:Yes) }
function Unlock-UbBitLocker([string]$Volume, [string]$Key, [bool]$Numeric) { [void]$script:Log.Add("unlock $Volume numeric=$Numeric"); if ($Key -eq $good) { $script:State.Locked = $false; return '' }; return "That key didn't unlock it." }
function Show-UbKeyPopup([string]$Volume) { [void]$script:Log.Add('popup'); return $true }
function Add-UbRecoveryKey([string]$Volume) { [void]$script:Log.Add('addkey'); $script:State.HasRecovery = $true; return $true }
function Add-UbUndo([string]$what, [string]$how) { [void]$script:Log.Add("undo $what") }
function Get-UbVeraCryptSystem { return $script:VC }
function Reset($o, [string]$backed = 'unknown') { $script:State = New-State $o; $script:Backed = $backed; $script:Keys = @(); $script:Yes = $false; $script:SuspendOk = $true; $script:Log.Clear(); $script:VC = $false }
function G([string]$v, [string]$k, [string]$m, [switch]$Confirmed) { Invoke-EncryptionGate -Volume $v -RepairKind $k -Mode $m -Confirmed:$Confirmed -Quiet }

Reset @{ Encrypted = $false; Found = $false }
Check ((G 'C:' 'bootrec' 'auto').Verdict -eq 'proceed') 'not encrypted: proceed'

Reset @{ Encrypted = $false; Found = $false; Source = 'none'; Error = 'wmi-failed' }
Check ((G 'C:' 'chkdsk' 'auto').Verdict -eq 'proceed') 'could not check + chkdsk: proceed (chkdsk refuses locked drives itself)'
$g = G 'C:' 'bios' 'auto'
Check ($g.Verdict -eq 'skip' -and $g.Reason -match 'administrator') 'could not check + firmware: skip'

Reset @{ Encrypted = $false; Found = $false; Source = 'absent' }
Check ((G 'C:' 'bootrec' 'auto').Verdict -eq 'proceed') 'Windows without BitLocker at all: proceed'

Reset @{} 'yes'
$g = G 'C:' 'bootrec' 'auto'
Check ($g.Verdict -eq 'proceed' -and $script:Log -contains 'suspend C:' -and ($g.Notes -join ' ') -match 'one restart') 'backed-up key: suspend for one restart, proceed'

Reset @{} 'unknown'
$g = G 'C:' 'firmware' 'auto'
Check ($g.Verdict -eq 'skip' -and $g.Reason -match 'A1B2C3D4' -and $g.Reason -match 'aka.ms/myrecoverykey' -and -not ($script:Log -contains 'suspend C:')) 'key backup unknown in auto mode: skip, show key ID, no suspend'

Reset @{} 'unknown'
$g = G 'C:' 'firmware' 'auto' -Confirmed
Check ($g.Verdict -eq 'proceed' -and $script:Log -contains 'suspend C:') 'confirmed in the app: suspend, proceed'

Reset @{} 'unknown'; $script:Yes = $true
Check ((G 'C:' 'boot' 'ask').Verdict -eq 'proceed') 'ask mode, person says they have the key: proceed'

Reset @{ HasRecovery = $false; RecoveryIds = @() }
$g = G 'C:' 'boot' 'auto'
Check ($g.Verdict -eq 'skip' -and $g.Reason -match 'no recovery key') 'no recovery key in auto mode: skip'
Reset @{ HasRecovery = $false; RecoveryIds = @() }; $script:Yes = $true
$g = G 'C:' 'boot' 'ask'
Check ($g.Verdict -eq 'proceed' -and $script:Log -contains 'addkey' -and $script:Log -contains 'popup' -and $script:Log -contains 'suspend C:') 'no recovery key, ask mode: make one, show it, then suspend'

Reset @{} 'yes'; $script:SuspendOk = $false
$g = G 'C:' 'boot' 'auto'
Check ($g.Verdict -eq 'skip' -and $g.Reason -match 'paused') 'suspend fails: skip'

Reset @{ Protection = 'off' }
$g = G 'C:' 'boot' 'auto'
Check ($g.Verdict -eq 'proceed' -and -not ($script:Log -contains 'suspend C:')) 'already suspended: proceed without asking'

Reset @{} 'unknown'
Check ((G 'C:' 'chkdsk' 'auto').Verdict -eq 'proceed') 'unlocked OS drive + chkdsk: proceed (no key needed)'

Reset @{ Locked = $true; OsVolume = $false; Protection = 'unknown' }
$script:Keys = @('123456', ($good -replace '-', ''))
$out = & { G 'D:' 'chkdsk' 'auto' } 6>&1
$g = @($out | Where-Object { $_ -is [pscustomobject] })[0]
Check ($g.Verdict -eq 'unlocked' -and $g.Device -eq 'D:' -and $script:Log -contains 'unlock D: numeric=True') 'locked data drive: typo caught, then unlocked'
Check (-not ((($out | Out-String) + ($g.Notes -join ' ') + ($script:Log -join ' ')) -match [regex]::Escape($good))) 'the key appears nowhere in output, notes or log'

Reset @{ Locked = $true; OsVolume = $false; Protection = 'unknown' }
$g = G 'D:' 'chkdsk' 'auto'
Check ($g.Verdict -eq 'skip' -and $g.NeedsKey -and ($g.Help -join ' ') -match 'aka.ms/myrecoverykey') 'locked, no key: skip with where-to-find-it help'

Reset @{ Locked = $true; OsVolume = $false }
Check ((G 'D:' 'firmware' 'auto').Verdict -eq 'proceed') 'firmware change with a locked data drive: proceed (not the boot drive)'

Reset @{ Locked = $true; OsVolume = $true }; $script:Keys = @($good)
$g = G 'C:' 'bootrec' 'auto'
Check ($g.Verdict -eq 'unlocked' -and $script:Log -contains 'suspend C:') 'Windows PE: unlock C: with the key, then pause BitLocker before the boot repair'

Reset @{ Locked = $true }
$g = G 'C:' 'chkdsk' 'scan'
Check ($g.Verdict -eq 'skip' -and -not ($script:Log -match '^unlock')) 'scan mode: nothing unlocked'

Reset @{}; $script:VC = $true
$g = G 'C:' 'bcdboot' 'auto'
Check ($g.Verdict -eq 'skip' -and $g.Reason -match 'VeraCrypt') 'VeraCrypt system encryption: no boot repair'

function Get-UbBitLockerState([string]$Volume) { throw 'boom' }
$g = G 'C:' 'boot' 'auto'
Check ($g.Verdict -eq 'skip' -and $g.Reason -notmatch 'boom') 'an internal error becomes a plain skip'

Check ((ConvertTo-UbKind 'Startup') -eq 'boot' -and (ConvertTo-UbKind 'new-thing') -eq 'disk' -and (ConvertTo-UbKind 'ddrescue') -eq 'disk' -and (ConvertTo-UbKind 'copy') -eq 'read') 'repair kinds'

# ---------- run as a program: valid JSON and an exit code, even where nothing works ----------
$exe = (Get-Process -Id $PID).Path
$json = & $exe -NoProfile -File (Join-Path $PSScriptRoot '..\ScanAndFix\encryption.ps1') -Gate -Volume C: -RepairKind boot -Mode auto -Json 2>$null
$code = $LASTEXITCODE
try { $j = ($json | Select-Object -Last 1) | ConvertFrom-Json; $okj = $true } catch { $okj = $false }
Check ($okj -and $code -in 0, 10, 11 -and $j.verdict -in 'proceed', 'skip') "standalone -Json gives one JSON line and exit 0/10/11 (got $code)"

Write-Output "$script:passes passed, $script:fails failed"
if ($script:fails) { exit 1 }
