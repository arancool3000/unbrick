@echo off
:: Windows launcher for the gadgets fixer:  gadgets.bat [command] ...   ("gadgets.bat help" lists them)
:: "hw ..." runs the hardware workarounds (hwfix.ps1). Uses the stick's own Python (Tools\Windows\python).
setlocal
if /i "%~1"=="hw" goto hw
set "PY=%~dp0..\..\..\Tools\Windows\python\python.exe"
if not exist "%PY%" set "PY=python"
"%PY%" -I "%~dp0gadgets.py" %*
exit /b %errorlevel%
:hw
shift /1
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0hwfix.ps1" %1 %2 %3 %4 %5 %6 %7 %8 %9
exit /b %errorlevel%
