# qa —— HIAIP 走查与测试登记平台的采集侧

把每次代码走查 / 接口测试的**结构化结论**写进 `aip_qa` 库，让报告不再是一次性文件。
看板（`http://192.168.14.7:8899`）展示的就是这里写进去的数据。

本包已并入 `aip-dev-mcp` 工程：同工程、同一份 `config.yaml`、独立进程（见 `doc/qa/部署.md`）。

- 库：`10.18.8.157:3306/aip_qa`（MySQL 8.0.46）
- 建库脚本：工程根目录 `sql/V1.x.0_*.sql`
- 端口：看板 8899、qa MCP 8900、aip-dev MCP 8901
- 方案：`doc/qa/方案与蓝图.md`（平台总方案）

## 用法

```bash
cd /mnt/d/histoneGitFiles/aip-dev-mcp

# 校验（不入库）
~/.hermes/venvs/aip-dev-mcp/bin/python3 -m qa check  qa-data/HIAIP-8287/8287-R2-20261124/run.json

# 入库（幂等，重跑不会翻倍）
~/.hermes/venvs/aip-dev-mcp/bin/python3 -m qa ingest qa-data/HIAIP-8287/8287-R2-20261124/run.json

# 看库内登记情况
~/.hermes/venvs/aip-dev-mcp/bin/python3 -m qa stats
~/.hermes/venvs/aip-dev-mcp/bin/python3 -m qa stats 8247
```

### P2：用例资产化（**人工触发，不参与自动流程**）

这三条命令不会在登记测试结果时自动跑。agent 只会登记，不会自己套模板或导文件。

```bash
# ① 从 SD 文档导入用例与测试范围（幂等：按 sd_ref 更新，不会重复建）
~/.hermes/venvs/aip-dev-mcp/bin/python3 -m qa import-sd HIAIP-8287 --dry-run
~/.hermes/venvs/aip-dev-mcp/bin/python3 -m qa import-sd HIAIP-8287

# ② 套用例模板（默认只新增，已存在同 case_key 的跳过）
~/.hermes/venvs/aip-dev-mcp/bin/python3 -m qa template list
~/.hermes/venvs/aip-dev-mcp/bin/python3 -m qa template apply HIAIP-8311 maindata-field \
  --var field=weigh_code --var api_field=weighCode --var table=vctl_posplu --dry-run --show

# ③ 导出用例到 aip-doc/test-cases/{JIRA}/（内容没变不写盘）
~/.hermes/venvs/aip-dev-mcp/bin/python3 -m qa export HIAIP-8311 --dry-run
~/.hermes/venvs/aip-dev-mcp/bin/python3 -m qa export HIAIP-8311

# ④ 复测清单：上一轮 FAIL/BLOCKED 的用例（只读，不改数据）
~/.hermes/venvs/aip-dev-mcp/bin/python3 -m qa replay HIAIP-8247
~/.hermes/venvs/aip-dev-mcp/bin/python3 -m qa replay HIAIP-8247 --write   # 落盘 qa-data/{JIRA}/replay-{run_no}.md
~/.hermes/venvs/aip-dev-mcp/bin/python3 -m qa replay HIAIP-8247 --json    # 结构化输出
```

看板详情页头部也有三个按钮：**复测清单 / 套模板 / 导出用例**。

- 模板放 `qa-data/templates/*.yaml`，改完即时生效（每次读文件）。当前五个：
  | 模板 | 用途 | 用例数 |
  |---|---|---|
  | `maindata-field` | 主数据字段透传到 POS 接口表 | 6 |
  | `api-crud` | 接口新增/修改/查询 | 6 |
  | `page-config` | 后台配置页（列表+表单） | 8 |
  | `pay-channel` | 支付渠道对接（正向/逆向/对账） | 8 |
  | `data-sync` | 数据同步 / 定时任务 | 6 |

- 模板生成的 `case_key` 形如 `TMPL-MAINDATA-MISSING`，跨需求同名 → 可直接横向对比"这个检查点挂过几次"
- `import-sd` 遇到"该需求已有非标准 sd_ref 的手工用例"会停下告警，确认不重复再加 `--force`
- 导出目标目录在 `config.yaml` 的 `export.test_cases_root`
- `replay` 只出清单不执行——平台不跑测试，跑完要用 `qa_case` 登记到新一轮

