# 测试与 Windows 构建

目标环境为 Windows 11 x64 和含 Tk 的 CPython 3.11 x64。以下命令从仓库根目录执行。请用新解压的源码副本、普通用户和独立测试桌面。GUI 测试会短暂读取测试窗口画面，在内存中核对尺寸，默认不保存屏幕图像。不要与私人窗口重叠。

## 1. 快速验证

```powershell
py -3.11 -c "import sqlite3, tkinter, sys; print(sys.version, tkinter.TkVersion, sqlite3.sqlite_version)"
py -3.11 -m unittest tests.test_browser_import tests.test_core tests.test_public_distribution
py -3.11 tools/replay_samples.py
py -3.11 tools/verify_project_results.py
```

这组检查不需要下载 Windows 构建依赖。它不覆盖整个测试集。在无图形环境中可运行回放。输出保存在 `reports/replay/`，不提交到 Git。回放中的网址只用于原有平台格式检查，禁止据此请求线上商品。

## 2. 准备完整回归所需的依赖

```powershell
py -3.11 tools/prepare_windows.py --download
if ($LASTEXITCODE -ne 0) { throw '依赖下载或校验失败' }
py -3.11 tools/prepare_windows.py
py -3.11 build_windows.py --verify-only
```

带 `--download` 时才从 PyPI 查询缺少的文件。脚本只下载匹配两个 `SHA256SUMS.json` 的 8 个 wheel，核对文件名、域名、大小和 SHA-256，不安装它们。已有文件不匹配时会报错，请单独核查。已有通过校验的完整 `wheelhouse` 时，可复制目录并跳过下载。下载可以在另一台联网机器上完成。

预检检查 Python 语法、资源、依赖和 Windows x64 GUI 引导程序。`PREFLIGHT_PASSED_NOT_BUILT` 只表示检查通过。完整回归包括引导程序和依赖检查，因此 Linux 复测也要先准备这 8 个文件。

## 3. Windows 独立回归与 EXE 构建

```powershell
py -3.11 -m venv .venv-test
.\.venv-test\Scripts\python.exe -m pip install --no-index --no-deps --find-links wheelhouse/windows-imaging -r requirements-optional.txt
.\.venv-test\Scripts\python.exe run_tests.py
if ($LASTEXITCODE -ne 0) { throw '回归失败' }
.\Build-Windows.cmd
if ($LASTEXITCODE -ne 0) { throw '构建失败' }
.\Check-Windows.cmd
```

构建会使用项目内的 `.venv-build`、`build`、`dist` 和 `reports`，请勿复用来历不明的虚拟环境。脚本在构建前重新校验依赖，并在隔离构建环境中安装、回归、验证源码启动、打包，再验证 EXE。可执行文件位于 `dist\SecondhandRadarPro.exe`。旧文件不能证明本次成功。

- 核对 `reports/windows_build_status.json`、`reports/windows_build.log`、`reports/windows_source_smoke.json`、`reports/windows_frozen_smoke.json`。核对产物 SHA-256、执行层和最新运行时间。
- 在普通用户的原生 Windows 11 x64 上运行 `.\Check-Windows11.cmd`，按脚本输出查看新报告。仅 `WINDOWS11_X64_SMOKE_PASSED` 代表这一环境的启动检查通过。ARM 仿真和 Wine 的结果单独记录。
- 另行检查自己有权使用的浏览器保存文件、默认浏览器关联、通知、显示缩放和系统安全提示。自动测试只拦截打开链接的调用。自检没有代替这些人工检查。
- 构建脚本不签名、不上传、不创建 Release。自用前核对来源，分发二进制之前请确认实际打入的运行时、版本、授权与通知文件。

## 4. Linux 与 GitHub Actions

完整回归需要 CPython 3.11、Tk、SQLite、Pillow、Tesseract 英语语言包和图形显示。Debian 或 Ubuntu 可准备 `python3-tk`、`xvfb`、`xauth`、`tesseract-ocr`、`tesseract-ocr-eng` 及中文字体。请核对所装 Tk 模块与 Python 的版本匹配。

```bash
python3.11 -m venv .venv
. .venv/bin/activate
python -m pip install --only-binary=:all: -r requirements-optional.txt
python tools/prepare_windows.py --download
python build_windows.py --verify-only
xvfb-run -a -s '-screen 0 1440x1000x24 -nolisten tcp' python run_tests.py
python tools/check_tests.py
```

Linux 完整检查核对所有保留的用例标识，遇到缺失、重复、失败、错误或跳过就报错。Windows 的两个非 Windows 专用用例会跳过，本地未安装 Tesseract 时真实 OCR 用例也会跳过。请检查 `reports/test_results.json` 的每条原因。用例名中保留的 `real`、`actual` 或 `public` 方便追踪旧版回归，当前分发版使用合成网页。没有附带任何真实卖家的原始网页。

[Linux 工作流](../.github/workflows/ci.yml)适用于主分支推送、拉取请求和手动检查。[Windows 工作流](../.github/workflows/windows-build.yml)只接受手动触发，在 Windows Server 上构建。可选的 Windows 11 ARM 仿真需要对应运行器。执行任何工作流前先检查代码、仓库 Actions 权限与可能的计费。配置文件本身不表示已有远程运行记录。
