"""HIAIP 走查与测试登记平台 —— MCP Server（远程 streamable-http 传输）

给团队的 agent 用：他们的 Claude Code / Cursor 配一个 URL 就能直接登记与查询，
不需要装 Python、不需要克隆代码、不需要手写 run.json。

工具设计成「分步记账」，不是一次塞一个巨大 JSON：
    qa_start   → 开一轮（自动算轮次号、带上需求信息与范围项）
    qa_case    → 记一条用例 + 它本次的执行结果
    qa_finding → 记一条走查发现
    qa_finish  → 收尾（自动算计数、转成 run.json 调 ingest 落库）
    qa_query   → 查需求看板 / 某需求明细
    qa_search  → 全局搜索（含关联号）

中间状态存 qa-data/{JIRA}/{run_no}/draft.json，进程重启不丢。
"""
import json
import os
from datetime import datetime
from typing import Annotated, Literal, Optional

from pydantic import Field

from . import db
from . import ingest as ing

try:  # mcp 2.x 有 ToolError；它的文本会原样传给客户端，普通异常不会
    from mcp.server.mcpserver.exceptions import ToolError
except Exception:  # pragma: no cover
    class ToolError(Exception):
        pass

DATA_ROOT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "qa-data")

CASE_VERDICTS = ("PASS", "FAIL", "BLOCKED", "SKIP", "NOT_RUN")
FAIL_OWNERS = ("our_code", "our_input", "our_data", "env", "vendor", "unknown")
FINDING_TYPES = ("defect", "non_blocking", "doc_outdated", "doc_conflict", "impl_decision", "question")
SEVERITIES = ("blocker", "major", "minor", "info")


# ------------------------------------------------------------------ 草稿读写

def _run_dir(jira, run_no):
    return os.path.join(DATA_ROOT, jira, run_no)


def _draft_path(jira, run_no):
    return os.path.join(_run_dir(jira, run_no), "draft.json")


def _save_draft(d):
    path = _draft_path(d["requirement"]["jira_no"], d["run"]["run_no"])
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=2)
    return path


def _load_draft(run_no):
    """按 run_no 找草稿（run_no 里带 JIRA 号，可直接定位）。"""
    jira = run_no.split("-R")[0]
    if not jira.upper().startswith("HIAIP"):
        jira = f"HIAIP-{jira}"
    path = _draft_path(jira, run_no)
    if not os.path.exists(path):
        raise ValueError(f"找不到草稿 {run_no}，先调 qa_start 开一轮")
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _next_run_no(cur, jira):
    cur.execute("""SELECT COALESCE(MAX(u.round_no),0) mx FROM qa_run u
                   JOIN qa_requirement r ON r.id=u.requirement_id WHERE r.jira_no=%s""", (jira,))
    rnd = (cur.fetchone()["mx"] or 0) + 1
    return f"{jira.replace('HIAIP-', '')}-R{rnd}-{datetime.now():%Y%m%d}", rnd


# ------------------------------------------------------------------ 工具实现

def _run(fn, *args, **kwargs):
    """调工具实现，把所有业务异常转成 ToolError。

    mcp 2.3 的规则：抛普通 Exception 只会给客户端一句
    "Error executing tool xxx"（原因留在服务端日志），只有 ToolError
    的文本才会传给客户端。所以业务错误必须在这里转一次。
    """
    try:
        return fn(*args, **kwargs)
    except ToolError:
        raise
    except SystemExit as e:
        raise ToolError(str(e)) from None
    except Exception as e:
        raise ToolError(str(e) or type(e).__name__) from None


