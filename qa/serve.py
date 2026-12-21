"""看板服务：读 aip_qa 渲染页面 + 提供 JSON API。

启动：python -m qa serve [--port 8899] [--host 0.0.0.0]
"""
import json
import os
from typing import Optional

from . import db

STATUS_TEXT = {"draft": "草稿", "design_done": "设计完成", "reviewing": "走查中",
               "fixing": "待修复", "retesting": "待复测", "accepted": "已验收",
               "accepted_with_risk": "带风险验收", "on_hold": "挂起"}
SCOPE_TEXT = {"api": "接口", "feature": "功能", "page": "页面", "job": "定时任务",
              "config": "配置项", "mq": "消息"}
TYPE_TEXT = {"defect": "缺陷", "non_blocking": "非阻断", "doc_outdated": "文档待同步",
             "doc_conflict": "文档冲突", "impl_decision": "实现自定", "question": "疑问项"}
FIND_STATUS_TEXT = {"open": "待处理", "fixed": "已修复", "wontfix": "不改",
                    "clarified": "已澄清", "accepted_asis": "按现状", "closed": "已关闭"}
CAT_TEXT = {"discuss": "讨论", "decision": "决策", "risk": "风险"}

# 界面上"中文 + 英文"用的中文侧
CAT_CN = {"normal": "正常", "validation": "校验", "boundary": "边界", "no_data": "无数据",
          "cache": "缓存", "push": "推送", "concurrency": "并发", "regression": "回归"}
VERDICT_CN = {"PASS": "通过", "FAIL": "失败", "BLOCKED": "阻塞", "SKIP": "跳过", "NOT_RUN": "未执行"}
OWNER_CN = {"our_code": "我方代码", "our_input": "我方输入", "our_data": "我方造数",
            "env": "环境", "vendor": "对端", "unknown": "待定"}
SEV_CN = {"blocker": "阻断", "major": "严重", "minor": "一般", "info": "提示"}


def _bi(cn_map, key):
    """中文在前、英文在后：'正常 normal' / '待处理'。"""
    if not key:
        return "-"
    cn = cn_map.get(key)
    return f"{cn} {key}" if cn else key


def _loads(v):
    if isinstance(v, (list, dict)):
        return v
    if not v:
        return []
    try:
        return json.loads(v)
    except (TypeError, ValueError):
        return []


def _dt(v):
    return v.strftime("%Y-%m-%d %H:%M") if v else None


def _rows(cur, sql, p=None):
    cur.execute(sql, p or ())
    return cur.fetchall()


# ---------------------------------------------------------------- API

def api_requirements(q=None):
    conn = db.connect(autocommit=True)
    try:
        cur = conn.cursor()
        sql = "SELECT * FROM v_qa_requirement_board"
        p = []
        if q:
            sql += " WHERE jira_no LIKE %s OR title LIKE %s"
            p = [f"%{q}%", f"%{q}%"]
        sql += " ORDER BY last_run_at DESC, jira_no"
        out = []
        for r in _rows(cur, sql, p):
            out.append(dict(
                jira=r["jira_no"], title=r["title"], customer=r["customer"],
                category=r["category"], version=r["version"],
                status=r["status"], statusText=STATUS_TEXT.get(r["status"], r["status"]),
                finalVerdict=r["final_verdict"],
                rounds=r["run_cnt"] or 0, lastRound=r["last_round"],
                lastVerdict=r["last_verdict"], passRate=float(r["last_pass_rate"]) if r["last_pass_rate"] is not None else None,
                caseCnt=r["case_cnt"] or 0, openFindings=r["open_findings"] or 0,
                lastRunAt=_dt(r["last_run_at"]),
                groupId=r["group_id"], groupName=r["group_name"],
                statusSource=r["status_source"], statusUpdatedBy=r["status_updated_by"],
            ))
        # 负责人/参与人（列表页要显示）
        people = {}
        for r in _rows(cur, "SELECT jira_no, owner, team, services FROM qa_requirement"):
            people[r["jira_no"]] = (_loads(r["team"]), r["owner"], _loads(r["services"]))
        for o in out:
            t, owner, svc = people.get(o["jira"], ([], None, []))
            o["owner"] = owner
            o["team"] = t
            o["services"] = svc
        return out
    finally:
        conn.close()


