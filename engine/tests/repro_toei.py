#!/usr/bin/env python3
"""Reproduction test: the engine must reproduce the pre-freeze measured
results on the Toei Oedo Pathways feed (2026-12-08 build, service day
Monday 2026-12-14):

  T1  Tochomae axis 2: branch-transfer connections stranded by a single
      EV-component removal = 821/day, and ALL branch connections (821)
      are stranded (100%).  [Round 8 dry run, torture-log-5 sec.1]
  T2  Tochomae axis 2: reversal connections stranded = 824/day.
  T3  Toei axis 1 sweep (standard profile): CERTIFIED_FAIL at the
      120 s threshold = 0 across all 12 stations.
      [Round 6 dry run, torture-log-3 sec.4]
  T4  Roppongi axis 2: every stranded connection is class 'reversal'
      (appendix-only; no genuine-pair stranding).

Run:  python3 tests/repro_toei.py [feed-path]
Exit code 0 iff all targets hold.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from margin.audit import audit_feed  # noqa: E402
from margin.feed import load_feed  # noqa: E402

FEED = sys.argv[1] if len(sys.argv) > 1 else \
    os.path.expanduser("~/workspace/odpt2026/data/Toei-Pathway.zip")


def main():
    feed = load_feed(FEED)
    res = audit_feed(feed, day="2026-12-14")
    by_name = {s["station_name"]: s for s in res["stations"].values()}
    ok = True

    def check(label, actual, expected):
        nonlocal ok
        good = actual == expected
        ok = ok and good
        print(f"[{'PASS' if good else 'FAIL'}] {label}: "
              f"actual={actual} expected={expected}")

    toch = by_name["都庁前"]
    a2 = toch["axis2"]
    check("T1a Tochomae branch stranded (union)",
          a2["union_stranded_by_class"].get("branch", 0), 821)
    check("T1b Tochomae branch connections total",
          a2["connections_by_class"].get("branch", 0), 821)
    check("T2 Tochomae reversal stranded (union)",
          a2["union_stranded_by_class"].get("reversal", 0), 824)
    total_fail120 = sum(s["sweep"]["standard"][120]["FAIL"]
                        for s in res["stations"].values())
    check("T3 Toei standard sweep FAIL @120s (all stations)",
          total_fail120, 0)
    rop = by_name["六本木"]["axis2"]
    non_rev = {k: v for k, v in rop["union_stranded_by_class"].items()
               if k != "reversal" and v}
    check("T4 Roppongi stranded classes are reversal-only",
          non_rev, {})
    print("ALL PASS" if ok else "SOME TARGETS FAILED")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