数据库连接：优先读环境变量 `QA_DB_HOST/QA_DB_PORT/QA_DB_USER/QA_DB_PASSWORD/QA_DB_NAME`，
没设则复用 `aip-dev-mcp/config.yaml` 里的 `starbucks-db`（不在本仓库二次保存密码）。

## 部署

**技术栈与三种部署方式见 [`docs/部署.md`](docs/部署.md)。** 一句话：Python 3.9+ + FastAPI + PyMySQL，
前端是单文件 HTML（无构建链），库在 157 的 `aip_qa`。

本机快速试跑（不依赖 Hermes 的 venv）：

```bash
bash deploy/setup.sh     # 只需一次，建 .venv 并装 4 个依赖
bash deploy/run.sh       # → http://localhost:8899
bash deploy/run.sh 9000  # 换端口
```

Windows：双击 `deploy\setup.bat`，再双击 `deploy\run.bat`。
Linux 常驻：`deploy/setup.sh` + `deploy/qa.service`（systemd，开机自启、挂了自动拉起）。

## 目录约定

```
qa-data/
  {JIRA}/
    {run_no}/
      run.json          ← 一轮的完整结论（契约见下）
      evidence/         ← 大文件（日志整包、截图），小内容直接内嵌 run.json
```

一个 run 一个目录，目录名就是 `run_no`；`qa_run.data_dir` 指向它。
**报告可以扔，run.json 必须留。**

## run.json 契约（七个顶层键）

| 键 | 内容 | 必填 |
|---|---|---|
| `requirement` | 需求元信息 + `desc_md`（需求描述快照）+ `design_md`（设计摘要）+ `sd_doc_hash` | 是 |
| `scope_items` | 这次验了哪些接口/功能/页面；`in_scope=0` 必须写 `skip_reason` | 是 |
| `run` | 轮次号、代码版本、环境、执行人/复核人、结论摘要 | 是 |
| `findings` | 走查发现（`finding_no` 在需求内稳定，跨轮复用） | 否 |
| `cases` | 用例 + 每次执行的判定（`runs[]`） | 否 |
| `datasets` | 造了哪些测试数据、清没清 | 否 |
| `notes` | 人写的讨论/决策（与 AI 结论分开存） | 否 |

样例：`doc/demo/sample-run.json`（配套说明 `doc/demo/README.md`）

### 证据怎么放

证据挂在**用例执行**（`cases[].runs[].evidence`）或**走查发现**（`findings[].evidence`）上，不是顶层键。每条二选一：

| 方式 | 写什么 | 适合 |
|---|---|---|
| 内联 | `content: "..."` | 一段 SQL 输出、一条响应报文（几 KB） |
| 文件 | `file: "evidence/xxx.txt"` | 整包日志、长脚本、截图；文件放 `qa-data/{JIRA}/{run_no}/evidence/` |

**四条规矩**：

1. **别让多条证据指向同一个文件**。看板点开会读整份文件，五条证据都指向 `param-build-run.txt` 就显示五遍全文，看着像重复登记。要切段落就给不同文件名（`param-build-run-p1.txt`），或者只登记一条、在 `title` 里写清范围。
2. **`file` 写相对路径**，以 `evidence/` 开头；服务端拼成 `qa-data/{JIRA}/{run_no}/` + `file`。绝对路径或带 `../` 会被拒。
3. **`kind` 只能是** `sql` / `resp` / `log` / `file` / `script` / `screenshot`。写错 `qa check` 不报，要等 ingest 报 `ck_ev_kind` 才被发现（整个 ingest 回滚）。
4. **大文件别内联**。`content` 会一起入库到 `qa_evidence.content`，几十 MB 的日志会把库撑大；超过几十 KB 就走 `file`。看板读文件限 200KB，超出标"已截断"。

## ingest 做了什么

1. **先校验**：枚举白名单、必填、`case_key` 唯一、`scope_code` 必须能在 `scope_items` 找到、
   **非 PASS 必须给 `fail_reason` + `fail_owner`**（预期必须独立于实现推导，空的一律拒绝）
2. **单事务**：任一失败整体回滚
3. **幂等**：以 `run_no` 为准，重跑先删本轮的执行结果/证据/数据登记，finding 按 `finding_no` upsert
4. **自动统计**：`cnt_pass/fail/blocked/skip/not_run` 从 `qa_case_run` 算出，不手填
   （手填必错——试过三份样例手工计数，三份全错）
5. **本轮判定**：有 FAIL → FAIL；否则有 PASS → PASS（阻塞不算失败）；否则 BLOCKED / NOT_RUN

