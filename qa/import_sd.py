"""从 SD 文档导入用例与测试范围。

**人工触发的动作**：不挂在 qa_start / qa_ingest / qa_finish 流程里，agent 不会自己调。

解析优先级：
  1. `### 测试重点关注项` + 表格（`| # | 场景 | 预期 |`）→ 用例
  2. `### 测试重点关注项` + 有序列表（`1. **要点**：说明`）→ 用例
  3. `### 测试范围` 列表 → scope_items

幂等：按 (requirement_id, sd_ref) 匹配。
  0 条 → 新增；1 条 → 更新；多条 → 跳过并告警（历史手工数据里同一个 sd_ref 可能挂多条）。
  不用唯一索引，因为历史数据存在重复（实测 7 组）。
"""
import glob
import os
import re

from . import db

# ── SD 根目录：环境变量 > config.yaml 的 sd.root > 工程同级 aip-doc/sd ──────

def sd_root():
    p = os.getenv("QA_SD_ROOT")
    if p:
        return db.win_to_wsl(p)
    try:
        import yaml
        cfg_path = os.getenv("AIP_MCP_CONFIG", db.DEFAULT_MCP_CONFIG)
        cfg = yaml.safe_load(open(cfg_path, encoding="utf-8")) or {}
        p = (cfg.get("sd") or {}).get("root")
        if p:
            return db.win_to_wsl(p)
    except Exception:
        pass
    base = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    return os.path.join(base, "aip-doc", "sd")


def find_sd(jira, root=None):
    """按 JIRA 号在 SD 目录里找文件，返回第一个命中。"""
    root = root or sd_root()
    hits = sorted(glob.glob(os.path.join(root, "**", f"*{jira}*.md"), recursive=True))
    return hits[0] if hits else None


# ── 解析 ────────────────────────────────────────────────────────────────

def _section(text, title):
    """抓 `### {title}` 下的正文，到下一个同级或更高级标题为止。"""
    m = re.search(rf"^(#{{2,4}})\s*{title}\s*$", text, re.M)
    if not m:
        return None
    level = len(m.group(1))
    start = m.end()
    nxt = re.search(rf"^#{{1,{level}}}\s", text[start:], re.M)
    return text[start: start + nxt.start()] if nxt else text[start:]


def _table_rows(body):
    """把 markdown 表格解析成 list[list[str]]，去掉分隔行。"""
    lines = [l.strip() for l in body.splitlines() if l.strip().startswith("|")]
    if not lines:
        return []
    rows = [[c.strip() for c in l.strip().strip("|").split("|")] for l in lines]
    return [r for r in rows if not all(re.fullmatch(r":?-{2,}:?", c or "") for c in r)]


def parse_focus(body):
    """测试重点关注项 → [{n, title, expected}]"""
    if not body:
        return []
    rows = _table_rows(body)
    if len(rows) >= 2:
        hdr = rows[0]
        def col(*names):
            for i, h in enumerate(hdr):
                if any(n in h for n in names):
                    return i
            return None
        i_scene, i_exp, i_no = col("场景", "测试项", "名称"), col("预期", "断言"), col("#", "序号")
        out = []
        for r in rows[1:]:
            title = r[i_scene] if i_scene is not None and i_scene < len(r) else (r[0] if r else "")
            exp = r[i_exp] if i_exp is not None and i_exp < len(r) else ""
            no = r[i_no] if i_no is not None and i_no < len(r) else str(len(out) + 1)
            if not title:
                continue
            out.append({"n": _to_int(no, len(out) + 1), "title": title, "expected": exp or title})
        return out

    # 有序列表形态：1. **要点**：说明
    out = []
    for line in body.splitlines():
        m = re.match(r"^\s*(\d+)\s*[.、)]\s*(.+)$", line)
        if not m:
            continue
        n, rest = int(m.group(1)), m.group(2).strip()
        mm = re.match(r"^\*\*(.+?)\*\*\s*[：:]\s*(.*)$", rest)
        if mm:
            title, exp = mm.group(1).strip(), mm.group(2).strip()
        else:
            title, exp = rest[:60], rest
        out.append({"n": n, "title": title, "expected": exp or title})
    return out


def parse_scope(body):
    """测试范围 → [{n, text}]"""
    if not body:
        return []
    out = []
    for line in body.splitlines():
        m = re.match(r"^\s*(\d+)\s*[.、)]\s*(.+)$", line)
        if m:
            out.append({"n": int(m.group(1)), "text": m.group(2).strip()})
    return out


def _to_int(s, default):
    try:
        return int(re.sub(r"\D", "", str(s)) or default)
    except Exception:
        return default


# ── 分类初判 ────────────────────────────────────────────────────────────

CAT_RULES = [
    # 先判回归：「存量…为空」的预期是「与改造前逐行一致」，本质是回归不是空值
    (r"回归基线|逐行一致|全等|等价性|改造前一致", "regression"),
    (r"为空|空值|未传|缺失|无数据|null|空串|不带该字段", "no_data"),
    (r"超长|边界|列宽|长度上限|上限|下限|超\s*\d{2,}", "boundary"),
    (r"非法|格式|字母|校验|拦截|报错|400|前端提示", "validation"),
    (r"并发|同时提交|重复提交|幂等", "concurrency"),
    (r"缓存|redis|命中率", "cache"),
    (r"推送|报文|MQ|下发|消息体", "push"),
]


