@echo off
REM silos — Windows bootstrap.
REM
REM Usage: from the repo root, run ``SETUP.bat``.
REM
REM Steps:
REM   1. Locate Python 3.11+ on PATH.
REM   2. Create a venv under .venv\.
REM   3. Install the product AND every dependency it declares (``pip install .``).
REM   4. Prove it: ``check-air-gap`` then ``verify``.
REM
REM Want no Python and no install at all? Build the standalone folder
REM instead:  python tools\build_standalone.py   ->  dist\silos-standalone\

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

REM v0.8.56: this used to install only "pyarrow pyyaml", which is not what
REM the product needs -- the core requires fastapi/uvicorn/starlette/pydantic,
REM cryptography, argon2-cffi, sqlalchemy and openpyxl too. Following the old
REM bootstrap produced an install that failed at ``mesh_silos verify``. Installing
REM the package installs exactly its declared dependencies, by construction.
echo [SETUP] Installing the product and its dependencies...
call .venv\Scripts\python.exe -m pip install --upgrade pip
call .venv\Scripts\python.exe -m pip install .
if errorlevel 1 (
    echo [SETUP] ERROR: pip install failed.
    exit /b 1
)

echo [SETUP] Proving the install (air-gap, then verify)...
call .venv\Scripts\python.exe -m mesh_silos check-air-gap
if errorlevel 1 exit /b 1
call .venv\Scripts\python.exe -m mesh_silos verify --out-dir out
if errorlevel 1 exit /b 1

echo [SETUP] Done. Outputs are under .\out\
echo [SETUP] Start the UI:  .venv\Scripts\python.exe -m mesh_silos
endlocal