@echo off
setlocal
:: Double-click to scan and repair this Windows PC. It asks for admin rights.
:: Mode: auto (safe fixes by itself), scan (change nothing) or ask (default). Passed on as %1 or MODE.
if not "%~1"=="" set "MODE=%~1"
if /i "%MODE%"=="auto" goto modeok
if /i "%MODE%"=="scan" goto modeok
set "MODE=ask"
:modeok
fltmc >nul 2>&1 && goto admin
if /i "%~2"=="elevated" goto noadmin
set "RS_SELF=%~f0"
powershell -NoProfile -Command "try { Start-Process -FilePath $env:RS_SELF -ArgumentList $env:MODE,'elevated' -Verb RunAs -ErrorAction Stop } catch { exit 1 }" >nul 2>&1
if errorlevel 1 goto noadmin
exit /b
:noadmin
echo.
echo   Scan and Fix needs administrator rights to check and repair this PC, so nothing was changed.
echo   Double-click it again and choose Yes when Windows asks.
echo.
pause
exit /b 1
:admin
where powershell >nul 2>&1 || goto nops
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0windows-scan-fix.ps1" -Mode %MODE%
echo.
pause
exit /b 0
:nops
echo.
echo   Windows PowerShell is missing or blocked on this PC, so this can't run here.
echo   Restart the PC from the stick instead (boot menu: Hiren's BootCD PE).
echo.
pause
exit /b 1
