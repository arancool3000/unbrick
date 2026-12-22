# Ransomware check and recovery (Windows). Run as admin from the stick.
#   -Mode scan : only look (default)
#   -Mode ask  : look, and ask before recovering deleted originals or switching on the ransomware shield
#   -Mode auto : also switch on Windows' ransomware shield and carve deleted originals to the stick
# Strong ransomware encryption can't be broken without the key. This recovers files the other ways:
# free official decryptors, Windows Previous Versions, deleted originals, cloud history and backups.
# Nothing here changes or deletes your files: recovered copies go to the stick.
param([string]$Mode = 'scan', [string]$Report)
$ErrorActionPreference = 'Stop'
try { (Get-Process -Id $PID).PriorityClass = 'BelowNormal' } catch {}   # the PC stays usable while this runs
$Mode = "$Mode".Trim().ToLower(); if ($Mode -notin 'auto', 'scan', 'ask') { $Mode = 'scan' }
$Stick = Split-Path -Parent $PSScriptRoot
if (-not $Report) {
  $Report = Join-Path $env:TEMP "unbrick-ransomware.txt"
  try { $d = Join-Path $Stick 'Reports'; New-Item -ItemType Directory -Force -Path $d | Out-Null; $Report = Join-Path $d "$env:COMPUTERNAME-$(Get-Date -Format yyyy-MM-dd_HHmm)-ransomware.txt" } catch {}
}
function Say([string]$t) { Write-Host $t; try { Add-Content -LiteralPath $Report -Value $t -Encoding UTF8 } catch {} }
function Now { Get-Date -Format 'HH:mm:ss' }
function Ask([string]$q) {
  if ($Mode -eq 'auto') { Say "$q -> yes (automatic)"; return $true }
  if ($Mode -eq 'scan' -or [Console]::IsInputRedirected) { return $false }
  try { return ((Read-Host "$q [y/N]") -match '^\s*[yY]') } catch { return $false }
}
# Does a sample of these files look encrypted? Random all the way through, and no shared opening bytes (every real format has them).
function Test-Encrypted($files) {
  $n = 0; $random = 0; $starts = @{}
  foreach ($f in @($files | Where-Object { $_.Length -ge 4096 -and -not ([int]$_.Attributes -band 0x441000) } | Select-Object -First 60 | Get-Random -Count 12)) {   # online-only cloud files aren't opened
    try {
      $b = New-Object byte[] 4096
      $fs = [IO.File]::Open($f.FullName, [IO.FileMode]::Open, [IO.FileAccess]::Read, ([IO.FileShare]::ReadWrite -bor [IO.FileShare]::Delete))
      try { $got = $fs.Read($b, 0, 4096) } finally { $fs.Close() }
    } catch { continue }
    if ($got -lt 4096) { continue }
    $c = New-Object int[] 256; foreach ($x in $b) { $c[$x]++ }
    $h = 0.0; foreach ($k in $c) { if ($k) { $p = $k / 4096; $h -= $p * [math]::Log($p, 2) } }
    $n++; if ($h -gt 7.8) { $random++ }
    $starts["$($b[0]),$($b[1]),$($b[2])"] = 1
  }
  return ($n -ge 4 -and $random -ge 0.75 * $n -and $starts.Count -gt $n / 2)
}
# A ransom note says so: "readme.txt" or "how to install.html" in a few folders is normal.
function Test-Note($f) {
  if ($f.Length -gt 1MB -or ([int]$f.Attributes -band 0x441000)) { return $false }
  try { $t = [IO.File]::ReadAllText($f.FullName) -replace "`0", '' } catch { return $false }
  return ($t -match '(?s)(your|all).{0,40}(files|data|documents|network|computers?).{0,120}(encrypted|locked|stolen)' -and $t -match '(?i)\.onion|tor browser|bitcoin|\bbtc\b|monero|ransom|decrypt(or|ion|er)')
}
$isAdmin = $false
try { $isAdmin = (New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator) } catch {}
if (-not $isAdmin) {
  Write-Host "The ransomware check needs administrator rights. Start it from the Repair Stick menu and choose Yes when Windows asks."; exit 1
}

