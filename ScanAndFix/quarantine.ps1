# Quarantine one flagged file: analyse it, lock a copy in an encrypted 7z archive (password: infected),
# then deal with the live copy:
#   ask  : delete it only if you say yes
#   auto : never deleted; renamed to <name>.unbrick-quarantined so it can't run (rename it back to undo).
#          Signed programs and guesses are left alone: ClamAV alone is weak evidence there, and Defender looks next
#   Mailboxes and disk images are never touched: one bad item inside doesn't make the rest worth losing
#   scan : analysed only, nothing changed
# The archive can't run and won't trip other scanners. Called by windows-scan-fix.ps1.
param([string]$File, [string]$Signature, [string]$QDir, [string]$Report, [string]$Mode = $env:MODE, [switch]$Brief)
$ErrorActionPreference = 'Stop'
$Mode = "$Mode".Trim().ToLower(); if ($Mode -notin 'auto', 'scan', 'ask') { $Mode = 'ask' }
if (-not $Report) { $Report = Join-Path $env:TEMP 'unbrick-quarantine.txt' }
function Say([string]$t) { Write-Host $t; try { Add-Content -LiteralPath $Report -Value $t -Encoding UTF8 } catch {} }
function Info([string]$t) { if (-not $Brief) { Say $t } }
function Now { Get-Date -Format 'HH:mm:ss' }

try {
  if (-not $File) { Say "    (no file given)"; return }
  $item = Get-Item -LiteralPath $File -Force -ErrorAction SilentlyContinue
  if (-not $item) {   # the scanner's output may have garbled accented letters in the name: try the usual encodings
    foreach ($enc in [Text.Encoding]::UTF8, [Text.Encoding]::Default) {
      try { $t = $enc.GetString([Console]::OutputEncoding.GetBytes($File)); $item = Get-Item -LiteralPath $t -Force -ErrorAction Stop; $File = $t; break } catch {}
    }
  }
  if (-not $item) { Say "    this file could not be found under that name: it is already gone, or its name has unusual letters. Not quarantined."; return }
  if ($item.PSIsContainer) { Say "    (this is a folder, so it was left in place)"; return }
  if ($item.Name -like '*.unbrick-quarantined*') { Say "    already quarantined by an earlier scan: it can't run"; return }

  # --- analyse (read-only) ---
  $hash = '?'; try { $hash = (Get-FileHash -LiteralPath $File -Algorithm SHA256).Hash } catch {}
  $type = 'other'; $sig = $null
  try {
    $fs = [IO.File]::Open($File, [IO.FileMode]::Open, [IO.FileAccess]::Read, ([IO.FileShare]::ReadWrite -bor [IO.FileShare]::Delete))
    try { $b = New-Object byte[] 2; $n = $fs.Read($b, 0, 2) } finally { $fs.Close() }
    if ($n -eq 2 -and $b[0] -eq 0x4D -and $b[1] -eq 0x5A) { $type = 'Windows program (EXE/DLL)' }
  } catch { $type = 'unknown (file is locked)' }
  Info "    analysis: $type, $([math]::Round($item.Length / 1KB)) KB, SHA256 $hash"
  try { $sig = Get-AuthenticodeSignature -LiteralPath $File; if ($sig.SignerCertificate) { Info "    signed by: $($sig.SignerCertificate.Subject) ($($sig.Status))" } else { Info "    not digitally signed" } } catch {}
  Info "    created $($item.CreationTime), modified $($item.LastWriteTime)"
  if ($hash -ne '?') { Info "    look it up: https://www.virustotal.com/gui/file/$hash" }
  if ($Mode -eq 'scan') { Say "    (scan only: not quarantined, left in place)"; return }
  if ($item.Name -match '\.(pst|ost|nst|dbx|mbox|mbx|edb|vhdx?|vmdk|vdi|qcow2|wim)$' -or $item.FullName -match '\\(Thunderbird|Postbox)\\Profiles\\.*\\(Imap)?Mail\\') {
    Say "    this is a mailbox or a disk image, so it was left in place: moving it could lose everything else in it. Delete the bad message or file from inside it."; return
  }
  if ($Mode -eq 'auto' -and ($Signature -match '^(Heuristics|PUA)\.' -or ($sig -and "$($sig.Status)" -eq 'Valid'))) {
    Say "    left in place: $(if ($Signature -match '^(Heuristics|PUA)\.') { 'this is only a guess by the scanner' } else { 'it is signed by a known publisher, so this may be a false alarm' }). Look it up, or run again in ask mode to remove it."; return
  }

  # --- lock a copy in the quarantine archive ---
  if (-not $QDir) { $QDir = Join-Path (Split-Path -Parent $PSScriptRoot) "Quarantine\$env:COMPUTERNAME" }
  try { New-Item -ItemType Directory -Force -Path $QDir | Out-Null } catch { Say "    could not write to the stick's Quarantine folder (full or read-only), so the file was left in place."; return }
  $key = if ($hash -ne '?') { $hash.Substring(0, 16) } else { 'file-' + (Get-Date -Format 'HHmmss') }
  $zip = Join-Path $QDir "$key.7z"
  $sevenZip = Join-Path (Split-Path -Parent $PSScriptRoot) 'Tools\Windows\7zr.exe'
  $locked = $false
  if (Test-Path -LiteralPath $sevenZip) {
    $old = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
    try { & $sevenZip a -t7z -pinfected -mhe=on -y '--' $zip $File 2>&1 | Out-Null; $locked = ($LASTEXITCODE -eq 0) } catch {} finally { $ErrorActionPreference = $old }
  } else {
    $zip = Join-Path $QDir "$key.zip"
    try { Compress-Archive -LiteralPath $File -DestinationPath $zip -Force; $locked = $true; Say "    (7zr.exe is missing from the stick: this zip is NOT encrypted, so don't open it)" } catch {}
  }
  if (-not $locked -or -not (Test-Path -LiteralPath $zip)) {
    Say "    could not copy it into quarantine (it may be in use). Left in place: Microsoft Defender or a restart and re-scan can deal with it."
    return
  }
  Say "    locked in quarantine: $zip"

  # --- the live copy ---
  if ($Mode -eq 'auto') {
    $new = "$($item.Name).unbrick-quarantined"; if (Test-Path -LiteralPath (Join-Path $item.DirectoryName $new)) { $new += "-$(Get-Date -Format yyyyMMdd-HHmmss)" }
    try { Rename-Item -LiteralPath $File -NewName $new; Say "    $(Now) FIXED renamed to $new so it can't run (not deleted: rename it back to undo)" }
    catch { Say "    could not rename it (it may be running). Left in place: restart and scan again." }
    return
  }
  $del = $false
  if (-not [Console]::IsInputRedirected) { try { $del = (Read-Host "    Delete the original now? A safe copy stays in quarantine. [y/N]") -match '^\s*[yY]' } catch {} }
  if (-not $del) { Say "    original left in place"; return }
  try { Remove-Item -LiteralPath $File -Force; Say "    $(Now) FIXED original deleted (safe copy kept in quarantine)" }
  catch { Say "    could not delete it (it may be running). Restart the PC and scan again, or let Microsoft Defender remove it." }
} catch {
  Say "    something went wrong while quarantining this file, so it was left untouched."
}