## 给组员的 agent 接入（MCP）

除了本地 CLI，还起了一个 **MCP 服务**（`http://<机器IP>:8900/mcp`，HTTP 传输）。
组员的 Claude Code / Cursor 配一个 URL 就能直接登记，不用装 Python、不用手写 run.json：

```
qa_start   开一轮（自动算轮次号，需求不存在则新建）
qa_case    逐条记用例 + 本次判定
qa_finding 记走查发现
qa_finish  收尾（自动算计数、落库、归档 run.json）
qa_query   查需求看板 / 某需求明细
qa_search  全局搜索（含关联号）
```

启动：`python -m qa mcp --port 8900`（Windows 上由 `deploy\start-mcp.bat` 随看板一起起）。
给组员的说明书见 [`docs/组员接入.md`](docs/组员接入.md)。

> 设计要点：MCP 工具是**分步记账**（开轮 → 记用例 → 收尾），不是一次塞一个大 JSON——
> 让 agent 每步只关注一件事，也让平台能在中途就拦住不合规的东西（比如非 PASS 没写归因）。
> **MCP 里没有"改需求状态"的工具**：状态是人的判断，只能在网页上改。

## 身份登记（轻量，不校验密码）

打开看板先弹一个「登记你的身份」：填名字 + 角色（可选），**不校验密码**，只为了让每次操作都能记到人。
名字存进 `qa_member`，同一台浏览器记住身份；换人点右上角头像。

- 已有成员会显示成一键可选的头像，第二次来不用再打字
- 未选身份去改状态 / 留言，会直接弹登记框
- 记录落在：`qa_note.author`、`qa_requirement.status_updated_by`、`qa_case_run.executed_by`
- 这是**记名，不是鉴权**：任何人填任何名字都能进。3~5 人内网工具，够用

## 人工入口（看板上能改的两样东西）

| 能改什么 | 在哪 | 规则 |
|---|---|---|
| **需求状态** | 详情页头部下拉；或左侧需求项悬停 `⋯` → 状态下拉 | 改过之后 `status_source='human'`，**agent 的 ingest 不再覆盖**——状态是人的判断，agent 只登记轮次结果 |
| **分组** | 左栏「＋分组」建组；需求项 `⋯` → 分组下拉归组 | 分组只影响展示，不影响任何权限。删组时组内需求回到「未分组」，不删需求 |

左栏三种视图：**平铺 / 按客户 / 按分组**（按客户是自动按 customer 字段分的，零维护）。

## 当前已回填

| 需求 | 轮次 | 判定 | 通过率 | 用例 |
|---|---|---|---|---|
| HIAIP-8287 天福-新屏幕广告配置 | R1 / R2 | R1 FAIL → R2 PASS | 92.9% | 14 |
| HIAIP-8303 南非离线盘点商品数据包 | R1 | PASS（4 条阻塞） | 66.7% | 12 |
| HIAIP-8247 喜旺收货箱数（含 8248/8249） | R1 | FAIL | 66.7% | 10 |

> 数据来源说明：需求描述、设计摘要、范围项取自 SD 原文；走查发现与用例判定按当时结论整理，
> **本轮未重新执行用例**（run.note 里已注明）。

## P1 已完成

| 能力 | 命令 | 说明 |
|---|---|---|
| 真看板 | `python -m qa serve --port 8899` | FastAPI + 单页，**读库**渲染；七个页签、全局搜索（含关联号）、用例库 |
| 报告生成 | `python -m qa render HIAIP-8287 [--round N] [--out 目录]` | 从库出 md，填好元信息/判定计数/走查发现/用例表/失败归因/证据/未覆盖项，只差叙述段 |
| agent 查库 | `db_schema(db='qa_db', query='...')` | 只读；常用 SQL 见技能 `aip-qa-platform` |
| 看板 API | `/api/requirements`、`/api/requirement/{jira}`、`/api/search?q=`、`/api/library`、`/api/open-findings` | 前端与 agent 共用一套 |

启动后打开 `http://localhost:8899`（或内网 `http://<本机IP>:8899`）。

## 还没做（P2）

- `qa import-sd`：从 SD「测试重点关注项」批量建用例（4.3.1 的 34 份 SD 里只有 11 份有该表格，只能当加速器）
- `qa replay`：只重跑上次 FAIL/BLOCKED 的用例
- 语义化 `case_key`（现在 C01 是需求内编号，跨需求聚合只能按 category）
