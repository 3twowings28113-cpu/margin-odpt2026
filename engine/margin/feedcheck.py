"""Feed audit checklist A1-A10 (day-one-checklist sec.4).

A1 pathways existence / A2 column fill rates / A3 levels /
A4 graph connectivity / A5 transfers existence / A6 min_transfer_time
coverage / A7 node coordinates / A8 station list / A9 missingness
pattern (column-uniform vs link-local) / A10 time and platform
granularity. Output is a dict rendered as JSON + Markdown by the CLI.
"""
from collections import defaultdict

from .audit import time_granularity
from .feed import station_of
from .graph import StationGraph

AUDIT_COLUMNS = ["length", "traversal_time", "stair_count", "max_slope"]


def _fill(rows, col):
    if not rows:
        return None
    if col not in rows[0]:
        return None  # column absent
    n = sum(1 for r in rows if r.get(col) not in (None, ""))
    return n / len(rows)


def feedcheck(feed):
    stops = {r["stop_id"]: r for r in feed["stops"]}
    pw = feed["pathways"]
    out = {}
    # A1
    out["A1_pathways"] = {"present": "pathways" in feed["_present"],
                          "rows": len(pw)}
    # A2 + A9
    a2, a9 = {}, {}
    for col in AUDIT_COLUMNS:
        f = _fill(pw, col)
        a2[col] = f
        if f is None:
            a9[col] = "column_absent"
        elif f == 1.0:
            a9[col] = "complete"
        elif f == 0.0:
            a9[col] = "uniform_missing"
        else:
            a9[col] = "link_local"
    out["A2_column_fill"] = a2
    out["A9_missingness"] = a9
    # A3
    lvl_ids = {r["level_id"] for r in feed["levels"]}
    used = {s.get("level_id") for s in stops.values() if s.get("level_id")}
    out["A3_levels"] = {"levels": len(lvl_ids),
                        "referenced_missing": sorted(used - lvl_ids)}
    # A8 station list (from pathways)
    pw_nodes = set()
    for p in pw:
        pw_nodes.add(p["from_stop_id"])
        pw_nodes.add(p["to_stop_id"])
    station_ids = sorted({s for s in (station_of(stops, n) for n in pw_nodes)
                          if (stops.get(s) or {}).get("location_type") == "1"})
    out["A8_stations"] = [{"id": s, "name": stops[s].get("stop_name", s)}
                          for s in station_ids]
    # A4 connectivity per station (any-profile and stepfree platform pairs)
    a4 = {}
    for st in station_ids:
        g = StationGraph(feed, st)
        if len(g.platforms) < 2:
            a4[st] = {"platforms": len(g.platforms)}
            continue
        rec = {}
        for pr in ("standard", "stepfree"):
            b = g.pair_bounds(pr)
            tot = len(b)
            ok = sum(1 for (L, U, _, _) in b.values() if L != float("inf"))
            rec[pr] = {"pairs": tot, "reachable": ok}
        a4[st] = rec
    out["A4_connectivity"] = a4
    # A5 + A6
    tr = feed["transfers"]
    with_mtt = [r for r in tr if r.get("min_transfer_time") not in (None, "")]
    pair_cov = set()
    for r in with_mtt:
        pair_cov.add((station_of(stops, r["from_stop_id"]),
                      station_of(stops, r["to_stop_id"])))
    out["A5_transfers"] = {"present": "transfers" in feed["_present"],
                           "rows": len(tr)}
    out["A6_min_transfer_time"] = {
        "rows_with_value": len(with_mtt),
        "station_pairs_covered": len(pair_cov)}
    # A7
    tot = len(stops)
    with_ll = sum(1 for s in stops.values()
                  if s.get("stop_lat") and s.get("stop_lon"))
    out["A7_coordinates"] = {"stops": tot, "with_latlon": with_ll,
                             "rate": (with_ll / tot) if tot else 0.0}
    # A10
    lt = defaultdict(int)
    for s in stops.values():
        lt[s.get("location_type") or "0"] += 1
    pc = _fill(list(stops.values()), "platform_code")
    out["A10_granularity"] = {
        "stop_times_sec00_rate": time_granularity(feed),
        "location_types": dict(lt),
        "platform_code_fill": pc}
    return out
