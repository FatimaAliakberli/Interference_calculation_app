# ITU-R Appendix 7 Link Budget Calculator: Presentation Deck

> Source: app.py and the attached ITU-R PDFs only. Anything not verifiable is labelled **Implementation detail** or **Not verifiable from attached PDFs**.

## Presenter pre-read: 9 discrepancies between the brief and the files

| # | Brief says | Files show | Fix |
|---|---|---|---|
| 1 | NiceGUI native desktop | `app.py` is a **Streamlit** wizard (ported from a Java Swing tool) | Say "Streamlit web app (ported from Java Swing)" |
| 2 | Folium, Rasterio, EPSG:4326 | `app.py` uses **GeoPandas** and **pyproj**. The map is drawn by `core/streamlit_map_component.py` (not uploaded) | Confirm in `core/` before claiming |
| 3 | **S.465/S.580** give η = 0.55 and a 3.7 m fallback | **S.465-6** has no η and no 3.7 m. **S.580** not attached. 55% appears in **S.1430 App. 1** (49 dBi, D/λ = 120, "approximately 55% efficiency") | Cite η = 0.55 to **S.1430 App. 1**. Label 3.7 m *Implementation detail* |
| 4 | Step 4 cites "AP7 Main Body Eq. 2" | Main body not attached. **S.1430 Eq. (2)** is exactly Lb(p) = Pt + Gt + Gr − Pr(p). **AP7 Annex 1** cross-references main-body **Eq. (22)**. **AP7 Annex 7 Eq. (126)** has the same structure | Cite **S.1430 Eq. 2** and **AP7 Eq. 22** (via Annex 1) |
| 5 | dtm = dlm = dc = 0 is an ITU procedure | **Annex 1** only defines these terms. The all-sea default is the tool's own choice | Present as a design decision |
| 6 | P.837-8, GPCC V2015, ERA-Interim | Only **P.837-1** attached. Zone maps are in **AP7 Annex 2 Figs. 2–4** and **P.837-1 Figs. 1–3** | Label "per P.837-8 documentation, not in attached set" |
| 7 | Mode 2 contour per Annex 2 | **Annex 2 §4** centres the circle Δd (**Eq. 83**) from the earth station along the beam azimuth. The app centres it on the earth station and reports Δd without applying it (~line 2580) | State as a known simplification |
| 8 | Annex 1 "Eq. 26–61" | App warns several equations were rebuilt from an OCR-corrupted source ("TIER B" in `propagation_calculator.py`). Attached Annex 1 text is partly garbled; the 60–105 GHz stop test is numbered (54a)–(54d), colliding with **Eq. 54** | Do not call this filing-grade without checking an official RR Appendix 7 |
| 9 | Step numbering | `app.py` has two headers, "Step 7" and "Step 8", both titled "Border Analysis & Mitigation" (~lines 2740 and 3170) | Merge as "Steps 7–8" |

---

## Slide 1: Title

**ITU-R Appendix 7 Link Budget Calculator**
Automated coordination-distance screening for satellite earth stations

- Implements **RR Appendix 7** propagation modes (1) and (2)
- Imports ITU SNS filings; exports an interactive PASS/FAIL map

**Visual:** Title slide with a coordination contour over a country map.

**Speaker notes:**
Introduce the tool as a screening aid. The app's own footer says to verify against an official copy of **RR Appendix 7** before any real filing.

---

## Slide 2: Purpose and regulatory context

- Determines the coordination area around an earth station
- Outside the area, interference is considered negligible
- Inside it, detailed case-by-case coordination is needed
- Output: required distance on every azimuth, then border compliance

**Visual:** Diagram of a transmitting earth station, its contour, and a victim station inside versus outside.

**Speaker notes:**
- **AP7 Annex 7 §1**: Tables 7–9 give the parameters for the coordination area when the band is shared with terrestrial services, or with earth stations transmitting in the opposite direction.
- **S.1430 Annex 1 §1** describes the concept. The coordination contour is the set of coordination-distance end points over all azimuths. Stations outside it are excluded from coordination.
- The coordination area is an administrative concept. It uses assumed victim parameters and the known parameters of the transmitting station.

