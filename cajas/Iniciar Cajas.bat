@echo off
rem Abre Cajas de Escritorio. NO lo ejecutes como administrador:
rem Windows bloquea arrastrar archivos desde el escritorio a una app elevada.
cd /d "%~dp0"

where python >nul 2>nul
if errorlevel 1 (
    echo No se encontro Python en el PATH.
    echo Instalalo desde python.org marcando "Add python.exe to PATH".
    pause
    exit /b 1
)

python -c "import PySide6" >nul 2>nul
if errorlevel 1 (
    echo Falta la libreria PySide6. Instalala con:
    echo.
    echo     python -m pip install PySide6
    echo.
    pause
    exit /b 1
)

where pythonw >nul 2>nul
if errorlevel 1 (
    start "" python "%~dp0cajas_escritorio.py"
) else (
    start "" pythonw "%~dp0cajas_escritorio.py"
)
