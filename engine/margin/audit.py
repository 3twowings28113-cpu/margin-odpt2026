"""Full audit: connections, classification, axis 1 / axis 2, sensitivity.

Protocol: audit-protocol v1.0 sec.1 (denominators), sec.4 (slack intervals
and the four states), sec.5 (published-value comparison), sec.6
(sensitivity, as replaced for single-EV dependence by sec.11.1),
sec.7 (headlines H1/H2 and Appendix A discipline), sec.11 (axis 2).
"""
import datetime
from collections import defaultdict

from .feed import active_services, build_trip_sequences, gtfs_seconds, \
    resolve_service_day, station_of
from .graph import PROFILES, StationGraph

SWEEP_THRESHOLDS = [0, 60, 120, 180, 300]
MAX_SLACK = 3600  # connection enumeration cap (pre-freeze dry-run rule)


# --------------------------------------------------------------------------
# timetable side
# --------------------------------------------------------------------------

class Timetable:
    def __init__(self, feed, day):
        self.feed = feed
        self.day = day
        self.services = active_services(feed, day)
        self.trips, self.seqs = build_trip_sequences(feed, self.services)
        self.stops = {r["stop_id"]: r for r in feed["stops"]}
        # events per platform stop: arrivals / departures
        self.arrivals = defaultdict(list)    # stop_id -> [(sec, trip_id)]
        self.departures = defaultdict(list)
        for tid, rows in self.seqs.items():
            for r in rows:
                sid = r["stop_id"]
                if r.get("arrival_time"):
                    self.arrivals[sid].append((gtfs_seconds(r["arrival_time"]), tid))
                if r.get("departure_time"):
                    self.departures[sid].append((gtfs_seconds(r["departure_time"]), tid))
        for d in (self.arrivals, self.departures):
            for k in d:
                d[k].sort()
        # prev / next station per (trip, stop occurrence index)
        self.prev_station = {}
        self.next_station = {}
        for tid, rows in self.seqs.items():
            for i, r in enumerate(rows):
                if i > 0:
                    self.prev_station[(tid, r["stop_id"])] = \
                        station_of(self.stops, rows[i - 1]["stop_id"])
                if i < len(rows) - 1:
                    self.next_station[(tid, r["stop_id"])] = \
                        station_of(self.stops, rows[i + 1]["stop_id"])
        # route stop graph (station level) for arm computation
        self.stop_graph = defaultdict(set)
        for tid, rows in self.seqs.items():
            sts = [station_of(self.stops, r["stop_id"]) for r in rows]
            for a, b in zip(sts, sts[1:]):
                if a != b:
                    self.stop_graph[a].add(b)
                    self.stop_graph[b].add(a)

    def arm(self, station, neighbour):
        """Connected component of `neighbour` after removing `station`
        from the station-level stop graph (the junction 'arm')."""
        if neighbour == station:
            return station
        seen = {neighbour}
        stack = [neighbour]
        while stack:
            u = stack.pop()
            for v in self.stop_graph.get(u, ()):
                if v != station and v not in seen:
                    seen.add(v)
                    stack.append(v)
        return frozenset(seen)

    def direction_of(self, trip_id):
        t = self.trips.get(trip_id) or {}
        return (t.get("direction_id") or "").strip()

    def route_of(self, trip_id):
        t = self.trips.get(trip_id) or {}
        return t.get("route_id") or ""


