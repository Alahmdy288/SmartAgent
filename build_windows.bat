@echo off
setlocal EnableExtensions
chcp 65001 >nul
cd /d "%~dp0"
echo SOURCE TO EXE ONEDIR - Windows x64 / Python 3.11 or 3.12.
echo This builds a candidate, not a validated installer.
if exist ".buildvenv\Scripts\python.exe" goto dependencies
where py >nul 2>nul
if errorlevel 1 goto fail
py -3.12 -m venv .buildvenv
if not errorlevel 1 goto dependencies
py -3.11 -m venv .buildvenv
if errorlevel 1 goto fail
:dependencies
".buildvenv\Scripts\python.exe" update_safe.py --verify-manifest
if errorlevel 1 goto fail
".buildvenv\Scripts\python.exe" prepare_windows_lock.py --profile build --install
if errorlevel 1 goto fail
".buildvenv\Scripts\python.exe" -m unittest discover -s tests -q
if errorlevel 1 goto fail
set "PLAYWRIGHT_BROWSERS_PATH=0"
".buildvenv\Scripts\python.exe" -m PyInstaller --noconfirm --clean --distpath dist --workpath .buildcache packaging\SmartAgent.spec
if errorlevel 1 goto fail
if not exist "dist\SmartAgent\SmartAgent.exe" goto fail
echo BUILD OUTPUT: dist\SmartAgent\SmartAgent.exe
echo Test the complete onedir folder on clean Windows before building Setup.
pause
exit /b 0
:fail
echo ERROR: EXE build failed. Check dependencies, tests and the compiler output.
pause
exit /b 1