---

## Slide 3: Architecture and tech stack (as found in the code)

- **UI:** Streamlit wizard (`app.py`, 3,226 lines)
- **Core modules:** calculations, Pr_calculations, propagation_calculator, tables_data, country_borders, streamlit_map_component, itu_import, draft_state
- **Libraries visible in app.py:** GeoPandas, pyproj, srtm (optional), xarray/netcdf4 (rain map), Matplotlib polar plot
- **Persistence:** `draft_state` stores draft values for every dialog and field

**Visual:** Layered block diagram: UI → core modules → data files (MDB, DEM, Natural Earth, rain-map NetCDF).

**Speaker notes:**
- `app.py` is a thin UI over `core/`. Only `app.py` was supplied, so `core/` internals are described only as far as `app.py` calls them.
- Optional dependencies fail gracefully:
  - Without pyproj, the azimuth feature and the diffraction recheck are disabled.
  - Without the DEM file, the hillshade toggle is disabled.
  - The srtm fallback is wrapped in try/except.
- Pandas is implied by the MDB import but is not imported in `app.py`.

---

## Slide 4: The 9-step workflow

1. Interferer gain Gt
2. Transmit power Pt
3. Victim parameters Gr/Gx and Pr(p)
4. Required basic loss Lb(p)
5. Coordination distance (mode 1 + mode 2)
6. Blind I/N check
7. – 8. Border analysis and mitigation
9. Map

**Visual:** Flowchart with Steps 1–5 coloured "ITU method" and Steps 6–9 coloured "tool extension".

**Speaker notes:**
Steps 1–5 follow the Appendix 7 logic. Steps 6–9 are the tool's own screening and visualisation layers. The final contour per azimuth is max(mode 1, mode 2). The app attributes this to "AP7 main body §1.6", which was not attached.

---

## Slide 5: Step 1, Interferer horizon gain Gt(α)

- Gain toward the physical horizon, per azimuth
- Computed from the angle φ(α) between the beam and the horizon
- Three modes: direct geometry, Case 1 (no inclination), Case 2 (inclined orbit)
- Reference pattern for G(φ): **Eq. 97**

**Cite:** **AP7 Annex 3, Eq. 84–97**

**Visual:** Fig. 6/7-style azimuth-elevation plot with GSO arcs, the horizon profile and the great-circle arc φ(α).

**Speaker notes:**
- **Geometry (Eq. 84–89):**
  - ψs(i,δ) = arccos(sin ζ sin i + cos ζ cos i cos δ), **Eq. 84**.
  - εs, **Eq. 85**, and αs′, **Eq. 86**, with K = 6.62.
  - αs for east/west satellites, **Eq. 87–88**.
  - φ(α,i,δ), **Eq. 89**.
- **Case 1, no inclination (Eq. 90):** φ(α) = φ(α, 0, δ0).
- **Case 2, inclined orbit (Eq. 91–96):** φ(α) = min over n = 1..4 of φn(α), **Eq. 91**; the four bounding arcs are **Eq. 92–95**; δs = (is/15)², **Eq. 96**.
- Step size 0.5°–1.0°; horizon profile at ≤5° azimuth increments.
- **Pattern (Eq. 97), for D/λ ≥ 35:**
  - Gmax − 2.5×10⁻³(Dφ/λ)² for 0 < φ < φm
  - G1 for φm ≤ φ < φr
  - 29 − 25 log φ for φr ≤ φ < 36°
  - −10 dBi for 36° ≤ φ ≤ 180°
- **G1 (first side lobe), as printed in S.1430 App. 2 Eq. 28:**
  - G1 = −1 + 15 log(D/λ) for D/λ ≥ 100
  - G1 = −21 + 25 log(D/λ) for 35 ≤ D/λ < 100
- **Non-GSO:** **Annex 4** gives φmin = max(εsys − εh, 0) and φmax = 180 − εsys − εh.
- **Important:** the e_ant gain from the MDB is **Gmax**, not Gt. It is only an input to **Eq. 97**, and the app says so explicitly.

