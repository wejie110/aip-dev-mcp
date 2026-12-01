# MCP 原理与实战 —— 从协议到我们这三个服务

这份是学习用的。每个概念都挂在本工程的实际配置和实测报文上，不是抽象介绍。

读完你应该能回答三个问题：MCP 到底解决什么、一次调用中间发生了什么、我们的 qa MCP（8900）和 aip-dev MCP（8901）为什么这么放。

---

## 一、它解决什么问题

没有统一协议时，M 个 AI 应用要接 N 个工具，每个组合都要写一套适配代码——**M×N 套**。工具方要为自己的每个客户各写一遍，AI 应用方要为每个工具各写一遍。

有了统一协议，工具方按协议实现一次服务端，所有 AI 应用按协议实现一次客户端，两边就能通——**M+N 套**。

这就是 USBC 的类比：以前每个设备一个口，现在一个口全兼容。

放到我们这里：

- **N = 2**：qa 平台、aip-dev 的库/网关探测
- **M = 若干**：你的 Hermes、组员的 Claude Code、以后别人的 Cursor

如果没有 MCP，组员想在 Claude Code 里登记走查结果，就得为 Claude Code 单独写一遍；换到 Cursor 再写一遍。现在只要在服务端实现一次，组员那边填一个 URL。

---

## 二、三个角色

MCP 里有三种角色，容易混的是"模型"到底算哪个。

| 角色 | 干什么 | 例子 |
|---|---|---|
| **宿主 Host** | 一个 AI 应用，负责跑模型、管会话 | Claude Code、Cursor、Hermes |
| **客户端 Client** | 宿主内部的一个连接器，一个客户端连一个服务端 | Claude Code 里的 MCP 客户端 |
| **服务端 Server** | 提供工具/资源/提示词的那一方 | 我们的 8900、8901 |

**模型不是客户端。** 模型只会说"我想调 `qa_case`，参数是这些"；真正发 JSON-RPC 出去的是客户端，把结果塞回上下文再交给模型的也是客户端。理解这一点，后面很多现象就顺了——比如模型看不到工具的完整返回，它看到的是客户端处理后的内容。

一个宿主可以同时连多个服务端，每个服务端一个客户端。你的 Hermes 现在就连着两个：`aip-dev`（stdio）和 `hiaip-qa`（HTTP）。

---

## 三、一次调用的完整链路

七步，用真实报文走一遍。

### 第 1 步：握手 initialize

客户端连上后第一件事是 `initialize`。实测（8900）：

```bash
curl -s -X POST http://192.168.14.7:8900/mcp \
  -H "Content-Type: application/json" \
  -H "Accept: application/json, text/event-stream" \
  -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{
        "protocolVersion":"2024-11-05","capabilities":{},
        "clientInfo":{"name":"probe","version":"1"}}}'
```

返回：

```
event: message
data: {"jsonrpc":"2.0","id":1,"result":{
  "capabilities":{"prompts":{"listChanged":false},"resources":{"listChanged":false},
                  "tools":{"listChanged":false}},
  "instructions":"HIAIP 走查与测试登记平台。跑完代码走查或接口测试后，按下面顺序登记：① qa_start 开一轮……",
  "protocolVersion":"2024-11-05",
  "serverInfo":{"name":"hiaip-qa","version":"1.0.0"}}}
```

**两个细节值得记：**

1. **返回的是 SSE 格式，不是普通 JSON**。`Content-Type: text/event-stream`，正文是 `event: message` + `data: {...}`。所以拿 `jq` 直接解析会失败，得先剥掉 `data: ` 前缀。这是 streamable-http 传输的特点。
2. **会话 ID 在响应头里**：`mcp-session-id: 3be89e5c...`。后续每个请求都要带这个头，服务端靠它认人。这也说明 MCP 是**有会话、但不记身份**的——它知道"这是刚才那个连接"，不知道"这是谁"。

### 第 2 步：告知已就绪

客户端发一条通知（没有 id，不需要回复）：

```json
{"jsonrpc":"2.0","method":"notifications/initialized"}
```

