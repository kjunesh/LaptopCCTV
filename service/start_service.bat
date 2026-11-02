@echo off
setlocal EnableExtensions
cd /d "%~dp0.."

net session >nul 2>&1
if errorlevel 1 (
  echo [ERROR] Run start_service.bat as Administrator.
  exit /b 1
)

set "PYTHON=%CD%\.venv\Scripts\python.exe"
if not exist "%PYTHON%" (
  echo [ERROR] Virtual environment not found: %PYTHON%
  exit /b 1
)

"%PYTHON%" "%~dp0laptopcctv_service.py" --wait 30 start
if errorlevel 1 (
  echo [ERROR] Service start failed. Check logs\service.log.
  exit /b 1
)
sc.exe query LaptopCCTV
endlocal
