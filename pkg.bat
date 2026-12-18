@echo off
setlocal EnableExtensions
cd /d "%~dp0"
title Package BQ Lab

set "VENV_PY=%~dp0.venv\Scripts\python.exe"
set "ICON=%~dp0bqlab\assets\bqlab.ico"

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
if not exist "%ICON%" (
    echo The application icon is missing:
    echo   %ICON%
    pause
    exit /b 1
)

echo Installing dependencies and PyInstaller...
"%VENV_PY%" -m pip install --disable-pip-version-check -q -r "%~dp0requirements.txt" pyinstaller
if errorlevel 1 goto pipfail

echo Building dist\BQLab.exe ...
"%VENV_PY%" -m PyInstaller --noconfirm --clean --onefile --windowed --name BQLab --icon "%ICON%" --paths "%~dp0." --add-data "%~dp0bqlab\assets;bqlab\assets" --collect-submodules bqlab --collect-all pyarrow --collect-all winpty --hidden-import openpyxl --hidden-import google.cloud.bigquery --hidden-import google.oauth2.service_account --hidden-import google.oauth2.credentials --hidden-import google.cloud.storage "%~dp0bqlab\__main__.py"
if errorlevel 1 goto buildfail

echo.
echo Built %~dp0dist\BQLab.exe
echo The red icon is embedded in that file.
exit /b 0

:pipfail
echo.
echo Dependency installation failed.
pause
exit /b 1

:buildfail
echo.
echo PyInstaller failed. See the messages above.
pause
exit /b 1
