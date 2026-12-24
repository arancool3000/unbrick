# Encrypted disks: check before any repair on Windows (Windows PowerShell 5.1; also Windows PE / Hiren's).
# BitLocker (incl. "Device encryption" on Windows Home) and VeraCrypt system encryption.
#
# From another script (dot-source it; it defines functions only and never changes the caller's variables):
#     . (Join-Path $PSScriptRoot 'encryption.ps1')
#     $g = Invoke-EncryptionGate -Volume 'C:' -RepairKind fs -Mode $Mode
#     switch ($g.Verdict) { 'proceed' {...}  'unlocked' {...}  'skip' { Say "  $($g.Reason)" } }
#     ($g.Notes are short lines for the report. Nothing secret is ever in them.)
# On its own:
#     powershell -File encryption.ps1 -Gate -Volume C: -RepairKind boot [-Mode auto|ask|scan] [-KeyStdin] [-Json] [-Confirmed]
#         exit 0 = proceed, 10 = skip, 11 = unlocked. -KeyStdin: the key comes on standard input (the app's key field).
#         -Confirmed: the person already said on the app's screen that they have their recovery key saved.
#         UNBRICK_KEY_STDIN_ONLY=1 in the environment (the app sets it): never hand the key to another program, not even manage-bde.
#     powershell -File encryption.ps1 -Status
#
# Repair kinds: fs (chkdsk)  boot (bootrec, bcdboot, Startup Repair)  firmware (BIOS/UEFI updates, Secure Boot)
#               disk (partitions, resizing)  read (copying or looking only)
# Before boot or firmware changes on a BitLocker PC: a recovery key must exist and be saved somewhere other than the
# PC, then BitLocker is paused for exactly one restart (manage-bde -protectors -disable C: -RebootCount 1).
# Recovery keys are never written to a file, a report, a log or the screen output; if the person wants to see theirs,
# it is shown in a separate pop-up window only.

function ConvertTo-UbKind([string]$k) {
  $k = "$k".Trim().ToLower()
  if ($k -in 'fs', 'chkdsk', 'fsck', 'filesystem', 'firstaid', 'repairvolume', 'ntfsfix') { return 'fs' }
  if ($k -in 'boot', 'bootrec', 'bcdboot', 'bootloader', 'startup', 'startuprepair', 'bcd', 'mbr', 'efi') { return 'boot' }
  if ($k -in 'firmware', 'bios', 'uefi', 'secureboot', 'tpm', 'microcode', 'fwupd') { return 'firmware' }
  if ($k -in 'read', 'scan', 'copy', 'image', 'backup', 'look') { return 'read' }
  return 'disk'   # unknown repairs get the most careful treatment
}

function Write-UbNote([string]$m) {
  # Private notes for whoever improves the stick. Keys are scrubbed; names blanked out.
  try {
    $m = $m -replace '\d{6}([\s-]?\d{6}){7}', '***'
    foreach ($s in $env:USERNAME, $env:COMPUTERNAME, $env:USERDOMAIN) { if ($s) { $m = $m.Replace($s, '<name>') } }
    Add-Content -LiteralPath (Join-Path $env:TEMP 'unbrick-debug.log') -Value "$(Get-Date -Format s) encryption $m"
  } catch {}
}

function Invoke-UbNative([string]$Exe, [string[]]$ArgList = @()) {
  # Run a Windows program; collect its output; never let its error text escape. Never pass a key here when avoidable.
  $old = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
  try { $out = @(& $Exe @ArgList 2>&1 | ForEach-Object { ("$_" -replace "`0", '').TrimEnd() }); $code = $LASTEXITCODE }
  catch { $out = @(); $code = -1 }
  finally { $ErrorActionPreference = $old }
  return [pscustomobject]@{ Code = $code; Out = $out }
}

function Get-UbStick { Split-Path -Parent $PSScriptRoot }

function Add-UbUndo([string]$what, [string]$how) {
  foreach ($d in (Join-Path (Get-UbStick) 'Backups\encryption'), (Join-Path $env:ProgramData 'Unbrick\Backups')) {
    try {
      New-Item -ItemType Directory -Force -Path $d -ErrorAction Stop | Out-Null
      Add-Content -LiteralPath (Join-Path $d 'undo-log.txt') -Value ("{0}  {1}`r`n    to undo: {2}" -f (Get-Date -Format 'yyyy-MM-dd HH:mm'), $what, $how) -ErrorAction Stop
      return
    } catch {}
  }
}