def tool_brief(jira: str, desc_md=None, design_md=None, desc_src=None):
    """补需求描述与设计摘要（markdown）。qa_start 不收这两段，必须单独调。"""
    if not jira:
        raise ValueError("jira 必填")
    if not (desc_md or design_md):
        raise ValueError("desc_md 与 design_md 至少给一个")
    MAX = 30000
    for name, val in (("desc_md", desc_md), ("design_md", design_md)):
        if val and len(val) > MAX:
            raise ValueError(f"{name} 太长（{len(val)} 字符），上限 {MAX}")

    conn = db.connect(autocommit=True)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT id FROM qa_requirement WHERE jira_no=%s", (jira,))
            row = cur.fetchone()
            if not row:
                raise ValueError(f"需求 {jira} 还没登记，先 qa_start 开一轮再补需求/设计")
            sets, params = [], []
            if desc_md:
                sets.append("desc_md=%s"); params.append(desc_md)
            if design_md:
                sets.append("design_md=%s"); params.append(design_md)
            if desc_src:
                sets.append("desc_src=%s"); params.append(desc_src)
            params.append(row.get("id"))
            cur.execute(f"UPDATE qa_requirement SET {', '.join(sets)} WHERE id=%s", params)
            cur.execute("""SELECT CHAR_LENGTH(COALESCE(desc_md,'')) d,
                                  CHAR_LENGTH(COALESCE(design_md,'')) g, desc_src
                             FROM qa_requirement WHERE id=%s""", (row.get("id"),))
            r = cur.fetchone() or {}
            return {"jira": jira, "desc_len": r.get("d", 0), "design_len": r.get("g", 0),
                    "desc_src": r.get("desc_src")}
    finally:
        conn.close()


def tool_start(jira: str, title: str, author: str, scope_items: list,
               customer: str = None, version: str = None, services: list = None,
               category: str = None, owner: str = None,
               env: str = None, code_version: str = None, run_title: str = None):
    """开一轮登记：建/取需求，登记范围项，生成轮次草稿。"""
    if not jira:
        raise ValueError("jira 必填，如 HIAIP-8287")
    if not author:
        raise ValueError("author 必填（你的名字，用于记录谁登记的）")
    if not scope_items:
        raise ValueError("scope_items 必填：这轮要验哪些接口/功能，不验的也要给出并写 skip_reason")

    conn = db.connect(autocommit=True)
    try:
        cur = conn.cursor()
        cur.execute("SELECT * FROM qa_requirement WHERE jira_no=%s", (jira,))
        exist = cur.fetchone()
        run_no, rnd = _next_run_no(cur, jira)
    finally:
        conn.close()

    req = {
        "jira_no": jira,
        "related_jira": [], "title": title, "customer": customer, "category": category,
        "version": version, "requester": None, "owner": owner or author,
        "team": [author], "services": services or [],
        "sd_doc_path": None, "sd_doc_hash": None,
        "accept_basis": None, "desc_md": None, "design_md": None, "desc_src": None,
        "status": "reviewing",
    }
    if exist:
        # 需求已登记过：沿用库里的元信息，只补空值
        for k, col in (("title", "title"), ("customer", "customer"), ("category", "category"),
                       ("version", "version"), ("owner", "owner"), ("sd_doc_path", "sd_doc_path"),
                       ("accept_basis", "accept_basis"), ("desc_md", "desc_md"),
                       ("design_md", "design_md"), ("desc_src", "desc_src")):
            if exist.get(col):
                req[k] = exist[col]
        for k in ("related_jira", "team", "services"):
            v = exist.get(k)
            if isinstance(v, str):
                try:
                    req[k] = json.loads(v)
                except ValueError:
                    pass
            elif v:
                req[k] = v
        req["status"] = exist.get("status") or "reviewing"

    doc = {
        "requirement": req,
        "scope_items": scope_items,
        "run": {
            "run_no": run_no, "run_type": "mixed", "round_no": rnd,
            "title": run_title or f"第{rnd}轮",
            "env": env, "code_version": code_version,
            "operator": author, "reviewer": None,
            "started_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "finished_at": None,
            "verdict": None, "summary_md": None, "note": f"由 {author} 的 agent 通过 MCP 登记",
        },
        "findings": [], "cases": [], "datasets": [], "notes": [],
    }
    path = _save_draft(doc)
    return {
        "run_no": run_no, "round": rnd, "jira": jira,
        "需求是否已存在": bool(exist),
        "已登记范围项": len(scope_items),
        "草稿": path,
        "下一步": "用 qa_case 逐条记用例结果、qa_finding 记走查发现，最后 qa_finish 收尾落库",
    }


