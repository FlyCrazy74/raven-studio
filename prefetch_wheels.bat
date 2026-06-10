@echo off
REM Run ONCE on a machine with internet to pre-download the pinned pip packages into
REM .\wheels  so setup.bat can install them OFFLINE and FAST on every new copy.
REM Commit the wheels\ folder (or ship it) to lock the version across all projects.
setlocal
cd /d "%~dp0"
set "PYBASE=python"
where py >nul 2>&1 && set "PYBASE=py"
echo Downloading pinned wheels into .\wheels ...
%PYBASE% -m pip download -r "%~dp0requirements.txt" -d "%~dp0wheels"
if errorlevel 1 ( echo [ERROR] wheel download failed. & pause & exit /b 1 )
echo.
echo Done. .\wheels now holds the pinned packages. setup.bat will use them offline.
pause
endlocal