def enumerate_connections(tt, graph):
    """All timetable connections at one station (dry-run / axis-2 rule):
    for each arrival at platform A and each other platform B, the first
    departure of a different trip with 0 <= slack <= MAX_SLACK.
    Each connection is classified:
      inter_route - arrival/departure routes differ
      reversal    - departure direction differs from arrival direction
      branch      - same direction, but origin arm != destination arm
      through     - same direction, same arm
    Returns list of dicts."""
    conns = []
    platforms = graph.platforms
    for A in platforms:
        for (ta, tra) in tt.arrivals.get(A, []):
            for B in platforms:
                if B == A:
                    continue
                chosen = None
                for (td, trd) in tt.departures.get(B, []):
                    if trd == tra:
                        continue
                    s = td - ta
                    if 0 <= s <= MAX_SLACK:
                        chosen = (td, trd, s)
                        break
                if chosen is None:
                    continue
                td, trd, s = chosen
                ra, rb = tt.route_of(tra), tt.route_of(trd)
                da, db = tt.direction_of(tra), tt.direction_of(trd)
                # Classification as fixed by the pre-freeze dry run
                # (torture-log-5 sec.1): direction_id based. Same
                # direction = branch/continuation transfer (genuine);
                # different direction = reversal pair (appendix).
                if ra and rb and ra != rb:
                    cls = "inter_route"
                elif da and db and da != db:
                    cls = "reversal"
                else:
                    cls = "branch"
                conns.append({"A": A, "B": B, "arr_trip": tra,
                              "dep_trip": trd, "slack": s, "class": cls})
    return conns


# --------------------------------------------------------------------------
# published values (protocol sec.5, Source A only in-engine)
# --------------------------------------------------------------------------

def published_values(feed):
    """M_pair from transfers.txt (Source A). Returns dict
    (from_station, to_station) -> min_transfer_time (max over matching
    rows is NOT applied here; rows are stop-level or station-level and
    the caller takes the value for the platform pair; sec.5: when several
    values apply, use the maximum = most unfavourable to the audit)."""
    vals = defaultdict(list)
    stops = {r["stop_id"]: r for r in feed["stops"]}
    for r in feed["transfers"]:
        mtt = r.get("min_transfer_time")
        if mtt in (None, ""):
            continue
        fs = station_of(stops, r["from_stop_id"])
        ts = station_of(stops, r["to_stop_id"])
        vals[(fs, ts)].append(float(mtt))
        vals[(r["from_stop_id"], r["to_stop_id"])].append(float(mtt))
    return {k: max(v) for k, v in vals.items()}


def time_granularity(feed):
    """Share of stop_times whose seconds are :00 (feedcheck A10)."""
    tot = 0
    zero = 0
    for r in feed["stop_times"]:
        for k in ("arrival_time", "departure_time"):
            t = r.get(k)
            if t:
                tot += 1
                if t.endswith(":00"):
                    zero += 1
    return (zero / tot) if tot else 0.0


# --------------------------------------------------------------------------
# classification (protocol sec.4)
# --------------------------------------------------------------------------

def classify(L, U, slack, delta_round, delta_door=30.0):
    if L == float("inf"):
        return "UNAUDITABLE_DATA_GAP"
    if L > slack + delta_round:
        return "CERTIFIED_FAIL"
    if U <= slack - delta_round - delta_door:
        return "CERTIFIED_PASS"
    return "BAND_CROSSING"


# --------------------------------------------------------------------------
# main audit
# --------------------------------------------------------------------------

