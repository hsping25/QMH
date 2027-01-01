@echo off
setlocal
set "QMH_LAUNCH=python.exe"
where.exe py.exe >nul 2>&1 && set "QMH_LAUNCH=py.exe -3"
%QMH_LAUNCH% -I -S "%~dp0install.py" %*
set "QMH_EXIT=%ERRORLEVEL%"
if "%~1"=="" pause
exit /b %QMH_EXIT%
