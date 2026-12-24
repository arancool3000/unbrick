# Tests for undo.ps1 that run anywhere PowerShell runs (Windows PowerShell 5.1 or pwsh on a Mac/Linux):
# parse check, the setupapi.dev.log reader, the shared "what broke it" rule and its plain-English wording.
#   pwsh -File tests/test-undo.ps1
$ErrorActionPreference = 'Stop'
$src = Join-Path (Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)) 'undo.ps1'
$pass = 0; $fail = 0
function Check([string]$name, [bool]$cond) { if ($cond) { $script:pass++; "  ok   $name" } else { $script:fail++; "  FAIL $name" } }

$tokens = $null; $errs = $null
[void][System.Management.Automation.Language.Parser]::ParseFile($src, [ref]$tokens, [ref]$errs)
Check 'parses without errors' ($errs.Count -eq 0)
foreach ($e in $errs) { "    $($e.Extent.StartLineNumber): $($e.Message)" }
$text = Get-Content $src -Raw
Check 'no PowerShell 7-only syntax (??, ?:, &&, ||)' (-not ($text -match '\?\?|\s\?\s[^:]+\s:\s|\)\s*&&|\)\s*\|\|'))
Check 'no -AsHashtable / ForEach-Object -Parallel' (-not ($text -match '-AsHashtable|-Parallel'))

$env:UNBRICK_UNDO_LIB = '1'
. $src -Stick ([IO.Path]::GetTempPath())
$env:UNBRICK_UNDO_LIB = ''
$script:Now = Get-Date '2026-12-20 12:00:00'

# setupapi.dev.log: a driver package imported and installed yesterday evening, an older one, a failed one
$log = @'
>>>  [Setup Import Driver Package - C:\Users\x\Downloads\netdrv\netwtw.inf]
>>>  Section start 2026/12/19 18:02:11.123
     sto: Driver Store Path: C:\WINDOWS\System32\DriverStore\FileRepository\netwtw.inf_amd64_0123abcd\netwtw.inf
     inf:      Published Inf Path: C:\WINDOWS\INF\oem42.inf
<<<  Section end 2026/12/19 18:02:13.000
<<<  [Exit status: SUCCESS]

>>>  [Device Install (Hardware initiated) - PCI\VEN_8086&DEV_2723]
>>>  Section start 2026/12/19 18:02:20.000
     dvi:      {Select Best Driver}
     dvi:           Description - [Intel(R) Wi-Fi 6 AX200 160MHz]
     dvi:           InfName     - oem42.inf
<<<  Section end 2026/12/19 18:02:25.000
<<<  [Exit status: SUCCESS]

>>>  [Setup Import Driver Package - C:\old\old.inf]
>>>  Section start 2026/11/01 10:00:00.000
     inf:      Published Inf Path: C:\WINDOWS\INF\oem7.inf
<<<  [Exit status: SUCCESS]

>>>  [Setup Import Driver Package - C:\bad\bad.inf]
>>>  Section start 2026/12/19 19:00:00.000
     inf:      Published Inf Path: C:\WINDOWS\INF\oem43.inf
<<<  [Exit status: FAILURE(0xe0000247)]
'@ -split "`n" | ForEach-Object { $_.TrimEnd("`r") }
$d = @(ParseSetupApi $log (Get-Date '2026-12-13'))
Check 'setupapi: two successful recent sections' ($d.Count -eq 2)
Check 'setupapi: oem inf and time' ($d[0].Inf -eq 'oem42.inf' -and $d[0].Start -eq (Get-Date '2026-12-19 18:02:11'))
Check 'setupapi: original package name' ($d[0].Orig -eq 'netwtw')
Check 'setupapi: device description' ($d[1].Desc -eq 'Intel(R) Wi-Fi 6 AX200 160MHz')

