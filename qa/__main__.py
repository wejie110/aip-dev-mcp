"""命令行入口：python -m qa {ingest,check,stats}"""
import argparse
import sys

from . import db
from . import ingest as ing
from . import validate as vd


def _print_receipt(res):
    c = res["counts"]
    print(f"\n✔ 已入库  {res['jira_no']} / {res['run_no']}（第 {res['round_no']} 轮）  判定 {res['verdict']}")
    print(f"  需求 id={res['requirement_id']}  轮次 id={res['run_id']}")
    print(f"  范围项 {res['scope_items']}｜走查发现 {res['findings']}｜用例 {res['cases']}｜执行 {res['case_runs']}｜"
          f"数据登记 {res['datasets']}｜新增讨论 {res['notes_added']}")
    print(f"  判定分布  PASS {c['PASS']} / FAIL {c['FAIL']} / BLOCKED {c['BLOCKED']} / "
          f"SKIP {c['SKIP']} / NOT_RUN {c['NOT_RUN']}  （合计 {c['合计']}）")
    print(f"\n  库：{db.describe()}")


def cmd_ingest(args):
    doc = ing.load(args.path)
    if args.dry_run:
        errs = vd.validate(doc)
        if errs:
            print(f"✘ 校验未通过，共 {len(errs)} 项：")
            for e in errs:
                print(f"  - {e}")
            return 2
        planned = ing._planned_counts(doc)
        print(f"✔ 校验通过（dry-run，未入库）")
        print(f"  {doc['requirement']['jira_no']} / {doc['run']['run_no']}")
        print(f"  计划写入：范围项 {len(doc.get('scope_items') or [])}、发现 {len(doc.get('findings') or [])}、"
              f"用例 {len(doc.get('cases') or [])}、执行 {sum(planned.values())}、"
              f"数据 {len(doc.get('datasets') or [])}、讨论 {len(doc.get('notes') or [])}")
        return 0
    try:
        res = ing.ingest(doc)
    except ing.IngestError as ex:
        print(f"✘ {ex}")
        return 2
    _print_receipt(res)
    return 0


def cmd_check(args):
    doc = ing.load(args.path)
    errs = vd.validate(doc)
    if not errs:
        print(f"✔ 校验通过：{args.path}")
        return 0
    print(f"✘ 校验未通过，共 {len(errs)} 项：")
    for e in errs:
        print(f"  - {e}")
    return 2


def cmd_stats(args):
    conn = db.connect(autocommit=True)
    try:
        cur = conn.cursor()
        sql = """SELECT jira_no, title, customer, version, status, final_verdict,
                        run_cnt, last_round, last_verdict, last_cnt_pass, last_cnt_fail,
                        last_cnt_blocked, case_cnt, open_findings, last_pass_rate
                 FROM v_qa_requirement_board"""
        params = []
        if args.jira:
            sql += " WHERE jira_no LIKE %s"
            params.append(f"%{args.jira}%")
        sql += " ORDER BY last_run_at DESC, jira_no"
        cur.execute(sql, params)
        rows = cur.fetchall()
        if not rows:
            print("库里还没有登记数据。")
            return 0
        print(f"{'需求':<14}{'轮次':>4}{'最近判定':>10}{'通过率':>9}{'用例':>6}{'未关闭':>7}  {'状态':<20}标题")
        print("-" * 118)
        for r in rows:
            rate = f"{r['last_pass_rate']}%" if r["last_pass_rate"] is not None else "-"
            print(f"{r['jira_no']:<14}{r['last_round'] or 0:>4}{str(r['last_verdict'] or '-'):>10}"
                  f"{rate:>9}{r['case_cnt']:>6}{r['open_findings']:>7}  {r['status']:<20}{r['title']}")
        print(f"\n共 {len(rows)} 个需求　库：{db.describe()}")
        return 0
    finally:
        conn.close()


def cmd_render(args):
    from . import render as rd
    path, lines = rd.write_report(args.jira, args.round, args.out)
    print(f"✔ 报告已生成：{path}（{lines} 行）")
    return 0


