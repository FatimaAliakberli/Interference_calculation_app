#!/usr/bin/env python3
"""
Whole-database health scan for horizon_grid.db (no station needed, ~1 min for 30k rows).

   python scan_db.py --db ..\\data_sources\\horizon_grid.db [--lat 40.4093 --lon 49.8671 --radius 15]

Reports
  * rows / azimuth entries with the (-90, 0) sentinel, other very negative angles, and implausible values
  * how SEA is encoded: station_alt distribution (many rows at exactly 0 or below 0 = the DEM has valid water cells)
  * how 'flat' the profiles are (share of entries with |eps_h| < 0.3 deg) - noise-level horizons
  * with --lat/--lon: the same numbers for the rows within --radius km of the station
"""
import argparse
import json
import math
import sqlite3
from collections import Counter

ap = argparse.ArgumentParser()
ap.add_argument("--db", required=True)
ap.add_argument("--lat", type=float)
ap.add_argument("--lon", type=float)
ap.add_argument("--radius", type=float, default=15.0)
a = ap.parse_args()

con = sqlite3.connect(a.db)
cur = con.cursor()


def km(lat1, lon1, lat2, lon2):
    p1, p2 = math.radians(lat1), math.radians(lat2)
    h = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    return 2 * 6371.0088 * math.asin(min(1, math.sqrt(h)))


def scan(rows, label):
    n_rows = n_entries = 0
    sent_rows = sent_entries = very_neg = implaus = flat = pos_big = 0
    alts, eps_all = [], []
    per_row_sent = []
    for rid, lat, lon, alt, pj in rows:
        prof = json.loads(pj)
        n_rows += 1
        alts.append(alt)
        s_here = 0
        for az, v in prof.items():
            e, d = v["elevation_angle"], v["distance_km"]
            n_entries += 1
            eps_all.append(e)
            if e <= -89.0 or d == 0:
                sent_entries += 1; s_here += 1
            elif e < -5:
                very_neg += 1
            if abs(e) > 60:
                implaus += 1
            if abs(e) < 0.3:
                flat += 1
            if e > 5:
                pos_big += 1
        if s_here:
            sent_rows += 1
            per_row_sent.append((s_here, rid, lat, lon, alt))
    print(f"\n=== {label}: {n_rows} rows, {n_entries} azimuth entries")
    if not n_rows:
        return
    print(f"  sentinel (-90 / dist 0)    : {sent_entries:7d} entries in {sent_rows} rows ({100 * sent_entries / n_entries:.2f}%)")
    print(f"  other eps_h < -5 deg       : {very_neg:7d} ({100 * very_neg / n_entries:.2f}%)")
    print(f"  |eps_h| > 60 deg           : {implaus:7d}")
    print(f"  |eps_h| < 0.3 deg (noise)  : {100 * flat / n_entries:6.1f}% of entries")
    print(f"  eps_h > 5 deg (real relief): {100 * pos_big / n_entries:6.2f}% of entries")
    alts_sorted = sorted(alts)
    q = lambda f: alts_sorted[int(f * (len(alts_sorted) - 1))]
    print(f"  grid-point altitude (m)    : min {alts_sorted[0]:.0f}  p10 {q(.1):.0f}  median {q(.5):.0f}  p90 {q(.9):.0f}  max {alts_sorted[-1]:.0f}")
    c = Counter(round(x) for x in alts)
    print(f"  rows with altitude exactly 0: {c.get(0, 0)}   below 0: {sum(1 for x in alts if x < 0)}   below -20: {sum(1 for x in alts if x < -20)}")
    if per_row_sent:
        per_row_sent.sort(reverse=True)
        print("  worst rows (sentinel count, id, lat, lon, alt):", per_row_sent[:3])


rows_all = cur.execute("SELECT id, lat, lon, station_alt, profile_json FROM horizon_profiles").fetchall()
scan(rows_all, "WHOLE DATABASE")
if a.lat is not None and a.lon is not None:
    near = [r for r in rows_all if km(a.lat, a.lon, r[1], r[2]) <= a.radius]
    scan(near, f"rows within {a.radius:g} km of the station")
print("\nHow to read: sentinels = 0 and many noise-level profiles means the problem is NOT a -90 value; look at how tiny eps_h values "
      "drive Ah and the required distance (see the report/answer), at the DEM/station altitude mismatch, and at Step 5's own CSV.")