# the shared rule and the sentence
$upd = NewChange (Get-Date '2026-12-19 18:02') 'update' 'installed the update KB5048667' 'Package_for_RollupFix' 'KB5048667'
$old = NewChange (Get-Date '2026-12-15 09:00') 'program' 'installed the program Foo' 'Foo' 'Foo'
$p = @{}
AddProblem $p 'bsod' 'the PC started crashing (blue screen)' (Get-Date '2026-12-19 18:12')
AddProblem $p 'bsod' 'the PC started crashing (blue screen)' (Get-Date '2026-12-20 11:30')
AddProblem $p 'crash:old.exe' 'the program old.exe started crashing' (Get-Date '2026-11-25 10:00')
AddProblem $p 'crash:old.exe' 'the program old.exe started crashing' (Get-Date '2026-12-19 20:00')
$b = @(Correlate @($upd, $old) $p (Get-Date '2026-12-13') $null)
Check 'blames the update, not the older program; old problem ignored' ($b.Count -eq 1 -and $b[0].Change.Name -eq 'KB5048667' -and $b[0].Problems.Count -eq 1)
$line = @(SummaryLines $b @($upd, $old) $p)[0]
Check 'sentence' ($line -eq 'Yesterday at 18:02 Windows installed the update KB5048667, and the PC started crashing (blue screen) 10 minutes later. Still happening (last 30 minutes ago).')
"    $line"
Check 'blue screen after an update is a clear link' (StrongLink $upd $p['bsod'])
Check 'an unrelated app crash is not' (-not (StrongLink $old $p['crash:old.exe']))
$p2 = @{}; AddProblem $p2 'crash:Foo.exe' 'the program Foo.exe started crashing' (Get-Date '2026-12-15 09:30')
Check 'the program that changed crashing is a clear link' (StrongLink $old $p2['crash:Foo.exe'])
$none = @(SummaryLines @() @($old) @{})[0]
Check 'nothing failed wording' ($none -like 'No crashes or failures found. The last change: On Tuesday at 09:00 Windows installed the program Foo.')
Check 'gap wording' ((Gap ([TimeSpan]::FromHours(3))) -eq '3 hours later' -and (Gap ([TimeSpan]::FromSeconds(30))) -eq 'within a minute')

# what counts as "the change": not the daily virus definitions, and a driver only once
Check 'virus definitions and the malware tool are not changes' (-not (UpdateKind 'Security Intelligence Update for Microsoft Defender Antivirus - KB2267602 (Version 1.421.1.0)') -and -not (UpdateKind 'Windows Malicious Software Removal Tool x64 - v5.130 (KB890830)'))
Check 'a monthly update, a driver and a Store app are told apart' ((UpdateKind '2026-12 Cumulative Update for Windows 11 (KB5048667)') -eq 'update' -and (UpdateKind 'Intel - net - 22.170.0.3') -eq 'driver' -and (UpdateKind '9WZDNCRFJBH4-Microsoft.Windows.Photos') -eq 'program')
$lcu = NewChange $script:Now 'update' 'installed the update "2026-12 Cumulative Update for Windows 11 (KB5048667)"' 'a' 'KB5048667'
$net = NewChange $script:Now 'update' 'installed the update "2026-12 Cumulative Update for .NET Framework (KB5049622)"' 'b' 'KB5049622'
Check 'a package is only tied to its own update' ((PackageFits 'Package_for_RollupFix~31bf~amd64~~26100.2605' $lcu) -and -not (PackageFits 'Package_for_RollupFix~31bf~amd64~~26100.2605' $net) -and (PackageFits 'Package_for_DotNetRollup_481~31bf' $net) -and -not (PackageFits 'Package_for_KB5049622~31bf' $lcu) -and -not (PackageFits 'Package_for_ServicingStack_2600~31bf' $lcu))
$one = @(OneEntryPerDriver @((NewChange $script:Now 'driver' 'installed the update "Intel - net - 22.1.0"' '638' ''), (NewChange $script:Now.AddMinutes(-9) 'driver' 'installed a new Intel Net driver' 'oem42.inf' 'oem42.inf')))
Check 'one driver, one entry, and the one that knows its file' ($one.Count -eq 1 -and $one[0].Key -eq 'oem42.inf')

