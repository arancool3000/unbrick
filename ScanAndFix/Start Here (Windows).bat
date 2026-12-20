@echo off
:: Double-click: opens the Repair Stick in your browser, with admin rights. Text menu if the GUI can't start.
net session >nul 2>&1 || (powershell -NoProfile -Command "Start-Process -Verb RunAs -FilePath '%~f0'" & exit /b)
set PY=%~dp0..\Tools\Windows\python\python.exe
if exist "%PY%" ("%PY%" "%~dp0gui.py" & exit /b)
where python >nul 2>&1 && (python "%~dp0gui.py" & exit /b)
call "%~dp0Windows - Start Here.bat"
