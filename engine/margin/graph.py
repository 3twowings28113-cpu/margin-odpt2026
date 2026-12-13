"""Pathways graph construction and per-profile L/U edge times.

Protocol: audit-protocol v1.0 sec.2 (profiles and speed constants),
sec.3 (link lower/upper bounds and provenance), sec.11 + ANNOTATIONS
(I-1: sec.6 U-based single-EV definition is replaced by sec.11.1;
 I-2: fare-gate penalty is NOT added to L or U;
 I-4: stairs without stair_count use the geometric fallback length/speed).

Provenance codes (protocol sec.3, letters per package D-07):
  G = computed from length / stair_count
  Y = operator traversal_time (clamped by the physical model)
  O = literature/model constants (elevator, escalator)
  R = missing (deficit)
"""
import heapq
from collections import defaultdict

# --- protocol sec.2 constants -------------------------------------------------
# certified (L-side) speeds: min(global cap 1.8, profile band upper)
CERT_SPEED = {"standard": 1.8, "elderly": 1.25, "stroller": 1.25,
              "stepfree": 1.1}
# slow (U-side) speeds: profile band lower
SLOW_SPEED = {"standard": 1.0, "elderly": 0.7, "stroller": 0.95,
              "stepfree": 0.6}
# stairs seconds/step, fastest side (L): (up, down)
STAIR_FAST = {"standard": (0.5, 0.4), "elderly": (0.65, 0.55),
              "stroller": (0.5, 0.4), "stepfree": (0.5, 0.4)}
# stairs U-side factor over the L value when only stair_count is known.
# ASSUMPTION flagged for protocol v1.1 clarification (see engine README):
# the protocol table fixes the fast side and the elderly row but no explicit
# slow-side seconds/step; a uniform factor keeps L/U monotone per profile.
STAIR_U_FACTOR = 1.4

EV_WAIT_UPPER = 90.0          # sec.3: model constant for U-side wait
ESC_MACHINE_SPEED = 0.5       # sec.3 escalator machine speed m/s
ESC_BOARDING = 3.0            # sec.3 escalator U-side boarding allowance
MOVING_WALKWAY_SPEED = 0.5    # sec.3: added on the fast side only

MODE_WALKWAY, MODE_STAIRS, MODE_MOVING, MODE_ESCALATOR, MODE_ELEVATOR, \
    MODE_FARE_GATE, MODE_EXIT_GATE = "1", "2", "3", "4", "5", "6", "7"

PROFILE_MODES = {
    "standard": {"1", "2", "3", "4", "5", "6", "7"},
    "elderly": {"1", "2", "3", "4", "5", "6", "7"},
    "stroller": {"1", "3", "4", "5", "6", "7"},   # no stairs (sec.2)
    "stepfree": {"1", "3", "5", "6", "7"},        # no stairs/escalators
}
PROFILES = ["standard", "elderly", "stroller", "stepfree"]

# uncertainty sources each mode's time depends on (for sensitivity, sec.6)
MODE_SOURCES = {
    "1": {"walk_speed"}, "2": {"walk_speed", "stair_model"},
    "3": {"walk_speed"}, "4": {"escalator", "walk_speed"},
    "5": {"ev_wait", "ev_ride"}, "6": {"walk_speed"}, "7": {"walk_speed"},
}