def api_requirement(jira):
    conn = db.connect(autocommit=True)
    try:
        cur = conn.cursor()
        rs = _rows(cur, "SELECT * FROM qa_requirement WHERE jira_no=%s", (jira,))
        if not rs:
            return None
        r = rs[0]
        rid = r["id"]
        runs = _rows(cur, "SELECT * FROM qa_run WHERE requirement_id=%s ORDER BY round_no", (rid,))
        scopes = _rows(cur, "SELECT * FROM qa_scope_item WHERE requirement_id=%s ORDER BY in_scope DESC, id", (rid,))
        findings = _rows(cur, "SELECT * FROM qa_review_finding WHERE requirement_id=%s ORDER BY finding_no", (rid,))
        cases = _rows(cur, """SELECT c.*, s.item_code AS scope_code FROM qa_test_case c
                              LEFT JOIN qa_scope_item s ON s.id=c.scope_item_id
                              WHERE c.requirement_id=%s ORDER BY c.id""", (rid,))
        cruns = _rows(cur, """SELECT cr.*, u.round_no, u.run_no FROM qa_case_run cr
                              JOIN qa_run u ON u.id=cr.run_id
                              WHERE u.requirement_id=%s ORDER BY cr.case_key, cr.seq""", (rid,))
        evs = _rows(cur, "SELECT * FROM qa_evidence WHERE requirement_id=%s ORDER BY id", (rid,))
        notes = _rows(cur, "SELECT * FROM qa_note WHERE requirement_id=%s ORDER BY created_at", (rid,))
        datasets = _rows(cur, "SELECT * FROM qa_dataset WHERE requirement_id=%s ORDER BY id", (rid,))
    finally:
        conn.close()

    ev_by_id = {e["id"]: e for e in evs}
    # 证据标题经常很笼统（「两表轨迹」「网关返回」），要靠关联对象才分得清是哪条用例/发现的
    case_title = {c["case_key"]: c["title"] for c in cases}
    cr_by_id = {c["id"]: c for c in cruns}
    finding_by_id = {f["id"]: f for f in findings}

    d = dict(
        jira=r["jira_no"], related=_loads(r["related_jira"]), title=r["title"],
        customer=r["customer"], category=r["category"], version=r["version"],
        owner=r["owner"], team=_loads(r["team"]), services=_loads(r["services"]),
        status=r["status"], statusText=STATUS_TEXT.get(r["status"], r["status"]),
        finalVerdict=r["final_verdict"], verdictNote=r["verdict_note"],
        statusSource=r["status_source"], statusUpdatedBy=r["status_updated_by"],
        groupId=r["group_id"],
        sd=r["sd_doc_path"], desc=r["desc_md"], design=r["design_md"], descSrc=r["desc_src"],
        sdChanged=False,
        runs=[], scope=[], findings=[], cases=[], evidence=[], notes=[], datasets=[],
    )

    for u in runs:
        d["runs"].append(dict(
            runNo=u["run_no"], round=u["round_no"], type=u["run_type"], title=u["title"],
            env=u["env"], code=u["code_version"], operator=u["operator"], reviewer=u["reviewer"],
            started=_dt(u["started_at"]), finished=_dt(u["finished_at"]), verdict=u["verdict"],
            cnt={"pass": u["cnt_pass"], "fail": u["cnt_fail"], "blocked": u["cnt_blocked"],
                 "skip": u["cnt_skip"], "notRun": u["cnt_not_run"]},
            summary=u["summary_md"], note=u["note"], reportPath=u["report_path"],
        ))

    for s in scopes:
        d["scope"].append(dict(
            type=s["item_type"], code=s["item_code"], name=s["item_name"],
            service=s["service"], entry=s["entry"], implClass=s["impl_class"],
            tables=s["db_tables"], docSection=s["doc_section"],
            inScope=bool(s["in_scope"]), skip=s["skip_reason"],
        ))

    for f in findings:
        d["findings"].append(dict(
            id=f["id"], no=f["finding_no"],
            type=f["finding_type"], typeText=TYPE_TEXT.get(f["finding_type"], f["finding_type"]),
            sev=f["severity"], title=f["title"], loc=f["location"], basis=f["basis"],
            expect=f["expectation"], actual=f["actual"], impact=f["impact"], suggest=f["suggestion"],
            status=f["status"], statusText=FIND_STATUS_TEXT.get(f["status"], f["status"]),
        ))

    by_case = {}
    for cr in cruns:
        by_case.setdefault(cr["case_key"], []).append(cr)
    for c in cases:
        results = []
        for cr in by_case.get(c["case_key"], []):
            results.append(dict(
                run=cr["round_no"], seq=cr["seq"], verdict=cr["verdict"],
                cost=cr["cost_ms"], assertion=cr["assertion"], owner=cr["fail_owner"],
                reason=cr["fail_reason"], executedAt=_dt(cr["executed_at"]),
                input=cr["input_json"], actual=cr["actual_json"],
            ))
        results.sort(key=lambda x: (x["run"], x["seq"]))
        d["cases"].append(dict(
            key=c["case_key"], scope=c["scope_code"], title=c["title"],
            cat=c["category"], prio=c["priority"], expected=c["expected"],
            precondition=c["precondition"], source=c["source"], sdRef=c["sd_ref"],
            tags=_loads(c["tags"]), active=bool(c["is_active"]), results=results,
        ))

    for e in evs:
        label = None
        if e["owner_type"] == "case_run":
            cr = cr_by_id.get(e["owner_id"])
            if cr:
                t = case_title.get(cr.get("case_key"), "")
                label = f"{cr.get('case_key')} {t}".strip()
                if cr.get("run_no"):
                    label = f"{label} @R{cr.get('round_no')}"
        elif e["owner_type"] == "finding":
            f = finding_by_id.get(e["owner_id"])
            if f:
                label = f"{f.get('finding_no')} {f.get('title') or ''}".strip()
        d["evidence"].append(dict(
            id=e["id"], kind=e["kind"], title=e["title"], file=e["file_path"],
            content=e["content"], ownerType=e["owner_type"], ownerId=e["owner_id"],
            ownerLabel=label, capturedAt=_dt(e["captured_at"]),
        ))
    # 证据按 发现 → 用例执行 排序，便于阅读
    d["evidence"].sort(key=lambda x: (x["ownerType"] != "finding", x["ownerId"]))

    for n in notes:
        d["notes"].append(dict(author=n["author"], at=_dt(n["created_at"]),
                               cat=n["category"], catText=CAT_TEXT.get(n["category"], n["category"]),
                               text=n["content"], ownerType=n["owner_type"],
                               ownerId=n["owner_id"]))

    for s in datasets:
        d["datasets"].append(dict(db=s["env_db"], table=s["table_name"], shard=s["shard_no"],
                                  key=s["data_key"], prefix=s["prefix"], rows=s["row_count"],
                                  keyword=s["keyword"], cleaned=bool(s["cleaned"])))
    return d


