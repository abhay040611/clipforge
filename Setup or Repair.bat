@echo off
rem Installs or repairs everything the video editor needs. Safe to run any time.
cd /d "%~dp0"
title Video Editor - Setup
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\install.ps1"
echo.
echo   If you saw "Ready." above, everything is installed.
pause
