# Unbrick: undo the last change on Windows (PowerShell 5.1; also from Windows PE on the stick).
#   powershell -ExecutionPolicy Bypass -File undo.ps1                 list changes and when problems began, change nothing
#                                                                      (same as "list"; from Windows PE: same as "auto")
#   powershell -File undo.ps1 auto                                    undo the change that started them (MODE=ask asks first)
#   powershell -File undo.ps1 remove-update KB5048667                 uninstall one update (restore point first)
#   powershell -File undo.ps1 rollback-driver oem42.inf               remove a driver; Windows goes back to the one before
#   powershell -File undo.ps1 disable-service Name                    stop a newly added program service from starting
#   powershell -File undo.ps1 restore-points | restore <number>       System Restore to before the change
#   powershell -File undo.ps1 revert-pending                          Windows PE: cancel half-installed updates
#   powershell -File undo.ps1 undo | history
#   -Days N (default 7)   -Windows D:\Windows (repair a Windows that is not running, from Windows PE)
# Every change is logged first in Undo\last-change\<computer id>\log.jsonl on the stick. Nothing is deleted:
# a removed driver is exported to the stick first, a disabled service keeps its old setting in the log.
param([string]$Command = '', [string]$Target = '', [int]$Days = 7, [string]$Windows = '', [string]$Stick = '')

$ErrorActionPreference = 'Stop'
$script:Here = Split-Path -Parent $MyInvocation.MyCommand.Path
if (-not $Stick) { $Stick = (Resolve-Path (Join-Path $script:Here '..\..\..') -ErrorAction SilentlyContinue).Path }
if (-not $Stick) { $Stick = $script:Here }
$script:Now = Get-Date
$script:Window = [TimeSpan]::FromDays(2)

# Lines go straight to the console (stdout when redirected), never into function results.
function Say([string]$t) { Write-Host $t }
function Fixed([string]$t) { Write-Host ("  {0} FIXED {1}" -f (Get-Date -Format 'HH:mm:ss'), $t) }
function Warn([string]$t) { Write-Host "  WARNING: $t" }
# in the app there are buttons; otherwise somebody is typing commands
function Press([string]$button, [string]$words) {
    if ($env:UNBRICK_STICK) { return "press $button" }
    return ('type "powershell -ExecutionPolicy Bypass -File ''{0}'' {1}"' -f (Join-Path $script:Here 'undo.ps1'), $words)
}

# ---------------------------------------------------------------- plain-English times (same wording as Linux and Mac)
function When([datetime]$t) {
    $days = ($script:Now.Date - $t.Date).Days
    $hm = $t.ToString('HH:mm', [Globalization.CultureInfo]::InvariantCulture)
    if ($days -le 0) { return "Today at $hm" }
    if ($days -eq 1) { return "Yesterday at $hm" }
    if ($days -lt 7) { return "On {0} at {1}" -f $t.ToString('dddd', [Globalization.CultureInfo]::InvariantCulture), $hm }
    return "On {0} at {1}" -f $t.ToString('d MMM', [Globalization.CultureInfo]::InvariantCulture), $hm
}
function WhenL([datetime]$t) { $w = When $t; return $w.Substring(0, 1).ToLower() + $w.Substring(1) }
function Gap([TimeSpan]$d) {
    $s = [math]::Max(0, [int]$d.TotalSeconds)
    if ($s -lt 90) { return 'within a minute' }
    if ($s -lt 5400) { return ('{0} minutes later' -f [math]::Round($s / 60)) }
    if ($s -lt 129600) { return ('{0} hours later' -f [math]::Round($s / 3600)) }
    return ('{0} days later' -f [math]::Round($s / 86400))
}
function Ago([TimeSpan]$d) {
    $s = [math]::Max(60, [int]$d.TotalSeconds)
    if ($s -lt 90) { return '1 minute ago' }
    if ($s -lt 5400) { return ('{0} minutes ago' -f [math]::Round($s / 60)) }
    if ($s -lt 129600) { return ('{0} hours ago' -f [math]::Round($s / 3600)) }
    return ('{0} days ago' -f [math]::Round($s / 86400))
}

function NewChange([datetime]$t, [string]$kind, [string]$text, [string]$key, [string]$name) {
    New-Object PSObject -Property @{ When = $t; Kind = $kind; Text = $text; Key = $key; Name = $name; Id = ('{0}-{1}' -f $kind, $key) }
}
function AddProblem($probs, [string]$sig, [string]$text, [datetime]$t) {
    if ($probs.ContainsKey($sig)) {
        $p = $probs[$sig]
        # Windows logs one sudden restart twice (events 41 and 6008): count it once
        if ($sig -eq 'stop' -and ([math]::Abs(($t - $p.First).TotalMinutes) -lt 10 -or [math]::Abs(($t - $p.Last).TotalMinutes) -lt 10)) { return }
        if ($t -lt $p.First) { $p.First = $t }
        if ($t -gt $p.Last) { $p.Last = $t }
        $p.Times++
    } else {
        $probs[$sig] = New-Object PSObject -Property @{ Sig = $sig; Text = $text; First = $t; Last = $t; Times = 1; Still = $false }
    }
}

# ---------------------------------------------------------------- the shared rule
# Blame a problem on the newest change in the 2 days before it FIRST happened (the newest clearly linked one, if any).
# A problem already seen before the period (or before any change) is not blamed on anything.
function Correlate($changes, $probs, [datetime]$windowStart, $lastBoot) {
    $sorted = @($changes | Sort-Object When)
    $blamed = [ordered]@{}
    foreach ($p in @($probs.Values | Sort-Object First)) {
        if ($p.First -lt $windowStart) { continue }
        $cand = @($sorted | Where-Object { $_.When -le $p.First -and ($p.First - $_.When) -le $script:Window })
        if ($cand.Count -eq 0) { continue }
        $tied = @($cand | Where-Object { StrongLink $_ $p })
        $c = if ($tied.Count -gt 0) { $tied[-1] } else { $cand[-1] }
        $p.Still = ($p.Last -ge $script:Now.AddDays(-1)) -or ($lastBoot -and $p.Last -ge $lastBoot)
        if (-not $blamed.Contains($c.Id)) { $blamed[$c.Id] = New-Object PSObject -Property @{ Change = $c; Problems = (New-Object System.Collections.ArrayList) } }
        [void]$blamed[$c.Id].Problems.Add($p)
    }
    return @($blamed.Values | Sort-Object { $_.Change.When })
}

