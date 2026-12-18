@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo ERROR: Run install.bat first.
  exit /b 2
)
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check "faster-whisper>=1.1,<2" "av==18.1.0"
if errorlevel 1 exit /b 1
".venv\Scripts\python.exe" -c "import av, faster_whisper; print('Whisper import OK')"
if errorlevel 1 exit /b 3
echo After installation, run prepare_offline_voice.bat to download an optional model.
pause
exit /b 0