function Test-UbBitLockerKeyShape([string]$s) {
  # A BitLocker recovery password is 8 blocks of 6 digits, each divisible by 11. Returns @{Key; Problem; Numeric}.
  if ("$s".Trim() -notmatch '^[\d\s-]+$') { return @{ Key = $s; Problem = ''; Numeric = $false } }   # a password
  if ("$s".Trim() -match '^\d{8,35}$') { return @{ Key = $s; Problem = ''; Numeric = $false } }   # digits in one run, far from 48: a password made of digits
  $d = $s -replace '[\s-]', ''
  if ($d.Length -ne 48) { return @{ Key = $null; Numeric = $true; Problem = "A BitLocker recovery key has 48 digits; that was $($d.Length). Check it and try again." } }
  $blocks = @(); for ($i = 0; $i -lt 48; $i += 6) { $blocks += $d.Substring($i, 6) }
  $names = 'first', 'second', 'third', 'fourth', 'fifth', 'sixth', 'seventh', 'eighth'
  for ($n = 0; $n -lt 8; $n++) {
    $v = [int]$blocks[$n]
    if (($v % 11) -ne 0 -or [math]::Floor($v / 11) -gt 65535) {
      return @{ Key = $null; Numeric = $true; Problem = "Block $($n + 1) of the key ($($names[$n])) doesn't look right. Check that block and try again." }
    }
  }
  return @{ Key = ($blocks -join '-'); Problem = ''; Numeric = $true }
}

function ConvertFrom-UbManageBde([string[]]$Lines) {
  # Read 'manage-bde -status X:' (English Windows). Used when the BitLocker WMI class isn't there (some Windows PE builds).
  $st = [pscustomobject]@{ Found = $false; Encrypted = $false; Locked = $null; Protection = 'unknown'; OsVolume = $false
                           RecoveryIds = @(); HasRecovery = $null; HasTpm = $false; Source = 'manage-bde'; Error = '' }
  $txt = ($Lines -join "`n")
  if ($txt -match 'Volume [A-Z]:') { $st.Found = $true }
  if ($txt -match '\[OS Volume\]') { $st.OsVolume = $true }
  if ($txt -match 'Conversion Status:\s*(.+)') {
    $c = $Matches[1].Trim(); $st.Encrypted = ($c -notmatch '^Fully Decrypted')
  }
  if ($txt -match 'Lock Status:\s*(\w+)') { $st.Locked = ($Matches[1] -eq 'Locked'); if ($st.Locked) { $st.Encrypted = $true } }
  if ($txt -match 'Protection Status:\s*(.+)') {
    $p = $Matches[1].Trim()
    if ($p -match 'Protection On') { $st.Protection = 'on' } elseif ($p -match 'Protection Off') { $st.Protection = 'off' }
  }
  $kp = ''; if ($txt -match '(?s)Key Protectors:\s*(.*)$') { $kp = $Matches[1] }
  if ($kp -match 'None Found') { $st.HasRecovery = $false }
  elseif ($kp) { $st.HasRecovery = ($kp -match 'Numerical Password'); $st.HasTpm = ($kp -match '\bTPM\b') }
  return $st
}

