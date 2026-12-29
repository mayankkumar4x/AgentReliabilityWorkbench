@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" (
    echo Complete Local setup in README.md before launching the workbench.
    pause
    exit /b 1
)
start "" ".venv\Scripts\pythonw.exe" "tools\launch_studio.pyw"

