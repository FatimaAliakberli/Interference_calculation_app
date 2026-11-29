#!/usr/bin/env python
"""
build_exe.py - build LinkBudgetCalculator.exe (PyInstaller) from this project.

Put this file in the project root (next to desktop_app.py), activate your venv, then:

    python build_exe.py                # normal build  -> dist/LinkBudgetCalculator/  (+ .zip to share)
    python build_exe.py --console      # same, but with a console window (for debugging)
    python build_exe.py --onefile      # ONE exe file (slower start-up, see notes)
    python build_exe.py --dry-run      # only run the checks and print the PyInstaller command

What it does
  1. Checks the project: desktop_app.py has freeze_support(), data_sources/ is complete.
  2. Creates ui/static/web_assets (offline Leaflet/Bootstrap files) and the DEM hillshade
     if they are missing (needs internet only for web_assets, only once).
  3. Runs PyInstaller with every library / data folder this project needs.
  4. Writes a short README next to the exe and zips the folder for sharing.

IMPORTANT: PyInstaller builds for the OS it runs on. Run this on Windows to get a Windows .exe.
The venv is only needed to BUILD. The finished folder contains its own Python and libraries.
"""
from __future__ import annotations

import argparse
import importlib.util
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

APP_NAME = "LinkBudgetCalculator"
ENTRY = "desktop_app.py"
ROOT = Path(__file__).resolve().parent
SEP = os.pathsep  # ';' on Windows (the separator PyInstaller expects in --add-data)

# --- data the app reads at run time (see get_resource_path(...) calls in the code) ---------------
DATA_DIR = ROOT / "data_sources"
REQUIRED_DATA = [
    "azerbaijan_dem_16bit.tif",                    # core/map_visualization.py, ui/state.py
    "horizon_grid.db",                       # ui/left_pane.py, ui/step5_pane.py
]
# Countries layer: path_composition accepts .shp OR .geojson; country_borders only uses the
# .geojson and otherwise downloads a 110m copy at run time (needs internet) -> warning only.
COUNTRIES_GEOJSON = "ne_10m_admin_0_countries.geojson"
COUNTRIES_SHP = "ne_10m_admin_0_countries.shp"
COASTLINE = "ne_10m_coastline.shp"           # searched recursively under data_sources/
GENERATED = ["dem_hillshade.png", "dem_bounds.json"]   # made by tools/prepare_dem_overlay.py
WEB_ASSETS = ROOT / "ui" / "static" / "web_assets"     # made by tools/fetch_web_assets.py

# --- libraries: only the ones that are really installed are passed to PyInstaller ----------------
# --collect-all = code + data files + DLLs + metadata (needed for GDAL/PROJ data, templates, JS...)
COLLECT_ALL = [
    "nicegui", "webview", "clr_loader", "pythonnet",
    "folium", "branca", "xyzservices",
    "rasterio", "pyproj", "shapely", "geopandas", "pyogrio", "fiona",
    "access_parser", "matplotlib", "PIL", "numpy", "scipy", "pandas", "openpyxl",
]
COLLECT_SUBMODULES = ["uvicorn", "engineio", "socketio", "websockets", "matplotlib.backends"]

# Modules imported lazily / inside try-except / by name - listed so PyInstaller never misses them.
HIDDEN = [
    "core.app_paths", "core.calculations", "core.country_borders", "core.horizon_core",
    "core.itu_import", "core.map_visualization", "core.path_composition",
    "core.Pr_calculations", "core.propagation_calculator", "core.query_horizon",
    "core.radio_climatic_zone", "core.rain_zone", "core.tables_data", "core.terrain_diffraction",
    "ui.left_pane", "ui.middle_pane", "ui.right_pane", "ui.state", "ui.navigation",
    "ui.step3_pane", "ui.step5_pane",
    "shapefile", "sqlite3", "pyodbc", "PIL", "scipy.special", "scipy.spatial",
]
# Old Streamlit code is not used by the desktop app; leaving it out saves hundreds of MB.
EXCLUDES = ["streamlit", "IPython", "jupyter", "notebook", "pytest"]


