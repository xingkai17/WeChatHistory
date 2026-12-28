@echo off
setlocal
cd /d "%~dp0"
set "PYTHONUTF8=1"
if not exist .venv\desktop-ready (
  call windows.cmd install || goto failed
  .venv\Scripts\python.exe -m pip install -r requirements-desktop.txt || goto failed
  type nul > .venv\desktop-ready
)
.venv\Scripts\python.exe -m desktop.tray --check || goto failed
if /i "%~1"=="--check" exit /b 0
start "" ".venv\Scripts\pythonw.exe" -m desktop.tray
exit /b 0
:failed
echo Installation failed. Check Python 3.12 x64 and networking.
if /i not "%~1"=="--check" pause
exit /b 1
