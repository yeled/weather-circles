#!/usr/bin/env python3
"""Summarise weather.cgi's usage log: who polls it, from where, how often.

    ./usage_report.py                         # /var/log/weather-circles
    ./usage_report.py --dir ./logs --since 2026-11-01
    ./usage_report.py --bots                  # include crawler traffic

Reads every *.jsonl and *.jsonl.gz in the log directory (the CGI writes
usage-YYYY-MM.jsonl; compress or add older files alongside as you like).
One row per location and polling client. A location with two rows is two
installs, as is one row polled at twice its plugin's refresh rate, since
installs that share a location string and a TRMNL server can't be told
apart.
"""
import argparse
import collections
import glob
import gzip
import json
import os
import statistics
import sys
from datetime import datetime, timezone

DEFAULT_DIR = os.environ.get("WEATHER_CIRCLES_LOG_DIR", "/var/log/weather-circles")
BOT_WORDS = ("bot", "crawl", "spider", "slurp")


def client_kind(ua):
    ua = ua or ""
    low = ua.lower()
    if ua == "Ruby":
        return "TRMNL cloud"
    if "larapaper" in low:
        return "Larapaper (self-hosted)"
    if "terminus" in low:
        return "Terminus (self-hosted)"
    if any(w in low for w in BOT_WORDS):
        return "bot"
    return ua[:40] or "(no user agent)"


def read_records(log_dir):
    paths = sorted(glob.glob(os.path.join(log_dir, "*.jsonl"))
                   + glob.glob(os.path.join(log_dir, "*.jsonl.gz")))
    if not paths:
        sys.exit(f"no *.jsonl logs in {log_dir}")
    for path in paths:
        opener = gzip.open if path.endswith(".gz") else open
        with opener(path, "rt", encoding="utf-8", errors="replace") as f:
            for line in f:
                try:
                    rec = json.loads(line)
                    rec["_t"] = datetime.strptime(rec["t"], "%Y-%m-%dT%H:%M:%SZ") \
                                        .replace(tzinfo=timezone.utc)
                except (ValueError, KeyError, TypeError):
                    continue
                yield rec


def where_key(r):
    """The fields that decide which place a request is for."""
    return (r.get("q"), r.get("lat"), r.get("lon"), r.get("name"), r.get("tz"))


def where_label(key):
    q, lat, lon, name, tz = key
    if lat is not None and lon is not None:
        label = f"{lat},{lon}" + (f" ({name})" if name else "")
    else:
        label = q or "(none: London default)"
    return label + (f" tz={tz}" if tz else "")


def settings(r):
    parts = [f"days={r.get('days') or '-'}"]
    if r.get("rolling") not in (None, "0"):
        parts.append(f"rolling={r['rolling']}")
    if r.get("hours"):
        parts.append(f"hours={r['hours']}")
    return " ".join(parts)


def every(times):
    if len(times) < 2:
        return "-"
    mins = round(statistics.median(
        (b - a).total_seconds() / 60 for a, b in zip(times, times[1:])))
    return f"{mins}m" if mins < 60 else f"{mins // 60}h{mins % 60:02d}m"


def fmt(t):
    return t.strftime("%Y-%m-%d %H:%M")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--dir", default=DEFAULT_DIR, help=f"log directory (default {DEFAULT_DIR})")
    ap.add_argument("--since", help="only count requests on or after this date (YYYY-MM-DD, UTC)")
    ap.add_argument("--bots", action="store_true", help="include crawler traffic")
    args = ap.parse_args()

    since = (datetime.strptime(args.since, "%Y-%m-%d").replace(tzinfo=timezone.utc)
             if args.since else None)

    resolved = {}                                   # where_key -> last loc seen
    groups = collections.defaultdict(list)          # (where_key, client) -> records
    bots = 0
    for r in sorted(read_records(args.dir), key=lambda r: r["_t"]):
        if since and r["_t"] < since:
            continue
        if r.get("loc"):
            resolved[where_key(r)] = r["loc"]
        kind = client_kind(r.get("ua"))
        if kind == "bot" and not args.bots:
            bots += 1
            continue
        groups[(where_key(r), kind)].append(r)

    rows = []
    for (key, kind), recs in groups.items():
        times = [r["_t"] for r in recs]
        loc = resolved.get(key)
        errors = collections.Counter(r.get("status") for r in recs
                                     if r.get("status") not in (None, 200))
        last_miss = next((r for r in reversed(recs) if r.get("cache") == "miss"), None)
        if last_miss and last_miss.get("slots"):
            used = ",".join(map(str, last_miss["slots"]))
        elif last_miss:
            used = "rolling"
        else:
            used = "?"
        rows.append([
            where_label(key),
            f"{loc['name']} ({loc['lat']},{loc['lon']})" if loc else "?",
            kind, str(len(recs)), fmt(times[0]), fmt(times[-1]), every(times),
            settings(recs[-1]), used,
            " ".join(f"{s}x{n}" for s, n in sorted(errors.items())) or "-",
        ])
    rows.sort(key=lambda row: -int(row[3]))

    head = ["Location", "Resolves to", "Client", "Hits", "First (UTC)", "Last (UTC)",
            "Every", "Settings (latest)", "Slots used", "Errors"]
    widths = [max(len(c) for c in col) for col in zip(head, *rows)]
    for row in [head, ["-" * w for w in widths], *rows]:
        print("  ".join(c.ljust(w) for c, w in zip(row, widths)).rstrip())
    if bots:
        print(f"\n{bots} crawler request(s) not shown (--bots to include).")


if __name__ == "__main__":
    main()