def have(mod: str) -> bool:
    try:
        return importlib.util.find_spec(mod) is not None
    except (ImportError, ValueError):
        return False


def run(cmd: list[str]) -> int:
    print("\n>", " ".join(f'"{c}"' if " " in c else c for c in cmd), "\n", flush=True)
    return subprocess.call(cmd, cwd=ROOT)


# ------------------------------------------------------------------------------------------------
def check_project(dry: bool) -> bool:
    ok = True
    if not (ROOT / ENTRY).is_file():
        print(f"ERROR: {ENTRY} not found next to build_exe.py ({ROOT}).")
        return False

    if sys.platform != "win32":
        print("WARNING: you are not on Windows - this will NOT produce a Windows .exe.")

    # 1) freeze_support: without it a frozen NiceGUI native app opens window after window.
    src = (ROOT / ENTRY).read_text(encoding="utf-8", errors="ignore")
    if not re.search(r"^\s*(multiprocessing\.freeze_support|freeze_support)\(\)", src, re.M):
        ok = False
        print(
            "\nERROR: desktop_app.py does not call multiprocessing.freeze_support().\n"
            "       Add these two lines near the top of desktop_app.py, right after the line\n"
            "       'import logging' / before 'from core.app_paths import ...':\n\n"
            "           import multiprocessing\n"
            "           multiprocessing.freeze_support()\n"
        )

    # 2) ui/ has no __init__.py (namespace package) - add an empty one so PyInstaller packs it safely.
    init = ROOT / "ui" / "__init__.py"
    if not init.exists() and not dry:
        init.write_text("", encoding="utf-8")
        print("Created empty ui/__init__.py")

    # 3) data_sources
    if not DATA_DIR.is_dir():
        ok = False
        print(f"\nERROR: folder not found: {DATA_DIR}\n"
              "       Copy your 'data_sources' folder into the project root (next to desktop_app.py).")
    else:
        for name in REQUIRED_DATA:
            if not (DATA_DIR / name).is_file():
                ok = False
                print(f"ERROR: missing data file  data_sources/{name}")
        has_geojson = any(p.name.lower() == COUNTRIES_GEOJSON for p in DATA_DIR.rglob("*"))
        has_shp = any(p.name.lower() == COUNTRIES_SHP for p in DATA_DIR.rglob("*"))
        if not has_geojson and not has_shp:
            ok = False
            print(f"ERROR: neither {COUNTRIES_SHP} nor {COUNTRIES_GEOJSON} found under data_sources/ "
                  "(needed for the land/sea path calculation).")
        elif not has_geojson:
            print(f"WARNING: data_sources/{COUNTRIES_GEOJSON} not found. The border-distance (I/N) "
                  "feature will download a countries file from the internet when used, "
                  "or ask for manual entry when offline.")
        coast = [p for p in DATA_DIR.rglob("*") if p.name.lower() == COASTLINE]
        if not coast:
            ok = False
            print(f"ERROR: {COASTLINE} not found anywhere under data_sources/ "
                  "(copy the whole ne_10m_coastline folder: .shp .shx .dbf .prj .cpg)")
        else:
            for ext in (".shx", ".dbf"):
                if not coast[0].with_suffix(ext).is_file():
                    ok = False
                    print(f"ERROR: {coast[0].with_suffix(ext).name} is missing next to {COASTLINE}")

    # 4) generated assets (only try to create them when the inputs are there)
    if DATA_DIR.is_dir() and (DATA_DIR / "azerbaijan_dem_16bit.tif").is_file():
        if not all((DATA_DIR / g).is_file() for g in GENERATED):
            print("\nHillshade files missing -> running tools/prepare_dem_overlay.py")
            if not dry and run([sys.executable, "tools/prepare_dem_overlay.py"]) != 0:
                print("WARNING: could not build the hillshade (the map still works without it).")
    if not all((WEB_ASSETS / f).is_file() for f in ("leaflet/leaflet.js", "jquery/jquery.min.js")):
        print("\nOffline web assets missing -> running tools/fetch_web_assets.py (needs internet)")
        if not dry and run([sys.executable, "tools/fetch_web_assets.py"]) != 0:
            ok = False
            print("ERROR: could not download all web assets. Connect to the internet and retry, or "
                  "download the failed file(s) by hand into ui/static/web_assets/ (same sub-folder).")
    return ok


