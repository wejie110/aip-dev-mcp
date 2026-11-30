"""把一份 run.json 写进 aip_qa（单事务、幂等、强校验）。"""
import hashlib
import json
import os

from . import db
from .validate import validate


class IngestError(Exception):
    pass


def _j(v):
    """JSON 列：None → None，其它 → 紧凑 JSON 串。"""
    if v is None:
        return None
    return json.dumps(v, ensure_ascii=False)


def _sha(text):
    if not text:
        return None
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def load(path):
    if os.path.isdir(path):
        path = os.path.join(path, "run.json")
    if not os.path.exists(path):
        raise IngestError(f"找不到文件：{path}")
    with open(path, encoding="utf-8") as f:
        try:
            doc = json.load(f)
        except json.JSONDecodeError as ex:
            raise IngestError(f"run.json 不是合法 JSON（{path}）：{ex}")
    doc["_source"] = os.path.abspath(path)
    doc["_dir"] = os.path.dirname(os.path.abspath(path))
    return doc


def ingest(doc, dry_run=False):
    errors = validate(doc)
    if errors:
        raise IngestError("校验未通过，共 %d 项：\n  - %s" % (len(errors), "\n  - ".join(errors)))

    req = doc["requirement"]
    run = doc["run"]
    scopes = doc.get("scope_items") or []
    findings = doc.get("findings") or []
    cases = doc.get("cases") or []
    datasets = doc.get("datasets") or []
    notes = doc.get("notes") or []

    if dry_run:
        return {"dry_run": True, "error_count": 0, "counts": _planned_counts(doc)}

    conn = db.connect()
    try:
        conn.begin()
        cur = conn.cursor()

        # ---- 1. 需求（upsert by jira_no） ----
        cur.execute("""
            INSERT INTO qa_requirement
                (jira_no, related_jira, title, customer, category, version, requester,
                 owner, team, services, sd_doc_path, sd_doc_hash, accept_basis,
                 desc_md, design_md, desc_src, status, final_verdict, verdict_note, first_run_at)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
            ON DUPLICATE KEY UPDATE
                related_jira = VALUES(related_jira), title = VALUES(title),
                customer = VALUES(customer), category = VALUES(category), version = VALUES(version),
                requester = VALUES(requester), owner = VALUES(owner), team = VALUES(team),
                services = VALUES(services), sd_doc_path = VALUES(sd_doc_path),
                sd_doc_hash = VALUES(sd_doc_hash), accept_basis = VALUES(accept_basis),
                desc_md = VALUES(desc_md), design_md = VALUES(design_md), desc_src = VALUES(desc_src),
                -- 状态与最终结论：人工改过（status_source='human'）就不再被 ingest 覆盖
                status = IF(`status_source` = 'human', `status`, VALUES(status)),
                final_verdict = IF(`status_source` = 'human', `final_verdict`, VALUES(final_verdict)),
                verdict_note = VALUES(verdict_note)
        """, (
            req["jira_no"], _j(req.get("related_jira") or []), req["title"],
            req.get("customer"), req.get("category"), req.get("version"), req.get("requester"),
            req.get("owner"), _j(req.get("team") or []), _j(req.get("services") or []),
            req.get("sd_doc_path"), req.get("sd_doc_hash"), req.get("accept_basis"),
            req.get("desc_md"), req.get("design_md"), req.get("desc_src"),
            req.get("status") or "reviewing", req.get("final_verdict"), req.get("verdict_note"),
            run.get("started_at"),
        ))
        cur.execute("SELECT id FROM qa_requirement WHERE jira_no=%s", (req["jira_no"],))
        req_id = cur.fetchone()["id"]

        # ---- 2. 范围项（upsert by requirement_id+item_type+item_code） ----
        scope_ids = {}
        for s in scopes:
            cur.execute("""
                INSERT INTO qa_scope_item
                    (requirement_id, item_type, item_code, item_name, service, entry,
                     impl_class, db_tables, doc_section, in_scope, skip_reason)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                ON DUPLICATE KEY UPDATE
                    item_name = VALUES(item_name), service = VALUES(service), entry = VALUES(entry),
                    impl_class = VALUES(impl_class), db_tables = VALUES(db_tables),
                    doc_section = VALUES(doc_section), in_scope = VALUES(in_scope),
                    skip_reason = VALUES(skip_reason)
            """, (
                req_id, s["item_type"], s["item_code"], s.get("item_name"), s.get("service"),
                s.get("entry"), s.get("impl_class"), s.get("db_tables"), s.get("doc_section"),
                1 if s.get("in_scope", 1) else 0, s.get("skip_reason"),
            ))
            cur.execute("""SELECT id FROM qa_scope_item
                           WHERE requirement_id=%s AND item_type=%s AND item_code=%s""",
                        (req_id, s["item_type"], s["item_code"]))
            scope_ids[s["item_code"]] = cur.fetchone()["id"]

        # ---- 3. 轮次（upsert by run_no）；重跑先清掉本轮的明细，保证幂等 ----
        cur.execute("""
            INSERT INTO qa_run
                (run_no, requirement_id, run_type, round_no, title, env, code_version,
                 operator, reviewer, started_at, finished_at, verdict, summary_md,
                 report_path, data_dir, note)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
            ON DUPLICATE KEY UPDATE
                run_type = VALUES(run_type), round_no = VALUES(round_no), title = VALUES(title),
                env = VALUES(env), code_version = VALUES(code_version),
                operator = VALUES(operator), reviewer = VALUES(reviewer),
                started_at = VALUES(started_at), finished_at = VALUES(finished_at),
                verdict = VALUES(verdict), summary_md = VALUES(summary_md),
                report_path = VALUES(report_path), data_dir = VALUES(data_dir), note = VALUES(note)
        """, (
            run["run_no"], req_id, run.get("run_type", "mixed"), run["round_no"], run.get("title"),
            run.get("env"), run.get("code_version"), run.get("operator"), run.get("reviewer"),
            run.get("started_at"), run.get("finished_at"), run.get("verdict"),
            run.get("summary_md"), run.get("report_path"), doc["_dir"], run.get("note"),
        ))
        cur.execute("SELECT id FROM qa_run WHERE run_no=%s", (run["run_no"],))
        run_id = cur.fetchone()["id"]

        # 幂等：删本轮的执行结果与证据（finding 是跨轮资产，不删）
        cur.execute("""DELETE e FROM qa_evidence e
                       JOIN qa_case_run cr ON e.owner_type='case_run' AND e.owner_id=cr.id
                       WHERE cr.run_id=%s""", (run_id,))
        cur.execute("DELETE FROM qa_evidence WHERE run_id=%s", (run_id,))
        cur.execute("DELETE FROM qa_case_run WHERE run_id=%s", (run_id,))
        cur.execute("DELETE FROM qa_dataset WHERE run_id=%s", (run_id,))

        # ---- 4. 走查发现（upsert by requirement_id+finding_no；first_run_id 只在首次写入时落） ----
        finding_ids = {}
        for f in findings:
            status = f.get("status") or "open"
            resolved_run = run_id if status in ("fixed", "closed", "clarified") else None
            cur.execute("""
                INSERT INTO qa_review_finding
                    (requirement_id, finding_no, first_run_id, last_run_id, finding_type,
                     severity, title, location, basis, expectation, actual, impact, suggestion,
                     status, resolved_run_id)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                ON DUPLICATE KEY UPDATE
                    last_run_id = VALUES(last_run_id), finding_type = VALUES(finding_type),
                    severity = VALUES(severity), title = VALUES(title), location = VALUES(location),
                    basis = VALUES(basis), expectation = VALUES(expectation), actual = VALUES(actual),
                    impact = VALUES(impact), suggestion = VALUES(suggestion), status = VALUES(status),
                    resolved_run_id = COALESCE(VALUES(resolved_run_id), qa_review_finding.resolved_run_id)
            """, (
                req_id, f["finding_no"], run_id, run_id, f["finding_type"], f.get("severity"),
                f["title"], f.get("location"), f.get("basis"), f.get("expectation"),
                f.get("actual"), f.get("impact"), f.get("suggestion"), status, resolved_run,
            ))
            cur.execute("""SELECT id FROM qa_review_finding
                           WHERE requirement_id=%s AND finding_no=%s""",
                        (req_id, f["finding_no"]))
            fid = cur.fetchone()["id"]
            finding_ids[f["finding_no"]] = fid
            _insert_evidence(cur, req_id, run_id, "finding", fid, f.get("evidence") or [])

        # ---- 5. 用例（upsert by requirement_id+case_key） ----
        case_ids = {}
        for c in cases:
            cur.execute("""
                INSERT INTO qa_test_case
                    (requirement_id, scope_item_id, case_key, title, category, priority,
                     precondition, input_template, expected, source, sd_ref, tags, is_active)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,1)
                ON DUPLICATE KEY UPDATE
                    scope_item_id = VALUES(scope_item_id), title = VALUES(title),
                    category = VALUES(category), priority = VALUES(priority),
                    precondition = VALUES(precondition), input_template = VALUES(input_template),
                    expected = VALUES(expected), source = VALUES(source), sd_ref = VALUES(sd_ref),
                    tags = VALUES(tags), is_active = 1
            """, (
                req_id, scope_ids.get(c.get("scope_code")), c["case_key"], c.get("title"),
                c.get("category"), c.get("priority"), c.get("precondition"),
                _j(c.get("input_template")), c["expected"], c.get("source"), c.get("sd_ref"),
                _j(c.get("tags") or []),
            ))
            cur.execute("SELECT id FROM qa_test_case WHERE requirement_id=%s AND case_key=%s",
                        (req_id, c["case_key"]))
            case_ids[c["case_key"]] = cur.fetchone()["id"]

        # ---- 6. 执行结果 + 证据 ----
        for c in cases:
            cid = case_ids[c["case_key"]]
            for idx, r in enumerate(c.get("runs") or [], start=1):
                cur.execute("""
                    INSERT INTO qa_case_run
                        (run_id, case_id, case_key, scope_code, seq, verdict, input_json,
                         expected_snapshot, actual_json, assertion, fail_reason, fail_owner,
                         cost_ms, executed_at, executed_by)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                """, (
                    run_id, cid, c["case_key"], c.get("scope_code"), r.get("seq", idx),
                    r["verdict"], _j(r.get("input_json")), r.get("expected_snapshot") or c["expected"],
                    _j(r.get("actual_json")), r.get("assertion"), r.get("fail_reason"),
                    r.get("fail_owner"), r.get("cost_ms"), r.get("executed_at") or run.get("finished_at"),
                    r.get("executed_by") or run.get("operator"),
                ))
                cr_id = cur.lastrowid
                _insert_evidence(cur, req_id, run_id, "case_run", cr_id, r.get("evidence") or [])

        # ---- 7. 测试数据 ----
        for d in datasets:
            cur.execute("""
                INSERT INTO qa_dataset
                    (requirement_id, run_id, env_db, table_name, shard_no, data_key,
                     prefix, row_count, keyword, cleaned, cleaned_at)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
            """, (
                req_id, run_id, d.get("env_db"), d["table_name"], d.get("shard_no"),
                d.get("data_key"), d.get("prefix"), d.get("row_count"), d.get("keyword"),
                d.get("cleaned", 0), d.get("cleaned_at"),
            ))

        # ---- 8. 讨论（人去重后插入：同需求同人同内容只留一条） ----
        note_added = 0
        for n in notes:
            oid = req_id
            if n["owner_type"] == "finding":
                oid = finding_ids.get(n.get("owner_ref"))
            elif n["owner_type"] == "case_run":
                oid = case_ids.get(n.get("owner_ref"))
            if oid is None:
                continue
            cur.execute("""SELECT 1 FROM qa_note WHERE requirement_id=%s AND owner_type=%s
                           AND owner_id=%s AND author=%s AND content=%s LIMIT 1""",
                        (req_id, n["owner_type"], oid, n["author"], n["content"]))
            if cur.fetchone():
                continue
            cur.execute("""INSERT INTO qa_note
                           (requirement_id, owner_type, owner_id, author, category, content, created_at)
                           VALUES (%s,%s,%s,%s,%s,%s,%s)""",
                        (req_id, n["owner_type"], oid, n["author"], n.get("category", "discuss"),
                         n["content"], n.get("created_at")))
            note_added += 1

        # ---- 9. 计数与需求汇总（全部由数据算，不手填） ----
        cur.execute("""SELECT verdict, COUNT(*) n FROM qa_case_run WHERE run_id=%s GROUP BY verdict""",
                    (run_id,))
        cnt = {r["verdict"]: r["n"] for r in cur.fetchall()}
        total = sum(cnt.values())

        # 本轮总判定：阻塞不算失败，只按「有没有 FAIL / 有没有 PASS」定
        if cnt.get("FAIL"):
            derived = "FAIL"
        elif cnt.get("PASS"):
            derived = "PASS"
        elif cnt.get("BLOCKED"):
            derived = "BLOCKED"
        else:
            derived = "NOT_RUN"
        final_verdict = run.get("verdict") or derived

        cur.execute("""UPDATE qa_run SET cnt_pass=%s, cnt_fail=%s, cnt_blocked=%s,
                       cnt_skip=%s, cnt_not_run=%s, verdict=%s WHERE id=%s""",
                    (cnt.get("PASS", 0), cnt.get("FAIL", 0), cnt.get("BLOCKED", 0),
                     cnt.get("SKIP", 0), cnt.get("NOT_RUN", 0), final_verdict, run_id))

        cur.execute("""UPDATE qa_requirement r
                       SET r.first_run_at = COALESCE(r.first_run_at,
                             (SELECT MIN(u.started_at) FROM qa_run u WHERE u.requirement_id=r.id)),
                           r.last_run_at = (SELECT MAX(u.finished_at) FROM qa_run u
                                            WHERE u.requirement_id=r.id)
                       WHERE r.id=%s""", (req_id,))

        conn.commit()

        cur.execute("""SELECT COUNT(*) n FROM qa_case_run WHERE run_id=%s""", (run_id,))
        case_run_n = cur.fetchone()["n"]
        return {
            "jira_no": req["jira_no"], "run_no": run["run_no"], "round_no": run["round_no"],
            "requirement_id": req_id, "run_id": run_id, "verdict": final_verdict,
            "counts": {"PASS": cnt.get("PASS", 0), "FAIL": cnt.get("FAIL", 0),
                       "BLOCKED": cnt.get("BLOCKED", 0), "SKIP": cnt.get("SKIP", 0),
                       "NOT_RUN": cnt.get("NOT_RUN", 0), "合计": case_run_n},
            "scope_items": len(scopes), "findings": len(findings), "cases": len(cases),
            "case_runs": case_run_n, "datasets": len(datasets), "notes_added": note_added,
        }
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _insert_evidence(cur, req_id, run_id, owner_type, owner_id, items):
    for ev in items:
        content = ev.get("content")
        cur.execute("""
            INSERT INTO qa_evidence
                (requirement_id, run_id, owner_type, owner_id, kind, title,
                 content, file_path, sha256, captured_at)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
        """, (
            req_id, run_id, owner_type, owner_id, ev["kind"], ev.get("title"),
            content, ev.get("file"), _sha(content), ev.get("captured_at"),
        ))


def _planned_counts(doc):
    counts = {}
    for c in doc.get("cases") or []:
        for r in c.get("runs") or []:
            counts[r["verdict"]] = counts.get(r["verdict"], 0) + 1
    return counts
