@echo off
setlocal EnableExtensions
cd /d "%~dp0"
title BQ Lab

set "VENV_PY=%~dp0.venv\Scripts\python.exe"
set "VENV_PYW=%~dp0.venv\Scripts\pythonw.exe"

if exist "%VENV_PY%" goto install

echo Creating virtual environment...
py -3 -m venv "%~dp0.venv"
if exist "%VENV_PY%" goto install
python -m venv "%~dp0.venv"
if exist "%VENV_PY%" goto install

echo.
echo Python 3.10 or newer was not found.
echo Install it from https://www.python.org/downloads/ and run this file again.
pause
exit /b 1

:install
echo Installing dependencies...
"%VENV_PY%" -m pip install --disable-pip-version-check -q -r "%~dp0requirements.txt"
if errorlevel 1 goto pipfail

echo Checking BQ Lab...
"%VENV_PY%" -c "from bqlab.ui.main_window import MainWindow"
if errorlevel 1 goto startfail

echo Starting BQ Lab...
if exist "%VENV_PYW%" (
    start "" "%VENV_PYW%" -m bqlab
    exit /b 0
)
"%VENV_PY%" -m bqlab
if errorlevel 1 goto startfail
exit /b 0

:pipfail
echo.
echo Dependency installation failed.
pause
exit /b 1

:startfail
echo.
echo BQ Lab failed to start. See the messages above.
echo If the window never opens, check %%APPDATA%%\BQLab\logs\bqlab.log
pause
exit /b 1
