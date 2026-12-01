@echo off
setlocal
where pyw.exe >nul 2>&1
if errorlevel 1 (
    echo Python Launcher was not found. Install 64-bit Python 3.9 with Tcl/Tk and the Windows launcher.
    pause
    exit /b 1
)
py.exe -3.9-64 -B -c "import tkinter" >nul 2>&1
if errorlevel 1 (
    echo 64-bit Python 3.9 with Tcl/Tk is required.
    pause
    exit /b 1
)
start "" pyw.exe -3.9-64 -B "%~dp0restore_codex_gui.pyw"
