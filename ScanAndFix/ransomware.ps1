# Ransomware check and recovery (Windows). Run as admin from the stick.
#   -Mode scan : only look (default)
#   -Mode ask  : look, and ask before recovering deleted originals or switching on the ransomware shield
#   -Mode auto : also switch on Windows' ransomware shield and carve deleted originals to the stick (an hour at most)
# Strong ransomware encryption can't be broken without the key. This recovers files the other ways:
# free official decryptors, Windows Previous Versions, deleted originals, cloud history and backups.
# Nothing here changes or deletes your files: recovered copies go to the stick.
param([string]$Mode = 'scan', [string]$Report)
$ErrorActionPreference = 'Stop'
try { (Get-Process -Id $PID).PriorityClass = 'BelowNormal' } catch {}   # the PC stays usable while this runs
$Mode = "$Mode".Trim().ToLower(); if ($Mode -notin 'auto', 'scan', 'ask') { $Mode = 'scan' }
$Alone = -not $Report   # started by itself, not as one step of the full check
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
# Does a sample of these files look encrypted? Random all the way through, and either no shared opening bytes (every real
# format has them) or the new ending was put after the old one (photo.jpg.locked): some ransomware adds its own opening bytes.
function Test-Encrypted($files) {
  $n = 0; $random = 0; $starts = @{}; $files = @($files)
  $renamed = @($files | Select-Object -First 60 | Where-Object { $_.Name -match '\.(docx?|xlsx?|pptx?|pdf|txt|csv|jpe?g|png|heic|mp[34]|mov|zip)\.[^.]+$' }).Count -ge 0.5 * [math]::Min(60, $files.Count)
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
  return ($n -ge 4 -and $random -ge 0.75 * $n -and ($renamed -or $starts.Count -gt $n / 2))
}
# A ransom note says so: "readme.txt" or "how to install.html" in a few folders is normal.
function Test-Note($f) {
  if ($f.Length -gt 1MB -or ([int]$f.Attributes -band 0x441000)) { return $false }
  try { $t = [IO.File]::ReadAllText($f.FullName) -replace "`0", '' } catch { return $false }
  return ($t -match '(?s)(your|all).{0,40}(files|data|documents|network|computers?).{0,120}(encrypted|locked|stolen|prior to encryption)' -and $t -match '(?i)\.onion|tor browser|bitcoin|\bbtc\b|monero|ransom|decrypt(or|ion|er)')
}
# Ordinary files can have the note's name too, so the newest 100 are read, not just any one.
function Count-Notes($files) { @($files | Sort-Object LastWriteTime -Descending | Select-Object -First 100 | Where-Object { Test-Note $_ }).Count }
function Recovered-Files { Get-ChildItem -LiteralPath $out -Recurse -File -ErrorAction SilentlyContinue | Where-Object { $_.Name -notin 'photorec.log', 'photorec.se2', 'report.xml' } }
function Stick-Free { try { [double](Get-CimInstance Win32_LogicalDisk -Filter ("DeviceID='{0}'" -f $saveRoot.TrimEnd('\'))).FreeSpace } catch { 0 } }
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
  $normal = '\.(txt|docx?|docm|xlsx?|xlsm|pptx?|pdf|odt|ods|odp|rtf|md|one|pst|ost|epub|jpe?g|png|gif|bmp|tiff?|heic|webp|svg|ico|raw|dng|cr2|cr3|nef|arw|raf|psd|ai|eps|mp[34]|m4a|m4v|aac|flac|ogg|opus|wav|wma|wmv|mov|mkv|avi|webm|3gp|zip|7z|rar|gz|tar|iso|img|exe|dll|lnk|url|ini|log|json|xml|html?|css|js|ts|py|ps1|bat|cmd|csv|tmp|dat|db|sqlite|sys|msi|cab|etl|bak|vhdx?|bz2|xz|zst|lz4|lzma|br|jxl|avif|hif|m2?ts|bin|data|pak|blob|p7[ms]|gpg|pgp|age|kdbx|c9[rs]|crypt1\d)$'   # the last few: files people encrypt on purpose
  $noteName = '(read.?me|crypt|restor|recover|unlock|how.?to|ransom|help|instruction).*\.(txt|html?|hta)$'
  $cut = (Get-Date).AddDays(-30); $limit = 400000; $seen = 0; $clock = [Diagnostics.Stopwatch]::StartNew()
  $byEnd = @{}; $byNote = @{}   # recent files grouped by ending and by note name
  $stack = New-Object System.Collections.Stack
  [array]::Reverse($roots)   # the last one put on the stack is looked at first: people's own folders
  foreach ($r in $roots) { if (Test-Path -LiteralPath $r) { $stack.Push((New-Object IO.DirectoryInfo $r)) } }
  while ($stack.Count -gt 0 -and $seen -lt $limit -and $clock.Elapsed.TotalMinutes -lt 5) {
    $dir = $stack.Pop()
    try { $kids = $dir.GetFileSystemInfos() } catch { continue }
    foreach ($k in $kids) {
      if (($k.Attributes -band [IO.FileAttributes]::ReparsePoint) -and $k.LinkType -in 'Junction', 'SymbolicLink') { continue }   # OneDrive files carry this mark too
      if ($k -is [IO.DirectoryInfo]) { if ($k.Name -notmatch $skip) { $stack.Push($k) }; continue }
      $seen++
      if ($k.LastWriteTime -le $cut) { continue }
      if ($k.Name -match $noteName) { if (-not $byNote[$k.Name]) { $byNote[$k.Name] = New-Object System.Collections.ArrayList }; [void]$byNote[$k.Name].Add($k) }
      elseif ($k.Extension.Length -ge 4 -and $k.Name -notmatch $normal) { if (-not $byEnd[$k.Extension]) { $byEnd[$k.Extension] = New-Object System.Collections.ArrayList }; [void]$byEnd[$k.Extension].Add($k) }
    }
  }
  $odd = @($byEnd.GetEnumerator() | Where-Object { $_.Value.Count -ge 50 -and (Test-Encrypted $_.Value) } | ForEach-Object { New-Object psobject -Property @{ Name = $_.Key; Count = $_.Value.Count } } | Sort-Object Count -Descending)
  $notes = @($byNote.GetEnumerator() | Where-Object { $_.Value.Count -ge 3 } | ForEach-Object { New-Object psobject -Property @{ Name = $_.Key; Count = (Count-Notes $_.Value) } } | Where-Object Count -ge 3 | Sort-Object Count -Descending)
  if (-not $odd -and -not $notes) {
    Say "  No signs of ransomware$(if ($stack.Count) { " in the first $seen files (there are more than this quick check looks at)" })."
    if ($Alone) { Say "Result: no sign of locked files among those changed in the last 30 days. If some won't open, use Unlock in Unbrick." }
    return
  }

  Say "  $(Now) ALERT this looks like ransomware."
  $odd   | Select-Object -First 5 | ForEach-Object { Say ("  {0} recent files now end in '{1}'" -f $_.Count, $_.Name) }
  $notes | Select-Object -First 5 | ForEach-Object { Say ("  ransom note '{0}' appears in {1} folders" -f $_.Name, $(if ($_.Count -ge 100) { '100 or more' } else { $_.Count })) }
  Say "  1) Do this now: unplug this PC from the network and switch its Wi-Fi off. Don't pay, and don't delete the locked files: a free unlocker may need them."

  Say "`n  2) Stop it going further"
  $mp = $null; try { $mp = Get-MpComputerStatus -ErrorAction Stop } catch {}
  if (-not $mp -or -not $mp.AntivirusEnabled) { Say "     Microsoft Defender is off on this PC (another antivirus may be in charge). Run a full scan with that antivirus now." }
  elseif (Ask "     Turn on Windows' ransomware shield (Controlled Folder Access) and start a full Defender scan?") {
    try { Set-MpPreference -EnableControlledFolderAccess Enabled; if ([int](Get-MpPreference).EnableControlledFolderAccess -ne 1) { throw 'not on' }; Say "     $(Now) FIXED ransomware shield switched on (to change it: Windows Security > Ransomware protection)" }
    catch { Say "     The ransomware shield could not be switched on (Tamper Protection or a company policy may block it). Turn it on in Windows Security > Ransomware protection." }
    $mpc = Join-Path $env:ProgramFiles 'Windows Defender\MpCmdRun.exe'
    try { Start-Process -FilePath $mpc -ArgumentList '-Scan', '-ScanType', '2' -WindowStyle Hidden; Say "     Defender full scan started in the background (it keeps running after this window closes)" }
    catch { Say "     Start a full scan yourself: Windows Security > Virus & threat protection > Scan options > Full scan." }
  } else { Say "     In Windows Security > Virus & threat protection: turn on Ransomware protection, then run a full scan (Scan options)." }

  Say "`n  3) Find out which ransomware it is, and get a free official unlocker if there is one (use another device):"
  Say "     https://www.nomoreransom.org/crypto-sheriff.php   upload the ransom note and one locked file"
  Say "     https://id-ransomware.malwarehunterteam.com       names the ransomware"

  Say "`n  4) Older copies kept by Windows (Previous Versions)"
  $shadows = @(); try { $shadows = @(Get-CimInstance Win32_ShadowCopy -ErrorAction Stop) } catch {}
  if ($shadows) {
    $shadows | Sort-Object InstallDate -Descending | Select-Object -First 5 | ForEach-Object { Say ("     copy from {0:yyyy-MM-dd HH:mm}" -f $_.InstallDate) }
    Say "     Right-click a folder > Properties > Previous Versions to restore files from before the attack."
  } else { Say "     none left (most ransomware deletes them)" }

  Say "`n  5) Cloud and backups: OneDrive (Settings > Backup > Restore your OneDrive), Google Drive and Dropbox keep"
  Say "     30 days of versions or more. Restore to a date before the attack. Also check the stick's Protected folder."

  # last, because it is slow: everything a person can do meanwhile is already on the screen
  Say "`n  6) Deleted originals. Ransomware often locks a COPY and deletes the original, which can come back."
  $pr = Join-Path $Stick 'Tools\Windows\testdisk\testdisk-7.2\photorec_win.exe'; $out = Join-Path $Stick "Recovered\$env:COMPUTERNAME-ransomware"
  # when it starts by itself, Unbrick runs from a copy on this PC whose Recovered folder is a link to the stick
  $saveRoot = $stickRoot; try { $link = @((Get-Item -LiteralPath (Join-Path $Stick 'Recovered') -Force -ErrorAction Stop).Target)[0]; if ($link) { $saveRoot = [IO.Path]::GetPathRoot("$link") } } catch {}
  if ($saveRoot -eq "$env:SystemDrive\") { Say "     Unbrick is running from this PC's own disk, and saving there would overwrite the files you want back. Use the PC as little as possible and run Unbrick from the stick." }
  elseif (-not (Test-Path -LiteralPath $pr)) { Say "     The recovery program (PhotoRec) is not on this stick. Update the stick in Unbrick: Settings > Check the stick." }
  elseif (Recovered-Files) { Say "     Files recovered earlier are in $out. To search again, move that folder off the stick first." }
  elseif ((Stick-Free) -lt 2GB) { Say "     The stick has less than 2 GB free, too little to recover files onto. Free some space on it first." }
  elseif (Ask "     Search $env:SystemDrive for deleted documents and photos and save them on the stick now? (up to an hour; only reads this PC)") {
    New-Item -ItemType Directory -Force -Path $out | Out-Null
    try {
      Say "     searching (up to an hour)..."
      # freespace: only deleted files, not the ones still there. PhotoRec stops at the first file type it doesn't know, so only its own names.
      $what = 'options,paranoid,fileopt,everything,disable,doc,enable,pdf,enable,jpg,enable,png,enable,zip,enable,mov,enable,freespace,search'
      $p = Start-Process -FilePath $pr -ArgumentList "/log /d `"$out\f`" /cmd \\.\$env:SystemDrive $what" -WorkingDirectory $out -WindowStyle Hidden -PassThru
      $clock = [Diagnostics.Stopwatch]::StartNew(); $beat = 5; $why = ''
      try {
        while (-not $p.WaitForExit(5000)) {
          if ($clock.Elapsed.TotalMinutes -ge 60) { $why = 'after an hour' } elseif ((Stick-Free) -lt 1GB) { $why = 'because the stick is nearly full' }
          if ($why) { break }
          if ($clock.Elapsed.TotalMinutes -ge $beat) { Write-Host "     still searching: $beat minutes so far"; $beat += 5 }
        }
      } finally { try { if (-not $p.HasExited) { $p.Kill(); [void]$p.WaitForExit(10000) } } catch {} }
      $got = @(Recovered-Files).Count
      if ($got) { Say "     $(Now) FIXED $got recovered files are in $out" }
      if ($why) { Say "     It stopped $why, so there may be more. Deep Recovery in the Unbrick app can look further." }
      elseif (Select-String -LiteralPath "$out\photorec.log" -Pattern '^Total: ' -Quiet -ErrorAction SilentlyContinue) { if (-not $got) { Say "     Nothing could be recovered: Windows has already written over the deleted files." } }
      else { Say "     The search ended early, so there may be more. Deep Recovery in the Unbrick app can look further." }
    } catch { Say "     The search could not run. Deep Recovery in the Unbrick app looks for deleted files too." }
  } else { Say "     Deep Recovery in the Unbrick app can look for them. Save what it finds on the stick, never on this PC." }
  if ($Alone) { Say "`nResult: this looks like ransomware. Do this first: unplug this PC from the network, then follow the steps above in order." }
} catch {
  Say "  The ransomware check could not finish on this PC, so it stopped here. If your files won't open, unplug this PC from the network and use Unlock in Unbrick."
}