def api_search(q):
    if not q or not q.strip():
        return {"requirements": [], "findings": [], "cases": []}
    like = f"%{q.strip().lower()}%"
    conn = db.connect(autocommit=True)
    try:
        cur = conn.cursor()
        rows = _rows(cur, """SELECT hit_type, ref_no, ref_id, title, ts
                             FROM v_qa_search WHERE search_text LIKE %s
                             ORDER BY FIELD(hit_type,'requirement','finding','case'), ts DESC
                             LIMIT 60""", (like,))
        if not rows:
            return {"requirements": [], "findings": [], "cases": []}

        # 批量补中文（不逐行查）
        r_ids = [r["ref_id"] for r in rows if r["hit_type"] == "requirement"]
        f_ids = [r["ref_id"] for r in rows if r["hit_type"] == "finding"]
        c_ids = [r["ref_id"] for r in rows if r["hit_type"] == "case"]
        rmap, fmap, cmap = {}, {}, {}
        if r_ids:
            for x in _rows(cur, f"""SELECT id, status, customer, version FROM qa_requirement
                                    WHERE id IN ({','.join(['%s'] * len(r_ids))})""", r_ids):
                rmap[x["id"]] = x
        if f_ids:
            for x in _rows(cur, f"""SELECT id, finding_type, severity, status FROM qa_review_finding
                                    WHERE id IN ({','.join(['%s'] * len(f_ids))})""", f_ids):
                fmap[x["id"]] = x
        if c_ids:
            for x in _rows(cur, f"""SELECT id, category, priority FROM qa_test_case
                                    WHERE id IN ({','.join(['%s'] * len(c_ids))})""", c_ids):
                cmap[x["id"]] = x
    finally:
        conn.close()

    out = {"requirements": [], "findings": [], "cases": []}
    for r in rows:
        if r["hit_type"] == "requirement":
            x = rmap.get(r["ref_id"], {})
            sub = " / ".join([
                f"{STATUS_TEXT.get(x.get('status'), x.get('status') or '-')}",
                x.get("customer") or "-", x.get("version") or "-",
            ])
            out["requirements"].append(dict(jira=r["ref_no"], ref=r["ref_no"], title=r["title"],
                                            subtitle=sub, ts=_dt(r["ts"])))
        elif r["hit_type"] == "finding":
            x = fmap.get(r["ref_id"], {})
            sub = " / ".join([_bi(TYPE_TEXT, x.get("finding_type")),
                              _bi(SEV_CN, x.get("severity")),
                              FIND_STATUS_TEXT.get(x.get("status"), x.get("status") or "-")])
            out["findings"].append(dict(jira=r["ref_no"].split(" ")[0], ref=r["ref_no"], title=r["title"],
                                        subtitle=sub, ts=_dt(r["ts"])))
        else:
            x = cmap.get(r["ref_id"], {})
            sub = " / ".join([_bi(CAT_CN, x.get("category")), x.get("priority") or "-"])
            out["cases"].append(dict(jira=r["ref_no"].split(" ")[0], ref=r["ref_no"], title=r["title"],
                                     subtitle=sub, ts=_dt(r["ts"])))
    return out


