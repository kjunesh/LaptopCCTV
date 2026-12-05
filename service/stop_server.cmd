@echo off
rem Lycandrone Server - desktop "Stop Server" shortcut.
rem Stops the LaptopCCTV Windows service, elevating automatically when needed.
setlocal EnableExtensions
title Lycandrone Server - Stop

rem Re-launch elevated if the current process is not an administrator.
net session >nul 2>&1
if errorlevel 1 (
  powershell -NoProfile -ExecutionPolicy Bypass -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
  exit /b
)

echo Stopping the Lycandrone Server service (LaptopCCTV)...
sc.exe stop LaptopCCTV >nul 2>&1
if errorlevel 1 (
  echo [WARN] Could not request a stop. The service may not be installed.
) else (
  echo Stop requested.
)
echo.
sc.exe query LaptopCCTV
echo.
echo This window will close automatically.
timeout /t 6 >nul
endlocal
