# Earth Station Coordination Tool

**Coordination contour and border interference check for an earth station, following ITU Radio Regulations Appendix 7.**

A desktop application (Python + NiceGUI; the window is titled *Interference Calculator*). Give it an ITU station filing, or type the station in by hand. It returns:

1. the **coordination contour**: the required coordination distance for every azimuth, using AP7 propagation mode 1 (great circle) and mode 2 (rain scatter);
2. a **border check**: does the contour reach a foreign country, and if so, is the interference at that border above the tolerable limit (I/N)?
3. an optional **terrain-diffraction recheck** (ITU-R P.526) of every azimuth that fails, and a **mitigation** panel that shows what would fix it.

![Contour of the example station BAKU at 6.2875 GHz](docs/images/map_contour_baku.png)

> A worked example with real numbers for the station BAKU is in **[EXAMPLE_USAGE.md](EXAMPLE_USAGE.md)**. A technical report for ITU readers (method, comparison with the BR GIBC calculation, formulas in calculation order) is in **[docs/](docs/)**.

---

## Contents

1. [What makes this tool different](#1-what-makes-this-tool-different)
2. [How a calculation runs](#2-how-a-calculation-runs)
3. [Get it running](#3-get-it-running)
4. [Data files](#4-data-files)
5. [Using the application](#5-using-the-application)
6. [What you get out](#6-what-you-get-out)
7. [Defaults you should know about](#7-defaults-you-should-know-about)
8. [Headless runs and tests](#8-headless-runs-and-tests)
9. [Project layout](#9-project-layout)
10. [Troubleshooting](#10-troubleshooting)
11. [Scope and status](#11-scope-and-status)

---

## 1. What makes this tool different

The core of the tool is the standard AP7 procedure: `Lb(p) = Pt + Gt(α) + Gr − Pr(p)`, then Annex 1 (mode 1) and Annex 2 (mode 2) searched azimuth by azimuth, and the contour is `max(mode 1, mode 2)`. What the tool adds around that core:

| Topic | How the tool handles it |
|---|---|
| **Inputs from the filing** | Reads the ITU `.mdb` directly: position, satellite longitude, Gmax, operating sector, every frequency group, the filing's own bandwidth and its maximum power density (`emiss.pwr_ds_max`). |
| **Terrain** | The horizon elevation εh and horizon distance dh are computed **at the exact station from a DEM** (100 km radius, a sample every 0.5 km, every 5°). Nothing is snapped to a pre-computed grid. |
| **Path composition** | dtm, dlm, dc, the land fraction and the cold-sea (Caspian) case are **measured along every azimuth** from land / coastline GIS data. |
| **Table row consistency** | Gr, Pr(p), Te, B **and the time percentage p** all come from the same Appendix 7 table row (Tables 7, 8, 9; analogue or digital row), so they can never disagree. |
| **Gt models** | Filed-pointing geometry (Eq. 84–97, the default), Case 1, Case 2, a manual value, or an *operating-sector what-if* where the dish may point anywhere on the geostationary arc inside the filed sector. |
| **Mode 2 geometry** | The rain-scatter circle is placed with the Eq. 83 offset towards the satellite when the satellite direction is unique. |
| **Border analysis** | Ray-casts to every foreign border (home country excluded), evaluates I/N there with the same propagation model as the contour, and lists the affected administrations. |
| **Terrain recheck** | A knife-edge diffraction loss (ITU-R P.526) over the DEM profile, including Earth curvature, for azimuths that fail. |
| **Multi-frequency** | Every frequency group of a filing is kept; the whole chain is run once per selected frequency. |
| **Traceability** | Each per-azimuth result carries its inputs (εh, dh, Gt, φ, dtm, dlm, dc, Ah, iterations, stop reason). CSV, PNG and map exports are one click. |

---

## 2. How a calculation runs

```mermaid
flowchart TD
    S0["Step 0 · Import filing (.mdb)<br/>position, Gmax, satellite, f, power, bandwidth"] --> S1
    S1["Step 1 · Gt(α)<br/>Eq. 84–97"] --> S4
    S2["Step 2 · Pt<br/>density + 10·log10 B"] --> S4
    S3["Step 3 · Gr, Pr(p), Te, B, p<br/>one Table 7/8/9 row"] --> S4
    S4["Step 4 · Lb(p) = Pt + Gt + Gr − Pr(p)"] --> S5
    S5["Step 5 · Distance per azimuth<br/>horizon (DEM) · path composition (GIS)<br/>Mode 1 Annex 1 · Mode 2 Annex 2"] --> S6
    S6["Step 6 · Contour = max(mode 1, mode 2)<br/>polar plot · map · CSV"] --> S7
    S7["Step 7 · Border distance and I/N<br/>vs limit Pr(p) − N"] --> S8
    S8["Step 8 · Diffraction recheck<br/>(FAIL azimuths only)"] --> S9
    S9["Step 9 · Mitigation<br/>Pt · satellite longitude · diameter"]
```

Steps 1–5 are the tracker on the left of the window; contour, border analysis, diffraction recheck and mitigation are in the right pane; the map is in the middle. The full list of formulas in calculation order is in the technical report (`docs/`).

![Workflow: reference procedure and this application](docs/images/fig_workflow_comparison.png)

---

## 3. Get it running

### Option A: the ready-made Windows `.exe`

1. Download the folder from <https://adauniversity-my.sharepoint.com/:f:/g/personal/falakbarli20508_ada_edu_az/IgDqEzm_156UTpXL2f5wGuEOAbdObSq-qvW2-cJ8Jk8UD8k?e=VtXUqM>.
2. Unzip the **whole** folder and double-click `InterferenceCalculator.exe`.
3. *Windows protected your PC* appears because the exe is not code-signed: **More info → Run anyway**.
4. Blank window? Install the free *Microsoft Edge WebView2 Runtime* and start again.

### Option B: run from source

**You need:** Windows 10/11 64-bit, **Python 3.12 (64-bit)** with *Add python.exe to PATH* ticked, an internet connection for the one-time setup, and Microsoft Edge WebView2 Runtime (already on Windows 11 and most Windows 10 PCs).

```powershell
git clone <REPOSITORY-URL>
cd <REPOSITORY-FOLDER>

python -m venv venv
.\venv\Scripts\Activate.ps1          # cmd: venv\Scripts\activate.bat
python -m pip install --upgrade pip
pip install -r requirements.txt

# put the data files in data_sources\  (section 4), then:
python desktop_app.py
```

If PowerShell says *running scripts is disabled*: `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`.

Next time only the last two lines are needed: activate the venv, then `python desktop_app.py`.

**Offline map files** (only if `ui/static/web_assets/` is missing): `python tools/fetch_web_assets.py`. If one file fails with `CERTIFICATE_VERIFY_FAILED` (usually jQuery), download it by hand:

```powershell
New-Item -ItemType Directory -Force ui\static\web_assets\jquery
Invoke-WebRequest https://cdn.jsdelivr.net/npm/jquery@3.7.1/dist/jquery.min.js -OutFile ui\static\web_assets\jquery\jquery.min.js
```

**Relief overlay** (only if `dem_hillshade.png` / `dem_bounds.json` are missing): `python tools/prepare_dem_overlay.py`.

---

## 4. Data files

The program reads these from a folder named exactly `data_sources/`, next to `desktop_app.py`. The folder is not part of the repository.
Download: <https://adauniversity-my.sharepoint.com/:f:/g/personal/falakbarli20508_ada_edu_az/IgD888f7ZCTqRqmHi3Rv_QpPAY934Oev9YHPFeEVl_VUFaQ?e=mvBYsj>

| File | Used for |
|---|---|
| `azerbaijan_dem_16bit.tif` | Elevation model (EPSG:4326, metres): horizon at the station, terrain-diffraction profile, map relief. Override the path with the environment variable `LBC_DEM_PATH` or in the Terrain-diffraction panel. |
| `ne_10m_admin_0_countries.shp` (+ `.shx .dbf .prj .cpg`) | Country polygons: land/water for path composition and the foreign-border search. A `.geojson` copy is used only if the `.shp` is absent. |
| `ne_10m_coastline/ne_10m_coastline.shp` (+ sidecar files) | Coastline: distance to the coast (dc), coastal/inland split (dlm), radio-climatic zone A1/A2. |
| `R001.TXT` | ITU-R P.837-8 R0.01 map (0.125° grid) → rain zone A–Q for mode 2. |
| `ITU_Coordination_Distance_Parameters.xlsx` | Appendix 7 Tables 7a–7c, 8a–8d, 9a–9b (Gr, Pr(p), Te, B, p0, n, p). |
| `dem_hillshade.png`, `dem_bounds.json` | Map relief overlay (generated by `tools/prepare_dem_overlay.py`). |

> `horizon_grid.db` is **no longer used**: the horizon profile is computed straight from the DEM for the station you are studying.

Need a different DEM? `download_dem_tiles.py` fetches Copernicus tiles, `build_dem.py` merges them into one 16-bit GeoTIFF, `check_dem.py` tells you whether the result looks like real metres.

---

## 5. Using the application

A typical run takes a couple of minutes. Every step turns green in the tracker when it is complete.

| # | Step | What you do | What you read |
|---|---|---|---|
| 0 | **Import** | Load the ITU `.mdb`, pick the station. | Import message: coordinates, operating sector, satellite longitude, Gmax, groups, bandwidth, power density, beams, D/λ. |
| 1 | **Gt** | Choose the Gt model; press *Auto-calculate α and εh from coordinates* if you want a single-direction check. | Satellite azimuth/elevation, D/λ, φ, Gt. |
| 2 | **Pt** | Check the transmit power. With a power density in the filing, Pt = density + 10·log10(B victim). | Pt in dBW and the bandwidth factor card. |
| 3 | **Victim** | Pick the victim beam / table row (analogue, digital or worst case). | Gr, Pr(p), Te, B and the time percentage p. |
| 4 | **Lb(p)** | Nothing to do. | The required basic transmission loss. |
| 5 | **Distance** | Open *Propagation Parameters*, press **Compute horizon profile**, check zone / rain zone / path composition, press **Calculate coordination distance**. | Mode 1 per azimuth, mode 2 distance dr, the frequency summary. |
| 6 | **Contour** | Look at the polar plot and the map. | Final contour, operating-sector overlay, *Download CSV / PNG*. |
| 7 | **Border** | Choose the home country, optionally a manual I/N limit, press **Analyze borders**. | Per-azimuth table, *affected administrations*, border CSV. |
| 8 | **Terrain** | *Check DEM*; tick the diffraction recheck; set antenna heights and DEM samples (50–500). | Knife-edge ν, h, loss, adjusted I/N; DEM diagnostics. |
| 9 | **Mitigation** | Only shown when a FAIL remains: release a slider (Pt, satellite longitude, diameter). | Re-computed contour and table. |

**Border status per azimuth**

| Status | Meaning |
|---|---|
| `No border found` | The ray never meets a foreign country within 2000 km. |
| `No overlap` | The contour ends before the border (`required_km ≤ border_km`). |
| `PASS` | The contour reaches the border but I/N ≤ limit. |
| `FAIL` | The contour reaches the border and I/N > limit. |
| `PASS (diffraction)` | A FAIL that the terrain recheck brings below the limit. |

Where results are saved: autosave and logs are in `%LOCALAPPDATA%\InterferenceCalculator\` (`autosave.json`, `logs\app.log`); projects go wherever you choose in *Save project*. Attach the end of `app.log` when you report a problem.

---

## 6. What you get out

| File | Content |
|---|---|
| `coordination_distance_mode1.csv` | One row per azimuth: εh, φ, in-sector flag, dh, dtm, dlm, dc, land fraction, path source (GIS/manual), Gt and Gt mode, p, Lb(p), mode-1 distance, Ah, iterations, stop reason. The first line records where p came from. |
| `border_analysis_<f>GHz.csv` | One row per azimuth: required km, border km, foreign country, overlap, Gt, I/N, limit, margin, status, mechanism (ducting / troposcatter), L_path, diffraction loss, adjusted I/N and status, knife-edge ν, h, d1, Earth bulge, DEM samples and highest terrain, LOS horizon, Earth-curve loss. |
| `coordination_contour_<f>GHz.png` | Polar plot: mode 1, offset mode 2 circle, final contour, operating sector. |
| Map (in the window) | Contour, foreign borders, relief, PASS / FAIL / PASS-by-diffraction colouring. |

Real examples of the first two files and the plot are in [`docs/results/`](docs/results/) and [`docs/images/`](docs/images/).

---

## 7. Defaults you should know about

| Setting | Default | Where to change it |
|---|---|---|
| Horizon: radius / sample spacing / azimuth step | 100 km / 0.5 km / 5° (72 azimuths) | fixed in `ui/step5_pane.py` |
| Antenna height for the horizon / Earth-curvature factor k | 0 m / 0 (flat-Earth angle) | Propagation Parameters |
| Iteration step of the distance search | 1 km | Propagation Parameters |
| Gt pattern beyond φr | APEREC015V01 / ITU-R S.580-6 envelope (`s580`) | Step 1 |
| D/λ when only Gmax is known | `(1/π)·√(10^(Gmax/10)/η)`, η = 0.55 | Step 1 |
| Station zone | A1 if ≤ 100 m above the water level **and** ≤ 50 km from the sea, else A2 | Propagation Parameters |
| Water level of the Caspian Sea / cold-sea rule | −28 m / cold sea (zone B) north of 30° N | `core/water_levels.py` |
| Border search ray | 2000 km | fixed |
| DEM samples per diffraction path | 100 (50–500) | Terrain panel |
| Earth bulge in the knife-edge | `d1·d2/(2·k·R)`, k = 4/3, R = 6371 km | fixed |
| Void cells in the DEM | any value below −500 m counts as *no data* | fixed |

---

## 8. Headless runs and tests

The same functions the window uses can be run from a terminal (no GUI), for batch work or checks:

```powershell
python run_step5_headless.py --lat 40.4678 --lon 49.4794 --freq 6.2875 --p 0.0025 `
    --pt 12.70 --gr 46 --pr-p -103 --gmax 55.4 --sat-lon 46.0 --gx 46 `
    --use-gis --rain-zone K --borders Azerbaijan --te 750 --b 1e6 --csv step5_diag.csv
```

Useful options: `--sector FR TO` (operating-sector what-if), `--pattern ap7|s580`, `--antenna-height M`, `--k-factor 1.3333`, `--no-horizon`, `--lb-override DB`.

```powershell
pytest tests/                                   # regression tests (pytest is in requirements.txt)
python core/dem_probe.py --dem data_sources/azerbaijan_dem_16bit.tif --lat 40.4678 --lon 49.4794
python debug_step8.py --help                    # terminal version of the border / diffraction steps
```

---

## 9. Project layout

```
desktop_app.py            entry point: NiceGUI window, ITU upload, autosave, logging
run_step5_headless.py     terminal runner for steps 1-7
core/                     calculations, no UI
  calculations.py           Step 1: Eq. 84-97 geometry and antenna pattern
  coordination_profile.py   Step 5: per-azimuth mode-1 loop, Gt modes, GIS inputs
  propagation_calculator.py Steps 5-8: Annex 1 (mode 1), Annex 2 (mode 2), I/N, P.526 sphere
  horizon_core.py           horizon profile computed from the DEM at the station
  path_composition.py       dtm, dlm, dc, land fraction, cold sea (GIS)
  radio_climatic_zone.py    zone A1 / A2
  rain_zone.py              R0.01 map -> rain zone A-Q
  tables_data.py, victim_modulation.py, Pr_calculations.py, time_percentage.py
                            Step 3: Appendix 7 table rows, A/N choice, Pr(p), p
  itu_import.py             Step 0: .mdb reader
  country_borders.py        Step 7: distance to every foreign border
  terrain_diffraction.py    Step 8: DEM knife-edge (ITU-R P.526), DEM checks
  border_export.py, debug_report.py, map_visualization.py, curvature_overlay.py
ui/                       left / middle / right panes, Step 3 and Step 5 forms, state
tools/                    fetch_web_assets.py, prepare_dem_overlay.py
tests/                    regression tests
docs/                     technical report, figures, example result files
data_sources/             (not in the repository) DEM, borders, coastline, R001, tables
```

---

## 10. Troubleshooting

| Problem | Fix |
|---|---|
| `ModuleNotFoundError` | The venv is not active, or `pip install -r requirements.txt` did not finish. |
| `pip` fails building `rasterio` / `pyproj` | Use 64-bit **Python 3.12** and `python -m pip install --upgrade pip` first. |
| Window blank / does not open | Install Microsoft Edge WebView2 Runtime. |
| *Data file not found* | The folder must be named exactly `data_sources` and sit next to `desktop_app.py`. |
| *The DEM has no elevation at the station* | The station is outside the DEM or on a void cell: choose another DEM (`LBC_DEM_PATH`) or check it with `core/dem_probe.py`. |
| Map has no relief / icons missing offline | Run `tools/prepare_dem_overlay.py` / `tools/fetch_web_assets.py`. |
| Border distances ask for manual entry | `ne_10m_admin_0_countries.shp` is missing; the tool then tries to download the `.geojson`. |
| Contour shows an INCOMPLETE warning | Some azimuths failed (listed in the warning). The contour is not the full 360° result; fix the cause and re-run Step 5. |
| Step 5 says the victim bandwidth changed | Step 3 was edited after Step 5 ran: run Step 5 again. |

**Build your own `.exe`:** `pip install pyinstaller`, then `python build_exe.py` (try `--dry-run` first). Output: `dist\InterferenceCalculator\` and `dist\InterferenceCalculator_share.zip`.

---

## 11. Scope and status

* The tool is a **screening and analysis aid**. It does not replace the BR calculation or the official coordination procedure, and its output is not meant for filing.
* Geostationary satellites only. Stations at sea (radio-climatic zones B and C) are not handled.
* Border geometry is *Natural Earth*, a cartographic data set, not a legal definition of boundaries.
* Mode 1 is implemented for 100 MHz – 105 GHz in three bands (100–790 MHz, 790 MHz – 60 GHz, 60–105 GHz); mode 2 uses the rain-scatter tables for 1 – 40.5 GHz (outside that range *k* and *α* are clamped, not extrapolated).
* The calculation steps and every formula are listed in the technical report in `docs/`.