### 第 3 步：取工具清单 tools/list

```
qa_start     required=['jira', 'title', 'author', 'scope_items']
qa_brief     required=['jira']
qa_case      required=['run_no', 'case_key', 'title', 'expected', 'verdict']
qa_finding   required=['run_no', 'finding_no', 'finding_type', 'title']
qa_finish    required=['run_no']
qa_query     required=[]
qa_search    required=['q']
qa_replay    required=['jira']
```

（实测 8 个。这份清单会随服务端长，别把它当固定数字——用 `tools/list` 现查为准。）

### 第 4 步：宿主把这些塞进模型的上下文

这一步没有报文，但它是整个协议最要紧的地方。**模型每次请求都会带着这 8 个工具的名字、描述、参数结构。** 不管这一轮要不要用它们。

这就解释了两件事：

- 为什么工具多了会变笨：上下文被无关描述占着，选错概率上升。
- 为什么 qa 平台只开 8 个工具，不把 `db_schema`、`oracle_query` 也塞进来。

### 第 5 步：模型决定调哪个

模型看到用户说"把这次的走查结果登记一下"，从 6 个工具里选 `qa_start`，按 schema 组织参数。这一步是模型干的，不是客户端。

### 第 6 步：客户端发 tools/call

```json
{"jsonrpc":"2.0","id":3,"method":"tools/call",
 "params":{"name":"qa_start","arguments":{
   "jira":"HIAIP-8287","title":"天福-新屏幕广告配置",
   "author":"刘伟杰","scope_items":[...]}}}
```

服务端执行，返回结果。

### 第 7 步：结果回喂给模型

客户端把返回值处理成模型能读的形式，塞回上下文。模型据此决定下一步（继续调 `qa_case`，还是回答用户）。

**循环 5→6→7**，直到模型认为任务完成。

---

## 四、工具描述就是模型的表单

服务端写工具时填的 `description` 和 `inputSchema`，不是给人看的文档，**是模型唯一的判断依据**。

实测 `qa_case`：

```
description: 记一条用例及其本次执行结果。同一 case_key 多次调用会追加为多次执行
             （如缓存 miss/hit 各一次）。非 PASS 必须给 fail_reason 和 fail_owner。

run_no   : string   qa_start 返回的轮次号
case_key : string   需求内用例编号，如 C01
title    : string   场景名
```

模型只能从这些字里推断"什么时候该用、每个参数填什么"。所以：

- 描述里写清**使用时机**（"跑完走查后"），比写功能（"登记用例"）有用
- 参数描述里给**例子**（"如 C01"），比给类型约束有用
- 想强制某个字段必填，放进 `required`；模型会优先满足必填项

反过来说，**改工具描述等于改所有客户端的行为**。这就是为什么服务端不能随便改 schema——组员那边不会收到通知，他们的 agent 只会突然开始填错。

---

## 五、instructions：服务端塞给模型的"入职说明"

`initialize` 返回里那个 `instructions` 字段，是一段长文本，客户端会把它放进模型的系统上下文。

我们没有在客户端配置里写任何"怎么用这个平台"的说明，模型却知道"要先 qa_start、非 PASS 必须给 fail_reason"——就是因为这段。

它的价值：**规则跟着服务端走，不跟着客户端走。** 组员配一个 URL，规则自动到位，不用他读文档、不用你发文件。

---

## 六、三种传输

| 传输 | 机制 | 谁能用 | 我们的选择 |
|---|---|---|---|
| **stdio** | 服务端是客户端的子进程，走标准输入输出 | 只有同机能拉起进程的客户端 | aip-dev 给 Hermes 用 |
| **SSE** | HTTP 长连接，服务端单向推 | 远程可用，但连接难管 | 未用（被下一个取代） |
| **streamable-http** | POST 请求 + 可选 SSE 流式响应，带 session | 远程可用，最稳 | qa MCP 8900、aip-dev 8901 |

**为什么 qa 平台选 HTTP 不选 stdio：** stdio 要求服务端和客户端在同一台机器上。组员要用，就得每人装 Python、clone 代码、配库连接——这就不是"发个 URL 就能用"了。