---

## Slide 6: Step 2, Transmit power Pt

- **Option A:** Pt = 10·log₁₀(W)
- **Option B:** Pt = EIRP − G (G is the Gmax main-beam gain, not the horizon gain)

**Visual:** Mini-diagram: Pt → feeder → antenna (Gmax) → EIRP.

**Speaker notes:**
- **Where defined:** Pt is the maximum available transmit power in the reference bandwidth at the antenna input (**S.1430 Eq. 1** definition). Pt and Pr(p) must be in the same reference bandwidth B.
- **Why Option B uses Gmax:** EIRP is a main-beam-axis quantity.
- **Caveat:** Option A is labelled "maximum aggregate power (W)". If that wattage is wider than the victim's B (e.g. 4 kHz or 1 MHz), Pt is overstated unless converted to power in B. No bandwidth conversion was visible in `app.py`.
- The W → dBW and EIRP derivations are **Implementation detail** (simple arithmetic).

---

## Slide 7: Step 3, Victim parameters

- Gx/Gr and Pr(p) come from **AP7 Annex 7 Tables 7, 8, 9**
- Pr(p) formula: **S.1430 Eq. 3** (identical to **AP7 Annex 7 Eq. 127**)
- Defaults: Te, Ms, NL, W by frequency

**Visual:** Screenshot of the Step 3 picker next to an excerpt of Annex 7 Table 7b with the matched row highlighted.

**Speaker notes:**
- Pr(p) = 10 log(k·Te·B) + NL + 10 log(10^(Ms/10) − 1) − W dBW. This is **AP7 Annex 7 Eq. 127** and **S.1430 Eq. 3**.
- **Where the tables apply (Annex 7 §1):**
  - **Table 7:** transmitting earth station sharing with terrestrial services.
  - **Table 8:** receiving earth station sharing with terrestrial services.
  - **Table 9:** transmitting earth station sharing bidirectionally with other earth stations.
  - **Table 10:** predetermined coordination distances.
- **Table-selection logic in the code:** table chosen from the filing direction (`grp.emi_rcp`). R → Table 8, E → Table 7. It also tries a frequency match and a best-row scorer.
- **Defaults:**

| Parameter | Default | Source |
|---|---|---|
| Te | 75 / 150 / 300 K for <10 / 10–17 / >17 GHz | **Annex 7 Table 6** and §2.1; **S.1430 Note 1** |
| Ms | 2 / 4 / 6 dB for <10 / 10–17 / >17 GHz | **S.1430 Note 3** |
| NL | 1 dB (FSS) | **Annex 7 §2.2** |
| W | ≤ 0 dB for digital wanted signals | **Annex 7 §2.4** |
| B = 12.5 kHz | not an ITU default | **Implementation detail** |

- **Table 7b** lists B = 4 kHz and 1 MHz for many bands.
- **Naming note:** Annex 7 calls the terrestrial gain Gx. The deck uses "Gr" for the victim gain.

---

## Slide 8: Step 4, Required basic transmission loss

- **Lb(p) = Pt + Gt + Gr − Pr(p)** (dB)
- Must be exceeded for all but p% of the time

**Cite:** **S.1430 Eq. (2)**; **AP7 Annex 1** → main-body **Eq. (22)**; **Annex 7 Eq. (126)** (same form)

**Visual:** Link-budget waterfall: Pt + Gt + Gr − Pr(p) = Lb(p).

**Speaker notes:**
- **S.1430 Eq. 1:** L(p) = Pt − Pr(p), the minimum permissible transmission loss. **Eq. 2** adds the antenna gains to give the basic loss.
- **Mode 2 is different:** it uses L(p) = Pt − Pr(p), with Gx folded into **Eq. 82**. `_compute_mode2_and_combine` documents this.
- **Non-GSO:** gain varies with time. **Annex 7 Eq. 125–126** uses pν = 100p/pn and Gen. **S.1430 §5.1** gives a similar method.
- Whether the app computes this inside a separate Step 4 block or inside Step 5 could not be confirmed.

