@echo off
chcp 65001 >nul
setlocal EnableExtensions
cd /d "%~dp0"
echo Close ALL previous SmartAgent windows and console processes before updating.
echo Versions before v1.0.0 do not hold the update lock.
set "TARGET=E:\LT\SmartAgent_Windows"
if not exist "%TARGET%\agent_core.py" (
 set /p "TARGET=Enter the FULL path of your existing source installation: "
)
if not exist "%TARGET%\agent_core.py" goto badtarget
set "PYTHON_EXE="
set "PYTHON_ARGS="
if exist "%TARGET%\.venv\Scripts\python.exe" set "PYTHON_EXE=%TARGET%\.venv\Scripts\python.exe"
if not defined PYTHON_EXE (
 where py >nul 2>nul
 if not errorlevel 1 set "PYTHON_EXE=py"
)
if "%PYTHON_EXE%"=="py" set "PYTHON_ARGS=-3"
if not defined PYTHON_EXE (
 where python >nul 2>nul
 if not errorlevel 1 set "PYTHON_EXE=python"
)
if not defined PYTHON_EXE goto badpython
echo Source update from "%~dp0" into "%TARGET%"
echo A release manifest, backup, and recovery journal protect update files only.
"%PYTHON_EXE%" %PYTHON_ARGS% "%~dp0update_safe.py" --target "%TARGET%"
set "EXITCODE=%ERRORLEVEL%"
if not "%EXITCODE%"=="0" (
 echo ERROR: Update failed with code %EXITCODE%.
 echo If a transaction remains, run the updater again or --recover-only with the target path.
 pause
 exit /b %EXITCODE%
)
echo SUCCESS. Review installation instructions; dependency changes may require install.bat.
pause
exit /b 0
:badtarget
echo ERROR: Existing SmartAgent source installation not found.
pause
exit /b 2
:badpython
echo ERROR: Python not available. Install Python 3.11 or 3.12.
pause
exit /b 3