**为什么 aip-dev 给 Hermes 还留 stdio：** Hermes 跑在 WSL 里，连 Windows 上的 HTTP 只能靠 `192.168.14.7`（DHCP，重启可能变）或 WSL 网关（网络重置可能变）。配置里写死一个会变的地址，某天开机就连不上。stdio 由 Hermes 自己拉起子进程，不依赖网络。

同一个服务端代码，两种传输都支持——`server.run()` 不传参数是 stdio，传 `transport="streamable-http"` 就是 HTTP。这就是为什么 `server.py` 加个 `--transport` 参数就够了。

---

## 七、我们工程的实际拓扑

```
┌─────────────────────────────────────────────────────────┐
│ Windows 192.168.14.7                                    │
│                                                         │
│  8899  qa 看板        FastAPI + 单页 HTML  ← 人用浏览器  │
│  8900  qa MCP         6 个登记工具         ← 组员的 agent │
│  8901  aip-dev MCP    6 个探测工具         ← 别人的 agent │
│                                                         │
│  共用：一个 .venv、一份 config.yaml                      │
└────────────┬────────────────────────────────────────────┘
             │ PyMySQL / oracledb / HTTP
             ▼
   10.18.8.157:3306  aip_qa 库
   Oracle cmp6 / Nacos / Redis / AIP Gateway

┌─────────────────────────────────────────────────────────┐
│ 你的机器 WSL                                            │
│   Hermes ──stdio──► aip-dev（自己拉起子进程，不走网络）   │
│          ──HTTP───► 通过 172.30.96.1 / 192.168.14.7 连 8900│
└─────────────────────────────────────────────────────────┘

┌─────────────────────────────────────────────────────────┐
│ 组员的机器                                              │
│   Claude Code / Cursor ──HTTP──► 192.168.14.7:8900/mcp   │
│   （不装 Python、不克隆代码、只填一个 URL）               │
└─────────────────────────────────────────────────────────┘
```

**为什么是两个 MCP 服务端而不是一个 12 工具的服务端**：见第三节第 4 步。组员的 agent 每个请求都要带着工具描述，`db_schema` / `nacos_config` / `oracle_query` 对他们没用却占上下文。分开跑还顺带保留故障隔离——aip-dev 重启不影响登记。

**注意 MCP 的计数单位是服务端，不是工具数。** 你现在就有两个服务端、12 个工具（对 Hermes 而言）。"同时有两个 MCP"不需要合并，配置里并列两段就行。

---

## 八、MCP 和 REST 的区别

| | REST | MCP |
|---|---|---|
| 谁调用 | 写代码的人，调哪个接口是硬编码的 | 模型，运行时自己选 |
| 谁读文档 | 开发者读 API 文档 | 模型读 tool schema |
| 参数怎么给 | 按接口签名填 | 模型从自然语言里抽，按 schema 组织 |
| 出错怎么办 | 抛异常 / 返回错误码，代码处理 | 返回错误给模型看，模型自己决定重试还是换路 |

真正不同的只有一件事：**调用方是模型而不是代码**。所以 MCP 服务端要写的不是"接口文档"，是"让模型能正确决策的说明"。

---

## 九、四个设计决定（都是踩出来的）

### 1. 工具返回值必须是 dict，不能直接返 list

MCP SDK 把 list 当成 content 数组，只暴露第一个元素，而且 `is_error=false` 不报错。

实测：搜 `8248` 只回 1 条（本该命中 `HIAIP-8247` 的多个关联项），需求看板只回 1 个需求。查了半天才发现是返回值结构的问题。

所以所有列表一律包在字段里：`{"count": n, "items": [...]}`。

### 2. 工具数量直接进模型上下文

见第三节第 4 步。这是"要不要合并成一个服务端"的决定性理由，不是审美问题。

### 3. MCP 无状态，身份不可信

服务端知道"这是同一个 session"，不知道"这是谁"。`author` 字段是 agent 自己填的——理论上可以填别人的名字。