def tool_case(run_no: str, case_key: str, title: str, expected: str, verdict: str,
              scope_code: str = None, category: str = None, priority: str = None,
              assertion: str = None, fail_reason: str = None, fail_owner: str = None,
              cost_ms: int = None, actual=None, input_data=None,
              precondition: str = None, sd_ref: str = None, tags: list = None):
    """记一条用例 + 本次执行结果（同 case_key 多次调用会追加为多次执行）。"""
    if verdict not in CASE_VERDICTS:
        raise ValueError(f"verdict 只能是 {CASE_VERDICTS}")
    if verdict != "PASS":
        if not fail_reason:
            raise ValueError("非 PASS 必须给 fail_reason（一句话说明）")
        if not fail_owner:
            raise ValueError(f"非 PASS 必须给 fail_owner，取值：{FAIL_OWNERS}")
        if fail_owner not in FAIL_OWNERS:
            raise ValueError(f"fail_owner 只能是 {FAIL_OWNERS}")
    if not (expected or "").strip():
        raise ValueError("expected 必填，且要按文档独立推导，不能抄代码行为")

    d = _load_draft(run_no)
    entry = next((c for c in d["cases"] if c["case_key"] == case_key), None)
    if entry is None:
        entry = {
            "case_key": case_key, "scope_code": scope_code, "title": title,
            "category": category, "priority": priority, "precondition": precondition,
            "input_template": None, "expected": expected, "source": "manual",
            "sd_ref": sd_ref, "tags": tags or [], "runs": [],
        }
        d["cases"].append(entry)
    entry["runs"].append({
        "verdict": verdict, "cost_ms": cost_ms, "input_json": input_data,
        "actual_json": actual, "assertion": assertion,
        "fail_reason": fail_reason, "fail_owner": fail_owner,
    })
    _save_draft(d)
    return {
        "run_no": run_no, "case_key": case_key, "verdict": verdict,
        "该用例累计执行": len(entry["runs"]),
        "本轮用例数": len(d["cases"]),
    }


def tool_finding(run_no: str, finding_no: str, finding_type: str, title: str,
                 severity: str = None, location: str = None, basis: str = None,
                 expectation: str = None, actual: str = None, impact: str = None,
                 suggestion: str = None, status: str = "open"):
    """记一条走查发现（finding_no 在需求内稳定：第 1 轮提的 F1，第 2 轮还叫 F1）。"""
    if finding_type not in FINDING_TYPES:
        raise ValueError(f"finding_type 只能是 {FINDING_TYPES}")
    if severity and severity not in SEVERITIES:
        raise ValueError(f"severity 只能是 {SEVERITIES}")
    if not title:
        raise ValueError("title 必填")

    d = _load_draft(run_no)
    if any(f["finding_no"] == finding_no for f in d["findings"]):
        raise ValueError(f"{run_no} 里已有 {finding_no}，换一个编号")
    d["findings"].append({
        "finding_no": finding_no, "finding_type": finding_type, "severity": severity,
        "title": title, "location": location, "basis": basis,
        "expectation": expectation, "actual": actual, "impact": impact,
        "suggestion": suggestion, "status": status,
    })
    _save_draft(d)
    return {"run_no": run_no, "finding_no": finding_no, "本轮发现数": len(d["findings"])}