---

## Slide 9: Step 5, Coordination distance framework

- Distance found by iteration: di = dmin + i·s
- Stops when predicted loss ≥ required loss, or d ≥ dmax
- Final contour = max(mode 1, mode 2) per azimuth
- Horizon shielding Ah modifies the required loss

**Visual:** Flowchart of the iteration loop, plus a polar contour with a horizon-angle overlay.

**Speaker notes:**
- **Iteration:** **Annex 1 Eq. 28a, 43 and 60** use di = dmin + i·s. The app step default is 1 km (**Implementation detail**).
- **Mode 1 bands (Annex 1 §2–4):**
  - 100–790 MHz: p range 1–50%.
  - 790 MHz–60 GHz: p range 0.001–50%.
  - 60–105 GHz: p range 0.001–50%.
  - The app's dispatcher uses 0.1–0.79 / 0.79–60 / 60–105 GHz and raises an error outside 100 MHz–105 GHz.
- **Site shielding Ah (Annex 1 §1):**
  - dh is clamped to 0.5–5.0 km.
  - **Eq. 23:** Ad = 15[1 − exp((0.5 − dh)/5)][1 − exp(−εh f^(1/3))].
  - **Eq. 24a–c:** Ah by horizon angle. Text extraction is garbled; verify against the official PDF.
  - **Eq. 25:** −10 ≤ Ah ≤ 30 + εh.
  - A positive horizon angle gives positive Ah and reduces the required loss. A negative angle gives negative Ah and increases it.
- **Limits:** dmin and dmax1 are in main-body §4.2 and §4.3 (not attached).
- The default p rule (1% below 10 GHz, 0.01% above) is the tool's rule of thumb. The **Annex 7** tables give service-specific p.

---

## Slide 10: Step 5, Mode 1 equations by band

- Three models, picked by frequency
- Each iterates until its loss test is met

**Cite:** **AP7 Annex 1 §2–4 (Eq. 26–61)**

**Visual:** Three-lane diagram, one lane per band, showing which equations compute L1 / L3+L4 / L8, then the stop test.

**Speaker notes:**

**100–790 MHz (Eq. 26–31)**
- **Eq. 26a/b:** stop test.
- **Eq. 27a/b:** L1 = Lb − Ah (auxiliary contour: Lbq − Ah).
- **Eq. 28a** gives di. **Eq. 28b** gives the correction Ci = Z(f)(di − dmin), with Z from main-body **Eq. 21**. Ci is capped at its 375 km value.
- **Eq. 29:** wholly land. **Eq. 30a/b:** wholly sea (Zone B/C). **Eq. 31:** blends them using dtm.

**790 MHz–60 GHz (Eq. 32–54)**
- **Eq. 32a:** both the ducting loss L3 and the troposcatter loss L4 must be met.
- Gaseous attenuation: **Eq. 33–35**.
- Ducting: **Eq. 36** (γd = 0.05 f^(1/3)), **Eq. 37** (Ac), **Eq. 38** (A1), **Eq. 39** (L3), **Eq. 53**.
- Troposcatter: **Eq. 40–42** (L4), **Eq. 54**.
- Zone parameters: **Eq. 45–50** (τ, μ1, σ, μ2, μ4, β). **Eq. 51** gives Γ1; **Eq. 52** gives C2i.

**60–105 GHz (Eq. 54a–61)**
- Gaseous attenuation: **Eq. 55–57**.
- Fixed loss: **Eq. 58** L7 = 92.5 + 20 log f + Ah.
- Required distance-dependent loss: **Eq. 59a** L8 = Lb − L7.
- Distance-dependent loss: **Eq. 60–61** (free-space spreading plus a time term and gaseous absorption).
- The correction is 0 dB above 60 GHz.

---

## Slide 11: Step 5, Mode 1 worst-case defaults (dtm = dlm = dc = 0)

- No path-profile data? Assume an all-sea path
- This gives the lowest loss and therefore the largest contour
- **Tool's design choice, not a prescribed ITU procedure**

