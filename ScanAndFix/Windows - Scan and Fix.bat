@echo off
:: Double-click to scan and repair this Windows PC. It asks for admin rights.
:: Mode: auto (safe fixes by itself), scan (change nothing) or ask (default). Passed on as %1 or MODE.
if not "%~1"=="" set MODE=%~1
if "%MODE%"=="" set MODE=ask
net session >nul 2>&1 || (powershell -NoProfile -Command "Start-Process -Verb RunAs -FilePath '%~f0' -ArgumentList '%MODE%'" & exit /b)
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0windows-scan-fix.ps1" -Mode %MODE%
if not "%MODE%"=="auto" pause
