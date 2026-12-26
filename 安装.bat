@echo off
chcp 65001 >nul
cd /d "%~dp0"
where py >nul 2>nul
if errorlevel 1 goto python
py -3.12 -c "import sys" >nul 2>nul
if not errorlevel 1 goto py312
py -3 -c "import sys" >nul 2>nul
if not errorlevel 1 goto py3
:python
where python >nul 2>nul
if errorlevel 1 goto missing
python install_all.py
goto done
:py312
py -3.12 install_all.py
goto done
:py3
py -3 install_all.py
goto done
:missing
echo 请先安装 Python 3.12 64 位并启用 Python Launcher 或 PATH。
pause
exit /b 1
:done
set "rc=%errorlevel%"
pause
exit /b %rc%