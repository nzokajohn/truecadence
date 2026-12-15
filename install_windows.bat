@echo off
rem Sets up TrueCadence on Windows: double-click once, and again after an update.
cd /d "%~dp0"
set PY=
py -3 -c "import sys; sys.exit(sys.version_info < (3, 10))" >nul 2>&1 && set PY=py -3
if not defined PY python -c "import sys; sys.exit(sys.version_info < (3, 10))" >nul 2>&1 && set PY=python
if not defined PY (
  echo Python 3.10 or newer was not found.
  echo Install it from https://www.python.org/downloads/ and tick "Add python.exe to PATH", then run this file again.
  if not defined CI pause
  exit /b 1
)
%PY% fetch.py
if errorlevel 1 (
  echo.
  echo Setup did not finish. The reason is above.
  if not defined CI pause
  exit /b 1
)
echo.
echo Ready. Start TrueCadence with start_windows.bat
if not defined CI pause
