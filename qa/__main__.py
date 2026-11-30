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


def cmd_serve(args):
    from . import serve as sv
    sv.serve(args.host, args.port)
    return 0


def cmd_mcp(args):
    from . import mcp_server
    mcp_server.run(args.host, args.port)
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
    pm.set_defaults(func=cmd_mcp)

    args = p.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
