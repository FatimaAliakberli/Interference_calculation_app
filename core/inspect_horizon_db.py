#!/usr/bin/env python3
"""
Inspect YOUR horizon_grid.db for one station and show exactly what Step 5 / Step 8 will ingest.

   python inspect_horizon_db.py --db data_sources/horizon_grid.db --lat 40.4093 --lon 49.8671 \
          [--project .] [--freq 14.25 --p 0.01 --zone B --lb 150 --dtm 0 --dlm 0 --dc 0] [--png out.png]

   python inspect_horizon_db.py --make-demo-db demo.db       # builds a small fake DB (with a sea sector) to try the tool

What it reports
  1. DB metadata: search radius, radial step, azimuth increment, spacing, row count.
  2. Nearest grid point(s): true distance (km) - Step 5 only DISPLAYS it, it never rejects a far point.
  3. The profile Step 5 will use, with flags: SENTINEL (-90 / dist 0), NEG (< -5 deg), JUMP (> 15 deg change vs neighbour).
  4. How much the profile changes between the 4 nearest grid points (= error from using a grid point, not the station).
  5. (needs --project and --lb) what the Annex 1 model returns per azimuth WITH the value as stored vs with sentinels repaired.
"""
import argparse
import json
import math
import os
import sqlite3
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

def _import_local(name):
    """Import a sibling module whether the script is run from its own folder (python script.py)
    or from the project root (python -m core.script / core.<name> package layout).
    Only a genuinely missing sibling gets the friendly message; any other import error is shown as is."""
    import importlib
    for modname in (name, "core." + name):
        try:
            return importlib.import_module(modname)
        except ModuleNotFoundError as ex:
            if ex.name not in (name, "core", modname):
                raise                      # e.g. numpy missing INSIDE the module: show the real error
    sys.exit("Cannot import %s.py (looked in: %s). Keep hz_common.py and horizon_v2.py in the same folder as this script."
             % (name, HERE))

H = _import_local('hz_common')


def km_between(geod, lat1, lon1, lat2, lon2):
    return geod.inv(lon1, lat1, lon2, lat2)[2] / 1000.0