**Visual:** Contour comparison: all-sea (large) versus a land-path case (smaller), with the dtm and dc axes marked.

**Speaker notes:**
- **What Annex 1 says:** "As the eventual mix of zones along a path is unknown, all paths are treated as if they are potential land and sea paths." It runs both calculations and interpolates. It also defines:
  - **dtm:** longest continuous land distance, Zone A1+A2.
  - **dlm:** longest continuous inland distance, Zone A2.
  - **dc:** distance from a land-based earth station to the coast.
- **Effect of zero in the equations** (from the structure printed in Annex 1):
  - **Eq. 31:** the blend weight 1 − exp(−5.5(dtm/di)^1.1) is 0, so L = Lbs (the sea loss).
  - **Eq. 45:** dlm = 0 gives τ = 0.
  - **Eq. 46:** μ1 depends on dtm.
  - **Eq. 37:** the app's help text states Ac = 6/(1 + dc), so dc = 0 gives Ac = 6 dB, the maximum coastal-duct coupling.
- **How to word it:** "Conservative screening default." Do not say "ITU worst-case procedure". The attached text only says dc is zero "in other circumstances".

---

## Slide 12: Step 5, Mode 2 (rain scatter)

- Valid 1 GHz – 40.5 GHz; p range 0.001%–10%
- Rain zone → rain rate R(p) → scatter geometry → loss Lr(p)
- Required distance dr = first ri where Lr ≥ L(p)

**Cite:** **AP7 Annex 2, Eq. 62–83**

**Visual:** Rain-scatter geometry (earth station beam to rain height, common volume at half the path, offset circle), next to the app's centred-circle simplification.

**Speaker notes:**
- **Frequency range:** per the Annex 1 intro, outside 1 GHz–40.5 GHz the required distance is set to the minimum coordination distance (main-body Eq. 13–18).
- **Stop test:** **Eq. 62a** (Lr ≥ L) or **62b** (ri ≥ dmax2). dmax2 is latitude dependent through hR (**Annex 2 §2**).
- **Rainfall rate:**
  - **Eq. 63–67** cover the grouped zones A,B / C,D,E / F–K / L,M / N,P,Q for 0.001% < p < 0.3%.
  - **Eq. 68** with **Table 4** (R0.3% and pc) covers p ≥ 0.3%.
- **Rain attenuation:**
  - k and α from **Table 5** (vertical polarisation), interpolated log-f, log-k, linear-α.
  - **Eq. 69–70:** γR = k R^α.
  - **Eq. 71:** effective rain-cell diameter ds = 3.5 R^(−0.08).
  - **Eq. 72** gives Cv; **Eq. 73** gives the extra attenuation outside the common volume.
- **Rain height hR:** **Eq. 74** (North America and Europe west of 60° E) and **Eq. 75a–e** (rest of world).
- **Water vapour:** **Eq. 76** uses ρ = 7.5 g/m³.
- **Iteration:** **Eq. 77** ri = dmin + i·s. **Eq. 78** Lar above the rain height. **Eq. 79** Rayleigh correction. **Eq. 80–81** effective path lengths. **Eq. 82** path loss Lr.
- **Geometry:** **Eq. 83** Δd = hR/(2 tan εs), limited to dr − 50 km, circle centred Δd from the earth station along the beam azimuth.
- **Limitation to disclose:** the app computes Δd but does not apply it. It uses a circle centred on the earth station (discrepancy 7).
- **Requirement for mode 2:** rain_zone, elevation_angle and gx must be provided. Otherwise mode 2 fails but mode 1 results are kept.

---

## Slide 13: Step 5, Combined contour and outputs

- Final distance per azimuth = max(d1, dr)
- dr is a single value, applied on all azimuths
- Output: polar contour plot and table

**Visual:** Polar contour plot with mode 1 as a blue lobe, mode 2 as a red circle and the combined envelope as a thick black line.

