@echo off
setlocal
set "HOME_DIR=%HERESCRIBE_HOME%"
if not defined HOME_DIR set "HOME_DIR=%LOCALAPPDATA%\HereScribe"
if not exist "%HOME_DIR%\venv\Scripts\python.exe" (
  echo Run install.ps1 first. 1>&2
  exit /b 1
)
"%HOME_DIR%\venv\Scripts\python.exe" -X utf8 -IB "%~dp0..\app\connect.py"
