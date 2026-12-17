$ErrorActionPreference = "Stop"
Set-Location -Path $PSScriptRoot

$venvPython = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
$venvPythonw = Join-Path $PSScriptRoot ".venv\Scripts\pythonw.exe"

if (-not (Test-Path $venvPython)) {
    Write-Host "Creating virtual environment..."
    if (Get-Command py -ErrorAction SilentlyContinue) {
        & py -3 -m venv (Join-Path $PSScriptRoot ".venv")
    } elseif (Get-Command python -ErrorAction SilentlyContinue) {
        & python -m venv (Join-Path $PSScriptRoot ".venv")
    } else {
        throw "Python 3.10 or newer was not found on PATH."
    }
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path $venvPython)) {
        throw "Could not create the virtual environment."
    }
}

Write-Host "Installing dependencies..."
& $venvPython -m pip install --disable-pip-version-check -q -r (Join-Path $PSScriptRoot "requirements.txt")
if ($LASTEXITCODE -ne 0) {
    throw "Dependency installation failed."
}

Write-Host "Checking BQ Lab..."
& $venvPython -c "from bqlab.ui.main_window import MainWindow"
if ($LASTEXITCODE -ne 0) {
    throw "BQ Lab failed to start. See the messages above."
}

Write-Host "Starting BQ Lab..."
if (Test-Path $venvPythonw) {
    Start-Process -FilePath $venvPythonw -ArgumentList @("-m", "bqlab") -WorkingDirectory $PSScriptRoot
    exit 0
}

& $venvPython -m bqlab
exit $LASTEXITCODE
