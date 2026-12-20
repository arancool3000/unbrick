@echo off
:: Double-click to scan and repair this Windows PC. It asks for admin rights.
net session >nul 2>&1 || (powershell -NoProfile -Command "Start-Process -Verb RunAs -FilePath '%~f0'" & exit /b)
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0windows-scan-fix.ps1"
pause
