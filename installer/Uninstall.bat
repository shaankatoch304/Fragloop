@echo off
title Fragloop Uninstaller
cd /d "%TEMP%"
if not exist "%~dp0uninstall.ps1" (
    echo uninstall.ps1 is missing next to Uninstall.bat.
    pause
    exit /b 1
)
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0uninstall.ps1"
if errorlevel 1 pause