def cmd_import_sd(args):
    import os
    from . import import_sd as isd
    try:
        st = isd.import_sd(args.jira, path=args.file, dry_run=args.dry_run, force=args.force)
    except SystemExit as e:
        print(f"✘ {e}")
        return 2
    tag = "（dry-run，未写库）" if args.dry_run else ""
    print(f"\n✔ {st['jira']}  ←  {os.path.basename(st['file'])}{tag}")
    print(f"  用例：新增 {st['added']}｜更新 {st['updated']}｜跳过 {st['skipped']}")
    print(f"  范围项：新增 {st['scopes_added']}")
    for w in st["warnings"]:
        print(f"  ! {w}")
    return 0


def cmd_template(args):
    from . import template as tp
    if args.action == "list":
        rows = tp.list_templates()
        if not rows:
            print(f"模板目录里没有 yaml：{tp.templates_dir()}")
            return 0
        for t in rows:
            if t.get("error"):
                print(f"  ✘ {t['key']}: {t['error']}")
                continue
            vs = "、".join(f"{v['name']}<{v.get('label', '')}>" for v in t["variables"])
            print(f"\n  {t['key']}  ({t['name']})")
            print(f"    {t['description']}")
            print(f"    变量：{vs}")
            print(f"    用例：{t['itemCnt']} 条")
        return 0

    # apply
    vars = {}
    for kv in (args.var or []):
        if "=" not in kv:
            print(f"✘ --var 要写成 k=v，收到：{kv}")
            return 2
        k, v = kv.split("=", 1)
        vars[k.strip()] = v.strip()
    try:
        st = tp.apply_template(args.jira, args.template, vars,
                               overwrite=args.overwrite, dry_run=args.dry_run, applied_by=args.by)
    except SystemExit as e:
        print(f"✘ {e}")
        return 2
    tag = "（dry-run，未写库）" if args.dry_run else ""
    print(f"\n✔ {st['jira']}  ←  模板 {st['template']}（前缀 TMPL-{st['short']}）{tag}")
    print(f"  新增 {st['added']}｜覆盖 {st['updated']}｜跳过（已存在）{st['skipped']}")
    if args.dry_run or args.show:
        print("\n  将生成的用例：")
        for c in st["preview"]:
            print(f"    {c['case_key']:34} [{c['category']}/{c['priority']}] {c['title']}")
    return 0


def cmd_export(args):
    from . import export as ex
    try:
        st = ex.export_cases(args.jira, root=args.root, dry_run=args.dry_run)
    except SystemExit as e:
        print(f"✘ {e}")
        return 2
    tag = "（dry-run，未写盘）" if args.dry_run else ""
    print(f"\n✔ {st['jira']}  →  {st['dir']}{tag}")
    print(f"  新增 {st['added']}｜更新 {st['updated']}｜未变（跳过）{st['unchanged']}｜标记失效 {st['deactivated']}")
    if st["files"]:
        print("  写入的文件：" + "、".join(st["files"][:8]) + ("…" if len(st["files"]) > 8 else ""))
    return 0


def cmd_replay(args):
    from . import replay as rp
    try:
        res = rp.write(args.jira, args.round) if args.write else rp.build(args.jira, args.round)
    except SystemExit as e:
        print(f"✘ {e}")
        return 2
    if args.json:
        import json
        print(json.dumps({k: v for k, v in res.items() if k != "markdown"},
                         ensure_ascii=False, indent=2))
        return 0
    print(res["markdown"])
    if args.write:
        print(f"\n✔ 已写入 {res['path']}")
    return 0


def cmd_serve(args):
    from . import serve as sv
    sv.serve(args.host, args.port)
    return 0


