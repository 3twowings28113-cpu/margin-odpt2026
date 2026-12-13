"""GTFS + Pathways feed loading and service-day resolution.

Protocol: audit-protocol v1.0 sec.1 (population and denominator).
Standard library only.
"""
import csv
import datetime
import io
import os
import zipfile
from collections import defaultdict

TABLES = ["agency", "stops", "levels", "pathways", "transfers", "routes",
          "trips", "stop_times", "calendar", "calendar_dates"]


def _read_csv_bytes(data):
    text = data.decode("utf-8-sig")
    return list(csv.DictReader(io.StringIO(text)))


def load_feed(path):
    """Load a GTFS feed from a .zip file or an extracted directory.

    Returns a dict: table name -> list of row dicts (missing tables -> []),
    plus '_present' -> set of table names that existed.
    """
    feed = {}
    present = set()
    if os.path.isdir(path):
        for name in TABLES:
            fp = os.path.join(path, name + ".txt")
            if os.path.exists(fp):
                with open(fp, "rb") as f:
                    feed[name] = _read_csv_bytes(f.read())
                present.add(name)
            else:
                feed[name] = []
    else:
        with zipfile.ZipFile(path) as z:
            names = {os.path.basename(n): n for n in z.namelist()
                     if n.endswith(".txt")}
            for name in TABLES:
                if name + ".txt" in names:
                    feed[name] = _read_csv_bytes(z.read(names[name + ".txt"]))
                    present.add(name)
                else:
                    feed[name] = []
    feed["_present"] = present
    feed["_path"] = path
    return feed


def parse_gtfs_date(s):
    return datetime.date(int(s[:4]), int(s[4:6]), int(s[6:8]))


def active_services(feed, day):
    """Set of service_ids active on the given date (calendar + exceptions)."""
    active = set()
    wd = ["monday", "tuesday", "wednesday", "thursday", "friday",
          "saturday", "sunday"][day.weekday()]
    for r in feed["calendar"]:
        try:
            start = parse_gtfs_date(r["start_date"])
            end = parse_gtfs_date(r["end_date"])
        except Exception:
            continue
        if start <= day <= end and r.get(wd) == "1":
            active.add(r["service_id"])
    for r in feed["calendar_dates"]:
        try:
            d = parse_gtfs_date(r["date"])
        except Exception:
            continue
        if d == day:
            if r["exception_type"] == "1":
                active.add(r["service_id"])
            elif r["exception_type"] == "2":
                active.discard(r["service_id"])
    return active


def resolve_service_day(feed, requested=None):
    """Protocol sec.1: the first weekday (Mon-Fri) service day.

    If `requested` (YYYY-MM-DD) is given, use it verbatim (the pre-freeze
    dry runs used Monday 2026-12-14). Otherwise pick the first Monday on or
    after the latest calendar start_date that has any active service.
    """
    if requested:
        return datetime.date.fromisoformat(requested)
    starts = []
    for r in feed["calendar"]:
        try:
            starts.append(parse_gtfs_date(r["start_date"]))
        except Exception:
            pass
    if not starts:
        raise ValueError("feed has no calendar.txt rows")
    day = max(starts)
    # advance to Monday
    day += datetime.timedelta(days=(7 - day.weekday()) % 7)
    for _ in range(28):
        if active_services(feed, day):
            return day
        day += datetime.timedelta(days=7)
    raise ValueError("no active Monday service day found within 4 weeks")


def station_of(feed_stops, stop_id):
    """Station-level id for a stop: its parent_station if it is a platform,
    itself if it is a station, the platform's station for boarding areas."""
    s = feed_stops.get(stop_id)
    if s is None:
        return stop_id
    lt = s.get("location_type") or "0"
    if lt == "1":
        return stop_id
    parent = s.get("parent_station") or ""
    if lt == "4" and parent in feed_stops:
        # boarding area: parent is the platform; station is platform's parent
        return feed_stops[parent].get("parent_station") or parent
    return parent or stop_id


def build_trip_sequences(feed, service_ids):
    """trip_id -> list of stop_times rows sorted by stop_sequence,
    restricted to trips in service_ids. Also returns trips dict."""
    trips = {r["trip_id"]: r for r in feed["trips"]
             if r["service_id"] in service_ids}
    seqs = defaultdict(list)
    for r in feed["stop_times"]:
        if r["trip_id"] in trips:
            seqs[r["trip_id"]].append(r)
    for t in seqs:
        seqs[t].sort(key=lambda r: int(r["stop_sequence"]))
    return trips, seqs


def gtfs_seconds(t):
    h, m, s = t.split(":")
    return int(h) * 3600 + int(m) * 60 + int(s)
