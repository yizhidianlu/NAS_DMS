@echo off
chcp 65001 >nul
powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0ops\Manage.ps1" -Action Start
set "ENTTI_EXIT=%ERRORLEVEL%"
echo.
if not "%ENTTI_EXIT%"=="0" echo Operation failed. See the message above.
pause
exit /b %ENTTI_EXIT%
