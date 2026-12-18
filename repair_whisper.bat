@echo off
setlocal EnableExtensions
chcp 65001 >nul
cd /d "%~dp0"
set "PYTHON_EXE=.venv\Scripts\python.exe"
if not exist "%PYTHON_EXE%" (
 echo ERROR: Python environment missing: %CD%\.venv
 echo Run install.bat first. No changes were made.
 pause
 exit /b 2
)
echo === SmartAgent Whisper / PyAV compatibility repair ===
echo Close SmartAgent before continuing. Your voice_models folder is preserved.
"%PYTHON_EXE%" -m pip install --disable-pip-version-check --no-deps --force-reinstall "av==18.1.0"
if errorlevel 1 (
 echo ERROR: Failed to install compatible PyAV. Check internet access.
 pause
 exit /b 1
)
"%PYTHON_EXE%" -c "import av; import faster_whisper; print('PyAV:',av.__version__); print('faster-whisper import: OK')"
if errorlevel 1 (
 echo ERROR: Python package import check failed.
 pause
 exit /b 3
)
echo SUCCESS: Compatible PyAV installed. Restart SmartAgent and test local Whisper voice.
pause
exit /b 0
