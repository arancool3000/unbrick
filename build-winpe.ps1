# Unbrick Windows Recover (Windows PE edition) - build it yourself, for your own sticks.
#
# Microsoft's Windows PE may not be redistributed, so Unbrick can't ship this ready-made. This script builds it on
# YOUR Windows PC from Microsoft's own free tools, adds Unbrick's Windows repair tools and menu, and writes
# "Unbrick Windows Recover.iso". Copy that ISO onto the Unbrick stick: it appears in the start menu.
#
# Needs (one time, free from Microsoft): the Windows ADK and its "Windows PE add-on".
#   https://learn.microsoft.com/windows-hardware/get-started/adk-install
# Run in an administrator PowerShell, from the stick or a copy of the Unbrick folder:
#   powershell -ExecutionPolicy Bypass -File build-winpe.ps1 [-Out D:\]
param([string]$Out = (Split-Path -Parent $MyInvocation.MyCommand.Path), [string]$Arch = 'amd64')
$ErrorActionPreference = 'Stop'
function Say($t) { Write-Host "  $t" }
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
try {
  if (-not ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole('Administrators')) {
    Say 'Run this from an administrator PowerShell (right-click PowerShell > Run as administrator).'; exit 1 }
  $adk = "${env:ProgramFiles(x86)}\Windows Kits\10\Assessment and Deployment Kit"
  $pe  = "$adk\Windows Preinstallation Environment"
  if (-not (Test-Path "$pe\copype.cmd")) {
    Say "Microsoft's Windows ADK and its Windows PE add-on aren't installed yet. Get both (free) from:"
    Say 'https://learn.microsoft.com/windows-hardware/get-started/adk-install  then run this again.'; exit 1 }
  $env:Path = "$adk\Deployment Tools\$Arch\DISM;$adk\Deployment Tools\$Arch\Oscdimg;$pe;$env:Path"
  $work = Join-Path $env:TEMP "unbrick-winpe"; $mnt = "$work\mount"
  if (Test-Path $work) { Remove-Item -Recurse -Force $work }

  Say '1/5 Making a fresh Windows PE (Microsoft''s copype)...'
  cmd /c "`"$pe\copype.cmd`" $Arch `"$work`"" | Out-Null
  Say '2/5 Opening it...'
  Dism /Mount-Image /ImageFile:"$work\media\sources\boot.wim" /Index:1 /MountDir:"$mnt" /Quiet | Out-Null

  Say '3/5 Adding PowerShell, disk and network tools...'
  $oc = "$pe\$Arch\WinPE_OCs"
  foreach ($p in 'WinPE-WMI','WinPE-NetFX','WinPE-Scripting','WinPE-PowerShell','WinPE-StorageWMI','WinPE-DismCmdlets','WinPE-SecureStartup','WinPE-EnhancedStorage','WinPE-WiFi-Package') {
    if (Test-Path "$oc\$p.cab") {
      Dism /Image:"$mnt" /Add-Package /PackagePath:"$oc\$p.cab" /Quiet | Out-Null
      if (Test-Path "$oc\en-us\$p`_en-us.cab") { Dism /Image:"$mnt" /Add-Package /PackagePath:"$oc\en-us\$p`_en-us.cab" /Quiet | Out-Null } } }

  Say '4/5 Adding Unbrick (repair scripts, virus scanner, menu)...'
  $u = "$mnt\Unbrick"; New-Item -ItemType Directory -Force $u | Out-Null
  Copy-Item -Recurse "$Root\ScanAndFix" $u
  if (Test-Path "$Root\Tools\Windows") { New-Item -ItemType Directory -Force "$u\Tools" | Out-Null; Copy-Item -Recurse "$Root\Tools\Windows" "$u\Tools\" }
  if (Test-Path "$Root\Tools\3rdparty") { New-Item -ItemType Directory -Force "$u\Tools" | Out-Null; Copy-Item -Recurse "$Root\Tools\3rdparty" "$u\Tools\" }
  if (Test-Path "$Root\Tools\clamav-db") { Copy-Item -Recurse "$Root\Tools\clamav-db" "$u\Tools\" }
  @'
@echo off
wpeinit
title Unbrick Windows Recover
powershell -NoProfile -ExecutionPolicy Bypass -File X:\Unbrick\ScanAndFix\winpe-menu.ps1
'@ | Set-Content -Encoding ASCII "$mnt\Windows\System32\startnet.cmd"
  Dism /Unmount-Image /MountDir:"$mnt" /Commit /Quiet | Out-Null

  Say '5/5 Writing the ISO...'
  $iso = Join-Path $Out 'Unbrick Windows Recover.iso'
  cmd /c "`"$pe\MakeWinPEMedia.cmd`" /ISO /F `"$work`" `"$iso`"" | Out-Null
  Remove-Item -Recurse -Force $work
  Say "Done: $iso"
  Say 'Copy it onto the Unbrick stick. It shows up in the start menu as "Unbrick Windows Recover".'
  Say 'This copy is for your own use: Microsoft''s licence does not allow sharing Windows PE.'
} catch {
  Say "The build stopped: $($_.Exception.Message)"
  if (Test-Path $mnt) { Dism /Unmount-Image /MountDir:"$mnt" /Discard /Quiet | Out-Null }
  exit 1
}