def audit_feed(feed, day=None, profiles=PROFILES):
    day = resolve_service_day(feed, day)
    tt = Timetable(feed, day)
    stops = {r["stop_id"]: r for r in feed["stops"]}
    # station population: stations appearing in the pathways feed (sec.1)
    pw_nodes = set()
    for p in feed["pathways"]:
        pw_nodes.add(p["from_stop_id"])
        pw_nodes.add(p["to_stop_id"])
    station_ids = sorted({station_of(stops, n) for n in pw_nodes
                          if (stops.get(n) or {}).get("parent_station")
                          or (stops.get(n) or {}).get("location_type") == "1"})
    station_ids = [s for s in station_ids
                   if (stops.get(s) or {}).get("location_type") == "1"]
    mvals = published_values(feed)
    gran = time_granularity(feed)
    delta_round = 60.0 if gran >= 0.99 else 0.0

    result = {"feed": feed["_path"], "service_day": day.isoformat(),
              "delta_round": delta_round, "time_granularity_sec00": gran,
              "stations": {}}
    for st in station_ids:
        g = StationGraph(feed, st)
        if len(g.platforms) < 2:
            continue
        conns = enumerate_connections(tt, g)
        bounds = {pr: g.pair_bounds(pr) for pr in profiles}
        sres = {"station_id": st,
                "station_name": stops[st].get("stop_name", st),
                "platforms": g.platforms,
                "connections_total": len(conns),
                "pairs": {}, "axis1": {}, "sweep": {}, "axis2": {},
                "sensitivity": {}, "tier2_reasons": {}}
        # ---- pairs + axis 1 (protocol) + sweep ----
        pair_conns = defaultdict(list)
        for c in conns:
            pair_conns[(c["A"], c["B"])].append(c)
        for (A, B), pcs in sorted(pair_conns.items()):
            m_pair = mvals.get((A, B), mvals.get((st, st)))
            prow = {"A": A, "B": B, "n_connections": len(pcs),
                    "classes": _count_classes(pcs),
                    "M_pair": m_pair, "profiles": {}}
            for pr in profiles:
                L, U, provL, provU = bounds[pr][(A, B)]
                prow["profiles"][pr] = {
                    "L": None if L == float("inf") else round(L, 2),
                    "U": None if U == float("inf") else round(U, 2),
                    "prov_L": "".join(sorted(set(provL))) or None,
                    "prov_U": "".join(sorted(set(provU))) or None}
            sres["pairs"][f"{A}>{B}"] = prow
        # axis 1: only pairs with M_pair enter the claim population C.
        # Claim connection (sec.1): per arrival, the first departure of a
        # different trip whose slack >= M_pair. Computed directly from
        # the timetable (not from the >=0 enumeration).
        for pr in profiles:
            counts = defaultdict(int)
            n_claim = 0
            for (A, B) in pair_conns:
                m_pair = mvals.get((A, B), mvals.get((st, st)))
                if m_pair is None:
                    continue
                L, U, _, _ = bounds[pr][(A, B)]
                for (ta, tra) in tt.arrivals.get(A, []):
                    for (td, trd) in tt.departures.get(B, []):
                        if trd == tra:
                            continue
                        s = td - ta
                        if s >= m_pair:
                            n_claim += 1
                            counts[classify(L, U, s, delta_round)] += 1
                            break
            sres["axis1"][pr] = {"N_claim": n_claim, **dict(counts)}
        # sweep (sensitivity display; FAIL = L* > slack, dry-run rule)
        for pr in profiles:
            sw = {}
            for T in SWEEP_THRESHOLDS:
                f = b = p = 0
                for c in conns:
                    if c["slack"] < T:
                        continue
                    L, U, _, _ = bounds[pr][(c["A"], c["B"])]
                    if L == float("inf"):
                        continue
                    if L > c["slack"]:
                        f += 1
                    elif U > c["slack"]:
                        b += 1
                    else:
                        p += 1
                sw[T] = {"FAIL": f, "BAND": b, "PASS": p}
            sres["sweep"][pr] = sw
        # ---- axis 2 (sec.11): EV component removal, stepfree ----
        sres["axis2"] = axis2(g, conns, bounds["stepfree"])
        # ---- sensitivity (sec.6): leave-one-attribute-out ----
        sres["sensitivity"] = sensitivity(g, conns, profiles, delta_round,
                                          mvals, st)
        result["stations"][st] = sres
    return result


def _count_classes(pcs):
    out = defaultdict(int)
    for c in pcs:
        out[c["class"]] += 1
    return dict(out)