def make_demo_db(path, lat0=40.4093, lon0=49.8671):
    """Fake DB: 5 km grid, east side = Caspian (no rows there, like the real builder), -90 sentinels on coast rows."""
    if os.path.exists(path):
        os.remove(path)
    con = sqlite3.connect(path)
    cur = con.cursor()
    cur.execute("""CREATE TABLE horizon_profiles (id INTEGER PRIMARY KEY AUTOINCREMENT, row_idx INTEGER, col_idx INTEGER,
        lat REAL, lon REAL, station_alt REAL, max_distance_km REAL, step_km REAL, azimuth_increment INTEGER, profile_json TEXT)""")
    cur.execute("CREATE TABLE grid_meta (key TEXT PRIMARY KEY, value TEXT)")
    for k, v in (("spacing_km", 5.0), ("max_distance_km", 40.0), ("step_km", 1.0), ("azimuth_increment", 10)):
        cur.execute("INSERT INTO grid_meta VALUES (?,?)", (k, str(v)))
    dlat, dlon = H.km_to_deg(5.0, lat0)
    n = 0
    for i in range(-6, 7):
        for j in range(-8, 3):                           # columns j>2 would be sea -> not stored
            lat, lon = lat0 + i * dlat, lon0 + j * dlon
            prof = {}
            for az in range(0, 360, 10):
                if 40 <= az <= 140:                      # sea sector east: DEM has no data -> sentinel
                    prof[az] = {"elevation_angle": -90.0, "distance_km": 0.0}
                elif 250 <= az <= 330:                   # mountains west/north-west
                    prof[az] = {"elevation_angle": 4.0 + 0.02 * (az - 250), "distance_km": 12.0}
                else:
                    prof[az] = {"elevation_angle": 0.3, "distance_km": 3.0}
            cur.execute("INSERT INTO horizon_profiles (row_idx,col_idx,lat,lon,station_alt,max_distance_km,step_km,"
                        "azimuth_increment,profile_json) VALUES (?,?,?,?,?,?,?,?,?)",
                        (i, j, lat, lon, -28.0, 40.0, 1.0, 10, json.dumps(prof)))
            n += 1
    con.commit()
    con.close()
    print(f"demo DB written: {path} ({n} rows)")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db")
    ap.add_argument("--lat", type=float)
    ap.add_argument("--lon", type=float)
    ap.add_argument("--project", default=None)
    ap.add_argument("--freq", type=float, default=14.25)
    ap.add_argument("--p", type=float, default=0.01)
    ap.add_argument("--zone", default="B")
    ap.add_argument("--lb", type=float, default=None, help="Lb(p) in dB: enables the Annex 1 comparison")
    ap.add_argument("--dtm", type=float, default=0.0)
    ap.add_argument("--dlm", type=float, default=0.0)
    ap.add_argument("--dc", type=float, default=0.0)
    ap.add_argument("--sea-default-eps", type=float, default=0.0, help="eps_h used to REPAIR sentinels in the comparison")
    ap.add_argument("--png", default=None)
    ap.add_argument("--make-demo-db", default=None)
    a = ap.parse_args()

    if a.make_demo_db:
        make_demo_db(a.make_demo_db)
        if not a.db:
            return
    if not (a.db and a.lat is not None and a.lon is not None):
        ap.error("--db, --lat and --lon are required")

    geod, real = H.get_geod()
    con = sqlite3.connect(a.db)
    cur = con.cursor()

    print("=" * 78)
    print(f"DB: {a.db}   (WGS84 geodesic: {real})")
    try:
        meta = dict(cur.execute("SELECT key, value FROM grid_meta").fetchall())
        print("grid_meta:", meta)
    except Exception as ex:
        meta = {}
        print("grid_meta: not readable:", ex)
    n_rows = cur.execute("SELECT COUNT(*) FROM horizon_profiles").fetchone()[0]
    dist_params = cur.execute("SELECT DISTINCT max_distance_km, step_km, azimuth_increment FROM horizon_profiles").fetchall()
    print(f"rows: {n_rows}   (max_distance_km, step_km, azimuth_increment) = {dist_params}")
    for md, st, inc in dist_params:
        if md is not None and md < 80:
            print(f"  ! search radius {md:g} km: mountains beyond {md:g} km are invisible (Greater Caucasus etc.). Test B in test_horizon_synthetic.py.")
        if st is not None and st >= 1.0:
            print(f"  ! radial step {st:g} km: obstacles closer than {st:g} km are skipped and thin ones can fall between samples (test G).")
        if inc is not None and inc >= 10:
            print(f"  ! azimuth increment {inc} deg: narrow ridges between {inc}-degree bins are missed, and Step 5 uses only {360 // inc} azimuths.")

    rows = cur.execute("SELECT id, lat, lon, station_alt FROM horizon_profiles").fetchall()
    ranked = sorted(((km_between(geod, a.lat, a.lon, r[1], r[2]), r) for r in rows), key=lambda t: t[0])
    print("\n--- nearest grid points (true geodesic km) ---")
    for dkm, r in ranked[:5]:
        print(f"  id={r[0]:6d}  {r[1]:.5f}N {r[2]:.5f}E  alt={r[3]:8.2f} m   {dkm:6.2f} km away")
    d0 = ranked[0][0]
    spacing = float(meta.get("spacing_km", 5.0))
    if d0 > 0.5 * spacing:
        print(f"  ! nearest point is {d0:.2f} km away (> half of the {spacing:g} km spacing). Step 5 only DISPLAYS this; it never rejects it.")
    # octant coverage: empty octants around the station = sea / outside DEM, grid rows are missing there
    octs = [0] * 8
    for dkm, r in ranked:
        if dkm <= 15:
            az = geod.inv(a.lon, a.lat, r[2], r[1])[0] % 360
            octs[int(((az + 22.5) % 360) // 45)] += 1
    names = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"]
    print("  grid rows within 15 km by direction: " + "  ".join(f"{n}:{c}" for n, c in zip(names, octs)))
    for n, c in zip(names, octs):
        if c == 0:
            print(f"  ! no grid rows to the {n}: the builder skipped them (sea / no DEM). Profiles from the nearest row may still look at that sea.")

    rec = cur.execute("SELECT lat, lon, station_alt, max_distance_km, step_km, azimuth_increment, profile_json "
                      "FROM horizon_profiles WHERE id=?", (ranked[0][1][0],)).fetchone()
    prof = {int(k): v for k, v in json.loads(rec[6]).items()}
    azs = sorted(prof)
    print(f"\n--- profile Step 5 will use (grid point alt {rec[2]:.1f} m) ---")
    print(f"{'az':>4} {'eps_h':>9} {'dist_km':>8}  flags")
    n_sent = n_neg = n_jump = 0
    for i, az in enumerate(azs):
        e, d = prof[az]["elevation_angle"], prof[az]["distance_km"]
        flags = []
        if e <= -89.0 or d == 0.0:
            flags.append("SENTINEL"); n_sent += 1
        elif e < -5.0:
            flags.append("NEG"); n_neg += 1
        e_prev = prof[azs[i - 1]]["elevation_angle"]
        if abs(e - e_prev) > 15.0:
            flags.append("JUMP"); n_jump += 1
        print(f"{az:4d} {e:9.3f} {d:8.2f}  {' '.join(flags)}")
    print(f"\nSENTINEL(-90/dist 0): {n_sent}   NEG(< -5 deg): {n_neg}   JUMPS(>15 deg vs previous bin): {n_jump}   of {len(azs)} azimuths")
    if n_sent:
        print("  -> these azimuths feed eps_h=-90 into Step 5 / Step 8 (see report section 4.2).")

    # neighbour sensitivity
    print("\n--- how much does the profile change between the 4 nearest grid points? ---")
    profs = []
    for dkm, r in ranked[:4]:
        pj = cur.execute("SELECT profile_json FROM horizon_profiles WHERE id=?", (r[0],)).fetchone()[0]
        profs.append({int(k): v["elevation_angle"] for k, v in json.loads(pj).items()})
    spread = {az: max(p[az] for p in profs if az in p) - min(p[az] for p in profs if az in p) for az in azs}
    worst = sorted(spread.items(), key=lambda t: -t[1])[:5]
    print("  largest spread of eps_h over those 4 points (deg): " + ", ".join(f"az{az}:{v:.1f}" for az, v in worst))
    print("  (a large spread means the exact station position matters; the DB gives you the nearest grid point only)")

    # propagation comparison
    if a.lb is not None:
        root = a.project or H.find_project(HERE)
        sys.path.insert(0, root)
        from core import propagation_calculator as P
        print(f"\n--- Annex 1 mode (1) per azimuth: Lb(p)={a.lb} dB, f={a.freq} GHz, p={a.p}%, zone {a.zone}, "
              f"dtm/dlm/dc={a.dtm:g}/{a.dlm:g}/{a.dc:g} ---")
        print(f"{'az':>4} {'eps_h':>8} | {'Ah':>7} {'A2':>9} {'km as stored':>13} | {'eps used':>8} {'km repaired':>12}  note")
        out_az, out_a, out_b = [], [], []
        lat = a.lat
        for az in azs:
            e, d = prof[az]["elevation_angle"], prof[az]["distance_km"]
            dd = d if d else 0.5
            try:
                ra = P.run_mode1_790_60000(a.lb, a.freq, a.p, a.zone, e, dd, lat, None, a.dtm, a.dlm, a.dc, True, 0.0, 1.0)
                ka = ra["required_distance_km"]; ah = ra["Ah"]; a2 = ra["A2"]
            except Exception as ex:
                ka, ah, a2 = float("nan"), float("nan"), float("nan")
            bad = (e <= -89.0 or d == 0.0)
            e2, d2 = (a.sea_default_eps, 0.5) if bad else (e, d)
            try:
                kb = P.run_mode1_790_60000(a.lb, a.freq, a.p, a.zone, e2, d2, lat, None, a.dtm, a.dlm, a.dc, True, 0.0, 1.0)["required_distance_km"]
            except Exception:
                kb = float("nan")
            note = "<< sentinel changes the contour by %+.0f km" % (ka - kb) if bad else ""
            print(f"{az:4d} {e:8.2f} | {ah:7.2f} {a2:9.1f} {ka:13.1f} | {e2:8.2f} {kb:12.1f}  {note}")
            out_az.append(az); out_a.append(ka); out_b.append(kb)
        if a.png:
            try:
                import matplotlib
                matplotlib.use("Agg")
                import matplotlib.pyplot as plt
                import numpy as np
                fig = plt.figure(figsize=(9, 4.4))
                ax = fig.add_subplot(1, 2, 1, projection="polar")
                ax.set_theta_zero_location("N"); ax.set_theta_direction(-1)
                th = np.radians(out_az + [out_az[0]])
                ax.plot(th, out_a + [out_a[0]], color="#c0392b", label="as stored")
                ax.plot(th, out_b + [out_b[0]], color="#1f6fb2", label="sentinels repaired")
                ax.set_title("required distance (km)"); ax.legend(loc="lower left", fontsize=7)
                ax2 = fig.add_subplot(1, 2, 2)
                ax2.plot(azs, [prof[z]["elevation_angle"] for z in azs], "o-", color="#2e8b57")
                ax2.axhline(0, color="k", lw=.5); ax2.set_xlabel("azimuth"); ax2.set_ylabel("eps_h (deg) as stored")
                ax2.set_title("horizon profile Step 5 reads")
                fig.tight_layout(); fig.savefig(a.png, dpi=130)
                print(f"\nplot saved: {a.png}")
            except Exception as ex:
                print("plot failed:", ex)
    con.close()


if __name__ == "__main__":
    main()