**Speaker notes:**
- `final_contour_result = [(az, max(d1, d2))]` in `_compute_mode2_and_combine`.
- Step 7 mitigation re-runs use the same function (`_recompute_contour`), so the same rule applies everywhere.
- The rule is cited in the code as "AP7 main body §1.6", which was not attached. **Annex 7** also confirms limits on the supplementary contour (between dmin and dmax1).
- The polar plot uses Matplotlib with north at the top and clockwise azimuth.

---

## Slide 14: Step 6, Blind I/N check

- Tests interference at a user-chosen test distance
- Uses worst-case victim parameters (Gx, Te, B)
- PASS if I/N ≤ limit

**Visual:** Screenshot of the four metrics (L, N, I, I/N) with the green PASS banner.

**Speaker notes:**
- **Formula (from the app caption):** I = Pt + Gt + Gx − L_path(d_test); N = 10 log(k·Te·B); I/N = I − N.
- **Loss model:** the same mode 1 loss as Step 5 (**Annex 1** equations), evaluated at the test distance.
- N follows the first term of **Eq. 127**.
- **Default limit:** −10 dB, labelled "S.1327 Fixed Service". **S.1327** was not attached, so treat −10 dB as **Implementation detail**.
- **The 1% floor:** below p = 1% the **Eq. 29–31** land/sea blend goes complex-valued. The app notes this.
- **Why blind:** checking I/N at the coordination distance is circular (I equals Pr(p) there by definition). A test distance, such as a neighbouring border, proves compliance before the victim's location is known.

---

## Slide 15: Steps 7–8, Border analysis and mitigation

- Ray-cast each azimuth to the nearest foreign border (Natural Earth)
- If required distance > border distance, compute I/N at the border
- Limit = Pr(p) − N by default; manual override available
- Mitigation sliders: Pt, satellite longitude, antenna diameter

**Visual:** Polar plot with border polygons, green/red azimuth sectors, and the sliders beside it.

**Speaker notes:**
- **Border search:** `borders.find_border_distances(lat, lon, azimuths, home_country_name, max_distance_km=2000)`. The home country is excluded. Matching is case-insensitive on the Natural Earth NAME / NAME_LONG / ADMIN fields.
- The `country_borders` module was not attached, so the "10m Admin-0" resolution and the ray-casting method are unverified. The code says the data is auto-downloaded from Natural Earth. If unavailable, manual border distances are used.
- **Overlap test:** required_km > border_km.
- I/N at the border uses the azimuth's horizon angle and distance, and Gt(α) from the Step 5 diagnostics.
- **Derived limit:** Pr(p) − N = NL + 10 log(10^(Ms/10) − 1) − W (algebra from **Eq. 127**). With NL = 1 dB and Ms = 4 dB, that is about +2.8 dB, a short-term criterion. This is why the app prefers it to the generic −10 dB.
- **Mitigation:** results update the contour through `_recompute_contour()`, and a banner shows the active Pt, satellite longitude and antenna diameter.

---

## Slide 16: Optional P.526 knife-edge diffraction recheck

- Runs only on azimuths that FAIL the plain I/N check
- Adds a P.526 knife-edge diffraction loss computed from a DEM
- Reported alongside the original result, never replacing it

**Cite:** **ITU-R P.526-16 §4.1, Eq. 26 and Eq. 31**

**Visual:** Terrain-profile cross-section with the knife-edge obstacle, h, d1, d2 labelled, and a before/after I/N bar.

**Speaker notes:**
- **Parameter ν (Eq. 26):** ν = h·√((2/λ)(1/d1 + 1/d2)).
- **Practical form (Eq. 33):** ν = 0.0316·h·√(2(d1+d2)/(λ·d1·d2)), with h and λ in metres and d in km.
- **Loss (Eq. 31):** J(ν) = 6.9 + 20 log(√((ν−0.1)² + 1) + ν − 0.1) dB. Valid for ν > −0.78, zero otherwise (see the Bullington notes in §4.6).
- **Inputs:** earth station antenna height (default 10 m), target height, DEM GeoTIFF path.
- **Failure handling:** if the DEM is missing or unreadable, the recheck is silently skipped for that azimuth.
- **Output columns:** diffraction loss, I/N with diffraction, and "PASS (diffraction)" status.
- **Scope:** an app extension, outside the Appendix 7 contour method. AP7 already handles local-horizon effects in the contour through Ah (**Eq. 23–25**).
- **Implementation detail:** `prop.calculate_path_loss_with_diffraction` was not attached. Confirm there whether it uses **Eq. 31** directly or the Bullington method, and how it picks the obstacle.