def api_library():
    conn = db.connect(autocommit=True)
    try:
        cur = conn.cursor()
        cats = _rows(cur, "SELECT * FROM v_qa_case_history ORDER BY run_cnt DESC")
        details = _rows(cur, """SELECT r.jira_no, cr.case_key, c.title, c.category, cr.verdict,
                                       cr.fail_owner, u.round_no
                                FROM qa_case_run cr
                                JOIN qa_run u ON u.id=cr.run_id
                                JOIN qa_requirement r ON r.id=u.requirement_id
                                LEFT JOIN qa_test_case c ON c.id=cr.case_id
                                ORDER BY r.jira_no, cr.case_key""")
    finally:
        conn.close()
    return dict(
        categories=[dict(category=c["category"], catText=CAT_CN.get(c["category"], ""),
                         reqCnt=c["req_cnt"], runCnt=c["run_cnt"],
                         passCnt=int(c["pass_cnt"] or 0), failCnt=int(c["fail_cnt"] or 0),
                         blockedCnt=int(c["blocked_cnt"] or 0),
                         passRate=float(c["pass_rate"]) if c["pass_rate"] is not None else 0,
                         lastAt=_dt(c["last_executed_at"])) for c in cats],
        details=[dict(jira=d["jira_no"], key=d["case_key"], title=d["title"],
                      cat=d["category"], catText=CAT_CN.get(d["category"], ""),
                      verdict=d["verdict"], verdictText=VERDICT_CN.get(d["verdict"], ""),
                      owner=d["fail_owner"], ownerText=OWNER_CN.get(d["fail_owner"], ""),
                      round=d["round_no"]) for d in details],
    )


NOTE_MAX = 2000


