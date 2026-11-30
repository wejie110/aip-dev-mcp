"""从库里生成 md 报告（替代手写；叙述性的几段留给 agent 补）。"""
import json
import os

from . import db

TYPE_TEXT = {"defect": "缺陷", "non_blocking": "非阻断", "doc_outdated": "文档待同步",
             "doc_conflict": "文档冲突", "impl_decision": "实现自定", "question": "疑问项"}
STATUS_TEXT = {"open": "待处理", "fixed": "已修复", "wontfix": "不改",
               "clarified": "已澄清", "accepted_asis": "按现状", "closed": "已关闭"}
SCOPE_TEXT = {"api": "接口", "feature": "功能", "page": "页面", "job": "定时任务",
              "config": "配置项", "mq": "消息"}
REQ_STATUS_TEXT = {"draft": "草稿", "design_done": "设计完成", "reviewing": "走查中",
                   "fixing": "待修复", "retesting": "待复测", "accepted": "已验收",
                   "accepted_with_risk": "带风险验收", "on_hold": "挂起"}


def _rows(cur, sql, p=None):
    cur.execute(sql, p or ())
    return cur.fetchall()


def _loads(v):
    """pymysql 把 JSON 列当字符串返回，这里统一解成 list/dict。"""
    if isinstance(v, (list, dict)):
        return v
    if not v:
        return []
    try:
        return json.loads(v)
    except (TypeError, ValueError):
        return []


def _cell(v):
    if v is None or v == "":
        return "—"
    return str(v).replace("|", "\\|").replace("\n", "<br>")


def load(jira, round_no=None):
    """取一个需求（指定轮次或最近一轮）的完整数据。"""
    conn = db.connect(autocommit=True)
    try:
        cur = conn.cursor()
        req = _rows(cur, "SELECT * FROM qa_requirement WHERE jira_no=%s", (jira,))
        if not req:
            raise SystemExit(f"库里没有需求 {jira}")
        req = req[0]
        for k in ("related_jira", "team", "services"):
            req[k] = _loads(req.get(k))
        runs = _rows(cur, "SELECT * FROM qa_run WHERE requirement_id=%s ORDER BY round_no", (req["id"],))
        if not runs:
            raise SystemExit(f"{jira} 还没有任何轮次")
        if round_no:
            picked = [r for r in runs if r["round_no"] == round_no]
            if not picked:
                raise SystemExit(f"{jira} 没有第 {round_no} 轮")
            run = picked[0]
        else:
            run = runs[-1]

        scopes = _rows(cur, "SELECT * FROM qa_scope_item WHERE requirement_id=%s ORDER BY in_scope DESC, id", (req["id"],))
        findings = _rows(cur, """SELECT * FROM qa_review_finding WHERE requirement_id=%s
                                 ORDER BY finding_no""", (req["id"],))
        cases = _rows(cur, """SELECT c.*, s.item_code AS scope_code, s.item_name AS scope_name
                              FROM qa_test_case c LEFT JOIN qa_scope_item s ON s.id=c.scope_item_id
                              WHERE c.requirement_id=%s ORDER BY c.id""", (req["id"],))
        case_runs = _rows(cur, """SELECT cr.*, u.round_no FROM qa_case_run cr
                                  JOIN qa_run u ON u.id=cr.run_id
                                  WHERE u.requirement_id=%s ORDER BY cr.case_key, cr.seq""", (req["id"],))
        evidence = _rows(cur, """SELECT * FROM qa_evidence WHERE requirement_id=%s ORDER BY id""", (req["id"],))
        datasets = _rows(cur, "SELECT * FROM qa_dataset WHERE requirement_id=%s ORDER BY id", (req["id"],))
        notes = _rows(cur, "SELECT * FROM qa_note WHERE requirement_id=%s ORDER BY created_at", (req["id"],))
        return dict(req=req, runs=runs, run=run, scopes=scopes, findings=findings,
                    cases=cases, case_runs=case_runs, evidence=evidence,
                    datasets=datasets, notes=notes)
    finally:
        conn.close()


