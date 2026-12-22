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
  if ($w) { Say "Windows found on $w" } else { Say 'No Windows found (it may be locked with BitLocker: manage-bde -unlock C: -RecoveryPassword ...)' }
  Write-Host @"

  1  Fix Windows start-up (rebuild start-up files)
  2  Repair Windows system files (DISM + SFC, offline)
  3  Check and repair the disk (chkdsk)
  4  Undo a half-installed update
  5  Remove the most recent update
  6  Start in Safe Mode next time / switch it off
  N  Add Wi-Fi and Ethernet drivers to Windows (for 'no internet after reinstall')
  7  Full Unbrick scan (viruses, start-up items, drivers)
  O  Known outbreak fixes (CrowdStrike 2024 and other mass crashes)
  T  Third-party tools (file recovery, crash readers, virus scanners...)
  8  Command prompt
  9  Restart
"@
  $c = Read-Host '  Choose a number'
  switch ($c) {
    '1' { if ($w -and (MayChange $w 'boot')) { $b = OpenBootPart $w
            if ($b) { bcdboot "$w\Windows" /s $b.Drive /f $b.Firmware; CloseBootPart $b } else { Say $NoBoot } } }
    '2' { if ($w) { Dism /Image:"$w\" /Cleanup-Image /RestoreHealth; sfc /scannow /offbootdir="$w\" /offwindir="$w\Windows" } }
    '3' { if ($w -and (MayChange $w 'fs')) { chkdsk $w /f } }
    '4' { if ($w) { Dism /Image:"$w\" /Cleanup-Image /RevertPendingActions } }
    '5' { if ($w) { & "X:\Unbrick\ScanAndFix\fixers\undo\undo.ps1" -Windows "$w\Windows" } }
    '6' { if ($w -and (MayChange $w 'boot')) { $a = Read-Host '  Type ON or OFF'; $b = OpenBootPart $w   # /store: that Windows' own settings, not this stick's
            if (-not $b) { Say $NoBoot }
            elseif ($a -eq 'ON') { bcdedit /store $b.Bcd /set '{default}' safeboot minimal } elseif ($a -eq 'OFF') { bcdedit /store $b.Bcd /deletevalue '{default}' safeboot }
            if ($b) { CloseBootPart $b } } }
    '7' { & "X:\Unbrick\ScanAndFix\windows-scan-fix.ps1" -Mode auto }
    { $_ -in 'O','o' } { if ($w) { & "X:\Unbrick\ScanAndFix\outbreak-pe.ps1" -Windows $w } }
    { $_ -in 'T','t' } { & "X:\Unbrick\ScanAndFix\thirdparty.ps1" }
    { $_ -in 'N','n' } { $nd = NetDriversDir
            if (-not $w) { Say 'No Windows found.' }
            elseif (-not $nd) { Say 'The network driver pack is not on this stick. Prepare it on any computer: python3 netdrivers-fetch.py' }
            else {
              # unpack any package the fetcher had to leave as .cab, then add the whole pack: Windows picks the matching one at start-up
              Get-ChildItem $nd -Recurse -Filter *.cab | ForEach-Object { if (-not (Get-ChildItem $_.DirectoryName -Filter *.inf)) { expand -F:* $_.FullName $_.DirectoryName | Out-Null } }
              Say "Adding the network drivers from $nd to $w ..."
              Dism /Image:"$w\" /Add-Driver /Driver:"$nd" /Recurse
              Say 'Done. Start Windows normally: Wi-Fi or Ethernet should work on first start. If not, use phone USB tethering.' } }
    '8' { cmd }
    '9' { wpeutil reboot }
  }
  Read-Host "`n  Press Enter to go back" | Out-Null
}
