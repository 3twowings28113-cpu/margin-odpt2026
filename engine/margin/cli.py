"""margin CLI:  python -m margin audit FEED [--date D] [--out DIR]
                python -m margin feedcheck FEED [--out DIR]
Outputs: summary JSON + CSV ledgers (pairs, axis2, sensitivity,
tier1/tier2) for `audit`; JSON + Markdown for `feedcheck`.
"""
import argparse
import csv
import json
import os
import sys

from .audit import audit_feed
from .feed import load_feed
from .feedcheck import feedcheck


def _write_csv(path, rows, fields):
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k) for k in fields})


def cmd_audit(args):
    feed = load_feed(args.feed)
    res = audit_feed(feed, day=args.date)
    outdir = args.out or "audit-out"
    os.makedirs(outdir, exist_ok=True)
    with open(os.path.join(outdir, "summary.json"), "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=1)
    pairs_rows, axis2_rows, sens_rows, t1_rows, t2_rows = [], [], [], [], []
    for st, s in res["stations"].items():
        for key, prow in s["pairs"].items():
            row = {"station": s["station_name"], "pair": key,
                   "n_connections": prow["n_connections"],
                   "M_pair": prow["M_pair"],
                   "classes": json.dumps(prow["classes"], ensure_ascii=False)}
            for pr, pv in prow["profiles"].items():
                row[f"L_{pr}"] = pv["L"]
                row[f"U_{pr}"] = pv["U"]
                row[f"prov_L_{pr}"] = pv["prov_L"]
            pairs_rows.append(row)
            if prow["M_pair"] is not None:
                t1_rows.append(row)
            else:
                t2_rows.append({**row, "reason": "NO_COMPARISON_VALUE"})
        for comp in s["axis2"].get("components", []):
            axis2_rows.append({
                "station": s["station_name"], "component": comp["component"],
                "n_edges": comp["n_edges"],
                "stranded_total": comp["stranded_total"],
                "stranded_by_class": json.dumps(comp["stranded_by_class"],
                                                ensure_ascii=False)})
        for pr, per in s["sensitivity"].items():
            for src, v in per.items():
                sens_rows.append({"station": s["station_name"],
                                  "profile": pr, "source": src, **v})
    pfields = (["station", "pair", "n_connections", "M_pair", "classes"]
               + [f"{k}_{pr}" for pr in ("standard", "elderly", "stroller",
                                         "stepfree")
                  for k in ("L", "U", "prov_L")])
    _write_csv(os.path.join(outdir, "pairs.csv"), pairs_rows, pfields)
    _write_csv(os.path.join(outdir, "ledger_tier1.csv"), t1_rows, pfields)
    _write_csv(os.path.join(outdir, "ledger_tier2.csv"), t2_rows,
               pfields + ["reason"])
    _write_csv(os.path.join(outdir, "axis2.csv"), axis2_rows,
               ["station", "component", "n_edges", "stranded_total",
                "stranded_by_class"])
    _write_csv(os.path.join(outdir, "sensitivity.csv"), sens_rows,
               ["station", "profile", "source", "V_pass", "V_fail", "V_total"])
    print(f"audit done: {len(res['stations'])} stations, "
          f"service day {res['service_day']}, "
          f"delta_round={res['delta_round']}")
    for st, s in res["stations"].items():
        a2 = s["axis2"]
        print(f"  {s['station_name']}: conns={s['connections_total']} "
              f"axis2 union stranded={a2.get('union_stranded_total')} "
              f"{a2.get('union_stranded_by_class')}")
    return 0


def cmd_feedcheck(args):
    feed = load_feed(args.feed)
    res = feedcheck(feed)
    outdir = args.out or "feedcheck-out"
    os.makedirs(outdir, exist_ok=True)
    with open(os.path.join(outdir, "feedcheck.json"), "w",
              encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=1)
    lines = ["# Feed audit (A1-A10)", ""]
    for k, v in res.items():
        lines.append(f"## {k}")
        lines.append("```json")
        lines.append(json.dumps(v, ensure_ascii=False, indent=1))
        lines.append("```")
        lines.append("")
    with open(os.path.join(outdir, "feedcheck.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    print(f"feedcheck done: A1 pathways rows={res['A1_pathways']['rows']}, "
          f"stations={len(res['A8_stations'])}, "
          f"transfers present={res['A5_transfers']['present']}")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(prog="margin")
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("audit")
    a.add_argument("feed")
    a.add_argument("--date", default=None)
    a.add_argument("--out", default=None)
    a.set_defaults(fn=cmd_audit)
    fc = sub.add_parser("feedcheck")
    fc.add_argument("feed")
    fc.add_argument("--out", default=None)
    fc.set_defaults(fn=cmd_feedcheck)
    args = ap.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