def add_note(payload):
    """人从看板写一条讨论/决策。只允许写 qa_note，没有通用写接口。"""
    jira = (payload.get("jira") or "").strip()
    author = (payload.get("author") or "").strip()
    content = (payload.get("content") or "").strip()
    owner_type = payload.get("ownerType") or "requirement"
    owner_ref = (payload.get("ownerRef") or "").strip() or None
    category = payload.get("category") or "discuss"

    if not jira:
        raise ValueError("缺少需求号")
    if not author:
        raise ValueError("请先填名字（右上角设置）")
    if len(author) > 64:
        raise ValueError("名字太长（≤64 字）")
    if not content:
        raise ValueError("内容不能为空")
    if len(content) > NOTE_MAX:
        raise ValueError(f"内容超过 {NOTE_MAX} 字，请精简")
    if owner_type not in ("requirement", "finding", "case_run"):
        raise ValueError("挂载类型非法")
    if category not in CAT_TEXT:
        raise ValueError("分类只能是 discuss / decision / risk")

    conn = db.connect(autocommit=True)
    try:
        cur = conn.cursor()
        cur.execute("SELECT id FROM qa_requirement WHERE jira_no=%s", (jira,))
        row = cur.fetchone()
        if not row:
            raise ValueError(f"需求 {jira} 不在库里")
        rid = row["id"]

        oid = rid
        if owner_type == "finding":
            if not owner_ref:
                raise ValueError("请选择要关联的走查发现")
            cur.execute("""SELECT id FROM qa_review_finding
                           WHERE requirement_id=%s AND finding_no=%s""", (rid, owner_ref))
            row = cur.fetchone()
            if not row:
                raise ValueError(f"走查发现 {owner_ref} 不存在")
            oid = row["id"]
        elif owner_type == "case_run":
            if not owner_ref:
                raise ValueError("请选择要关联的用例")
            cur.execute("""SELECT id FROM qa_test_case
                           WHERE requirement_id=%s AND case_key=%s""", (rid, owner_ref))
            row = cur.fetchone()
            if not row:
                raise ValueError(f"用例 {owner_ref} 不存在")
            oid = row["id"]

        # 同人同内容不重复写（防手抖双击）
        cur.execute("""SELECT id FROM qa_note WHERE requirement_id=%s AND owner_type=%s
                       AND owner_id=%s AND author=%s AND content=%s LIMIT 1""",
                    (rid, owner_type, oid, author, content))
        if cur.fetchone():
            return {"duplicated": True}

        cur.execute("""INSERT INTO qa_note
                       (requirement_id, owner_type, owner_id, author, category, content)
                       VALUES (%s,%s,%s,%s,%s,%s)""",
                    (rid, owner_type, oid, author, category, content))
        nid = cur.lastrowid
        cur.execute("SELECT created_at FROM qa_note WHERE id=%s", (nid,))
        at = cur.fetchone()["created_at"]
        return dict(id=nid, author=author, at=_dt(at), cat=category,
                    catText=CAT_TEXT.get(category, category), text=content,
                    ownerType=owner_type, ownerRef=owner_ref)
    finally:
        conn.close()


REQ_STATUS = ["draft", "design_done", "reviewing", "fixing", "retesting",
              "accepted", "accepted_with_risk", "on_hold"]
FINAL_VERDICTS = ["pass", "pass_with_risk", "fail", "on_hold"]


def api_groups():
    """分组列表（含每组需求数）+ 未分组计数。"""
    conn = db.connect(autocommit=True)
    try:
        cur = conn.cursor()
        groups = _rows(cur, """
            SELECT g.id, g.group_name, g.sort_no, g.created_by,
                   (SELECT COUNT(*) FROM qa_requirement r WHERE r.group_id = g.id) AS cnt
            FROM qa_group g ORDER BY g.sort_no, g.id""")
        ungrouped = _rows(cur, "SELECT COUNT(*) n FROM qa_requirement WHERE group_id IS NULL")[0]["n"]
    finally:
        conn.close()
    return dict(
        groups=[dict(id=g["id"], name=g["group_name"], sortNo=g["sort_no"],
                     createdBy=g["created_by"], count=g["cnt"]) for g in groups],
        ungrouped=ungrouped,
    )


def add_group(payload):
    name = (payload.get("name") or "").strip()
    author = (payload.get("author") or "").strip() or None
    if not name:
        raise ValueError("分组名不能为空")
    if len(name) > 64:
        raise ValueError("分组名太长（≤64 字）")
    conn = db.connect(autocommit=True)
    try:
        cur = conn.cursor()
        cur.execute("SELECT id FROM qa_group WHERE group_name=%s", (name,))
        if cur.fetchone():
            raise ValueError(f"分组「{name}」已存在")
        cur.execute("INSERT INTO qa_group(group_name, created_by) VALUES(%s,%s)", (name, author))
        return dict(id=cur.lastrowid, name=name, count=0)
    finally:
        conn.close()


def del_group(gid):
    conn = db.connect(autocommit=True)
    try:
        cur = conn.cursor()
        cur.execute("SELECT group_name FROM qa_group WHERE id=%s", (gid,))
        row = cur.fetchone()
        if not row:
            raise ValueError("分组不存在")
        cur.execute("UPDATE qa_requirement SET group_id=NULL WHERE group_id=%s", (gid,))
        cur.execute("DELETE FROM qa_group WHERE id=%s", (gid,))
        return dict(deleted=row["group_name"], moved_to_ungrouped=True)
    finally:
        conn.close()


