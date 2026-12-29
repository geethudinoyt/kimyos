@echo off
rem Kimyos PC uninstaller - self-elevates through PowerShell (UAC).
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0uninstall.ps1"
