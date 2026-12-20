# Quarantine one flagged file: analyse it, lock it in an encrypted 7z archive (password: infected),
# then remove the live copy only if you say so. The zip can't run and won't trip other scanners.
param([string]$File, [string]$Signature, [string]$QDir, [string]$Report)
function Say($t) { Write-Host $t; Add-Content -Path $Report -Value $t }
$item = Get-Item -LiteralPath $File -ErrorAction SilentlyContinue
if (-not $item) { Say "    (file already gone)"; return }
$hash = (Get-FileHash -LiteralPath $File -Algorithm SHA256).Hash
$sig  = Get-AuthenticodeSignature -LiteralPath $File
$head = [System.IO.File]::ReadAllBytes($File) | Select-Object -First 2
$type = if ($head[0] -eq 0x4D -and $head[1] -eq 0x5A) { 'Windows program (EXE/DLL)' } else { 'other' }
Say "    analysis: $type, $([math]::Round($item.Length/1KB)) KB, SHA256 $hash"
Say "    signed by: $($sig.SignerCertificate.Subject) ($($sig.Status))"
Say "    created $($item.CreationTime), modified $($item.LastWriteTime)"
Say "    look it up: https://www.virustotal.com/gui/file/$hash"
$sevenZip = Join-Path (Split-Path -Parent $PSScriptRoot) 'Tools\Windows\7zr.exe'
$zip = Join-Path $QDir ("{0}.7z" -f $hash.Substring(0,16))
if (Test-Path $sevenZip) { & $sevenZip a -pinfected -mhe=on $zip $File | Out-Null }
else { $zip = $zip -replace '\.7z$','.zip'; Compress-Archive -LiteralPath $File -DestinationPath $zip; Say "    (7zr.exe missing: zip is NOT encrypted)" }
Say "    locked in quarantine: $zip"
if ($env:MODE -eq 'scan') { Remove-Item -LiteralPath $zip -Force; Say "    (scan only: left in place)"; return }
$del = if ($env:MODE -eq 'auto') { Say "    (automatic: original removed, safe copy kept in quarantine)"; $true } else { (Read-Host "    Delete the original now? [y/N]") -match '^[yY]' }
if ($del) { Remove-Item -LiteralPath $File -Force; Say "    original deleted" }
else { Say "    original left in place" }