def guess_category(text):
    for pat, cat in CAT_RULES:
        if re.search(pat, text or "", re.I):
            return cat
    return "normal"


# ── 导入 ────────────────────────────────────────────────────────────────

def _next_case_no(cur, rid):
    cur.execute(
        "SELECT case_key FROM qa_test_case WHERE requirement_id=%s AND case_key REGEXP '^C[0-9]+$'",
        (rid,))
    nums = [int(re.sub(r"\D", "", r["case_key"])) for r in cur.fetchall() if re.sub(r"\D", "", r["case_key"])]
    return (max(nums) if nums else 0) + 1


def import_sd(jira, path=None, dry_run=False, source_label="sd_test_item", force=False):
    """解析 SD 并写入用例/范围项。返回统计 dict。"""
    path = path or find_sd(jira)
    if not path or not os.path.exists(path):
        raise SystemExit(f"找不到 {jira} 的 SD 文件（根目录 {sd_root()}），请用 --file 指定")

    text = open(path, encoding="utf-8", errors="ignore").read().replace("\r\n", "\n").replace("\r", "\n")
    focus = parse_focus(_section(text, "测试重点关注项"))
    scope = parse_scope(_section(text, "测试范围"))

    if not focus and not scope:
        raise SystemExit(f"{os.path.basename(path)} 里没有「测试重点关注项」也没有「测试范围」，无法导入")

    conn = db.connect(autocommit=False)
    stats = {"file": path, "jira": jira, "added": 0, "updated": 0,
             "skipped": 0, "scopes_added": 0, "warnings": []}
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT id, title FROM qa_requirement WHERE jira_no=%s", (jira,))
            req = cur.fetchone()
            if not req:
                raise SystemExit(
                    f"需求 {jira} 还没登记。先跑一轮登记（qa_start / qa ingest）再导入用例，"
                    f"否则用例没有归属。")
            rid = req["id"]

            # 防重复：该需求已有用例、但 sd_ref 不是本工具的标准格式
            # （历史登记常把 SD 的多条测试项合并成一条，或写成自由文本；
            #   不分 source —— manual 用例同样可能覆盖同一个测试点）
            cur.execute("""
                SELECT COUNT(*) n FROM qa_test_case
                 WHERE requirement_id=%s
                   AND sd_ref IS NOT NULL
                   AND sd_ref NOT LIKE 'SD §测试重点关注项 #%%'""", (rid,))
            other = cur.fetchone()
            other = other["n"] if other else 0
            if other and not force:
                raise SystemExit(
                    f"{jira} 已有 {other} 条手工登记的用例，它们的 sd_ref 不是本工具格式"
                    f"（常见于把 SD 多条测试项合并成一条，或写自由文本）。\n"
                    f"继续导入可能与这些用例重复。先在看板核对，确认不冲突后加 --force 重跑。")

            next_no = _next_case_no(cur, rid)

            # ── 重点关注项 → 用例 ──
            for item in focus:
                sd_ref = f"SD §测试重点关注项 #{item['n']}"
                cat = guess_category(f"{item['title']} {item['expected']}")
                cur.execute(
                    "SELECT id, case_key FROM qa_test_case WHERE requirement_id=%s AND sd_ref=%s",
                    (rid, sd_ref))
                found = cur.fetchall()
                if len(found) > 1:
                    stats["skipped"] += 1
                    stats["warnings"].append(
                        f"{sd_ref}: 库里已有 {len(found)} 条同引用用例，跳过（历史数据歧义）")
                    continue
                if dry_run:
                    if found:
                        stats["updated"] += 1
                    else:
                        stats["added"] += 1
                    continue
                if found:
                    cur.execute("""
                        UPDATE qa_test_case
                           SET title=%s, expected=%s, category=%s, pattern_key=%s,
                               is_active=1, updated_at=NOW()
                         WHERE id=%s""",
                                (item["title"], item["expected"], cat, None, found[0]["id"]))
                    stats["updated"] += 1
                else:
                    cur.execute("""
                        INSERT INTO qa_test_case
                            (requirement_id, case_key, title, category, priority,
                             expected, source, sd_ref, tags, is_active)
                        VALUES (%s,%s,%s,%s,'P2',%s,%s,%s,JSON_ARRAY(),1)""",
                                (rid, f"C{next_no:02d}", item["title"], cat,
                                 item["expected"], source_label, sd_ref))
                    next_no += 1
                    stats["added"] += 1

            # ── 测试范围 → scope_items ──
            for s in scope:
                sd_ref = f"SD §测试范围 行{s['n']}"
                cur.execute(
                    "SELECT id FROM qa_scope_item WHERE requirement_id=%s AND doc_section=%s",
                    (rid, sd_ref))
                if cur.fetchone():
                    continue
                if dry_run:
                    stats["scopes_added"] += 1
                    continue
                cur.execute("""
                    INSERT INTO qa_scope_item
                        (requirement_id, item_type, item_code, item_name, in_scope, doc_section)
                    VALUES (%s,'feature',%s,%s,1,%s)""",
                            (rid, f"SD{s['n']:02d}", s["text"][:200], sd_ref))
                stats["scopes_added"] += 1

        if dry_run:
            conn.rollback()
        else:
            conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return stats
