"""把某需求的用例导出成 markdown 文件，落到 aip-doc/test-cases/{JIRA}/。

**人工触发的动作**：看板按钮或命令行，不进自动流程。

规则：
  - 一用例一文件，文件按 case_key 对应
  - 内容真变了才写盘（没变不写，保持 mtime，git 无噪音）
  - front-matter 不写导出时间（时间只在 index.md 出现一次）
  - 库里有但文件没有的手工文件不动
"""
import json
import os
import re

from . import db

DEFAULT_ROOT = os.environ.get("QA_TESTCASES_ROOT", "")

CASE_SQL = """
SELECT c.id, c.case_key, c.title, c.category, c.pattern_key, c.priority,
       c.source, c.template_key, c.sd_ref, c.tags, c.is_active,
       c.precondition, c.expected, c.updated_at
  FROM qa_test_case c
 WHERE c.requirement_id = %s
 ORDER BY c.is_active DESC, c.case_key
"""

LAST_RUN_SQL = """
SELECT u.run_no, u.round_no, cr.verdict, cr.actual_json, cr.assertion,
       cr.fail_reason, cr.fail_owner, cr.executed_at
  FROM qa_case_run cr JOIN qa_run u ON u.id = cr.run_id
 WHERE cr.case_id = %s
 ORDER BY u.round_no DESC, cr.id DESC
 LIMIT 1
"""

HISTORY_SQL = """
SELECT u.run_no, u.round_no, cr.verdict, cr.fail_reason, cr.fail_owner
  FROM qa_case_run cr JOIN qa_run u ON u.id = cr.run_id
 WHERE cr.case_id = %s
 ORDER BY u.round_no, cr.id
"""


def _root(root=None):
    root = root or os.getenv("QA_TESTCASES_ROOT") or DEFAULT_ROOT
    if root:
        return db.win_to_wsl(root)
    try:
        import yaml
        cfg_path = os.getenv("AIP_MCP_CONFIG", db.DEFAULT_MCP_CONFIG)
        cfg = yaml.safe_load(open(cfg_path, encoding="utf-8")) or {}
        p = (cfg.get("export") or {}).get("test_cases_root")
        if p:
            return db.win_to_wsl(p)
    except Exception:
        pass
    base = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    return os.path.join(base, "aip-doc", "test-cases")


def _safe(name, limit=40):
    s = re.sub(r'[\\/:*?"<>|\r\n\t]', "_", name or "").strip().strip(".")
    return (s[:limit] or "untitled")


def _yaml_val(v):
    if v is None:
        return "null"
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return str(v)
    s = str(v).replace("\n", " ").strip()
    if re.search(r'[:#\[\]{}",&*!|>\'"%@`]', s) or s == "":
        return '"' + s.replace('"', '\\"') + '"'
    return s


def render_case_md(case, last, history):
    tags = case["tags"]
    if isinstance(tags, str):
        try:
            tags = json.loads(tags)
        except Exception:
            tags = []
    fm = [
        "---",
        f"case_key: {_yaml_val(case['case_key'])}",
        f"title: {_yaml_val(case['title'])}",
        f"category: {_yaml_val(case['category'])}",
        f"pattern_key: {_yaml_val(case['pattern_key'])}",
        f"priority: {_yaml_val(case['priority'])}",
        f"source: {_yaml_val(case['source'])}",
        f"template_key: {_yaml_val(case['template_key'])}",
        f"sd_ref: {_yaml_val(case['sd_ref'])}",
        "tags: [" + ", ".join(_yaml_val(t) for t in (tags or [])) + "]",
        f"is_active: {_yaml_val(bool(case['is_active']))}",
        f"last_verdict: {_yaml_val((last or {}).get('verdict'))}",
        f"last_run: {_yaml_val((last or {}).get('run_no'))}",
        "---",
        "",
        f"# {case['case_key']} {case['title']}",
        "",
    ]
    if case.get("precondition"):
        fm += ["## 前置条件", str(case["precondition"]), ""]
    fm += ["## 预期", str(case.get("expected") or "（未填写）"), ""]

    if last:
        actual = last.get("actual_json")
        if isinstance(actual, str):
            try:
                actual = json.loads(actual)
            except Exception:
                pass
        if isinstance(actual, (dict, list)):
            actual = json.dumps(actual, ensure_ascii=False, indent=2)
        fm += [f"## 最近一次执行（{last['run_no']}）", f"- 判定：{last['verdict']}"]
        if last.get("assertion"):
            fm.append(f"- 断言：{str(last['assertion']).replace(chr(10), ' ')}")
        if actual:
            fm += ["- 实际：", "", "```", str(actual)[:2000], "```"]
        if last.get("fail_reason"):
            fm.append(f"- 失败原因（{last.get('fail_owner') or '-'}）：{last['fail_reason']}")
        fm.append("")

    if history:
        fm.append("## 变动历史")
        for h in history:
            line = f"- R{h['round_no']} {h['verdict']}"
            if h.get("fail_reason"):
                line += f"（{h.get('fail_owner') or '-'}）：{h['fail_reason']}"
            fm.append(line)
        fm.append("")

    return "\n".join(fm)