def axis2(g, conns, bounds_stepfree):
    """Topological disconnection (primary) + L-exceedance (secondary)
    under single EV-component removal. Headline-eligible classes are
    inter_route and branch; reversal pairs are reported separately
    (protocol sec.11.1)."""
    comps = g.ev_components()
    base_reach = {}
    for (A, B), (L, U, _, _) in bounds_stepfree.items():
        base_reach[(A, B)] = L != float("inf")
    out = {"n_components": len(comps), "components": [],
           "union_stranded_by_class": {}, "baseline_no_stepfree_path": 0}
    union = defaultdict(int)
    for ci, comp in enumerate(comps):
        adj = g.adjacency("stepfree", removed_edges=comp)
        stranded = defaultdict(int)
        lexceed = defaultdict(int)
        dist_cache = {}
        for c in conns:
            key = (c["A"], c["B"])
            if not base_reach.get(key, False):
                continue
            if c["A"] not in dist_cache:
                dist_cache[c["A"]], _ = StationGraph.dijkstra(adj, c["A"], "L")
            after = dist_cache[c["A"]].get(c["B"], float("inf"))
            if after == float("inf"):
                stranded[c["class"]] += 1
            elif bounds_stepfree[key][0] <= c["slack"] < after:
                lexceed[c["class"]] += 1
        out["components"].append({
            "component": ci, "n_edges": len(comp),
            "stranded_by_class": dict(stranded),
            "stranded_total": sum(stranded.values()),
            "l_exceedance_by_class": dict(lexceed)})
    # union of stranded connections across components (per-connection)
    stranded_keys = set()
    for ci, comp in enumerate(comps):
        adj = g.adjacency("stepfree", removed_edges=comp)
        dist_cache = {}
        for i, c in enumerate(conns):
            key = (c["A"], c["B"])
            if not base_reach.get(key, False):
                continue
            if c["A"] not in dist_cache:
                dist_cache[c["A"]], _ = StationGraph.dijkstra(adj, c["A"], "L")
            if dist_cache[c["A"]].get(c["B"], float("inf")) == float("inf"):
                stranded_keys.add(i)
    ucount = defaultdict(int)
    for i in stranded_keys:
        ucount[conns[i]["class"]] += 1
    out["union_stranded_by_class"] = dict(ucount)
    out["union_stranded_total"] = len(stranded_keys)
    out["baseline_no_stepfree_path"] = sum(
        1 for c in conns if not base_reach.get((c["A"], c["B"]), False))
    out["connections_by_class"] = _count_classes(conns)
    return out


def sensitivity(g, conns, profiles, delta_round, mvals, station_id):
    """sec.6: for each uncertainty source, fix it at its lower end and
    count BAND->PASS moves; fix at upper end and count BAND->FAIL moves.
    Uses the sweep population (all enumerated connections) because the
    Toei-class feeds have no M_pair population; the metric is the number
    of connections whose classification the source's uncertainty decides.
    """
    sources = ["walk_speed", "stair_model", "escalator", "ev_wait",
               "ev_ride", "operator_value", "red_placeholder"]
    out = {}
    for pr in profiles:
        base = g.pair_bounds(pr)
        base_cls = {}
        for c in conns:
            L, U, _, _ = base[(c["A"], c["B"])]
            base_cls[id(c)] = classify(L, U, c["slack"], delta_round)
        per = {}
        for src in sources:
            vp = vf = 0
            for side, acc in (("lower", "p"), ("upper", "f")):
                nb = g.pair_bounds(pr, fix_source=src, fix_side=side)
                for c in conns:
                    if base_cls[id(c)] != "BAND_CROSSING":
                        continue
                    L, U, _, _ = nb[(c["A"], c["B"])]
                    nc = classify(L, U, c["slack"], delta_round)
                    if side == "lower" and nc == "CERTIFIED_PASS":
                        vp += 1
                    if side == "upper" and nc == "CERTIFIED_FAIL":
                        vf += 1
            if vp or vf:
                per[src] = {"V_pass": vp, "V_fail": vf, "V_total": vp + vf}
        out[pr] = dict(sorted(per.items(), key=lambda kv: -kv[1]["V_total"]))
    return out
