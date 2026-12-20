<#
Build an Unbrick stick on Windows. No Linux computer needed. Windows PowerShell 5.1 or later.

  powershell -ExecutionPolicy Bypass -File build.ps1 -List                 the sticks you could use
  powershell -ExecutionPolicy Bypass -File build.ps1 16                    download and check everything (or 32, 64)
  powershell -ExecutionPolicy Bypass -File build.ps1 16 E                  ...then ERASE the stick E: and build it
  powershell -ExecutionPolicy Bypass -File build.ps1 32 E -WindowsIso C:\Users\me\Downloads\Win11.iso
  Other options: -Disk 3 (a stick with no drive letter, by its disk number from -List), -Gpt (GPT partition style),
                 -Strict (stop if a "latest" download changed), -Downloads D:\unbrick-downloads

What it does: downloads the files listed in build-downloads.txt (the same pinned versions build.sh uses) and checks
each against its SHA-256; installs the Ventoy boot menu with Ventoy's own Windows installer in its documented
command-line mode (Ventoy2Disk.exe VTOYCLI /I /PhyDrive:N, see ventoy.net/en/doc_windows_cli.html); then copies
everything onto the stick the way build.sh lays it out.

Safety: the disk Windows runs from, any disk holding this folder, and drives that are not USB or SD card sticks are
refused. You must type the drive letter and the stick's size before anything is erased. A download that fails its
check is moved to downloads\rejected\, never deleted. Errors are explained in plain words; details go to
downloads\build-windows.log.
#>
param(
    [Parameter(Position = 0)] [string] $Size = '',
    [Parameter(Position = 1)] [string] $Drive = '',
    [string] $Disk = '',
    [string] $WindowsIso = '',
    [string] $Downloads = '',
    [switch] $Gpt,
    [switch] $Strict,
    [switch] $List,
    [switch] $ListDownloads   # prints the download list this script would use (for tests)
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$Here = Split-Path -Parent $MyInvocation.MyCommand.Path
$Manifest = Join-Path $Here 'build-downloads.txt'
$Ventoy = '1.1.19'
$SysRescIso = 'systemrescue-13.04-amd64.iso'
$Label = 'Unbrick'
# full paths now, because a copy started with administrator rights begins in a different folder
if ($Downloads) { $DL = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Downloads) } else { $DL = Join-Path $Here 'downloads' }
if ($WindowsIso) { $WindowsIso = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($WindowsIso) }
$script:Stage = 'prepare'
$script:Step = 'starting'
$script:Log = $null

class BuildStop : System.Exception { BuildStop([string] $m) : base($m) {} }
function Stop-Build([string] $Message) { throw [BuildStop]::new($Message) }
function Say([string] $Text) { Write-Host $Text }
function Write-Log([string] $Text) {
    if ($script:Log) { try { Add-Content -LiteralPath $script:Log -Value ("{0:yyyy-MM-dd HH:mm:ss}  {1}" -f (Get-Date), $Text) } catch {} }
}
function Human([double] $Bytes) { if ($Bytes -ge 1e9) { '{0:N1} GB' -f ($Bytes / 1e9) } else { '{0:N0} MB' -f ($Bytes / 1e6) } }
function GB([double] $Bytes) { [int][math]::Floor(($Bytes + 5e8) / 1e9) }
function Test-IsWindows { return ($env:OS -eq 'Windows_NT') }

# ---------------- the download list ----------------
function Read-Manifest {
    if (-not (Test-Path -LiteralPath $Manifest)) { Stop-Build "build-downloads.txt is missing from $Here." }
    $items = @()
    foreach ($line in Get-Content -LiteralPath $Manifest) {
        $t = $line.Trim()
        if ($t -eq '' -or $t.StartsWith('#')) { continue }
        $f = $t -split '\s+'
        if ($f.Count -lt 5) { continue }
        $items += [pscustomobject]@{ Tier = [int]$f[0]; Check = $f[1]; Sha = $f[2].ToLower(); Name = $f[3]; Url = $f[4] }
    }
    return $items
}

