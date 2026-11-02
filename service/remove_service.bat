@echo off
setlocal EnableExtensions
cd /d "%~dp0.."

net session >nul 2>&1
if errorlevel 1 (
  echo [ERROR] Run remove_service.bat as Administrator.
  exit /b 1
)

set "PYTHON=%CD%\.venv\Scripts\python.exe"
if not exist "%PYTHON%" (
  echo [ERROR] Virtual environment not found: %PYTHON%
  exit /b 1
)

echo Stopping the LaptopCCTV service (if present)...
"%PYTHON%" "%~dp0laptopcctv_service.py" --wait 30 stop >nul 2>&1
timeout /t 2 /nobreak >nul

echo Removing the service registration...
"%PYTHON%" "%~dp0laptopcctv_service.py" remove
if errorlevel 1 (
  echo [ERROR] Service removal failed.
  exit /b 1
)

echo The service was removed. Recordings and data were kept.
endlocal
