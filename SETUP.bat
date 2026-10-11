@echo off
REM silos — Windows bootstrap.
REM
REM Usage: from the repo root, run ``SETUP.bat``.
REM
REM Steps:
REM   1. Locate Python 3.11+ on PATH (or use the bundled uv install).
REM   2. Create a venv under .venv\.
REM   3. Install pyarrow + pyyaml into the venv.
REM   4. Run ``make verify`` to prove the install is solid.

setlocal EnableDelayedExpansion

cd /d "%~dp0"

set "PYTHON_BIN="
for %%P in (py python3 python) do (
    where %%P >nul 2>nul
    if not errorlevel 1 (
        for /f "tokens=2" %%V in ('%%P --version 2^>^&1') do (
            set "PY_VER=%%V"
        )
        set "PYTHON_BIN=%%P"
        goto :got_python
    )
)

:got_python
if "%PYTHON_BIN%"=="" (
    echo [SETUP] ERROR: no Python 3.11+ interpreter found on PATH.
    echo Install Python 3.11+ from https://www.python.org/downloads/ first.
    exit /b 1
)

echo [SETUP] Using Python: %PYTHON_BIN%

if not exist ".venv\Scripts\python.exe" (
    echo [SETUP] Creating virtualenv under .venv\
    %PYTHON_BIN% -m venv .venv
    if errorlevel 1 (
        echo [SETUP] ERROR: venv creation failed.
        exit /b 1
    )
)

echo [SETUP] Installing pyarrow + pyyaml...
call .venv\Scripts\pip.exe install pyarrow pyyaml
if errorlevel 1 (
    echo [SETUP] ERROR: pip install failed.
    exit /b 1
)

echo [SETUP] Running make verify...
where make >nul 2>nul
if errorlevel 1 (
    echo [SETUP] NOTE: GNU make not on PATH. Falling back to direct Python.
    call .venv\Scripts\python.exe scripts\run_tests.py
    if errorlevel 1 exit /b 1
    call .venv\Scripts\python.exe -m silos_mesh check-air-gap
    if errorlevel 1 exit /b 1
    call .venv\Scripts\python.exe -m silos_mesh verify --out-dir out
    if errorlevel 1 exit /b 1
) else (
    make verify
    if errorlevel 1 exit /b 1
)

echo [SETUP] Done. Outputs are under .\out\
endlocal