function SummaryLines($blamed, $changes, $probs) {
    $out = New-Object System.Collections.ArrayList
    foreach ($b in $blamed) {
        $c = $b.Change
        $ps = @($b.Problems | Sort-Object First)
        $bits = @($ps | Select-Object -First 3 | ForEach-Object { '{0} {1}' -f $_.Text, (Gap ($_.First - $c.When)) })
        $more = ''
        if ($ps.Count -gt 3) { $more = ' (and {0} more problems)' -f ($ps.Count - 3) }
        $line = '{0} Windows {1}, and {2}{3}.' -f (When $c.When), $c.Text, ($bits -join '; '), $more
        $still = @($ps | Where-Object { $_.Still })
        if ($still.Count -gt 0) { $line += ' Still happening (last {0}).' -f (Ago ($script:Now - (@($still | Sort-Object Last)[-1]).Last)) }
        else { $line += ' It has not happened again since {0}.' -f (WhenL (@($ps | Sort-Object Last)[-1]).Last) }
        [void]$out.Add($line)
    }
    if ($out.Count -eq 0) {
        if ($probs.Count -gt 0) {
            $f = @($probs.Values | Sort-Object First)[0]
            [void]$out.Add(('Problems were found ({0}, first {1}), but nothing changed in the 2 days before they began, so undoing a change is unlikely to help.' -f $f.Text, (WhenL $f.First)))
        } elseif (@($changes).Count -gt 0) {
            $c = @($changes | Sort-Object When)[-1]
            [void]$out.Add(('No crashes or failures found. The last change: {0} Windows {1}.' -f (When $c.When), $c.Text))
        } else { [void]$out.Add('Nothing changed and nothing failed in this period.') }
    }
    return $out
}

# A clear link: blue screens, sudden restarts or a failed start after an update or driver; or the failing program
# or service is the thing that changed. Only clear links are undone automatically.
function StrongLink($c, $p) {
    if ($p.Sig -eq 'stop' -and $p.Times -lt 2) { return $false }      # one power cut or flat battery is no reason to undo updates
    if ($p.Sig -in @('bsod', 'stop', 'boot')) { return $c.Kind -in @('update', 'driver', 'service') }
    $name = ($p.Sig -split ':', 2)[-1].ToLower() -replace '\.exe$', ''
    if ($name.Length -lt 3) { return $false }
    $hay = ('{0} {1}' -f $c.Text, $c.Name).ToLower()
    return $hay.Contains($name)
}

# ---------------------------------------------------------------- driver install times (setupapi.dev.log, works offline)
function ParseSetupApi([string[]]$lines, [datetime]$since) {
    $out = New-Object System.Collections.ArrayList
    $cur = $null
    foreach ($l in $lines) {
        if (-not $cur -and -not $l.StartsWith('>>>')) { continue }      # the log is long: skip what isn't in a recent part
        if ($l -match '^>>>\s+\[(.+)\]\s*$') { $cur = @{ Title = $matches[1]; Start = $null; Inf = $null; Desc = $null; Orig = $null }; continue }
        if (-not $cur) { continue }
        if ($l -match '^>>>\s+Section start (\d{4})/(\d\d)/(\d\d) (\d\d):(\d\d):(\d\d)') {
            $cur.Start = New-Object DateTime ([int]$matches[1]), ([int]$matches[2]), ([int]$matches[3]), ([int]$matches[4]), ([int]$matches[5]), ([int]$matches[6])
            if ($cur.Start -lt $since) { $cur = $null }
            continue
        }
        if (-not $cur.Inf -and $l -match '(?i)(Published Inf Path|Inf ?Name|Published Driver Store Entry)\s*[:-]\s*(?:.*\\)?(oem\d+\.inf)') { $cur.Inf = $matches[2].ToLower() }
        if (-not $cur.Orig -and $l -match '(?i)Driver Store Path:\s*.*\\FileRepository\\([^\\]+?)\.inf_') { $cur.Orig = $matches[1] }
        if (-not $cur.Desc -and $l -match '(?i)^\s*dvi:\s+Description\s*-\s*\[?([^\]]+)\]?\s*$') { $cur.Desc = $matches[1].Trim() }
        if ($l -match '^<<<\s+\[Exit status: SUCCESS') {
            if ($cur.Start -and $cur.Inf -and $cur.Start -ge $since) { [void]$out.Add((New-Object PSObject -Property $cur)) }
            $cur = $null
        }
    }
    return $out
}

# ---------------------------------------------------------------- Windows Update's history
# What one entry is. Virus definitions and Microsoft's own malware tool arrive every day and can't be the change to undo;
# apps from the Store are programs, not Windows updates.
function UpdateKind([string]$title) {
    if ($title -match 'KB(2267602|890830|4052623|5007651)\b' -or $title -match '(?i)Security Intelligence Update|Defender Antivirus') { return '' }
    if ($title -match '^9[A-Z0-9]{11}-') { return 'program' }
    if ($title -notmatch 'KB\d' -and $title -match '(?i)driver|- \d+\.\d+\.\d+') { return 'driver' }
    return 'update'
}
# Which update in the history an installed package belongs to. Several are often installed together, and removing the
# wrong one would be worse than removing none, so a package nobody can place is left out.
function PackageFits([string]$package, $c) {
    if ($package -match '(KB\d{6,8})') { return $c.Name -eq $matches[1] }
    if ($package -match 'DotNetRollup') { return $c.Text -match '\.NET' }
    if ($package -match 'RollupFix') { return ($c.Text -match '(?i)Cumulative Update|monthly') -and $c.Text -notmatch '\.NET' }
    return $false
}
# A driver from Windows Update is in the history and in the driver log. Only the log knows its file, so that one is kept.
function OneEntryPerDriver($changes) {
    $known = @($changes | Where-Object { $_.Kind -eq 'driver' -and $_.Key -match '^oem\d+\.inf$' })
    return @($changes | Where-Object { $c = $_; $c.Kind -ne 'driver' -or $c.Key -match '^oem\d+\.inf$' -or
        -not @($known | Where-Object { [math]::Abs(($_.When - $c.When).TotalMinutes) -lt 90 }).Count })
}

