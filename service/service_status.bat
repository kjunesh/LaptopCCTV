@echo off
setlocal EnableExtensions
echo LaptopCCTV service status:
sc.exe query LaptopCCTV
if errorlevel 1 (
  echo.
  echo The service is not installed.
  exit /b 1
)
echo.
echo Service configuration:
sc.exe qc LaptopCCTV
endlocal
