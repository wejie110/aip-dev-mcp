"""复测清单：把上一轮 FAIL/BLOCKED 的用例整理成一份可执行的清单。

**它不是自动重跑。** 平台不执行测试，只记录。这里生成的是「复测任务书」：
上轮挂的用例 + 当时预期 + 当时实际 + 失败原因，交给 agent 或人按着跑，
跑完用 qa_case 登记到新一轮。

只读，不改任何数据。可以给 MCP 用（agent 复测时正好需要）。
"""
import json

from . import db

CASES_SQL = """
SELECT cr.case_key, cr.scope_code, cr.verdict, cr.actual_json, cr.assertion,
       cr.fail_reason, cr.fail_owner, cr.seq,
       c.title, c.expected, c.category, c.priority
  FROM qa_case_run cr
  LEFT JOIN qa_test_case c ON c.id = cr.case_id
 WHERE cr.run_id = %s AND cr.verdict IN ('FAIL','BLOCKED')
 ORDER BY cr.case_key, cr.seq
"""


def _pick_run(cur, rid, round_no=None):
    if round_no:
        cur.execute("""SELECT id, run_no, round_no, verdict FROM qa_run
                       WHERE requirement_id=%s AND round_no=%s""", (rid, round_no))
    else:
        cur.execute("""SELECT id, run_no, round_no, verdict FROM qa_run
                       WHERE requirement_id=%s ORDER BY round_no DESC LIMIT 1""", (rid,))
    return cur.fetchone()


def build(jira, round_no=None):
    """返回 {jira, run_no, round_no, fail:[], blocked:[], markdown, start_args}"""
    conn = db.connect(autocommit=True)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT id, title, customer, version FROM qa_requirement WHERE jira_no=%s", (jira,))
            req = cur.fetchone()
            if not req:
                raise SystemExit(f"需求 {jira} 不在库里")
            run = _pick_run(cur, req.get("id"), round_no)
            if not run:
                raise SystemExit(f"{jira} 还没有登记过轮次，无从复测")

            cur.execute(CASES_SQL, (run.get("id"),))
            rows = cur.fetchall()
    finally:
        conn.close()

    fail = [r for r in rows if r["verdict"] == "FAIL"]
    blocked = [r for r in rows if r["verdict"] == "BLOCKED"]
    items = []
    for r in rows:
        actual = r.get("actual_json")
        if isinstance(actual, str):
            try:
                actual = json.loads(actual)
            except Exception:
                pass
        items.append({
            "case_key": r["case_key"], "title": r.get("title") or "",
            "expected": r.get("expected") or "", "verdict": r["verdict"],
            "actual": actual, "assertion": r.get("assertion"),
            "fail_reason": r.get("fail_reason"), "fail_owner": r.get("fail_owner"),
            "scope_code": r.get("scope_code"), "priority": r.get("priority"),
        })

    return {
        "jira": jira, "title": req.get("title"), "run_no": run.get("run_no"),
        "round_no": run.get("round_no"), "run_verdict": run.get("verdict"),
        "count": len(items), "fail_cnt": len(fail), "blocked_cnt": len(blocked),
        "items": items,
        "markdown": _render_md(jira, req, run, items),
        "start_args": {
            "jira": jira, "title": req.get("title"),
            "case_keys": [i["case_key"] for i in items],
        },
    }


def _render_md(jira, req, run, items):
    lines = [
        f"# {jira} 复测清单",
        "",
        f"- 需求：{req.get('title') or ''}",
        f"- 基准轮次：{run.get('run_no')}（第 {run.get('round_no')} 轮，本轮判定 {run.get('verdict')}）",
        f"- 待复测：FAIL {sum(1 for i in items if i['verdict']=='FAIL')} 条、"
        f"BLOCKED {sum(1 for i in items if i['verdict']=='BLOCKED')} 条",
        "",
    ]
    if not items:
        lines += ["上一轮没有 FAIL / BLOCKED，不需要复测。", ""]
        return "\n".join(lines)

    for it in items:
        lines.append(f"## {it['case_key']} {it['title'] or ''}")
        lines.append(f"- 上轮判定：{it['verdict']}"
                     + (f"（{it['fail_owner']}）" if it.get("fail_owner") else ""))
        if it.get("fail_reason"):
            lines.append(f"- 上轮原因：{it['fail_reason']}")
        if it.get("expected"):
            lines.append(f"- 预期：{it['expected']}")
        if it.get("actual") not in (None, "", {}):
            a = it["actual"]
            if isinstance(a, (dict, list)):
                a = json.dumps(a, ensure_ascii=False)
            lines.append(f"- 上轮实际：{str(a)[:400]}")
        if it.get("assertion"):
            lines.append(f"- 上轮断言：{str(it['assertion'])[:300]}")
        if it.get("priority"):
            lines.append(f"- 优先级：{it['priority']}")
        lines.append("")

    lines += [
        "---",
        "",
        "## 复测后登记",
        "",
        "跑完按原编号登记到新一轮，`expected` 沿用上面的预期（不要抄实现）：",
        "",
        "```",
        f'qa_start(jira="{jira}", title="{req.get("title") or ""}", author="你的名字", scope_items=[...])',
    ]
    for it in items:
        lines.append(f'qa_case(run_no="<上一步返回>", case_key="{it["case_key"]}", '
                     f'title="{it["title"]}", expected="<同上>", verdict="PASS|FAIL")')
    lines += ["qa_finish(run_no=\"<同上>\")", "```", ""]
    return "\n".join(lines)


def write(jira, round_no=None):
    """把清单落到 qa-data/{JIRA}/replay-{run_no}.md"""
    import os
    res = build(jira, round_no)
    root = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "qa-data", jira)
    os.makedirs(root, exist_ok=True)
    path = os.path.join(root, f"replay-{res['run_no']}.md")
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(res["markdown"])
    res["path"] = path
    return res
