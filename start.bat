@echo off
setlocal
cd /d "%~dp0"

where pythonw >nul 2>nul
if not errorlevel 1 (
  start "" pythonw main.py --window --skip-desktop %*
  exit /b 0
)

where pyw >nul 2>nul
if not errorlevel 1 (
  start "" pyw -3 main.py --window --skip-desktop %*
  exit /b 0
)

echo Python 3 was not found. Install Python 3.12 or newer and add it to PATH.
exit /b 1
