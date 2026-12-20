# Ransomware check and recovery (Windows). Run as admin from the stick.
#   -Mode scan  : only look (default)
#   -Mode auto  : also turn on Windows' ransomware shield and carve deleted originals to the stick
# Strong ransomware encryption can't be broken without the key. This recovers files the other ways:
# free official decryptors, Windows Previous Versions, deleted originals, cloud history and backups.
param([ValidateSet('auto','scan','ask')][string]$Mode = 'scan', [string]$Report)
$Stick = Split-Path -Parent $PSScriptRoot
if (-not $Report) { $Report = Join-Path $Stick "Reports\$env:COMPUTERNAME-$(Get-Date -Format yyyy-MM-dd_HHmm)-ransomware.txt" }
function Say($t) { Write-Host $t; Add-Content -Path $Report -Value $t }
function Ask($q) { if ($Mode -eq 'auto') { return $true } if ($Mode -eq 'scan') { return $false } (Read-Host "$q [y/N]") -match '^[yY]' }

Say "`n[ransomware] Looking for signs of file encryption"
$roots = @("$env:SystemDrive\Users") + (Get-PSDrive -PSProvider FileSystem | Where-Object { $_.Root -ne "$env:SystemDrive\" -and $_.Used -gt 0 } | ForEach-Object Root)
$normal = '\.(txt|docx?|xlsx?|pptx?|pdf|jpe?g|png|gif|mp[34]|mov|zip|exe|dll|lnk|ini|log|json|xml|html?|csv|tmp|dat|db|sys|msi|cab|py|js|css|ps1|bat|ico|svg|webp|heic|mkv|avi|wav|rtf|odt|md)$'
$files = Get-ChildItem $roots -Recurse -File -ErrorAction SilentlyContinue | Where-Object { $_.LastWriteTime -gt (Get-Date).AddDays(-30) }
$odd = $files | Where-Object { $_.Name -notmatch $normal -and $_.Extension.Length -ge 4 } | Group-Object Extension | Where-Object Count -ge 50 | Sort-Object Count -Descending
$notes = $files | Where-Object { $_.Name -match '(readme|decrypt|restore|recover|how.?to|ransom|_help|instructions).*\.(txt|html?|hta)$' } | Group-Object Name | Where-Object Count -ge 3
if (-not $odd -and -not $notes) { Say "  No signs of ransomware."; return }

Say "  WARNING: this looks like ransomware."
$odd   | Select-Object -First 5 | ForEach-Object { Say ("  {0} recent files now end in '{1}'" -f $_.Count, $_.Name) }
$notes | Select-Object -First 5 | ForEach-Object { Say ("  ransom note '{0}' appears in {1} folders" -f $_.Name, $_.Count) }
Say "  1) Unplug this PC from the network now. Don't pay, and don't delete the encrypted files (a decryptor may need them)."

Say "`n  2) Identify it and get a FREE official decryptor (from another device):"
Say "     https://www.nomoreransom.org/crypto-sheriff.php   upload the ransom note and one encrypted file"
Say "     https://id-ransomware.malwarehunterteam.com       names the ransomware family"

Say "`n  3) Windows Previous Versions (shadow copies)"
$shadows = Get-CimInstance Win32_ShadowCopy -ErrorAction SilentlyContinue
if ($shadows) {
  $shadows | ForEach-Object { Say ("     copy from {0} of {1}" -f $_.InstallDate, $_.VolumeName) }
  Say "     Right-click a folder > Properties > Previous Versions to restore files from before the attack."
} else { Say "     none left (most ransomware deletes them)" }

Say "`n  4) Deleted originals. Ransomware often encrypts a COPY and deletes the original, which can come back."
$pr = Join-Path $Stick 'Tools\Windows\testdisk\testdisk-7.2\photorec_win.exe'
if ((Test-Path $pr) -and (Ask "     Carve deleted documents and photos from $env:SystemDrive to the stick now? (slow)")) {
  $out = Join-Path $Stick "Recovered\$env:COMPUTERNAME-ransomware"; New-Item -ItemType Directory -Force $out | Out-Null
  & $pr /log /d "$out\f" /cmd "\\.\$($env:SystemDrive)" "options,paranoid,fileopt,everything,disable,doc,enable,xls,enable,pdf,enable,jpg,enable,png,enable,zip,enable,mov,enable,mp4,enable,search"
  Say "     recovered files are in $out"
} else { Say "     run 'Recover deleted files' from the menu, saving to the stick (never to this PC)" }

Say "`n  5) Cloud and backups: OneDrive (Settings > Backup > Restore your OneDrive), Google Drive and Dropbox keep"
Say "     30+ days of versions. Restore to a date before the attack. Also check the stick's Protected folder."

Say "`n  6) Stop it happening again"
if (Ask "     Turn on Windows' ransomware shield (Controlled Folder Access) and remove the infection with Defender?") {
  Set-MpPreference -EnableControlledFolderAccess Enabled; Say "     ransomware shield ON (Windows Security > Ransomware protection)"
  Start-MpScan -ScanType FullScan -AsJob | Out-Null; Say "     Defender full scan started in the background"
}
