@echo off
setlocal
:: Start menu for Windows. Counts down 10 seconds, then fixes everything safe by itself.
:: Everything runs in this one window, with admin rights asked for once at the start.
title Repair Stick
fltmc >nul 2>&1 && goto admin
if /i "%~1"=="elevated" goto noadmin
set "RS_SELF=%~f0"
powershell -NoProfile -Command "try { Start-Process -FilePath $env:RS_SELF -ArgumentList 'elevated' -Verb RunAs -ErrorAction Stop } catch { exit 1 }" >nul 2>&1
if errorlevel 1 goto noadmin
exit /b
:noadmin
echo.
echo   The Repair Stick needs administrator rights to check and repair this PC, so nothing was changed.
echo   Double-click it again and choose Yes when Windows asks.
echo.
pause
exit /b 1
:admin
where powershell >nul 2>&1 || goto nops
set "PS=powershell -NoProfile -ExecutionPolicy Bypass -File"
echo.
echo   REPAIR STICK
echo.
choice /C SA /N /T 10 /D A /M "  Auto-fix starts in 10 seconds. Press S to stop and choose: "
if errorlevel 2 goto auto
:menu
echo.
echo     1  Fix everything automatically
echo     2  Scan only (change nothing)
echo     3  Scan, and ask me before each fix
echo     4  Show the last report
echo     5  Install Guardian (stays on this PC: hardened Defender + ransomware tripwire + Vault)
echo     6  Ransomware: analyse and find ways to get files back
echo     7  Guardian: turn the network back on after an alarm
echo     8  Guardian: test the freeze-and-dump step, or remove Guardian
echo     Q  Quit
choice /C 12345678Q /N /M "  Choose: "
if errorlevel 9 exit /b 0
if errorlevel 8 goto guardmore
if errorlevel 7 goto reconnect
if errorlevel 6 goto ransom
if errorlevel 5 goto guard
if errorlevel 4 goto lastreport
if errorlevel 3 goto askmode
if errorlevel 2 goto scanmode
:auto
set "MODE=auto"
goto run
:scanmode
set "MODE=scan"
goto run
:askmode
set "MODE=ask"
:run
call "%~dp0Windows - Scan and Fix.bat" %MODE%
goto menu

:lastreport
set "LAST="
for /f "delims=" %%f in ('dir /b /o-d "%~dp0..\Reports\*.txt" 2^>nul') do if not defined LAST set "LAST=%%f"
if not defined LAST goto noreport
start "" notepad "%~dp0..\Reports\%LAST%"
goto menu
:noreport
echo.
echo   No reports yet. Run a scan first.
goto menu

:guard
%PS% "%~dp0guardian.ps1" install
echo.
pause
goto menu

:reconnect
echo.
echo   Only do this once the PC has been cleaned (boot the stick and run a scan first).
choice /C YN /N /M "  Turn the network back on now? [Y/N] "
if errorlevel 2 goto menu
%PS% "%~dp0guardian.ps1" reconnect
echo.
pause
goto menu

:guardmore
echo.
echo     T  Test the freeze-and-dump step (opens and closes a Notepad)
echo     R  Remove Guardian from this PC
echo     B  Back
choice /C TRB /N /M "  Choose: "
if errorlevel 3 goto menu
if errorlevel 2 goto unguard
%PS% "%~dp0guardian.ps1" freeze-test
echo.
pause
goto menu
:unguard
choice /C YN /N /M "  Remove Guardian and put Defender's settings back? [Y/N] "
if errorlevel 2 goto menu
%PS% "%~dp0guardian.ps1" uninstall
echo.
pause
goto menu

:ransom
%PS% "%~dp0ransomware.ps1" -Mode ask
echo.
echo   To unlock encrypted files, open Unbrick and choose Unlock. It uses the Vault on this stick.
echo.
pause
goto menu
:nops
echo.
echo   Windows PowerShell is missing or blocked on this PC, so this can't run here.
echo   Restart the PC from the stick instead (boot menu: Hiren's BootCD PE).
echo.
pause
exit /b 1
