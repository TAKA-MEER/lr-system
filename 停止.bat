@echo off
rem Double-click to stop the minutes system. See scripts\stop.ps1
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\stop.ps1"
echo.
pause
