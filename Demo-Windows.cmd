@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
py -3.11 -c "import tkinter,sqlite3" >nul 2>&1
if errorlevel 1 (
 echo 演示脚本需要 python.org Python 3.11。也可用你的Python运行 generate_demo.py --seed，再运行 main.py --demo。
 pause
 exit /b 1
)
py -3.11 generate_demo.py --seed
if errorlevel 1 goto failed
py -3.11 main.py --demo
if errorlevel 1 goto failed
exit /b 0
:failed
echo 演示未启动成功，请保留错误记录。
pause
exit /b 1
