@echo off
chcp 65001 >nul
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" goto ready
echo.
echo [UnipusUnified] 尚未安装依赖，先运行安装程序...
call "安装.bat"
if not exist ".venv\Scripts\python.exe" exit /b 1

:ready
if "%~1"=="ai" goto ai
if "%~1"=="" goto workbench
".venv\Scripts\python.exe" -m unipus_old %*
exit /b %ERRORLEVEL%

:ai
".venv\Scripts\python.exe" -m unipus_old ai-version
exit /b %ERRORLEVEL%

:workbench
".venv\Scripts\python.exe" -m unipus_old workbench
exit /b %ERRORLEVEL%
