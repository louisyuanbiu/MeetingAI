@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0.."
if errorlevel 1 exit /b 1
"runtime\python.exe" -I -X utf8 "tests\run_real_desktop.py" --record-cards
set "TESTSTATUS=%ERRORLEVEL%"
pause
exit /b %TESTSTATUS%
