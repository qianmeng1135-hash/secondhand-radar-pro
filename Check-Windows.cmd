@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
set "exe=%~dp0SecondhandRadarPro.exe"
if not exist "%exe%" set "exe=%~dp0dist\SecondhandRadarPro.exe"
if not exist "%exe%" (
  echo 找不到 SecondhandRadarPro.exe。请完整解压程序包，源码包请先执行 Build-Windows.cmd。
  if not defined CI pause
  exit /b 2
)
set "work=%TEMP%\SecondhandRadarPro-%RANDOM%-%RANDOM%"
if exist "%work%" exit /b 3
mkdir "%work%"
if errorlevel 1 exit /b 3
set "report=%work%\startup.json"
echo 正在临时目录验证程序启动、内置模拟样本和中文数据库。不会写入正式观察库。
"%exe%" --data-dir "%work%\data" --smoke-test-output "%report%" --verify-bundled-samples
if errorlevel 1 goto failure
if not exist "%report%" goto failure
echo 自检完成。请查看报告中的运行环境、导入条数和验证状态。
echo "%report%"
if not defined CI pause
exit /b 0
:failure
echo 自检失败，未通过启动验收。请核查以下位置的记录。
echo "%report%"
echo "%USERPROFILE%\SecondhandRadarPro-startup-error.txt"
if not defined CI pause
exit /b 1