def _f(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


class StationGraph:
    """Pathway graph for one station, with per-profile L/U edge times."""

    def __init__(self, feed, station_id):
        self.station_id = station_id
        stops = {r["stop_id"]: r for r in feed["stops"]}
        self.stops = stops
        self.levels = {r["level_id"]: _f(r["level_index"])
                       for r in feed["levels"]}
        # nodes belonging to this station
        self.nodes = set()
        for sid, s in stops.items():
            if s.get("parent_station") == station_id:
                self.nodes.add(sid)
            elif (s.get("location_type") or "") == "4":
                plat = stops.get(s.get("parent_station") or "")
                if plat is not None and plat.get("parent_station") == station_id:
                    self.nodes.add(sid)
        self.nodes.add(station_id)
        # platforms (location_type 0) of this station
        self.platforms = sorted(
            sid for sid in self.nodes
            if (stops[sid].get("location_type") or "0") == "0"
            and stops[sid].get("parent_station") == station_id)
        # boarding area -> platform (0-cost links, both directions)
        self.ba_parent = {}
        for sid in self.nodes:
            s = stops[sid]
            if (s.get("location_type") or "") == "4":
                self.ba_parent[sid] = s.get("parent_station")
        # pathway rows inside this station
        self.rows = []
        for i, p in enumerate(feed["pathways"]):
            a, b = p["from_stop_id"], p["to_stop_id"]
            if a in self.nodes and b in self.nodes:
                self.rows.append((i, p))
        # red-link U placeholder base: max U among length-bearing links,
        # computed with the standard profile (station-level, sec.3)
        self._red_u = None

    def level_of(self, stop_id):
        s = self.stops.get(stop_id) or {}
        lid = s.get("level_id") or ""
        v = self.levels.get(lid)
        return v if v is not None else 0.0

    def edge_model(self, p, profile):
        """Return (L, U, provenance, traversable, sources) for one pathway
        row under one profile, following protocol sec.3."""
        mode = (p.get("pathway_mode") or "").strip()
        length = _f(p.get("length"))
        tt = _f(p.get("traversal_time"))
        sc = _f(p.get("stair_count"))
        cert = CERT_SPEED[profile]
        slow = SLOW_SPEED[profile]
        if not mode:
            # traversability itself unknown -> path must not use this link
            return (0.0, 0.0, "R", False, {"red_placeholder"})
        sources = set(MODE_SOURCES.get(mode, {"walk_speed"}))
        model = None   # (L, U, provenance)
        if mode == MODE_ELEVATOR:
            dl = abs(self.level_of(p["from_stop_id"])
                     - self.level_of(p["to_stop_id"]))
            ride = 5.0 + 2.0 * dl
            model = (ride, EV_WAIT_UPPER + ride, "O")
        elif mode == MODE_ESCALATOR:
            if length is not None:
                model = (length / (ESC_MACHINE_SPEED + cert),
                         length / ESC_MACHINE_SPEED + ESC_BOARDING, "O")
        elif mode == MODE_STAIRS:
            if sc is not None:
                up = self.level_of(p["to_stop_id"]) > self.level_of(p["from_stop_id"])
                fast = STAIR_FAST[profile][0 if up else 1]
                L = sc * fast
                model = (L, L * STAIR_U_FACTOR, "G")
            elif length is not None:
                # I-4 geometric fallback
                model = (length / cert, length / slow, "G")
        elif mode in (MODE_WALKWAY, MODE_FARE_GATE, MODE_EXIT_GATE):
            if length is not None:
                model = (length / cert, length / slow, "G")
        elif mode == MODE_MOVING:
            if length is not None:
                model = (length / (cert + MOVING_WALKWAY_SPEED),
                         length / slow, "G")
        if tt is not None:
            if model is None:
                return (tt, tt, "Y", True, sources | {"operator_value"})
            L = min(tt, model[0])
            U = max(tt, model[1])
            return (L, U, "Y", True, sources | {"operator_value"})
        if model is not None:
            return (model[0], model[1], model[2], True, sources)
        # red link: mode known, no length / traversal_time / stair_count
        return (0.0, self.red_placeholder_u(), "R", True,
                sources | {"red_placeholder"})

    def red_placeholder_u(self):
        """sec.3: conservative placeholder = 2x the max U among the
        station's length-bearing links (standard profile)."""
        if self._red_u is not None:
            return self._red_u
        best = 0.0
        for _, p in self.rows:
            if _f(p.get("length")) is not None or _f(p.get("traversal_time")) is not None:
                L, U, prov, trav, _ = self.edge_model_nominal(p)
                best = max(best, U)
        self._red_u = 2.0 * best
        return self._red_u

    def edge_model_nominal(self, p):
        # standard-profile model without red recursion (for placeholder base)
        mode = (p.get("pathway_mode") or "").strip()
        length = _f(p.get("length"))
        tt = _f(p.get("traversal_time"))
        if mode == MODE_ELEVATOR:
            dl = abs(self.level_of(p["from_stop_id"]) - self.level_of(p["to_stop_id"]))
            ride = 5.0 + 2.0 * dl
            return (ride, EV_WAIT_UPPER + ride, "O", True, set())
        if length is None and tt is None:
            return (0.0, 0.0, "R", True, set())
        if tt is not None and length is None:
            return (tt, tt, "Y", True, set())
        cert, slow = CERT_SPEED["standard"], SLOW_SPEED["standard"]
        if mode == MODE_ESCALATOR:
            return (length / (ESC_MACHINE_SPEED + cert),
                    length / ESC_MACHINE_SPEED + ESC_BOARDING, "O", True, set())
        return (length / cert, length / slow, "G", True, set())

    def adjacency(self, profile, removed_edges=frozenset(),
                  fix_source=None, fix_side=None):
        """adjacency: node -> list of (to, L, U, prov, row_idx).
        fix_source/fix_side implement the sec.6 leave-one-attribute-out
        collapse: edges depending on fix_source get U:=L (side 'lower')
        or L:=U (side 'upper')."""
        modes = PROFILE_MODES[profile]
        adj = defaultdict(list)

        def add(a, b, L, U, prov, idx):
            adj[a].append((b, L, U, prov, idx))

        for ba, plat in self.ba_parent.items():
            if plat in self.nodes:
                add(ba, plat, 0.0, 0.0, "G", -1)
                add(plat, ba, 0.0, 0.0, "G", -1)
        for idx, p in self.rows:
            if idx in removed_edges:
                continue
            mode = (p.get("pathway_mode") or "").strip()
            if mode and mode not in modes:
                continue
            L, U, prov, trav, sources = self.edge_model(p, profile)
            if not trav:
                continue
            if fix_source and fix_source in sources:
                if fix_side == "lower":
                    U = L
                elif fix_side == "upper":
                    L = U
            a, b = p["from_stop_id"], p["to_stop_id"]
            add(a, b, L, U, prov, idx)
            if (p.get("is_bidirectional") or "") == "1":
                add(b, a, L, U, prov, idx)
        return adj

    @staticmethod
    def dijkstra(adj, src, side):
        """side: 'L' or 'U'. Returns (dist dict, path-edge dict)."""
        dist = {src: 0.0}
        prev = {}
        pq = [(0.0, src)]
        while pq:
            d, u = heapq.heappop(pq)
            if d > dist.get(u, float("inf")):
                continue
            for (v, L, U, prov, idx) in adj.get(u, []):
                w = L if side == "L" else U
                nd = d + w
                if nd < dist.get(v, float("inf")):
                    dist[v] = nd
                    prev[v] = (u, idx, prov)
                    heapq.heappush(pq, (nd, v))
        return dist, prev

    def pair_bounds(self, profile, removed_edges=frozenset(),
                    fix_source=None, fix_side=None):
        """{(A, B): (L*, U*, prov_L_path, prov_U_path)} for platform pairs.
        L* and U* are minimised independently (protocol sec.4)."""
        adj = self.adjacency(profile, removed_edges, fix_source, fix_side)
        out = {}
        for A in self.platforms:
            dL, pL = self.dijkstra(adj, A, "L")
            dU, pU = self.dijkstra(adj, A, "U")
            for B in self.platforms:
                if B == A:
                    continue
                out[(A, B)] = (dL.get(B, float("inf")),
                               dU.get(B, float("inf")),
                               self._path_prov(pL, A, B),
                               self._path_prov(pU, A, B))
        return out

    @staticmethod
    def _path_prov(prev, src, dst):
        if dst not in prev and dst != src:
            return []
        provs = []
        cur = dst
        while cur != src and cur in prev:
            u, idx, prov = prev[cur]
            provs.append(prov)
            cur = u
        return provs

    def ev_components(self):
        """EV connected components (protocol sec.11.2): connected components
        of the pathway_mode=5 subgraph within this station.
        Returns list of frozensets of pathway row indices (feed-global)."""
        ev = [(idx, p) for idx, p in self.rows
              if (p.get("pathway_mode") or "") == "5"]
        by_node = defaultdict(list)
        for idx, p in ev:
            by_node[p["from_stop_id"]].append(idx)
            by_node[p["to_stop_id"]].append(idx)
        row_by_idx = dict(ev)
        seen = set()
        comps = []
        for idx, _ in ev:
            if idx in seen:
                continue
            comp = set()
            stack = [idx]
            while stack:
                j = stack.pop()
                if j in seen:
                    continue
                seen.add(j)
                comp.add(j)
                for nd in (row_by_idx[j]["from_stop_id"],
                           row_by_idx[j]["to_stop_id"]):
                    for k in by_node[nd]:
                        if k not in seen:
                            stack.append(k)
            comps.append(frozenset(comp))
        return comps
