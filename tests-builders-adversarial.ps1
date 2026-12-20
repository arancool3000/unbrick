# Adversarial tests for build.ps1's drive checks and unpackers, with pretend disks (runs under pwsh on a Mac or Linux,
# or Windows PowerShell). Nothing real is touched: Get-Disk, Get-Partition and Get-CimInstance are stand-ins.
#   pwsh -NoProfile -File tests-builders-adversarial.ps1
$ErrorActionPreference = 'Stop'
$env:UNBRICK_BUILD_TEST = 'functions'
. (Join-Path $PSScriptRoot 'build.ps1')
$ErrorActionPreference = 'Continue'
$script:pass = 0; $script:fail = 0
function Ok($m) { $script:pass++; Write-Host "  ok    $m" }
function Bad($m) { $script:fail++; Write-Host "  FAIL  $m" }
function Check($m, [scriptblock] $b) { $r = $false; try { $r = & $b } catch { $r = $false }; if ($r) { Ok $m } else { Bad $m } }
function Throws($m, [scriptblock] $b) { try { & $b; Bad "$m (went ahead)" } catch { if ($_.Exception -is [BuildStop]) { Ok "$m ($($_.Exception.Message))" } else { Bad "$m (raw error: $($_.Exception.Message))" } } }

# ---- pretend disks ----
function New-D($n, $bus, $size, $name, $serial, [switch] $Boot) {
    [pscustomobject]@{ Number = $n; BusType = $bus; Size = [int64]$size; FriendlyName = $name; SerialNumber = $serial; UniqueId = "UID-$serial"
                       Location = "Port $n"; IsBoot = [bool]$Boot; IsSystem = [bool]$Boot; IsReadOnly = $false }
}
function Reset-World {
    $global:Disks = @((New-D 0 'NVMe' 512e9 'Internal SSD' 'S0' -Boot), (New-D 1 'SATA' 2e12 'Backup HDD' 'S1'), (New-D 2 'USB' 16e9 'Pretend Stick' 'S2'))
    $global:Letters = @{ 'C' = 0; 'D' = 1; 'E' = 2 }
    $global:Net = @()
    $env:SystemDrive = 'C:'
    $script:Here = 'C:\Users\me\unbrick'; $script:DL = 'C:\Users\me\unbrick\downloads'; $script:WindowsIso = ''; $script:Drive = ''
}
function global:Get-Disk {
    [CmdletBinding()] param([Parameter(ValueFromPipeline = $true)] $InputObject, [int] $Number = -99)
    process {
        if ($InputObject) { return @($global:Disks | Where-Object { $_.Number -eq $InputObject.DiskNumber })[0] }
        if ($Number -ne -99) { $d = @($global:Disks | Where-Object { $_.Number -eq $Number }); if (-not $d) { throw "No MSFT_Disk objects found" }; return $d[0] }
        return $global:Disks
    }
}
function global:Get-Partition {
    [CmdletBinding()] param([string] $DriveLetter, [int] $DiskNumber = -99, [int] $PartitionNumber = 0)
    if ($DriveLetter) {
        $l = $DriveLetter.ToUpper()
        if (-not $global:Letters.ContainsKey($l)) { throw "No MSFT_Partition objects found with property 'DriveLetter' equal to '$l'" }
        return [pscustomobject]@{ DiskNumber = $global:Letters[$l]; DriveLetter = [char]$l; PartitionNumber = 1; Size = 1 }
    }
    return @($global:Letters.Keys | Where-Object { $global:Letters[$_] -eq $DiskNumber } | ForEach-Object { [pscustomobject]@{ DiskNumber = $DiskNumber; DriveLetter = [char]$_; PartitionNumber = 1; Size = 1 } })
}
function global:Get-CimInstance {
    [CmdletBinding()] param([Parameter(Position = 0)] [string] $ClassName, [string] $Filter)
    if ($ClassName -eq 'Win32_LogicalDisk' -and $Filter -match "DeviceID='([A-Z]):'") { $t = 3; if ($global:Net -contains $Matches[1]) { $t = 4 }; return [pscustomobject]@{ DriveType = $t } }
    return @()
}
function Disk($n) { @($global:Disks | Where-Object { $_.Number -eq $n })[0] }

Write-Host "== build.ps1: which disks may be erased"
Reset-World
Check "the pretend USB stick may be used" { -not (Get-WhyNot (Disk 2)) }
Check "the Windows disk is refused" { [bool](Get-WhyNot (Disk 0)) }
Check "an internal SATA backup disk is refused" { [bool](Get-WhyNot (Disk 1)) }
Check "only the stick is listed" { $o = (Show-Sticks 6>&1 | Out-String); $o -match 'Pretend Stick' -and $o -notmatch 'Internal SSD|Backup HDD' }
Reset-World; $script:WindowsIso = 'E:\Win11.iso'
Check "refused when the Windows image to copy is on the stick" { "$(Get-WhyNot (Disk 2))" -match 'Windows image' }
Reset-World; $script:Here = 'E:\unbrick'; $script:DL = 'E:\unbrick\downloads'
Check "refused when this folder is on the stick" { [bool](Get-WhyNot (Disk 2)) }
Reset-World; $script:Here = 'X:\unbrick'; $script:DL = 'X:\unbrick\downloads'   # SUBST X: E:\  -> no partition for X:
Check "refused when this folder's drive (a SUBST drive) can't be matched to a disk" { "$(Get-WhyNot (Disk 2))" -match 'X:' }
Reset-World; $script:Here = 'X:\unbrick'; $script:DL = 'C:\dl'; $global:Net = @('X')
Check "a network drive holding this folder doesn't block the build" { -not (Get-WhyNot (Disk 2)) }
Reset-World; $script:Here = '\\server\share\unbrick'
Check "a \\server\share folder doesn't block the build" { -not (Get-WhyNot (Disk 2)) }
Reset-World; Remove-Item Env:SystemDrive
Check "refused when it can't tell which drive Windows is on" { [bool](Get-WhyNot (Disk 2)) }
Reset-World; $global:Disks[2].IsBoot = $true
Check "a Windows To Go stick that Windows is running from is refused" { [bool](Get-WhyNot (Disk 2)) }
Reset-World; $global:Disks[2].BusType = 'SD'
Check "an SD card in a built-in reader may be used" { -not (Get-WhyNot (Disk 2)) }
foreach ($b in 'NVMe', 'SATA', 'SAS', 'RAID', 'Virtual', 'File Backed Virtual', 'iSCSI', 'Spaces', '') {
    Reset-World; $global:Disks[2].BusType = $b
    Check "bus type '$b' refused" { [bool](Get-WhyNot (Disk 2)) }
}

