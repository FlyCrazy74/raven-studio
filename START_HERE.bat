@echo off
REM ============================================================
REM  RAVEN visible worker. For the normal HIDDEN launch, double-click START_HERE.vbs.
REM  Run THIS .bat directly when you WANT a visible console (or it runs once for first-
REM  time setup if no bundled python is present). Fully portable: bundled python-embed\
REM  + libs\ (no install, no internet).
REM ============================================================
setlocal
cd /d "%~dp0"
if exist "%~dp0.browsers" set "PLAYWRIGHT_BROWSERS_PATH=%~dp0.browsers"

set "PYEXE="
if exist "%~dp0python-embed\python.exe"        set "PYEXE=%~dp0python-embed\python.exe"
if not defined PYEXE if exist "%~dp0.venv\Scripts\python.exe" set "PYEXE=%~dp0.venv\Scripts\python.exe"

REM first-time setup only if there's no python AND no libs (build env from wheels)
if not defined PYEXE if not exist "%~dp0libs" (
  call "%~dp0setup.bat"
  if errorlevel 1 ( echo Setup failed. & pause & exit /b 1 )
  if exist "%~dp0python-embed\python.exe"        set "PYEXE=%~dp0python-embed\python.exe"
  if not defined PYEXE if exist "%~dp0.venv\Scripts\python.exe" set "PYEXE=%~dp0.venv\Scripts\python.exe"
)
if not defined PYEXE set "PYEXE=python"

echo Starting RAVEN (visible console)... close the app window to quit.
"%PYEXE%" "%~dp0launcher.py"
endlocal
exit /b 0
