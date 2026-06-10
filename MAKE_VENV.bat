@echo off
REM Force-create a local .venv from the vendored wheels (offline) and launch with it.
REM Use this if you prefer a virtualenv over the bundled python-embed, or to repair things.
setlocal
cd /d "%~dp0"
set "PYBASE=python"
where py >nul 2>&1 && set "PYBASE=py"
if not exist "%~dp0.venv\Scripts\python.exe" (
  echo Creating .venv ...
  %PYBASE% -m venv "%~dp0.venv" || ( echo venv failed & pause & exit /b 1 )
)
set "VPY=%~dp0.venv\Scripts\python.exe"
echo Installing playwright into .venv from local wheels (offline) ...
"%VPY%" -m pip install --no-index --find-links "%~dp0wheels" -r "%~dp0requirements.txt" || ( echo pip failed & pause & exit /b 1 )
if exist "%~dp0.browsers" set "PLAYWRIGHT_BROWSERS_PATH=%~dp0.browsers"
echo .venv ready. Launching ...
"%~dp0.venv\Scripts\python.exe" "%~dp0launcher.py"
pause
endlocal
