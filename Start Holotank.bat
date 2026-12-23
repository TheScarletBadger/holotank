@echo off
title Holotank
cd /d "%~dp0"
set "PY=python"
where python >nul 2>nul || set "PY=%USERPROFILE%\anaconda3\python.exe"
"%PY%" -u server.py %*
if errorlevel 1 (
  echo.
  echo Holotank stopped because of the error above.
  pause
)
