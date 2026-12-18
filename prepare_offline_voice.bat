@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo ERROR: Run install.bat first.
  exit /b 2
)
echo Choose model: 1=tiny 2=base 3=small 4=medium 5=large-v3
choice /C 12345 /N /M "Model: "
if errorlevel 5 set "VOICE_MODEL=large-v3"
if errorlevel 4 if not errorlevel 5 set "VOICE_MODEL=medium"
if errorlevel 3 if not errorlevel 4 set "VOICE_MODEL=small"
if errorlevel 2 if not errorlevel 3 set "VOICE_MODEL=base"
if errorlevel 1 if not errorlevel 2 set "VOICE_MODEL=tiny"
if not defined VOICE_MODEL exit /b 2
".venv\Scripts\python.exe" prepare_offline_voice.py --model "%VOICE_MODEL%"
if errorlevel 1 exit /b 1
pause
exit /b 0
