# 参与贡献

欢迎提交能复现的问题和小范围改进。优先关注价格证据、解析准确性、可恢复性与 Windows 可用性。开始前请阅读 [README](README.md)、[行为准则](CODE_OF_CONDUCT.md) 和[安全反馈说明](SECURITY.md)。

## 报告问题

- 写清操作系统、Python 或 EXE 版本、界面入口、最短复现步骤、预期与实际结果。
- 用你自己编写的几行虚构 HTML、CSV 或 JSON 重现。使用 `example.invalid` 作为无效外链。需要测试平台域名时，可参考 [合成输入](radar/smoke_fixtures.py) 并拦截外部请求。
- 不要上传保存的整页、订单、浏览器会话、收款凭证、数据库、真实商品信息、私人目录或整份日志。遇到安全问题请使用私下反馈途径。

## 本地开发

使用 CPython 3.11 和独立虚拟环境。推荐从一个能在旧代码中失败的最小测试开始。

```bash
python -m unittest tests.test_browser_import tests.test_core tests.test_public_distribution
python tools/replay_samples.py
python tools/verify_project_results.py
```

上述命令依赖可导入的 Tk 和 SQLite。完整回归及 Windows 构建步骤在[测试与构建](docs/Windows构建与验证.md)中。数据结构变化还需测试旧库副本升级、冲突回滚、导出再导入和重复写入。不得在常用数据库上进行试验。

## 提交修改

1. 一个分支专注一个可说明的问题。保留既有回归标识和许可证。新增测试采用 Python `unittest`。
2. 导入器需要区分缺字段、无权限、格式变化和空结果。不得靠登录绕过、重新使用他人凭据或放宽证据规则使测试通过。
3. 提交前检查 `git status --short`、`git diff --cached --stat` 和 `git diff --cached --check`。再逐行审查待提交内容。忽略规则只是一层防护。
4. 拉取请求写清改动动机、复现步骤、哪些数据会被写入、运行过哪些检查、失败或跳过原因。兼容层、原生系统和人工验收结果分别记录。
5. 提交者须有权按本项目的 [MIT 许可证](LICENSE) 贡献相关代码。新增第三方材料请标明来源、版本和许可。
