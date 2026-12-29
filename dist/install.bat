@echo off
rem Kimyos PC installer - self-elevates through PowerShell (UAC).
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0install.ps1"