function Get-UbVolumeFilter([string]$Volume) {
  # The WMI filter for a drive letter (C:) or a volume path (\\?\Volume{...}\); '' for anything else.
  $vol = "$Volume".Trim().TrimEnd('\'); if ($vol -match '^[A-Za-z]$') { $vol += ':' }
  if ($vol -match '^[A-Za-z]:$') { return "DriveLetter='$vol'" }
  if ($vol -match '^\\\\\?\\Volume\{[0-9A-Fa-f-]{36}\}$') { return "DeviceID='" + ($vol + '\').Replace('\', '\\') + "'" }
  return ''
}

function Get-UbBitLockerState([string]$Volume) {
  # Language-independent first (the BitLocker WMI class), then manage-bde. Never throws.
  $vol = $Volume.TrimEnd('\'); if ($vol -match '^[A-Za-z]$') { $vol += ':' }
  $st = [pscustomobject]@{ Found = $false; Encrypted = $false; Locked = $null; Protection = 'unknown'; OsVolume = $false
                           RecoveryIds = @(); HasRecovery = $null; HasTpm = $false; Source = 'none'; Error = '' }
  # Only a drive letter (C:) or a volume path (\\?\Volume{...}\) can be looked up. Anything else would match no volume
  # and so look "not encrypted": it is reported as unknown instead (and the value never reaches the WMI query as text).
  $filter = Get-UbVolumeFilter $Volume
  if (-not $filter) { $st.Error = 'not-a-volume'; return $st }
  try {
    $v = Get-CimInstance -Namespace 'root\cimv2\Security\MicrosoftVolumeEncryption' -ClassName Win32_EncryptableVolume `
           -Filter $filter -ErrorAction Stop | Select-Object -First 1
    $st.Source = 'cim'
    if (-not $v) { return $st }       # BitLocker knows this computer but not this volume: not encrypted
    $st.Found = $true
    $st.OsVolume = ($v.VolumeType -eq 0)
    $lk = Invoke-CimMethod -InputObject $v -MethodName GetLockStatus -ErrorAction Stop
    $st.Locked = ($lk.LockStatus -eq 1)
    $cv = Invoke-CimMethod -InputObject $v -MethodName GetConversionStatus -ErrorAction SilentlyContinue
    $st.Encrypted = $st.Locked -or ($cv -and $cv.ConversionStatus -ne 0)
    switch ([int]$v.ProtectionStatus) { 0 { $st.Protection = 'off' } 1 { $st.Protection = 'on' } default { $st.Protection = 'unknown' } }
    $np = Invoke-CimMethod -InputObject $v -MethodName GetKeyProtectors -Arguments @{ KeyProtectorType = [uint32]3 } -ErrorAction SilentlyContinue
    if ($np) { $st.RecoveryIds = @($np.VolumeKeyProtectorID | Where-Object { $_ }); $st.HasRecovery = ($st.RecoveryIds.Count -gt 0) }
    foreach ($t in 1, 4, 5, 6) {
      $tp = Invoke-CimMethod -InputObject $v -MethodName GetKeyProtectors -Arguments @{ KeyProtectorType = [uint32]$t } -ErrorAction SilentlyContinue
      if ($tp -and @($tp.VolumeKeyProtectorID | Where-Object { $_ }).Count) { $st.HasTpm = $true }
    }
    # if the conversion status couldn't be read, protection or any key protector still means encrypted
    if ($st.Protection -eq 'on' -or $st.HasRecovery -or $st.HasTpm) { $st.Encrypted = $true }
    return $st
  } catch {
    $msg = "$($_.Exception.Message)"
    $st.Source = 'none'; $st.Found = $false   # half-read WMI answers count for nothing: fall back, or "couldn't check"
    if ($msg -match 'Invalid namespace|Invalid class|not found|Ung.ltiger') { $st.Error = 'no-wmi' } else { $st.Error = 'wmi-failed'; Write-UbNote "cim $vol : $msg" }
  }
  $mb = Join-Path $env:SystemRoot 'System32\manage-bde.exe'
  if (-not (Test-Path -LiteralPath $mb)) {
    if ($st.Error -eq 'no-wmi') { $st.Source = 'absent' }   # no BitLocker on this Windows at all: nothing can be encrypted
    return $st
  }
  $r = Invoke-UbNative $mb @('-status', $vol)
  if ($r.Code -ne 0 -and -not ($r.Out -match 'Lock Status')) { $st.Error = 'manage-bde-failed'; Write-UbNote "manage-bde -status $vol -> $($r.Code)"; return $st }
  # manage-bde answers in Windows' own language: if its answer can't be read, that is "couldn't check", never "not encrypted"
  if (-not ($r.Out -match '(Conversion|Lock) Status:')) { $st.Error = 'manage-bde-unreadable'; return $st }
  $p = ConvertFrom-UbManageBde $r.Out
  if ($p.HasRecovery) {
    $g = Invoke-UbNative $mb @('-protectors', '-get', $vol, '-Type', 'RecoveryPassword')
    # only the protector IDs are kept; the key itself is never read into anything that is printed or saved
    $p.RecoveryIds = @($g.Out | Where-Object { $_ -match '^\s*ID:\s*(\{[0-9A-Fa-f-]+\})' } | ForEach-Object { ($_ -replace '^\s*ID:\s*', '').Trim() })
  }
  return $p
}

function Test-UbKeyBackedUp([object]$St) {
  # Has Windows itself recorded saving this recovery key to a Microsoft / work account or Active Directory?
  # The event's text names the key's ID, which is the same in every language. 'yes' or 'unknown'. Only event 845 ("backed up
  # successfully") counts: Windows also names the key when it is merely created (775) or when saving it failed (846).
  if (-not $St.RecoveryIds -or -not $St.RecoveryIds.Count) { return 'unknown' }
  try {
    $ev = Get-WinEvent -FilterHashtable @{ LogName = 'Microsoft-Windows-BitLocker/BitLocker Management'; Level = 4 } -MaxEvents 500 -ErrorAction Stop
    foreach ($e in $ev) {
      foreach ($id in $St.RecoveryIds) { if ("$($e.Message)" -like "*$($id.Trim('{}'))*" -and $e.Id -eq 845) { return 'yes' } }
    }
  } catch {}
  return 'unknown'
}

function Show-UbKeyPopup([string]$Volume) {
  # Show the recovery key in a separate window so it can be written down. It never goes to the console, the report or a log.
  try {
    $r = Invoke-UbNative (Join-Path $env:SystemRoot 'System32\manage-bde.exe') @('-protectors', '-get', $Volume, '-Type', 'RecoveryPassword')
    $keys = @(); $ids = @()
    foreach ($l in $r.Out) {
      if ($l -match '(\d{6}(-\d{6}){7})') { $keys += $Matches[1] }
      if ($l -match '^\s*ID:\s*\{([0-9A-Fa-f]{8})') { $ids += $Matches[1] }
    }
    if (-not $keys.Count) { return $false }
    Add-Type -AssemblyName System.Windows.Forms -ErrorAction Stop
    $body = "BitLocker recovery key for $Volume`r`n`r`n"
    for ($i = 0; $i -lt $keys.Count; $i++) { $body += "Key ID $(if ($i -lt $ids.Count) { $ids[$i] } else { '?' }):`r`n$($keys[$i])`r`n`r`n" }
    $body += "Write it down or photograph it with your phone, and keep it somewhere other than this PC.`r`nUnbrick has not saved it anywhere."
    [void][System.Windows.Forms.MessageBox]::Show($body, 'Your BitLocker recovery key')
    $keys = $null; $body = $null
    return $true
  } catch { Write-UbNote "popup: $($_.Exception.Message)"; return $false }
}

function Add-UbRecoveryKey([string]$Volume) {
  # This BitLocker PC has no recovery key at all (TPM only). Make one; the person sees it in a pop-up.
  $r = Invoke-UbNative (Join-Path $env:SystemRoot 'System32\manage-bde.exe') @('-protectors', '-add', $Volume, '-RecoveryPassword')
  if ($r.Code -ne 0) { Write-UbNote "add recovery key $Volume -> $($r.Code)"; return $false }
  Add-UbUndo "a BitLocker recovery key was added to $Volume" "keep it; it is what gets you back in if BitLocker ever asks (manage-bde -protectors -get $Volume lists it)"
  return $true
}

function Suspend-UbBitLocker([string]$Volume) {
  # Pause BitLocker for one restart only. It turns itself back on after that restart.
  $ok = $false
  $f = Get-UbVolumeFilter $Volume; if (-not $f) { return $false }   # never an empty filter: that would match every volume
  try {
    $v = Get-CimInstance -Namespace 'root\cimv2\Security\MicrosoftVolumeEncryption' -ClassName Win32_EncryptableVolume -Filter $f -ErrorAction Stop | Select-Object -First 1
    if ($v) { $r = Invoke-CimMethod -InputObject $v -MethodName DisableKeyProtectors -Arguments @{ DisableCount = [uint32]1 } -ErrorAction Stop; $ok = ($r.ReturnValue -eq 0) }
  } catch { Write-UbNote "suspend cim $Volume : $($_.Exception.Message)" }
  if (-not $ok) {
    $r = Invoke-UbNative (Join-Path $env:SystemRoot 'System32\manage-bde.exe') @('-protectors', '-disable', $Volume, '-RebootCount', '1')
    $ok = ($r.Code -eq 0)
    if (-not $ok) { Write-UbNote "suspend manage-bde $Volume -> $($r.Code)" }
  }
  if ($ok) { Add-UbUndo "BitLocker on $Volume paused for one restart (it turns back on by itself after it)" "manage-bde -protectors -enable $Volume" }
  return $ok
}

function Unlock-UbBitLocker([string]$Volume, [string]$Key, [bool]$Numeric) {
  # The key is handed to Windows in this process (WMI), not on a command line. Returns '' on success, else a plain problem.
  $f = Get-UbVolumeFilter $Volume; if (-not $f) { return "Unbrick can't unlock this drive by that name." }   # never an empty filter
  try {
    $v = Get-CimInstance -Namespace 'root\cimv2\Security\MicrosoftVolumeEncryption' -ClassName Win32_EncryptableVolume -Filter $f -ErrorAction Stop | Select-Object -First 1
    if ($v) {
      if ($Numeric) { $r = Invoke-CimMethod -InputObject $v -MethodName UnlockWithNumericalPassword -Arguments @{ NumericalPassword = $Key } -ErrorAction Stop }
      else { $r = Invoke-CimMethod -InputObject $v -MethodName UnlockWithPassphrase -Arguments @{ Passphrase = $Key } -ErrorAction Stop }
      if ($r.ReturnValue -eq 0) { return '' }
      return "That key didn't unlock it."
    }
  } catch { Write-UbNote "unlock cim $Volume : $($_.Exception.GetType().Name)" }   # (the message could repeat what was typed)
  if ($env:UNBRICK_KEY_STDIN_ONLY) { return "Windows didn't let Unbrick unlock it privately, so the key was not used. Open the drive in File Explorer and type the key there." }
  if (-not $Numeric) { return "This system can only unlock with the 48-digit recovery key. Type that instead." }
  # last resort (Windows PE without the WMI class): manage-bde takes the key on its command line for a moment
  $r = Invoke-UbNative (Join-Path $env:SystemRoot 'System32\manage-bde.exe') @('-unlock', $Volume, '-RecoveryPassword', $Key)
  if ($r.Code -eq 0) { return '' }
  return "That key didn't unlock it."
}

function Read-UbKey([string]$Mode, [bool]$FromStdin) {
  # The recovery key, or $null. Typing is hidden. In auto mode it waits 90 seconds, then carries on without it.
  if ($Mode -eq 'scan') { return $null }
  if ($FromStdin) {
    if ($script:UbStdinUsed) { return $null }
    $script:UbStdinUsed = $true
    # as UTF-8, which is how it is sent: Windows' own console letters would spoil a password like "cafe" with an accent
    try { $k = (New-Object IO.StreamReader([Console]::OpenStandardInput(), (New-Object Text.UTF8Encoding($false)))).ReadLine() } catch { $k = $null }
    if ("$k".Trim()) { return $k } else { return $null }
  }
  try { if ([Console]::IsInputRedirected) { return $null } } catch { return $null }
  if ($Mode -eq 'auto') {
    Write-Host '  Press any key within 90 seconds to type the key (or wait to skip this repair).'
    $end = (Get-Date).AddSeconds(90)
    try { while (-not [Console]::KeyAvailable -and (Get-Date) -lt $end) { Start-Sleep -Milliseconds 200 } } catch { return $null }
    try { if (-not [Console]::KeyAvailable) { return $null }; [void][Console]::ReadKey($true) } catch { return $null }
  }
  try {
    $sec = Read-Host '  Recovery key (typing is hidden; press Enter on its own to skip)' -AsSecureString
    $b = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($sec)
    try { $k = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($b) } finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($b) }
    if ($k) { return $k.Trim() }
  } catch {}
  return $null
}

function Confirm-UbYes([string]$Question, [string]$Mode, [bool]$Confirmed) {
  # Only a person can say yes. Auto and scan mode answer no, unless the app already asked on its own screen.
  if ($Mode -eq 'scan') { return $false }
  if ($Confirmed) { return $true }
  if ($Mode -ne 'ask') { return $false }
  try { if ([Console]::IsInputRedirected) { return $false } } catch { return $false }
  try { $a = Read-Host "  $Question [y/N]" } catch { $a = '' }
  return ("$a" -match '^\s*[yY]')
}

function Show-UbLines([string[]]$Lines, [bool]$Quiet) { if (-not $Quiet) { foreach ($l in $Lines) { Write-Host "  $l" } } }

function Get-UbVeraCryptSystem {
  # Is Windows itself encrypted with VeraCrypt? (Its own boot loader then sits in front of Windows.)
  try {
    if (-not (Get-Service -Name 'veracrypt' -ErrorAction SilentlyContinue)) { return $false }
    $b = Invoke-UbNative 'bcdedit.exe' @('/enum', 'firmware')
    if (($b.Out -join ' ') -match 'VeraCrypt|DcsBoot') { return $true }
    $fs = [System.IO.File]::Open('\\.\PhysicalDrive0', 'Open', 'Read', 'ReadWrite')
    try { $buf = New-Object byte[] 32768; [void]$fs.Read($buf, 0, $buf.Length) } finally { $fs.Close() }
    return ([Text.Encoding]::ASCII.GetString($buf) -match 'VeraCrypt|TrueCrypt')
  } catch { return $false }
}

$script:UbKeyHelp = @(
  'This drive is locked with BitLocker, the encryption built into Windows. That is normal, and your files are safe.',
  'To repair it, Unbrick needs its recovery key once: 48 digits in 8 blocks (like 123456-234567-...). It is never saved.',
  'Where to find it:',
  '  - On a phone or another computer, open aka.ms/myrecoverykey and sign in with the Microsoft account used on this PC.',
  '  - On paper, or in a file called "BitLocker Recovery Key ..." saved to a USB stick when BitLocker was turned on.',
  '  - Work or school PC: ask your IT department (or open aka.ms/aadrecoverykey with your work account).'
)

function New-UbGate([string]$Verdict, [string]$Reason, [string]$Device, [string]$Scheme, [string[]]$Notes, [bool]$NeedsKey = $false, [string[]]$HelpLines = @()) {
  return [pscustomobject]@{ Verdict = $Verdict; Reason = $Reason; Device = $Device; Scheme = $Scheme; NeedsKey = $NeedsKey
                            Notes = @($Notes | Where-Object { $_ }); Help = @($HelpLines) }
}

function Invoke-EncryptionGate {
  # Call before any repair. Returns an object: Verdict = proceed | skip | unlocked, Reason (for skip), Notes (for the report).
  param([string]$Volume = $env:SystemDrive, [string]$RepairKind = 'disk', [string]$Mode = 'ask',
        [switch]$KeyStdin, [switch]$Confirmed, [switch]$Quiet)
  try { return (Invoke-UbGateCore $Volume $RepairKind $Mode ([bool]$KeyStdin) ([bool]$Confirmed) ([bool]$Quiet)) }
  catch {
    Write-UbNote "gate $Volume $RepairKind : $($_.Exception.Message)"
    return (New-UbGate 'skip' "Unbrick couldn't check whether $Volume is encrypted, so the repair was skipped to be safe." $Volume 'unknown' @())
  }
}

function Invoke-UbGateCore([string]$Volume, [string]$RepairKind, [string]$Mode, [bool]$KeyStdin, [bool]$Confirmed, [bool]$Quiet) {
  $Mode = "$Mode".Trim().ToLower(); if ($Mode -notin 'auto', 'ask', 'scan') { $Mode = 'ask' }
  $kind = ConvertTo-UbKind $RepairKind
  $vol = "$Volume".Trim().TrimEnd('\'); if ($vol -match '^[A-Za-z]$') { $vol += ':' }
  $words = @{ fs = 'file system repair'; boot = 'boot repair'; firmware = 'firmware change'; disk = 'disk change'; read = 'read' }[$kind]
  $notes = New-Object System.Collections.ArrayList
  if ($kind -eq 'read') { return (New-UbGate 'proceed' '' $vol 'none' @()) }

  if ($kind -eq 'boot' -and (Get-UbVeraCryptSystem)) {
    return (New-UbGate 'skip' "Windows on this PC is encrypted with VeraCrypt, whose own start-up screen must stay in place, so the boot repair wasn't made. Use the VeraCrypt Rescue Disk made when it was set up." $vol 'veracrypt' @())
  }
  $st = Get-UbBitLockerState $vol
  if (-not $st.Encrypted -and $st.Locked -ne $true) {
    if ($st.Source -in 'cim', 'manage-bde', 'absent') { return (New-UbGate 'proceed' '' $vol 'none' @()) }
    if ($kind -eq 'fs') { return (New-UbGate 'proceed' '' $vol 'unknown' @()) }   # chkdsk refuses a locked drive by itself
    return (New-UbGate 'skip' "Unbrick couldn't check whether $vol is encrypted with BitLocker, so the $words wasn't made. Run it again as administrator." $vol 'unknown' @())
  }
  if ($Mode -eq 'scan') {
    if ($st.Locked) { return (New-UbGate 'skip' "$vol is locked with BitLocker: it can be checked once it's unlocked." $vol 'bitlocker' @()) }
    return (New-UbGate 'proceed' '' $vol 'bitlocker' @())
  }

  $typedKey = $false
  if ($st.Locked -and ($kind -ne 'firmware' -or $st.OsVolume)) {
    Show-UbLines $script:UbKeyHelp $Quiet
    $problem = ''
    for ($try = 1; $try -le 3; $try++) {
      $k = Read-UbKey $Mode $KeyStdin
      if (-not $k) { break }
      $shape = Test-UbBitLockerKeyShape $k
      if (-not $shape.Key) { $problem = $shape.Problem; Show-UbLines @($problem) $Quiet; continue }
      Show-UbLines @('Unlocking... (this can take a minute)') $Quiet
      $problem = Unlock-UbBitLocker $vol $shape.Key $shape.Numeric
      $k = $null; $shape = $null
      if (-not $problem) { $typedKey = $true; break }
      Show-UbLines @($problem) $Quiet
    }
    if (-not $typedKey) {
      if ($KeyStdin -and $problem) { return (New-UbGate 'skip' "$vol is still locked. $problem Your files are untouched." $vol 'bitlocker' @() $true $script:UbKeyHelp) }
      return (New-UbGate 'skip' ("$vol is locked with BitLocker, so the $words was skipped. " + $(if ($problem) { "$problem " } else { '' }) + 'Your files are untouched: run this again once you have the recovery key.') $vol 'bitlocker' @() $true $script:UbKeyHelp)
    }
    [void]$notes.Add("$vol unlocked with the recovery key you typed (the key was not saved).")
    Add-UbUndo "$vol unlocked for a repair" "manage-bde -lock $vol (or just restart)"
    $st = Get-UbBitLockerState $vol
  }

  # 'unknown' protection counts as on: guessing "off" could lock someone out
  if ($kind -in 'boot', 'firmware' -and $st.OsVolume -and $st.Protection -ne 'off') {
    if (-not $typedKey) {
      if (-not $st.HasRecovery) {
        if (-not (Confirm-UbYes "This PC is encrypted with BitLocker but has no recovery key, so a $words could lock you out. Make a recovery key now and show it in a separate window to write down?" $Mode $false)) {
          return (New-UbGate 'skip' "This PC is encrypted with BitLocker and has no recovery key yet, so the $words wasn't made (it could lock you out). Run this again choosing 'ask me before each fix' to make a key first." $vol 'bitlocker' $notes)
        }
        if (-not (Add-UbRecoveryKey $vol) -or -not (Show-UbKeyPopup $vol)) {
          return (New-UbGate 'skip' "A recovery key couldn't be made or shown, so the $words wasn't made." $vol 'bitlocker' $notes)
        }
        $st = Get-UbBitLockerState $vol
        if (-not (Confirm-UbYes 'Have you written the new recovery key down (or photographed it)?' $Mode $false)) {
          return (New-UbGate 'skip' "The $words wasn't made because the new recovery key wasn't confirmed as saved. It is listed by: manage-bde -protectors -get $vol" $vol 'bitlocker' $notes)
        }
        [void]$notes.Add('A BitLocker recovery key was made and shown to you (Unbrick did not save it).')
      } elseif ((Test-UbKeyBackedUp $st) -eq 'yes') {
        [void]$notes.Add('BitLocker recovery key: Windows recorded saving it to your account.')
      } else {
        $id = ''; if ($st.RecoveryIds.Count) { $id = ("$($st.RecoveryIds[0])".Trim('{}')).Substring(0, 8) }
        Show-UbLines @("Before a $words, make sure you have this PC's BitLocker recovery key somewhere other than this PC.",
                       "Its Key ID starts with $id. Check it's listed at aka.ms/myrecoverykey, or that you have it on paper or from IT.") $Quiet
        $have = Confirm-UbYes 'Do you have that recovery key saved?' $Mode $Confirmed
        if (-not $have -and $Mode -eq 'ask' -and (Confirm-UbYes 'Show the recovery key now in a separate window, to write it down?' $Mode $false)) {
          if (Show-UbKeyPopup $vol) { $have = Confirm-UbYes 'Have you written it down (or photographed it)?' $Mode $false }
        }
        if (-not $have) {
          return (New-UbGate 'skip' "BitLocker is on, and Unbrick couldn't confirm the recovery key (ID $id) is saved somewhere, so the $words wasn't made. Check aka.ms/myrecoverykey, then run this again choosing 'ask me before each fix'." $vol 'bitlocker' $notes)
        }
      }
    }
    if (-not (Suspend-UbBitLocker $vol)) {
      return (New-UbGate 'skip' "BitLocker couldn't be paused for the restart, so the $words wasn't made (it would ask for the recovery key)." $vol 'bitlocker' $notes)
    }
    [void]$notes.Add("BitLocker paused for one restart so the $words doesn't trigger the recovery screen; it turns itself back on after that restart.")
  } elseif ($kind -in 'boot', 'firmware' -and $st.OsVolume) {
    [void]$notes.Add('BitLocker protection is already paused on this PC.')
  }
  if ($typedKey) { return (New-UbGate 'unlocked' '' $vol 'bitlocker' $notes) }
  return (New-UbGate 'proceed' '' $vol 'bitlocker' $notes)
}

function Get-EncryptionStatus {
  $rows = @(); $removable = @()
  try { $vols = @(Get-CimInstance Win32_LogicalDisk -ErrorAction Stop | Where-Object { $_.DriveType -in 2, 3 } | ForEach-Object { if ($_.DriveType -eq 2) { $removable += $_.DeviceID }; $_.DeviceID }) }
  catch { $vols = @($env:SystemDrive) }
  foreach ($v in $vols) {
    $s = Get-UbBitLockerState $v
    if (-not $s.Encrypted -and $s.Locked -ne $true) {
      # no answer is not "not encrypted" (an empty card reader never answers: that one is no news)
      if ($s.Source -eq 'none' -and $removable -notcontains $v) { $rows += "$v couldn't be checked" }
      continue
    }
    $state = if ($s.Locked) { 'locked' } else { 'unlocked' }
    $prot = if ($s.Protection -eq 'off') { ', protection paused' } else { '' }
    $rk = if ($s.HasRecovery) { ', has a recovery key' } elseif ($s.HasRecovery -eq $false) { ', NO recovery key' } else { '' }
    $rows += "${v} BitLocker, $state$prot$rk"
  }
  if (Get-UbVeraCryptSystem) { $rows += 'Windows is encrypted with VeraCrypt (system encryption).' }
  return $rows
}

function Get-EncryptionSummary([string[]]$Rows) {
  # The last line: what was found and the one thing to do next.
  if (-not $Rows -or -not $Rows.Count) { return 'No encrypted drives found.' }
  if ($Rows -match "couldn't be checked$") { return 'Not every drive could be checked. Run it again as administrator.' }
  $risky = @($Rows | Where-Object { $_ -match 'NO recovery key' -and $_ -notmatch 'protection paused' })
  if ($risky.Count) { return "$($risky[0].Substring(0, 2)) has no recovery key, so a fault could lock you out of it. Make one now: search Start for Manage BitLocker, choose Back up your recovery key, and keep it away from this PC." }
  if ($Rows -match ', locked') { return "A locked drive is not a fault: the files are safe. Unlock it with its password or recovery key (aka.ms/myrecoverykey) before repairing it." }
  if (-not ($Rows -match 'BitLocker')) { return 'Keep the VeraCrypt Rescue Disk made when it was set up: only that can repair its start-up screen.' }
  if ($Rows -match 'paused, NO recovery key') { return "BitLocker is paused, so it can't lock you out now. If you turn it on, save its recovery key away from this PC." }
  return 'Working as normal. Make sure the recovery key is also saved away from this PC: look for it at aka.ms/myrecoverykey.'
}

# ---------- run on its own (not when dot-sourced) ----------
if ($MyInvocation.InvocationName -ne '.' -and $MyInvocation.Line -notmatch '^\s*\.\s') {
  $o = @{ Gate = $false; Status = $false; Volume = $env:SystemDrive; RepairKind = 'disk'; Mode = $env:MODE; KeyStdin = $false; Json = $false; Confirmed = $false }
  for ($i = 0; $i -lt $args.Count; $i++) {
    $a = "$($args[$i])".TrimStart('-').ToLower()
    if ($a -in 'gate', 'status', 'keystdin', 'json', 'confirmed') { $o[$a] = $true }
    elseif ($a -in 'volume', 'repairkind', 'mode' -and $i + 1 -lt $args.Count) { $o[$a] = "$($args[$i + 1])"; $i++ }
  }
  if (-not $o.Mode) { $o.Mode = 'ask' }
  if ($o.Status) {
    try { $r = @(Get-EncryptionStatus) } catch { $r = $null }
    if ($null -eq $r) { Write-Output "Couldn't check the drives for encryption this time. Run it again as administrator." }
    else { $r | ForEach-Object { Write-Output $_ }; Write-Output (Get-EncryptionSummary $r) }
    exit 0
  }
  if ($o.Gate) {
    $g = Invoke-EncryptionGate -Volume $o.Volume -RepairKind $o.RepairKind -Mode $o.Mode -KeyStdin:$o.KeyStdin -Confirmed:$o.Confirmed -Quiet:$o.Json
    if ($o.Json) {
      Write-Output (@{ verdict = $g.Verdict; reason = $g.Reason; device = $g.Device; scheme = $g.Scheme; needs_key = $g.NeedsKey
                       notes = @($g.Notes); help = @($g.Help) } | ConvertTo-Json -Compress -Depth 4)
    } else {
      foreach ($n in $g.Notes) { Write-Output $n }
      if ($g.Verdict -eq 'skip') { Write-Output $g.Reason } else { Write-Output $g.Device }
    }
    if ($g.Verdict -eq 'skip') { exit 10 } elseif ($g.Verdict -eq 'unlocked') { exit 11 } else { exit 0 }
  }
  Write-Output 'Usage: encryption.ps1 -Gate -Volume C: -RepairKind fs|boot|firmware|disk|read [-Mode auto|ask|scan] [-KeyStdin] [-Json] [-Confirmed]   |   encryption.ps1 -Status'
  exit 1
}
