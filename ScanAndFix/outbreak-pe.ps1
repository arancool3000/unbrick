# Unbrick known outbreak fixes, for the Windows boot menu (WinPE has no Python).
# Reads the same recipes as outbreak.py (outbreaks\*.json). Here it checks file and minidump signs on the
# installed Windows and can run rename_file (to .unbrick-disabled, never deleted), revert_pending and
# uninstall_kb steps after you type FIX. Everything else is shown as steps. Undo: outbreak-pe.ps1 -Undo <id>
param([string]$Windows, [string]$Undo)
$ErrorActionPreference = 'Continue'
function Say($t) { Write-Host "  $t" }
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
if (-not $Windows) { foreach ($d in (Get-PSDrive -PSProvider FileSystem | Where-Object { $_.Root -ne 'X:\' })) {
  if (Test-Path "$($d.Root)Windows\System32\config\SYSTEM") { $Windows = $d.Root.TrimEnd('\'); break } } }
if (-not $Windows) { Say 'No Windows found. If it is BitLocker-locked: manage-bde -unlock C: -RecoveryPassword <48-digit key>'; return }
$state = Join-Path $Windows 'unbrick-outbreak-undo.txt'
function MapPath($p) { Join-Path $Windows (($p -replace '^[A-Za-z]:\\', '') -replace '\\', [IO.Path]::DirectorySeparatorChar) }
function AsUtc($v) { if ($v -is [datetime]) { return $v.ToUniversalTime() }   # ConvertFrom-Json may already have parsed it
  return [datetime]::Parse($v, [Globalization.CultureInfo]::InvariantCulture, [Globalization.DateTimeStyles]::AdjustToUniversal) }
function InRange($f, $r) { if (-not $r) { return $true }; $t = $f.LastWriteTimeUtc
  return ($t -ge (AsUtc $r[0])) -and ($t -le (AsUtc $r[1])) }
function BugChecks { $codes = @(); foreach ($f in (Get-ChildItem (MapPath 'C:\Windows\Minidump\*.dmp') -ErrorAction SilentlyContinue)) {
    try { $b = [IO.File]::ReadAllBytes($f.FullName)[0..0x3f]; $sig = [Text.Encoding]::ASCII.GetString($b[0..7])
      if ($sig -eq 'PAGEDU64') { $codes += [BitConverter]::ToUInt32($b, 0x38) } elseif ($sig -eq 'PAGEDUMP') { $codes += [BitConverter]::ToUInt32($b, 0x28) } } catch {} }
  return $codes }
function Test-Check($c) {   # $true / $false / $null (can't tell here)
  switch ($c.type) {
    'all' { $r = @($c.checks | ForEach-Object { Test-Check $_ }); if ($r -contains $false) { return $false }; if ($r -contains $null) { return $null }; return $true }
    'any' { $r = @($c.checks | ForEach-Object { Test-Check $_ }); if ($r -contains $true) { return $true }; if ($r -contains $null) { return $null }; return $false }
    'os' { return ($c.is -eq 'windows') }
    { $_ -in 'file_glob','path_exists' } { if ($c.path -notmatch '^[A-Za-z]:') { return $false }
      return [bool](Get-ChildItem (MapPath $c.path) -ErrorAction SilentlyContinue | Where-Object { $_.Name -notlike '*.unbrick-disabled' -and (InRange $_ $c.mtime_utc_range) }) }
    'driver_present' { return (Test-Path (MapPath "C:\Windows\System32\drivers\$($c.name)")) }
    'kb_installed' { return [bool](Get-ChildItem (MapPath "C:\Windows\servicing\Packages\*$($c.kb)*.mum") -ErrorAction SilentlyContinue) }
    'bugcheck' { $have = BugChecks; foreach ($x in $c.codes) { if ($have -contains [uint32]$x) { return $true } }; return $false }
    { $_ -in 'windows_build','service_present' } { return $null }   # only a running Windows can say
    default { return $false } } }   # phones, routers, Mac and Linux are checked by outbreak.py, not here
if ($Undo) {
  if (-not (Get-Content $state -ErrorAction SilentlyContinue | Where-Object { ($_ -split '\|')[0] -eq $Undo })) { Say "Nothing to undo for $Undo on $Windows."; return }
  $left = @()
  foreach ($l in (Get-Content $state)) { $p = $l -split '\|'; if ($p[0] -ne $Undo) { $left += $l; continue }
    $from, $to = $p[1..2] | ForEach-Object { if ($_ -match '^[A-Za-z]:\\') { MapPath $_ } else { $_ } }   # the drive's letter can be different this time
    if ((Test-Path $to) -and -not (Test-Path $from)) { Rename-Item $to (Split-Path -Leaf $from); if (Test-Path $from) { Say "UNDONE put back $from"; continue } }
    $left += $l; Say "!! could not put back $from (moved, or already there)" }
  Set-Content $state $left
  return }
$recipes = Get-ChildItem (Join-Path $here 'outbreaks\*.json') | ForEach-Object { Get-Content $_.FullName -Raw | ConvertFrom-Json }
if (-not $recipes) { Say '!! The outbreak list is missing from the stick, so nothing was checked.'; return }
Say "Checking Windows on $Windows against $(@($recipes).Count) known outbreaks..."
$hits = @(); foreach ($r in $recipes) { $t = Test-Check $r.detect; if ($t -eq $true) { $hits += $r } elseif ($null -eq $t) { Say "!! Couldn't check from here for: $($r.title)" } }
if (-not $hits) { Say 'OK No known outbreak matches this PC.'; return }
foreach ($r in $hits) {
  Write-Host ''; Say "!! This PC matches: $($r.title)"; Say $r.summary
  if ((Read-Host '  Type FIX to run the published fix') -ne 'FIX') { Say 'Nothing changed.'; continue }
  foreach ($s in $r.fix) { switch ($s.action) {
    'guide' { $i = 1; foreach ($l in $s.steps) { Say "$i. $l"; $i++ } }
    'rename_file' { foreach ($f in (Get-ChildItem (MapPath $s.glob) -ErrorAction SilentlyContinue | Where-Object { $_.Name -notlike '*.unbrick-disabled' -and (InRange $_ $s.mtime_utc_range) })) {
        $to = "$($f.FullName).unbrick-disabled"; Add-Content $state "$($r.id)|$($f.FullName)|$to"; Rename-Item $f.FullName (Split-Path -Leaf $to)
        if ((Test-Path $to) -and -not (Test-Path $f.FullName)) { Say "FIXED set aside $($f.Name)" } else { Say "!! could not set aside $($f.Name)" } } }
    'revert_pending' { Dism /Image:"$Windows\" /Cleanup-Image /RevertPendingActions; if ($LASTEXITCODE -ne 0) { Say '!! that step did not work' } }
    'uninstall_kb' { foreach ($m in (Get-ChildItem (MapPath "C:\Windows\servicing\Packages\*$($s.kb)*.mum") -ErrorAction SilentlyContinue)) {
        Dism /Image:"$Windows\" /Remove-Package /PackageName:$($m.BaseName); if ($LASTEXITCODE -notin 0, 3010) { Say "!! could not remove $($m.BaseName)" } } }
    default { Say "Run this step from normal Windows with Unbrick: $($s.action)" } } }
  foreach ($n in $r.after) { Say "Next: $n" }
  Say "Undo: outbreak-pe.ps1 -Undo $($r.id)" }
