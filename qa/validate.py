"""run.json 的枚举与校验规则（与 aip_qa 库里的 CHECK 约束一一对应，先在这里拦，避免脏数据打到库）。"""

RUN_TYPE = {"walkthrough", "apitest", "mixed"}
RUN_VERDICT = {"PASS", "FAIL", "BLOCKED", "MIXED", "NOT_RUN"}
CASE_VERDICT = {"PASS", "FAIL", "BLOCKED", "SKIP", "NOT_RUN"}
FAIL_OWNER = {"our_code", "our_input", "our_data", "env", "vendor", "unknown"}
FINDING_TYPE = {"defect", "non_blocking", "doc_outdated", "doc_conflict", "impl_decision", "question"}
FINDING_SEV = {"blocker", "major", "minor", "info"}
FINDING_STATUS = {"open", "fixed", "wontfix", "clarified", "accepted_asis", "closed"}
SCOPE_TYPE = {"api", "feature", "page", "job", "config", "mq"}
CASE_CAT = {"normal", "validation", "boundary", "no_data", "cache", "push", "concurrency", "regression"}
CASE_PRIO = {"P0", "P1", "P2"}
CASE_SOURCE = {"sd_test_item", "manual", "defect_regression", "matrix"}
NOTE_OWNER = {"requirement", "finding", "case_run"}
NOTE_CAT = {"discuss", "decision", "risk"}
REQ_STATUS = {"draft", "design_done", "reviewing", "fixing", "retesting",
              "accepted", "accepted_with_risk", "on_hold"}
FINAL_VERDICT = {"pass", "pass_with_risk", "fail", "on_hold"}


def _enum_ok(errors, where, value, allowed, required=True):
    if value is None or value == "":
        if required:
            errors.append(f"{where} 必填，不能为空")
        return
    if value not in allowed:
        errors.append(f"{where} 取值 {value!r} 非法，允许：{sorted(allowed)}")


def validate(doc):
    """返回错误列表（空列表＝通过）。"""
    e = []

    req = doc.get("requirement") or {}
    if not req.get("jira_no"):
        e.append("requirement.jira_no 必填")
    _enum_ok(e, "requirement.status", req.get("status"), REQ_STATUS, required=False)
    _enum_ok(e, "requirement.final_verdict", req.get("final_verdict"), FINAL_VERDICT, required=False)
    if req.get("related_jira") is not None and not isinstance(req["related_jira"], list):
        e.append("requirement.related_jira 必须是数组")

    # scope_items
    scopes = doc.get("scope_items") or []
    if not scopes:
        e.append("scope_items 不能为空（至少要登记验了什么）")
    scope_codes = set()
    for i, s in enumerate(scopes):
        w = f"scope_items[{i}]"
        _enum_ok(e, f"{w}.item_type", s.get("item_type"), SCOPE_TYPE)
        if not s.get("item_code"):
            e.append(f"{w}.item_code 必填")
        else:
            scope_codes.add(s["item_code"])
        inscope = s.get("in_scope", 1)
        if inscope not in (0, 1):
            e.append(f"{w}.in_scope 只能是 0/1")
        if inscope == 0 and not s.get("skip_reason"):
            e.append(f"{w}（{s.get('item_code')}）不测但没有 skip_reason —— 不测必须写原因")

    # run
    run = doc.get("run") or {}
    if not run.get("run_no"):
        e.append("run.run_no 必填")
    _enum_ok(e, "run.run_type", run.get("run_type", "mixed"), RUN_TYPE)
    if not isinstance(run.get("round_no"), int) or run["round_no"] < 1:
        e.append("run.round_no 必填且为正整数")
    _enum_ok(e, "run.verdict", run.get("verdict"), RUN_VERDICT, required=False)

    # findings
    seen_f = set()
    for i, f in enumerate(doc.get("findings") or []):
        w = f"findings[{i}]"
        if not f.get("finding_no"):
            e.append(f"{w}.finding_no 必填")
        elif f["finding_no"] in seen_f:
            e.append(f"{w}.finding_no {f['finding_no']} 重复")
        else:
            seen_f.add(f["finding_no"])
        _enum_ok(e, f"{w}.finding_type", f.get("finding_type"), FINDING_TYPE)
        _enum_ok(e, f"{w}.severity", f.get("severity"), FINDING_SEV, required=False)
        _enum_ok(e, f"{w}.status", f.get("status", "open"), FINDING_STATUS)
        if not f.get("title"):
            e.append(f"{w}.title 必填")

    # cases
    seen_c = set()
    for i, c in enumerate(doc.get("cases") or []):
        w = f"cases[{i}]"
        key = c.get("case_key")
        if not key:
            e.append(f"{w}.case_key 必填")
        elif key in seen_c:
            e.append(f"{w}.case_key {key} 重复")
        else:
            seen_c.add(key)
        if not (c.get("expected") or "").strip():
            e.append(f"{w}（{key}）.expected 必填 —— 预期必须独立于实现推导")
        _enum_ok(e, f"{w}.category", c.get("category"), CASE_CAT, required=False)
        _enum_ok(e, f"{w}.priority", c.get("priority"), CASE_PRIO, required=False)
        _enum_ok(e, f"{w}.source", c.get("source"), CASE_SOURCE, required=False)
        sc = c.get("scope_code")
        if sc and scopes and sc not in scope_codes:
            e.append(f"{w}（{key}）.scope_code={sc} 在 scope_items 里找不到")
        runs = c.get("runs") or []
        if not runs:
            e.append(f"{w}（{key}）没有 runs —— 至少要有一次执行结果")
        for j, r in enumerate(runs):
            rw = f"{w}.runs[{j}]"
            v = r.get("verdict")
            _enum_ok(e, f"{rw}.verdict", v, CASE_VERDICT)
            if v and v != "PASS":
                if not r.get("fail_reason"):
                    e.append(f"{rw}（{key}）非 PASS 必须给 fail_reason")
                if not r.get("fail_owner"):
                    e.append(f"{rw}（{key}）非 PASS 必须给 fail_owner")
                elif r["fail_owner"] not in FAIL_OWNER:
                    e.append(f"{rw}.fail_owner {r['fail_owner']!r} 非法，允许：{sorted(FAIL_OWNER)}")

    # datasets
    for i, d in enumerate(doc.get("datasets") or []):
        w = f"datasets[{i}]"
        if not d.get("table_name"):
            e.append(f"{w}.table_name 必填")
        if d.get("cleaned") not in (0, 1, None):
            e.append(f"{w}.cleaned 只能是 0/1")

    # notes
    for i, n in enumerate(doc.get("notes") or []):
        w = f"notes[{i}]"
        _enum_ok(e, f"{w}.owner_type", n.get("owner_type"), NOTE_OWNER)
        _enum_ok(e, f"{w}.category", n.get("category", "discuss"), NOTE_CAT)
        if not n.get("author"):
            e.append(f"{w}.author 必填")
        if not n.get("content"):
            e.append(f"{w}.content 必填")
        if n.get("owner_type") == "finding" and n.get("owner_ref") not in seen_f:
            e.append(f"{w}.owner_ref={n.get('owner_ref')!r} 在 findings 里找不到")

    return e