---

## Slide 17: Step 9, Map visualisation

- Interactive map: earth station, coordination contour, PASS/FAIL sectors
- Optional DEM hillshade overlay
- Contour uses the Step 5 final result

**Visual:** Map screenshot with the contour, red/green sectors and the hillshade toggle.

**Speaker notes:**
- **Implementation:** `map_ui.render_coordination_map(...)` takes the parameters, the active contour, the border rows and `dem_path`.
- **Hillshade:** reads the GeoTIFF from `LBC_DEM_PATH`, default `data_sources/azerbaijan_dem.tif`. If missing, the toggle is simply disabled.
- **Not verified (module not attached):** Folium, EPSG:4326 and the Rasterio hillshade. Folium and Leaflet use WGS84 lat/lon inputs, but confirm in `core/streamlit_map_component.py` before saying so on a slide.

---

## Slide 18: Data sources and integrations

| Data | Source | Used for |
|---|---|---|
| Filings | ITU SNS `.mdb` | Station, satellite, frequency, antenna gain |
| Rain zones | **AP7 Annex 2 Figs. 2–4**; **P.837-1 Figs. 1–3** | Zone letters A–Q |
| R0.01 map | P.837-8 digital map (xarray/NetCDF) | Auto zone detection |
| Borders | Natural Earth | Border ray-casting |
| Coastline | `ne_10m_coastline.shp` (GeoPandas) | Coastline in the propagation dialog |
| Terrain | Horizon grid DB (DEM-derived), srtm fallback, GeoTIFF DEM | Horizon profile, station altitude, diffraction, hillshade |
| Parameters | **AP7 Annex 7 Tables 6–10**, **S.1430** | Gx, Te, Ms, Pr(p) |

**Visual:** Data-flow diagram from sources to workflow steps.

**Speaker notes:**
- **MDB import (`itu_import.load_mdb`):** tries access-parser, then mdbtools, then pyodbc, and only fails if none works.
  - `e_stn` is required; `geo`, `non_geo`, `grp` and `e_ant` are optional.
  - `e_stn.sat_name` links the station to its satellite in `geo` or `non_geo`.
  - `e_stn.long_nom` gives the orbital longitude.
  - `grp.freq` and `grp.emi_rcp` (E/R) give the frequencies and direction.
  - `e_ant` gives Gmax and the diameter.
- **Annex 7 §1** notes that earth-station parameters reach the Radiocommunication Bureau in Appendix 4 format.
- **R0.01 values in P.837-1 Table 1 (0.01% row, OCR-extracted, verify):**

| Zone | R0.01 (mm/h) |
|---|---|
| A | 8 |
| B | 12 |
| C | 15 |
| D | 19 |
| E | 22 |
| F | 28 |
| G | 30 |
| H | 32 |
| J | 35 |
| K | 42 |
| L | 60 |
| M | 63 |
| N | 95 |
| P | 145 |
| Q | 115 |

- The app infers the zone by matching the map's R0.01 to the nearest zone value, and lets the user override it.
- **Not verifiable from attached PDFs:** GPCC V2015 and ECMWF ERA-Interim as the basis of the P.837-8 map. Rasterio is also unconfirmed.

---

## Slide 19: Smart defaults and fallbacks

