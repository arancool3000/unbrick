@echo off
setlocal
:: Double-click: opens the Repair Stick app in your browser, with admin rights. Text menu if the app can't start.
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
:: missing extras (virus definitions first) download in the background, hidden; repairs don't wait
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0finish-stick.ps1" fetch -Background -Quiet >nul 2>&1
set "PY=%~dp0..\Tools\Windows\python\python.exe"
if not exist "%PY%" goto syspy
"%PY%" "%~dp0gui.py"
if not errorlevel 1 exit /b 0
goto textmenu
:syspy
python -c "import sys" >nul 2>&1 || goto textmenu
python "%~dp0gui.py"
if not errorlevel 1 exit /b 0
:textmenu
echo.
echo   The app could not start, so here is the text menu instead.
call "%~dp0Windows - Start Here.bat"
exit /b
:nops
echo.
echo   Windows PowerShell is missing or blocked on this PC, so this can't run here.
echo   Restart the PC from the stick instead (boot menu: Hiren's BootCD PE).
echo.
pause
exit /b 1
