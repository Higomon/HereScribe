@echo off
rem Open the app. It runs without a window. To quit: Settings, then the last button.
rem With an argument such as --url, it runs in this window instead.
setlocal
set "HOME_DIR=%HERESCRIBE_HOME%"
if not defined HOME_DIR set "HOME_DIR=%LOCALAPPDATA%\HereScribe"
if not exist "%HOME_DIR%\venv\Scripts\pythonw.exe" (
  start "HereScribe" cmd /c "echo Run install.ps1 first. & pause"
  exit /b 1
)
if not "%~1"=="" goto here
start "" "%HOME_DIR%\venv\Scripts\pythonw.exe" -X utf8 -IB "%~dp0..\app\server.py" --background
exit /b 0
:here
chcp 65001 >nul
"%HOME_DIR%\venv\Scripts\python.exe" -X utf8 -IB "%~dp0..\app\server.py" %*
