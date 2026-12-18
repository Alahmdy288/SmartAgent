@echo off
setlocal EnableExtensions
chcp 65001 >nul
cd /d "%~dp0"
if not exist "dist\SmartAgent\SmartAgent.exe" (
 echo ERROR: Build and validate the Windows onedir EXE first with build_windows.bat.
 pause
 exit /b 2
)
choice /C YN /M "Was the full onedir candidate smoke-tested on Windows"
if errorlevel 2 (
 echo Setup build canceled. Validate the application first.
 exit /b 4
)
if not exist ".buildvenv\Scripts\python.exe" goto fail
set "ISCC="
where ISCC.exe >nul 2>nul
if not errorlevel 1 set "ISCC=ISCC.exe"
if not defined ISCC if exist "%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" set "ISCC=%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe"
if not defined ISCC (
 echo ERROR: Install Inno Setup 6 or add ISCC.exe to PATH.
 pause
 exit /b 3
)
".buildvenv\Scripts\python.exe" -c "from version import VERSION; print(VERSION)" > ".build_version.tmp"
if errorlevel 1 goto fail
set /p "APP_VERSION=" < ".build_version.tmp"
del ".build_version.tmp"
if not defined APP_VERSION goto fail
"%ISCC%" "/DMyAppVersion=%APP_VERSION%" packaging\SmartAgent.iss
if errorlevel 1 goto fail
echo Installer candidate created in dist. Test clean install, update and uninstall on Windows.
pause
exit /b 0
:fail
echo ERROR: Installer could not be built.
pause
exit /b 1