# ------------------------------------------------------------------------------------------------
def build_command(args) -> list[str]:
    cmd = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--noupx",
           "--name", APP_NAME,
           "--onefile" if args.onefile else "--onedir",
           "--paths", str(ROOT)]
    if not args.console:
        cmd.append("--windowed")
    icon = ROOT / "app.ico"
    if icon.is_file():
        cmd += ["--icon", str(icon)]

    # read-only data that get_resource_path() looks up (lands in sys._MEIPASS/<dest>)
    cmd += ["--add-data", f"{DATA_DIR}{SEP}data_sources"]
    if WEB_ASSETS.is_dir():
        cmd += ["--add-data", f"{WEB_ASSETS}{SEP}ui/static/web_assets"]

    for pkg in COLLECT_ALL:
        if have(pkg):
            cmd += ["--collect-all", pkg]
    for pkg in COLLECT_SUBMODULES:
        if have(pkg.split(".")[0]):
            cmd += ["--collect-submodules", pkg]
    for mod in HIDDEN:
        if mod.split(".")[0] in {"core", "ui"} or have(mod.split(".")[0]):
            cmd += ["--hidden-import", mod]
    for mod in EXCLUDES:
        cmd += ["--exclude-module", mod]

    cmd.append(ENTRY)
    return cmd


README = """\
Link Budget Calculator - how to run
===================================
1. Unzip the WHOLE folder (do not move the .exe out of it).
2. Double-click  {name}.exe
   - Windows 10/11, 64-bit. No Python or other installation needed.
   - If Windows says "Windows protected your PC": click "More info" -> "Run anyway"
     (the program is not code-signed). If the window stays blank, install the free
     "Microsoft Edge WebView2 Runtime" from Microsoft and start again.
3. Your work is autosaved to  %LOCALAPPDATA%\\{name}\\autosave.json
   Log file for problems:    %LOCALAPPDATA%\\{name}\\logs\\app.log
"""


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--onefile", action="store_true", help="single .exe (slower start, big temp extraction)")
    ap.add_argument("--console", action="store_true", help="show a console window (debugging)")
    ap.add_argument("--no-zip", action="store_true", help="do not create the .zip for sharing")
    ap.add_argument("--dry-run", action="store_true", help="check + print the command, do not build")
    args = ap.parse_args()

    if not have("PyInstaller"):
        print("PyInstaller is not installed in this environment. Run:  pip install pyinstaller")
        return 1

    ok = check_project(args.dry_run)
    cmd = build_command(args)
    if args.dry_run:
        print("\nPyInstaller command that would be run:\n\n" + " ^\n  ".join(
            f'"{c}"' if " " in c else c for c in cmd))
        print("\n(dry run) checks " + ("passed." if ok else "FAILED - fix the errors above."))
        return 0 if ok else 1
    if not ok:
        print("\nFix the errors above, then run build_exe.py again.")
        return 1

    if run(cmd) != 0:
        print("\nBUILD FAILED - see the messages above.")
        return 1

    dist = ROOT / "dist"
    if args.onefile:
        out = dist / f"{APP_NAME}.exe"
        print(f"\nDONE: {out}")
        return 0

    out = dist / APP_NAME
    (out / "README.txt").write_text(README.format(name=APP_NAME), encoding="utf-8")
    print(f"\nDONE: {out / (APP_NAME + '.exe')}")
    if not args.no_zip:
        z = shutil.make_archive(str(dist / f"{APP_NAME}_share"), "zip", dist, APP_NAME)
        print(f"Zip to send to your supervisor: {z}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())