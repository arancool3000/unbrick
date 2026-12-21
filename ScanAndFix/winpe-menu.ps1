# Unbrick Windows Recover menu (runs inside the Windows PE that build-winpe.ps1 makes).
# Works on the PC's installed Windows from outside, with Windows' own tools (bcdboot, DISM, chkdsk).
$ErrorActionPreference = 'Continue'
function Say($t) { Write-Host "  $t" }
function FindWindows {
  foreach ($d in (Get-PSDrive -PSProvider FileSystem | Where-Object { $_.Root -ne 'X:\' })) {
    if (Test-Path "$($d.Root)Windows\System32\config\SYSTEM") { return $d.Root.TrimEnd('\') } }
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
  7  Full Unbrick scan (viruses, start-up items, drivers)
  O  Known outbreak fixes (CrowdStrike 2024 and other mass crashes)
  T  Third-party tools (file recovery, crash readers, virus scanners...)
  8  Command prompt
  9  Restart
"@
  $c = Read-Host '  Choose a number'
  switch ($c) {
    '1' { if ($w) { $esp = (Get-Partition | Where-Object GptType -eq '{c12a7328-f81f-11d2-ba4b-00a0c93ec93b}' | Select-Object -First 1)
            if ($esp) { $esp | Add-PartitionAccessPath -AccessPath 'S:' -ErrorAction SilentlyContinue; bcdboot "$w\Windows" /s S: /f UEFI }
            else { bcdboot "$w\Windows" /f ALL } } }
    '2' { if ($w) { Dism /Image:"$w\" /Cleanup-Image /RestoreHealth; sfc /scannow /offbootdir="$w\" /offwindir="$w\Windows" } }
    '3' { if ($w) { chkdsk $w /f } }
    '4' { if ($w) { Dism /Image:"$w\" /Cleanup-Image /RevertPendingActions } }
    '5' { if ($w) { & "X:\Unbrick\ScanAndFix\fixers\undo\undo.ps1" -Windows "$w\Windows" } }
    '6' { $a = Read-Host '  Type ON or OFF'; if ($a -eq 'ON') { bcdedit /set '{default}' safeboot minimal } elseif ($a -eq 'OFF') { bcdedit /deletevalue '{default}' safeboot } }
    '7' { & "X:\Unbrick\ScanAndFix\windows-scan-fix.ps1" -Mode auto }
    { $_ -in 'O','o' } { if ($w) { & "X:\Unbrick\ScanAndFix\outbreak-pe.ps1" -Windows $w } }
    { $_ -in 'T','t' } { & "X:\Unbrick\ScanAndFix\thirdparty.ps1" }
    '8' { cmd }
    '9' { wpeutil reboot }
  }
  Read-Host "`n  Press Enter to go back" | Out-Null
}
