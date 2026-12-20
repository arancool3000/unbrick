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
