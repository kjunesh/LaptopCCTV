@echo off
setlocal EnableExtensions
cd /d "%~dp0.."

net session >nul 2>&1
if errorlevel 1 (
  echo [ERROR] Run restart_service.bat as Administrator.
  exit /b 1
)

set "PYTHON=%CD%\.venv\Scripts\python.exe"
if not exist "%PYTHON%" (
  echo [ERROR] Virtual environment not found: %PYTHON%
  exit /b 1
)

call "%~dp0stop_service.bat"
timeout /t 3 /nobreak >nul
call "%~dp0start_service.bat"
endlocal
