#!/usr/bin/env python3
"""
download_dem_tiles.py - download Copernicus GLO-90 DEM tiles (90 m, free, no login, ~3-6 MB each)
for the area your app uses, into the folder  tiles/ .

  python download_dem_tiles.py                 -> lat 35..44, lon 41..57 (your current DEM extent)
  python download_dem_tiles.py --lat 36 44 --lon 43 56
  python download_dem_tiles.py --dry-run       -> only print the URLs

Tiles that are pure sea do not exist on the server (HTTP 404): they are skipped, that is normal
(the Caspian interior). build_dem.py writes those cells as 0 m.
Run it from the project root, then:
  python build_dem.py --out data_sources\\azerbaijan_dem_16bit.tif tiles\\*.tif
"""
import argparse, os, sys, urllib.request, urllib.error
from concurrent.futures import ThreadPoolExecutor

BASE = "https://copernicus-dem-90m.s3.amazonaws.com"

def tile_name(lat, lon):
    ns = "N" if lat >= 0 else "S"
    ew = "E" if lon >= 0 else "W"
    return f"Copernicus_DSM_COG_30_{ns}{abs(lat):02d}_00_{ew}{abs(lon):03d}_00_DEM"

def fetch(job):
    name, out_dir = job
    dest = os.path.join(out_dir, name + ".tif")
    if os.path.isfile(dest) and os.path.getsize(dest) > 1000:
        return name, "exists"
    url = f"{BASE}/{name}/{name}.tif"
    try:
        with urllib.request.urlopen(url, timeout=60) as r, open(dest + ".part", "wb") as fh:
            fh.write(r.read())
        os.replace(dest + ".part", dest)
        return name, "ok"
    except urllib.error.HTTPError as e:
        return name, "no tile (sea?)" if e.code in (403, 404) else f"HTTP {e.code}"
    except Exception as e:                       # noqa: BLE001
        return name, f"ERROR {e}"

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--lat", type=int, nargs=2, default=(35, 44), metavar=("S", "N"))
    ap.add_argument("--lon", type=int, nargs=2, default=(41, 57), metavar=("W", "E"))
    ap.add_argument("--out", default="tiles")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    jobs = [(tile_name(la, lo), a.out) for la in range(a.lat[0], a.lat[1]) for lo in range(a.lon[0], a.lon[1])]
    print(f"{len(jobs)} tiles, lat {a.lat[0]}..{a.lat[1]}  lon {a.lon[0]}..{a.lon[1]}")
    if a.dry_run:
        for n, _ in jobs[:5]:
            print(f"  {BASE}/{n}/{n}.tif")
        print("  ...")
        return
    os.makedirs(a.out, exist_ok=True)
    got = 0
    with ThreadPoolExecutor(6) as ex:
        for name, status in ex.map(fetch, jobs):
            got += status in ("ok", "exists")
            if status not in ("ok", "exists"):
                print(f"  {name}: {status}")
    print(f"\n{got} tiles available in {os.path.abspath(a.out)}")
    if got == 0:
        print("Nothing downloaded: check your internet/proxy, or download tiles manually (see build_dem.py).")

if __name__ == "__main__":
    main()