function Get-Sha256([string] $Path) { (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash.ToLower() }

function Move-Aside([string] $Path) {   # nothing is deleted: a bad file goes to downloads\rejected\
    $rej = Join-Path $DL 'rejected'
    New-Item -ItemType Directory -Force -Path $rej | Out-Null
    Move-Item -LiteralPath $Path -Destination (Join-Path $rej ("{0}.{1:yyyyMMdd-HHmmss}" -f (Split-Path -Leaf $Path), (Get-Date))) -Force
}

function Get-Download([string] $Url, [string] $Path) {
    $part = "$Path.part"
    Write-Log "download $Url"
    $curl = Join-Path $env:SystemRoot 'System32\curl.exe'
    if ($env:SystemRoot -and (Test-Path -LiteralPath $curl)) {
        $err = Join-Path $DL 'curl-last.txt'
        $p = Start-Process -FilePath $curl -NoNewWindow -PassThru -RedirectStandardError $err `
            -ArgumentList @('-fsSL', '--retry', '3', '--retry-delay', '5', '--connect-timeout', '30', '-C', '-', '-o', "`"$part`"", "`"$Url`"")
        $null = $p.Handle
        $last = ''
        while (-not $p.HasExited) {
            $n = 0; if (Test-Path -LiteralPath $part) { $n = (Get-Item -LiteralPath $part).Length }
            $s = Human $n
            if ($s -ne $last) { Write-Host -NoNewline ("`r    {0} so far   " -f $s); $last = $s }
            Start-Sleep -Seconds 2
        }
        $p.WaitForExit()
        Write-Host -NoNewline "`r                              `r"
        try { Add-Content -LiteralPath $script:Log -Value (Get-Content -LiteralPath $err -Raw) } catch {}
        if ($p.ExitCode -ne 0) { return $false }
    } else {
        try {
            [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
            (New-Object Net.WebClient).DownloadFile($Url, $part)
        } catch { Write-Log ($_ | Out-String); return $false }
    }
    Move-Item -LiteralPath $part -Destination $Path -Force
    return $true
}

function Get-AllDownloads([int] $Tier) {
    New-Item -ItemType Directory -Force -Path $DL | Out-Null
    $verified = Join-Path $DL '.verified'
    $known = @(); if (Test-Path -LiteralPath $verified) { $known = @(Get-Content -LiteralPath $verified) }
    $total = [int64]0; $n = 0; $notes = @()
    foreach ($it in (Read-Manifest)) {
        if ($Tier -lt $it.Tier) { continue }
        $n++
        $path = Join-Path $DL $it.Name
        $script:Step = "downloading $($it.Name)"
        if (-not (Test-Path -LiteralPath $path) -or (Get-Item -LiteralPath $path).Length -eq 0) {
            Say "  Downloading $($it.Name)"
            if (-not (Get-Download $it.Url $path)) {
                if ($it.Check -eq 'optional') { Say "    (not available right now; the stick works without it)"; continue }
                Stop-Build "$($it.Name) couldn't be downloaded. Check the internet connection and run this again (it picks up where it stopped)."
            }
        }
        $fi = Get-Item -LiteralPath $path
        $stamp = "{0} {1} {2} {3}" -f $it.Name, $fi.Length, $fi.LastWriteTimeUtc.Ticks, $it.Sha
        if ($known -contains $stamp) { $total += $fi.Length; continue }
        Say "  Checking $($it.Name)"
        $got = Get-Sha256 $path
        if ($got -ne $it.Sha) {
            if ($it.Check -eq 'latest' -and -not $Strict) {
                $notes += "  $($it.Name) is newer than the copy this list was checked with (new fingerprint $got)"
                Write-Log "latest-changed $($it.Name) $got"
            } else {
                Say "    $($it.Name) doesn't match its known fingerprint. Setting it aside and downloading it again."
                Move-Aside $path
                if (-not (Get-Download $it.Url $path)) { Stop-Build "$($it.Name) couldn't be downloaded again." }
                $got = Get-Sha256 $path
                if ($got -ne $it.Sha) {
                    Move-Aside $path
                    Stop-Build "$($it.Name) still doesn't match its known fingerprint, so it may have been tampered with or replaced. It was moved to downloads\rejected\ (not deleted)."
                }
            }
        }
        $fi = Get-Item -LiteralPath $path
        Add-Content -LiteralPath $verified -Value ("{0} {1} {2} {3}" -f $it.Name, $fi.Length, $fi.LastWriteTimeUtc.Ticks, $it.Sha)
        $total += $fi.Length
    }
    if ($notes.Count) { Say 'Note:'; $notes | ForEach-Object { Say $_ } }
    Say ("All {0} downloads for the {1} GB stick are here and checked ({2})." -f $n, $Tier, (Human $total))
    return $total
}

# ---------------- unpacking without outside tools ----------------
Add-Type -AssemblyName System.IO.Compression
Add-Type -AssemblyName System.IO.Compression.FileSystem

function Get-DirPrefix([string] $Dir) {   # full path of a folder ending in a separator, so "E:\Tools\Windows" never matches "E:\Tools\WindowsX"
    return [IO.Path]::GetFullPath($Dir).TrimEnd('\', '/') + [IO.Path]::DirectorySeparatorChar
}
function Test-Inside([string] $Path, [string] $Prefix) {
    try { return ([IO.Path]::GetFullPath($Path) + [IO.Path]::DirectorySeparatorChar).StartsWith($Prefix, [StringComparison]::OrdinalIgnoreCase) } catch { return $false }
}

function Expand-Zip([string] $Zip, [string] $Dest, [switch] $Soft) {
    # Unpacks a zip. Unix symbolic links inside (Mac apps have some) can't live on exFAT, so they are skipped,
    # as they are on the Linux build.
    New-Item -ItemType Directory -Force -Path $Dest | Out-Null
    $destFull = Get-DirPrefix $Dest
    $z = [IO.Compression.ZipFile]::OpenRead($Zip)
    try {
        foreach ($e in $z.Entries) {
            $rel = $e.FullName -replace '\\', '/'
            if ($rel -eq '') { continue }
            $isLink = $false
            try { $isLink = ((($e.ExternalAttributes -shr 16) -band 0xF000) -eq 0xA000) } catch {}
            if ($isLink) { Write-Log "skip link $rel in $Zip"; continue }
            $out = $null; try { $out = [IO.Path]::GetFullPath((Join-Path $destFull $rel)) } catch {}
            if (-not $out -or -not (Test-Inside $out $destFull)) { Write-Log "skip unsafe path $rel"; continue }
            if ($rel.EndsWith('/')) { New-Item -ItemType Directory -Force -Path $out | Out-Null; continue }
            New-Item -ItemType Directory -Force -Path (Split-Path -Parent $out) | Out-Null
            try { [IO.Compression.ZipFileExtensions]::ExtractToFile($e, $out, $true) }
            catch { Write-Log "unzip: $rel : $($_.Exception.Message)"; if (-not $Soft) { throw } }
        }
    } finally { $z.Dispose() }
}

function Get-DebMember([string] $Deb, [string] $Member, [string] $Out) {
    # A .deb is an "ar" archive: an 8-byte signature, then 60-byte headers each followed by the member's bytes.
    $fs = [IO.File]::OpenRead($Deb)
    try {
        $buf = New-Object byte[] 60
        if ($fs.Read($buf, 0, 8) -ne 8 -or [Text.Encoding]::ASCII.GetString($buf, 0, 8) -ne "!<arch>`n") { return $false }
        while ($fs.Position -lt $fs.Length) {
            if ($fs.Read($buf, 0, 60) -ne 60) { return $false }
            $name = [Text.Encoding]::ASCII.GetString($buf, 0, 16).Trim().TrimEnd('/')
            $len = [int64]([Text.Encoding]::ASCII.GetString($buf, 48, 10).Trim())
            if ($name -eq $Member) {
                $o = [IO.File]::Create($Out)
                try {
                    $chunk = New-Object byte[] 1048576; $left = $len
                    while ($left -gt 0) {
                        $r = $fs.Read($chunk, 0, [int][math]::Min($chunk.Length, $left))
                        if ($r -le 0) { return $false }
                        $o.Write($chunk, 0, $r); $left -= $r
                    }
                } finally { $o.Dispose() }
                return $true
            }
            $fs.Seek($len + ($len % 2), [IO.SeekOrigin]::Current) | Out-Null
        }
        return $false
    } finally { $fs.Dispose() }
}

function Read-Full($Stream, [byte[]] $Buf, [int] $Count) {
    $got = 0
    while ($got -lt $Count) { $r = $Stream.Read($Buf, $got, $Count - $got); if ($r -le 0) { break }; $got += $r }
    return $got
}

function Expand-TarGz([string] $TarGz, [string] $Dest, [string[]] $Want) {
    # Unpacks the members of a .tar.gz whose path matches one of the -like patterns in $Want.
    # Symbolic links are turned into plain copies of what they point at (exFAT has no links), like cp -L.
    $links = @{}
    New-Item -ItemType Directory -Force -Path $Dest | Out-Null
    $destFull = Get-DirPrefix $Dest
    $fs = [IO.File]::OpenRead($TarGz)
    $gz = New-Object IO.Compression.GZipStream($fs, [IO.Compression.CompressionMode]::Decompress)
    try {
        $hdr = New-Object byte[] 512; $chunk = New-Object byte[] 1048576; $longName = $null
        while ($true) {
            if ((Read-Full $gz $hdr 512) -ne 512) { break }
            $allZero = $true; foreach ($b in $hdr) { if ($b -ne 0) { $allZero = $false; break } }
            if ($allZero) { break }
            $name = [Text.Encoding]::UTF8.GetString($hdr, 0, 100).Split([char]0)[0]
            $prefix = [Text.Encoding]::UTF8.GetString($hdr, 345, 155).Split([char]0)[0]
            if ([Text.Encoding]::ASCII.GetString($hdr, 257, 5) -eq 'ustar' -and $prefix) { $name = "$prefix/$name" }
            if ($longName) { $name = $longName; $longName = $null }
            $sizeText = [Text.Encoding]::ASCII.GetString($hdr, 124, 12).Split([char]0)[0].Trim()
            $size = [int64]0; if ($sizeText) { $size = [Convert]::ToInt64($sizeText, 8) }
            $type = [char]$hdr[156]
            $link = [Text.Encoding]::UTF8.GetString($hdr, 157, 100).Split([char]0)[0]
            $padded = [int64]([math]::Ceiling($size / 512.0) * 512)
            $path = $name -replace '^\./', ''
            $match = $false; foreach ($w in $Want) { if ($path -like $w) { $match = $true } }
            if ($match -and -not (Test-Inside (Join-Path $destFull $path) $destFull)) { Write-Log "skip unsafe path $path"; $match = $false }
            if ($type -eq 'L') {   # GNU long name: the next header's real name
                $nb = New-Object byte[] $padded; Read-Full $gz $nb $padded | Out-Null
                $longName = [Text.Encoding]::UTF8.GetString($nb, 0, [int]$size).Split([char]0)[0]; continue
            }
            if ($match -and ($type -eq '0' -or $type -eq [char]0)) {
                $out = Join-Path $Dest $path
                New-Item -ItemType Directory -Force -Path (Split-Path -Parent $out) | Out-Null
                $o = [IO.File]::Create($out)
                try {
                    $left = $size
                    while ($left -gt 0) { $r = $gz.Read($chunk, 0, [int][math]::Min($chunk.Length, $left)); if ($r -le 0) { throw 'truncated archive' }; $o.Write($chunk, 0, $r); $left -= $r }
                } finally { $o.Dispose() }
                $skip = $padded - $size
            } else {
                if ($match -and $type -eq '2') { $links[$path] = $link }
                $skip = $padded
            }
            while ($skip -gt 0) { $r = $gz.Read($chunk, 0, [int][math]::Min($chunk.Length, $skip)); if ($r -le 0) { break }; $skip -= $r }
        }
    } finally { $gz.Dispose(); $fs.Dispose() }
    for ($round = 0; $round -lt 4; $round++) {   # links can point at links
        foreach ($k in @($links.Keys)) {
            $target = Join-Path (Split-Path -Parent (Join-Path $Dest $k)) $links[$k]
            if (-not (Test-Inside $target $destFull)) { Write-Log "skip link $k pointing outside the archive"; $links.Remove($k); continue }
            if (Test-Path -LiteralPath $target -PathType Leaf) { Copy-Item -LiteralPath $target -Destination (Join-Path $Dest $k) -Force; $links.Remove($k) }
        }
    }
}

# ---------------- drives ----------------
function Get-StickDisks {
    Get-Disk | Where-Object { @('USB', 'SD', 'MMC') -contains "$($_.BusType)" -and -not $_.IsBoot -and -not $_.IsSystem }
}

function Get-PathLetter([string] $P) {
    if ($P -match '^([A-Za-z]):') { return $Matches[1].ToUpper() }
    try { $q = [IO.Path]::GetPathRoot([IO.Path]::GetFullPath($P)); if ($q -match '^([A-Za-z]):') { return $Matches[1].ToUpper() } } catch {}
    return $null   # a network path (\\server\share) is on no local disk
}

function Get-ProtectedDiskNumbers {
    # The disk Windows runs from, and every disk holding something this build reads (this folder, the downloads, the
    # Windows image to copy, the temp folder). A letter that can't be matched to a disk (a SUBST or virtual drive,
    # say) adds -1, which makes Get-WhyNot refuse every disk: better no stick than the wrong one.
    $nums = @()
    $letters = @()
    $script:Unmatched = @()
    if ($env:SystemDrive) { $letters += $env:SystemDrive.Substring(0, 1).ToUpper() } else { $nums += -1; $script:Unmatched += '(Windows)' }
    foreach ($p in @($Here, $DL, $WindowsIso, [IO.Path]::GetTempPath())) { if ($p) { $l = Get-PathLetter $p; if ($l) { $letters += $l } } }
    foreach ($l in @($letters | Sort-Object -Unique)) {
        $n = $null
        try { $n = (Get-Partition -DriveLetter $l -ErrorAction Stop | Get-Disk).Number } catch {}
        if ($null -ne $n) { $nums += $n; continue }
        $net = $false
        try { $net = ((Get-CimInstance Win32_LogicalDisk -Filter "DeviceID='$($l):'" -ErrorAction Stop).DriveType -eq 4) } catch {}
        if (-not $net) { $nums += -1; $script:Unmatched += "$($l):" }
    }
    try { foreach ($pf in Get-CimInstance Win32_PageFileUsage -ErrorAction Stop) { $l = "$($pf.Name)".Substring(0, 1); try { $nums += (Get-Partition -DriveLetter $l -ErrorAction Stop | Get-Disk).Number } catch {} } } catch {}
    foreach ($d in Get-Disk) { if ($d.IsBoot -or $d.IsSystem) { $nums += $d.Number } }
    return @($nums | Sort-Object -Unique)
}

function Test-Letter($P) { return ($P -and $P.DriveLetter -and ([int][char]$P.DriveLetter) -ne 0) }

function Get-DiskLetters($D) {
    @(Get-Partition -DiskNumber $D.Number -ErrorAction SilentlyContinue | Where-Object { Test-Letter $_ } | ForEach-Object { "$($_.DriveLetter):" })
}

function Show-Sticks {
    Say "Sticks you could build on (the disk Windows runs from and internal disks are never shown):"
    $prot = Get-ProtectedDiskNumbers; $any = $false
    foreach ($d in Get-StickDisks) {
        if ($prot -contains $d.Number) { continue }
        $any = $true
        $l = (Get-DiskLetters $d) -join ' '; if (-not $l) { $l = '(no drive letter: use -Disk ' + $d.Number + ')' }
        Say ("  {0,-6} disk {1}   {2} GB   {3}   ({4})" -f $l, $d.Number, (GB $d.Size), $d.FriendlyName, $d.BusType)
    }
    if (-not $any) { Say "  none found. Plug the stick in, wait a few seconds, and try again." }
}

function Resolve-Stick {
    if ($Drive) {
        $l = $Drive.Trim().TrimEnd('\').TrimEnd(':')
        if ($l -notmatch '^[A-Za-z]$') { Stop-Build "`"$Drive`" isn't a drive letter like E." }
        try { $d = Get-Partition -DriveLetter $l -ErrorAction Stop | Get-Disk } catch { Stop-Build "There is no drive $($l.ToUpper()): right now. Run with -List to see the sticks." }
        return $d
    }
    if ($Disk -notmatch '^\d+$') { Stop-Build "-Disk needs a disk number from -List, like -Disk 3." }
    try { return Get-Disk -Number ([int]$Disk) -ErrorAction Stop } catch { Stop-Build "There is no disk $Disk. Run with -List to see the sticks." }
}

function Get-WhyNot($D) {
    $prot = Get-ProtectedDiskNumbers
    if ($prot -contains -1) { return "drive $($script:Unmatched -join ' ') (Windows, this folder, the downloads, the Windows image or the temp folder) couldn't be matched to a disk, so no disk will be erased. Move the Unbrick folder to C: and try again" }
    if ($prot -contains $D.Number) { return "it holds Windows, this folder, the downloads, the Windows image, the temp folder or the page file" }
    if ($D.IsBoot -or $D.IsSystem) { return "Windows runs from it" }
    if (@('USB', 'SD', 'MMC') -notcontains "$($D.BusType)") { return "it is a $($D.BusType) drive, not a USB stick or SD card" }
    if ($D.IsReadOnly) { return "it is read-only (check the lock switch on an SD card)" }
    if ($D.Size -lt 4e9) { return "it is too small ($(GB $D.Size) GB)" }
    if (-not $Gpt -and $D.Size -gt 2199023255552) { return "it is bigger than 2 TB; add -Gpt to use it" }
    return $null
}

function Assert-SameStick($Before) {
    # Right before writing: the disk at that number must still be the one the person confirmed (a stick pulled while
    # they typed frees its number, and the next disk to appear can take it), and must still be one we may erase.
    $now = $null
    try { $now = Get-Disk -Number $Before.Number -ErrorAction Stop } catch {}
    if (-not $now) { Stop-Build "The stick isn't there any more. Plug it back in and run this again." }
    foreach ($k in 'UniqueId', 'SerialNumber', 'Size', 'FriendlyName', 'BusType', 'Location') {
        if ("$($now.$k)" -ne "$($Before.$k)") { Write-Log "disk $($Before.Number) $k was '$($Before.$k)' now '$($now.$k)'"; Stop-Build "Disk $($Before.Number) changed since you confirmed it (was the stick unplugged?)." }
    }
    if ($Drive) {
        $l = $Drive.Trim().TrimEnd('\').TrimEnd(':'); $d2 = $null
        try { $d2 = Get-Partition -DriveLetter $l -ErrorAction Stop | Get-Disk } catch {}
        if (-not $d2 -or $d2.Number -ne $Before.Number) { Stop-Build "Drive $($l.ToUpper()): is not on the stick you confirmed any more." }
    }
    $why = Get-WhyNot $now
    if ($why) { Stop-Build "Can't use that drive any more: $why." }
}

# ---------------- Ventoy ----------------
function Install-Ventoy($D) {
    $script:Step = 'installing the boot menu'
    $zip = Join-Path $DL "ventoy-$Ventoy-windows.zip"
    # unpacked fresh from the checked zip every time, into a new folder of our own: an old unpacked copy (or a file
    # dropped next to it) is never what writes the stick
    $want = ((Read-Manifest) | Where-Object { $_.Name -eq "ventoy-$Ventoy-windows.zip" }).Sha
    if (-not $want -or (Get-Sha256 $zip) -ne $want) { Stop-Build "Ventoy's installer doesn't match its known fingerprint, so it was not used. Run this again to download it afresh." }
    $vdir = Join-Path ([IO.Path]::GetTempPath()) ("unbrick-ventoy-" + [guid]::NewGuid().ToString('N'))
    $script:VentoyDir = $vdir
    Expand-Zip $zip $vdir
    $exe = Join-Path $vdir "ventoy-$Ventoy/Ventoy2Disk.exe"
    if (-not (Test-Path -LiteralPath $exe)) { Stop-Build "Ventoy's installer couldn't be unpacked." }
    $exeDir = Split-Path -Parent $exe
    $vargs = @('VTOYCLI', '/I', "/PhyDrive:$($D.Number)")
    if ($Gpt) { $vargs += '/GPT' }
    if ("$($D.BusType)" -ne 'USB') { $vargs += '/NoUSBCheck' }   # SD card readers; we already checked the drive
    Say "  Writing the boot menu (Ventoy $Ventoy)"
    Write-Log ("run: {0} {1}" -f $exe, ($vargs -join ' '))
    foreach ($f in 'cli_done.txt', 'cli_percent.txt') { $p = Join-Path $exeDir $f; if (Test-Path -LiteralPath $p) { Move-Item -LiteralPath $p -Destination "$p.old" -Force } }
    $proc = Start-Process -FilePath $exe -ArgumentList $vargs -WorkingDirectory $exeDir -PassThru -WindowStyle Hidden
    $null = $proc.Handle
    $last = ''
    while (-not $proc.HasExited) {
        $pc = Join-Path $exeDir 'cli_percent.txt'
        if (Test-Path -LiteralPath $pc) { $v = "$(Get-Content -LiteralPath $pc -Raw -ErrorAction SilentlyContinue)".Trim(); if ($v -and $v -ne $last) { Write-Host -NoNewline "`r    $v%   "; $last = $v } }
        Start-Sleep -Milliseconds 700
    }
    $proc.WaitForExit()
    Write-Host -NoNewline "`r            `r"
    $done = "$(Get-Content -LiteralPath (Join-Path $exeDir 'cli_done.txt') -Raw -ErrorAction SilentlyContinue)".Trim()
    try { Add-Content -LiteralPath $script:Log -Value (Get-Content -LiteralPath (Join-Path $exeDir 'cli_log.txt') -Raw) } catch {}
    Write-Log "ventoy exit=$($proc.ExitCode) done=$done"
    try { Remove-Item -LiteralPath $vdir -Recurse -Force } catch {}   # our own scratch copy
    if ($done -ne '0') { Stop-Build "Ventoy couldn't install its boot menu on the stick. Close any windows showing the stick, unplug it, plug it back in and try again." }
    $parts = @(Get-Partition -DiskNumber $D.Number -ErrorAction SilentlyContinue)
    $p2 = $parts | Where-Object { $_.PartitionNumber -eq 2 }
    if ($parts.Count -lt 2 -or -not $p2 -or [math]::Abs($p2.Size - 33554432) -gt 1048576) { Stop-Build "The stick doesn't show Ventoy's layout after installing. It may be failing or a fake-capacity stick." }
}

function Open-Stick($D) {
    $script:Step = 'opening the new stick'
    $now = $null; try { $now = Get-Disk -Number $D.Number -ErrorAction Stop } catch {}
    if (-not $now -or $now.Size -ne $D.Size -or "$($now.FriendlyName)" -ne "$($D.FriendlyName)" -or (Get-WhyNot $now)) { Stop-Build "The stick changed or went away right after the boot menu was written." }
    for ($i = 0; $i -lt 20; $i++) {
        $p1 = Get-Partition -DiskNumber $D.Number -PartitionNumber 1 -ErrorAction SilentlyContinue
        if (Test-Letter $p1) { break }
        if ($p1 -and $i -eq 5) { try { $p1 | Add-PartitionAccessPath -AssignDriveLetter -ErrorAction Stop } catch { Write-Log ($_ | Out-String) } }
        Start-Sleep -Seconds 1
    }
    if (-not (Test-Letter $p1)) { Stop-Build "Windows didn't give the new stick a drive letter. Unplug it, plug it back in and run this again." }
    try { Set-Volume -DriveLetter $p1.DriveLetter -NewFileSystemLabel $Label -ErrorAction Stop | Out-Null } catch { Write-Log ($_ | Out-String) }
    return "$($p1.DriveLetter):\"
}

# ---------------- the payload, as build.sh lays it out ----------------
function Copy-Big([string] $From, [string] $To) {
    try { Copy-Item -LiteralPath $From -Destination $To -Force }
    catch {
        Write-Log ($_ | Out-String)
        $free = 0; try { $free = (Get-PSDrive -Name $script:M.Substring(0, 1)).Free } catch {}
        if ($free -lt 1e6) { Stop-Build "The stick ran out of space while copying $(Split-Path -Leaf $From)." }
        Stop-Build "Copying $(Split-Path -Leaf $From) to the stick failed. The stick may be failing."
    }
}

function Get-RepoFiles {
    $files = @()
    $git = Get-Command git -ErrorAction SilentlyContinue
    if ((Test-Path -LiteralPath (Join-Path $Here '.git')) -and $git) {
        Push-Location $Here; try { $files = @(& git -c core.quotepath=off ls-files 2>$null) } finally { Pop-Location }
    }
    if (-not $files.Count) {
        $skipDirs = '^(downloads|\.git|\.claude|Reports|Quarantine|Learned|Recovered|Protected|Vault)(/|$)'
        $files = @(Get-ChildItem -LiteralPath $Here -Recurse -File -Force | ForEach-Object { $_.FullName.Substring($Here.Length + 1) -replace '\\', '/' } |
            Where-Object { $_ -notmatch $skipDirs -and $_ -notmatch '(^|/)(ai-keys\.conf|\.gui-url|\.DS_Store)$' })
    }
    $files = $files | Where-Object { $_ -notmatch '^(build\.sh|build-mac\.sh|build\.ps1|build-downloads\.txt|tests-.*|\.github/.*|ventoy/.*|\.gitignore|\.gitattributes|.*\.example)$' }
    $db = Join-Path $Here 'Tools/clamav-db'
    if (Test-Path -LiteralPath $db) { $files += @(Get-ChildItem -LiteralPath $db -File | ForEach-Object { "Tools/clamav-db/$($_.Name)" }) }
    return @($files | Where-Object { Test-Path -LiteralPath (Join-Path $Here $_) -PathType Leaf })
}

function Copy-RepoFile([string] $Rel, [string] $Root) {
    # Scripts for Mac, Linux and the Pi must keep Unix line endings even if git on this PC turned them into Windows ones.
    $src = Join-Path $Here $Rel; $dst = Join-Path $Root $Rel
    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $dst) | Out-Null
    if ($Rel -match '\.(sh|command|py|desktop)$' -or $Rel -match '(^|/)autorun$') {
        $bytes = [IO.File]::ReadAllBytes($src)
        $text = [Text.Encoding]::GetEncoding(28591).GetString($bytes)   # byte-for-byte, whatever the encoding
        if ($text.Contains("`r`n")) { [IO.File]::WriteAllBytes($dst, [Text.Encoding]::GetEncoding(28591).GetBytes($text.Replace("`r`n", "`n"))); return }
    }
    Copy-Item -LiteralPath $src -Destination $dst -Force
}

function Edit-GrubCfg([string[]] $Lines, [string] $Title, [string] $Params) {
    # first "set timeout" -> 3 s, first menu entry renamed, first linux line gets the autorun options
    $out = @(); $t = $false; $m = $false; $l = $false
    foreach ($line in $Lines) {
        if (-not $t -and $line -match '^[ \t]*set timeout=') { $line = $line -replace 'timeout=[0-9]+', 'timeout=3'; $t = $true }
        if (-not $m -and $line -match '^[ \t]*menuentry ') { $line = $line -replace "menuentry +'[^']*'", "menuentry '$Title'"; $m = $true }
        if (-not $l -and $line -match '^[ \t]*linux[ \t]') { $line = "$line $Params"; $l = $true }
        $out += $line
    }
    return ,$out
}

function Edit-SyslinuxCfg([string[]] $Lines, [string] $Title, [string] $Params) {
    # 3 s timeout after the first INCLUDE, first MENU LABEL renamed, first APPEND gets the autorun options
    $out = @(); $i = $false; $m = $false; $a = $false
    foreach ($line in $Lines) {
        if (-not $m -and $line -match '^MENU LABEL ') { $line = "MENU LABEL $Title"; $m = $true }
        if (-not $a -and $line -match '^APPEND ') { $line = "$line $Params"; $a = $true }
        $out += $line
        if (-not $i -and $line -match '^INCLUDE ') { $out += 'TIMEOUT 30'; $i = $true }
    }
    return ,$out
}

function Install-Handsfree([string] $Root) {
    # Windows version of ventoy/install-handsfree.sh: SystemRescue's two boot menus, read from the ISO and patched so
    # the first entry starts Unbrick by itself, plus ventoy.json and autorun. Never fatal.
    $src = Join-Path $Here 'ventoy'
    if (-not (Test-Path -LiteralPath (Join-Path $src 'ventoy.json'))) { return }
    $script:Step = 'setting up hands-free repair'
    Say "  Setting up hands-free repair"
    $params = 'ar_source=/dev/mapper/VentoyPart ar_nowait'
    $title = 'Unbrick hands-free repair (SystemRescue)'
    $vdst = Join-Path $Root 'ventoy'; New-Item -ItemType Directory -Force -Path $vdst | Out-Null
    $ok = $false; $iso = Join-Path $Root $SysRescIso; $img = $null
    try {
        $img = Mount-DiskImage -ImagePath $iso -PassThru -ErrorAction Stop
        $vol = $null
        for ($w = 0; $w -lt 10 -and -not $vol; $w++) { $v = $img | Get-Volume -ErrorAction SilentlyContinue; if ($v -and $v.DriveLetter) { $vol = $v.DriveLetter } else { Start-Sleep -Seconds 1 } }
        if (-not $vol) { throw 'the ISO did not get a drive letter' }
        $g = Get-Content -LiteralPath "$($vol):\boot\grub\grubsrcd.cfg" -ErrorAction Stop
        $s = Get-Content -LiteralPath "$($vol):\sysresccd\boot\syslinux\sysresccd_sys.cfg" -ErrorAction Stop
        $go = Edit-GrubCfg $g $title $params
        $so = Edit-SyslinuxCfg $s $title $params
        $one = { param($lines) @($lines | Where-Object { $_.Contains($params) }).Count -eq 1 }
        if ((& $one $go) -and (& $one $so)) {
            [IO.File]::WriteAllText((Join-Path $vdst 'unbrick-sysrescue-grub.cfg'), (($go -join "`n") + "`n"))
            [IO.File]::WriteAllText((Join-Path $vdst 'unbrick-sysrescue-syslinux.cfg'), (($so -join "`n") + "`n"))
            $ok = $true
        }
    } catch { Write-Log ($_ | Out-String) }
    finally { if ($img) { try { Dismount-DiskImage -ImagePath $iso | Out-Null } catch {} } }
    $json = [IO.File]::ReadAllText((Join-Path $src 'ventoy.json'))
    $json = $json -replace '/systemrescue-[0-9.]*-amd64\.iso', "/$SysRescIso"
    $rz = Get-ChildItem -LiteralPath $Root -Filter 'rescuezilla-*.iso' | Select-Object -First 1
    if ($rz) { $json = $json -replace '/rescuezilla-[^"]*\.iso', "/$($rz.Name)" }
    if (-not $ok) {
        try { $o = $json | ConvertFrom-Json; $o.PSObject.Properties.Remove('conf_replace'); $json = $o | ConvertTo-Json -Depth 10 }
        catch { Say "    hands-free repair: could not set up; the stick boots normally"; return }
    }
    [IO.File]::WriteAllText((Join-Path $vdst 'ventoy.json'), $json)
    if (Test-Path -LiteralPath (Join-Path $src 'autorun')) { Copy-RepoFile 'ventoy/autorun' $Root; Move-Item -LiteralPath (Join-Path $vdst 'autorun') -Destination (Join-Path $Root 'autorun') -Force }
    if ($ok) { Say "    on: SystemRescue starts Unbrick by itself, 8 s after the menu appears" }
    else { Say "    SystemRescue's menus couldn't be read; the stick boots normally and the repair can be started by hand" }
}

function Copy-Payload([string] $M, [int] $Tier) {
    $script:Stage = 'copy'; $script:M = $M
    $T = Join-Path $M 'Tools'
    foreach ($d in 'Windows', 'Mac', 'Linux', 'Pi', 'AI', 'Drivers') { New-Item -ItemType Directory -Force -Path (Join-Path $T $d) | Out-Null }
    $script:Step = 'copying the rescue systems'
    Say "  Copying the rescue systems (this is the long part)"
    foreach ($f in 'HBCD_PE_x64.iso', $SysRescIso, 'rescuezilla-2.6.2-64bit.noble.iso') {
        Say ("    {0} ({1})" -f $f, (Human (Get-Item -LiteralPath (Join-Path $DL $f)).Length)); Copy-Big (Join-Path $DL $f) $M
    }
    Expand-Zip (Join-Path $DL 'mt86plus_9.20_x86_64.iso.zip') $M
    if ($WindowsIso) {
        if (Test-Path -LiteralPath $WindowsIso -PathType Leaf) { Say "    your Windows image"; Copy-Big $WindowsIso (Join-Path $M 'Windows-install.iso') }
        else { Say "    (-WindowsIso points at a file that isn't there; skipped)" }
    }
    $script:Step = 'copying the tools'
    Say "  Copying the tools"
    $tmp = Join-Path $T 'Windows/clamav-tmp'
    Expand-Zip (Join-Path $DL 'clamav-1.5.5.win.x64.zip') $tmp
    $inner = Get-ChildItem -LiteralPath $tmp -Directory | Select-Object -First 1
    if (-not $inner) { Stop-Build "Unpacking the Windows virus scanner failed." }
    Move-Item -LiteralPath $inner.FullName -Destination (Join-Path $T 'Windows/clamav') -Force
    Remove-Item -LiteralPath $tmp -Recurse -Force   # our own, now empty, unpacking folder
    Expand-Zip (Join-Path $DL 'testdisk-7.2.win64.zip') (Join-Path $T 'Windows/testdisk')
    Copy-Big (Join-Path $DL '7zr.exe') (Join-Path $T 'Windows')
    foreach ($a in 'x86_64', 'aarch64') {   # portable Linux/Pi scanners: the scanner, the updater, their libraries and certificates
        $work = Join-Path ([IO.Path]::GetTempPath()) "unbrick-deb-$a"; New-Item -ItemType Directory -Force -Path $work | Out-Null
        $data = Join-Path $work 'data.tar.gz'
        if (-not (Get-DebMember (Join-Path $DL "clamav-1.5.5.linux.$a.deb") 'data.tar.gz' $data)) { Stop-Build "Unpacking the Linux virus scanner failed." }
        $x = Join-Path $work 'x'
        Expand-TarGz $data $x @('usr/local/bin/clamscan', 'usr/local/bin/freshclam', 'usr/local/lib/*.so.*', 'usr/local/etc/*')
        $dst = Join-Path $T "Linux/clamav-$a"
        foreach ($sub in 'bin', 'lib') { New-Item -ItemType Directory -Force -Path (Join-Path $dst $sub) | Out-Null }
        Copy-Item -Path (Join-Path $x 'usr/local/bin/*') -Destination (Join-Path $dst 'bin') -Force
        Copy-Item -Path (Join-Path $x 'usr/local/lib/*.so.*') -Destination (Join-Path $dst 'lib') -Force
        Copy-Item -LiteralPath (Join-Path $x 'usr/local/etc') -Destination $dst -Recurse -Force
        Remove-Item -LiteralPath $work -Recurse -Force   # our own scratch folder
    }
    Expand-Zip (Join-Path $DL 'platform-tools-latest-windows.zip') (Join-Path $T 'Windows')
    Expand-Zip (Join-Path $DL 'platform-tools-latest-linux.zip') (Join-Path $T 'Linux')
    Expand-Zip (Join-Path $DL 'platform-tools-latest-darwin.zip') (Join-Path $T 'Mac')
    Expand-Zip (Join-Path $DL 'python-3.13.11-embed-amd64.zip') (Join-Path $T 'Windows/python')
    Expand-Zip (Join-Path $DL 'SDIO_Update.zip') (Join-Path $T 'Drivers/SDIO')
    Copy-Big (Join-Path $DL 'raspios_lite_arm64.img.xz') (Join-Path $T 'Pi')
    foreach ($b in 'win-cpu-x64.zip', 'ubuntu-x64.tar.gz', 'ubuntu-arm64.tar.gz', 'macos-arm64.tar.gz') { Copy-Big (Join-Path $DL "llama-b13535-bin-$b") (Join-Path $T 'AI') }
    $script:Step = 'copying the offline AI'
    Say "  Copying the offline AI"
    Copy-Big (Join-Path $DL 'qwen2.5-1.5b-instruct-q4_k_m.gguf') (Join-Path $T 'AI')
    if ($Tier -ge 32) { Copy-Big (Join-Path $DL 'qwen2.5-3b-instruct-q4_k_m.gguf') (Join-Path $T 'AI') }
    $script:Step = 'copying Unbrick itself'
    Say "  Copying Unbrick itself"
    foreach ($rel in Get-RepoFiles) { Copy-RepoFile $rel $M }
    Install-Handsfree $M
    Copy-Big (Join-Path $DL 'Unbrick.exe') $M
    Expand-Zip (Join-Path $DL 'Unbrick-Mac.zip') $M -Soft
    $intel = Join-Path $DL 'Unbrick-mac-intel.zip'
    if ((Test-Path -LiteralPath $intel) -and (Get-Item -LiteralPath $intel).Length -gt 0) { Expand-Zip $intel $M -Soft }
    [IO.File]::WriteAllText((Join-Path $M 'stick-size.txt'), "$Tier`n")   # Unix line ending, like build.sh
}

function Update-VirusDefinitions {   # like build.sh: definitions go to Tools\clamav-db next to this script; never fatal
    $script:Step = 'updating virus definitions'
    $cdir = Join-Path $DL 'clamav-1.5.5.win.x64'
    $fc = Get-ChildItem -LiteralPath $cdir -Recurse -Filter 'freshclam.exe' -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $fc) { try { Expand-Zip (Join-Path $DL 'clamav-1.5.5.win.x64.zip') $cdir } catch { return }; $fc = Get-ChildItem -LiteralPath $cdir -Recurse -Filter 'freshclam.exe' | Select-Object -First 1 }
    if (-not $fc) { return }
    Say "  Updating virus definitions"
    $db = Join-Path $Here 'Tools/clamav-db'; New-Item -ItemType Directory -Force -Path $db | Out-Null
    $conf = Join-Path $DL 'freshclam.conf'
    [IO.File]::WriteAllText($conf, "DatabaseDirectory $db`r`nDatabaseMirror database.clamav.net`r`n")
    try {
        $p = Start-Process -FilePath $fc.FullName -ArgumentList @("--config-file=`"$conf`"") -NoNewWindow -Wait -PassThru `
            -RedirectStandardOutput (Join-Path $DL 'freshclam-out.txt') -RedirectStandardError (Join-Path $DL 'freshclam-err.txt')
        if ($p.ExitCode -ne 0) { Say "    virus definitions: update failed, try again later (the stick still works)" }
    } catch { Write-Log ($_ | Out-String); Say "    virus definitions: update failed, try again later (the stick still works)" }
}

function Test-Admin {
    $id = [Security.Principal.WindowsIdentity]::GetCurrent()
    return (New-Object Security.Principal.WindowsPrincipal($id)).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

# ---------------- main ----------------
function Main {
    if ($ListDownloads) { Read-Manifest | ForEach-Object { "{0} {1} {2} {3}" -f $_.Tier, $_.Check, $_.Name, $_.Url }; return }
    if (-not (Test-IsWindows)) { Say "This is the Windows builder. On a Mac use build-mac.sh; on Linux or a Raspberry Pi use build.sh."; return }
    New-Item -ItemType Directory -Force -Path $DL | Out-Null
    $script:Log = Join-Path $DL 'build-windows.log'
    Write-Log "==== build.ps1 size=$Size drive=$Drive disk=$Disk gpt=$Gpt (Windows $([Environment]::OSVersion.Version), PowerShell $($PSVersionTable.PSVersion))"
    if ($List) {
        $script:Step = 'listing the drives'
        try { Show-Sticks } catch { Write-Log ($_ | Out-String); Say "Listing drives needs administrator rights: right-click PowerShell, choose Run as administrator, and try again." }
        return
    }
    if ($Size -notin @('16', '32', '64')) { Say "The size must be 16, 32 or 64, for example:  build.ps1 16 E"; return }
    $tier = [int]$Size
    $target = $null
    if ($Drive -or $Disk) {
        if (-not (Test-Admin)) {
            Say "Building the stick needs administrator rights. Windows will ask you to allow this."
            $a = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-NoExit', '-File', "`"$PSCommandPath`"", $Size)
            if ($Drive) { $a += $Drive }; if ($Disk) { $a += @('-Disk', $Disk) }
            if ($WindowsIso) { $a += @('-WindowsIso', "`"$WindowsIso`"") }; if ($Downloads) { $a += @('-Downloads', "`"$DL`"") }
            if ($Gpt) { $a += '-Gpt' }; if ($Strict) { $a += '-Strict' }
            try { Start-Process -FilePath powershell.exe -Verb RunAs -ArgumentList $a | Out-Null } catch { Say "Administrator rights weren't given, so nothing was changed." }
            return
        }
        $script:Step = 'checking the stick'
        $target = Resolve-Stick
        $why = Get-WhyNot $target
        if ($why) { Say "Can't use that drive: $why."; Say ''; Show-Sticks; return }
    }
    Say "Getting everything for the $tier GB stick (files already downloaded are reused)."
    $total = Get-AllDownloads $tier
    Update-VirusDefinitions
    if (-not $target) { Say "Ready. To build the stick, plug it in and run:  build.ps1 -List   then   build.ps1 $tier E   (E = the stick's drive letter)"; return }

    # the stick may have been swapped while we downloaded: look again, then confirm
    $target = Resolve-Stick
    $why = Get-WhyNot $target
    if ($why) { Say "Can't use that drive: $why."; return }
    $need = [int64]($total * 1.05) + 300000000
    if ($target.Size - 34000000 -lt $need) { Say ("That stick ({0} GB) is too small for the {1} GB build, which needs about {2}." -f (GB $target.Size), $tier, (Human $need)); return }
    $letters = Get-DiskLetters $target
    Say ''
    Say ("  disk {0}   {1}   {2} GB   ({3})   {4}" -f $target.Number, $target.FriendlyName, (GB $target.Size), $target.BusType, ($letters -join ' '))
    foreach ($v in @(Get-Partition -DiskNumber $target.Number -ErrorAction SilentlyContinue | Where-Object { Test-Letter $_ } | Get-Volume -ErrorAction SilentlyContinue)) {
        if ($v.FileSystemLabel) { Say "     holds: $($v.FileSystemLabel)" }
    }
    if ($Drive) { $expect = '{0} {1}' -f $Drive.Trim().TrimEnd('\').TrimEnd(':').ToUpper(), (GB $target.Size) }
    else { $expect = 'disk{0} {1}' -f $target.Number, (GB $target.Size) }
    Say ''
    Say "EVERYTHING on this stick will be erased. To go ahead, type:  $expect"
    $answer = Read-Host '>'
    $norm = (("$answer".ToUpper() -replace 'GB', '' -replace '[^A-Z0-9]', ' ') -replace '\s+', ' ').Trim()
    $want = (($expect.ToUpper() -replace '[^A-Z0-9]', ' ') -replace '\s+', ' ').Trim()
    if ($norm -ne $want) { Say "That didn't match, so nothing was changed."; return }

    Assert-SameStick $target
    $script:Stage = 'disk'
    Install-Ventoy $target
    $M = Open-Stick $target
    Copy-Payload $M $tier
    $script:Stage = 'done'
    $used = 0; try { $used = (Get-PSDrive -Name $M.Substring(0, 1)).Used } catch {}
    Say ''
    Say ("Done: the {0} GB Unbrick stick is built on {1} ({2} used). Eject it in Explorer before unplugging." -f $tier, $M.TrimEnd('\'), (Human $used))
    if ($tier -eq 64) { $packs = 'all driver packs' } else { $packs = 'network + chipset + storage packs' }
    Say "Offline driver packs: on a Windows PC with internet, run Tools\Drivers\SDIO and choose 'Download $packs' to the stick."
    Write-Log 'done'
}

if ($env:UNBRICK_BUILD_TEST -eq 'functions') { return }   # tests load the functions without running anything
try { Main }
catch {
    $e = $_.Exception
    while ($e.InnerException -and -not ($e -is [BuildStop])) { $e = $e.InnerException }
    Say ''
    if ($e -is [BuildStop]) { Say "Stopped: $($e.Message)" }
    else { Say "Stopped: something unexpected went wrong while $($script:Step)." }
    switch ($script:Stage) {
        'disk' { Say "The stick is not finished and won't boot yet. Run the same command again to start it over." }
        'copy' { Say "The stick boots but is missing files. Run the same command again to rebuild it." }
        default { Say "Nothing on any drive was changed." }
    }
    if ($script:Log) { Write-Log ("STOPPED at {0}: {1}" -f $script:Stage, ($_ | Out-String)); Say "(Technical details for a helper are in $($script:Log))" }
    exit 1
}