Write-Host "== build.ps1: the disk must still be the confirmed stick when writing starts"
Reset-World; $snap = Disk 2
Check "unchanged stick passes" { Assert-SameStick $snap; $true }
Reset-World; $snap = Disk 2; $global:Disks = @($global:Disks[0], $global:Disks[1], (New-D 2 'SATA' 16e9 'Pretend Stick' 'S9'))
Throws "stick pulled, an internal disk took number 2" { Assert-SameStick $snap }
Reset-World; $snap = Disk 2; $global:Disks = @($global:Disks[0], $global:Disks[1], (New-D 2 'USB' 16e9 'Pretend Stick' 'S7'))
Throws "stick pulled, another stick of the same model and size took number 2" { Assert-SameStick $snap }
Reset-World; $snap = Disk 2; $global:Disks = @($global:Disks[0], $global:Disks[1])
Throws "stick pulled, nothing in its place" { Assert-SameStick $snap }
Reset-World; $snap = Disk 2; $script:Drive = 'E'; $global:Letters['E'] = 1
Throws "the letter E: now belongs to another disk" { Assert-SameStick $snap }
Reset-World; $snap = Disk 2; $script:WindowsIso = 'E:\Win11.iso'
Throws "the stick became protected after the check" { Assert-SameStick $snap }

Write-Host "== build.ps1: unpackers stay inside their folder"
$T = Join-Path ([IO.Path]::GetTempPath()) ("unbrick-advps-" + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Force -Path $T | Out-Null
$script:Log = Join-Path $T 'log.txt'
try {
    $py = @'
import sys, zipfile, tarfile, io, os
t = sys.argv[1]
with zipfile.ZipFile(os.path.join(t, 'evil.zip'), 'w') as z:
    z.writestr('ok.txt', 'fine')
    z.writestr('../ToolsX/evil.txt', 'sibling folder with the same prefix')
    z.writestr('../../evil2.txt', 'two up')
    z.writestr('sub/../../evil3.txt', 'via a subfolder')
with tarfile.open(os.path.join(t, 'evil.tar.gz'), 'w:gz') as tf:
    def add(name, data=b'x', link=None):
        ti = tarfile.TarInfo(name)
        if link: ti.type = tarfile.SYMTYPE; ti.linkname = link; tf.addfile(ti)
        else: ti.size = len(data); tf.addfile(ti, io.BytesIO(data))
    add('./usr/local/bin/clamscan', b'scanner')
    add('./usr/local/etc/../../../../escape.txt', b'escaped')
    add('./usr/local/lib/libok.so.1', b'lib')
    add('./usr/local/lib/libgood.so.2', link='libok.so.1')
    add('./usr/local/lib/libsecret.so.1', link='../../../../../secret.txt')
open(os.path.join(t, 'secret.txt'), 'w').write('a file outside the archive')
'@
    $pyf = Join-Path $T 'mk.py'; [IO.File]::WriteAllText($pyf, $py); & python3 -I $pyf $T
    $tools = Join-Path $T 'Tools'
    Expand-Zip (Join-Path $T 'evil.zip') $tools -Soft
    Check "zip: normal file unpacked" { Test-Path -LiteralPath (Join-Path $tools 'ok.txt') }
    Check "zip: '../ToolsX/' (same-prefix sibling folder) not written" { -not (Test-Path -LiteralPath (Join-Path $T 'ToolsX')) }
    Check "zip: '../../' and 'sub/../../' not written" { -not (Test-Path -LiteralPath (Join-Path (Split-Path -Parent $T) 'evil2.txt')) -and -not (Test-Path -LiteralPath (Join-Path (Split-Path -Parent $T) 'evil3.txt')) }
    $x = Join-Path $T 'x/y'
    Expand-TarGz (Join-Path $T 'evil.tar.gz') $x @('usr/local/bin/clamscan', 'usr/local/lib/*.so.*', 'usr/local/etc/*')
    Check "tar: wanted file unpacked" { (Get-Content -Raw (Join-Path $x 'usr/local/bin/clamscan')) -eq 'scanner' }
    Check "tar: 'usr/local/etc/../../../../escape.txt' not written outside" { -not (Get-ChildItem -LiteralPath $T -Recurse -Filter 'escape.txt') }
    Check "tar: a link inside the archive becomes a copy" { (Get-Content -Raw (Join-Path $x 'usr/local/lib/libgood.so.2')) -eq 'lib' }
    Check "tar: a link pointing outside the archive does not copy that outside file in" { -not (Test-Path -LiteralPath (Join-Path $x 'usr/local/lib/libsecret.so.1')) }
} finally { Remove-Item -LiteralPath $T -Recurse -Force -ErrorAction SilentlyContinue }

Write-Host ""
Write-Host "$($script:pass) passed, $($script:fail) failed"
if ($script:fail) { exit 1 }