# the whole flow with stand-ins for Windows: only "auto" may change anything
$box = Join-Path ([IO.Path]::GetTempPath()) ('undo-ps-' + [Guid]::NewGuid().ToString('N')); New-Item -ItemType Directory -Path (Join-Path $box 'Reports') -Force | Out-Null
$keep = $env:OS, $env:UNBRICK_STICK, $env:MODE, $env:ProgramData, $env:UNBRICK_HOME
$Stick = $box; $env:OS = 'Windows_NT'; $env:UNBRICK_STICK = $box; $env:MODE = ''; $env:ProgramData = Join-Path $box 'pd'; $env:UNBRICK_HOME = Join-Path $box 'home'
$script:Here = Split-Path -Parent $src; $script:Now = Get-Date; $script:ran = New-Object System.Collections.ArrayList; $script:said = New-Object System.Collections.ArrayList
function Write-Host($t) { [void]$script:said.Add("$t") }
function Target { $null }
function IsAdmin { $true }
function ComputerId { 'win-0123456789ab' }
function Get-ComputerRestorePoint { @() }
function RestorePoint { $false }
function StillInstalled($p) { $script:stays }
function Native($exe, $argList, $n) { [void]$script:ran.Add((($exe -split '[\\/]')[-1]) + ' ' + ($argList -join ' ')); @{ Code = 0; Out = '' } }
function Set-ItemProperty { }
function CollectChanges($since) { ,@($script:ch) }
function CollectProblems($since) { $script:pr }
function Go([string]$c) { $script:said.Clear(); $script:ran.Clear(); $script:Command = $c; $script:rc = Main; $script:said -join "`n" }
$script:ch = @(NewChange $script:Now.AddHours(-5) 'update' 'installed the update "2026-12 Cumulative Update for Windows 11 (KB5048667)"' 'k' 'KB5048667'); $script:ch[0] | Add-Member -NotePropertyName Package -NotePropertyValue 'Package_for_RollupFix~31bf'
$script:pr = @{}; AddProblem $script:pr 'bsod' 'the PC started crashing (blue screen)' $script:Now.AddHours(-4); AddProblem $script:pr 'bsod' 'the PC started crashing (blue screen)' $script:Now.AddMinutes(-20)
$quiet = $true; foreach ($c in 'restore-points', 'list', '', 'history', 'undo') { $o = Go $c; if ($script:ran.Count) { $quiet = $false } }
Check 'restore-points, list, history, undo and a missing word change nothing' $quiet
$o = Go 'list'; Check 'the last line says what to press' (($o -split "`n")[-1] -like '  Next: press Fix to uninstall that update*')
$script:stays = $true; $o = Go 'auto'; Check 'an update that is still there is not called uninstalled' ($o -notmatch 'FIXED' -and $o -match 'would not uninstall' -and $script:rc -eq 1)
$script:stays = $false; $o = Go 'auto'; Check 'auto removes it, and says so once' ($o -match 'FIXED uninstalled the update KB5048667' -and $script:ran[0] -like 'wusa.exe /uninstall /kb:5048667*')
$o = Go 'auto'; Check 'a second go does nothing, and does not claim the trouble goes on' ($script:ran.Count -eq 0 -and $o -match 'no trouble since')
[IO.File]::WriteAllText((Join-Path $box 'Reports/louder-01234567-undo.json'), '{"apo":"x"}'); [IO.File]::WriteAllText((Join-Path $box 'Reports/slowpc-01234567-undo.json'), '[]'); [IO.File]::WriteAllText((Join-Path $box 'Reports/migrate-last.json'), '{"runs": [{"dests": ["x"]}]}'); [IO.File]::WriteAllText((Join-Path $box 'Reports/outbreak-undo.json'), '{"a": []}')
$o = Go 'undo'; Check 'an update that cannot be put back is never called FIXED' ($o -notmatch 'FIXED' -and $o -match "can't put this back")
$o = Go 'undo'; $o = Go 'undo'
Check 'other tools are named, the emptied lists are not, and copies come second' ($o -match 'Louder speakers' -and $o -match 'Move to a new computer \(.*only made copies' -and $o -notmatch 'Slow computer|Outbreak' -and ($o -split "`n")[-1] -like '*open More tools, "Louder speakers"*')
Remove-Item Function:\Write-Host
$env:OS, $env:UNBRICK_STICK, $env:MODE, $env:ProgramData, $env:UNBRICK_HOME = $keep
Remove-Item -LiteralPath $box -Recurse -Force

# no raw errors from bad input (runs the script for real; Windows-only parts are skipped elsewhere)
$out = & pwsh -NoProfile -File $src -Command nonsense -Stick ([IO.Path]::GetTempPath()) 2>&1 | Out-String
Check 'unknown command explained, no error record' ($out -match "Unknown command 'nonsense'" -and $out -notmatch 'Exception|at line|CategoryInfo')
$out = & pwsh -NoProfile -File $src -Days 0 -Stick ([IO.Path]::GetTempPath()) 2>&1 | Out-String
Check 'bad -Days explained' ($out -match 'between 1 and 365')
if ($env:OS -ne 'Windows_NT') {
    $out = & pwsh -NoProfile -File $src -Command list -Stick ([IO.Path]::GetTempPath()) 2>&1 | Out-String
    Check 'not Windows: one plain line' ($out.Trim() -eq 'This part is for Windows. On a Mac use undo-mac.sh; on Linux undo-linux.sh.')
}
"$pass passed, $fail failed"
if ($fail) { exit 1 }
