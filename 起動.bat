@echo off
rem Double-click to start the minutes system. See scripts\start.ps1
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\start.ps1"
if errorlevel 1 (
  echo.
  pause
  exit /b 1
)
timeout /t 10
