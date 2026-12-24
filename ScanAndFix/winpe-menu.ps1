# Unbrick Windows Recover menu (runs inside the Windows PE that build-winpe.ps1 makes).
# Works on the PC's installed Windows from outside, with Windows' own tools (bcdboot, DISM, chkdsk).
$ErrorActionPreference = 'Continue'
function Say($t) { Write-Host "  $t" }
# Several disks can hold Windows: ask once which one to repair, never guess.
$script:Win = $null
function FindWindows {
  $all = @(Get-PSDrive -PSProvider FileSystem | Where-Object { $_.Root -ne 'X:\' -and (Test-Path "$($_.Root)Windows\System32\config\SYSTEM") } | ForEach-Object { $_.Root.TrimEnd('\') })
  if ($all.Count -le 1) { return $all[0] }
  if ($script:Win -and $all -contains $script:Win) { return $script:Win }
  Write-Host "`n  More than one Windows was found:"
  foreach ($d in $all) { $v = Get-Volume -DriveLetter $d[0] -ErrorAction SilentlyContinue; Write-Host ("    {0}  {1}  {2:0} GB" -f $d, $v.FileSystemLabel, ($v.Size / 1GB)) }
  while ($true) {
    $a = (Read-Host '  Type the letter of the one to repair').Trim().TrimEnd(':', '\') + ':'
    if ($all -contains $a) { $script:Win = $a; return $a } } }
# The start-up partition on the SAME disk as that Windows, opened as a drive letter. $null if there isn't exactly one.
function OpenBootPart($w) {
  $p = Get-Partition -DriveLetter $w[0] -ErrorAction SilentlyContinue; if (-not $p) { return $null }
  $same = @(Get-Partition -DiskNumber $p.DiskNumber)
  $bp = @($same | Where-Object GptType -eq '{c12a7328-f81f-11d2-ba4b-00a0c93ec93b}'); $fw = 'UEFI'
  if ($bp.Count -eq 0) { $bp = @($same | Where-Object IsActive); $fw = 'BIOS' }
  if ($bp.Count -ne 1) { return $null }
  $bp = $bp[0]; $mine = $false
  if (-not [int][char]$bp.DriveLetter) {
    $used = @(Get-PSDrive -PSProvider FileSystem | ForEach-Object { $_.Name }) + @(Get-Partition | ForEach-Object { "$($_.DriveLetter)" })
    $free = 'S', 'R', 'Q', 'P', 'O', 'N', 'M' | Where-Object { $used -notcontains $_ } | Select-Object -First 1
    $bp | Add-PartitionAccessPath -AccessPath "${free}:" -ErrorAction SilentlyContinue; $mine = $true
    $bp = Get-Partition -DiskNumber $bp.DiskNumber -PartitionNumber $bp.PartitionNumber }
  if (-not [int][char]$bp.DriveLetter) { return $null }
  $bcd = if ($fw -eq 'UEFI') { 'EFI\Microsoft\Boot\BCD' } else { 'Boot\BCD' }
  return @{ Drive = "$($bp.DriveLetter):"; Firmware = $fw; Bcd = "$($bp.DriveLetter):\$bcd"; Part = $bp; Mine = $mine } }
function CloseBootPart($b) { if ($b.Mine) { $b.Part | Remove-PartitionAccessPath -AccessPath $b.Drive -ErrorAction SilentlyContinue } }
$NoBoot = "The start-up partition on that Windows' own disk couldn't be found, so nothing was changed (other disks are never touched)."
# The stick's own encryption check before a change: a BitLocker PC may ask for its recovery key afterwards. $true = go ahead.
$enc = Join-Path $PSScriptRoot 'encryption.ps1'
if (Test-Path $enc) { . $enc }
function MayChange($w, $kind) {
  if (-not (Get-Command Invoke-EncryptionGate -ErrorAction SilentlyContinue)) { Say "The encryption check is missing from this stick, so nothing was changed. Update the stick and try again."; return $false }
  $g = Invoke-EncryptionGate -Volume $w -RepairKind $kind -Mode ask
  foreach ($n in $g.Notes) { Say $n }
  if ($g.Verdict -eq 'skip') { Say $g.Reason; return $false }
  # already opened by hand: from here Windows can't tell whose key it was, so ask before start-up changes
  if ($g.Verdict -eq 'proceed' -and $g.Scheme -eq 'bitlocker' -and $kind -eq 'boot' -and -not (Confirm-UbYes "$w uses BitLocker, and may ask for its 48-digit recovery key at the next start. Do you have that key saved?" 'ask' $false)) {
    Say 'Nothing was changed. Find the key first (aka.ms/myrecoverykey), then try again.'; return $false }
  return $true }
# One plain line after every repair: what happened, and what to do now.
function Result($code, $good, $bad) { Write-Host ''; if ($code -eq 0) { Say $good } else { Say $bad } }
$Next = 'Now restart (9) and see if Windows starts.'
$NoWin = "No Windows was found on this PC's disks, so nothing was changed. If the disk is locked with BitLocker, unlock it first: choose 8 and type  manage-bde -unlock C: -RecoveryPassword  followed by the 48-digit key."
# Looks only: this Windows isn't running, so a virus in it can't hide, but nothing is removed from here.
function VirusCheck($w) {
  $r = Split-Path $PSScriptRoot; $clam = Join-Path $r 'Tools/Windows/clamav/clamscan.exe'; $db = Join-Path $r 'Tools/clamav-db'
  if (-not (Test-Path $clam) -or -not (Test-Path $db)) { Say 'The virus scanner is not in this menu. Start the computer from the Unbrick stick instead and choose "Recover this computer": it checks Windows for viruses.'; return }
  $dirs = @("$w\Users", "$w\ProgramData", "$w\Windows\Temp" | Where-Object { Test-Path $_ })
  Say 'Checking your files and programs for viruses. This can take an hour or more. Infected files are listed as they are found.'
  & $clam "--database=$db" --recursive --infected --no-summary @dirs
  switch ($LASTEXITCODE) {
    0 { Say 'No known virus was found in Users, ProgramData or Windows\Temp.' }
    1 { Say 'Infected files were found (listed above). Nothing was removed. Start the computer from the Unbrick stick and choose "Recover this computer": it locks them away safely.' }
    default { Say "The virus check didn't finish, so this can't say whether Windows is clean." } } }
function NetDriversDir {
  foreach ($d in (Get-PSDrive -PSProvider FileSystem | Where-Object { $_.Root -ne 'X:\' })) {
    foreach ($s in "$($d.Root)System files", $d.Root.TrimEnd('\')) {
      if (Test-Path "$s\Tools\netdrivers\index.json") { return "$s\Tools\netdrivers" } } }
  if (Test-Path 'X:\Unbrick\Tools\netdrivers') { return 'X:\Unbrick\Tools\netdrivers' }
  return $null }
while ($true) {
  Clear-Host
  $w = FindWindows
  Write-Host "`n  UNBRICK  Windows Recover`n"
  if ($w) { Say "Windows found on $w. Won't start? Try 1 first, then 4 if it broke after an update." } else { Say $NoWin }
  Write-Host @"

  1  Fix Windows start-up (rebuild start-up files)
  2  Repair Windows system files (DISM + SFC, offline)
  3  Check and repair the disk (chkdsk)
  4  Undo a half-installed update
  5  Remove the most recent update
  6  Start in Safe Mode next time / switch it off
  7  Check Windows for viruses (looks only, removes nothing)
  N  Add Wi-Fi and Ethernet drivers to Windows (for 'no internet after reinstall')
  O  Known outbreak fixes (CrowdStrike 2024 and other mass crashes)
  T  Third-party tools (file recovery, crash readers, virus scanners...)
  8  Command prompt
  9  Restart
"@
  $c = "$(Read-Host '  Choose a number or letter')".Trim()
  if (-not $w -and $c -match '^[1-7on]$') { Say $NoWin; $c = '' }
  switch ($c) {
    '1' { if (MayChange $w 'boot') { $b = OpenBootPart $w
            if ($b) { bcdboot "$w\Windows" /s $b.Drive /f $b.Firmware; $rc = $LASTEXITCODE; CloseBootPart $b
              Result $rc "Windows' start-up files were rebuilt. $Next If it still doesn't start, try 3, then 2." "The start-up files couldn't be rebuilt. Try 3 (check the disk), then 1 again." } else { Say $NoBoot } } }
    '2' { Say 'This takes 10 to 40 minutes. The first part often says it has no source files: that is normal without internet.'
          $tmp = "$w\unbrick-scratch"; New-Item -ItemType Directory -Force $tmp | Out-Null   # this menu's own disk is too small for DISM
          Dism /Image:"$w\" /Cleanup-Image /RestoreHealth /ScratchDir:"$tmp"; Remove-Item -Recurse -Force $tmp -ErrorAction SilentlyContinue
          sfc /scannow /offbootdir="$w\" /offwindir="$w\Windows"
          Result $LASTEXITCODE "The check of Windows' own files finished; the last lines above say what it repaired. $Next" "Windows' own files couldn't all be checked or repaired. Copy your files off, then reinstall Windows keeping your files." }
    '3' { if (MayChange $w 'fs') { chkdsk $w /f
            if ($LASTEXITCODE -eq 0) { Say "The disk's file system has no errors." } elseif ($LASTEXITCODE -in 1, 2) { Say "The disk's file system had errors and was repaired. $Next" }
            else { Say "The disk couldn't be repaired. It may be failing: copy your files off it before anything else." } } }
    '4' { Dism /Image:"$w\" /Cleanup-Image /RevertPendingActions
          Result $LASTEXITCODE "The half-installed update will be undone at the next start, which can take a while. $Next" "There was no half-installed update to undo, or it couldn't be undone. Try 5." }
    '5' { & "X:\Unbrick\ScanAndFix\fixers\undo\undo.ps1" -Windows "$w\Windows" }
    '6' { if (MayChange $w 'boot') { $a = "$(Read-Host '  Type ON or OFF')".Trim(); $b = OpenBootPart $w   # /store: that Windows' own settings, not this stick's
            if (-not $b) { Say $NoBoot }
            elseif ($a -eq 'ON') { bcdedit /store $b.Bcd /set '{default}' safeboot minimal; Result $LASTEXITCODE 'Windows will start in Safe Mode every time until you switch it off here.' "Safe Mode couldn't be switched on. Try 1 first." }
            elseif ($a -eq 'OFF') { bcdedit /store $b.Bcd /deletevalue '{default}' safeboot; Result $LASTEXITCODE 'Safe Mode is off. Windows will start normally.' 'Safe Mode was already off.' }
            else { Say 'Nothing was changed.' }
            if ($b) { CloseBootPart $b } } }
    '7' { VirusCheck $w }
    { $_ -in 'O','o' } { & "X:\Unbrick\ScanAndFix\outbreak-pe.ps1" -Windows $w }
    { $_ -in 'T','t' } { & "X:\Unbrick\ScanAndFix\thirdparty.ps1" }
    { $_ -in 'N','n' } { $nd = NetDriversDir
            if (-not $nd) { Say 'The network driver pack is not on this stick. On a computer that works, open Unbrick and use "No internet after reinstall" to add it. Until then, a phone plugged in by USB can share its internet.' }
            else {
              # unpack any package the fetcher had to leave as .cab, then add the whole pack: Windows picks the matching one at start-up
              Get-ChildItem $nd -Recurse -Filter *.cab | ForEach-Object { if (-not (Get-ChildItem $_.DirectoryName -Filter *.inf)) { expand -F:* $_.FullName $_.DirectoryName | Out-Null } }
              Say "Adding the network drivers from $nd to $w ..."
              Dism /Image:"$w\" /Add-Driver /Driver:"$nd" /Recurse
              Result $LASTEXITCODE 'Done. Start Windows normally: Wi-Fi or Ethernet should work on first start. If not, use phone USB tethering.' 'Not every driver could be added. Start Windows and see if Wi-Fi or Ethernet works. If not, use phone USB tethering.' } }
    '8' { cmd }
    '9' { wpeutil reboot }
  }
  Read-Host "`n  Press Enter to go back" | Out-Null
}
