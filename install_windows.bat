@echo off
rem Sets up TrueCadence on Windows: double-click once, and again after an update.
cd /d "%~dp0"
set PY=
py -3 -c "import sys; sys.exit(sys.version_info < (3, 10))" >nul 2>&1 && set PY=py -3
if not defined PY python -c "import sys; sys.exit(sys.version_info < (3, 10))" >nul 2>&1 && set PY=python
if defined PY goto setup

echo Python 3.10 or newer was not found.
where winget >nul 2>&1 || goto byhand
if defined CI goto getpython
choice /c YN /m "Install Python 3.12 now, for this user only"
if errorlevel 2 goto byhand
:getpython
winget install -e --id Python.Python.3.12 --source winget --scope user --silent --accept-source-agreements --accept-package-agreements
rem This window still has the old PATH: use the new Python by its place.
if exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" set PY="%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
if defined PY goto setup

:byhand
echo Install it from https://www.python.org/downloads/ and tick "Add python.exe to PATH", then run this file again.
if not defined CI pause
exit /b 1

:setup
%PY% fetch.py %*
if errorlevel 1 (
  echo.
  echo Setup did not finish. The reason is above.
  if not defined CI pause
  exit /b 1
)
echo.
echo Ready. Start TrueCadence with start_windows.bat
if not defined CI pause