要收紧有两个办法：每个组员一个带 token 的 URL（服务端按 token 反查身份），或者接受现状（内网、3~5 人）。我们选了后者，因为看板那边本来也不校验密码。

### 4. 分步记账，不是一次传一个大 JSON

qa MCP 的设计是 `qa_start` → `qa_case × N` → `qa_finish`，而不是一个工具收整份 run.json。

原因：模型一次生成大 JSON 容易漏字段、容易超出输出长度，出错后整个要重来；分步的话每一步都能立刻校验、立刻报错，模型能就地修正。

中间态存在 `qa-data/{JIRA}/{run_no}/draft.json`，`qa_finish` 才落库。

---

## 十、怎么自己验一个 MCP 服务端

### 先记住：session id 在**响应头**，不在 JSON 体里

initialize 的原始返回（实测）长这样：

```
HTTP/1.1 200 OK                              ← 状态行
content-type: text/event-stream
mcp-session-id: 510ab95327f449ab9662427340f8d7c3     ← 就是它，在头里
cache-control: no-cache, no-transform

event: message                               ← 下面是 body
data: {"jsonrpc":"2.0","id":1,"result":{"capabilities":{...},"instructions":"...","serverInfo":{"name":"hiaip-qa"}}}
```

**`data:` 里只有 JSON-RPC 结果，没有 session。** 很多人在 body 里翻，然后说"没返回 session id"——它一直在响应头。

### Linux / WSL / macOS：curl 三连

```bash
IP=192.168.14.7

# 1. 握手，拿 session id
SID=$(curl -s -D - -o /dev/null -X POST http://$IP:8900/mcp \
  -H "Content-Type: application/json" -H "Accept: application/json, text/event-stream" \
  -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2024-11-05","capabilities":{},"clientInfo":{"name":"t","version":"1"}}}' \
  | grep -i mcp-session-id | tr -d '\r' | cut -d' ' -f2)
echo "session: $SID"

# 2. 通知就绪（通知类请求，返回 202 + 空 body）
curl -s -o /dev/null -w "step2: %{http_code}\n" -X POST http://$IP:8900/mcp \
  -H "Content-Type: application/json" -H "Accept: application/json, text/event-stream" \
  -H "mcp-session-id: $SID" \
  -d '{"jsonrpc":"2.0","method":"notifications/initialized"}'

# 3. 列工具
curl -s -X POST http://$IP:8900/mcp \
  -H "Content-Type: application/json" -H "Accept: application/json, text/event-stream" \
  -H "mcp-session-id: $SID" \
  -d '{"jsonrpc":"2.0","id":2,"method":"tools/list"}'
```

每步应该看到什么：

| 步骤 | 关键点 | 期望输出 |
|---|---|---|
| 1 initialize | `-D -` 把响应头打到 stdout | `HTTP/1.1 200`，头里有 `mcp-session-id: xxx` |
| 2 notifications | 必须带 session 头 | `step2: 202`，body 为空（通知不需要回复） |
| 3 tools/list | 必须带 session 头 | `event: message` + `data: {"result":{"tools":[6 个]}}` |

少了第 2 步也能列工具（有些客户端直接跳到 3），但规范流程是先告知就绪。

### Windows：JSON 要放文件，用 `--data-binary`

**Windows 的 cmd / PowerShell 会把 JSON 里的双引号吃掉**，直接 `-d '{"jsonrpc":...}'` 的结果是：

```
curl: option -d: requires parameter          ← 或者
HTTP/1.1 400 Bad Request                      ← 或者给了 session 但 body 不是合法 JSON
```

正确写法（PowerShell，实测通过）：

