"""用例模板：从 YAML 骨架生成一整套用例。

**人工触发的动作**：不进 qa_start / qa_finish 流程，agent 不会自己套模板。

模板放 qa-data/templates/*.yaml，人可读可改，改完即时生效（每次读文件）。
生成的 case_key 用 `TMPL-{short}-{item}`，同一模板在不同需求下天然对齐，
可直接做"这个检查点历史上挂过几次"的横向对比。
"""
import glob
import os
import re

from . import db

# 模板项的 pattern_key → 库里的 category（受 ck_case_cat 约束）
PATTERN_TO_CAT = {
    "consistency": "normal",
    "overwrite": "normal",
    "empty-fallback": "no_data",
    "boundary-length": "boundary",
    "regression": "regression",
    "idempotent": "concurrency",
    "cache": "cache",
    "push": "push",
    "validation": "validation",
}


def templates_dir():
    p = os.getenv("QA_TEMPLATES_DIR")
    if p:
        return p
    return os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "qa-data", "templates")


def list_templates():
    out = []
    for f in sorted(glob.glob(os.path.join(templates_dir(), "*.yaml"))):
        try:
            tpl = _load_file(f)
            out.append({
                "key": tpl["key"], "name": tpl.get("name", tpl["key"]),
                "description": tpl.get("description", ""),
                "variables": tpl.get("variables", []),
                "itemCnt": len(tpl.get("items", [])),
                "file": os.path.basename(f),
            })
        except Exception as e:
            out.append({"key": os.path.basename(f), "error": str(e)})
    return out


def _load_file(path):
    import yaml
    with open(path, encoding="utf-8") as fh:
        tpl = yaml.safe_load(fh)
    if not tpl.get("key") or not tpl.get("items"):
        raise ValueError(f"{path}: 模板必须含 key 和 items")
    tpl.setdefault("short", re.sub(r"[^A-Za-z0-9]", "", tpl["key"]).upper()[:12])
    return tpl


def load_template(key):
    path = os.path.join(templates_dir(), f"{key}.yaml")
    if os.path.exists(path):
        return _load_file(path)
    for f in glob.glob(os.path.join(templates_dir(), "*.yaml")):
        tpl = _load_file(f)
        if tpl["key"] == key:
            return tpl
    raise SystemExit(f"找不到模板 {key}（目录 {templates_dir()}）")


def check_vars(tpl, vars):
    """返回缺失的必填变量名。"""
    return [v["name"] for v in tpl.get("variables", [])
            if v.get("required") and not (vars or {}).get(v["name"])]


def render_items(tpl, vars):
    """把变量代入模板，返回待写入的用例列表。"""
    short = tpl["short"]
    out = []
    for it in tpl["items"]:
        try:
            title = str(it["title"]).format(**(vars or {}))
            expected = str(it["expected"]).format(**(vars or {}))
        except KeyError as e:
            raise SystemExit(f"模板项 {it.get('key')} 用到了未提供的变量 {e}")
        pat = it.get("pattern_key")
        out.append({
            "case_key": f"TMPL-{short}-{it['key']}",
            "title": title[:255],
            "expected": expected,
            "pattern_key": pat,
            "category": PATTERN_TO_CAT.get(pat, "normal"),
            "priority": it.get("priority", "P1"),
        })
    return out


def apply_template(jira, tpl_key, vars, overwrite=False, dry_run=False, applied_by=None):
    """套用模板。默认只新增，已存在则跳过（除非 overwrite=True）。"""
    tpl = load_template(tpl_key)
    missing = check_vars(tpl, vars)
    if missing:
        raise SystemExit("缺少必填变量：" + "、".join(missing))

    cases = render_items(tpl, vars)
    conn = db.connect(autocommit=False)
    stats = {"jira": jira, "template": tpl_key, "short": tpl["short"],
             "added": 0, "updated": 0, "skipped": 0, "preview": cases}
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT id FROM qa_requirement WHERE jira_no=%s", (jira,))
            row = cur.fetchone()
            if not row:
                raise SystemExit(f"需求 {jira} 还没登记，先登记再套模板")
            rid = row.get("id")

            for c in cases:
                cur.execute(
                    "SELECT id FROM qa_test_case WHERE requirement_id=%s AND case_key=%s",
                    (rid, c["case_key"]))
                found = cur.fetchone()
                if found:
                    if not overwrite:
                        stats["skipped"] += 1
                        continue
                    if dry_run:
                        stats["updated"] += 1
                        continue
                    cur.execute("""
                        UPDATE qa_test_case
                           SET title=%s, expected=%s, category=%s, priority=%s,
                               pattern_key=%s, template_key=%s, is_active=1, updated_at=NOW()
                         WHERE id=%s""",
                                (c["title"], c["expected"], c["category"], c["priority"],
                                 c["pattern_key"], tpl_key, found.get("id")))
                    stats["updated"] += 1
                else:
                    if dry_run:
                        stats["added"] += 1
                        continue
                    cur.execute("""
                        INSERT INTO qa_test_case
                            (requirement_id, case_key, title, category, priority,
                             expected, source, template_key, pattern_key, tags, is_active)
                        VALUES (%s,%s,%s,%s,%s,%s,'template',%s,%s,JSON_ARRAY(),1)""",
                                (rid, c["case_key"], c["title"], c["category"], c["priority"],
                                 c["expected"], tpl_key, c["pattern_key"]))
                    stats["added"] += 1

            if dry_run:
                conn.rollback()
            else:
                if stats["added"] or stats["updated"]:
                    import json
                    cur.execute("""
                        INSERT INTO qa_template_apply
                            (requirement_id, template_key, vars_json, case_cnt, skipped_cnt, applied_by)
                        VALUES (%s,%s,%s,%s,%s,%s)""",
                                (rid, tpl_key, json.dumps(vars or {}, ensure_ascii=False),
                                 stats["added"] + stats["updated"], stats["skipped"], applied_by))
                conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return stats