def render_md(jira, round_no=None):
    d = load(jira, round_no)
    req, run, runs = d["req"], d["run"], d["runs"]
    L = []
    a = L.append

    a(f"# {req['jira_no']} 代码走查与接口全场景测试报告（第 {run['round_no']} 轮）")
    a("")
    related = req.get("related_jira") or []
    a("| 项 | 内容 |")
    a("|---|---|")
    a(f"| 需求 / 关联号 | {req['jira_no']}{' / ' + ', '.join(related) if related else ''} · {req['title']} |")
    a(f"| 需求状态 | {REQ_STATUS_TEXT.get(req['status'], req['status'])}"
      f"{'（最终结论 ' + req['final_verdict'] + '）' if req.get('final_verdict') else ''} |")
    a(f"| 执行人 / 复核人 | {_cell(run.get('operator'))} / {_cell(run.get('reviewer'))} |")
    a(f"| 环境 | {_cell(run.get('env'))} |")
    a(f"| 代码版本 | `{_cell(run.get('code_version'))}` |")
    a(f"| 依据 | {_cell(req.get('accept_basis'))} |")
    a(f"| 本轮时间 | {_cell(run.get('started_at'))} → {_cell(run.get('finished_at'))} |")
    a(f"| 轮次号 | `{run['run_no']}`（共 {len(runs)} 轮） |")
    a("")

    # 一、结论摘要
    a("## 一、结论摘要")
    a("")
    total = run["cnt_pass"] + run["cnt_fail"] + run["cnt_blocked"] + run["cnt_skip"] + run["cnt_not_run"]
    a("| 判定 | 通过 | 失败 | 阻塞 | 跳过 | 未执行 | 合计 |")
    a("|---|---|---|---|---|---|---|")
    a(f"| 数量 | {run['cnt_pass']} | {run['cnt_fail']} | {run['cnt_blocked']} | "
      f"{run['cnt_skip']} | {run['cnt_not_run']} | {total} |")
    a("")
    if run.get("summary_md"):
        a(f"**本轮结论（{run['verdict']}）**：{run['summary_md']}")
        a("")
    open_f = [f for f in d["findings"] if f["status"] == "open"]
    if open_f:
        a(f"未关闭走查发现 {len(open_f)} 条："
          + "、".join(f"{f['finding_no']}({TYPE_TEXT.get(f['finding_type'], f['finding_type'])})" for f in open_f))
        a("")

    # 二、需求与设计
    if req.get("desc_md") or req.get("design_md"):
        a("## 二、需求与设计（抽取自 SD）")
        a("")
        if req.get("desc_src"):
            a(f"> 来源：{req['desc_src']}")
            a("")
        if req.get("desc_md"):
            a("### 2.1 需求描述")
            a("")
            a(req["desc_md"])
            a("")
        if req.get("design_md"):
            a("### 2.2 简要设计方案")
            a("")
            a(req["design_md"])
            a("")

    # 三、走查
    a("## 三、代码走查结论")
    a("")
    if not d["findings"]:
        a("本轮无走查发现。")
        a("")
    else:
        a("| 编号 | 类型 | 级别 | 标题 | 位置 | 处置 |")
        a("|---|---|---|---|---|---|")
        for f in d["findings"]:
            a(f"| {f['finding_no']} | {TYPE_TEXT.get(f['finding_type'], f['finding_type'])} | "
              f"{_cell(f.get('severity'))} | {_cell(f['title'])} | `{_cell(f.get('location'))}` | "
              f"{STATUS_TEXT.get(f['status'], f['status'])} |")
        a("")
        for f in d["findings"]:
            if f["finding_type"] not in ("defect", "doc_conflict"):
                continue
            a(f"### {f['finding_no']} {f['title']}")
            a("")
            a(f"- **位置**：`{_cell(f.get('location'))}`")
            a(f"- **口径出处**：{_cell(f.get('basis'))}")
            a(f"- **应为**：{_cell(f.get('expectation'))}")
            a(f"- **实测**：{_cell(f.get('actual'))}")
            a(f"- **影响**：{_cell(f.get('impact'))}")
            a(f"- **建议**：{_cell(f.get('suggestion'))}")
            a(f"- **状态**：{STATUS_TEXT.get(f['status'], f['status'])}")
            evs = [e for e in d["evidence"] if e["owner_type"] == "finding" and e["owner_id"] == f["id"]]
            for ev in evs:
                a(f"- **证据（{ev['kind']}）**：{_cell(ev.get('title'))}")
                if ev.get("content"):
                    a("")
                    a("```")
                    a(ev["content"].rstrip())
                    a("```")
            a("")

    # 四、测试范围
    a("## 四、测试范围")
    a("")
    in_s = [s for s in d["scopes"] if s["in_scope"]]
    out_s = [s for s in d["scopes"] if not s["in_scope"]]
    a("| 类型 | 接口 / 功能 | 名称 | 服务 |")
    a("|---|---|---|---|")
    for s in in_s:
        a(f"| {SCOPE_TEXT.get(s['item_type'], s['item_type'])} | `{s['item_code']}` | "
          f"{_cell(s.get('item_name'))} | {_cell(s.get('service'))} |")
    a("")
    if out_s:
        a("**明确不做的**：")
        a("")
        for s in out_s:
            a(f"- `{s['item_code']}`（{_cell(s.get('item_name'))}）：{_cell(s.get('skip_reason'))}")
        a("")

    # 五、用例结果
    a(f"## 五、接口测试结果（第 {run['round_no']} 轮）")
    a("")
    by_key = {}
    for cr in d["case_runs"]:
        by_key.setdefault(cr["case_key"], []).append(cr)
    a("| 用例 | 接口 | 场景 | 类别 | 优先 | 预期 | 判定 | 断言 |")
    a("|---|---|---|---|---|---|---|---|")
    for c in d["cases"]:
        rs = [r for r in by_key.get(c["case_key"], []) if r["round_no"] == run["round_no"]]
        if not rs:
            continue
        for r in rs:
            a(f"| {c['case_key']} | `{_cell(c.get('scope_code'))}` | {_cell(c['title'])} | "
              f"{_cell(c.get('category'))} | {_cell(c.get('priority'))} | {_cell(c.get('expected'))} | "
              f"**{r['verdict']}** | {_cell(r.get('assertion'))} |")
    a("")
    fails = [r for r in d["case_runs"] if r["round_no"] == run["round_no"] and r["verdict"] in ("FAIL", "BLOCKED")]
    if fails:
        a("**失败与阻塞明细**：")
        a("")
        a("| 用例 | 判定 | 归因 | 原因 |")
        a("|---|---|---|---|")
        for r in fails:
            a(f"| {r['case_key']} | {r['verdict']} | `{_cell(r.get('fail_owner'))}` | {_cell(r.get('fail_reason'))} |")
        a("")

    # 六、测试数据
    if d["datasets"]:
        a("## 六、测试数据")
        a("")
        a("| 库 | 表 | 分片 | 数据键 | 前缀 | 行数 | 覆盖点 | 已清理 |")
        a("|---|---|---|---|---|---|---|---|")
        for ds in d["datasets"]:
            a(f"| {_cell(ds.get('env_db'))} | `{_cell(ds['table_name'])}` | {_cell(ds.get('shard_no'))} | "
              f"{_cell(ds.get('data_key'))} | {_cell(ds.get('prefix'))} | {_cell(ds.get('row_count'))} | "
              f"{_cell(ds.get('keyword'))} | {'是' if ds['cleaned'] else '否'} |")
        a("")

    # 七、证据
    if d["evidence"]:
        a("## 七、证据")
        a("")
        for ev in d["evidence"]:
            a(f"- **[{ev['kind']}]** {_cell(ev.get('title'))}"
              + (f"　`{ev['file_path']}`" if ev.get("file_path") else ""))
        a("")

    # 八、未覆盖
    a("## 八、未覆盖 / 未验证项")
    a("")
    blocked = [r for r in d["case_runs"] if r["round_no"] == run["round_no"] and r["verdict"] in ("BLOCKED", "NOT_RUN")]
    if not blocked and not out_s:
        a("无。")
    else:
        for r in blocked:
            a(f"- 用例 {r['case_key']}（{r['verdict']}）：{_cell(r.get('fail_reason'))}")
        for s in out_s:
            a(f"- 范围项 `{s['item_code']}`：{_cell(s.get('skip_reason'))}")
    a("")

    # 九、讨论
    if d["notes"]:
        a("## 九、讨论与决策")
        a("")
        for n in d["notes"]:
            a(f"- **{n['author']}**（{n['category']}，{n['created_at']}）：{n['content']}")
        a("")

    a("## 十、待补")
    a("")
    a("> 以下由执行人/agent 补充：缓存行为验证、字段级审计的差异项、后续回归要点。")
    a("")
    return "\n".join(L)


def write_report(jira, round_no=None, out_dir=None):
    md = render_md(jira, round_no)
    d = load(jira, round_no)
    run = d["run"]
    name = f"{run['run_no']}_走查与测试报告.md"
    target_dir = out_dir or os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                         "qa-data", d["req"]["jira_no"], run["run_no"])
    os.makedirs(target_dir, exist_ok=True)
    path = os.path.join(target_dir, name)
    with open(path, "w", encoding="utf-8") as f:
        f.write(md)

    conn = db.connect(autocommit=True)
    try:
        cur = conn.cursor()
        cur.execute("UPDATE qa_run SET report_path=%s WHERE id=%s", (path, run["id"]))
    finally:
        conn.close()
    return path, len(md.splitlines())
