@echo off
setlocal
chcp 65001 >nul
set "PYTHONUTF8=1"
cd /d "%~dp0"
if exist ".venv-build\Scripts\python.exe" (
  ".venv-build\Scripts\python.exe" main.py
  goto finish
)
py -3.11 -c "import tkinter,sqlite3" >nul 2>&1
if not errorlevel 1 (
  py -3.11 main.py
  goto finish
)
py -3 -c "import sys,tkinter,sqlite3; assert sys.version_info >= (3,11)" >nul 2>&1
if not errorlevel 1 (
  py -3 main.py
  goto finish
)
python -c "import sys,tkinter,sqlite3; assert sys.version_info >= (3,11)" >nul 2>&1
if not errorlevel 1 (
  python main.py
  goto finish
)
echo 请安装 python.org 的 Python 3.11 或更新版本，并包含 Tcl/Tk。
if not defined CI pause
exit /b 1
:finish
if errorlevel 1 (
 echo 启动失败，请查看用户文件夹的 SecondhandRadarPro-startup-error.txt
 if not defined CI pause
 exit /b 1
)
exit /b 0
