# AIP Dev MCP Server 技术方案

| 项 | 内容 |
|---|---|
| 需求提出人 | 刘伟杰 · 2026-06-25 |
| 设计人 | 红豆 · 2026-06-25 |
| **实现更新** | **2026-11-30**（工具 3→6 个、传输支持 HTTP、并入 qa 平台同工程） |

> 这份文档记录的是**已实现的系统**，不是 6 月那份设计稿。
> 设计稿与现状的差异集中列在附录 A，避免有人照着旧稿改代码。
> 想了解 MCP 协议本身（握手、会话、传输机制）看 `doc/MCP-原理与实战.md`；想知道怎么配客户端看 `doc/qa/组员接入.md`。

---

# 一、需求描述

## 背景

AI 辅助开发时的三个效率瓶颈：

1. **API 调用依赖 Apifox 手动导出**——每次调 gateway 接口要人工复制 curl，Agent 无法自主构造（签名 key 不可知）
2. **数据库表结构靠猜或翻文档**——写 DDL / entity 时没有真实 schema 校验能力
3. **配置项查看要切 Nacos 控制台**——排查 `sys_option` 时得人工开网页

## 目标

让 AI Agent 通过 MCP 协议直接访问 AIP 开发环境的基础能力，**且能力要暴露给团队而不只是自己**：服务端一份、所有人按 URL 接入。

实现后实际提供的六个能力（原设计三个，实现过程中按需扩到六个）：

| 类别 | 工具 | 解决什么 |
|---|---|---|
| 接口调用 | `gateway_call` | AIP Gateway 自动签名调用 |
| 接口调用 | `starbucks_gateway_call` | 星巴克 NGBE Gateway（同签名算法，不同 IP/端口） |
| 数据库 | `db_schema` | MySQL 任意只读 SELECT（不限于 information_schema） |
| 数据库 | `oracle_query` | Oracle cmp6 只读查询（thick 模式） |
| 缓存 | `redis_query` | Redis 只读命令 |
| 配置 | `nacos_config` | Nacos 配置与服务实例查询 |

---

# 二、架构

## 两种运行形态，同一份代码

```
                    ┌──────────────────────────────┐
   Hermes (WSL) ──stdio──►│                          │
                    │   server.py              │──► MySQL (只读)
   其他 agent ──HTTP──►│   （同一份实现）          │──► Oracle cmp6 (只读)
                    │                          │──► Redis (只读)
                    │                          │──► Nacos (只读)
                    └──────────────────────────┘──► AIP / NGBE Gateway
```

`server.run()` 不传参数 = stdio；传 `transport="streamable-http"` = HTTP。命令行开关：

```bash
python server.py                                        # stdio（Hermes 拉起子进程）
python server.py --transport streamable-http --port 8901 # HTTP（对内网开放）
```

原设计只考虑 stdio（"本地通信，无网络暴露"）。现在两种都要，因为**服务端要给别人用**——别人不可能在你机器上拉起子进程。

| 传输 | 谁用 | 为什么 |
|---|---|---|
| stdio | 本机 Hermes | 不依赖网络和 IP，WSL 里连 Windows 的 HTTP 要指定会变的地址，stdio 更稳 |
| streamable-http :8901 | 组员/其他 agent | 配一个 URL 就能用，零安装 |

## 部署位置

- **Windows 常驻** `D:\histoneGitFiles\aip-dev-mcp`，监听 `0.0.0.0:8901`，登录后自启
- 内网可访问；**不要暴露到公网**
- 能访问 195 的 MySQL/Redis/Nacos、157 的数据库、10.16.8.22 的 Oracle、两个 Gateway

## 与 qa 平台的关系

同一个工程、同一个 venv、同一份 `config.yaml`，但是**两个独立的 MCP 服务端**：

| 服务 | 端口 | 工具数 |
|---|---|---|
| qa 看板 | 8899 | —（网页） |
| qa MCP | 8900 | 6（走查测试登记） |
| aip-dev MCP | 8901 | 6（本文档描述的这些） |

不合进程的原因：工具描述会进每个客户端的上文，组员的 agent 用不上 `db_schema`/`nacos_config`，塞进去既占 token 又拉高选错工具的概率。分开跑还保留故障隔离。

---

# 三、模块设计

## 目录结构（实际）

```
aip-dev-mcp/
├── server.py                 # 入口：6 个 @server.tool 注册 + 传输选择
├── config.yaml               # 连接配置（含密码，不进 git）
├── config.example.yaml       # 模板
├── handlers/                 # 每个工具的入参校验与返回组装
│   ├── gateway_call.py       #   （AIP 与星巴克共用）
│   ├── db_schema.py
│   ├── oracle_query.py
│   ├── redis_query.py
│   └── nacos_config.py
├── clients/                  # 连接与查询
│   ├── mysql_client.py
│   ├── oracle_client.py      #   thick 模式，需 Instant Client
│   ├── redis_client.py
│   └── nacos_client.py
├── qa/                       # qa 平台（独立 MCP + 看板，见 doc/qa/）
├── qa-data/                  # run.json 与证据
├── sql/                      # qa 库增量脚本
├── deploy/                   # Windows bat/vbs 与 Linux unit
├── doc/                      # 本文档、MCP 原理、qa/ 下三份
└── requirements.txt
```