def render_index(jira, req, cases, last_updated):
    lines = [
        f"# {jira} 测试用例",
        "",
        f"- 需求：{req.get('title') or ''}",
        f"- 客户 / 版本：{req.get('customer') or '-'} / {req.get('version') or '-'}",
        f"- 用例数：{len(cases)}（其中无效 {sum(1 for c in cases if not c['is_active'])}）",
        f"- 用例最后更新：{last_updated}",
        "",
        "| 用例 | 标题 | 类别 | 模式 | 优先级 | 最近判定 | 来源 | 有效 |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for c in cases:
        lines.append(
            f"| {c['case_key']} | {c['title'] or ''} | {c['category'] or '-'} | "
            f"{c['pattern_key'] or '-'} | {c['priority'] or '-'} | {c.get('last_verdict') or '-'} | "
            f"{c['source'] or '-'} | {'是' if c['is_active'] else '否'} |")
    return "\n".join(lines) + "\n"


def export_cases(jira, root=None, dry_run=False):
    root = _root(root)
    out_dir = os.path.join(root, jira)
    conn = db.connect(autocommit=True)
    stats = {"jira": jira, "dir": out_dir, "added": 0, "updated": 0,
             "unchanged": 0, "deactivated": 0, "files": []}
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT id, title, customer, version, status FROM qa_requirement WHERE jira_no=%s", (jira,))
            req = cur.fetchone()
            if not req:
                raise SystemExit(f"需求 {jira} 不在库里")
            cur.execute(CASE_SQL, (req["id"],))
            cases = cur.fetchall()
            if not cases:
                raise SystemExit(f"{jira} 还没有用例，先 import-sd 或套模板")

            import datetime
            times = [c["updated_at"] for c in cases if c.get("updated_at")]
            last_updated = max(times).strftime("%Y-%m-%d %H:%M") if times else "-"
            rendered = {}
            for c in cases:
                cur.execute(LAST_RUN_SQL, (c["id"],))
                last = cur.fetchone()
                c["last_verdict"] = (last or {}).get("verdict")
                cur.execute(HISTORY_SQL, (c["id"],))
                hist = cur.fetchall()
                fname = f"{_safe(c['case_key'], 32)}_{_safe(c['title'], 40)}.md"
                rendered[fname] = render_case_md(c, last, hist)

            rendered["index.md"] = render_index(jira, req, cases, last_updated)

            if not dry_run:
                os.makedirs(out_dir, exist_ok=True)

            for fname, content in rendered.items():
                path = os.path.join(out_dir, fname)
                old = None
                if os.path.exists(path):
                    old = open(path, encoding="utf-8").read()
                if old == content:
                    stats["unchanged"] += 1
                    continue
                if dry_run:
                    stats["added" if old is None else "updated"] += 1
                    continue
                with open(path, "w", encoding="utf-8", newline="\n") as fh:
                    fh.write(content)
                stats["added" if old is None else "updated"] += 1
                stats["files"].append(fname)

            # 库里已废弃、但文件还在的：不删文件，只把 is_active 标成 false
            if not dry_run and os.path.isdir(out_dir):
                for fn in os.listdir(out_dir):
                    if not fn.endswith(".md") or fn == "index.md" or fn in rendered:
                        continue
                    p = os.path.join(out_dir, fn)
                    txt = open(p, encoding="utf-8").read()
                    if "is_active: true" in txt:
                        open(p, "w", encoding="utf-8", newline="\n").write(
                            txt.replace("is_active: true", "is_active: false", 1))
                        stats["deactivated"] += 1
    finally:
        conn.close()
    return stats
