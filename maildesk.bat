@echo off
setlocal
chcp 65001 >nul
title MailDesk - Local Mail Client
cd /d "%~dp0"
set PYTHONUTF8=1
set PYTHONIOENCODING=utf-8

echo.
echo   MailDesk - local multi-account mail client
echo   ==========================================
echo.

if not exist ".venv\Scripts\python.exe" goto :create_env

".venv\Scripts\python.exe" -c "import fastapi, uvicorn, imapclient, cryptography, nh3, multipart" >nul 2>nul
if errorlevel 1 goto :install_deps
goto :run

:create_env
echo   First run: creating a local Python environment...
where python >nul 2>nul
if errorlevel 1 (
  echo.
  echo   Python 3.11 or newer was not found.
  echo   Install Python from https://www.python.org/downloads/ and try again.
  echo   During installation, enable "Add python.exe to PATH".
  echo.
  pause
  exit /b 1
)
python -m venv .venv
if errorlevel 1 (
  echo   Failed to create the environment.
  pause
  exit /b 1
)

:install_deps
echo   Installing required packages (first run only)...
".venv\Scripts\python.exe" -m pip install --upgrade pip --quiet --disable-pip-version-check
".venv\Scripts\python.exe" -m pip install -r requirements.txt --disable-pip-version-check
if errorlevel 1 (
  echo.
  echo   Dependency installation failed. Check your network connection and try again.
  pause
  exit /b 1
)

:run
".venv\Scripts\python.exe" run.py %*
if errorlevel 1 (
  echo.
  echo   MailDesk stopped with an error. See the messages above.
  pause
)
endlocal
