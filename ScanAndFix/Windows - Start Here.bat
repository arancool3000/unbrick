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
echo     Q  Quit
choice /C 1234Q /N /M "  Choose: "
if errorlevel 5 exit /b
if errorlevel 4 (for /f "delims=" %%f in ('dir /b /o-d "%~dp0..\Reports\*.txt" 2^>nul') do (notepad "%~dp0..\Reports\%%f" & goto menu)) & goto menu
if errorlevel 3 (set MODE=ask& goto run)
if errorlevel 2 (set MODE=scan& goto run)
:auto
set MODE=auto
:run
call "%~dp0Windows - Scan and Fix.bat"
goto menu
