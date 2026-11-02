@echo off
setlocal EnableExtensions
cd /d "%~dp0.."

net session >nul 2>&1
if errorlevel 1 (
  echo [ERROR] Run install_service.bat as Administrator.
  exit /b 1
)

set "PYTHON=%CD%\.venv\Scripts\python.exe"
if not exist "%PYTHON%" (
  echo [ERROR] Virtual environment not found: %PYTHON%
  echo Run the installer or create .venv with backend\requirements.txt first.
  exit /b 1
)

rem pywin32 normally moves its service host into the venv root during install.
rem Copy it first so registration works even when the original is locked.
set "SERVICE_HOST=%CD%\.venv\pythonservice.exe"
set "BUNDLED_HOST=%CD%\.venv\Lib\site-packages\win32\pythonservice.exe"
if not exist "%SERVICE_HOST%" if exist "%BUNDLED_HOST%" copy /Y "%BUNDLED_HOST%" "%SERVICE_HOST%" >nul
if not exist "%SERVICE_HOST%" (
  echo [ERROR] pywin32 service host not found. Run:
  echo   .venv\Scripts\python.exe -m pip install pywin32
  exit /b 1
)

echo [1/3] Registering the LaptopCCTV Windows service...
"%PYTHON%" "%~dp0laptopcctv_service.py" --startup auto install
if errorlevel 1 (
  echo [ERROR] Service registration failed.
  exit /b 1
)

sc.exe failure LaptopCCTV reset= 86400 actions= restart/5000/restart/15000/restart/60000 >nul 2>&1

echo [2/3] Starting the service...
"%PYTHON%" "%~dp0laptopcctv_service.py" --wait 30 start
if errorlevel 1 (
  echo [ERROR] Service start failed. Check logs\service.log and the Windows Event Viewer.
  exit /b 1
)

echo [3/3] Service status:
sc.exe query LaptopCCTV
echo.
echo Open http://127.0.0.1:8080/ to finish setup.
echo The first-run setup token is in the data directory: config\setup_token.txt
endlocal
