@echo off
rem Build the Laptop CCTV installer without changing the system execution policy.
rem Usage: build_installer.cmd [build_installer.ps1 arguments]
setlocal
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0build_installer.ps1" %*
exit /b %ERRORLEVEL%
