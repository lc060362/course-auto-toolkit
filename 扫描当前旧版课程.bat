@echo off
chcp 65001 >nul
cd /d "%~dp0"
set "PYTHONUTF8=1"
set /p "CATALOG_URL=Paste a course catalog URL you are authorized to access: "
if "%CATALOG_URL%"=="" exit /b 2
".venv\Scripts\python.exe" -m unipus_old scan "%CATALOG_URL%" --limit 40
echo.
pause
