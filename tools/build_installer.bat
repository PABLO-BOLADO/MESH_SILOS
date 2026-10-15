@echo off
REM ============================================================
REM MESH_SILOS one-click installer builder (Windows)
REM ============================================================
REM Produces dist\silos.exe — a single-file executable that boots
REM the API on 127.0.0.1 and opens the UI in the default browser.
REM
REM Usage:
REM   tools\build_installer.bat
REM ============================================================

setlocal EnableDelayedExpansion

set REPO=%~dp0..
pushd "%REPO%"

echo [installer] checking prerequisites...

where python >nul 2>&1
if errorlevel 1 (
    echo [installer] ERROR: Python not on PATH. Install Python 3.11+.
    exit /b 1
)

where npm >nul 2>&1
if errorlevel 1 (
    echo [installer] ERROR: Node.js not on PATH. Install Node 22 LTS.
    exit /b 1
)

echo [installer] installing Python deps...
python -m pip install --upgrade pip
python -m pip install .[all] pyinstaller || python -m pip install -e .[all] pyinstaller

echo [installer] building Next.js frontend...
cd frontend
call npm ci --no-audit --no-fund
call npm run build
cd ..

echo [installer] running PyInstaller...
pyinstaller mesh_silos.spec --clean --noconfirm

if errorlevel 1 (
    echo [installer] PyInstaller failed.
    exit /b 1
)

echo [installer] SUCCESS — dist\silos.exe
echo [installer] Double-click it to launch the UI.
popd
endlocal