```powershell
$IP = "192.168.14.7"
$D    = "$env:TEMP"
$BASE = "http://${IP}:8900/mcp"
$JSON = "Content-Type: application/json"
$ACC  = "Accept: application/json, text/event-stream"

# 1. 握手：JSON 写文件，用 --data-binary @文件
Set-Content "$D\m1.json" -Value '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2024-11-05","capabilities":{},"clientInfo":{"name":"t","version":"1"}}}' -Encoding ascii -NoNewline
curl.exe -s -D - -o NUL -X POST $BASE -H $JSON -H $ACC --data-binary "@$D\m1.json"
# 从输出的响应头里抄下 mcp-session-id

# 2. 就绪
$SID = "把上一步的 session 抄这里"
Set-Content "$D\m2.json" -Value '{"jsonrpc":"2.0","method":"notifications/initialized"}' -Encoding ascii -NoNewline
curl.exe -s -o NUL -w "step2: %{http_code}`n" -X POST $BASE -H $JSON -H $ACC -H "mcp-session-id: $SID" --data-binary "@$D\m2.json"

# 3. 列工具
Set-Content "$D\m3.json" -Value '{"jsonrpc":"2.0","id":2,"method":"tools/list"}' -Encoding ascii -NoNewline
curl.exe -s -X POST $BASE -H $JSON -H $ACC -H "mcp-session-id: $SID" --data-binary "@$D\m3.json"
```

三个细节别错：`--data-binary`（不是 `-d`，`-d` 会处理换行）、`-Encoding ascii -NoNewline`（不加 BOM、不加空行）、路径用 Windows 形式（`C:\...`，不是 `/mnt/c/...`）。

PowerShell 自带的 `Invoke-WebRequest` 对 SSE 响应会报 `NullReferenceException`，别用它，用 `curl.exe`。

### 失败对照表

| 现象 | 原因 |
|---|---|
| `curl: option -d: requires parameter` | 命令行把 JSON 吃掉了 → 改用 `--data-binary @文件` |
| `HTTP 400` 但响应头里给了 session | body 不是合法 JSON（引号丢了 / 编码不对） |
| `HTTP 404 Not Found` | 没带 `mcp-session-id`，或 session 已失效（重新 initialize） |
| 响应头里没有 `mcp-session-id` | URL 少了 `/mcp`，或 `Accept` 头没写 `text/event-stream` |
| `jq: parse error` | 返回是 SSE，`data: {...}` 要先剥前缀：`sed 's/^data: //'` |
| 服务连不上 | 先 `curl http://192.168.14.7:8899/` 看网页通不通，再查端口 |

### 更省事：用 SDK 当客户端

```python
import asyncio, json
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

async def main():
    async with streamable_http_client("http://192.168.14.7:8901/mcp") as (r, w):
        async with ClientSession(r, w) as s:
            await s.initialize()
            print([t.name for t in (await s.list_tools()).tools])
            res = await s.call_tool("db_schema", {"db": "qa_db",
                                   "query": "SELECT COUNT(*) n FROM qa_requirement"})
            print(res.content[0].text)

asyncio.run(main())
```

SDK 自动处理 session、SSE 解析、`data:` 前缀这些细节——**手搓 curl 只是为了排查，日常用 SDK**。

---

## 十一、排错

| 现象 | 原因 |
|---|---|
| curl 返回 200 但 `jq` 解析失败 | 返回是 SSE 格式（`data: {...}`），要先剥前缀 |
| 第二次请求返回 400 / 会话不存在 | 没带 `mcp-session-id` 头 |
| 工具返回只有一个元素 | 服务端直接返回了 list，要包成 dict |
| 模型不调工具 | 工具 `description` 没写清使用时机；或工具太多，模型选了别的 |
| 客户端连不上但 curl 通 | 检查客户端配的 URL 是否带 `/mcp` 后缀 |
| 组员那边报找不到服务 | 防火墙 / 不同网段；先在自己的机器 curl 一次 |

---

## 附：关键代码位置

| 内容 | 文件 |
|---|---|
| qa MCP 的 6 个工具定义 | `qa/mcp_server.py` |
| 工具的参数校验（CLI 与 MCP 共用） | `qa/validate.py` |
| 落库逻辑 | `qa/ingest.py` |
| aip-dev 的 6 个工具定义 | `server.py` |
| 传输方式切换 | 两个文件的 `__main__` 段，`server.run(transport=...)` |
| 部署与端口 | `doc/qa/部署.md` |
| 组员怎么配 | `doc/qa/组员接入.md` |