def set_group(jira, gid):
    conn = db.connect(autocommit=True)
    try:
        cur = conn.cursor()
        cur.execute("SELECT id FROM qa_requirement WHERE jira_no=%s", (jira,))
        if not cur.fetchone():
            raise ValueError(f"需求 {jira} 不在库里")
        if gid:
            cur.execute("SELECT group_name FROM qa_group WHERE id=%s", (gid,))
            row = cur.fetchone()
            if not row:
                raise ValueError("分组不存在")
            name = row["group_name"]
        else:
            name = None
        cur.execute("UPDATE qa_requirement SET group_id=%s WHERE jira_no=%s", (gid, jira))
        return dict(jira=jira, groupId=gid, groupName=name)
    finally:
        conn.close()


def set_status(payload):
    """人工改需求状态。改过后 status_source='human'，ingest 不再覆盖。"""
    jira = (payload.get("jira") or "").strip()
    status = (payload.get("status") or "").strip()
    author = (payload.get("author") or "").strip()
    fv = payload.get("finalVerdict")
    if not jira:
        raise ValueError("缺少需求号")
    if status not in REQ_STATUS:
        raise ValueError(f"状态取值非法，允许：{', '.join(REQ_STATUS)}")
    if fv is not None and fv != "" and fv not in FINAL_VERDICTS:
        raise ValueError(f"最终结论取值非法，允许：{', '.join(FINAL_VERDICTS)}")
    if not author:
        raise ValueError("请先填名字（右上角），改状态要留名")
    conn = db.connect(autocommit=True)
    try:
        cur = conn.cursor()
        cur.execute("""UPDATE qa_requirement
                       SET status=%s, status_source='human', status_updated_by=%s,
                           status_updated_at=NOW(), updated_by=%s,
                           final_verdict=COALESCE(%s, final_verdict)
                       WHERE jira_no=%s""",
                    (status, author, author, (fv or None), jira))
        if cur.rowcount == 0:
            raise ValueError(f"需求 {jira} 不在库里")
        return dict(jira=jira, status=status, statusText=STATUS_TEXT.get(status, status),
                    finalVerdict=fv or None, by=author)
    finally:
        conn.close()


MEMBER_ROLES = {"dev": "开发", "qa": "测试", "pm": "产品", "lead": "主管", "ops": "运维"}


def api_members():
    """已登记过的成员（登录页一键选）。"""
    conn = db.connect(autocommit=True)
    try:
        cur = conn.cursor()
        rows = _rows(cur, """SELECT member_code, member_name, role FROM qa_member
                             WHERE is_active=1
                             ORDER BY (SELECT COUNT(*) FROM qa_note n WHERE n.author=member_name) DESC,
                                      member_name""")
    finally:
        conn.close()
    return [dict(code=r["member_code"], name=r["member_name"],
                 role=r["role"], roleText=MEMBER_ROLES.get(r["role"], r["role"])) for r in rows]


def login(payload):
    """身份登记（不做密码校验）：名字进 qa_member，已存在则更新角色。"""
    name = (payload.get("name") or "").strip()
    role = (payload.get("role") or "").strip() or None
    if not name:
        raise ValueError("请填名字")
    if len(name) > 20:
        raise ValueError("名字太长（≤20 字）")
    if role and role not in MEMBER_ROLES:
        raise ValueError(f"角色非法，允许：{', '.join(MEMBER_ROLES)}")
    conn = db.connect(autocommit=True)
    try:
        cur = conn.cursor()
        cur.execute("SELECT id, role FROM qa_member WHERE member_code=%s", (name,))
        row = cur.fetchone()
        is_new = row is None
        if is_new:
            cur.execute("""INSERT INTO qa_member(member_code, member_name, role, is_active)
                           VALUES(%s,%s,%s,1)""", (name, name, role))
        elif role and role != row["role"]:
            cur.execute("UPDATE qa_member SET role=%s WHERE member_code=%s", (role, name))
        return dict(name=name, role=role or (row["role"] if row else None), isNew=is_new,
                    roleText=MEMBER_ROLES.get(role or (row["role"] if row else None), None))
    finally:
        conn.close()