| Missing input | Fallback | Basis |
|---|---|---|
| Antenna D/λ | D/λ = (1/π)·√(10^(Gmax/10)/η), η = 0.55 | **S.1430 App. 1** (55%). **Annex 3** gives 20 log(D/λ) ≈ Gmax − 7.7 |
| Gmax and D both missing | 3.7 m diameter | **Implementation detail** |
| Rain zone | Auto-detect from Lat/Lon (P.837-8 R0.01 map), manual override | Implementation; zones from **Annex 2 Figs. 2–4** |
| Victim Te, Ms, NL, W | Table 6, S.1430 Note 3, Annex 7 §2.2/§2.4 | **AP7 Annex 7**; **S.1430** |
| Victim Gx, Pr(p) | Auto-queried from Tables 7/8/9 by imported frequency | **AP7 Annex 7** |
| Path-profile data | dtm = dlm = dc = 0 (all-sea) | Implementation; conservative |
| Horizon data | dh = 0.5 km when unknown (Eq. 23 text) | **AP7 Annex 1 §1** |
| DEM | Skip hillshade or diffraction silently | Implementation |

**Visual:** "Missing data → default → source" table with traffic-light tags (ITU-cited vs implementation).

**Speaker notes:**
- **Efficiency numbers:** η = 0.55 gives 20 log(D/λ) = Gmax − 7.34. **Annex 3**'s 7.7 corresponds to η ≈ 0.60. The difference is about 0.4 dB, which is worth knowing if asked.
- **Rain zone:** the P.837-8 map lookup is one of the items that could not be checked against attached documents.
- **Direction for victim lookup:** in the code, `grp.emi_rcp` sets the table, and a heuristic is used when it is blank.

---

## Slide 20: Validation, limitations and Q&A prep

- **Screening tool.** Verify against an official **RR Appendix 7** before filing.
- **Known limits:** mode 2 circle not offset by Δd; Annex 1 equations partly reconstructed (TIER B); Pt bandwidth basis; p ≥ 1% floor for 100–790 MHz.
- **Strengths:** automatic MDB import, auto defaults, border compliance, diffraction recheck, map.

**Visual:** Two-column "Known limitations / Planned work" slide.

**Speaker notes (likely questions):**
- **Why is the contour so large?** Because of the worst-case all-sea default (Slide 11), and the app's own caution about the reconstructed equations.
- **Is dtm = 0 an ITU rule?** No. **Annex 1** defines the terms; the default is the tool's design choice.
- **Why does Step 7 use Pr(p) − N rather than −10 dB?** It matches the scenario's actual victim criterion (Slide 15).
- **Is the P.526 recheck part of Appendix 7?** No. It is a separate refinement.
- **Why not full mode 2 geometry?** It needs the beam azimuth. The app computes Δd (**Eq. 83**) but does not apply it.

---

## Appendix: Citation cross-reference

| Topic | Document | Equation / section |
|---|---|---|
| Horizon geometry, φ(α) | **AP7 Annex 3** | Eq. 84–96 |
| Antenna pattern | **AP7 Annex 3** | Eq. 97 |
| Non-GSO horizon gain (TIG) | **AP7 Annex 4** | §1 |
| Antenna reference pattern | **S.465-6** | G = 32 − 25 log φ; −10 dBi for 48°–180° |
| Pr(p) | **AP7 Annex 7** / **S.1430** | Eq. 127 / Eq. 3 |
| Te defaults | **AP7 Annex 7** / **S.1430** | Table 6 / Note 1 |
| Ms defaults | **S.1430** | Note 3 |
| Basic loss | **S.1430**; **AP7 Annex 7** | Eq. 2; Eq. 126 |
| Site shielding Ah | **AP7 Annex 1** | Eq. 23–25 |
| Mode 1, 100–790 MHz | **AP7 Annex 1** | Eq. 26–31 |
| Mode 1, 790 MHz–60 GHz | **AP7 Annex 1** | Eq. 32–54 |
| Mode 1, 60–105 GHz | **AP7 Annex 1** | Eq. 54a–61 |
| Mode 2 | **AP7 Annex 2** | Eq. 62–83, Tables 4 and 5 |
| Rain zone maps | **AP7 Annex 2**; **P.837-1** | Figs. 2–4; Figs. 1–3, Table 1 |
| Tables of system parameters | **AP7 Annex 7** | Tables 6, 7a–c, 8a–d, 9a–b, 10 |
| Knife-edge diffraction | **P.526-16** | §4.1, Eq. 26, 31 (33 in practical units) |
