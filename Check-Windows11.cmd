@echo off
setlocal DisableDelayedExpansion
chcp 65001 >nul
set "exe=%~dp0SecondhandRadarPro.exe"
if not exist "%exe%" set "exe=%~dp0dist\SecondhandRadarPro.exe"
if not exist "%exe%" goto missing
if not "%~2"=="" goto usage
set "out=%LOCALAPPDATA%\SecondhandRadarPro\checks"
if not defined LOCALAPPDATA set "out=%TEMP%\SecondhandRadarPro-checks"
set "report=%out%\Windows11-%RANDOM%-%RANDOM%.json"
if exist "%report%" goto unsafe
echo 正在离线检查。程序会打开并关闭测试窗口，不会修改正式观察库。
if "%~1"=="" goto builtins
"%exe%" --target-check-output "%report%" --check-saved-html "%~f1"
goto check
:builtins
"%exe%" --target-check-output "%report%"
:check
set "code=%ERRORLEVEL%"
if not exist "%report%" goto unsafe
echo.
type "%report%"
echo.
echo 报告保存在 "%report%"
if "%code%"=="0" echo 本机启动检查通过。请看 status 字段区分 x64 真机与 ARM 转译。
if "%code%"=="3" echo 本机检查成功，但没有在符合条件的 Windows 11 环境下运行。验收未完成。
if "%code%"=="1" echo 检查未通过。请检查 failed_stage，saved_page 表示网页未能安全导入。
if not defined CI pause
exit /b %code%
:missing
echo 找不到程序。请完整解压 Windows 运行包，使用源码包请先运行 Build-Windows.cmd。
goto error
:usage
echo 请每次仅将一个浏览器保存的 HTML 文件拖到此脚本，或直接双击检查内置模拟样本。
goto error
:unsafe
echo 无法创建独立验收报告。请检查可写目录、磁盘空间或程序是否正常启动。
:error
if not defined CI pause
exit /b 2
