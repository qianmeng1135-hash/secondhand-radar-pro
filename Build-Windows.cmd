@echo off
setlocal
chcp 65001 >nul
set "PYTHONUTF8=1"
cd /d "%~dp0"
echo 离线构建前先备好依赖。首次使用可运行 py -3.11 tools\prepare_windows.py --download
py -3.11 -c "import sys,struct,tkinter,sqlite3; assert sys.version_info[:2]==(3,11) and struct.calcsize('P')==8" >nul 2>&1
if not errorlevel 1 (
 py -3.11 build_windows.py
 goto checked
)
python -c "import sys,struct,tkinter,sqlite3; assert sys.version_info[:2]==(3,11) and struct.calcsize('P')==8" >nul 2>&1
if not errorlevel 1 (
 python build_windows.py
 goto checked
)
echo 构建未开始：需要含 Tcl/Tk 的64位 Python 3.11。请检查 py 启动器或 PATH 中的 python。
if not defined CI pause
exit /b 1
:checked
if errorlevel 1 (
 echo 构建未完成，请查看 reports\windows_build.log 和 windows_build_status.json。
 if not defined CI pause
 exit /b 1
)
echo 已构建并执行隔离EXE启动验证，请查看 dist\SecondhandRadarPro.exe。
if not defined CI pause
exit /b 0