def cmd_mcp(args):
    from . import mcp_server
    mcp_server.run(args.host, args.port, args.transport)
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(prog="qa", description="HIAIP 走查与测试登记平台 · 采集侧")
    sub = p.add_subparsers(dest="cmd", required=True)

    pi = sub.add_parser("ingest", help="把 run.json 写进库（幂等）")
    pi.add_argument("path", help="run.json 路径，或包含 run.json 的 run 目录")
    pi.add_argument("--dry-run", action="store_true", help="只校验不写库")
    pi.set_defaults(func=cmd_ingest)

    pc = sub.add_parser("check", help="只校验 run.json")
    pc.add_argument("path")
    pc.set_defaults(func=cmd_check)

    ps = sub.add_parser("stats", help="查看库内登记情况")
    ps.add_argument("jira", nargs="?", help="按 JIRA 号过滤（模糊）")
    ps.set_defaults(func=cmd_stats)

    pr = sub.add_parser("render", help="从库生成 md 报告")
    pr.add_argument("jira", help="JIRA 号")
    pr.add_argument("--round", type=int, default=None, help="第几轮，默认最近一轮")
    pr.add_argument("--out", default=None, help="输出目录，默认写到 qa-data/{JIRA}/{run_no}/")
    pr.set_defaults(func=cmd_render)

    pv = sub.add_parser("serve", help="启动看板（读库）")
    pv.add_argument("--host", default="0.0.0.0", help="绑定地址，默认 0.0.0.0（内网可访问）")
    pv.add_argument("--port", type=int, default=8899)
    pv.set_defaults(func=cmd_serve)

    pm = sub.add_parser("mcp", help="启动 MCP 服务（给组员的 agent 接入，默认 8900）")
    pm.add_argument("--host", default="0.0.0.0")
    pm.add_argument("--port", type=int, default=8900)
    pm.add_argument("--transport", default="streamable-http",
                    choices=["streamable-http", "stdio"],
                    help="传输方式：streamable-http（默认，给组员连 URL）/ stdio（本机 Hermes 拉起子进程）")
    pm.set_defaults(func=cmd_mcp)

    pisd = sub.add_parser("import-sd", help="从 SD 文档导入用例与测试范围（人工触发）")
    pisd.add_argument("jira", help="JIRA 号，如 HIAIP-8287")
    pisd.add_argument("--file", default=None, help="SD 文件路径；不给则按 JIRA 号自动查找")
    pisd.add_argument("--dry-run", action="store_true", help="只解析不写库")
    pisd.add_argument("--force", action="store_true",
                      help="忽略「已有手工用例、可能重复」的告警，强制导入")
    pisd.set_defaults(func=cmd_import_sd)

    pt = sub.add_parser("template", help="用例模板（人工触发）")
    pt.add_argument("action", choices=["list", "apply"])
    pt.add_argument("jira", nargs="?", help="apply 时必填：JIRA 号")
    pt.add_argument("template", nargs="?", help="apply 时必填：模板 key")
    pt.add_argument("--var", action="append", metavar="k=v", help="变量，可多次给")
    pt.add_argument("--overwrite", action="store_true", help="覆盖已存在的同 case_key 用例")
    pt.add_argument("--dry-run", action="store_true", help="只预览不写库")
    pt.add_argument("--show", action="store_true", help="执行后打印生成的用例")
    pt.add_argument("--by", default=None, help="操作人（记进 qa_template_apply）")
    pt.set_defaults(func=cmd_template)

    pe = sub.add_parser("export", help="导出需求的用例到 test-cases 目录（人工触发）")
    pe.add_argument("jira")
    pe.add_argument("--root", default=None, help="导出根目录，默认取 config.yaml 的 export.test_cases_root")
    pe.add_argument("--dry-run", action="store_true", help="只算差异不写盘")
    pe.set_defaults(func=cmd_export)

    prp = sub.add_parser("replay", help="生成复测清单（上一轮 FAIL/BLOCKED，只读）")
    prp.add_argument("jira")
    prp.add_argument("--round", type=int, default=None, help="第几轮；不给取最近一轮")
    prp.add_argument("--write", action="store_true", help="写到 qa-data/{JIRA}/replay-{run_no}.md")
    prp.add_argument("--json", action="store_true", help="输出结构化 JSON（不含 markdown）")
    prp.set_defaults(func=cmd_replay)

    args = p.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