> 原设计的 `tools/`、`utils/` 目录未采用，实际是 `handlers/` + `clients/` 两层：handler 管协议层（校验、组装、错误文案），client 管连接与执行。

## 六个工具

### 1. gateway_call

```
参数：
  method: str       必填  接口方法名，如 "nsos.retrievePluInfo"
  biz_content: obj  必填  业务参数
返回：
  Gateway 原始 JSON 字符串
实现：
  config.gateway 取 app_id / md5_key
  签名 = MD5(sorted(params) + key) → base64
  POST {url}?method=... form-encoded
```

### 2. starbucks_gateway_call

参数同 1，只是连 `config.starbucks_gateway`（`10.18.8.157:9889`），签名算法一致。

### 3. db_schema

```
参数：
  db: str     必填  逻辑库名（见配置映射，如 aip4_nsos / main_opr_db / qa_db）
  query: str  必填  任意 SELECT
返回：
  dict 列表（列名为 key）
实现：
  config.databases[db] → {connection, database}
  pymysql 执行，fetchall
```

> **与设计稿不同**：设计稿是 `db + table + action(columns/tables/ddl)`；实现改成了 `db + query`，因为固定三种 action 只能看结构，看不了数据，而排查问题 90% 要的是数据。

### 4. oracle_query

```
参数：
  db: str     必填  逻辑库名（当前只有 cmp6）
  query: str  必填  SELECT 或 WITH
返回：
  {rowCount, truncated, rows}
实现：
  python-oracledb thick 模式 → 需 Instant Client（ORACLE_CLIENT_LIB_DIR）
  fetchmany(max_rows + 1)，超 500 行 truncated=true
```

> Oracle 用 thick 是因为这套老版本服务端不支持 thin。Windows 上必须装 Instant Client basiclite，否则报 `DPI-1047`。

### 5. redis_query

```
参数：
  command: str  必填  只读命令：GET / HGET / HGETALL / HLEN / KEYS / SCAN 等
返回：
  命令原始结果
实现：
  config.redis 连接，写命令直接拒
```

### 6. nacos_config

```
参数：
  action: str      必填  config（查单个）| search（搜配置）| service（查实例）
  dataId: str      action=config 时必填
  group: str       默认 DEFAULT_GROUP
  keyword: str     action=search 时用
  serviceName: str action=service 时必填
返回：
  配置内容或服务实例列表
```

> **与设计稿不同**：设计稿是 `data_id + group + key`（只有查单个），实现加了 `search` 和 `service` 两种 action——排查"这个配置项在哪个 dataId"和"服务有哪几个实例"时用得上。

## agent 可读性（instructions 与 schema）

对方 agent 看不到代码和 `config.yaml`，它对"怎么用"的理解只来自两处：

1. **`initialize` 返回的 `instructions`**（约 900 字）——写清 6 个工具各自的用途、`db` 的 16 个可选逻辑名、只读红线、结果集上限、以及"猜错库名会被返回候选列表"这条自愈提示。客户端会自动把它放进模型上下文，组员不需要读文档。
2. **每个工具的 `inputSchema`**——`db` 的可选值从 config **动态生成**（`config.yaml` 加库，schema 自动跟着变），不是写死在代码里。

这套是 2026-11-30 补的。此前只有工具描述，且 `db` 参数写的是"对应 config.yaml 中 databases 的 key"——对方根本看不见那个文件，只能猜 `aip-nsos` 还是 `aip4_nsos`，第一次调用必然失败。改动后实测：传错库名 → 返回 `未知数据库 + 已配置列表` → 按列表重试成功。

设计要点：**schema 里的每一个"隐含知识"都要显式化**。凡是 agent 需要知道、但从工具名推不出来的信息（枚举值、命名约定、单位、上限），都必须写进 description 或 instructions，否则它会用试错的方式撞。

## 配置文件结构

三层：`connections`（物理连接）→ `databases` / `oracle_databases`（逻辑名映射）→ 工具只认逻辑名。

```yaml
connections:
  main-opr-db:   {host, port, user, password}
  starbucks-db:  {host, port, user, password}
  cmp6-oracle:   {host, port, sid, user, password}

databases:                    # MySQL 逻辑名 → 连接 + 库名
  aip4_nsos:   {connection: main-opr-db, database: aip4_nsos}
  qa_db:       {connection: starbucks-db, database: aip_qa}
  ...

oracle_databases:             # Oracle 逻辑名 → 连接 + 默认 schema
  cmp6: {connection: cmp6-oracle, schema: HICMPYZNEW}

redis:  {host, port, password, database}
nacos:  {url, namespace, username, password}
gateway: {url, app_id, md5_key}
starbucks_gateway: {url, app_id, md5_key}
```