try {
  Say "`n[ransomware] Looking for signs of file encryption"
  # Where people's files are: every user folder and every other local hard drive, but not the stick itself
  # and not Windows / program / cache folders (they change all the time and would cause false alarms).
  $stickRoot = [IO.Path]::GetPathRoot($Stick)
  $roots = @("$env:SystemDrive\Users")
  try { $roots += @(Get-CimInstance Win32_LogicalDisk -Filter 'DriveType=3' | ForEach-Object { "$($_.DeviceID)\" } | Where-Object { $_ -ne "$env:SystemDrive\" -and $_ -ne $stickRoot }) } catch {}
  $skip = '^(AppData|Application Data|Local Settings|Windows|Program Files|Program Files \(x86\)|ProgramData|\$Recycle\.Bin|System Volume Information|node_modules|\.git)$'
  $cut = (Get-Date).AddDays(-30); $limit = 400000; $seen = 0
  $files = New-Object System.Collections.Generic.List[System.IO.FileInfo]
  $stack = New-Object System.Collections.Stack
  foreach ($r in $roots) { if (Test-Path -LiteralPath $r) { $stack.Push((New-Object IO.DirectoryInfo $r)) } }
  while ($stack.Count -gt 0 -and $seen -lt $limit) {
    $dir = $stack.Pop()
    try { $kids = $dir.GetFileSystemInfos() } catch { continue }
    foreach ($k in $kids) {
      if (($k.Attributes -band [IO.FileAttributes]::ReparsePoint) -and $k.LinkType -in 'Junction', 'SymbolicLink') { continue }   # OneDrive files carry this mark too
      if ($k -is [IO.DirectoryInfo]) { if ($k.Name -notmatch $skip) { $stack.Push($k) }; continue }
      $seen++
      if ($k.LastWriteTime -gt $cut) { $files.Add($k) }
    }
  }
  $normal = '\.(txt|docx?|docm|xlsx?|xlsm|pptx?|pdf|odt|ods|odp|rtf|md|one|pst|ost|epub|jpe?g|png|gif|bmp|tiff?|heic|webp|svg|ico|raw|dng|cr2|cr3|nef|arw|raf|psd|ai|eps|mp[34]|m4a|m4v|aac|flac|ogg|opus|wav|wma|wmv|mov|mkv|avi|webm|3gp|zip|7z|rar|gz|tar|iso|img|exe|dll|lnk|url|ini|log|json|xml|html?|css|js|ts|py|ps1|bat|cmd|csv|tmp|dat|db|sqlite|sys|msi|cab|etl|bak|vhdx?|gpg|pgp|age|kdbx|c9[rs]|crypt1\d)$'   # the last few: files people encrypt on purpose
  $odd = @($files | Where-Object { $_.Extension.Length -ge 4 -and $_.Name -notmatch $normal } | Group-Object Extension | Where-Object Count -ge 50 | Sort-Object Count -Descending | Where-Object { Test-Encrypted $_.Group })
  $notes = @($files | Where-Object { $_.Name -match '(readme|decrypt|restore|recover|how.?to|ransom|_help|instructions).*\.(txt|html?|hta)$' } | Group-Object Name | Where-Object Count -ge 3 | Where-Object { Test-Note $_.Group[0] })
  if (-not $odd -and -not $notes) { Say "  No signs of ransomware$(if ($seen -ge $limit) { " in the first $limit files (there are more than this quick check looks at)" })."; return }

  Say "  $(Now) ALERT this looks like ransomware."
  $odd   | Select-Object -First 5 | ForEach-Object { Say ("  {0} recent files now end in '{1}'" -f $_.Count, $_.Name) }
  $notes | Select-Object -First 5 | ForEach-Object { Say ("  ransom note '{0}' appears in {1} folders" -f $_.Name, $_.Count) }
  Say "  1) Unplug this PC from the network now. Don't pay, and don't delete the encrypted files (a decryptor may need them)."

  Say "`n  2) Identify it and get a FREE official decryptor (from another device):"
  Say "     https://www.nomoreransom.org/crypto-sheriff.php   upload the ransom note and one encrypted file"
  Say "     https://id-ransomware.malwarehunterteam.com       names the ransomware family"

  Say "`n  3) Windows Previous Versions (shadow copies)"
  $shadows = @(); try { $shadows = @(Get-CimInstance Win32_ShadowCopy -ErrorAction Stop) } catch {}
  if ($shadows) {
    $shadows | Sort-Object InstallDate | ForEach-Object { Say ("     copy from {0:yyyy-MM-dd HH:mm}" -f $_.InstallDate) }
    Say "     Right-click a folder > Properties > Previous Versions to restore files from before the attack."
  } else { Say "     none left (most ransomware deletes them)" }

  Say "`n  4) Deleted originals. Ransomware often encrypts a COPY and deletes the original, which can come back."
  $pr = Join-Path $Stick 'Tools\Windows\testdisk\testdisk-7.2\photorec_win.exe'
  $stickFree = 0; try { $stickFree = [double](Get-CimInstance Win32_LogicalDisk -Filter ("DeviceID='{0}'" -f $stickRoot.TrimEnd('\'))).FreeSpace } catch {}
  if (-not (Test-Path -LiteralPath $pr)) { Say "     PhotoRec is not on the stick (run build.sh to add it)." }
  elseif ($stickFree -lt 2GB) { Say "     The stick has less than 2 GB free, too little to recover files onto. Free some space on it first." }
  elseif (Ask "     Carve deleted documents and photos from $env:SystemDrive to the stick now? (slow; only reads this PC)") {
    $out = Join-Path $Stick "Recovered\$env:COMPUTERNAME-ransomware"
    New-Item -ItemType Directory -Force -Path $out | Out-Null
    $old = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
    try {
      Push-Location $out   # PhotoRec writes its log to the current folder
      & $pr /log /d "$out\f" /cmd "\\.\$($env:SystemDrive)" 'options,paranoid,fileopt,everything,disable,doc,enable,xls,enable,pdf,enable,jpg,enable,png,enable,zip,enable,mov,enable,mp4,enable,search' 2>&1 | Out-Null
      $got = @(Get-ChildItem -LiteralPath $out -Recurse -File -ErrorAction SilentlyContinue | Where-Object { $_.Name -notin 'photorec.log', 'photorec.se2', 'report.xml' }).Count
      if ($got) { Say "     $(Now) FIXED $got recovered files are in $out" } else { Say "     PhotoRec finished but found nothing it could recover." }
    } catch { Say "     PhotoRec could not run. Use 'Recover deleted files' from the menu instead, saving to the stick." }
    finally { Pop-Location; $ErrorActionPreference = $old }
  } else { Say "     run 'Recover deleted files' from the menu, saving to the stick (never to this PC)" }

  Say "`n  5) Cloud and backups: OneDrive (Settings > Backup > Restore your OneDrive), Google Drive and Dropbox keep"
  Say "     30+ days of versions. Restore to a date before the attack. Also check the stick's Protected folder."

  Say "`n  6) Stop it happening again"
  $mp = $null; try { $mp = Get-MpComputerStatus -ErrorAction Stop } catch {}
  if (-not $mp -or -not $mp.AntivirusEnabled) { Say "     Microsoft Defender is off on this PC (another antivirus may be in charge). Run a full scan with that antivirus now." }
  elseif (Ask "     Turn on Windows' ransomware shield (Controlled Folder Access) and start a full Defender scan?") {
    try { Set-MpPreference -EnableControlledFolderAccess Enabled; if ([int](Get-MpPreference).EnableControlledFolderAccess -ne 1) { throw 'not on' }; Say "     $(Now) FIXED ransomware shield switched on (Windows Security > Ransomware protection)" }
    catch { Say "     The ransomware shield could not be switched on (Tamper Protection or a company policy may block it). Turn it on in Windows Security > Ransomware protection." }
    $mpc = Join-Path $env:ProgramFiles 'Windows Defender\MpCmdRun.exe'
    try { Start-Process -FilePath $mpc -ArgumentList '-Scan', '-ScanType', '2' -WindowStyle Hidden; Say "     Defender full scan started in the background (it keeps running after this window closes)" }
    catch { Say "     Start a full scan yourself: Windows Security > Virus & threat protection > Scan options > Full scan." }
  }
} catch {
  Say "  The ransomware check could not finish on this PC, so it stopped here. Nothing was changed."
}
