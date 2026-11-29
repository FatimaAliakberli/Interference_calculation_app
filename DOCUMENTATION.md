# Earth Station Interference & Coordination-Distance Tool

A desktop application (Python, NiceGUI) that, for one **interfering earth station**, computes

1. the **coordination contour** (required coordination distance for every azimuth) following
   **ITU-R Radio Regulations Appendix 7 (AP7)**, and
2. an **interference-to-noise (I/N) check at the national border** along every azimuth where the
   contour crosses into a neighbouring country, with an optional **terrain-diffraction recheck**
   (ITU-R P.526) and a **mitigation** panel.

> **Status of this document:** DRAFT for supervisor review - **revision of 2026-11-29** (supersedes the
> 2026-11-28 revision; it adds the DEM-reading fixes, a Quick-start section and a gap analysis).
> Sections marked **⚠ Verify** list items that are implemented but whose source equation or data
> assumption should be confirmed against the official ITU text before the tool is described as
> "complete" (see [Section 9](#9-verification-status-and-known-limitations)).
> What changed in the last two revisions, and what is still missing, is in
> [Section 10](#10-revisions-2026-11-28--2026-11-29-what-changed-and-what-is-still-missing).

---

## Table of contents

0. [Quick start: installation, data files, running, tests](#0-quick-start)
1. [What the tool does (one-page overview)](#1-what-the-tool-does-one-page-overview)
2. [Pipeline at a glance](#2-pipeline-at-a-glance)
3. [Repository layout](#3-repository-layout)
4. [Step 0 – Station import from an ITU filing (.mdb)](#4-step-0--station-import-from-an-itu-filing-mdb)
5. [Steps 1–9 in detail](#5-steps-19-in-detail)
   - [Step 1 – Gt, interferer antenna gain](#step-1--gt-interfering-earth-station-antenna-gain)
   - [Step 2 – Pt, transmit power](#step-2--pt-transmit-power)
   - [Step 3 – Gr, Pr(p), Te, B (victim)](#step-3--gr-prp-te-b-victim-station-parameters)
   - [Step 4 – Lb(p), required basic transmission loss](#step-4--lbp-minimum-required-basic-transmission-loss)
   - [Step 5 – Coordination distance (Mode 1 + Mode 2)](#step-5--coordination-distance-propagation-modes-1--2)
   - [Step 6 – Combined contour](#step-6--combined-contour)
   - [Step 7 – Border distance and I/N analysis](#step-7--border-distance-and-in-analysis)
   - [Step 8 – Diffraction recheck](#step-8--diffraction-loss-recheck)
   - [Step 9 – Mitigation](#step-9--mitigation)
6. [Frequency-band applicability](#6-frequency-band-applicability)
7. [Appendix A – Equation index (equation → function → file)](#7-appendix-a--equation-index)
8. [Appendix B – Data files and diagnostics](#8-appendix-b--data-files-and-diagnostics)
9. [Verification status and known limitations](#9-verification-status-and-known-limitations)
10. [Revisions 2026-11-28 / 2026-11-29: what changed and what is still missing](#10-revisions-2026-11-28--2026-11-29-what-changed-and-what-is-still-missing)

---

## 0. Quick start

### 0.1 Requirements

Python 3.12 is what the bundled `__pycache__` files were produced with. There is **no `requirements.txt`** in the
package (see Section 10.4, item 6); the third-party imports found in the code are:

| Group | Packages |
|---|---|
| GUI | `nicegui` (native window mode also needs `pywebview`) |
| Numerics / data | `numpy`, `pandas`, `scipy`, `openpyxl` (reads the digitised AP7 tables) |
| Geodesy / GIS | `pyproj`, `shapely`, `geopandas`, `rasterio` (DEM), `matplotlib`, `folium` (map layers) |
| `.mdb` import | one of `access-parser`, `mdbtools` or `pyodbc` (`core/itu_import.py` tries them in turn) |
| Optional | `streamlit` (only the legacy `core/streamlit_map_component.py`) |

`terrain_diffraction.py` and `map_visualization.py` degrade gracefully when `rasterio` / `pyproj` are missing:
diffraction is reported as *unavailable* and the status stays FAIL.

### 0.2 Data files

The `data_sources/` folder is **not** in the zip. It must sit in the project root (it is found through
`core/app_paths.get_resource_path`, which also works inside a PyInstaller bundle). Required files are listed in
[Appendix B](#8-appendix-b--data-files-and-diagnostics). The DEM used for the diffraction recheck is, by default,
`data_sources/azerbaijan_dem_16bit.tif`; set the environment variable `LBC_DEM_PATH` to use another file, or type a path in
the Terrain-diffraction panel.

### 0.3 Running

```
python desktop_app.py        # NiceGUI in native mode (window titled "Link Budget Calculator")
```

* Writable files (autosave, logs, generated maps) go to the **user data dir**, never the install folder:
  Windows `%LOCALAPPDATA%\LinkBudgetCalculator\`, Linux / macOS `~/.link_budget_calculator/`
  (`autosave.json`, `app.log`, `last_step5_debug.txt`, `last_step9_debug.txt`).
* The previous session is restored from `autosave.json` on start-up; an unreadable autosave is moved aside, not overwritten.
* *Save / Open project* use the native file dialog (browser upload fallback when there is no native window).

### 0.4 Typical workflow (about two minutes)

1. Import the ITU `.mdb` (Step 0) and pick the station and the frequency groups.
2. Step 1 (Gt) → Step 2 (Pt) → Step 3 (Gr, Pr(p), Te, B) → Step 4 (Lb) - the left pane tracker turns each step green.
3. Step 5: **Calculate coordination distance** → polar contour + map appear (Step 6).
4. Right pane: **Check DEM**, then **Analyze borders** (Steps 7-8); read the border table, open *DEM diagnostics*, **Download CSV**.
5. If a `FAIL` remains, use the Step 9 sliders (release the slider to recompute).

### 0.5 Tests and headless diagnostics

```
python tests/test_fixes.py            # 16 regression tests; no NiceGUI / rasterio / pyproj needed (verified: 16/16 PASS)
python core/dem_probe.py --dem data_sources/azerbaijan_dem_16bit.tif --lat <lat> --lon <lon>
python debug_step8.py ...             # terminal version of Steps 7-8, see Appendix B
```

`debug_step8.py` imports `run_step5_headless.py`, which is **not** part of the package; both must be in the project root.

---

## 1. What the tool does (one-page overview)

An earth station transmitting towards a geostationary satellite also radiates, at low power, towards
the horizon. A terrestrial or other earth-station receiver within some distance could be disturbed.
AP7 defines a procedure to find that distance. The idea is:

* The victim can tolerate interference power up to **Pr(p)** (dBW) for no more than p % of the time.
* The interferer radiates **Pt + Gt** towards the victim, and the victim collects it with gain **Gr**.
* Therefore the path must provide at least
  **Lb(p) = Pt + Gt + Gr − Pr(p)** of basic transmission loss.
* The **coordination distance** is the distance at which a propagation model first predicts that
  much loss. It is found **per azimuth**, because the horizon (terrain shielding), the antenna
  gain towards the horizon, and the land/sea composition of the path all change with direction.
* Two propagation mechanisms are evaluated: **Mode 1** (great-circle: ducting and
  troposcatter) and **Mode 2** (rain scatter). The required distance for each azimuth is the
  larger of the two.

The result is a closed contour around the station. The tool then asks the practical question:
*does this contour cross the national border, and if so, is the interference at the border above the
tolerable limit?* That is the border I/N analysis, optionally refined by terrain diffraction.

---

## 2. Pipeline at a glance

```mermaid
flowchart TD
    S0[Step 0: ITU .mdb import<br/>coordinates, Gmax, D, f, Pwr, beams] --> S1
    S1[Step 1: Gt per azimuth<br/>Eq. 84-97] --> S4
    S2[Step 2: Pt<br/>dBW] --> S4
    S3[Step 3: Gr, Pr p, Te, B<br/>Tables 7-9 / S.1430 Eq. 3] --> S4
    S4[Step 4: Lb p = Pt + Gt + Gr - Pr p] --> S5
    S5A[Step 5 Mode 1<br/>Annex 1: ducting + troposcatter] --> S6
    S5B[Step 5 Mode 2<br/>Annex 2: rain scatter] --> S6
    S6[Step 6: contour = max Mode 1, Mode 2 per azimuth] --> S7
    S7[Step 7: border distance + I/N at border] --> S8
    S8[Step 8: terrain diffraction recheck of FAIL azimuths] --> S9
    S9[Step 9: mitigation Pt / satellite longitude / diameter]
```

| Step | Question answered | Main inputs | Output | Where (UI) | Main code |
|---|---|---|---|---|---|
| 0 | What station are we studying? | `.mdb` filing | coordinates, Gmax, D, f, Pwr, beams, bandwidth | Import panel (left) | `core/itu_import.py`, `ui/left_pane.py` |
| 1 | How much gain does the interferer have towards each horizon direction? | lat, sat. longitude, Gmax or D, horizon elevation | **Gt(α)** per azimuth | Step 1 (left) | `core/calculations.py` |
| 2 | How much power is fed to the antenna? | Watts / EIRP / dBW | **Pt** (dBW) | Step 2 (left) | `ui/left_pane.py` |
| 3 | What does the victim tolerate? | frequency, service, modulation | **Gr, Pr(p), Te, B** | Step 3 (left) | `core/tables_data.py`, `core/Pr_calculations.py`, `ui/step3_pane.py` |
| 4 | How much path loss is needed? | Pt, Gt, Gr, Pr(p) | **Lb(p)** | Step 4 (left) | `ui/step3_pane.py`, `ui/step5_pane.py` |
| 5 | At what distance is that loss reached? | Lb(p), f, p, zone, horizon, path composition, rain zone | Mode 1 distance per azimuth, Mode 2 distance | Step 5 (left) | `core/propagation_calculator.py` |
| 6 | What is the final contour? | Mode 1 / Mode 2 | **d(α) = max(d₁, d₂)** | right pane (polar plot, map) | `ui/right_pane.py` |
| 7 | Does it reach the border and is I/N too high? | contour, border geometry, Pt, Gt, Gx, Te, B | border km, **I/N**, PASS/FAIL | right pane, "Analyze borders" | `core/country_borders.py`, `ui/right_pane.py` |
| 8 | Does terrain save a FAIL azimuth? | DEM, antenna heights, samples per path | diffraction loss (with Earth bulge), adjusted I/N, DEM diagnostics | right pane | `core/terrain_diffraction.py` |
| 9 | What change would fix a FAIL? | sliders | recomputed contour and table | right pane | `ui/right_pane.py` |

> **Numbering note.** The border analysis is called "Step 7" in the original Streamlit version,
> "Step 8" in `debug_step8.py` and "Step 9" in `debug_report.py` (`last_step9_debug.txt`). This
> document uses 7 = border I/N, 8 = diffraction, 9 = mitigation. Steps 1–5 are the left-pane tracker;
> Steps 6–9 appear in the right pane.

---

## 3. Repository layout

```
desktop_app.py            Entry point: NiceGUI layout, ITU upload, autosave, logging
sector_gt_patch.py        Reference implementation + unit tests of the operating-sector Gt model
debug_step8.py            Terminal debug of Steps 7-8 (needs run_step5_headless.py, not in the zip)
core/                     Calculation modules (no UI)
  calculations.py           Step 1: Annex 3 geometry (Eq. 84-96) and antenna pattern (Eq. 97)
  Pr_calculations.py        Step 3: Pr(p) from S.1430 Eq. 3, default Te / Ms lookups
  tables_data.py            Step 3: loader for the digitised AP7 Tables 7a-7c, 8a-8d, 9a-9b (xlsx)
  victim_modulation.py      Step 3: picks the table row (GSO first, analogue / digital / worst case)
  itu_import.py             Step 0: reads the .mdb (access-parser / mdbtools / pyodbc)
  propagation_calculator.py Steps 5-8: Annex 1 (Mode 1), Annex 2 (Mode 2), I/N, spherical Earth
  path_composition.py       Step 5 input: dtm, dlm, dc, land fraction from GIS data, per azimuth
  radio_climatic_zone.py    Step 5 input: zone A1 / A2 from coastline distance and altitude
  rain_zone.py              Step 5 input: rain zone A-Q from the P.837-8 R0.01 map
  query_horizon.py, build_horizon_grid.py, horizon_core.py
                            Step 5 input: precomputed horizon profile (eps_h, dh) per azimuth
  country_borders.py        Step 7: distance to the nearest foreign border per azimuth (reads the 10 m .shp)
  terrain_diffraction.py    Step 8: DEM profile, ITU-R P.526 knife-edge loss with Earth bulge, DEM validation
  border_export.py          Step 7/8: CSV export of the border table and DEM-diagnostics formatting (no UI)
  curvature_overlay.py      Map layer: effect of site shielding (Ah) on the contour
  map_visualization.py      Leaflet map (contour, borders, DEM overlay)
  debug_report.py           Writes last_step5_debug.txt / last_step9_debug.txt
  horizon_v2.py, hz_common.py, dem_probe.py, inspect_horizon_db.py, test_horizon_synthetic.py, scan_db.py
                            Horizon / DEM diagnostics (reference implementation, probes, tests)
  app_paths.py, draft_state.py
                            Resource vs user-data paths (PyInstaller aware); saved form drafts
  streamlit_map_component.py  Legacy Streamlit wrapper of the map (not used by the NiceGUI app)
ui/                       NiceGUI panes
  left_pane.py              Import panel, Step 1 and Step 2 forms, gain calculators
  step3_pane.py             Step 3 and Step 4 forms
  step5_pane.py             Step 5 form, per-azimuth loop, multi-frequency plan, bandwidth correction
  middle_pane.py            Map
  right_pane.py             Contour plot, border table, diffraction, mitigation
  state.py, navigation.py   Application state, step tracker
tools/                    Asset / DEM-overlay helpers
tests/                    test_fixes.py - 16 regression tests for the 2026-11-28 fixes (no UI libraries needed)
horizon_debug/            (empty) output folder for horizon diagnostics
data_sources/             (not in the zip) DEM, horizon DB, borders, coastline, R001.TXT, xlsx tables
```

---

## 4. Step 0 – Station import from an ITU filing (.mdb)

**Purpose.** Fill the inputs of Steps 1–5 from an ITU SNS filing instead of typing them.
`core/itu_import.py` reads the tables below (table and column names are matched case-insensitively
against aliases; only `e_stn` is mandatory).

| Table | Used for | Fields |
|---|---|---|
| `e_stn` | station identity and location | name, latitude / longitude as D-M-S + hemisphere (converted to decimal degrees), `sat_name`, `long_nom` (satellite longitude), `azm_fr` / `azm_to` (operating azimuth sector, display only), `ntc_id` |
| `e_ant` | antenna | `gain` (= **Gmax**, main-beam axis), diameter D, `emi_rcp` (E = transmit, R = receive), beam name |
| `grp` | frequency groups | `freq_min` / `freq_max` (MHz) → centre frequency, `pwr_max` (dBW) → **Pt**, bandwidth columns |
| `geo` / `non_geo` | satellite class / inclination | informational only (an inclination excursion is shown as a hint, never auto-filled) |

Derived values:

* **Centre frequency** = (freq_min + freq_max) / 2.
* **Occupied bandwidth** of a group = (freq_max − freq_min) / 2 &nbsp;⚠ *Verify: half of the span is an
  assumption made by the tool; it feeds the bandwidth correction in Step 2.*
* **Tx / Rx classification** from `emi_rcp` (E / R); if missing, from `e_ant`, then from a frequency heuristic.
* **Multi-frequency:** every group is kept; Step 5 is run once per selected frequency.

> The import never writes a final Gt: `e_ant.gain` is Gmax, not G(φ). Gt is always *calculated* (Step 1).

---

## 5. Steps 1–9 in detail

### Step 1 – Gt (interfering earth-station antenna gain)

**Purpose.** Find the gain of the interferer's antenna in the direction of the horizon, for every
azimuth. An antenna aimed at the satellite has a very high gain on-axis but only a small gain towards
the horizon; the further the horizon direction is from the beam axis (the *off-axis angle* φ), the lower the gain.

**Sources.** AP7 Annex 3 (Eq. 84–97); ITU-R S.465 / S.580 (reference pattern and D/λ estimation).

**Inputs**

| Input | Symbol | Notes |
|---|---|---|
| Earth-station latitude | ζ | deg, + N |
| Satellite longitude minus station longitude | δ | deg, + E (δ₀ for the nominal position) |
| Sub-satellite latitude | i | 0 for a GSO satellite |
| Orbit radius / Earth radius | K | 6.62 (GSO) |
| Horizon elevation angle | εh | per azimuth, from the horizon database |
| Max. orbital inclination | is | only for Case 2 |
| Main-beam gain | Gmax | dBi (from the filing, or entered) |
| Antenna diameter / wavelength | D, λ | used for D/λ |

Three ways to define the geometry (selected in the Gt calculator):

| Mode | Equations | When |
|---|---|---|
| Direct | 84–89 | i and δ given explicitly |
| Case 1 – no inclination | 90 (= 84–89 with i = 0, δ = δ₀) | stationary satellite |
| Case 2 – slightly inclined orbit | 91–96 | satellite wanders in a small box |

**Formulas**

*Geometry (satellite as seen from the station)*

```
Eq. 84  ψs  = acos( sin ζ · sin i + cos ζ · cos i · cos δ )            great-circle arc to the sub-satellite point
Eq. 85  εs  = asin( (K cos ψs − 1) / sqrt(1 + K² − 2K cos ψs) )         satellite elevation
Eq. 86  αs0 = acos( (sin i − sin ζ · cos ψs) / (cos ζ · sin ψs) )       reference azimuth (0..180°)
Eq. 87  αs  = αs0            if δ ≥ 0 (satellite east of the station)
Eq. 88  αs  = 360° − αs0     if δ < 0 (satellite west)
Eq. 89  φ   = acos( cos εh · cos εs · cos(α − αs) + sin εh · sin εs )   off-axis angle to horizon direction (α, εh)
```

*Case 2 (Eq. 91–96):* the satellite moves inside the box |i| ≤ is, |δ − δ₀| ≤ δs.
The minimum off-axis angle is the minimum of Eq. 89 over the four box edges (grid search, step 1° by default):

```
Eq. 96  δs = is² / 15
Eq. 92  φ₁ = min over δ   of φ(i = +is, δ)         (top edge)
Eq. 93  φ₂ = min over δ   of φ(i = −is, δ)         (bottom edge)
Eq. 94  φ₃ = min over i   of φ(i, δ = δ₀ − δs)     (left edge)
Eq. 95  φ₄ = min over i   of φ(i, δ = δ₀ + δs)     (right edge)
Eq. 91  φ  = min(φ₁, φ₂, φ₃, φ₄)
```

*Antenna pattern (Eq. 97, ITU-R S.465 family, valid for D/λ ≥ 35):*

```
G1  = −1 + 15·log10(D/λ)      for D/λ ≥ 100
G1  = −21 + 25·log10(D/λ)     for 35 ≤ D/λ < 100

φm  = (20 / (D/λ)) · sqrt(Gmax − G1)                      [deg]
φr  = 15.85 · (D/λ)^−0.6      for D/λ ≥ 100
φr  = 100 / (D/λ)             for 35 ≤ D/λ < 100          [deg]

G(φ) = Gmax − 2.5·10⁻³ · (D/λ · φ)²     0   ≤ φ < φm       main lobe
G(φ) = G1                                φm  ≤ φ < φr       near side lobes
G(φ) = 29 − 25·log10(φ)                  φr  ≤ φ < 36°      far side lobes
G(φ) = −10 dBi                           36° ≤ φ ≤ 180°     back-lobe floor
```

*D/λ when it is not given directly* (priority order in `resolve_antenna_defaults`):

1. D/λ entered → used as is.
2. D and f (or λ) known → D/λ = D·f/c.
3. Only Gmax known → S.465 / S.580 parabolic relation with efficiency η = 0.55:
   `Gmax = 10·log10( η · (π · D/λ)² )`, so `D/λ = (1/π) · sqrt( 10^(Gmax/10) / η )`.
4. Nothing known → fallback D = 3.7 m at the known frequency (14.25 GHz if none), with a warning.

**Per-azimuth Gt(α) ("teardrop").** In Step 5 the pattern is evaluated for *every* azimuth of the
horizon profile: φ from Eq. 89 using that azimuth and its horizon elevation, then G(φ) from Eq. 97.
Toward the satellite the gain is high, away from it the gain falls to −10 dBi. The operating
azimuth sector (`azm_fr`/`azm_to`) does **not** filter the maths; it is only a display overlay.
An optional **sector model** (`geometry["sector"]`) treats the antenna as able to point anywhere
in the sector: φ becomes the smallest angle to any reachable pointing direction, so Gt = Gmax inside the sector
and falls with the angle to the nearest sector edge outside it. A manually entered Gt is used
unchanged for all azimuths.

**Meaning of the result.** Gt(α) is the part of the interferer's radiated power that is aimed at the
horizon in direction α. It is the main reason the contour is not a circle.

**Other frequencies.** For a frequency other than the base one, the same dish is assumed:
`D/λ = D/λ(f)` and `Gmax(f) = Gmax(f₀) + 20·log10(f / f₀)` (fixed aperture, gain ∝ f²), unless the
filing gives the group's own gain.

---

### Step 2 – Pt (transmit power)

**Purpose.** The power fed to the antenna, in dBW, that is the interferer's starting point.

**Sources.** Basic radio physics; ITU-R S.1430 (EIRP definition).

| Method | Inputs | Formula |
|---|---|---|
| Watts → dBW | maximum aggregate power (W) | `Pt = 10·log10(W)` |
| From EIRP | EIRP (dBW), antenna gain (dBi) | `Pt = EIRP − Gmax` |
| Known value | Pt (dBW) | as entered (or `grp.pwr_max` from the ITU import) |

For the EIRP method the gain is **Gmax** (EIRP is a main-beam-axis quantity), not Gt.

**Bandwidth mismatch correction (applied in Step 5, per frequency).** If the interferer's occupied bandwidth
B_i is narrower than the victim's reference bandwidth B_v, its power is spread over less of B_v than the victim
"sees", so the effective power is reduced:

```
ΔPt = 10·log10( B_i / B_v )      applied only if B_i < B_v  (ΔPt < 0)
Pt_effective = Pt + ΔPt
```

If B_i ≥ B_v, or either bandwidth is unknown, **no correction** is applied (Pt is never increased).
The corrected Pt is used for the contour and for the border I/N.

---

### Step 3 – Gr, Pr(p), Te, B (victim station parameters)

**Purpose.** Describe the station that could be disturbed and the interference level it can tolerate.

**Sources.** AP7 Annex 7 Tables 7a–7c, 8a–8d, 9a–9b (auto-lookup, digitised in
`ITU_Coordination_Distance_Parameters.xlsx`); ITU-R S.1430 Annex 1 §2.3 Eq. 3 (manual calculation);
AP7 Annex 7 Eq. 127.

**Inputs for the auto-lookup**

| Input | Notes |
|---|---|
| Victim frequency / band | from the chosen ITU beam or typed |
| Table | 7 (transmitting ES), 8 (receiving ES), 9 (bidirectional). Tx group → 7, 9, 8; Rx → 8, 7, 9 |
| Orbit | GSO preferred (the tool supports GSO) |
| Modulation | analogue (A), digital (N) or *worst case* (largest Gr − Pr(p)) |

**Outputs:** **Gr** (dBi; shown as **Gx** in Mode 2 and the border I/N: same number), **Pr(p)** (dBW),
**Te** (K), **B** (Hz). For Table 9 the *horizon* gain Gr is used, never the on-axis Gm.

**Manual calculation of Pr(p) (S.1430 Eq. 3 = AP7 Eq. 127):**

```
Pr(p) = 10·log10(k · Te · B) + NL + 10·log10(10^(Ms/10) − 1) − W        [dBW]
```

| Symbol | Meaning | Default |
|---|---|---|
| k | Boltzmann constant | 1.38×10⁻²³ J/K |
| Te | receiving-system noise temperature | 75 K (< 10 GHz), 150 K (10–17 GHz), 300 K (> 17 GHz) |
| B | reference bandwidth | Hz |
| NL | link noise contribution | 1 dB (fixed-satellite links) |
| Ms | link performance margin | 2 dB (< 10 GHz), 4 dB (10–17 GHz), 6 dB (> 17 GHz) |
| W | equivalence factor | user input |

**Meaning.** `10·log10(k·Te·B)` is the thermal noise power N of the victim receiver. Pr(p) is that
noise power raised by the margin the link has to spare, so that the interference stays below the level
that would eat the link margin for more than p % of the time.

---

### Step 4 – Lb(p), minimum required basic transmission loss

**Source.** AP7 main body Eq. 1 / Annex 7 Eq. 126.

```
Lb(p) = Pt + Gt(α) + Gr − Pr(p)        [dB]
```

Computed **per azimuth** because Gt depends on α. Meaning: the path must attenuate the
interferer's emission by at least Lb(p); anything less would deliver more than Pr(p) to the victim.

---

### Step 5 – Coordination distance (propagation modes 1 & 2)

**Purpose.** For each azimuth, find the shortest distance at which the predicted path loss reaches Lb(p).

**Inputs (Propagation Parameters dialog)**

| Input | Symbol | Source |
|---|---|---|
| Station latitude / longitude | ζ | Step 0 / typed |
| Frequency | f (GHz) | per selected ITU group |
| Time percentage | p (%) | user (S3 model valid 0.001–50 %, S2 model 1–50 %) |
| Station is transmitting | `is_transmitter` | Tx → X = 15 dB, Rx → X = 25 dB |
| Radio-climatic zone | A1 / A2 / B / C | `radio_climatic_zone.py` (auto) or manual |
| Horizon elevation, horizon distance | εh, dh | precomputed horizon DB, per azimuth |
| Surface refractivity | N0 | Eq. 11 from latitude, or override |
| Longest continuous land / inland / coast distance | dtm, dlm, dc | GIS per azimuth (`path_composition.py`) or manual |
| Land fraction | – | GIS or manual |
| Iteration step | step (km) | user |
| Rain zone, elevation angle, Gx | – | Mode 2 |

#### 5.0 Auxiliary inputs: how they are obtained

* **Horizon profile (εh, dh).** For each azimuth, the DEM is sampled outward from the station;
  `εh = max over distance of atan2( h_terrain − h_station , d )` and `dh` is the distance at which
  that maximum occurs (flat-earth geometry, no antenna height, no refraction). Profiles are
  precomputed on a 5 km grid (`build_horizon_grid.py`, defaults 10° azimuth step, 40 km radius, 1 km
  sampling) and the nearest grid point is used (`query_horizon.py`, KD-tree). The build parameters are stored in the DB
  (`max_distance_km`, `step_km`, `azimuth_increment`; `core/inspect_horizon_db.py` prints them).
  **DEM void handling (2026-11-29):** `horizon_core.safe_read_dem` returns *no value* for out-of-raster, declared-nodata, NaN **and any
  value below −500 m** (undeclared void codes such as −32768 / −9999). Before this fix such cells were read as real terrain and
  produced phantom deep valleys. ⚠ **`horizon_grid.db` must be rebuilt with the fixed code** if it was generated earlier
  (Section 10.4, item 1).
* **Radio-climatic zone.** A1 (coastal land) if the station is ≤ 100 m above the adjacent water level
  **and** ≤ 50 km from the sea; otherwise A2 (inland). Water level is 0 m, or −28 m near the Caspian Sea.
  Zones B / C (station at sea) are not handled.
* **Path composition (GIS).** Great-circle rays of length ≈ dmax1 are sampled every 1 km over the
  Natural Earth land polygons: `dtm` = longest continuous land run, `dlm` = longest continuous land run
  farther than 50 km from the coast, `dc` = station-to-coast distance, `land_fraction` = land samples / all samples.
* **Rain zone.** R0.01 is read from the ITU-R P.837-8 map (0.125° grid); the rain zone A–Q is the one
  whose reference R0.01 is nearest in log space.

#### 5.1 Radio-climatic quantities (shared)

```
Eq. 9/10  ζr = |ζ| − 1.8°  if |ζ| > 1.8°, else 0                  reduced latitude
Eq. 7/8   βe = 10^(1.67 − 0.015·ζr)  for ζr ≤ 70°;  βe = 4.17 for ζr > 70°     % time of anomalous propagation
Eq. 11    N0 = 330 − 62.6 · exp( −(ζ / 32.7)² )                   sea-level refractivity
```

#### 5.2 Minimum and maximum coordination distance

```
Eq. 12    dx   = 100 + (βe − 40) / 2                              ⚠ Verify (see Section 9)
Eq. 13    dmin = dx                                               f ≤ 40 GHz
Eq. 14    dmin = [dx·(54 − f) + 100·(f − 40)] / 14                40 < f ≤ 54
Eq. 15    dmin = 100                                              54 < f ≤ 66
Eq. 16    dmin = [100·(75 − f) + 45·(f − 66)] / 9                 66 < f ≤ 75
Eq. 17    dmin = 45                                               75 < f ≤ 90
Eq. 18    dmin = 45 − (f − 90)/1.5                                90 < f ≤ 105
Table 3   dmax1 = 500 (A1), 375 (A2), 900 (B), 1200 (C) km        f ≤ 60 GHz
Eq. 19    dmax1 = 80 − 10·log10(p/50)                             f > 60 GHz
```

Meaning: the search always starts at `dmin` (no coordination distance is smaller) and never
goes beyond `dmax1`.

#### 5.3 Correction factor Ci (grows with distance)

```
Eq. 20    X(f) = 0                                    f ≤ 0.4 GHz
          X(f) = X · 3.3833 · (log10 f + 0.3979)      0.4 < f ≤ 0.79
          X(f) = X                                    0.79 < f ≤ 4.2
          X(f) = X · 0.8659 · (1.7781 − log10 f)      4.2 < f ≤ 60
          X(f) = 0                                    f > 60        with X = 15 dB (Tx ES) or 25 dB (Rx ES)
Eq. 21    Z(f) = X(f) / (375 − dmin)
Eq. 22/28 Ci   = Z(f) · (min(di, 375) − dmin)         0 dB at dmin, X(f) at 375 km, constant beyond
```

#### 5.4 Site-shielding attenuation Ah (horizon effect)

```
Eq. 23   Ad = 15 · [1 − exp((0.5 − dh)/5)] · [1 − exp(−εh · f^(1/3))]       dh clamped to 0.5 … 5 km
Eq. 24a  Ah = 20·log10(1 + 4.5·εh·f^(1/2)) + εh·f^(1/3) + Ad               εh ≥ 0
Eq. 24b  Ah = 3·[(f+1)^(1/2) − 0.0001·f − 1.0487]·εh                         0 > εh ≥ −0.5°
Eq. 24c  Ah = −1.5·[(f+1)^(1/2) − 0.0001·f − 1.0487]                         εh < −0.5°
Eq. 25   −10 ≤ Ah ≤ 30 + εh   (clamp)
```

Meaning: a hill on the horizon (εh > 0) shields the station and *shortens* the required distance;
a negative horizon angle *lengthens* it (Ah < 0).

#### 5.5 Mode 1 – great-circle propagation, iterative search

For each azimuth: start at `di = dmin`, evaluate the model, and increase `di = dmin + n·step`
until the loss condition holds or `di ≥ dmax1`. The result is `di` (and which condition stopped the loop).

**(a) 100 MHz ≤ f < 790 MHz (Annex 1 §2, Eq. 26–31)** – p must be 1–50 %

```
Eq. 27a  L1(p) = Lb(p) − Ah
Eq. 29   Lbl(p) = 142.8 + 20·log10 f + 10·log10 p + 0.1·di + Ci                       all-land path
Eq. 30a  Lbs(p) (cold sea, zone B), Eq. 30b (warm sea, zone C)                         all-sea path
Eq. 31   L(p)  = Lbs(p) + [1 − exp(−5.5·(dtm/di)^1.1)] · (Lbl(p) − Lbs(p))            land/sea blend
Eq. 26a  stop when  L(p) ≥ L1(p);   Eq. 26b  or when di ≥ dmax1
```

**(b) 790 MHz ≤ f < 60 GHz (Annex 1 §3, Eq. 32–54)** – p must be 0.001–50 %. Two competing mechanisms:
**ducting / layer reflection (L5)** and **tropospheric scatter (L6)**.

*One-time terms*

```
Eq. 33a  γo = [7.19e−3 + 6.09/(f²+0.227) + 4.81/((f−57)²+1.50)] · f² · 1e−3    dB/km, f ≤ 56.77 GHz  (Eq. 33b: 10 dB/km above)
Eq. 34   γw(ρ) = [0.050 + 0.0021ρ + 3.6/((f−22.2)²+8.5) + 10.6/((f−183.3)²+9.0) + 8.9/((f−325.4)²+26.3)] · f² · ρ · 1e−4
Eq. 35   γwt = γw(3 g/m³) (troposcatter),  γwdl = γw(7.5) (land ducting),  γwds = γw(10) (sea ducting)
Eq. 36   γd = 0.05 · f^(1/3)                                      ducting specific attenuation
Eq. 37   Ac = 6 / (1 + dc)                                        coastal-coupling reduction (dc in km)
Eq. 38   A1 = 122.43 + 16.5·log10 f + Ah − Ac                     minimum ducting loss
Eq. 39a  L3(p) = Lb(p) − A1
Eq. 40   Lf = 25·log10 f − 2.5·[log10(f/2)]²
Eq. 41   A2 = 187.36 + 10·εh + Lf − 0.15·N0 − 10.1·(−log10(p/50))^0.7   minimum scatter loss
Eq. 42a  L4(p) = Lb(p) − A2
```

*Iterated at every di*

```
Eq. 44   γg  = γo + γwdl·(dt/di) + γwds·(1 − dt/di)                with dt = min(dtm, di)       ⚠ Verify dt
Eq. 45   τ   = 1 − exp(−4.12e−4 · dlm^2.41)
Eq. 46   μ1  = [10^(−dlm/(16 − 6.6τ)) + (10^(−(0.496 + 0.354τ)))^5]^0.2      (≤ 1)       uses dlm (inland), NOT dtm - fixed 2026-11-28
Eq. 47   σ   = −0.6 − 8.5e−9 · di^3.1 · τ                         (≥ −3.4)
Eq. 48   μ2  = (2.48e−4 · di²)^σ                                  (≤ 1)
Eq. 49   μ4  = 10^[(−0.935 + 0.0176·ζr)·log10 μ1]  (ζr ≤ 70°);   10^[0.3·log10 μ1]  (ζr > 70°)
Eq. 50   β   = βe · μ1 · μ2 · μ4                                  path-dependent incidence of ducting
Eq. 51   Γ1  = 1.076/(2.0058 − log10 β)^1.012 · exp[ −(9.51 − 4.8·log10 β + 0.198·(log10 β)²)·1e−6 · di^1.13 ]
Eq. 52   C2i = τ · Ci
Eq. 53   L5(p) = (γd + γg)·di + (1.2 + 3.7e−3·di)·log10(p/β) + 12·(p/β)^Γ1 + C2i          ducting
Eq. 54   L6(p) = 20·log10 di + 5.73e−4·(112 − 15·cos 2ζ)·di + (γo + γwt)·di + C2i           troposcatter
Eq. 32a  stop when  L5(p) ≥ L3(p)  AND  L6(p) ≥ L4(p);   Eq. 32b  or when di ≥ dmax1
```

**(c) 60 GHz ≤ f ≤ 105 GHz (Annex 1 §4, Eq. 55–61)** – no correction factor (0 dB above 60 GHz)

```
Eq. 55a  γom = [2e−4·(1 − 1.2e−5·f^1.5) + 4/((f−63)²+0.936) + 0.28/((f−118.75)²+1.771)] · f² · 6.24e−4   (f > 63.26;  Eq. 55b: 10 dB/km otherwise)
Eq. 56   γwm = (0.039 + 7.7e−4·f^0.5) · f² · 2.369e−4
Eq. 57   γgm = γom + γwm
Eq. 58   L7  = 92.5 + 20·log10 f + Ah
Eq. 59a  L8(p) = Lb(p) − L7
Eq. 61   Loss(di) = 20·log10 di + γgm·di + 2.6·[1 − exp(−di/10)]·log10(p/50)
         stop when  L8(p) ≥ Loss(di);  or when di ≥ dmax1
```

**Meaning.** Every term is a piece of path loss: free-space spreading (`20·log10 di`), gaseous
absorption (`γ·di`), a time-statistics term (the `p/β` terms), and distance-dependent corrections.
The loops simply ask "how far must I go before the losses add up to Lb(p)?"

#### 5.6 Mode 2 – hydrometeor (rain) scatter (Annex 2, Eq. 62–83)

Rain scatter couples a transmitter's beam into a receiver's beam through a rain cell, even when the
two are not in line of sight. It does not depend on azimuth, so it produces a single distance **dr**
(a circle). Mode 2 works from `L(p) = Pt − Pr(p)` (Gx is inside Eq. 82), not from Lb(p).

*Rain-height branch (new 2026-11-28).* `rain_height_hR(lat, lon)` and `dmax2(lat, lon)` now select **Eq. 74** inside a
coarse "North America / Europe west of 60° E" box (North America: lon −170…−50, lat ≥ 0; Europe: lon −30…60, lat ≥ 35) and
**Eq. 75** everywhere else, or when no longitude is passed. Baku (≈ 40.4° N, 49.9° E) is in the Europe box: hR = 3.709 km
(Eq. 74) instead of 3.695 km (Eq. 75), dmax2 ≈ 251.1 km instead of 250.6 km - practically no change here. The Eq. 74 formula
and the box boundaries are TIER B (see Section 9).

```
Eq. 63-67  R(p) for 0.001 % < p < 0.3 %, branched by rain-zone group (A,B | C,D,E | F,G,H,J,K | L,M | N,P,Q)
Eq. 68     R(p) = R(0.3%) ^ ( [log10(p/pc) / log10(0.3/pc)]² )    for p ≥ 0.3 %   (R(0.3 %), pc from Table 4)
Eq. 69/70  γR = k · R^α                                           k, α from Table 5 (log-log in f; clamped to 1…40.5 GHz)
Eq. 71     ds = 3.3 · R^−0.08                                     effective rain-cell diameter (km)
Eq. 72     cv = (1 − exp(−2.17·γR·ds)) / (γR·ds)                  scatter transfer function
Eq. 73     Γ  = 6.31e−3 · k · R^(α+0.5) · 10^−0.1                 computed and reported; not used by Eq. 82
Eq. 74     hR = 5.1 − 2.15·log10(1 + 10^((ζ − 27)/25))            North America and Europe west of 60° E   ⚠ Verify (TIER B)
Eq. 75     hR = 5 − 0.075·(ζ − 23)  (23° < ζ ≤ 90°);  5 (−21° ≤ ζ ≤ 23°);  5 + 0.1·(ζ + 21) (−71° ≤ ζ < −21°);  0 below   all other areas (km)
           dmax2 = sqrt(17000 · hR)                               maximum distance for Mode 2   ⚠ Verify
Eq. 76     γwr = 0.06575 · [1 + 3.6/((f−22.2)²+8.5)] · f² · 1e−4
Eq. 78     Lar = 6.5·ln[6·(ri − hR)·1e−5]  if 6·(ri − hR)·1e−5 > 1, else 0
Eq. 79     Ab  = 1.7 + 0.4·R^0.5·(f − 10)·0.005  for 10 ≤ f ≤ 40.5 GHz and Lar ≠ 0, else 0
Eq. 80     do  = 32 + 0.7·ri  (ri < 340 km), else 270
Eq. 81     dv  = 32 + 0.7·ri  (ri < 240 km), else 200
Eq. 82     Lr(p) = 168 + 20·log10 ri − 20·log10 f − Gx + 13.2·log10 cv − Ab − R + Lar + do·γo + dv·γwr
Eq. 62a    stop when Lr(p) ≥ L(p);  Eq. 62b or ri ≥ dmax2;   Eq. 77  ri = dmin + n·step
Eq. 83     Δd = hR / (2·tan εs)   limited to (dr − 50) km        contour offset (reported only)
```

**Outputs of Step 5:** a table of `(azimuth, required km)` for Mode 1 with per-azimuth diagnostics
(εh, dh, Gt, φ, Lb(p), dtm, dlm, dc, Ah, iterations, stop reason), and the Mode 2 distance `dr`.
A failure at one azimuth is logged and skipped; it never aborts the profile.

---

### Step 6 – Combined contour

**Source.** AP7 main body §1.6.

```
d_required(α) = max( d_mode1(α), d_mode2 )
```

Mode 2 is one number (a circle); it only becomes visible where it exceeds Mode 1. Δd (Eq. 83) is shown
as information and is **not** applied to the contour. The result is drawn on the polar plot and the map.

---

### Step 7 – Border distance and I/N analysis

**Purpose.** Turn the contour into a practical yes/no for each azimuth: *does it reach a foreign
country, and is the interference there above the tolerable level?*

**Inputs**

| Input | Source |
|---|---|
| Home country name | user (default Azerbaijan) |
| Contour d_required(α) | Step 6 |
| Pt (after bandwidth correction), Gt(α), Gx (= Gr), Te, B, Pr(p) | Steps 1–3 and 5 |
| Propagation parameters per azimuth (εh, dh, dtm, dlm, dc, N0) | Step 5 diagnostics |
| I/N limit | derived, or manual |

**7.1 Border distance (ray casting).** For each azimuth: project a ray of up to 2000 km from the station
(WGS-84 geodesic); intersect it with the **boundary** of every non-home country polygon (Natural Earth);
the nearest crossing is the border distance. No crossing → "No border found". *Screening only:
Natural Earth is not a legal boundary dataset.* Since 2026-11-28 border detection (`country_borders.py`), path
composition (`path_composition.py`) and the map layer (`middle_pane.py`) all prefer the **same file**,
`data_sources/ne_10m_admin_0_countries.shp`, and only fall back to the `.geojson` when the `.shp` is absent
(`country_borders.borders_file_report()` tells which one is used and warns if both exist).

**7.2 Noise floor and limit**

```
N       = 10·log10( k · Te · B )              [dBW]     (Eq. 127; k = 1.380649e−23 J/K)
Limit   = Pr(p) − N                            [dB]      (I/N at the coordination distance, where I = Pr(p))
```

**7.3 Interference at the border**

```
I   = Pt + Gt(α) + Gx − L_path(d_border)        [dBW]    (AP7 Eq. 1)
I/N = I − N                                     [dB]
```

`L_path` uses the **same model as the contour** for the band:

| Band | L_path(d) |
|---|---|
| 0.1 – 0.79 GHz | Eq. 31 predicted path loss (with Ci) |
| 0.79 – 60 GHz | `min( L5(d) + A1 , L6(d) + A2 )`, labelled *ducting* or *troposcatter* (Ah included, taken from the azimuth's own εh, dh) |
| 60 – 105 GHz | free-space loss + gas: `20·log10 d + 20·log10 f + 92.45 + (γo + γw(7.5))·d` ⚠ *differs from Eq. 61, see Section 9* |

If `d_border < dmin` the result is flagged as approximate.

**7.4 Status of each azimuth**

| Condition | Status |
|---|---|
| no border on this azimuth | `No border found` |
| `required_km ≤ border_km` | `No overlap` |
| overlap and `I/N ≤ limit` | `PASS` |
| overlap and `I/N > limit` | `FAIL` |
| diffraction recheck turns FAIL into PASS | `PASS (diffraction)` |

**Important to understand.** Because the limit and Lb(p) both come from Pr(p), and the border check uses the
same model as the contour, a border that lies *inside* the contour will normally exceed the limit. A plain `FAIL`
therefore means "the contour reaches the border". The only things that can change a `FAIL` are the
diffraction recheck (Step 8) and mitigation (Step 9). Azimuths whose contour is set by Mode 2 may
show `PASS` because the I/N check uses a Mode 1-type loss. The app now says this in the right pane
(a note under the table whenever a FAIL exists) and shows a standing warning about reconstructed equations.

**Export.** Every per-frequency border table has a **Download CSV** button (`core/border_export.py`): azimuth, required /
border km, Gt, I/N, limit, margin, status, mechanism, L_path, diffraction loss / adjusted I/N / adjusted status / warning,
knife-edge ν, h, d1, Earth bulge, DEM samples requested / valid / total, highest terrain, LOS horizon, Earth-curve loss.

---

### Step 8 – Diffraction-loss recheck

Applied **only to FAIL azimuths** (when enabled), because a real mountain between station and border can add
loss that the statistical model does not account for.

#### 8.1 Terrain knife-edge diffraction (ITU-R P.526) – used for status

**Inputs:** DEM (GeoTIFF, EPSG:4326; default `azerbaijan_dem_16bit.tif`), station antenna height above
ground (default 10 m), far-end reference height (default 0 m), frequency, **DEM samples per path (50 – 500, default 100;
UI field "DEM samples per path")**.

**Method** (`core/terrain_diffraction.py`)

1. Sample the DEM at N equally spaced points (N = "DEM samples per path", default 100) along the geodesic from the station to the border point.
2. Line of sight at each sample: `LoS(d1) = (E_es + h_es) + [(E_tg + h_tg) − (E_es + h_es)] · d1 / d`.
3. Height of terrain above LoS, **including the Earth-curvature bulge** (added 2026-11-28):
   ```
   bulge = d1 · d2 / (2 · k · R_E)        k = 4/3, R_E = 6371 km
   h     = E_terrain + bulge − LoS
   ```
   The bulge at the middle of a path is about 9 m at 25 km, 37 m at 50 km, 147 m at 100 km and 588 m at 200 km; before this
   fix it was ignored, which under-estimated the diffraction loss of long paths.
4. Fresnel–Kirchhoff parameter, with `λ = c/f`:
   ```
   ν = h · sqrt( (2/λ) · (1/d1 + 1/d2) )
   ```
5. The sample with the **largest ν** is the single equivalent knife edge (J is increasing in ν). The first and last 2 % of the path are excluded (otherwise ν degenerates next to the terminals).
6. Loss:
   ```
   J(ν) = 6.9 + 20·log10( sqrt((ν − 0.1)² + 1) + ν − 0.1 )     for ν > −0.78
   J(ν) = 0                                                      for ν ≤ −0.78  (clear line of sight)
   ```

**Re-evaluation of I/N.** To avoid counting terrain twice, the base loss is evaluated **without** site shielding Ah:

```
L_path,adj = L_path(Ah = 0) + J(ν)
I/N,adj    = Pt + Gt + Gx − L_path,adj − N
adjusted status = PASS if I/N,adj ≤ limit, else FAIL
```

If the DEM is missing, unreadable or has fewer than 3 valid samples on the path, diffraction is reported as
*unavailable*, the loss is 0 dB and the status stays FAIL.

**DEM validation.** The "Check DEM" button (and an automatic check when "Analyze borders" is pressed) runs
`terrain_diffraction.validate_dem()`: file missing / unreadable, CRS other than EPSG:4326 (error), 8-bit raster (heights clipped to
0-255 m), no declared nodata value, station outside the DEM, nodata or implausible height at the station (warnings).
Problems are shown in the Terrain-diffraction panel and as a notification; the analysis still runs.

**DEM reading and void cells (2026-11-29).** Every function that reads a single DEM cell now treats a value below
**−500 m** (`VOID_FLOOR_M`) as *no data*, even when the GeoTIFF declares no nodata value (the lowest dry land on Earth is ≈ −430 m,
so real terrain is never excluded). This is applied in the same way in three places: `terrain_diffraction._safe_read_dem`
(diffraction profile), `horizon_core.safe_read_dem` (horizon database build) and `map_visualization` (elevation at a point).
When no nodata is declared, `validate_dem` also reads a 1/20-decimated copy of the raster and reports how many void-like cells it
found; the UI shows "✔ DEM looks usable (covers the station, no void cells found)" only when there is no warning. A path sample
that falls on a void cell is simply skipped, so a path crossing many voids has fewer valid samples (see *DEM diagnostics*);
fewer than 3 valid samples makes diffraction *unavailable*.

**DEM diagnostics (new).** Below each border table an expandable "DEM diagnostics" table lists, for every azimuth that went through the
recheck: valid/total DEM samples (⚠ when the DEM does not cover the whole path), spacing, highest terrain (m @ km), knife-edge ν, h,
position d1, Earth bulge, diffraction loss and status. This replaces the per-azimuth printout of `debug_step8.py`.

#### 8.2 Spherical-Earth diffraction (ITU-R P.526-16 §3) – diagnostic only

Reported in the table (columns *LOS Horizon* and *Earth Curve Loss*). It does **not** change I/N or status.

```
a_e   = k · 6371 km,  k = 4/3
d_los = 4.12 · (√h1 + √h2)  km           marginal line-of-sight distance (h in m)
Beyond d_los (f in MHz):
  X  = 2.188  · f^(1/3) · a_e^(−2/3) · d
  Y  = 9.575e−3 · f^(2/3) · a_e^(−1/3) · h          (Y1, Y2 for the two terminals)
  F(X) = 11 + 10·log10 X − 17.6·X                    X ≥ 1.6
  F(X) = −20·log10 X − 5.6488·X^1.425                X < 1.6
  G(Y) = 17.6·sqrt(B − 1.1) − 5·log10(B − 1.1) − 8   B > 2   (B = β·Y, β = 1)
  G(Y) = 20·log10(B + 0.1·B³)                        B ≤ 2
  G(Y) floored at 2 + 20·log10 K   (K from ground constants εr = 22, σ = 0.003 S/m)
  E_rel = F(X) + G(Y1) + G(Y2);   Loss = max(0, −E_rel)
Inside d_los: 0 dB if the path clears the Earth bulge d1·d2/(12.75·k), else 6 dB (grazing).
```

**Meaning.** It is an upper bound on how much a smooth Earth alone attenuates the path (no ducting or
scatter). It helps explain why a very distant border may be physically shielded, but it is not used as a regulatory result.

---

### Step 9 – Mitigation

Shown only when at least one azimuth is still `FAIL`. For the **worst** FAIL azimuth, three sliders are offered:

| Slider | Range | Effect |
|---|---|---|
| Transmit power Pt | base − 20 … base + 5 dBW | lowers I directly |
| Satellite longitude | −180 … 180° | changes δ₀ = sat − station longitude, hence φ and Gt(α) |
| Antenna diameter D | 1 … 15 m | changes D/λ in proportion to D **and Gmax by 20·log10(D/λ ratio)** (fixed 2026-11-28; same efficiency, so D unchanged ⇒ Gmax unchanged) |

While dragging, a cheap preview is shown (path loss and N are unchanged):
`I/N_new = Pt_new + ΔPt_bw + Gt_new + Gx − L_path − N`. When a slider is released, the full
Mode 1 + Mode 2 + combined contour + border table are recomputed in a worker thread
(`run_coordination` → `_analyze_rows`, existing border distances reused). The commit is all-or-nothing:
the stored Pt, Gt geometry and satellite longitude change only if the recomputation succeeded.

---

## 6. Frequency-band applicability

| Band | Mode 1 model | Time % | dmin / dmax1 | Ci | Border I/N loss model |
|---|---|---|---|---|---|
| 0.1 – 0.79 GHz | Eq. 26–31 | 1 – 50 | Eq. 12–18 / Table 3 | yes | Eq. 31 |
| 0.79 – 60 GHz | Eq. 32–54 (L5, L6) | 0.001 – 50 | Eq. 12–18 / Table 3 | yes (C2i = τ·Ci) | min(L5 + A1, L6 + A2) |
| 60 – 105 GHz | Eq. 55–61 | any > 0 | Eq. 17–18 / Eq. 19 | none | FSPL + gases |
| Mode 2 | Eq. 62–83 | > 0.001 | dmin / dmax2 | – | – |

Mode 2 tables (Table 5) cover 1 – 40.5 GHz; outside it k and α are clamped, not extrapolated.

---

## 7. Appendix A – Equation index

| Equation(s) | Meaning | Function | File |
|---|---|---|---|
| AP7 Annex 3 Eq. 84 | great-circle arc ψs | `psi_s` | `core/calculations.py` |
| 85 | satellite elevation εs | `eps_s` | `core/calculations.py` |
| 86–88 | satellite azimuth αs | `alpha_s0`, `alpha_s` | `core/calculations.py` |
| 89 | off-axis angle φ | `phi`, `off_axis_angle_deg` | `core/calculations.py` |
| 90 | Case 1 (no inclination) | `phi_case1` | `core/calculations.py` |
| 91–95 | Case 2 box scan | `phi_case2`, `_scan_min` | `core/calculations.py` |
| 96 | δs = is²/15 | `delta_s` | `core/calculations.py` |
| 97 | G(φ), G1, φm, φr | `gain_at_phi`, `g1_gain`, `phi_m_deg`, `phi_r_deg` | `core/calculations.py` |
| S.465/S.580 | D/λ ↔ Gmax (η = 0.55) | `d_over_lambda_from_gmax`, `gmax_from_d_over_lambda`, `resolve_antenna_defaults` | `core/calculations.py` |
| Operating sector Gt | φ to nearest reachable direction | `_sector_phi_min`, `_sector_gt_and_phi` | `ui/step5_pane.py`, `sector_gt_patch.py` |
| Pt = 10 log W; Pt = EIRP − Gmax | transmit power | `step2_form` | `ui/left_pane.py` |
| ΔPt = 10 log(Bi/Bv) | bandwidth mismatch | `bandwidth_mismatch_db`, `bandwidth_mismatch_factor_db` | `ui/step5_pane.py` |
| S.1430 Eq. 3 / AP7 Eq. 127 | Pr(p) | `pr_p` | `core/Pr_calculations.py` |
| Tables 7–9 | Gr, Pr(p), Te, B lookup | `get_victim_parameters`, `lookup_victim_for_frequency` | `core/tables_data.py`, `ui/step5_pane.py` |
| Eq. 1 / 126 | Lb(p) | `compute_mode1_profile` | `ui/step5_pane.py` |
| 7–8, 9–10, 11 | βe, ζr, N0 | `beta_e`, `reduced_latitude`, `N0` | `core/propagation_calculator.py` |
| 12–18 | dmin | `_dx`, `dmin` | same |
| Table 3, 19 | dmax1 | `dmax1` | same |
| 20, 21, 22/28 | X(f), Z(f), Ci | `correction_X`, `correction_Z`, `correction_Ci` | same |
| 23, 24a–c, 25 | Ad, Ah | `site_shielding_Ad`, `site_shielding_Ah` | same |
| 26–31 | 100–790 MHz model | `Lbl_p`, `Lbs_p`, `predicted_path_loss`, `run_mode1_100_790` | same |
| 32–54 | 790 MHz–60 GHz model | `gamma_o_S3`, `gamma_w`, `gamma_d_S3`, `coastal_coupling_Ac`, `min_loss_A1`, `Lf_S3`, `A2_S3`, `gamma_g_S3`, `tau_S3`, `mu1_S3`, `sigma_S3`, `mu2_S3`, `mu4_S3`, `Gamma1_S3`, `L5_ducting`, `L6_troposcatter`, `run_mode1_790_60000` | same |
| 55–61 | 60–105 GHz model | `gamma_om_S4`, `gamma_wm_S4`, `gamma_gm_S4`, `L7_S4`, `distance_dependent_loss_S4`, `run_mode1_60_105` | same |
| 62–83 | Mode 2 | `R_p`, `gamma_R`, `effective_rain_cell_diameter`, `effective_scatter_transfer_cv`, `rain_height_hR(lat, lon)`, `_in_eq74_region`, `dmax2(lat, lon)`, `Lar`, `Ab`, `do`, `dv`, `Lr_p`, `contour_offset_delta_d`, `run_mode2` | same |
| §1.6 | combined contour | `combine_contours` | `ui/right_pane.py` |
| Eq. 127 / I/N | N, I, I/N | `calculate_IN_ratio`, `calculate_IN_at_distance` | `core/propagation_calculator.py` |
| FSPL + gases | base loss for diffraction / > 60 GHz | `free_space_path_loss_with_gases` | same |
| P.526 knife edge | ν, J(ν), Earth bulge d1·d2/(2kR) | `calculate_knife_edge_diffraction`, `earth_bulge_m` | `core/terrain_diffraction.py` |
| – | DEM integrity check, per-path DEM facts, sample-count clamp | `validate_dem`, `dem_path_diagnostics`, `clamp_num_points` | `core/terrain_diffraction.py` |
| – | Void-cell rule (value < −500 m = no data) | `VOID_FLOOR_M`, `_safe_read_dem`; `safe_read_dem`; elevation-at-point reader | `core/terrain_diffraction.py`; `core/horizon_core.py`; `core/map_visualization.py` |
| – | Horizon profile from DEM | `calculate_horizon_in_direction`, `calculate_horizon_profile` | `core/horizon_core.py` |
| – | Gmax follows the dish (mitigation) | `scale_gmax_for_d_over_lambda` | `core/calculations.py` |
| – | Border-table CSV, DEM-diagnostics formatting | `border_rows_to_csv`, `dem_diagnostics`, `rows_with_dem_diagnostics` | `core/border_export.py` |
| P.526-16 §3 | spherical Earth | `calculate_spherical_earth_diffraction` | `core/propagation_calculator.py` |
| P.837-8 | R0.01 → rain zone | `get_r001_from_txt`, `get_rain_zone_from_r001` | `core/rain_zone.py` |

---

## 8. Appendix B – Data files and diagnostics

### Data files (`data_sources/`, not stored in the repository zip)

| File | Used by | Content |
|---|---|---|
| `horizon_grid.db` | Step 5 | SQLite, precomputed horizon profiles on a ~5 km grid |
| `azerbaijan_dem_16bit.tif` | Steps 5 (horizon DB build), 8, map overlay | DEM, EPSG:4326, 16-bit (default path `BUNDLED_DEM_RELPATH`; override with `LBC_DEM_PATH`). If it is *unsigned* 16-bit, heights below 0 m (Caspian coast, ≈ −28 m) cannot be stored; use `core/dem_probe.py` to check |
| `ne_10m_admin_0_countries.geojson` / `.shp` | Steps 5, 7 | country polygons (land / water; borders) |
| `ne_10m_coastline.shp` | Step 5 | coastline (dc, zone A1/A2, inland test) |
| `R001.TXT` | Step 5 (Mode 2) | ITU-R P.837-8 R0.01 map, 1441 × 2881 grid |
| `ITU_Coordination_Distance_Parameters.xlsx` | Step 3 | digitised Tables 7a–9b |

### Diagnostics

| Tool | What it shows |
|---|---|
| `core/debug_report.py` | Every Step 5 run and every "Analyze borders" writes `last_step5_debug.txt` / `last_step9_debug.txt` (and `app.log`) with all inputs and per-azimuth results |
| `debug_step8.py` | Terminal version of Steps 7-8 (its own numbering calls it "Step 8"): 1 data check (borders file, DEM bounds / dtype / nodata / station value), 2 border table, 3 DEM path table with a what-if knife edge (400 samples + Earth bulge), 4 summary. Options: `--dem`, `--es-height`, `--target-height`, `--no-diffraction`, `--num-points`, `--borders-file`, `--compare-borders`, `--limit`, `--csv-borders`. Requires `run_step5_headless.py` (not in the zip). It does **not** apply the −500 m void rule when it prints the station DEM value (Section 10.4, item 12) |
| `tests/test_fixes.py` | 16 regression tests for the 2026-11-28 fixes (Eq. 46 argument, Eq. 74/75, Earth bulge, DEM diagnostics, Gmax scaling, border-file preference, CSV export) - `python tests/test_fixes.py` |
| `core/inspect_horizon_db.py` | what Step 5 / 8 ingest from `horizon_grid.db` for one station |
| `core/dem_probe.py`, `core/horizon_v2.py`, `core/test_horizon_synthetic.py` | DEM sanity (CRS, nodata, sea cells, share of cells < −500 m), reference horizon implementation with no-data handling (`SUSPICIOUS_LOW_M = −500`) and optional curvature; synthetic tests incl. "sea stored as −32768 with nodata not declared" |
| `sector_gt_patch.py` | unit tests of the operating-sector Gt model |

---

## 9. Known limitations

Listed so the scope of the tool is stated honestly. **Items 1–6 are the ones that most affect the numbers.**
Items that were open in earlier revisions and are now fixed are in Section 10.


1. **Border analysis is self-consistent, not independent** (see Step 7): the limit and the contour derive from the
   same Pr(p), so a plain FAIL means "contour reaches the border". The diffraction recheck is the only discriminating element.
   The UI now states this next to the table.

2. **Horizon profile** is a flat-Earth angle from the DEM without antenna height or refraction (`horizon_core.py`);
   a profile with no valid DEM sample returns −90° (the reference `horizon_v2.py` reports `no_data` instead). Void cells
   (< −500 m) are now ignored, but a `horizon_grid.db` built *before* that fix still contains the old values and is silently
   used by Step 5. ⚠ Rebuild it and verify its stored build parameters.
3. **Above 60 GHz** the contour uses Eq. 61 but the border I/N uses FSPL + gases (and `γo` above 56.77 GHz is a fixed
   10 dB/km). Not relevant for the C- and Ku-band stations studied here.
4. **Natural Earth borders** are cartographic, not legal.
5. **Scope limits:** GSO satellites only; radio-climatic zones B / C (station at sea) are not handled; Mode 2's contour offset Δd (Eq. 83)
    is reported but not applied.

---

## 10. Revisions 2026-11-28 / 2026-11-29: what changed and what is still missing

### 10.1 Fixed in revision 2026-11-28

| # | Item | Files | Effect |
|---|---|---|---|
| 1 | **Eq. 46 used `dtm` instead of `dlm`** at three call sites (contour loop, its `dmax1` re-evaluation, and the border path-loss function) | `core/propagation_calculator.py` | μ1, β and L5 now follow the inland distance. Where dlm ≪ dtm (coastal station, sea in some directions) required distances **grow**: in an illustrative run (6.29 GHz, p = 0.01 %, Lb = 165 dB, dtm = 300, dlm = 0) 133 → 142 km. **Re-run Step 5 and "Analyze borders": saved results from before the fix are stale.** |
| 2 | **Rain height Eq. 74** (North America / Europe west of 60° E) was never used | `core/propagation_calculator.py` | `rain_height_hR` / `dmax2` take the longitude. Baku: hR 3.695 → 3.709 km. Formula and region box are TIER B. |
| 3 | **Earth bulge missing from the knife-edge** | `core/terrain_diffraction.py` | Bulge d1·d2/(2kR), k = 4/3, added to terrain height. Diffraction loss on long paths increases (≈ 147 m at the middle of 100 km). |
| 4 | **Configurable DEM sampling density** | `ui/right_pane.py`, `core/terrain_diffraction.py` | "DEM samples per path" 50 – 500 (default 100), saved with the other drafts. |
| 5 | **DEM validation** | `core/terrain_diffraction.py`, `ui/right_pane.py` | "Check DEM" button + automatic check before "Analyze borders". |
| 6 | **CSV export** of the border table | `core/border_export.py` (new), `ui/right_pane.py` | "Download CSV" under every border table. |
| 7 | **DEM path diagnostics** | `core/terrain_diffraction.py`, `core/border_export.py`, `ui/right_pane.py` | Expandable table with coverage, highest point, knife-edge details per rechecked azimuth. Border rows now carry a compact `diffraction_result["detail"]`. |
| 8 | **Mitigation diameter slider did not update Gmax** | `core/calculations.py`, `ui/right_pane.py` | Gmax += 20·log10(D/λ ratio). D/λ is also scaled by the diameter *ratio*, so an unchanged slider is an exact no-op. |
| 9 | **Border file inconsistency** (`country_borders` → `.geojson`, `path_composition` → `.shp`, map → `.geojson`) | `core/country_borders.py`, `ui/middle_pane.py` | All three prefer the 10 m `.shp`; `.geojson` is a fallback only. |
| 10 | **Notices in the UI** | `ui/right_pane.py` | "FAIL = contour reaches the border" note; standing "reconstructed equations - do not file" warning. |
| 11 | Boltzmann constant 1.38e-23 vs 1.380649e-23 | `core/Pr_calculations.py` | Unified to 1.380649e-23 (≈ 0.002 dB). |
| 12 | Regression tests | `tests/test_fixes.py` (new) | 16 tests, all passing; the DEM profile is mocked, so they need no rasterio / pyproj / NiceGUI. |

### 10.2 Fixed in revision 2026-11-29: reading the DEM correctly

| # | Item | Files | Effect |
|---|---|---|---|
| 13 | **Undeclared void cells were read as terrain.** A DEM that stores -32768 / -9999 without a declared nodata value gave huge negative heights. | `core/terrain_diffraction.py` (`VOID_FLOOR_M`, `_safe_read_dem`) | Cells below -500 m are skipped in the diffraction profile; voids no longer create fake "deep" or "clear" paths. |
| 14 | Same defect in the **horizon-profile reader** | `core/horizon_core.py` (`safe_read_dem`) | Horizon angle eh and distance dh (hence Ah, the off-axis angle and the contour) are no longer distorted by voids. **Needs a rebuilt `horizon_grid.db`.** |
| 15 | Same defect in the **map elevation reader** | `core/map_visualization.py` | Elevation at a point returns `None` for voids. |
| 16 | **`validate_dem` scans for void cells** when no nodata is declared (decimated read) and reports their count; the UI message "DEM looks usable" now depends on it. | `core/terrain_diffraction.py`, `ui/right_pane.py` | A bad DEM is flagged *before* the border analysis runs. |
| 17 | Same threshold in the reference tools | `core/horizon_v2.py`, `core/dem_probe.py` | `SUSPICIOUS_LOW_M = -500` and the "< -500 m" share are reported consistently. |

Checked while preparing this revision: all 16 tests of `tests/test_fixes.py` pass (sandbox without rasterio). **None of the 16 covers the new void rule** (see 10.4, item 2).

### 10.3 Review items deliberately NOT applied (2026-11-28)

| Item from the review notes | Why not |
|---|---|
| "Eq. 97" with G1 = 2 + 15·log(D/λ), 32 − 25·log φ up to 48° | Conflicts with the S.580-type pattern already implemented and documented in Step 1; unverified. See Section 9, item 2. |
| Eq. 74 given as the *same* piecewise formula as Eq. 75 | Eq. 74 is a different (logarithmic) expression; applying the same formula would make the branch pointless. The log form is implemented, flagged TIER B. |
| `d_los = 4.12·√k·(√h1 + √h2)` | 4.12 already contains k = 4/3; adding √k again would overstate the distance. Code and Step 8.2 keep `4.12·(√h1 + √h2)`. |
| Recomputing Gmax from `gmax_from_d_over_lambda` on every diameter change | Would silently replace a filed Gmax by the η = 0.55 estimate; a *ratio* is used instead. |
| Most of the "missing formulas to add" list | Already present in Sections 5.2–5.6 (Eq. 20–54, 76–81, 127) and Appendix A. |

### 10.4 Gap analysis: what is still missing

**A. Must be done on your machine (cannot be settled from the code)**

1. **Rebuild `data_sources/horizon_grid.db`** with the fixed `horizon_core.py` (`python core/build_horizon_grid.py --dem data_sources/azerbaijan_dem_16bit.tif --db data_sources/horizon_grid.db`), unless it was generated after the void fix. Nothing in the app detects an old database; stale eh / dh values change Ah and therefore every contour. Afterwards re-run Step 5 and "Analyze borders" (earlier results are stale, together with the Eq. 46 change of 10.1).
2. **Add tests for the void rule** (none exist): `_safe_read_dem` / `safe_read_dem` return `None` for -32768 with nodata undeclared and for -500.1 but not for -28 m (Caspian); `validate_dem` reports void cells on a synthetic raster (`core/hz_common.py` already has a stub DEM and a `paint()` helper).
3. **Run `core/dem_probe.py` on the real DEM** and read: dtype (signed or unsigned 16-bit?), declared nodata, value at the station, share of cells < -500 m, value over the Caspian Sea. An unsigned 16-bit DEM cannot hold negative heights and the void rule can never fire on it.
4. **Smoke-test the UI** end to end (carried over): Step 5 -> Check DEM -> Analyze borders -> DEM diagnostics -> Download CSV -> drag the diameter slider.
5. Re-run `debug_step8.py` with `run_step5_headless.py` next to it; compare its what-if column with the app at "DEM samples per path" = 400.

**B. Packaging / documentation gaps found in this review**

6. **No `requirements.txt`** (list in 0.1 is reverse-engineered from imports) and no PyInstaller spec, although `app_paths.py` supports a frozen build.
7. `run_step5_headless.py` is referenced by `debug_step8.py` and `core/debug_report.py` but is not in the zip.
8. The zip contains build junk: `__pycache__/` folders (Python 3.12), `core/out.png`, an empty `horizon_debug/`. Remove before delivery.
9. Naming is inconsistent: window title and user-data folder say "Link Budget Calculator" / `LinkBudgetCalculator`, this document says "Earth Station Interference & Coordination-Distance Tool". Pick one.
10. Stale text: `ui/state.py` docstring says the bundled DEM is `azerbaijan_dem.tif` (code uses `azerbaijan_dem_16bit.tif`), the same short name is the default in `tools/prepare_dem_overlay.py` and a comment in `streamlit_map_component.py`; the legacy Streamlit component is unused.

**C. Small code inconsistencies**

11. The −500 m literal is repeated (`VOID_FLOOR_M`, `horizon_core`, `map_visualization`, `validate_dem`, `horizon_v2`); one shared constant would prevent drift.
12. `debug_step8.py` prints the raw station DEM value (no void rule) and says only "nodata not declared"; it should reuse `terrain_diffraction.validate_dem`.

**D. Needs the official ITU text** (unchanged): verify all TIER B equations (dmin / Eq. 12, Eq. 44 dt, dmax2, Eq. 74 and its region box), settle the Eq. 97 constants and add a test with official numbers, verify Eq. 55-56 and the Step 0 bandwidth assumption (B = span / 2).

**E. Functional gaps** (unchanged): independent border check (the FAIL is still tautological, Section 9 item 3); multi-edge diffraction and a DEM covering the neighbouring countries; Eq. 128 Te, zones B / C, non-GSO, applying Mode 2's Δd, a consistent > 60 GHz border model; legal borders for a real filing; automated UI tests and an end-to-end test with real data.