这样同一个物理连接可以映射多个库，不同项目用不同逻辑名，工具里写错逻辑名会返回"未知数据库 + 已配置列表"。

---

# 四、安全边界

| 边界 | 做法 | 局限 |
|---|---|---|
| SQL 注入 / 写操作 | 服务端校验 SQL 必须以 `SELECT` 或 `WITH` 开头，否则直接拒 | 前缀校验挡不住 `SELECT ... INTO OUTFILE`，靠只读账号兜底 |
| 数据库权限 | 使用只读账号 | 195 上的账号权限较大，**不要外发** |
| Redis | 只放行读命令 | — |
| Nacos | 不给写工具 | — |
| 结果规模 | Oracle 截断 500 行并标 `truncated` | **MySQL 侧没有截断**（`fetchall` 全取），大表查询要注意 |
| 网络暴露 | 8901 只在内网，防火墙不放公网 | **HTTP 后任何人能连就能用这些工具**，包括查库和打 Oracle |

> 原设计写的"stdio 本地通信，无网络暴露"已不成立。现在 8901 是 HTTP，安全性依赖内网隔离。
> 若要收紧，最小改动是给每个使用者发一个带 token 的 URL，服务端按 token 反查身份。

---

# 五、测试

| 模块 | 重点 | 验证方法 | 实测结果 |
|---|---|---|---|
| 传输 | stdio 与 HTTP 都可用 | `server.py --help`；curl `initialize` 返回 200 | 两种都通 |
| gateway_call | 签名正确 | 与已知 curl 对比签名 | 通 |
| starbucks_gateway_call | 同上，157:9889 | 同上 | 通 |
| db_schema | 逻辑名映射 + 只读 | `SELECT COUNT(*)`；`INSERT` 应被拒 | 通；写操作被拒 |
| oracle_query | thick 模式 | `SELECT table_name FROM all_tables WHERE rownum<=2` | 通（Windows 装 IC 后） |
| redis_query | 只读命令 | `HLEN aip4:basedata:plu` | 通，返回 139376 |
| nacos_config | 三种 action | `service` 查 aip-nsos | 通 |

六个工具在 Windows 8901 上全部实测通过（2026-11-30）。

---

# 六、升级与回滚

**升级**：`requirements.txt` 管依赖；`config.yaml` 新增字段向后兼容（新工具对应新配置段）；server 升级对客户端透明（客户端不用改配置）。

**回滚**：换回上一版 `server.py` + 旧 `config.yaml` 即可。无库变更、无持久化状态（qa 平台除外，它有自己的 SQL 增量脚本）。

**依赖**：

```
mcp>=2.0.0        # 2.x 的 MCPServer API；1.x 没有，不能降
pymysql>=1.1.0
pyyaml>=6.0
requests>=2.31.0
oracledb>=2.0.0
fastapi>=0.110.0  # qa 平台
uvicorn>=0.27.0
```

---

# 七、接入方式

| 使用者 | 怎么接 | 详见 |
|---|---|---|
| 本机 Hermes | stdio（`command` + `args`），不用改 | `doc/qa/组员接入.md` 第 4.1 |
| 本机 Hermes 想用 qa MCP | 加一段 `url: http://192.168.14.7:8900/mcp` | 同上 4.2 |
| 同事的 Claude Code / Cursor / Hermes | HTTP，`http://192.168.14.7:8901/mcp`（探测工具）与 `:8900/mcp`（登记） | 同上全篇 |

---

# 附录 A：设计稿（2026-06-25）与实现的差异

| 项 | 设计稿 | 实际 | 原因 |
|---|---|---|---|
| 工具数 | 3 | 6 | 加了星巴克网关、Oracle、Redis |
| db_schema 参数 | db + table + action | db + query | 固定 action 查不了数据 |
| nacos_config 参数 | data_id + group + key | action + dataId + group + keyword + serviceName | 加了搜索与服务实例 |
| 目录 | tools/ utils/ | handlers/ clients/ | 按协议层/连接层分层 |
| 传输 | 仅 stdio | stdio + streamable-http | 要给团队用 |
| 安全表述 | "无网络暴露" | 内网 HTTP 暴露 | 传输变了，风险要重新描述 |
| 依赖 | mcp>=1.0.0 | mcp>=2.0.0 | 1.x 无 `MCPServer` |
| 结果截断 | ≤500 行 | 仅 Oracle 500 行 | MySQL 侧未实现，见第四节 |
| 与 qa 平台 | 无 | 同工程、独立进程 | 2026-11-30 合并 |

# 附录 B：Windows 上的三个坑

1. **`-X utf8`**：`config.yaml` 是 UTF-8，中文系统默认 GBK，不加直接 `UnicodeDecodeError`。
2. **`.bat` 必须 CRLF**：LF-only 时 cmd 把中文行拆错位当命令执行。
3. **Instant Client**：thick 模式必需，`ORACLE_CLIENT_LIB_DIR` 指向含 `oci.dll` 的目录。

详见 `doc/qa/部署.md` 第九节。
