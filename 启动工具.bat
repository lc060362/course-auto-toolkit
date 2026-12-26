@echo off
chcp 65001 >nul
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "PLAYWRIGHT_BROWSERS_PATH=%~dp0.venv\browsers"
if not exist ".venv\Scripts\python.exe" (
    echo 请先运行 安装.bat
    pause
    exit /b 1
)
".venv\Scripts\python.exe" launcher.py
pause