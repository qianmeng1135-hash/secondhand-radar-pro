# Secondhand Radar Pro

**A local-first desktop app for comparing secondhand listings without treating asking prices as verified sales.** Python 3.11, Tk and SQLite. The interface and user guide are in Chinese.

把自己保存的二手报价整理到本地，核对型号、版本、商品状态和凭证。比如两条标题都写着「G304」，一条是改装机，另一条只卖外壳。程序将版本差异和配件风险列出来，让你先判断它们能不能比较。

[快速试用](#快速试用) · [导入网页](docs/浏览器辅助导入.md) · [数据来源与授权](docs/数据源调查.md) · [测试与构建](docs/Windows构建与验证.md) · [参与贡献](CONTRIBUTING.md) · [安全反馈](SECURITY.md)

## 快速试用

Windows 11 x64 用户可安装 [Python 3.11](https://www.python.org/downloads/windows/) 并保留安装程序中的 Tcl/Tk 和 Python Launcher。解压源码后进入有 `main.py` 的目录。普通启动只依赖 Python 标准库、Tk 和 SQLite，无需平台账号或 API 密钥。

| 要做的事 | 在 Windows 中运行 |
| --- | --- |
| 先看看界面 | 双击 `Demo-Windows.cmd`。独立演示库会显示自制模拟数据 |
| 从空库开始 | 双击 `Start-Windows.cmd`，首次启动不会预装商品 |
| 只跑终端回放 | `py -3.11 tools/replay_samples.py`，无需桌面或平台账号 |

也可直接从 PowerShell 启动演示。命令中的临时路径用于把这次演示与既有数据隔开。

```powershell
$demo = Join-Path $env:TEMP ("radar-demo-" + [guid]::NewGuid())
py -3.11 generate_demo.py --data-dir $demo --seed
py -3.11 main.py --demo --data-dir $demo
```

Linux 需要 Python 3.11、Tk、SQLite 和图形桌面。无图形桌面时可用命令行运行下面的离线示例。

```bash
python3.11 tools/replay_samples.py
python3.11 tools/verify_project_results.py
```

第一条命令应显示 `PASSED 73`。第二条应显示 `PASSED`，合并后有 88 个不同的测试链接，逐笔核验成交和市场利润输出均为 0。输入全部由程序临时生成。数据只用于验证解析、去重、规则及存储，不能证明任何线上商品、平台连通性或盈利能力。

## 从网页到判断

1. 正常打开你有权保存的网页。等可见报价加载完成，记下实际观察时刻，用 Chrome 或 Edge 按 Ctrl+S 保存 HTML。
2. 普通启动后在「数据与导入」选择「导入浏览器保存的HTML」，逐文件确认观察时间。核对批量预览和原链接后再入库。也支持[空白 CSV 模板](examples/import_template.csv)和 JSON。
3. 查看版本、成色、配件及风险。商品发布时间、网页观察时间、文件修改时间和导入时间分别记录。2×2 占位图会被过滤，候选图片地址与本地解码成功的图片分开统计。
4. 核实是否仍在售。挂牌偏低只提示值得复核。实际成交需要用户提供交易时间、金额、核验人和逐笔凭证。更新报价与撤销核验分开处理。

| 看见的证据 | 可以得出的结论 |
| --- | --- |
| 页面显示 45 元 | 在指定时刻观察到的报价 |
| 后来标记「已售」 | 报价转为历史挂牌，实际成交金额仍未知 |
| 一批设备的项目成交总额 | 只记录该项目和计量单位，不能当作单件成交价 |
| 同组核验样本不足或过旧 | 保留风险与待核事项，市场利润为空 |

这些数字仅用于解释规则。达到估价条件后，仍需核实双向运费、包装、平台费与风险准备金。软件无法保证商品真实、报价有效或转售获利。

## 可用范围

- 核心功能在本地运行。按需读取文件、解析部分网页结构、管理证据并保存 SQLite 数据。自定义任务检查指定本地文件的变化。
- 用户可主动读取一次 V2EX 公开订阅，或在具有对应官方授权时发起转转查询。线上结构和权限可能变化，转转真实授权结果尚待核验。遇到登录、验证码、授权失败或限流就停止。
- 当前不提供全网实时监控、自动登录、自动下单或自动交易。请自行确认平台条款和内容使用权。
- Windows 默认数据位置为 `%LOCALAPPDATA%\SecondhandRadarPro`。`real` 与 `demo` 分开存放。建议将用户数据、网页、凭证和备份始终保存在仓库外。详见[使用手册](docs/使用手册.md)。

## 开发与验证

版本基线为 `2.0.5`，目标环境为 Windows 11 x64 和 CPython 3.11。源码仓库提供 Windows 构建脚本、锁定摘要与手动构建工作流。无预装的 EXE、wheel 包和第三方商品网页。完整步骤见[测试与构建](docs/Windows构建与验证.md)。

| 入口 | 职责 |
| --- | --- |
| [radar/browser_import.py](radar/browser_import.py) · [radar/image_quality.py](radar/image_quality.py) | 网页解析、时间来源、图片判断 |
| [radar/db.py](radar/db.py) · [radar/engine.py](radar/engine.py) | 观察记录、人工核验历史、风险和估价门槛 |
| [radar/app.py](radar/app.py) · [radar/cli.py](radar/cli.py) | 桌面与终端入口 |
| [radar/smoke_fixtures.py](radar/smoke_fixtures.py) · [tests](tests/) | 人工编写的离线样例与回归用例 |
| [build_windows.py](build_windows.py) · [tools/prepare_windows.py](tools/prepare_windows.py) | 检查依赖、构建和验证 Windows 应用 |

项目代码采用 [MIT 许可证](LICENSE)。第三方组件按各自的许可分发，参见[组件说明](docs/third_party_notices/README.txt)。平台名称仅用于说明兼容格式，项目与所列平台无隶属关系。
