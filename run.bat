@echo off
setlocal EnableExtensions
chcp 65001 >nul
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
 echo ERROR: Source virtual environment missing. Run install.bat first.
 pause
 exit /b 2
)
if exist ".smartagent_update_transaction" (
 echo ERROR: Interrupted update detected. Recover it with update_safe.py before starting.
 pause
 exit /b 3
)
".venv\Scripts\python.exe" main.py
set "EXITCODE=%ERRORLEVEL%"
if not "%EXITCODE%"=="0" (
 echo ERROR: SmartAgent exited with code %EXITCODE%.
 pause
)
exit /b %EXITCODE%
