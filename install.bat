@echo off
setlocal EnableExtensions
chcp 65001 >nul
cd /d "%~dp0"
echo SmartAgent - source installation (Windows x64, Python 3.11 or 3.12).
echo Close all SmartAgent windows and consoles first.
if exist ".venv\Scripts\python.exe" goto check
where py >nul 2>nul
if errorlevel 1 goto fallback
py -3.12 -m venv .venv
if not errorlevel 1 goto check
py -3.11 -m venv .venv
if not errorlevel 1 goto check
:fallback
where python >nul 2>nul
if errorlevel 1 goto fail
python -c "import sys;sys.exit(0 if sys.version_info[:2] in ((3,11),(3,12)) else 1)"
if errorlevel 1 goto fail
python -m venv .venv
if errorlevel 1 goto fail
:check
".venv\Scripts\python.exe" -c "import sys,platform;sys.exit(0 if sys.version_info[:2] in ((3,11),(3,12)) and platform.machine().lower() in ('amd64','x86_64') else 1)"
if errorlevel 1 goto fail
".venv\Scripts\python.exe" update_safe.py --verify-manifest
if errorlevel 1 goto fail
".venv\Scripts\python.exe" prepare_windows_lock.py --profile runtime --install
if errorlevel 1 goto fail
echo SUCCESS: Source dependencies and Chromium installed. Start run.bat.
pause
exit /b 0
:fail
echo ERROR: Installation failed. Check Python, manifest, connectivity, or dependency errors above.
echo To refresh an outdated lock: ".venv\Scripts\python.exe" prepare_windows_lock.py --profile runtime --refresh --install
pause
exit /b 1
