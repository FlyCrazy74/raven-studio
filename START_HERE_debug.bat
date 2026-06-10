@echo off
REM Verbose launcher: runs setup if needed, then launches with all output visible.
setlocal
cd /d "%~dp0"

if not exist "%~dp0.setup_done" (
  call "%~dp0setup.bat"
  if errorlevel 1 ( echo Setup failed. & pause & exit /b 1 )
)

set "VPY=%~dp0.venv\Scripts\python.exe"
if not exist "%VPY%" set "VPY=python"
if exist "%~dp0.browsers" set "PLAYWRIGHT_BROWSERS_PATH=%~dp0.browsers"

echo Launching (debug) with %VPY% ...
"%VPY%" "%~dp0launcher.py"
echo.
echo (closed - window kept open so you can read output)
pause
endlocal
