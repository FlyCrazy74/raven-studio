@echo off
REM ============================================================
REM  First-run setup (visible). Creates a LOCAL, portable env:
REM    .venv\        - a virtualenv with playwright installed
REM    .browsers\    - Chromium downloaded here (not system-wide)
REM    .setup_done   - marker so this only runs once
REM  Re-run this file manually any time to repair the environment.
REM ============================================================
setlocal
cd /d "%~dp0"
echo ============================================================
echo   Setting up the app environment (first run only)...
echo   This installs Playwright + Chromium into this folder.
echo   It can take a minute or two. Please wait.
echo ============================================================
echo.

REM --- find a base Python to bootstrap from ---
set "PYBASE="
where py >nul 2>&1 && set "PYBASE=py"
if not defined PYBASE ( where python >nul 2>&1 && set "PYBASE=python" )
if not defined PYBASE (
  echo [ERROR] No Python found on PATH. Install Python 3.x from python.org, then re-run setup.bat.
  echo.
  pause
  exit /b 1
)

REM --- create the local venv if missing ---
if not exist "%~dp0.venv\Scripts\python.exe" (
  echo [1/3] Creating local virtual environment in .venv ...
  %PYBASE% -m venv "%~dp0.venv"
  if errorlevel 1 ( echo [ERROR] venv creation failed. & pause & exit /b 1 )
) else (
  echo [1/3] .venv already exists - reusing.
)

set "VPY=%~dp0.venv\Scripts\python.exe"

REM --- install playwright into the venv ---
echo [2/3] Installing Playwright into .venv ...
"%VPY%" -m pip install --upgrade pip >nul 2>&1
REM Prefer pre-downloaded wheels (offline + fast + version-locked) if a wheels\ folder
REM is present; otherwise fetch the pinned version from PyPI.
if exist "%~dp0wheels\*.whl" (
  echo       using pre-downloaded wheels in .\wheels (offline, version-locked)
  "%VPY%" -m pip install --no-index --find-links "%~dp0wheels" -r "%~dp0requirements.txt"
) else (
  echo       downloading the pinned version from PyPI
  "%VPY%" -m pip install -r "%~dp0requirements.txt"
)
if errorlevel 1 ( echo [ERROR] pip install playwright failed. & pause & exit /b 1 )

REM --- Chromium: use the VENDORED copy in .browsers if present; else download once ---
set "PLAYWRIGHT_BROWSERS_PATH=%~dp0.browsers"
dir /b "%~dp0.browsers\chromium-*" >nul 2>&1
if %errorlevel%==0 (
  echo [3/3] Chromium already vendored in .browsers - skipping download (offline).
) else (
  echo [3/3] Chromium not found locally - downloading once into .browsers ...
  "%VPY%" -m playwright install chromium
  if errorlevel 1 ( echo [ERROR] chromium install failed. & pause & exit /b 1 )
)

REM --- mark setup complete ---
echo done > "%~dp0.setup_done"
echo.
echo ============================================================
echo   Setup complete. Launching the app...
echo ============================================================
endlocal
exit /b 0
