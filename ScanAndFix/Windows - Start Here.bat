@echo off
:: Start menu for Windows. Counts down 10 seconds, then fixes everything safe by itself.
title Repair Stick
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
echo     6  Ransomware: analyse and try to decrypt
echo     Q  Quit
choice /C 123456Q /N /M "  Choose: "
if errorlevel 7 exit /b
if errorlevel 6 (powershell -NoProfile -ExecutionPolicy Bypass -Command "Start-Process powershell -Verb RunAs -ArgumentList '-NoExit -ExecutionPolicy Bypass -File \"%~dp0ransomware.ps1\" -Mode ask'" & echo   For decryption: python analyze-ransomware.py --encrypted FILE --original VaultCopy --decrypt-dir FOLDER & goto menu)
if errorlevel 5 (powershell -NoProfile -ExecutionPolicy Bypass -Command "Start-Process powershell -Verb RunAs -ArgumentList '-NoExit -ExecutionPolicy Bypass -File \"%~dp0guardian.ps1\" install'" & goto menu)
if errorlevel 4 (for /f "delims=" %%f in ('dir /b /o-d "%~dp0..\Reports\*.txt" 2^>nul') do (notepad "%~dp0..\Reports\%%f" & goto menu)) & goto menu
if errorlevel 3 (set MODE=ask& goto run)
if errorlevel 2 (set MODE=scan& goto run)
:auto
set MODE=auto
:run
call "%~dp0Windows - Scan and Fix.bat"
goto menu