# ---------------------------------------------------------------- reading this computer
function Target {
    if ($Windows) { return $Windows.TrimEnd('\') }
    if ($env:SystemDrive -eq 'X:') {
        foreach ($d in 'C', 'D', 'E', 'F', 'G') { if (Test-Path "$($d):\Windows\System32\config\SOFTWARE") { return "$($d):\Windows" } }
    }
    return $null
}
$script:Off = $null
$script:WinDir = $env:windir

function ComputerId {
    try {
        $g = (Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Cryptography' -Name MachineGuid -ErrorAction Stop).MachineGuid
        if ($script:Off) { $g = "offline-$script:Off" }
    } catch { $g = $env:COMPUTERNAME }
    $sha = [Security.Cryptography.SHA256]::Create()
    $h = ($sha.ComputeHash([Text.Encoding]::UTF8.GetBytes([string]$g)) | ForEach-Object { $_.ToString('x2') }) -join ''
    return 'win-' + $h.Substring(0, 12)
}

function Events([string]$log, [int[]]$ids, [datetime]$since) {
    $f = @{ Id = $ids; StartTime = $since }
    if ($script:Off) { $f.Path = Join-Path $script:WinDir "System32\winevt\Logs\$log.evtx" } else { $f.LogName = $log }
    try { return @(Get-WinEvent -FilterHashtable $f -ErrorAction Stop) } catch { return @() }
}

function CollectChanges([datetime]$since) {
    $ch = New-Object System.Collections.ArrayList
    # updates: Windows Update history (names, exact times), then the installed package list (what can be removed)
    if (-not $script:Off) {
        try {
            $s = New-Object -ComObject Microsoft.Update.Session
            $q = $s.CreateUpdateSearcher()
            $n = $q.GetTotalHistoryCount()
            if ($n -gt 0) {
                foreach ($h in @($q.QueryHistory(0, [math]::Min($n, 200)))) {
                    $t = $h.Date.ToLocalTime()
                    if ($t -lt $since -or $h.ResultCode -ne 2 -or $h.Operation -ne 1) { continue }
                    $kb = ''; if ($h.Title -match '(KB\d{6,8})') { $kb = $matches[1] }
                    $kind = UpdateKind $h.Title; if (-not $kind) { continue }
                    $title = ($h.Title -replace '\s+', ' ' -replace '^9[A-Z0-9]{11}-', '').Trim(); if ($title.Length -gt 90) { $title = $title.Substring(0, 90) }
                    $what = if ($kind -eq 'program') { 'updated the app {0}' } else { 'installed the update "{0}"' }
                    [void]$ch.Add((NewChange $t $kind ($what -f $title) ($kb + $t.Ticks) $(if ($kind -eq 'program') { $title } else { $kb })))
                }
            }
        } catch { }
    }
    try {
        $pk = if ($script:Off) { Get-WindowsPackage -Path (Split-Path $script:WinDir) -ErrorAction Stop } else { Get-WindowsPackage -Online -ErrorAction Stop }
        foreach ($p in @($pk)) {
            if (-not $p.InstallTime -or $p.InstallTime -lt $since -or "$($p.PackageState)" -ne 'Installed') { continue }
            if ("$($p.ReleaseType)" -notin @('Update', 'SecurityUpdate', 'Hotfix', 'CriticalUpdate')) { continue }
            $kb = ''; if ($p.PackageName -match '(KB\d{6,8})') { $kb = $matches[1] } elseif ($p.PackageName -match 'RollupFix') { $kb = 'monthly update' }
            $dup = @($ch | Where-Object { $_.Kind -eq 'update' -and [math]::Abs(($_.When - $p.InstallTime).TotalMinutes) -lt 90 })
            if ($dup.Count -gt 0) { foreach ($d in $dup) { if (PackageFits $p.PackageName $d) { $d | Add-Member -NotePropertyName Package -NotePropertyValue $p.PackageName -Force } }; continue }
            $c = NewChange $p.InstallTime 'update' ('installed the update {0}' -f $kb) $p.PackageName $kb
            $c | Add-Member -NotePropertyName Package -NotePropertyValue $p.PackageName
            [void]$ch.Add($c)
        }
    } catch { }
    # drivers
    $log = Join-Path $script:WinDir 'INF\setupapi.dev.log'
    if (Test-Path $log) {
        $drv = @{}
        try {
            $all = if ($script:Off) { Get-WindowsDriver -Path (Split-Path $script:WinDir) -ErrorAction Stop } else { Get-WindowsDriver -Online -ErrorAction Stop }
            foreach ($d in @($all)) { $drv[$d.Driver.ToLower()] = $d }
        } catch { }
        foreach ($e in (ParseSetupApi (Get-Content -LiteralPath $log -ReadCount 0 -ErrorAction SilentlyContinue) $since)) {
            $d = $drv[$e.Inf]
            if (-not $d -and $drv.Count -gt 0) { continue }          # already removed again
            $what = if ($d) { '{0} {1} driver (version {2})' -f $d.ProviderName, $d.ClassName, $d.Version } elseif ($e.Desc) { 'driver for ' + $e.Desc } else { 'driver ' + $e.Inf }
            $c = NewChange $e.Start 'driver' ('installed a new {0}' -f $what) $e.Inf ('{0} {1} {2}' -f $e.Inf, $e.Desc, $e.Orig)
            $c | Add-Member -NotePropertyName Class -NotePropertyValue $(if ($d) { "$($d.ClassName)" } else { '' })
            [void]$ch.Add($c)
        }
    }
    # services added (event 7045 has the exact time)
    foreach ($e in (Events 'System' @(7045) $since)) {
        $x = [xml]$e.ToXml(); $dd = @{}; foreach ($n in $x.Event.EventData.Data) { $dd[$n.Name] = $n.'#text' }
        $c = NewChange $e.TimeCreated 'service' ('added the service "{0}"' -f $dd['ServiceName']) $dd['ServiceName'] ('{0} {1}' -f $dd['ServiceName'], $dd['ImagePath'])
        $c | Add-Member -NotePropertyName ServiceType -NotePropertyValue "$($dd['ServiceType'])"
        [void]$ch.Add($c)
    }
    # programs (Windows Installer logs the exact time; other installers: the program folder's creation time)
    foreach ($e in (Events 'Application' @(11707, 1033) $since)) {
        $m = [regex]::Match($e.Message, '(?i)Product:\s*(.+?)\s*(--|Version)'); $name = if ($m.Success) { $m.Groups[1].Value } else { '' }
        if ($name -and -not @($ch | Where-Object { $_.Kind -eq 'program' -and $_.Name -eq $name }).Count) {
            [void]$ch.Add((NewChange $e.TimeCreated 'program' ('installed the program {0}' -f $name) $name $name))
        }
    }
    if (-not $script:Off) {
        $keys = 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\*', 'HKLM:\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\*', 'HKCU:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\*'
        foreach ($k in @(Get-ItemProperty $keys -ErrorAction SilentlyContinue)) {
            if (-not $k.DisplayName -or -not $k.InstallDate -or $k.SystemComponent -eq 1) { continue }
            $d = [datetime]::MinValue
            if (-not [datetime]::TryParseExact("$($k.InstallDate)", 'yyyyMMdd', $null, 'None', [ref]$d)) { continue }
            if ($d -lt $since.Date) { continue }
            if (@($ch | Where-Object { $_.Kind -eq 'program' -and $_.Name -eq $k.DisplayName }).Count) { continue }
            $t = $d.AddHours(12)
            if ($k.InstallLocation -and (Test-Path -LiteralPath $k.InstallLocation)) { $ct = (Get-Item -LiteralPath $k.InstallLocation).CreationTime; if ($ct.Date -eq $d.Date) { $t = $ct } }
            [void]$ch.Add((NewChange $t 'program' ('installed the program {0}' -f $k.DisplayName) $k.DisplayName $k.DisplayName))
        }
    }
    return (OneEntryPerDriver $ch)
}

function CollectProblems([datetime]$since) {
    $p = @{}
    foreach ($e in (Events 'System' @(41, 6008, 1001, 7031, 7034, 7000, 7009, 7023) $since)) {
        switch ($e.Id) {
            41 { AddProblem $p 'stop' 'the PC started restarting without shutting down properly' $e.TimeCreated }
            6008 { AddProblem $p 'stop' 'the PC started restarting without shutting down properly' $e.TimeCreated }
            1001 { if ($e.ProviderName -match 'WER-SystemErrorReporting|BugCheck') { AddProblem $p 'bsod' 'the PC started crashing (blue screen)' $e.TimeCreated } }
            default {
                $x = [xml]$e.ToXml(); $svc = "$(@($x.Event.EventData.Data)[0].'#text')"
                if ($svc) { AddProblem $p ('svc:' + $svc) ('the service "{0}" started failing' -f $svc) $e.TimeCreated }
            }
        }
    }
    foreach ($e in (Events 'Application' @(1000, 1002) $since)) {
        $x = [xml]$e.ToXml(); $app = "$(@($x.Event.EventData.Data)[0].'#text')"
        if (-not $app) { continue }
        if ($e.Id -eq 1000) { AddProblem $p ('crash:' + $app) ('the program {0} started crashing' -f $app) $e.TimeCreated }
        else { AddProblem $p ('hang:' + $app) ('the program {0} started freezing' -f $app) $e.TimeCreated }
    }
    $md = Join-Path $script:WinDir 'Minidump'
    foreach ($f in @(Get-ChildItem -LiteralPath $md -Filter *.dmp -ErrorAction SilentlyContinue)) {
        if ($f.LastWriteTime -ge $since) { AddProblem $p 'bsod' 'the PC started crashing (blue screen)' $f.LastWriteTime }
    }
    $srt = Join-Path $script:WinDir 'System32\LogFiles\Srt\SrtTrail.txt'
    if ((Test-Path $srt) -and (Get-Item $srt).LastWriteTime -ge $since) { AddProblem $p 'boot' 'Windows stopped starting (Automatic Repair ran)' (Get-Item $srt).LastWriteTime }
    return $p
}

# ---------------------------------------------------------------- the undo log
function Init {
    $script:Off = Target
    $script:WinDir = if ($script:Off) { $script:Off } else { $env:windir }
    $script:Id = ComputerId
    $script:LogDir = Join-Path $Stick ("Undo\last-change\" + $script:Id)
    $pd = if ($script:Off) { Join-Path (Split-Path $script:WinDir) 'ProgramData' } elseif ($env:ProgramData) { $env:ProgramData } else { $Stick }
    $script:Mirror = Join-Path $pd 'Unbrick\undo-log.jsonl'
}

function LogWrite($entry) {
    $line = $entry | ConvertTo-Json -Compress -Depth 5
    $ok = $false
    foreach ($f in (Join-Path $script:LogDir 'log.jsonl'), $script:Mirror) {
        try { New-Item -ItemType Directory -Force -Path (Split-Path $f) -ErrorAction Stop | Out-Null; [IO.File]::AppendAllText($f, $line + "`r`n"); $ok = $true } catch { }
    }
    if (-not $ok) { throw (New-Object Exception 'PLAIN:Could not write the undo log on the stick or the computer, so nothing was changed.') }
}
function LogRead {
    # one copy may have missed lines (stick full or away): for each entry the copy with more lines is complete
    $last = @{}; $most = @{}
    foreach ($f in (Join-Path $script:LogDir 'log.jsonl'), $script:Mirror) {
        if (-not (Test-Path $f)) { continue }
        $rows = @(Get-Content $f -Encoding UTF8 | Where-Object { $_.Trim() } | ForEach-Object { try { $_ | ConvertFrom-Json } catch { } } | Where-Object { $_.id })
        foreach ($g in @($rows | Group-Object id)) {
            if ($g.Count -gt [int]$most[$g.Name]) { $most[$g.Name] = $g.Count; $last[$g.Name] = @($g.Group)[-1] }
        }
    }
    return @($last.Values | Sort-Object { ([datetime]$_.time).ToUniversalTime() })
}
function NewEntry([string]$kind, [string]$what, $change) {
    $id = (Get-Date -Format 'yyyyMMdd-HHmmss') + '-' + (Get-Random -Maximum 9999)
    $dir = Join-Path $script:LogDir $id
    try { New-Item -ItemType Directory -Force -Path $dir -ErrorAction Stop | Out-Null }
    catch { throw (New-Object Exception "PLAIN:Can't write to the stick (full or read-only), so nothing was changed: every change is backed up there first.") }
    $cid = ''; if ($change) { $cid = $change.Id }
    return [ordered]@{ id = $id; time = (Get-Date).ToString('o'); kind = $kind; what = $what; state = 'started'; run = "$($script:Now.Ticks)-$PID"; backup = $dir; change = $cid; undo = @{} }
}

function Native([string]$exe, [string[]]$argList, [int]$timeoutSec = 3600) {
    $argList = @($argList | ForEach-Object { if ($_ -match '\s' -and $_ -notmatch '"') { '"' + ($_ -replace '\\$', '\\') + '"' } else { $_ } })   # Start-Process doesn't quote
    $out = [IO.Path]::GetTempFileName(); $err = [IO.Path]::GetTempFileName()
    try {
        $p = Start-Process -FilePath $exe -ArgumentList $argList -NoNewWindow -PassThru -RedirectStandardOutput $out -RedirectStandardError $err
        if (-not $p.WaitForExit($timeoutSec * 1000)) { try { $p.Kill() } catch { }; return @{ Code = 124; Out = '' } }
        return @{ Code = $p.ExitCode; Out = ((Get-Content $out -Raw -ErrorAction SilentlyContinue) + (Get-Content $err -Raw -ErrorAction SilentlyContinue)) }
    } catch { return @{ Code = 127; Out = '' } }
    finally { Remove-Item $out, $err -Force -ErrorAction SilentlyContinue }   # our own temporary files
}

function RestorePoint {
    if ($script:Off) { return $false }
    try {
        Checkpoint-Computer -Description 'Unbrick: before undoing a change' -RestorePointType MODIFY_SETTINGS -ErrorAction Stop -WarningAction SilentlyContinue
        return $true
    } catch { return $false }
}

# ---------------------------------------------------------------- actions
function StillInstalled([string]$pkg) {
    if (-not $pkg -or $script:Off) { return $false }
    try { return "$((Get-WindowsPackage -Online -PackageName $pkg -ErrorAction Stop).PackageState)" -eq 'Installed' } catch { return $false }
}
function RemoveUpdate($c) {
    $kb = "$($c.Name)"; $pkg = "$($c.Package)"
    if (-not $kb -and -not $pkg) {
        Say '  Windows can''t uninstall that update by itself. For a new version of Windows: Settings > System > Recovery > Go back (for 10 days).'
        return $false
    }
    $e = NewEntry 'update' ('uninstall the update {0}' -f $(if ($kb) { $kb } else { $pkg })) $c
    $rp = RestorePoint
    $e.undo = @{ note = $(if ($rp) { 'Windows Update offers it again, or System Restore can go back to the point made just before.' } else { 'Windows Update offers it again.' }); restorepoint = $rp; resume = $true }
    $old = @{}
    if (-not $script:Off) {   # pause updates for 7 days so it doesn't come straight back
        $ux = 'HKLM:\SOFTWARE\Microsoft\WindowsUpdate\UX\Settings'
        foreach ($n in 'PauseUpdatesExpiryTime', 'PauseQualityUpdatesStartTime', 'PauseQualityUpdatesEndTime') { $old[$n] = (Get-ItemProperty $ux -Name $n -ErrorAction SilentlyContinue).$n }
        $e.undo.pause = $old
    }
    LogWrite $e
    $r = @{ Code = 1 }
    if ($kb -match '^KB(\d+)$' -and -not $script:Off) { $r = Native "$env:windir\System32\wusa.exe" @("/uninstall", "/kb:$($matches[1])", '/quiet', '/norestart') 3600 }
    if ($pkg -and ($r.Code -notin 0, 3010 -or (StillInstalled $pkg))) {      # asked quietly, Windows can say yes and do nothing
        $img = if ($script:Off) { "/Image:$(Split-Path $script:WinDir)\" } else { '/Online' }
        $r = Native "$env:windir\System32\dism.exe" @($img, '/Remove-Package', "/PackageName:$pkg", '/Quiet', '/NoRestart') 3600
    }
    if ($r.Code -in 0, 3010 -and -not (StillInstalled $pkg)) {
        if (-not $script:Off) {
            $ux = 'HKLM:\SOFTWARE\Microsoft\WindowsUpdate\UX\Settings'
            $start = (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ'); $end = (Get-Date).AddDays(7).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ')
            try { New-Item $ux -Force -ErrorAction SilentlyContinue | Out-Null
                  Set-ItemProperty $ux -Name PauseUpdatesExpiryTime -Value $end; Set-ItemProperty $ux -Name PauseQualityUpdatesStartTime -Value $start; Set-ItemProperty $ux -Name PauseQualityUpdatesEndTime -Value $end } catch { }
        }
        $e.state = 'done'; LogWrite $e
        Fixed ('uninstalled the update {0} and paused updates for 7 days; restart the PC to finish{1}. After that Windows Update can install it again' -f $(if ($kb) { $kb } else { 'that was installed then' }), $(if ($rp) { '; a restore point was made first' } else { '' }))
        return $true
    }
    $e.state = 'failed'; LogWrite $e
    Warn ('Windows would not uninstall the update {0} (it may be a permanent one).' -f $kb)
    return $false
}

$script:Critical = @('SCSIAdapter', 'HDC', 'DiskDrive', 'Volume', 'VolumeSnapshot', 'System', 'Processor', 'Computer', 'Keyboard', 'Mouse', 'HIDClass')
function RollbackDriver([string]$inf, $c, [switch]$Force) {
    $inf = $inf.ToLower()
    if ($c -and $inf -notmatch '^oem\d+\.inf$') { Say '  Windows doesn''t say which file that driver is in, so it was left alone. By hand: Device Manager > the device > Properties > Driver > Roll Back Driver.'; return $false }
    if ($inf -notmatch '^oem\d+\.inf$') { Warn "only added drivers (oemNN.inf) can be rolled back; '$inf' is part of Windows."; return $false }
    if ($c -and "$($c.Class)" -in $script:Critical -and -not $Force) {
        Say ("  The driver {0} is for {1} devices, which Windows needs to start; it was left alone. To remove it anyway: undo.ps1 rollback-driver {0}" -f $inf, $c.Class)
        return $false
    }
    $e = NewEntry 'driver' "remove the driver $inf (Windows goes back to the one it had before)" $c
    $exp = Join-Path $e.backup 'driver'
    New-Item -ItemType Directory -Force -Path $exp | Out-Null
    if ($script:Off) {
        $img = Split-Path $script:WinDir
        $r = Native "$env:windir\System32\dism.exe" @("/Image:$img\", '/Export-Driver', "/Destination:$exp") 1800
        $have = @(Get-ChildItem -LiteralPath $exp -Recurse -Filter *.inf -ErrorAction SilentlyContinue)
    } else {
        $r = Native "$env:windir\System32\pnputil.exe" @('/export-driver', $inf, $exp) 600
        $have = @(Get-ChildItem -LiteralPath $exp -Recurse -Filter *.inf -ErrorAction SilentlyContinue)
    }
    if ($have.Count -eq 0) { $e.state = 'not-needed'; LogWrite $e; Warn "couldn't save a copy of the driver $inf to the stick first, so it was left alone."; return $false }
    $e.undo = @{ adddriver = $exp }
    LogWrite $e
    if ($script:Off) { $r = Native "$env:windir\System32\dism.exe" @("/Image:$(Split-Path $script:WinDir)\", '/Remove-Driver', "/Driver:$inf") 1800 }
    else { $r = Native "$env:windir\System32\pnputil.exe" @('/delete-driver', $inf, '/uninstall') 900 }
    if ($r.Code -in 0, 3010) {
        $e.state = 'done'; LogWrite $e
        if (-not $script:Off) { Native "$env:windir\System32\pnputil.exe" @('/scan-devices') 300 | Out-Null }
        $what = if ($c) { $c.Text -replace '^installed a new ', '' } else { "driver $inf" }
        Fixed "removed the $what; Windows goes back to the one it had before, if there was one (a copy is on the stick, so Undo can put it back)"
        return $true
    }
    $e.state = 'failed'; LogWrite $e
    Warn "Windows would not remove the driver $inf (it may still be in use); restart and run this again, or use System Restore."
    return $false
}

function DisableService([string]$name, $c) {
    # Windows' log gives the long name ("Mozilla Maintenance Service"); the settings are kept under the short one
    if (-not $script:Off -and -not (Test-Path -LiteralPath "HKLM:\SYSTEM\CurrentControlSet\Services\$name")) {
        $s = @(Get-Service -ErrorAction SilentlyContinue | Where-Object { $_.DisplayName -eq $name })
        if ($s.Count -eq 1) { $name = $s[0].Name }
    }
    $key = "HKLM:\SYSTEM\CurrentControlSet\Services\$name"
    if ($script:Off) { Warn 'services of a Windows that is not running are changed with System Restore instead.'; return $false }
    $svc = Get-ItemProperty $key -ErrorAction SilentlyContinue
    if (-not $svc) { Warn "there is no service called '$name'."; return $false }
    if ("$($svc.ImagePath)" -match '(?i)\\Windows\\(System32|SysWOW64)\\(svchost|lsass|services|winlogon|csrss)') { Say "  '$name' is part of Windows and was left alone."; return $false }
    if ([int]$svc.Type -lt 16) { Say "  '$name' is a driver service; turning it off could stop Windows from starting, so it was left alone. Use System Restore instead."; return $false }
    $e = NewEntry 'service' "stop the service '$name' from starting" $c
    $e.undo = @{ service = $name; start = [int]$svc.Start }
    LogWrite $e
    try { Stop-Service -Name $name -Force -ErrorAction SilentlyContinue; Set-ItemProperty $key -Name Start -Value 4 -ErrorAction Stop }
    catch { $e.state = 'failed'; LogWrite $e; Warn "couldn't change the service '$name'."; return $false }
    $e.state = 'done'; LogWrite $e
    Fixed "the service '$name' no longer starts (it is kept, not removed; Undo switches it back on)"
    return $true
}

function RevertPending {
    if (-not $script:Off) { Say '  This is only needed from Windows PE when Windows keeps failing to start after updates.'; return $false }
    $px = Join-Path $script:WinDir 'WinSxS\pending.xml'
    if (-not (Test-Path $px)) { Say '  Windows has no unfinished update work waiting.'; return $true }
    $e = NewEntry 'pending' 'cancel the unfinished update work that stops Windows from starting' $null
    Copy-Item -LiteralPath $px -Destination (Join-Path $e.backup 'pending.xml') -Force
    $e.undo = @{ note = 'Windows Update installs those updates again later; the old pending.xml is kept on the stick.' }
    LogWrite $e
    $r = Native "$env:windir\System32\dism.exe" @("/Image:$(Split-Path $script:WinDir)\", '/Cleanup-Image', '/RevertPendingActions') 3600
    if ($r.Code -in 0, 3010) { $e.state = 'done'; LogWrite $e; Fixed 'cancelled the half-installed updates; restart the PC normally'; return $true }
    $e.state = 'failed'; LogWrite $e; Warn 'Windows could not cancel the unfinished update work.'; return $false
}

function UndoLast {   # everything the last run changed, newest first; "started" is a run that was cut off half-way
    $rows = @(LogRead | Where-Object { $_.state -in 'done', 'started', 'undo-failed' })
    $others = @(OtherTools)
    if ($rows.Count -eq 0) {
        if ($others.Count -eq 0) { Say '  Nothing to undo: Unbrick has no change on record here that can be put back.'; return 0 }
        Say '  This tool has nothing to undo itself. Changes made by other Unbrick tools:'
        foreach ($o in @($others | Select-Object -First 10)) { Say ('    ' + (Named $o)) }
        $o = @(@($others | Where-Object { $_.Sure }) + @($others | Where-Object { -not $_.Copy }) + $others)[0]
        if ($o.Copy) { Say ('  Next: nothing needs undoing. To take those copies away, {0}.' -f $o.How) }
        elseif ($o.Sure) { Say ('  Next: to undo {0}, {1}.' -f $o.Name, $o.How) }
        else { Say ('  Next: if {0} was used on this PC, {1}.' -f $o.Name, $o.How) }
        return 0
    }
    $run = "$($rows[-1].run)"
    $group = @($rows[-1]); if ($run) { $group = @($rows | Where-Object { "$($_.run)" -eq $run }) }
    [array]::Reverse($group)
    $bad = 0
    foreach ($e in $group) { if ((UndoOne $e) -ne 0) { $bad = 1 } }
    $left = $rows.Count - $group.Count
    if ($left -gt 0) { Say ('  Still in place: {0} earlier change{1} by this tool. Undo again to put back the next one.' -f $left, $(if ($left -gt 1) { 's' })) }
    $sure = @($others | Where-Object { $_.Sure } | ForEach-Object { $_.Name })
    if ($sure.Count) { Say ('  Still in place, from other tools: {0}. Undo each from its own card.' -f ($sure -join ', ')) }
    if (-not $bad) { Say '  Next: restart the PC to finish.' }
    return $bad
}
function UndoOne($e) {
    $u = $e.undo
    Say ("  Undoing: {0} ({1})" -f $e.what, (WhenL ([datetime]$e.time)))
    $ok = $true
    if ($u.adddriver) {
        # the stick may have another drive letter today
        if (-not (Test-Path -LiteralPath $u.adddriver)) { $u.adddriver = Join-Path (Join-Path $script:LogDir $e.id) 'driver' }
        if (-not (Test-Path -LiteralPath $u.adddriver)) {      # trying again can't help, so the next undo moves on to the change before
            $e.state = 'undone'; LogWrite $e
            Warn 'the saved copy of that driver is not on this stick any more, so it can''t be put back. Windows Update can find the driver again.'; return 1
        }
        if ($script:Off) { $r = Native "$env:windir\System32\dism.exe" @("/Image:$(Split-Path $script:WinDir)\", '/Add-Driver', "/Driver:$($u.adddriver)", '/Recurse') 1800 }
        else { $r = Native "$env:windir\System32\pnputil.exe" @('/add-driver', (Join-Path $u.adddriver '*.inf'), '/subdirs', '/install') 900 }
        $ok = $r.Code -in 0, 3010, 259
    }
    if ($u.service) {
        try { Set-ItemProperty "HKLM:\SYSTEM\CurrentControlSet\Services\$($u.service)" -Name Start -Value ([int]$u.start) -ErrorAction Stop; if ([int]$u.start -le 2) { Start-Service $u.service -ErrorAction SilentlyContinue } } catch { $ok = $false }
    }
    if ($u.pause) {
        $ux = 'HKLM:\SOFTWARE\Microsoft\WindowsUpdate\UX\Settings'
        foreach ($p in $u.pause.PSObject.Properties) {
            if ($null -eq $p.Value) { Remove-ItemProperty $ux -Name $p.Name -ErrorAction SilentlyContinue } else { Set-ItemProperty $ux -Name $p.Name -Value $p.Value -ErrorAction SilentlyContinue }
        }
    }
    if ($e.kind -in 'update', 'pending', 'restore') {      # these can't be put back from here: say so, never "FIXED"
        if ($e.kind -eq 'update' -and $u.pause) { Say '  Windows Update is no longer paused by Unbrick.' }
        $e.state = 'undone'; LogWrite $e
        Warn ("Unbrick can't put this back by itself: {0}. {1}" -f $e.what, $u.note); return 1
    }
    if ($u.note) { Say ("  Note: {0}" -f $u.note) }
    $e.state = $(if ($ok) { 'undone' } else { 'undo-failed' })
    LogWrite $e
    if ($ok) { Fixed ("undid: {0}" -f $e.what); return 0 }
    Warn ("could only partly undo: {0}. The saved copy is in {1}. Undo again to have another try." -f $e.what, $e.backup); return 1
}

# ---------------------------------------------------------------- what other Unbrick tools changed here
function Outstanding($f) {      # is there anything in this record that hasn't been put back yet?
    $d = Split-Path $f.FullName
    if ((Split-Path $d -Leaf) -like 'undone-*' -or (Test-Path -LiteralPath (Join-Path $d 'undone')) -or (Test-Path -LiteralPath (Join-Path $d 'UNDONE'))) { return $false }
    if ($f.PSIsContainer) { return $true }
    try { $t = [IO.File]::ReadAllText($f.FullName) } catch { return $false }
    $t = $t -replace '"[^"]*"\s*:\s*\[\s*\]', '' -replace '(?m)^NOTE\b.*$', ''
    return ($t -replace '[\[\]{},\s]', '').Length -gt 0
}
function OtherTools {           # newest first; records.tsv says where each tool keeps its list
    $list = Join-Path $script:Here 'records.tsv'; $found = @{}
    if ($script:Off -or -not (Test-Path -LiteralPath $list)) { return @() }
    $pc = $script:Id.Substring(4, 8); $me = if ($env:UNBRICK_HOME) { $env:UNBRICK_HOME } else { $env:USERPROFILE }
    $bases = @{ '{stick}' = @($Stick); '{reports}' = @((Join-Path $Stick 'Reports'), (Join-Path ([IO.Path]::GetTempPath()) 'unbrick-reports')); '{home}' = @($me); '{programdata}' = @($env:ProgramData) }
    foreach ($l in [IO.File]::ReadAllLines($list)) {
        $name, $systems, $how, $where = $l -split "`t"
        if ($l.StartsWith('#') -or "$systems" -notmatch 'W' -or -not $where) { continue }
        $copy = $systems -cmatch 'c'
        if ($how -eq '-') { $how = 'open More tools, "{0}", and press Undo' -f $name }
        foreach ($spot in @($where.Replace('{pc}', $pc), $where.Replace('-{pc}', '') | Select-Object -Unique)) {      # older versions had no code
            $key, $rest = $spot -split '/', 2
            $sure = -not $copy -and ($spot.Contains("-$pc-") -or $key -in '{home}', '{programdata}')
            foreach ($b in @($bases[$key] | Where-Object { $_ })) {
                foreach ($f in @(Get-Item -Path (Join-Path ([Management.Automation.WildcardPattern]::Escape($b)) $rest) -Force -ErrorAction SilentlyContinue)) {
                    if (($found[$name] -and $found[$name].When -ge $f.LastWriteTime) -or -not (Outstanding $f)) { continue }
                    $found[$name] = New-Object PSObject -Property @{ Name = $name; When = $f.LastWriteTime; Sure = $sure; Copy = $copy; How = $how }
                }
            }
        }
    }
    return @($found.Values | Sort-Object When -Descending)
}
function Named($o) { return '{0} ({1}{2})' -f $o.Name, (WhenL $o.When), $(if ($o.Copy) { ', only made copies' } elseif (-not $o.Sure) { ', from this stick, maybe on another computer' }) }

function ListRestorePoints($before) {
    if ($script:Off) {
        Say ('  From Windows PE, System Restore runs with:  rstrui.exe /offline:' + $script:WinDir + '=active')
        return
    }
    $rp = @(); try { $rp = @(Get-ComputerRestorePoint -ErrorAction Stop) } catch { }
    if ($rp.Count -eq 0) { Say '  No System Restore points on this PC (System Restore may be off).'; return }
    foreach ($r in @($rp | Select-Object -Last 5)) {
        $t = [Management.ManagementDateTimeConverter]::ToDateTime($r.CreationTime)
        $mark = ''; if ($before -and $t -lt $before) { $mark = '  <- before the change' }
        Say ('  [{0}] {1}: {2}{3}' -f $r.SequenceNumber, (When $t), $r.Description, $mark)
    }
    Say '  To go back to one, press Start, type rstrui and press Enter. The PC restarts, and System Restore can itself be undone.'
}

# ---------------------------------------------------------------- main
function IsAdmin { ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator) }
function Main {
    Init
    if ($Days -lt 1 -or $Days -gt 365) { Say '  -Days needs a number of days between 1 and 365.'; return 2 }
    $cmd = $Command.ToLower()
    # "Run as administrator" drops a MODE set beforehand, so without a word and without MODE this only looks.
    # The Windows PE menu has no MODE either, but choosing its undo item is the yes.
    if (-not $cmd) { if ($env:MODE -in 'auto', 'ask' -or ($script:Off -and $env:MODE -ne 'scan')) { $cmd = 'auto' } else { $cmd = 'list' } }
    $known = 'auto', 'list', 'remove-update', 'rollback-driver', 'disable-service', 'restore-points', 'restore', 'revert-pending', 'undo', 'history'
    if ($cmd -notin $known) { Say ("  Unknown command '{0}'. Try: {1}." -f $Command, ($known -join ', ')); return 2 }
    if ($env:OS -ne 'Windows_NT') { Say '  This part is for Windows. On a Mac use undo-mac.sh; on Linux undo-linux.sh.'; return 2 }
    if (-not (IsAdmin) -and $cmd -notin 'list', 'history', 'restore-points') { Say '  This needs administrator rights: right-click and choose "Run as administrator".'; return 2 }
    if ($cmd -eq 'undo') { return (UndoLast) }
    if ($cmd -eq 'history') {
        $rows = @(LogRead); if ($rows.Count -eq 0) { Say "  This tool hasn't changed anything on this PC." }
        $words = @{ 'failed' = 'failed, left as it was'; 'started' = 'interrupted'; 'not-needed' = 'not done'; 'undo-failed' = 'undo only partly worked' }
        foreach ($r in $rows) { Say ('  {0}: {1} [{2}]' -f (When ([datetime]$r.time)), $r.what, $(if ($words["$($r.state)"]) { $words["$($r.state)"] } else { $r.state })) }
        $others = @(OtherTools)
        if ($others.Count) { Say '  Changes made by other Unbrick tools:' }
        foreach ($o in $others) { Say ('    {0}. To undo it, {1}.' -f (Named $o), $o.How) }
        Say "  Changes to phones, cards and consoles are undone from that tool's own card."
        return 0
    }
    if ($cmd -eq 'restore-points') { ListRestorePoints; return 0 }
    if ($cmd -eq 'revert-pending') { if (RevertPending) { return 0 } else { return 1 } }
    if ($cmd -eq 'remove-update') {
        if ($Target -notmatch '^(KB)?\d{6,8}$' -and $Target -notmatch '^Package_') { Say '  Say which update, e.g.: undo.ps1 remove-update KB5048667'; return 2 }
        $kb = $Target; if ($kb -match '^\d') { $kb = 'KB' + $kb }
        $c = New-Object PSObject -Property @{ Name = $(if ($kb -like 'KB*') { $kb } else { '' }); Package = $(if ($kb -like 'Package_*') { $kb } else { '' }); Id = 'manual' }
        if (-not $c.Package) {
            try { $pk = if ($script:Off) { Get-WindowsPackage -Path (Split-Path $script:WinDir) } else { Get-WindowsPackage -Online }; $m = @($pk | Where-Object { $_.PackageName -like "*$kb*" }); if ($m.Count) { $c.Package = $m[0].PackageName } } catch { }
        }
        if (RemoveUpdate $c) { return 0 } else { return 1 }
    }
    if ($cmd -eq 'rollback-driver') { if (RollbackDriver $Target $null -Force) { return 0 } else { return 1 } }
    if ($cmd -eq 'disable-service') { if (DisableService $Target $null) { return 0 } else { return 1 } }
    if ($cmd -eq 'restore') {
        if ($script:Off) { Say ('  From Windows PE run:  rstrui.exe /offline:{0}=active' -f $script:WinDir); return 0 }
        if ($Target -notmatch '^\d+$') { Say '  Say which restore point, by its number from: undo.ps1 restore-points'; return 2 }
        $e = NewEntry 'restore' "System Restore to point $Target" $null
        $e.undo = @{ note = 'System Restore can be undone from Control Panel > Recovery > Open System Restore > Undo System Restore.' }
        $e.state = 'done'; LogWrite $e
        Say '  The PC will restart to finish System Restore.'
        try { Restore-Computer -RestorePoint ([int]$Target) -Confirm:$false -ErrorAction Stop } catch { $e.state = 'failed'; LogWrite $e; Warn 'System Restore could not start with that point.'; return 1 }
        return 0
    }

    $since = $script:Now.AddDays(-$Days)
    Say "Looking at what changed in the last $Days days and when problems began. This can take a minute or two."
    Say ("[Undo the last change] What changed on this PC in the last {0} days{1}" -f $Days, $(if ($script:Off) { " (Windows on $(Split-Path $script:WinDir), not running)" } else { '' }))
    $changes = @(CollectChanges $since)
    $probs = CollectProblems ($since.AddDays(-14))
    $lastBoot = $null; if (-not $script:Off) { try { $lastBoot = (Get-CimInstance Win32_OperatingSystem -ErrorAction Stop).LastBootUpTime } catch { } }
    $i = 0
    $ordered = @($changes | Sort-Object When -Descending)
    if ($ordered.Count -eq 0) { Say '  no updates, drivers, programs or services were added' }
    foreach ($c in $ordered) { $i++; if ($i -gt 20) { Say ('  and {0} more' -f ($ordered.Count - 20)); break }; Say ('  {0}: {1}' -f (When $c.When), $c.Text) }
    $recent = @($probs.Values | Where-Object { $_.Last -ge $since } | Sort-Object First)
    if ($recent.Count -eq 0) { Say '  Problems in the same period: none found' }
    else { Say ('  Problems in the same period: ' + (($recent | Select-Object -First 6 | ForEach-Object { if ($_.Times -gt 1) { '{0} ({1} times, first {2})' -f ($_.Text -replace ' started ', ' kept '), $_.Times, (WhenL $_.First) } else { '{0} (once, {1})' -f $_.Text, (WhenL $_.First) } }) -join '; ') + $(if ($recent.Count -gt 6) { '; and {0} more' -f ($recent.Count - 6) })) }
    $own = @(OtherTools | Where-Object { $_.Sure -and $_.When -ge $since })
    if ($own.Count) { Say ("  Changed by Unbrick's other tools: " + ((@($own | Select-Object -First 5) | ForEach-Object { Named $_ }) -join '; ')) }
    # what still causes trouble first; @() because Windows PowerShell can't count a single result
    $blamed = @(Correlate $changes $probs $since $lastBoot | Sort-Object @{ Expression = { -not @($_.Problems | Where-Object { $_.Still }).Count } }, @{ Expression = { $_.Change.When }; Descending = $true })
    $lines = @(SummaryLines $blamed $changes $probs)
    foreach ($l in @($lines | Select-Object -First 3)) { Say "  SUMMARY: $l" }
    if ($lines.Count -gt 3) { Say ('  ({0} older changes were also followed by problems)' -f ($lines.Count - 3)) }
    if ($script:Off -and (Test-Path (Join-Path $script:WinDir 'WinSxS\pending.xml'))) { Say '  Windows has unfinished update work waiting (it can stop Windows from starting): undo.ps1 revert-pending' }
    $done = @{}; foreach ($r in @(LogRead)) { if ($r.state -eq 'done' -and $r.change) { $done["$($r.change)"] = [datetime]$r.time } }
    if ($cmd -eq 'list') {
        if (@($blamed | Where-Object { @($_.Problems | Where-Object { $_.Still }).Count }).Count) { ListRestorePoints ($blamed[0].Change.When) }
        Say ('  Next: ' + (NextStep $blamed $recent $own $done)); return 0
    }

    # automatic: undo changes with a clear link to problems that are still happening
    $bad = 0; $acted = $false; $updateGone = $false; $refused = $false; $tried = $false
    foreach ($b in $blamed) {
        $c = $b.Change
        $strong = @($b.Problems | Where-Object { $_.Still -and (StrongLink $c $_) })
        if ($strong.Count -eq 0) { continue }
        if ($done.ContainsKey($c.Id)) { Say '  That change was already undone earlier.'; continue }
        if ($c.Kind -eq 'program') { continue }
        if ($env:MODE -eq 'ask' -and [Environment]::UserInteractive) {
            $a = ''; try { $a = Read-Host ('  Undo: {0} Windows {1}? [y/N]' -f (WhenL $c.When), $c.Text) } catch { $a = 'y' }
            if ($a -notmatch '^[yY]') { Say '  -> no'; $refused = $true; continue }
        }
        $ok = $false; $tried = $true
        switch ($c.Kind) {
            'driver' { $ok = RollbackDriver $c.Key $c }
            'update' { $ok = RemoveUpdate $c; if ($ok) { $updateGone = $true } }
            'service' { $ok = DisableService $c.Key $c }
        }
        if ($ok) { $acted = $true } else { $bad = 1 }
    }
    if ($script:Off -and (Test-Path (Join-Path $script:WinDir 'WinSxS\pending.xml')) -and @($probs.Values | Where-Object { $_.Sig -in 'boot', 'bsod', 'stop' }).Count) {
        if (RevertPending) { $acted = $true }
    }
    if ($blamed.Count -and -not $acted -and $bad) { ListRestorePoints ($blamed[0].Change.When) }
    if ($acted -and $script:Off) { Say '  Next: restart the PC normally and see if Windows starts.' }
    elseif ($acted) {
        $worse = if ($updateGone) { 'Windows Update is paused for 7 days, so the update doesn''t come straight back.' } else { 'If anything looks worse, {0} to put it all back.' -f (Press 'Undo' 'undo') }
        Say ('  Next: restart the PC and see if the trouble has gone. ' + $worse)
    }
    elseif ($refused) { Say '  Next: nothing was changed.' }
    elseif ($tried -and $script:Off) { Say ('  Next: use System Restore to go back to before that change: rstrui.exe /offline:{0}=active' -f $script:WinDir) }
    elseif ($tried) { Say '  Next: use System Restore to go back to before that change: press Start, type rstrui and press Enter.' }
    else { Say ('  Next: ' + (NextStep $blamed $recent $own $done)) }
    return $bad
}

# The one thing to do now, when nothing has been changed.
function NextStep($blamed, $recent, $own, $done) {
    $live = @($blamed | Where-Object { @($_.Problems | Where-Object { $_.Still }).Count })
    $clear = @($live | Where-Object { $c = $_.Change; @($_.Problems | Where-Object { $_.Still -and (StrongLink $c $_) }).Count })
    $todo = @($clear | Where-Object { -not $done.ContainsKey($_.Change.Id) })
    if ($todo.Count) {
        $c = $todo[0].Change
        if ($c.Kind -eq 'program') { return 'look for a newer version of {0}, or remove it in Settings > Apps.' -f $c.Name }
        if ($c.Kind -eq 'update') { return '{0} to uninstall that update. Windows Update can install it again later.' -f (Press 'Fix' 'auto') }
        return '{0} to undo that change. That can be undone too.' -f (Press 'Fix' 'auto')
    }
    if ($clear.Count) {
        $again = @($clear | Where-Object { $t = $done[$_.Change.Id]; @($_.Problems | Where-Object { $_.Last -gt $t }).Count })
        if ($again.Count) { return "that change was already undone and the trouble goes on, so the cause is something else. Try Unbrick's Repair." }
        return 'that change was already undone, and there has been no trouble since. Use the PC as normal.'
    }
    if ($live.Count) {
        return 'nothing was undone, because the timing may be a coincidence (what fails has no clear link to what changed). To go back to before it anyway, use System Restore: press Start, type rstrui and press Enter.'
    }
    $first = @($recent | Sort-Object First | Select-Object -First 1)
    $near = @($own | Where-Object { $first.Count -and $_.When -le $first[0].First -and ($first[0].First - $_.When) -le $script:Window })
    if ($near.Count) { return '{0} changed something just before the first problem. To undo that, {1}.' -f $near[0].Name, $near[0].How }
    if (@($blamed).Count) { return 'nothing to undo. The trouble has not come back by itself since.' }
    if ($first.Count) { return "undoing a change is unlikely to help here. Try Unbrick's Repair instead." }
    return 'nothing to do. No change here needs undoing.'
}

if ($env:UNBRICK_UNDO_LIB -eq '1') { return }      # tests load the functions only
try {
    $code = Main
    exit ([int]$code)
} catch {
    $m = "$($_.Exception.Message)"
    if ($m.StartsWith('PLAIN:')) { Say ('  ' + $m.Substring(6)); exit 1 }
    try {
        $d = Join-Path $Stick 'Reports\details'; New-Item -ItemType Directory -Force -Path $d -ErrorAction Stop | Out-Null
        ($_ | Out-String) | Set-Content -Path (Join-Path $d ('undo-{0}.txt' -f (Get-Date -Format 'yyyyMMdd-HHmmss'))) -ErrorAction Stop
        Say '  Something unexpected stopped the undo tool; Undo can reverse anything left half-done. Technical details were saved in Reports\details\.'
    } catch { Say '  Something unexpected stopped the undo tool; Undo can reverse anything left half-done.' }
    exit 2
}
