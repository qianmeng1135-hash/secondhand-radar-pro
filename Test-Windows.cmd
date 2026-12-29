@echo off
setlocal
chcp 65001 >nul
set "PYTHONUTF8=1"
cd /d "%~dp0"
if exist ".venv-build\Scripts\python.exe" (
  ".venv-build\Scripts\python.exe" run_tests.py
  goto checked
)
py -3.11 -c "import tkinter,sqlite3" >nul 2>&1
if not errorlevel 1 (
  py -3.11 run_tests.py
  goto checked
)
python run_tests.py
:checked
if errorlevel 1 (
  echo 请检查 reports 文件夹的测试记录。
  if not defined CI pause
  exit /b 1
)
if not defined CI pause
exit /b 0
