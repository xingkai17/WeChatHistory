@echo off
setlocal
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "PY=.venv\Scripts\python.exe"
if /i "%~1"=="install" goto install
if not exist "%PY%" (
    echo Run windows.cmd install first.
    exit /b 1
)
if /i "%~1"=="viewer" goto viewer
"%PY%" -u -m collector.windows %*
exit /b %errorlevel%

:install
if not exist "%PY%" (
    py -3.12 -m venv .venv || exit /b 1
)
"%PY%" -m pip install --only-binary=:all: -r requirements-windows.txt || exit /b 1
"%PY%" -c "import win32gui, win32process, psutil, windows_capture; from collector.ocr_fallback import engine; engine()" || exit /b 1
"%PY%" -m collector.windows --init
exit /b %errorlevel%

:viewer
"%PY%" -m collector.windows --init || exit /b 1
"%PY%" -u viewer.py
exit /b %errorlevel%