def tool_finish(run_no: str, summary: str = None, verdict: str = None):
    """收尾：算计数、生成 run.json 并入库。"""
    d = _load_draft(run_no)
    if not d["cases"] and not d["findings"]:
        raise ValueError("这轮什么也没记（既无用例也无发现），不落库")
    d["run"]["finished_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    d["run"]["summary_md"] = summary
    d["run"]["verdict"] = verdict
    d["_dir"] = _run_dir(d["requirement"]["jira_no"], run_no)
    d["_source"] = os.path.join(d["_dir"], "run.json")

    path = os.path.join(d["_dir"], "run.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump({k: v for k, v in d.items() if not k.startswith("_")},
                  f, ensure_ascii=False, indent=2)

    res = ing.ingest(d)
    os.remove(_draft_path(d["requirement"]["jira_no"], run_no))
    return {
        "已入库": res,
        "run.json": path,
        "看板": "http://192.168.14.7:8899",
        "提示": "run.json 已归档，报告可随时用 qa render 生成",
    }


def tool_query(jira: str = None):
    """不带 jira：返回需求看板；带 jira：返回该需求的一轮结论摘要。

    注意：MCP 工具必须返回 dict。直接返回 list 会被 SDK 当成 content 数组、
    只暴露第一个元素（实测 mcp 2.0/2.3 都是），所以列表一律包在字段里。
    """
    conn = db.connect(autocommit=True)
    try:
        cur = conn.cursor()
        if not jira:
            cur.execute("""SELECT jira_no, title, customer, status, last_round, last_verdict,
                                  last_pass_rate, open_findings, case_cnt
                           FROM v_qa_requirement_board ORDER BY last_run_at DESC""")
            rows = [dict(r) for r in cur.fetchall()]
            return {"count": len(rows), "requirements": rows}
        cur.execute("""SELECT r.*, (SELECT COUNT(*) FROM qa_review_finding f
                                    WHERE f.requirement_id=r.id AND f.status='open') open_findings
                       FROM qa_requirement r WHERE r.jira_no=%s""", (jira,))
        req = cur.fetchone()
        if not req:
            raise ValueError(f"库里没有 {jira}")
        cur.execute("""SELECT run_no, round_no, verdict, cnt_pass, cnt_fail, cnt_blocked,
                              cnt_not_run, summary_md FROM qa_run
                       WHERE requirement_id=%s ORDER BY round_no""", (req["id"],))
        runs = [dict(r) for r in cur.fetchall()]
        cur.execute("""SELECT finding_no, finding_type, severity, title, status
                       FROM qa_review_finding WHERE requirement_id=%s ORDER BY finding_no""",
                    (req["id"],))
        findings = [dict(r) for r in cur.fetchall()]
        return dict(jira=jira, title=req["title"], status=req["status"],
                    final_verdict=req["final_verdict"], open_findings=req["open_findings"],
                    rounds=runs, findings=findings)
    finally:
        conn.close()


def tool_replay(jira: str, round_no=None):
    """复测清单：上一轮 FAIL/BLOCKED 的用例（只读）。"""
    from . import replay as rp
    try:
        res = rp.build(jira, round_no)
    except SystemExit as e:
        raise ValueError(str(e))
    # 只回结构化的部分，markdown 太长不适合进模型上下文
    return {
        "jira": res["jira"], "run_no": res["run_no"], "round_no": res["round_no"],
        "count": res["count"], "fail_cnt": res["fail_cnt"], "blocked_cnt": res["blocked_cnt"],
        "items": [{
            "case_key": i["case_key"], "title": i["title"], "verdict": i["verdict"],
            "expected": i["expected"], "fail_reason": i["fail_reason"],
            "fail_owner": i["fail_owner"], "priority": i["priority"],
        } for i in res["items"]],
        "start_args": res["start_args"],
    }


def tool_search(q: str):
    """全局搜索：JIRA 号（含关联号）/ 需求名 / 用例 / 走查发现。"""
    if not q or not q.strip():
        raise ValueError("搜索词不能为空")
    like = f"%{q.strip().lower()}%"
    conn = db.connect(autocommit=True)
    try:
        cur = conn.cursor()
        cur.execute("""SELECT hit_type, ref_no, title, subtitle FROM v_qa_search
                       WHERE search_text LIKE %s LIMIT 40""", (like,))
        rows = [dict(r) for r in cur.fetchall()]
        return {"count": len(rows), "hits": rows}
    finally:
        conn.close()


# ------------------------------------------------------------------ MCP 注册

def build():
    from mcp.server import MCPServer

    srv = MCPServer(
        "hiaip-qa",
        version="1.0.0",
        instructions=(
            "HIAIP 走查与测试登记平台。跑完代码走查或接口测试后，按下面顺序登记："
            "① qa_start 开一轮（给 jira/title/author 和这轮要验的范围项）；"
            "② qa_case 逐条记用例与判定，qa_finding 记走查发现；"
            "③ qa_finish 收尾落库。"
            "判定非 PASS 必须给 fail_reason + fail_owner（our_code/our_input/our_data/env/vendor）。"
            "expected 必须按需求文档独立推导，不能抄代码行为。"
            "另外：qa_start 不收需求描述和设计摘要，要补这两段单独调 "
            "qa_brief(jira, desc_md, design_md, desc_src)——看板「需求与设计」双栏显示的就是它们。"
        ),
    )

    @srv.tool(name="qa_start", description="开一轮走查/测试登记。会自动算轮次号；需求不存在则新建，已存在则沿用其元信息。scope_items 传这轮要验的接口/功能列表，不验的也要给并写 skip_reason。")
    def _start(
        jira: Annotated[str, Field(description="需求号，如 HIAIP-8287")],
        title: Annotated[str, Field(description="需求名称")],
        author: Annotated[str, Field(description="你的名字，会记成这轮的执行人")],
        scope_items: Annotated[list, Field(description='范围项数组，每项 {"item_type":"api|feature|page|job|config|mq","item_code":"nsos.confirmZcys","item_name":"收货单确认","in_scope":1,"skip_reason":null}')],
        customer: Annotated[Optional[str], Field(default=None, description="客户，如 天福")] = None,
        version: Annotated[Optional[str], Field(default=None, description="版本，如 4.3.1")] = None,
        services: Annotated[Optional[list], Field(default=None, description='参与服务，如 ["aip-nsos"]')] = None,
        category: Annotated[Optional[str], Field(default=None, description="需求类别")] = None,
        env: Annotated[Optional[str], Field(default=None, description="测的环境：网关/库/门店")] = None,
        code_version: Annotated[Optional[str], Field(default=None, description="分支@commit")] = None,
        run_title: Annotated[Optional[str], Field(default=None, description="本轮标题，如 第1轮·编码后走查+接口测试")] = None,
    ):
        return _run(tool_start, jira, title, author, scope_items, customer, version, services,
                          category, None, env, code_version, run_title)

    @srv.tool(
        name="qa_brief",
        description="补需求描述与设计摘要（markdown）。从 SD 文档提炼后送进来，看板「需求与设计」双栏显示的就是这两段。"
                    "qa_start 不接收这两段，必须单独调本工具（可在开轮前后任何时候调）。",
    )
    def _brief(
        jira: Annotated[str, Field(description="需求号，如 HIAIP-8340")],
        desc_md: Annotated[Optional[str], Field(
            default=None, description="需求描述（markdown），从 SD 的「需求描述」章节提炼：背景、要做什么、验收点")] = None,
        design_md: Annotated[Optional[str], Field(
            default=None, description="设计摘要（markdown），从 SD 的「实现方案」章节提炼：改了哪几个类/表、关键逻辑")] = None,
        desc_src: Annotated[Optional[str], Field(
            default=None, description="来源标注，如 SD 20261201_HIAIP-8340_南非离线盘点.md")] = None,
    ):
        return _run(tool_brief, jira, desc_md, design_md, desc_src)

    @srv.tool(name="qa_case", description="记一条用例及其本次执行结果。同一 case_key 多次调用会追加为多次执行（如缓存 miss/hit 各一次）。非 PASS 必须给 fail_reason 和 fail_owner。")
    def _case(
        run_no: Annotated[str, Field(description="qa_start 返回的轮次号")],
        case_key: Annotated[str, Field(description="需求内用例编号，如 C01")],
        title: Annotated[str, Field(description="场景名")],
        expected: Annotated[str, Field(description="预期结果（按文档推导，不能抄实现）")],
        verdict: Annotated[Literal["PASS", "FAIL", "BLOCKED", "SKIP", "NOT_RUN"], Field(description="判定")],
        scope_code: Annotated[Optional[str], Field(default=None, description="归属的接口/功能 item_code")] = None,
        category: Annotated[Optional[Literal["normal", "validation", "boundary", "no_data", "cache", "push", "concurrency", "regression"]], Field(default=None, description="场景类别")] = None,
        priority: Annotated[Optional[Literal["P0", "P1", "P2"]], Field(default=None, description="优先级")] = None,
        assertion: Annotated[Optional[str], Field(default=None, description="断言要点 / 差异说明")] = None,
        fail_reason: Annotated[Optional[str], Field(default=None, description="非 PASS 的原因（一句话）")] = None,
        fail_owner: Annotated[Optional[Literal["our_code", "our_input", "our_data", "env", "vendor", "unknown"]], Field(default=None, description="归因：我们的代码/输入/造数、环境、对端")] = None,
        cost_ms: Annotated[Optional[int], Field(default=None, description="接口耗时")] = None,
        actual: Annotated[Optional[dict], Field(default=None, description="实际响应/实际值")] = None,
        input_data: Annotated[Optional[dict], Field(default=None, description="实际入参")] = None,
        precondition: Annotated[Optional[str], Field(default=None, description="前置条件")] = None,
        sd_ref: Annotated[Optional[str], Field(default=None, description="对应 SD 章节")] = None,
        tags: Annotated[Optional[list], Field(default=None, description='标签，如 ["缓存"]')] = None,
    ):
        return _run(tool_case, run_no, case_key, title, expected, verdict, scope_code, category,
                         priority, assertion, fail_reason, fail_owner, cost_ms, actual,
                         input_data, precondition, sd_ref, tags)

    @srv.tool(name="qa_finding", description="记一条走查发现。finding_no 在需求内稳定（第1轮提的 F1，第2轮还叫 F1）。")
    def _finding(
        run_no: Annotated[str, Field(description="轮次号")],
        finding_no: Annotated[str, Field(description="需求内稳定编号，如 F1")],
        finding_type: Annotated[Literal["defect", "non_blocking", "doc_outdated", "doc_conflict", "impl_decision", "question"], Field(description="类型")],
        title: Annotated[str, Field(description="一句话标题")],
        severity: Annotated[Optional[Literal["blocker", "major", "minor", "info"]], Field(default=None, description="级别")] = None,
        location: Annotated[Optional[str], Field(default=None, description="文件:行号")] = None,
        basis: Annotated[Optional[str], Field(default=None, description="口径出处：文件+行号+原文")] = None,
        expectation: Annotated[Optional[str], Field(default=None, description="要求是什么")] = None,
        actual: Annotated[Optional[str], Field(default=None, description="实现/实测是什么")] = None,
        impact: Annotated[Optional[str], Field(default=None, description="影响")] = None,
        suggestion: Annotated[Optional[str], Field(default=None, description="建议/修法")] = None,
        status: Annotated[Literal["open", "fixed", "wontfix", "clarified", "accepted_asis", "closed"], Field(default="open", description="处置状态")] = "open",
    ):
        return _run(tool_finding, run_no, finding_no, finding_type, title, severity, location,
                            basis, expectation, actual, impact, suggestion, status)

    @srv.tool(name="qa_finish", description="收尾并落库：自动算通过/失败/阻塞计数、生成 run.json 归档、写入平台。看完结果再调。")
    def _finish(
        run_no: Annotated[str, Field(description="轮次号")],
        summary: Annotated[Optional[str], Field(default=None, description="本轮结论摘要（一两句）")] = None,
        verdict: Annotated[Optional[Literal["PASS", "FAIL", "BLOCKED", "MIXED", "NOT_RUN"]], Field(default=None, description="本轮总判定，不给则按用例结果自动推")] = None,
    ):
        return _run(tool_finish, run_no, summary, verdict)

    @srv.tool(name="qa_query", description="不带参数返回所有需求看板（状态/最近判定/通过率/未关闭发现）；带 jira 返回该需求的轮次与走查发现明细。")
    def _query(jira: Annotated[Optional[str], Field(default=None, description="需求号，如 HIAIP-8247")] = None):
        return _run(tool_query, jira)

    @srv.tool(name="qa_search", description="全局搜索：JIRA 号（含合批的关联号）、需求名、用例场景、走查发现。")
    def _search(q: Annotated[str, Field(description="搜索词，如 8248 或 箱数")]):
        return _run(tool_search, q)

    @srv.tool(
        name="qa_replay",
        description="复测清单：列出上一轮 FAIL/BLOCKED 的用例及当时的预期、实际、失败原因。"
                    "只读不改数据。拿到后在新一轮里用 qa_case 按这些 case_key 重新登记。",
    )
    def _replay(
        jira: Annotated[str, Field(description="JIRA 号，如 HIAIP-8247")],
        round_no: Annotated[int | None, Field(description="第几轮；不给则取最近一轮")] = None,
    ):
        return _run(tool_replay, jira, round_no)

    return srv


def run(host="0.0.0.0", port=8900, transport="streamable-http"):
    srv = build()
    if transport == "stdio":
        # stdio 下 stdout 是 JSON-RPC 通道，不能 print 任何东西
        srv.run()
        return
    print(f"MCP 已启动： http://{host}:{port}/mcp   （给组员的 agent 用）")
    srv.run(transport="streamable-http", host=host, port=port)
