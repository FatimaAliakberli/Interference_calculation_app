# Earth Station Coordination Tool: technical documentation

Calculation reference for the desktop application (Python + NiceGUI; the window is titled *Interference Calculator*).
For an interfering **earth station** the tool computes

1. the **coordination contour**: the required coordination distance for every azimuth, following **ITU Radio Regulations Appendix 7 (AP7)**, propagation mode 1 (great circle, Annex 1) and mode 2 (rain scatter, Annex 2);
2. a **border check**: does the contour reach a foreign country, and is the interference there above the tolerable I/N limit;
3. an optional **terrain-diffraction recheck** (ITU-R P.526) of every failing azimuth, and a **mitigation** panel.

> **Status:** revision of **2026-12-21**. It supersedes the revision of 2026-11-29. The method, formulas, defaults and tests below describe the code in `LATEST_VERSION.zip`.
> A worked example with real numbers is in [EXAMPLE_USAGE.md](EXAMPLE_USAGE.md); the comparison with the BR GIBC calculation is in the technical report in [`docs/`](docs/).
> Items marked **⚠ Verify** are implemented but should be checked against the official ITU text before the tool is called complete (Section 10).
> This is the **initial version** of the update; Section 11 lists what was not re-verified.

---

## Contents

0. [Quick start](#0-quick-start)
1. [What the tool does](#1-what-the-tool-does)
2. [Pipeline at a glance](#2-pipeline-at-a-glance)
3. [Repository layout](#3-repository-layout)
4. [Step 0: import of the filing](#4-step-0-import-of-the-filing-mdb)
5. [Steps 1-9 in detail](#5-steps-1-9-in-detail)
6. [Frequency-band applicability](#6-frequency-band-applicability)
7. [Result files](#7-result-files)
8. [Tests and test cases](#8-tests-and-test-cases)
9. [Validation against BR GIBC](#9-validation-against-br-gibc)
10. [Known limitations](#10-known-limitations)
11. [What changed since 2026-11-29](#11-what-changed-since-2026-11-29)
12. [Appendix A: equation index](#12-appendix-a-equation-index)
13. [Appendix B: data files and diagnostics](#13-appendix-b-data-files-and-diagnostics)

---

## 0. Quick start

**Requirements** (`requirements.txt`, Python 3.12 64-bit): `nicegui`, `pywebview`, `folium`, `geopandas`, `shapely`, `pyproj`, `rasterio`, `numpy`, `pandas`, `scipy`, `matplotlib`, `requests`, `pyshp`, `access-parser`, `pyodbc` (Windows, optional), `openpyxl`, `pytest`.

```powershell
python -m venv venv ; .\venv\Scripts\Activate.ps1
pip install -r requirements.txt
python desktop_app.py                 # window "Interference Calculator"
python -m pytest tests -q             # 126 regression tests
```

* **Data files** are in `data_sources/` next to `desktop_app.py` (not in the repository). List in [Appendix B](#13-appendix-b-data-files-and-diagnostics). `horizon_grid.db` is **no longer used**.
* **Writable files** (autosave, logs, generated maps): Windows `%LOCALAPPDATA%\InterferenceCalculator\` (`autosave.json`, `logs\app.log`, `last_step5_debug.txt`, `last_step9_debug.txt`).
* **Typical run (about two minutes):** import the `.mdb` → Steps 1-4 (tracker turns green) → Step 5 *Compute horizon profile* and *Calculate coordination distance* → polar plot and map (Step 6) → *Analyze borders* (Step 7) → optional diffraction recheck (Step 8) → mitigation only if a FAIL remains (Step 9).
* **Headless:** `python run_step5_headless.py ...` runs Steps 1-7 without the window; `python debug_step8.py` adds the DEM diffraction step (options in Appendix B).

---

## 1. What the tool does

An earth station that transmits towards a geostationary satellite also radiates, at low level, towards the horizon. A receiver within some distance could be disturbed.
AP7 defines the procedure to find that distance:

* the victim tolerates interference power up to **Pr(p)** (dBW) for no more than p % of the time;
* the interferer radiates **Pt + Gt** towards the victim and the victim collects it with gain **Gr**;
* the path must therefore give at least **Lb(p) = Pt + Gt + Gr − Pr(p)** of basic transmission loss;
* the **coordination distance** is where a propagation model first predicts that much loss. It is found **per azimuth** because the horizon (site shielding), the antenna gain towards the horizon and the land/sea composition change with direction;
* two mechanisms are evaluated, **mode 1** (ducting and troposcatter along the great circle) and **mode 2** (rain scatter); the contour is the larger of the two.

The tool then asks the practical question: *does the contour reach a foreign border, and is I/N there above the limit?*

### What the tool adds around the AP7 core

| Topic | How it is handled |
|---|---|
| Inputs from the filing | `.mdb` read directly: position, satellite longitude, Gmax, operating sector, every frequency group, the filing's own bandwidth and `emiss.pwr_ds_max` |
| Terrain | εh and dh computed **at the exact station from a DEM** (100 km, every 0.5 km, every 5°); nothing is snapped to a grid |
| Path composition | dtm, dlm, dc, land fraction and the Caspian cold-sea case are **measured along every azimuth** from GIS data |
| One table row | Gr, Pr(p), Te, B **and p** come from the same Appendix 7 row (Tables 7, 8, 9) |
| Gt modes | `fixed_pointing` (default, comparable with GIBC), `sector_arc` (what-if), `manual_single_value`, legacy `sector_free_legacy`; each row records its mode |
| Mode 2 geometry | circle offset by Eq. 83 towards the satellite when the satellite direction is unique, otherwise concentric (and labelled so) |
| Border analysis | ray-casts to every foreign border, I/N with the contour's own model, list of affected administrations, mechanism (ducting / troposcatter) |
| Terrain recheck | P.526 knife edge with Earth bulge over the DEM, on FAIL azimuths |
| Multi-frequency | every group kept; whole chain run once per selected frequency |
| Traceability | each per-azimuth row carries its inputs; CSV, PNG and map exports |

---

## 2. Pipeline at a glance

```mermaid
flowchart TD
    S0["Step 0 · Import filing (.mdb)"] --> S1
    S1["Step 1 · Gt(α), Eq. 84-97"] --> S4
    S2["Step 2 · Pt = density + 10·log B"] --> S4
    S3["Step 3 · Gr, Pr(p), Te, B, p (one table row)"] --> S4
    S4["Step 4 · Lb(p) = Pt + Gt + Gr − Pr(p)"] --> S5
    S5["Step 5 · distance per azimuth: horizon (DEM), path composition (GIS), mode 1 Annex 1, mode 2 Annex 2"] --> S6
    S6["Step 6 · contour = max(mode 1, offset mode 2)"] --> S7
    S7["Step 7 · border distance and I/N"] --> S8
    S8["Step 8 · diffraction recheck (FAIL only)"] --> S9
    S9["Step 9 · mitigation"]
```

| Step | Question | Main code |
|---|---|---|
| 0 | What station? | `core/itu_import.py`, `ui/left_pane.py` |
| 1 | Gain towards each horizon direction | `core/calculations.py`, `core/coordination_profile.py` |
| 2 | Power fed to the antenna | `ui/left_pane.py`, `ui/step5_pane.py` |
| 3 | What does the victim tolerate | `core/tables_data.py`, `core/victim_modulation.py`, `core/time_percentage.py`, `ui/step3_pane.py` |
| 4 | Required path loss | `ui/step3_pane.py`, `ui/step5_pane.py` |
| 5 | Distance where that loss is reached | `core/propagation_calculator.py`, `core/horizon_core.py`, `core/path_composition.py` |
| 6 | Final contour | `ui/step5_pane.py` (`combine_with_mode2`), `ui/right_pane.py` |
| 7 | Border and I/N | `core/country_borders.py`, `core/propagation_calculator.py`, `ui/right_pane.py` |
| 8 | Terrain recheck | `core/terrain_diffraction.py` |
| 9 | Mitigation | `ui/right_pane.py` |

Steps 1-5 are the tracker in the left pane; contour, border, recheck and mitigation are in the right pane; the map is in the middle pane.

---

## 3. Repository layout

```
desktop_app.py            entry point: NiceGUI window, ITU upload, autosave, logging
run_step5_headless.py     terminal runner for Steps 1-7
debug_step8.py            terminal runner for Steps 7-8 (uses run_step5_headless.py)
build_exe.py              PyInstaller build        build_dem.py, download_dem_tiles.py, check_dem.py   DEM tools
core/                     calculations, no UI
  calculations.py           Step 1: Eq. 84-97, antenna patterns (s580 / ap7), D/λ, Gmax scaling
  coordination_profile.py   Step 5: per-azimuth mode-1 loop, Gt modes (fixed / sector arc / manual), GIS inputs
  propagation_calculator.py Steps 5-8: Annex 1, Annex 2, I/N, P.526 sphere
  horizon_core.py           horizon profile from the DEM at the station (horizon_v2.py, hz_common.py: reference / tests)
  path_composition.py       dtm, dlm, dc, land fraction, cold sea (GIS)
  radio_climatic_zone.py    zone A1 / A2           water_levels.py   Caspian level (-28 m) and cold-sea mask
  rain_zone.py              R0.01 map -> rain zone A-Q
  tables_data.py, victim_modulation.py, Pr_calculations.py, time_percentage.py
                            Step 3: table rows, analogue / digital / worst case, Pr(p), p
  itu_import.py             Step 0: .mdb reader
  country_borders.py        Step 7: distance to every foreign border
  terrain_diffraction.py    Step 8: DEM knife edge, DEM checks
  border_export.py, debug_report.py, map_visualization.py, map_ui_controls.py, curvature_overlay.py
  dem_probe.py, app_paths.py, build_horizon_grid.py / query_horizon.py / scan_db.py / inspect_horizon_db.py (legacy)
ui/                       left / middle / right panes, step3_pane.py, step5_pane.py, state.py, navigation.py
tools/                    fetch_web_assets.py, prepare_dem_overlay.py
tests/                    126 regression tests (Section 8)
docs/                     technical report, images/, results/ (example CSV files)
data_sources/             (not in the repository) DEM, borders, coastline, R001, tables
```

---

## 4. Step 0: import of the filing (.mdb)

`core/itu_import.py` reads the SNS filing (table and column names matched case-insensitively; only `e_stn` is mandatory; backends tried in turn: `access-parser`, mdbtools, `pyodbc`).

| Table | Used for | Fields |
|---|---|---|
| `e_stn` | station | name, latitude / longitude (D-M-S + hemisphere → decimal), `sat_name`, `long_nom`, `azm_fr` / `azm_to`, `ntc_id` |
| `e_ant` | antenna and beams | `gain` (= **Gmax**, on-axis), diameter, `emi_rcp` (E = transmit, R = receive), beam name |
| `grp` | frequency groups | `freq_min` / `freq_max` (MHz), `pwr_max` (dBW, fallback only), `bdwdth` (kHz, the assigned band) |
| `emiss` | emission | **`pwr_ds_max`** (maximum power density, dBW/Hz), `pep_max` (peak power, dBW); several emissions → worst case |
| `geo` / `non_geo` | satellite class | informational |

* Centre frequency = (freq_min + freq_max) / 2.
* **Bandwidth** = the filing's own bandwidth column (`bdwdth`, read as kHz). *Changed:* the earlier "half the span" assumption is gone.
* Power density and peak power come from `emiss`, **not** from `grp`; the `grp` column is only a fallback. If no backend can read `emiss`, the import warns instead of silently falling back.
* Tx / Rx from `emi_rcp`; every group is kept (multi-frequency).
* The import never writes a final Gt: `e_ant.gain` is Gmax. Gt is always *calculated*.

---

## 5. Steps 1-9 in detail

Notation: f in GHz, distances in km, `log` = log10.

### Step 1: Gt, interfering antenna gain

**Geometry** (AP7 Annex 3). ζ = station latitude, δ = satellite longitude − station longitude, i = 0 (GSO), K = 6.62.

```
Eq. 84  psi_s  = acos( sin ζ sin i + cos ζ cos i cos δ )
Eq. 85  eps_s  = asin( (K cos psi_s − 1) / sqrt(1 + K² − 2K cos psi_s) )      satellite elevation
Eq. 86  alpha_s0 = acos( (sin i − sin ζ cos psi_s) / (cos ζ sin psi_s) )
Eq. 87/88  alpha_s = alpha_s0 (δ ≥ 0) ;  360° − alpha_s0 (δ < 0)               satellite azimuth
Eq. 89  phi    = acos( cos eh · cos eps_s · cos(alpha − alpha_s) + sin eh · sin eps_s )
Eq. 90-96  Case 1 (no inclination) / Case 2 (inclined orbit: box scan, δs = is²/15, φ = min over the four edges)
```

**Antenna pattern** (`pattern` option, default **`s580`**):

```
G1  = −1 + 15 log(D/λ)  (D/λ ≥ 100) ;  −21 + 25 log(D/λ)  (35 ≤ D/λ < 100)
φm  = (20/(D/λ)) sqrt(Gmax − G1)       φr = 15.85 (D/λ)^−0.6 (≥ 100) ;  100/(D/λ) (35–100)

G(φ) = Gmax − 2.5e-3 (D/λ · φ)²         0 ≤ φ < φm
G(φ) = G1                                φm ≤ φ < φr
G(φ) = 29 − 25 log φ                     φr ≤ φ ≤ 20°
G(φ) = −3.5 dBi                          20° < φ ≤ 26.3°          ┐ s580 = APEREC015V01 (ITU-R S.580-6 envelope)
G(φ) = 32 − 25 log φ                     26.3° < φ < 48°          │
G(φ) = −10 dBi                           48° ≤ φ ≤ 180°           ┘
(pattern "ap7": 29 − 25 log φ up to 36°, then −10 dBi)
```

*Changed:* the default far-side-lobe envelope is the S.580-6 one above (the old text used the `ap7` form, still selectable). ⚠ Verify the Eq. 97 constants against the official text.

**D/λ priority:** D/λ entered → D·f/c → from Gmax `D/λ = (1/π)·sqrt(10^(Gmax/10)/η)`, η = 0.55 → fallback D = 3.7 m with a warning. For another frequency the same dish is assumed: `Gmax(f) = Gmax(f0) + 20 log(f/f0)`.

**Gt modes** (every diagnostics row and CSV row has `gt_mode`; anything except `fixed_pointing` is flagged "Gt not from the filed pointing, not comparable with GIBC"):

| Mode | Meaning |
|---|---|
| `fixed_pointing` | **default.** Eq. 84-97 from the filed satellite direction; this is the ITU / GIBC method |
| `sector_arc` | what-if: the dish may point anywhere on the geostationary arc inside the filed operating sector; φ = smallest angle to any reachable direction |
| `sector_free_legacy` | older what-if (pointing anywhere in the sector box), kept for old saved projects |
| `manual_single_value` | one typed Gt for all azimuths (circular contour) |

`Gt_fallback_to_step1` in the CSV records when a row had to fall back to the Step 1 value.

### Step 2: Pt, transmit power

```
with a power density in the filing :  Pt = emiss.pwr_ds_max + 10 log(B_victim)        [dBW/Hz → dBW in B]   (no bandwidth rule on top)
without a density                  :  Pt = grp.pwr_max + ΔPt,  ΔPt = 10 log(Bi/Bv) applied only when Bi < Bv (never increases Pt)
Pt typed by the user               :  kept (a density never overrides it)
receiving group (Table 8 victim)   :  Pt = terrestrial transmitter power of Table 8 (Pt_A / Pt_N columns); the earth station's own power is never used
```

The *bandwidth factor card* shows `10 log(Bi/Bv)` for information (BAKU: 16 kHz vs 1 MHz = −17.96 dB). If the victim bandwidth is missing the density falls back to the table default B; the Step 3 B wins over the table default.
For a receiving group the bandwidth rule is not applied to the terrestrial Pt, and a Table 8 row without Pt is skipped with a clear reason (never a silent fallback to Step 2).

### Step 3: Gr, Pr(p), Te, B and p

One row of AP7 Annex 7 Table 7 / 8 / 9 (digitised in `ITU_Coordination_Distance_Parameters.xlsx`). Transmitting group → tables 7, 9, 8; receiving group → 8, 7, 9. GSO rows first. Modulation: analogue (A), digital (N) or **worst case** (largest Gr − Pr(p); ranks by that only, p is ignored for the ranking).

```
p        = p0 / n                           from the row (the p column; derived from p0/n if blank)
N        = 10 log(k Te B),  k = 1.380649e-23
Pr(p)    = N + NL + 10 log(10^(Ms/10) − 1) − W        Eq. 127; the TABULATED Pr(p) is used; a blank Pr(p) is derived from the row's own Te / NL / Ms / W
```

* A table row for a Table 9 victim uses the **horizon** gain Gr, never the on-axis Gm.
* **Time percentage:** the base frequency takes p from the saved Step 3 row; a typed p that differs from the row's p by more than the threshold is flagged and the user value wins with a warning; another frequency uses the p of the row looked up at *that* frequency; a row without p keeps the Step 5 value with a warning. The source of p is written to the CSV header and to `last_step5_debug.txt`.
* A blank Pr(p) without Te is never guessed.

### Step 4: Lb(p)

```
Eq. 1 / 126   Lb(p) = Pt + Gt(α) + Gr − Pr(p)            per azimuth
```

For a Table 8 victim, Pt is the terrestrial transmitter's power (Step 2), Gr the terrestrial gain.

### Step 5: coordination distance per azimuth

#### 5.1 Inputs measured for each azimuth

* **Horizon εh and dh** (`core/horizon_core.py`), computed at the exact station from the DEM, 5° azimuth step (72 azimuths), 100 km, sample every 0.5 km:
  `εh = max over d of atan2( h(d) − h0 − d²/(2 k Re), d )`, `h0` = ground altitude + antenna height, `k` = Earth-curvature factor (0 = flat Earth, 4/3 = standard), `Re` = 6371 km; `dh` = distance of the maximum. Cells below −500 m or without data are ignored. Defaults: antenna 0 m, k = 0.
* **Radio-climatic zone:** A1 if the station is ≤ 100 m above the adjacent water level **and** ≤ 50 km from the sea, otherwise A2. The Caspian level is −28 m (`water_levels.py`). If the elevation is unknown, the distance rule alone is used.
* **Path composition** (`path_composition.py`), path sampled every 1 km over land and coastline data: `dtm` = longest continuous land section; `dlm` = longest inland section (land that is not zone A1; the 100 m altitude rule is relative to the local water level); `dc` = distance to the coast **in the direction of the path** (0 if the start is at sea); land fraction. A path whose water is entirely the Caspian Sea north of 30°N is **cold sea** (zone B formula).
* **Rain zone:** R0.01 from the ITU-R P.837-8 map (`R001.TXT`, 0.125° grid) → zone A–Q with the nearest reference R0.01.

#### 5.2 Radio-climatic quantities and limits

```
Eq. 9/10   zeta_r = |ζ| − 1.8°  (|ζ| > 1.8°), else 0
Eq. 7/8    beta_e = 10^(1.67 − 0.015 zeta_r)  (zeta_r ≤ 70°) ;  4.17 (> 70°)
Eq. 11     N0     = 330 + 62.6 exp( −((ζ − 2)/32.7)² )
Eq. 12     dx     = 100 + (beta_e − 40)/2
Eq. 13     dmin   = 100 + (beta_e − f)/2                       f ≤ 40 GHz
Eq. 14-18  dmin for 40 < f ≤ 105 GHz: linear interpolation between 40, 54, 66, 75, 90, 105 GHz (dx at 40 GHz, 10 km at 54-66 GHz, ...)
Table 3    dmax1  = 500 (A1), 375 (A2), 900 (B), 1200 (C) km   f ≤ 60 GHz
Eq. 19     dmax1  = 80 − 10 log(p/50)                          f > 60 GHz
```

*Changed:* `dmin` is now Eq. 13 (BAKU: **103.007 km**; earlier text used dx = 86.15 km); N0 uses the **+** 62.6 term (BAKU 345.69). ⚠ Verify (TIER B): Eq. 12-18.

#### 5.3 Correction factor Ci

```
X = 15 dB (transmitting station), 25 dB (receiving station)
Eq. 20  X(f) = 0 (f ≤ 0.4) ; X·3.3833·(log f + 0.3979) (0.4–0.79) ; X (0.79–4.2) ; X·0.8659·(1.7781 − log f) (4.2–60) ; 0 (> 60)
Eq. 21  Z(f) = X(f)/(375 − dmin)         Eq. 22  Ci = Z(f)·(min(di, 375) − dmin)
```

#### 5.4 Site shielding Ah (dh limited to 0.5-5 km)

```
Eq. 23   Ad = 15 [1 − exp((0.5 − dh)/5)] [1 − exp(−εh f^(1/3))]
Eq. 24a  Ah = 20 log(1 + 4.5 εh f^(1/2)) + εh f^(1/3) + Ad                          εh ≥ 0
Eq. 24b  Ah = 3 [ (f+1)^(1/2) − 0.0001 f − 1.0487 ] εh                               0 > εh ≥ −0.5
Eq. 24c  Ah = −1.5 [ (f+1)^(1/2) − 0.0001 f − 1.0487 ]                               εh < −0.5
Eq. 25   −10 ≤ Ah ≤ 30 + εh
```

BAKU: εh = 0.688°, dh = 1.5 km (azimuth 60°) gives Ah = 22.07 dB; εh = −0.165° gives −0.82 dB.

#### 5.5 Mode 1, 790 MHz ≤ f < 60 GHz (Annex 1, Eq. 32-54)

One-time terms per azimuth:

```
Eq. 33a  γo = [7.19e-3 + 6.09/(f²+0.227) + 4.81/((f−57)²+1.50)] f² 1e-3    (10 dB/km above 56.77 GHz)
Eq. 34   γw(ρ) = [0.050 + 0.0021ρ + 3.6/((f−22.2)²+8.5) + 10.6/((f−183.3)²+9.0) + 8.9/((f−325.4)²+26.3)] f² ρ 1e-4
Eq. 35   γwt = γw(3), γwdl = γw(7.5), γwds = γw(10)       Eq. 36  γd = 0.05 f^(1/3)
Eq. 37   Ac = 6/(1 + dc)                                   Eq. 38  A1 = 122.43 + 16.5 log f + Ah − Ac
Eq. 39   L3(p) = Lb(p) − A1                                Eq. 40  Lf = 25 log f − 2.5 [log(f/2)]²
Eq. 41   A2 = 187.36 + 10 εh + Lf − 0.15 N0 − 10.1 (−log(p/50))^0.7
Eq. 42   L4(p) = Lb(p) − A2
```

At each distance `di = dmin + n·step` (Eq. 43, step 1 km):

```
Eq. 44  γg = γo + γwdl (dt/di) + γwds (1 − dt/di),   dt = min(dtm, di)
Eq. 45  τ  = 1 − exp(−4.12e-4 dlm^2.41)
Eq. 46  μ1 = [ 10^(−dtm/(16 − 6.6τ)) + (10^(−(0.496 + 0.354τ)))^5 ]^0.2,  μ1 ≤ 1     (μ1 uses dtm; τ of Eq. 45 uses dlm)
Eq. 47  σ  = −0.6 − 8.5e-9 di^3.1 τ,  σ ≥ −3.4             Eq. 48  μ2 = (2.48e-4 di²)^σ,  μ2 ≤ 1
Eq. 49  μ4 = 10^[(−0.935 + 0.0176 zeta_r) log μ1]  (zeta_r ≤ 70°) ;  10^[0.3 log μ1]  (> 70°)
Eq. 50  β  = βe μ1 μ2 μ4                                   Eq. 51  Γ1 = 1.076/(2.0058 − log β)^1.012 · exp[−(9.51 − 4.8 log β + 0.198 (log β)²) 1e-6 di^1.13]
Eq. 52  C2i = τ Ci
Eq. 53  L5(p) = (γd + γg) di + (1.2 + 3.7e-3 di) log(p/β) + 12 (p/β)^Γ1 + C2i               ducting
Eq. 54  L6(p) = 20 log di + 5.73e-4 (112 − 15 cos 2ζ) di + (γo + γwt) di + C2i                troposcatter
Eq. 32a stop when L5 ≥ L3 AND L6 ≥ L4 ;  Eq. 32b or when di ≥ dmax1
```

A cold-sea path uses the cold-sea formula (zone B) and the function accepts a `sea_zone`. The bands 100-790 MHz (Eq. 26-31) and 60-105 GHz (Eq. 55-61) are implemented too.
The reason for stopping (`loss_condition` or `dmax1`), the number of iterations, Ah, dtm, dlm, dc are stored per azimuth.

#### 5.6 Mode 2, rain scatter (Annex 2, Eq. 62-83)

Works from `L(p) = Pt − Pr(p)` (Gx is inside Eq. 82) and gives one radius `dr`.

```
Eq. 63-67  R(p) for 0.001 % < p < 0.3 % by rain-zone group (A,B | C,D,E | F,G,H,J,K | L,M | N,P,Q);  Eq. 68  R(p) for p ≥ 0.3 % (Table 4)
Eq. 69/70  γR = k R^α        (k, α from Table 5, log-log in f; clamped outside 1-40.5 GHz)
Eq. 71     ds = 3.5 R^−0.08
Eq. 72     x = γR ds,  cv = (2.17/x)(1 − 10^(−x/5)),  cv ≤ 1
Eq. 73     Γ2 = 631 k R^(α − 0.5) 10^(−(R+1)^0.19)
Eq. 74     hR = 3.2 − 0.075 (ζ − 35)       North America and Europe west of 60°E, 35° ≤ ζ ≤ 70°   (BAKU: 2.79 km)
Eq. 75     hR = 5 − 0.075 (ζ − 23) (23 < ζ ≤ 90) ; 5 (−21 ≤ ζ ≤ 23) ; 5 + 0.1 (ζ + 21) (−71 ≤ ζ < −21) ; 0 below −71   (all other areas)
           dmax2 = sqrt(17000 (hR + 3))                                                       (BAKU: 313.73 km)
Eq. 76     γwr = [0.06575 + 3.6/((f−22.2)²+8.5)] f² 7.5e-4
Eq. 77     ri = dmin + n·step
Eq. 78     Lar = 6.5 (h − hR) if h > hR else 0,   h = 6 (ri − 50)² 1e-5
Eq. 79     Ab = 0.005 (f − 10)^1.7 R^0.4    (10 < f < 40.5 GHz and Lar = 0) else 0
Eq. 80/81  do = 32 + 0.7 ri (ri < 340) else 270 ;   dv = 32 + 0.7 ri (ri < 240) else 200
Eq. 82     Lr(p) = 168 + 20 log ri − 20 log f − 13.2 log R − Gx + Ab − 10 log cv + Γ2 + Lar + do γo + dv γwr
Eq. 62     stop when Lr ≥ L(p) (62a) or ri ≥ dmax2 (62b)
Eq. 83     Δd = hR / (2 tan εs), limited to (dr − 50) km        centre of the circle, along the satellite azimuth
```

*Changed since the previous documentation:* Eq. 71 uses **3.5** (not 3.3); Eq. 72 is the `(2.17/x)(1 − 10^(−x/5))` form; Eq. 73 (Γ2) is now part of Eq. 82; the −13.2 log R and −Gx terms are in Eq. 82; Eq. 74 is used (BAKU hR = 2.79 km, not 3.7 km); Eq. 83 is **applied**.

**Offset circle.** The distance to the circle along azimuth θ, with centre Δd from the station towards αs:

```
d2(θ) = Δd cos(θ − αs) + sqrt( dr² − (Δd sin(θ − αs))² )
```

When the antenna has no single filed direction (`sector_arc`, manual Gt, inclined orbit) the circle is drawn **concentric** and the result says so (`mode2_centre_description`).

### Step 6: combined contour

```
d_required(θ) = max( d_mode1(θ), d2(θ) )          AP7 §1.6
```

Outputs: polar plot (mode 1, offset mode 2 circle, final contour, operating-sector overlay), map, `coordination_distance_mode1.csv`, PNG. The contour is flagged **INCOMPLETE** if some azimuths failed (they are listed).

### Step 7: border distance and I/N

```
Border distance : ray up to 2000 km per azimuth (WGS-84 geodesic) against every foreign country polygon (home country excluded)
N      = 10 log(k Te B)                       Limit = Pr(p) − N                  (derived limit; a manual limit can be ticked)
L_path(d) = min( L5(d) + A1 , L6(d) + A2 )    same model as the contour; mechanism = ducting or troposcatter
I      = Pt + Gt(α) + Gx − L_path(d_border)   I/N = I − N        margin = limit − I/N
```

| Status | Meaning |
|---|---|
| `No border found` | no foreign country within 2000 km |
| `No overlap` | `required_km ≤ border_km` |
| `PASS` | overlap, I/N ≤ limit |
| `FAIL` | overlap, I/N > limit |
| `PASS (diffraction)` | a FAIL that Step 8 brings below the limit |

**Result: affected administrations.** A country is listed when at least one azimuth still FAILs at its border. A country whose every FAIL azimuth becomes `PASS (diffraction)` is **not** listed as affected but is named separately as *cleared*. If no azimuth both crosses the border and fails, the screen says *"No administration is affected"*. Only the first foreign country along a ray is considered. A border CSV (`border_analysis_<f>GHz.csv`) is available.

> **Self-consistency note.** The limit and the contour both derive from Pr(p), so a plain FAIL means "the contour reaches the border". Only the diffraction recheck discriminates further (Section 10, item 1).

### Step 8: terrain-diffraction recheck (ITU-R P.526), FAIL azimuths only

```
profile  : DEM samples from the station to the border point (50-500, default 100); cells below −500 m skipped; first and last 2 % excluded
LoS(d1)  = (E_es + h_es) + [(E_tg + h_tg) − (E_es + h_es)] d1/d
bulge    = d1 d2/(2 k Re),   k = 4/3, Re = 6371 km
h        = E_terrain + bulge − LoS
ν        = h sqrt( (2/λ)(1/d1 + 1/d2) )              the largest ν = the equivalent knife edge
J(ν)     = 6.9 + 20 log( sqrt((ν − 0.1)² + 1) + ν − 0.1 )    ν > −0.78, else 0
L_path,adj = L_path(Ah = 0) + J(ν)       I/N_adj = Pt + Gt + Gx − L_path,adj − N        (Ah set to 0 so terrain is not counted twice)
```

A spherical-Earth diffraction value (P.526-16 §3) and the **LOS horizon** and **Earth-curve loss** are reported for information only; they never change the status.
*DEM diagnostics* (valid / total samples, highest terrain and its distance, ν, h, d1, bulge) are in an expandable table and in the border CSV. The *Check DEM* button validates the file first (CRS, declared nodata, void cells, value at the station).

### Step 9: mitigation

Shown only when a FAIL remains. Sliders for the worst FAIL azimuth: **Pt** (base − 20 … base + 5 dBW), **satellite longitude** (−180 … 180°; changes δ, φ and Gt), **antenna diameter** (1 … 15 m; D/λ scales with D and **Gmax by 20 log(D/λ ratio)**). While dragging, a preview `I/N_new = Pt_new + Gt_new + Gx − L_path − N` is shown; on release the full contour and border table are recomputed in a worker thread, and the change is stored **only if the whole recomputation succeeded**.

---

## 6. Frequency-band applicability

| Band | Mode 1 model | Time % | dmin / dmax1 | Ci | Border loss model |
|---|---|---|---|---|---|
| 0.1 – 0.79 GHz | Eq. 26-31 | 1 – 50 | Eq. 12-18 / Table 3 | yes | Eq. 31 |
| 0.79 – 60 GHz | Eq. 32-54 | 0.001 – 50 | Eq. 12-18 / Table 3 | yes (C2i = τ·Ci) | min(L5 + A1, L6 + A2) |
| 60 – 105 GHz | Eq. 55-61 | any > 0 | Eq. 17-18 / Eq. 19 | none | FSPL + gases |
| Mode 2 | Eq. 62-83 | > 0.001 | dmin / dmax2 | – | – |

Mode 2 tables cover 1 – 40.5 GHz; outside it k and α are clamped, not extrapolated.

---

## 7. Result files

| File | Content |
|---|---|
| `coordination_distance_mode1.csv` | first line: source of p. Per azimuth: `azimuth_deg, eps_h_deg, phi_deg, in_operating_sector, dh_km, dtm_km, dlm_km, dc_km, land_fraction, path_composition_source, Gt_dBi, Gt_mode, Gt_fallback_to_step1, p_percent, Lb_p_dB, mode1_distance_km, Ah_dB, iterations, terminated_by, note` |
| `border_analysis_<f>GHz.csv` | per azimuth: `required_km, border_km, border_country, overlap, Gt_dBi, IN_dB, limit_dB, margin_dB, status, mechanism, L_path_dB, diffraction_available, diffraction_loss_dB, adjusted_IN_dB, adjusted_status, diffraction_warning, knife_edge_nu / h_m / d1_km, earth_bulge_m, dem_samples_requested / valid_samples / samples, dem_max_elev_m, dem_max_at_km, los_horizon_km, earth_curve_loss_dB` |
| `coordination_contour_<f>GHz.png` | polar plot |
| map | contour, borders, relief, PASS / FAIL colouring |
| `last_step5_debug.txt`, `last_step9_debug.txt`, `app.log` | all inputs and per-azimuth results of the last runs |

Real examples (BAKU, 6.2875 GHz): [`docs/results/`](docs/results/); interpretation column by column: EXAMPLE_USAGE.md, Sections 7.1 and 8.

---

## 8. Tests and test cases

**126 tests** in `tests/`, all run with `python -m pytest tests -q`. Result of the last run (this revision): **116 passed, 10 skipped, 0 failed**.
The 10 skipped tests need the real workbook `data_sources/ITU_Coordination_Distance_Parameters.xlsx`; with the workbook in place they run, and their lookup checks also have **synthetic-workbook twins** that always run.
Two groups need `shapely` and `pyproj` (`test_path_fixes.py`); everything else runs without NiceGUI, `rasterio` or any data file, because the DEM profile and the UI are mocked or stubbed.

| File | Tests | Area |
|---|---|---|
| `tests/test_fixes.py` | 44 | AP7 equations (Eq. 46, 71-83, 11, 74/75), bandwidth / Pt rules, Mode 2 geometry, DEM / diffraction, mitigation, border export |
| `tests/test_path_fixes.py` | 10 | dc per direction, zone A1 altitude rule, Caspian cold sea |
| `tests/test_pt_density.py` | 13 | Pt from the filing's power density, `emiss` import |
| `tests/test_table8_pt.py` | 27 | receiving stations: Pt from Table 8 |
| `tests/test_time_percentage.py` | 32 | p from the table row, flow Step 3 → Step 5 → CSV |

> The descriptions below follow the test names and docstrings in the code. They state what each test protects; exact tolerances are in the test files.

### 8.1 `test_fixes.py`: equations, Pt rules, DEM, export (44 tests)

**Eq. 46, dlm versus dtm (3 tests).** `test_eq46_uses_dlm_in_contour_loop_and_border_loss`, `test_eq46_border_loss_function_uses_dlm`, `test_dlm_changes_result_dtm_alone_does_not`.
They protect the 2026-11-28 fix at three call sites (the contour loop, its `dmax1` re-evaluation and the border path loss): τ (Eq. 45) must be computed from the **inland distance dlm** while μ1 (Eq. 46) uses dtm, so the result must respond to `dlm` and be consistent between the contour and the border loss. ⚠ Verify the exact assertions in the test file; the wording of the old revision ("Eq. 46 used dtm instead of dlm") was ambiguous.

**Rain height Eq. 74/75 and dmax2 (3 tests).** `test_rain_height_eq75_unchanged_without_longitude`, `test_rain_height_eq74_for_baku_and_north_america`, `test_dmax2_takes_longitude`.
Eq. 75 stays the default when no longitude is supplied; Eq. 74 applies for BAKU and for North America (35°-70°); `dmax2` uses the longitude. Reference: BAKU hR = 2.795 km, dmax2 = 313.7 km.

**Eq. 11, 72, 76-83 reference values (11 tests).** `test_N0_reference_values` (N0(40.4°) ≈ 345.8, N0(0°) ≈ 392.4), `test_cv_limits` (cv → 1 as x → 0, always ≤ 1), `test_Lar_zero_for_small_ri_positive_for_large_ri`, `test_Ab_zero_at_10_GHz`, `test_eq71_rain_cell_diameter_is_3_5`, `test_eq73_gamma2_formula`, `test_eq76_gamma_wr_water_vapour`, `test_eq79_Ab_gate`, `test_eq78_Lar_hand_value`, `test_eq82_Lr_terms_and_signs` (each term of Eq. 82 with its sign), `test_eq83_delta_d_and_limit` (Δd = hR/(2 tan εs), capped at dr − 50 km), `test_run_mode2_uses_gamma2` (Γ2 reaches the Mode 2 loop).
Hand-computed values protect each implemented formula against silent edits.

**Mode 2 offset circle (1 test).** `test_offset_circle_distance_along_and_opposite_az_s`: along the satellite azimuth the distance is `dr + Δd`, opposite it `dr − Δd`.

**Bandwidth and Pt rules (11 tests).** `test_bandwidth_rule_reduction_only_when_interferer_wider`, `test_pt_from_power_density_independent_values`, `test_import_reads_power_density_column`, `test_step5_pt_derived_from_density_in_victim_B_and_no_bw_rule_on_top`, `test_step5_without_density_keeps_pwr_max_and_bandwidth_rule`, `test_step5_density_does_not_override_a_pt_typed_by_the_user`, `test_step5_density_without_victim_B_falls_back`, `test_step5_density_without_victim_B_uses_table_default_b`, `test_step5_step3_victim_b_wins_over_table_default`, `test_load_mdb_falls_through_when_emiss_unreadable`, `test_load_mdb_warns_when_no_backend_can_read_emiss`, `test_step5_rx_group_ignores_density`.
They cover the whole Step 2 decision tree of Section 5 (density with or without victim B, user value, no density, `emiss` unreadable, receiving group).

**Earth bulge, DEM diagnostics, sampling (7 tests).** `test_bulge_formula_100km_midpoint` (≈ 147 m at the middle of 100 km), `test_bulge_raises_loss_on_long_flat_path`, `test_short_path_bulge_is_tiny`, `test_diagnostics_in_result_and_nodata`, `test_clamp_num_points` (50-500), `test_validate_dem_missing_file`, `test_dem_diagnostics_helpers`.

**Mitigation, borders, export (8 tests).** `test_gmax_scales_with_diameter` (an unchanged diameter is an exact no-op), `test_borders_path_prefers_shp`, `test_csv_export_roundtrip`, `test_affected_administrations_lists_countries_with_fail_borders`, `test_affected_administrations_unknown_country_and_azimuth_wrap`, `test_border_country_is_stored_on_rows_and_in_csv`.

### 8.2 `test_path_fixes.py`: path composition (10 tests)

`test_dc_is_measured_in_the_direction_of_the_path`, `test_dc_is_zero_when_start_is_at_sea`: dc is the distance to the coast along the azimuth, not the nearest coast in any direction.
`test_a1_altitude_rule_makes_high_coastal_land_inland`, `test_a1_altitude_is_relative_to_the_caspian_level` (−28 m), `test_unknown_elevation_falls_back_to_the_distance_rule`, `test_missing_dem_file_is_reported_not_silent`: the 100 m altitude rule for zone A1.
`test_sea_zone_caspian_is_cold`, `test_caspian_cold_mask_respects_30_north`, `test_cold_sea_formula_used_when_sea_zone_is_B`, `test_run_mode1_100_790_accepts_sea_zone`: cold-sea (zone B) handling for the Caspian north of 30° N.
These need `shapely` and `pyproj` and a small synthetic land / coastline set.

### 8.3 `test_pt_density.py`: Pt from the power density (13 tests)

Schema: `grp.pwr_max` = total power (dBW), `grp.bdwdth` = assigned band (kHz), `emiss.pwr_ds_max` = density (dBW/Hz), `emiss.pep_max` = peak power (dBW). Rule: `Pt = pwr_ds_max + 10 log B_victim`, no cap.
`test_density_and_peak_power_come_from_emiss_not_grp`, `test_bdwdth_is_read_as_khz`, `test_several_emissions_use_worst_case`, `test_extract_group_data_reads_emiss`, `test_grp_column_is_only_a_fallback`: the import.
`test_pt_from_power_density`, `test_interferer_narrower_than_B`, `test_interferer_equal_to_B`, `test_interferer_wider_than_B`, `test_pt_follows_victim_B_only` (Pt depends on the victim B, not the interferer's): the formula in all three bandwidth cases (the BAKU case, 16 kHz < 1 MHz, is the first).
`test_pwr_max_is_not_used_as_pt_when_density_exists`, `test_without_emiss_falls_back_to_pwr_max_and_bi_bv_rule`, `test_pt_typed_by_user_is_not_overridden`: precedence.

### 8.4 `test_table8_pt.py`: receiving earth stations (27 tests)

For a receiving group, Pt in Lb(p) is the **terrestrial transmitter's** power from Table 8, never the earth station's own `grp.pwr_max` or Step 2 Pt; Gx is the terrestrial gain. Every scenario uses different earth-station and terrestrial powers, so a leak of the wrong Pt changes Lb(p) visibly.
*Workbook parsing:* `test_terrestrial_pt_policies`, `test_terrestrial_pt_missing_is_none_not_a_swap`, `test_terrestrial_pt_parses_footnoted_cells_and_equal_values`, `test_pt_is_read_from_its_column_not_derived_from_E_minus_Gx`, `test_blank_pr_p_is_derived_from_te_and_the_rows_own_criteria`, `test_blank_pr_p_without_te_is_not_guessed`, `test_printed_pr_p_is_never_overridden`; with the real workbook: `test_real_workbook_has_pt_a_pt_n_columns_and_old_guess_is_gone`, `test_real_workbook_values_match_the_printed_table_8`, `test_real_workbook_E_equals_Pt_plus_Gx_except_the_documented_rows`, `test_real_workbook_rx_lookup_returns_pt_and_derives_blank_pr`, `test_real_workbook_rx_plan_entry_is_no_longer_skipped`.
*Scenario (the supervisor's test: earth-station Tx +10 dBW, terrestrial Pt −20 dBW):* `test_rx_group_uses_terrestrial_pt_not_earth_station_pt`, `test_rx_pt_is_not_reduced_by_the_group_bandwidth_rule`, `test_tx_group_still_uses_its_own_power`, `test_rx_terrestrial_modulation_policy_is_applied`, `test_rx_without_table8_pt_is_skipped_never_falls_back`, `test_rx_blank_pr_is_derived_from_the_groups_noise_temperature`, `test_rx_blank_pr_without_te_is_skipped_with_a_clear_reason`, `test_rx_base_frequency_uses_the_pt_saved_with_the_step3_row`, `test_base_frequency_outside_the_itu_groups_is_still_rx_when_step3_chose_table8`, `test_non_rx_base_frequency_is_unchanged`.
*Wizard / Step 3-4 state:* `test_wizard_lb_pt_never_falls_back_for_a_table8_victim`, `test_step3_saves_the_terrestrial_pt_with_the_table8_row_and_follows_the_policy`, `test_step3_table8_row_without_pt_leaves_pt_missing_not_step2`, `test_step3_non_table8_victim_keeps_step2_pt`, `test_step4_lb_with_different_powers_uses_the_terrestrial_pt`.

### 8.5 `test_time_percentage.py`: p from the table row (32 tests)

Reference (Table 7b, 5.725-7.075 GHz; GIBC BAKU): **A row** p0 0.01, n 2, p 0.005, Pr −131 dBW, B 4 kHz, Gx 46, Te 750; **N row** p0 0.005, n 2, p 0.0025, Pr −103 dBW, B 1 MHz. GIBC prints "PERCENTAGE OF TIME 0.0050 %", mode 1 loss 165.7 dB, mode 2 loss 119.7 dB (A row).
*Row to p:* `test_row_time_percentage_uses_p_column`, `test_row_time_percentage_uses_p0_over_n_when_p_blank`, `test_row_time_percentage_none_when_missing_or_invalid`, `test_row_p_info_text`, `test_workbook_table7b_a_and_n_rows`, `test_workbook_p_equals_p0_over_n` (p ≈ p0/n within 6 % for every row; Tables 8c / 9a print 0.0017 for 0.005/3).
*Lookup and selection:* `test_lookup_victim_p_synthetic`, `test_lookup_victim_p_real_workbook`, `test_selection_rule_unchanged_worst_ignores_p` (the A row wins although its p is larger), `test_row_without_p_has_no_victim_p`.
*Step 3 → Step 5 flow:* `test_save_victim_derives_p_from_row`, `test_save_victim_explicit_p_and_old_signature`, `test_new_row_updates_step5_draft_unless_user_override`, `test_step3_row_values_include_p`, `test_old_saved_project_without_p_loads` (backward compatibility).
*Frequency plan:* `test_plan_base_takes_p_from_saved_victim`, `test_plan_base_user_override_wins_and_warns`, `test_plan_base_missing_p_falls_back_with_warning`, `test_plan_other_frequency_uses_its_own_row_p`, `test_plan_other_frequency_row_without_p_keeps_step5_value`, `test_build_frequency_plan_passes_victim_p`, `test_params_for_frequency_p_override_and_default`.
*Resolution rules:* `test_p_differs_threshold`, `test_resolve_p_cases`.
*Export and traceability:* `test_csv_has_p_column_and_header_lines`, `test_debug_report_prints_p_source`.
*GIBC consistency:* `test_gibc_consistency_a_row` (the A row reproduces the GIBC 0.0050 %) and `test_p_changes_propagation_results` (a different p really changes the distance).

### 8.6 What the tests do **not** cover

* no end-to-end test with real data (DEM, borders, coastline) and no automated UI test;
* no test with official ITU numbers for Eq. 97 or the TIER B equations (Eq. 12-18, 44, 55-56);
* the void-cell rule (−500 m) is exercised through `core/test_horizon_synthetic.py` (synthetic raster), which is not part of `pytest tests`;
* the S.580-6 pattern branches (20-26.3°, 26.3-48°) and `sector_arc` are validated against GIBC (Section 9) but have no dedicated unit test;
* the knife-edge value J(ν) has no test against a published reference.

---

## 9. Validation against BR GIBC

Test case: station **BAKU** (40.4678°N, 49.4794°E, AZERSAT-46E at 46.0°E, 6.2875 GHz Tx, 16 kHz, −47.30 dBW/Hz), GIBC diagram 2.1_TABLE7 (model PLM_DUCTING). Full report: `docs/`.

| Quantity | GIBC | Application engine on GIBC inputs | Difference |
|---|---|---|---|
| Time percentage | 0.0050 % | 0.005 % (A row) | none |
| Mode 1 / mode 2 required loss | 165.7 / 119.7 dB | 165.7 / 119.7 dB | 0.0 dB |
| Mode 2 distance | 103-104 km | 103.0 km, Δd = 1.49 km | < 1 km |
| Mode 1 distance | 188-246 km | median difference **1.0 km**; **59 of 72** azimuths within 10 km, 55 within 5 km; largest 56 km (azimuth 90°) | |
| 188 km plateau, azimuths 210°-340° | 188 km (27 azimuths) | 188 km on all 27 | 0 km |
| Countries reached | IRN, RUS | Iran, Russia | same |

The remaining differences (azimuths 35-60°, 90-125°, 185-195°) come from the **path composition** (GIBC does not print its dtm / dlm / dc), not from equations.
With the DEM horizon added (row A), the mean mode 1 distance falls from 209.4 km to 138.9 km and 46 of 72 azimuths reach dmin; as saved (row N, `sector_arc`) the mean is 133.7 km (48 azimuths at 103.0 km). GIBC prints no horizon elevation for BAKU.

---

## 10. Known limitations

1. **Border analysis is self-consistent, not independent**: limit and contour derive from the same Pr(p). The UI says so next to the table.
2. **Horizon profile** is a flat-Earth angle by default (antenna 0 m, k = 0); refraction is optional (k). A profile with no valid DEM sample returns −90°.
3. **Above 60 GHz** the contour uses Eq. 61 but the border I/N uses FSPL + gases. Not relevant for C- and Ku-band stations.
4. **Natural Earth borders** (110 m) are cartographic, not legal.
5. **Scope:** GSO satellites only; land stations in zones A1 / A2 (zones B / C at sea are not handled).
6. **`sector_arc` and manual Gt** are what-if inputs and not comparable with GIBC; Mode 2 is then concentric.
7. **Equations to verify against the official text (TIER B):** Eq. 12-18 (dmin), Eq. 44, Eq. 55-56, Eq. 74 and its region box, dmax2, the Eq. 97 constants.
8. **No multi-edge diffraction**; the DEM covers one country only, so paths into a neighbour use the part of the DEM that exists.
9. The output is a screening aid and **not meant for filing**.

---

## 11. What changed since 2026-11-29

Derived by comparing the previous documentation with the code in `LATEST_VERSION.zip` and with the GIBC comparison report. **⚠ Verify this list** against your commit history.

| Area | Before | Now |
|---|---|---|
| Station inputs | `pwr_max` as Pt, bandwidth = half the span | `emiss.pwr_ds_max` and the filing's bandwidth; Pt = density + 10 log B victim |
| Rx stations | earth-station power | Table 8 terrestrial Pt (new `test_table8_pt.py`) |
| p | typed value (default 0.01 %) | from the same table row, flagged when overridden (new `core/time_percentage.py`, `test_time_percentage.py`) |
| Gt | one mode, `ap7` pattern | four modes, default `fixed_pointing`; default pattern `s580` (APEREC015V01); new `core/coordination_profile.py` |
| Horizon | `horizon_grid.db` (5 km grid) | computed from the DEM at the exact station, with antenna height and curvature option |
| Path composition | single dc, no A1 altitude rule | dc along the path, 100 m rule relative to the water level, Caspian cold sea (`water_levels.py`) |
| dmin, N0 | dmin = dx, N0 with − 62.6 | dmin = 100 + (βe − f)/2, N0 with + 62.6 |
| Mode 2 | ds = 3.3, offset not applied, hR 3.7 km | ds = 3.5, Eq. 72 and 73 updated, Eq. 74 (hR 2.79 km), Δd applied (concentric fallback when the direction is not unique) |
| Border | status list | + mechanism, LOS horizon, Earth-curve loss, affected / cleared administrations, home country |
| Tests | 16 | 126 (116 pass, 10 need the ITU workbook) |
| Files | `sector_gt_patch.py`, `draft_state.py` | not in the zip any more |

---

## 12. Appendix A: equation index

| Equation(s) | Meaning | Function | File |
|---|---|---|---|
| 84, 85, 86-88, 89 | ψs, εs, αs, φ | `psi_s`, `eps_s`, `alpha_s0`, `alpha_s`, `phi` | `core/calculations.py` |
| 90-96 | Case 1 / Case 2 | `phi_case1`, `phi_case2`, `delta_s` | same |
| 97 | G(φ), G1, φm, φr; patterns `s580` / `ap7` | `gain_at_phi`, `g1_gain`, `phi_m_deg`, `phi_r_deg` | same |
| S.465 / S.580 | D/λ ↔ Gmax (η 0.55); Gmax scaling | `d_over_lambda_from_gmax`, `scale_gmax_for_d_over_lambda` | same |
| Gt modes | fixed, sector arc, manual | `GT_MODE_*`, `_sector_arc_points` | `core/coordination_profile.py` |
| Pt | density + 10 log B; Bi/Bv | `bandwidth_mismatch_db`, `bandwidth_mismatch_factor_db` | `ui/step5_pane.py` |
| Tables 7-9 | Gr, Pr(p), Te, B, p | `lookup_victim_for_frequency`, `get_victim_parameters`, `row_p_info`, `resolve_p`, `pick_row` | `ui/step5_pane.py`, `core/tables_data.py`, `core/time_percentage.py`, `core/victim_modulation.py` |
| 127 | Pr(p) | `pr_p` | `core/Pr_calculations.py` |
| 7-11 | βe, ζr, N0 | `beta_e`, `reduced_latitude`, `N0` | `core/propagation_calculator.py` |
| 12-19, Table 3 | dmin, dmax1 | `_dx`, `dmin`, `dmax1` | same |
| 20-22, 23-25 | X(f), Z(f), Ci; Ad, Ah | `correction_X`, `correction_Z`, `correction_Ci`, `site_shielding_Ad`, `site_shielding_Ah` | same |
| 26-31, 32-54, 55-61 | mode 1 bands | `run_mode1_100_790`, `run_mode1_790_60000`, `run_mode1_60_105` | same |
| 62-83 | mode 2 | `R_p`, `gamma_R`, `effective_rain_cell_diameter`, `effective_scatter_transfer_cv`, `rain_height_hR`, `dmax2`, `loss_above_rain_height_Lar`, `rayleigh_departure_Ab`, `additional_attenuation_Gamma`, `oxygen_path_length_do`, `water_vapour_path_length_dv`, `Lr_p`, `contour_offset_delta_d`, `run_mode2` | same |
| §1.6 | combined contour, offset circle | `combine_with_mode2`, `mode2_azimuth_distance` | `ui/step5_pane.py` |
| 127 / I/N | N, I, I/N | `calculate_IN_ratio`, `calculate_IN_at_distance` | `core/propagation_calculator.py` |
| P.526 | ν, J(ν), bulge | `calculate_knife_edge_diffraction`, `earth_bulge_m` | `core/terrain_diffraction.py` |
| P.526-16 §3 | spherical Earth | `calculate_spherical_earth_diffraction` | `core/propagation_calculator.py` |
| P.837-8 | R0.01 → zone | `get_r001_from_txt`, `get_rain_zone_from_r001` | `core/rain_zone.py` |
| horizon | εh, dh | `calculate_horizon_in_direction`, `calculate_horizon_profile` | `core/horizon_core.py` |

---

## 13. Appendix B: data files and diagnostics

| File (in `data_sources/`) | Used for |
|---|---|
| `azerbaijan_dem_16bit.tif` | horizon, diffraction profile, relief (override with `LBC_DEM_PATH`); must be signed 16-bit (the Caspian coast is ≈ −28 m) |
| `ne_10m_admin_0_countries.shp` (+ sidecars) | countries: land / water, borders (`.geojson` only as fallback) |
| `ne_10m_coastline/ne_10m_coastline.shp` | dc, dlm, zone A1 / A2 |
| `R001.TXT` | rain zone for mode 2 |
| `ITU_Coordination_Distance_Parameters.xlsx` | Tables 7a-9b (needed by 10 of the tests) |
| `dem_hillshade.png`, `dem_bounds.json` | map relief |

| Tool | What it shows |
|---|---|
| `core/debug_report.py` | `last_step5_debug.txt`, `last_step9_debug.txt`, `app.log` with all inputs and per-azimuth results |
| `run_step5_headless.py` | `--lat --lon --freq --p --pt --gr --pr-p --gmax --sat-lon --gx --use-gis --rain-zone --borders HOME --te --b --csv`; also `--sector FR TO`, `--pattern ap7\|s580`, `--antenna-height`, `--k-factor`, `--no-horizon`, `--lb-override`, `--gt` (manual), `--zone`, `--rx` |
| `debug_step8.py` | terminal Steps 7-8: data check, border table, DEM path table with what-if knife edge, summary (`--dem --es-height --target-height --no-diffraction --num-points --borders-file --csv-borders`) |
| `core/dem_probe.py`, `check_dem.py` | DEM sanity (CRS, dtype, nodata, void share, value at a point) |
| `core/test_horizon_synthetic.py`, `core/horizon_v2.py` | synthetic horizon tests incl. "sea stored as −32768" |