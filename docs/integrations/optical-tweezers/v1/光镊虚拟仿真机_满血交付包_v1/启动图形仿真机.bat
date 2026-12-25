@echo off
setlocal
cd /d "%~dp0"
set "PYTHONDONTWRITEBYTECODE=1"
set "OMP_NUM_THREADS=1"
set "MKL_NUM_THREADS=1"
set "OPENBLAS_NUM_THREADS=1"
set "NUMEXPR_NUM_THREADS=1"
set "PYTHONUTF8=1"

echo ========================================================
echo   Optical Tweezer Full Virtual Simulator (GUI + API)
echo ========================================================

set "PY_EXE="
if exist "..\..\simulator\.venv\Scripts\python.exe" set "PY_EXE=..\..\simulator\.venv\Scripts\python.exe"
if not defined PY_EXE (
    for /f "delims=" %%I in ('where python 2^>nul') do if not defined PY_EXE set "PY_EXE=%%I"
)
if not defined PY_EXE (
    for /f "delims=" %%I in ('where py 2^>nul') do if not defined PY_EXE set "PY_EXE=%%I"
)
if not defined PY_EXE (
    echo [ERROR] Python 3.10+ not found. Please install Python and run:
    echo         pip install -r requirements.txt
    pause
    exit /b 1
)

echo Using Python: %PY_EXE%
"%PY_EXE%" -B gui_server.py %*
if errorlevel 1 (
    echo.
    echo [TIP] If numpy or scipy is missing, please run:
    echo       pip install -r requirements.txt
    pause
    exit /b 1
)