def api_open_findings():
    """会话里最常问的：还有哪些没关闭。"""
    conn = db.connect(autocommit=True)
    try:
        cur = conn.cursor()
        rows = _rows(cur, """SELECT r.jira_no, f.finding_no, f.finding_type, f.severity,
                                    f.title, f.status
                             FROM qa_review_finding f JOIN qa_requirement r ON r.id=f.requirement_id
                             WHERE f.status='open' ORDER BY r.jira_no, f.finding_no""")
    finally:
        conn.close()
    return [dict(jira=x["jira_no"], no=x["finding_no"], type=x["finding_type"],
                 sev=x["severity"], title=x["title"]) for x in rows]


# ---------------------------------------------------------------- 启动

def serve(host="0.0.0.0", port=8899):
    from fastapi import FastAPI
    from fastapi.responses import FileResponse, JSONResponse
    import uvicorn

    app = FastAPI(title="HIAIP 走查与测试登记平台", docs_url="/api/docs")
    web_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")

    from pydantic import BaseModel

    class NoteIn(BaseModel):
        jira: str
        author: str
        content: str
        category: str = "discuss"
        ownerType: str = "requirement"
        ownerRef: Optional[str] = None

    @app.post("/api/note")
    def _add_note(n: NoteIn):
        try:
            return add_note(n.model_dump())
        except ValueError as ex:
            return JSONResponse({"error": str(ex)}, status_code=400)

    class GroupIn(BaseModel):
        name: str
        author: Optional[str] = None

    class MoveIn(BaseModel):
        groupId: Optional[int] = None

    class StatusIn(BaseModel):
        status: str
        finalVerdict: Optional[str] = None
        author: str

    @app.get("/api/members")
    def _members():
        return api_members()

    class LoginIn(BaseModel):
        name: str
        role: Optional[str] = None

    @app.post("/api/login")
    def _login(l: LoginIn):
        try:
            return login(l.model_dump())
        except ValueError as ex:
            return JSONResponse({"error": str(ex)}, status_code=400)

    @app.get("/api/groups")
    def _groups():
        return api_groups()

    @app.post("/api/group")
    def _add_group(g: GroupIn):
        try:
            return add_group(g.model_dump())
        except ValueError as ex:
            return JSONResponse({"error": str(ex)}, status_code=400)

    @app.delete("/api/group/{gid}")
    def _del_group(gid: int):
        try:
            return del_group(gid)
        except ValueError as ex:
            return JSONResponse({"error": str(ex)}, status_code=400)

    @app.post("/api/requirement/{jira}/group")
    def _set_group(jira: str, m: MoveIn):
        try:
            return set_group(jira, m.groupId)
        except ValueError as ex:
            return JSONResponse({"error": str(ex)}, status_code=400)

    @app.post("/api/requirement/{jira}/status")
    def _set_status(jira: str, s: StatusIn):
        try:
            d = s.model_dump()
            d["jira"] = jira
            return set_status(d)
        except ValueError as ex:
            return JSONResponse({"error": str(ex)}, status_code=400)

    @app.get("/api/requirements")
    def _reqs(q: Optional[str] = None):
        return api_requirements(q)

    @app.get("/api/requirement/{jira}")
    def _detail(jira: str):
        d = api_requirement(jira)
        if d is None:
            return JSONResponse({"error": f"没有需求 {jira}"}, status_code=404)
        return d

    @app.get("/api/search")
    def _search(q: Optional[str] = None):
        return api_search(q)

    @app.get("/api/library")
    def _lib():
        return api_library()

    @app.get("/api/open-findings")
    def _open():
        return api_open_findings()

    @app.get("/api/guide")
    def _guide():
        """组员接入说明：直接读 doc/qa/组员接入.md，组员打开看板就能看，不用找他要文件。"""
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        for rel in (("doc", "qa", "组员接入.md"), ("组员接入.md",)):
            path = os.path.join(root, *rel)
            if os.path.exists(path):
                with open(path, encoding="utf-8") as f:
                    text = f.read()
                # 页面标题已经是 h1，去掉 md 自身的第一个一级标题，避免两个大标题叠着
                if text.startswith("# "):
                    text = text.split("\n", 1)[1].lstrip("\n")
                return {"title": "组员接入说明", "markdown": text}
        return JSONResponse({"error": "找不到 组员接入.md（应在 doc/qa/ 下）"}, status_code=404)

    # ── P2：用例模板与导出（人工触发，不参与登记流程）──────────────────

    class TplIn(BaseModel):
        jira: str
        template: str
        vars: dict = {}
        overwrite: bool = False
        author: Optional[str] = None

    @app.get("/api/templates")
    def _templates():
        from . import template as tp
        items = tp.list_templates()
        return {"count": len(items), "items": items}

    @app.post("/api/template/preview")
    def _tpl_preview(t: TplIn):
        from . import template as tp
        try:
            st = tp.apply_template(t.jira, t.template, t.vars, dry_run=True)
        except SystemExit as ex:
            return JSONResponse({"error": str(ex)}, status_code=400)
        return {"added": st["added"], "skipped": st["skipped"], "items": st["preview"]}

    @app.post("/api/template/apply")
    def _tpl_apply(t: TplIn):
        from . import template as tp
        if not (t.author or "").strip():
            return JSONResponse({"error": "请先在右上角登记身份"}, status_code=400)
        try:
            st = tp.apply_template(t.jira, t.template, t.vars, overwrite=t.overwrite,
                                   applied_by=t.author.strip())
        except SystemExit as ex:
            return JSONResponse({"error": str(ex)}, status_code=400)
        return {"added": st["added"], "updated": st["updated"], "skipped": st["skipped"]}

    @app.post("/api/export-cases/{jira}")
    def _export_cases(jira: str):
        from . import export as ex
        try:
            st = ex.export_cases(jira)
        except SystemExit as e:
            return JSONResponse({"error": str(e)}, status_code=400)
        return {k: st[k] for k in ("jira", "dir", "added", "updated", "unchanged", "deactivated")}

    @app.get("/api/replay/{jira}")
    def _replay(jira: str):
        from . import replay as rp
        try:
            res = rp.build(jira)
        except SystemExit as e:
            return JSONResponse({"error": str(e)}, status_code=400)
        return res

    @app.get("/api/evidence/{eid}")
    def _evidence(eid: int):
        """读一条证据的正文：有内联 content 直接返回，有 file_path 就去 qa-data 里读文件。"""
        conn = db.connect(autocommit=True)
        try:
            with conn.cursor() as cur:
                cur.execute("""
                    SELECT e.id, e.kind, e.title, e.content, e.file_path,
                           r.jira_no, u.run_no
                      FROM qa_evidence e
                      JOIN qa_requirement r ON r.id = e.requirement_id
                      LEFT JOIN qa_run u ON u.id = e.run_id
                     WHERE e.id = %s""", (eid,))
                row = cur.fetchone()
        finally:
            conn.close()
        if not row:
            return JSONResponse({"error": "证据不存在"}, status_code=404)

        base = {"id": eid, "kind": row["kind"], "title": row["title"]}
        if row["content"]:
            return {**base, "source": "inline", "size": len(row["content"]),
                    "content": row["content"], "truncated": False}

        fp = (row["file_path"] or "").strip()
        if not fp:
            return JSONResponse({"error": "这条证据既没有内联内容也没有文件路径"}, status_code=404)
        if not row["run_no"]:
            return JSONResponse({"error": f"证据没挂轮次，无法定位文件：{fp}"}, status_code=404)

        qa_root = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "qa-data")
        cand = os.path.realpath(os.path.join(qa_root, row["jira_no"], row["run_no"], fp))
        # 防路径穿越：解析后必须仍在 qa-data 下
        if not cand.startswith(os.path.realpath(qa_root) + os.sep):
            return JSONResponse({"error": "非法路径"}, status_code=400)
        if not os.path.isfile(cand):
            return JSONResponse({"error": f"文件不存在：{fp}"}, status_code=404)

        size = os.path.getsize(cand)
        LIMIT = 200_000
        try:
            with open(cand, encoding="utf-8", errors="replace") as f:
                text = f.read(LIMIT)
        except Exception as e:
            return JSONResponse({"error": f"读取失败：{e}"}, status_code=500)
        return {**base, "source": "file", "path": fp, "size": size,
                "truncated": size > LIMIT, "content": text}

    @app.get("/")
    def _index():
        return FileResponse(os.path.join(web_dir, "index.html"))

    print(f"看板已启动： http://localhost:{port}   （库 {db.describe()}）")
    uvicorn.run(app, host=host, port=port, log_level="warning")
