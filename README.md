# aip-dev-mcp

一个工程，三个服务，共用一份 `config.yaml`。

| 服务 | 端口 | 入口 | 谁用 |
|---|---|---|---|
| **qa 看板** | 8899 | `python -m qa serve` | 人（浏览器）：走查/测试登记可视化 |
| **qa MCP** | 8900 | `python -m qa mcp` | 组员的 agent：登记与查询 |
| **aip-dev MCP** | 8901 | `python server.py --transport streamable-http` | agent：库/网关/Oracle/Nacos/Redis 探测 |

## 快速启动

```bat
deploy\start-all.vbs          :: 三个一起起（隐藏窗口）
deploy\start-qa-board.bat     :: 只起看板（前台，便于看报错）
```

开机自启：把 `deploy\start-all.vbs` 的等价内容放进
`%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\`（当前用的是 `HIAIP-QA-Board.vbs`）。

## 目录

```
server.py              aip-dev MCP 入口（6 个工具）
config.yaml            共用连接配置（含密码，不进 git）
handlers/ clients/     aip-dev 的实现
qa/                    qa 平台：CLI + 看板 + MCP
qa-data/               run.json + 证据原件（重灌库的唯一来源，不能扔）
sql/                   库结构增量脚本 V1.x.0_*.sql
doc/                   技术方案；qa/ 下有部署、组员接入、README
deploy/                启动脚本
```

## 文档

- `doc/qa/方案与蓝图.md` —— **平台总方案**（问题定位、数据模型、四层架构、P0/P1/P2 进度、决策与踩坑记录），随项目更新
- `doc/MCP-原理与实战.md` —— 协议原理 + 我们这个工程的实测报文与拓扑（学习用）
- `doc/qa/部署.md` —— 部署、端口、排错（含 Windows 的几个坑）
- `doc/qa/组员接入.md` —— 组员怎么把 8900 配到自己的 agent
- `doc/qa/README-qa.md` —— qa 包的 CLI 用法与 run.json 契约
- `doc/AIP-Dev-MCP-Server-技术方案.md` —— aip-dev 技术方案（已按实现更新，附录 A 列出与 6 月设计稿的差异）

## Windows 上的三个必知点

1. **`-X utf8`**：`config.yaml` 是 UTF-8，中文系统默认 GBK，不加直接 `UnicodeDecodeError`。
2. **bat 必须 CRLF 行尾**：LF-only 时 cmd 会把中文行拆错位当命令执行。
3. **`ORACLE_CLIENT_LIB_DIR`**：thick 模式必需，thick 不支持这套老 Oracle 服务端；thin 会报 `DPY-3010`。
