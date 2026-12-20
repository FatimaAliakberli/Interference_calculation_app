# Example usage: earth station BAKU at 6.2875 GHz
 
A complete, step-by-step run of the Earth Station Coordination Tool on the ITU filing of the station **BAKU**.
Every number below comes from the real run whose result files are in [`docs/results/`](docs/results/)
(`coordination_distance_mode1.csv`, `border_analysis_6_2875GHz.csv`) and the screenshots in [`docs/images/`](docs/images/).
Intermediate values (A1, A2, L3, L4, ...) were reproduced by calling the project's own functions in
`core/propagation_calculator.py` with the inputs stored in the CSV, so they equal what the application computes.
 
> **Revision:** 2026-12-21. Replaces the earlier version, which used assumed inputs (zone, horizon, border distance, DEM ridge).
> This version contains **no assumed inputs**: horizon, path composition, borders and DEM are the application's own results.
> The technical comparison with the BR GIBC calculation is in the report in [`docs/`](docs/); Section 11 summarises it.
 
---
 
## 0. What was run, and two ways to run it
 
The saved result files come from **one specific configuration** (call it *Run S*, "as saved"):
 
| Setting | Run S (as saved, the CSV files) | Run G (GIBC-comparable, see Section 11) |
|---|---|---|
| Frequency | 6.2875 GHz, transmit, beam CUP | same |
| Victim row | **Table 7b, digital (N)** row | Table 7b, **analogue (A)** row |
| Gt mode | **`sector_arc`** (what-if) | **`fixed_pointing`** (default, filed direction) |
| Horizon | from DEM, antenna 0 m, curvature off | same (or none, to mimic GIBC) |
| Home country for borders | Azerbaijan | Azerbaijan |
 
> `sector_arc` assumes the dish can point anywhere on the geostationary arc inside the filed operating sector (120°-240°).
> It is **not comparable with GIBC** and every result row carries that flag. Use `fixed_pointing` for a GIBC-like result.
> Note also that the *Worst case* option would have chosen the analogue row (see 3.2); Run S used the digital row deliberately.
 
**How to read the numbers:** every value is tagged
 
| Tag | Meaning |
|---|---|
| **[FILING]** | read from the ITU `.mdb` |
| **[TABLE]** | read from Appendix 7 Tables 7-9 (`ITU_Coordination_Distance_Parameters.xlsx`) |
| **[DEM]/[GIS]** | measured at the station from the DEM / the land and coastline data |
| **[CALC]** | computed from AP7 formulas |
| **[CSV]** | read from a result file |
 
---
 
## 1. Step 0: import of the filing
 
| Item | Value | Source |
|---|---|---|
| Station | **BAKU** (notice ID 2) | `e_stn` [FILING] |
| Position | **40.4678 °N, 49.4794 °E** (shown with more digits, 40.46778° / 49.47944°, in Propagation Parameters) | `e_stn` D-M-S converted to decimal [FILING] |
| Satellite | **AZERSAT-46E, 46.0 °E**, GSO | `e_stn.long_nom` [FILING] |
| Operating azimuth sector | **120° to 240°** | `e_stn.azm_fr / azm_to` [FILING] (overlay, and the sector for `sector_arc`) |
| Gmax | **55.40 dBi** | `e_ant.gain`; D/λ = **252.74** from Gmax with η = 0.55 [CALC] |
| Frequency | **6.2875 GHz** (6287.4922 - 6287.5078 MHz), Tx | `grp` centre frequency [FILING] |
| Bandwidth | **16 kHz** | the filing's own bandwidth column [FILING] |
| Maximum power density | **-47.30 dBW/Hz** | `emiss.pwr_ds_max` [FILING] |
| Station altitude | **260 m** | DEM at the station [DEM] |
 
Sanity checks: λ = c/f = 0.2998/6.2875 = 0.04768 m, so D = 252.74 × 0.04768 ≈ 12.05 m, which is a normal 12 m dish with ~55 dBi at C-band.
 
> **What changed since the old example:** the transmit power is no longer `grp.pwr_max` (35.2 dBW) and the bandwidth is no longer
> "half the span". The tool now reads the **power density** `emiss.pwr_ds_max` and the filing's own bandwidth (16 kHz). See Step 2.
 
---
 
## 2. Step 1: antenna gain towards the horizon, Gt
 
![Step 1 screen](docs/images/ui_step1_alpha_horizon.png)
 
### 2.1 Satellite direction (AP7 Annex 3, Eq. 84-88) [CALC]
 
With ζ = 40.4678°, i = 0, K = 6.62 and δ = 46.0 - 49.4794 = **-3.48°** (satellite west of the station):
 
```
Eq. 84  psi_s = acos( cos(40.4678°)·cos(3.48°) )                      = 40.59°
Eq. 85  eps_s = asin( (K·cos psi_s - 1) / sqrt(1 + K² - 2K·cos psi_s) ) = 43.07°   satellite elevation
Eq. 86-88  delta < 0  =>  alpha_s = 360° - alpha_s0                    = 185.38°   satellite azimuth
```
 
The Step 1 screen shows **α = 185.3773°** and **εh = -0.0127°** for that direction (highest terrain in direction α is at 18.0 km,
radius 100 km, step 0.5 km). The comparison report quotes the same pointing as 185.35° / 43.07° (rounded); GIBC prints the same pointing.
 
### 2.2 Off-axis angle and gain
 
```
Eq. 89  phi = acos( cos eh · cos eps_s · cos(alpha - alpha_s) + sin eh · sin eps_s )
```
 
On the screen: **φ = 43.0862°** (button *Calculate φ*). The pattern is the default **`s580`** (ITU antenna pattern APEREC015V01, ITU-R S.580-6 envelope):
 
```
G(phi) = Gmax - 2.5e-3 (D/λ · phi)²      0      <= phi < phi_m (0.357°)
G(phi) = G1 = -1 + 15 log(D/λ) = 35.04   phi_m  <= phi < phi_r (0.573°)
G(phi) = 29 - 25 log(phi)                phi_r  <= phi <= 20°
G(phi) = -3.5 dBi                        20°    <  phi <= 26.3°
G(phi) = 32 - 25 log(phi)                26.3°  <  phi < 48°
G(phi) = -10 dBi                         48°    <= phi <= 180°
```
 
> **What changed:** the old example used the `ap7` pattern (29 - 25 log φ up to 36°, then -10 dBi). The `s580` envelope is now the default;
> `ap7` is still selectable (`--pattern ap7`). At φ = 43.09°: `32 - 25·log10(43.09)` = **-8.84 dBi** (GIBC prints -8.9 dBi near azimuth 185°).
 
### 2.3 The three Gt modes in this example
 
| Gt mode | Gt over the 72 azimuths | Where used |
|---|---|---|
| `fixed_pointing` (default) | -10.0 to -8.9 dBi (towards the horizon the dish is always ≥ 43° off axis) | comparable with GIBC |
| `sector_arc` (**Run S**) | **-10.01 to -3.50 dBi** [CSV] | what-if, "not for filing" |
| `manual_single_value` | one value for all azimuths | quick checks |
 
Inside the sector with `sector_arc`, φ is the smallest angle to any direction the dish could take, so Gt rises to -3.5 dBi
(the S.580 plateau at 20-26.3°). Examples from the CSV: azimuth 90° φ = 35.8°, Gt = -6.83 dBi; azimuth 105°-125° Gt = -3.50 dBi; azimuth 285° and above Gt = -10 dBi.
 
---
 
## 3. Step 2: Pt, transmit power
 
![Step 2 screen: bandwidth factor card](docs/images/ui_step2_bandwidth_factor.png)
 
The filing gives a power **density**, so Pt is referred to the victim's reference bandwidth B (Step 3):
 
```
Pt = emiss.pwr_ds_max + 10·log10(B_victim)
   = -47.30 + 10·log10(1·10⁶) = -47.30 + 60.00 = 12.70 dBW      (digital row, B = 1 MHz, Run S)
   = -47.30 + 10·log10(4·10³) = -47.30 + 36.02 = -11.28 dBW     (analogue row, B = 4 kHz, Run G / GIBC)
```
 
The bandwidth factor card of the screenshot: B interferer = 16 kHz, B victim = 1 MHz, raw factor `10·log10(16e3/1e6)` = **-17.96 dB**.
Because the interferer is narrower than B, "all of your power falls inside the reference band" and **no reduction is applied**
(the card is information only). With a density in the filing the old rule "ΔPt when Bi < Bv" is **not applied on top**.
 
| Case | Pt used |
|---|---|
| Tx group **with** density (this example) | density + 10 log B_victim = **12.70 dBW** |
| Tx group **without** density | `grp.pwr_max`, then the Bi/Bv rule (reduction only) |
| Rx group (victim is terrestrial transmitter) | **Table 8** terrestrial Pt, never the earth station's own power |
| Pt typed by the user | kept as typed |
 
---
 
## 4. Step 3: victim parameters (one table row)
 
Transmitting group, so the tables are searched **7 → 9 → 8**; Table 7b has the column *Fixed-satellite 5.725-7.075 GHz* [TABLE]:
 
| Parameter | **A** analogue | **N** digital (**used in Run S**) |
|---|---|---|
| p0 / n | 0.01 % / 2 | 0.005 % / 2 |
| **p** | 0.005 % | **0.0025 %** |
| Gx (= Gr) | 46 dBi | **46 dBi** |
| Te | 750 K | **750 K** |
| B | 4 kHz | **1 MHz** |
| Pr(p) | -131 dBW | **-103 dBW** |
 
### 4.1 What the tool derives from the row [CALC]
 
```
N       = 10·log10(k·Te·B) = 10·log10(1.380649e-23 × 750 × 1e6) = -139.85 dBW
Limit   = Pr(p) - N        = -103.00 - (-139.85)                  = 36.85 dB      (border I/N limit, see screenshot in Step 7)
Check, Eq. 127:  N + NL + 10·log10(10^(Ms/10) - 1) - W = -139.85 + 0 + 36.998 - 0 = -102.85  ≈ -103 dBW ✔
```
 
### 4.2 The time percentage p comes from the same row
 
`p = 0.0025 %` is read from the row, not typed. The first line of `coordination_distance_mode1.csv` records it:
`# p_percent = 0.0025 % (source: p = 0.0025 % from Table 7b 5.725-7.075 GHz, digital row (p0 0.005 %, n 2))`.
If you type a p that differs from the row, the tool flags it and writes both values to the CSV header.
 
### 4.3 Worst case would have chosen the analogue row
 
```
A:  Gr - Pr(p) = 46 - (-131) = 177 dB   <- larger, so "Worst case" picks the analogue row
N:  Gr - Pr(p) = 46 - (-103) = 149 dB
```
 
`WORST` ranks by Gr - Pr(p) only (this is covered by a test and documented, not changed). The A row is what GIBC prints
(p = 0.0050 %, 165.7 dB, 119.7 dB), so use it when you want to compare with GIBC.
 
---
 
## 5. Step 4: required basic transmission loss
 
```
Eq. 1   Lb(p) = Pt + Gt(alpha) + Gr - Pr(p)
              = 12.70 + Gt + 46 + 103 = 161.70 + Gt
```
 
| Gt | Lb(p) |
|---|---|
| -10.00 dBi (Gt floor, 31 of the 72 azimuths of Run S) | **151.70 dB** |
| -3.50 dBi (best value inside the sector) | **158.20 dB** |
 
The CSV column `Lb_p_dB` ranges from **151.69 to 158.20 dB** over the 72 azimuths. Because Gt depends on the azimuth, Lb(p) is per azimuth.
(GIBC, analogue row: Pt + Gx - Pr(p) = -11.28 + 46 + 131 = **165.7 dB** for mode 1, and Pt - Pr(p) = **119.7 dB** for mode 2.)
 
---
 
## 6. Step 5: coordination distance
 
![Propagation Parameters dialog](docs/images/ui_propagation_parameters.png)
 
### 6.1 Inputs measured for this station
 
| Input | Value | How obtained |
|---|---|---|
| Horizon profile | 72 azimuths, step 5°, 100 km, sample every 0.5 km, antenna 0 m, curvature factor k = 0 (flat-Earth angle), ground 260.00 m | **Compute horizon profile** from the DEM at 40.46778°, 49.47944° [DEM] |
| εh over the 72 azimuths | **-0.17° to +3.17°** | [CSV] |
| dh | 1.5 km to 100 km | [CSV] |
| Radio-climatic zone | **A2** (station 260 m above the water level, inland rule) | zone rule A1 / A2 |
| Path composition (dtm, dlm, dc, land fraction) | measured every azimuth, source **GIS** on all 72 rows | `path_composition.py` [GIS] |
| Rain zone | K (as in the GIBC listing); K, E and D all give dr = dmin here | P.837-8 R0.01 map |
| Iteration step | 1 km | Propagation Parameters |
 
### 6.2 Quantities that depend only on latitude and frequency [CALC]
 
```
Eq. 9   zeta_r = |40.4678| - 1.8              = 38.668°
Eq. 7   beta_e = 10^(1.67 - 0.015 × 38.668)   = 12.30 %
Eq. 11  N0     = 330 + 62.6·exp(-((zeta - 2)/32.7)²) = 345.69
Eq. 13  dmin   = 100 + (beta_e - f)/2 = 100 + (12.30 - 6.2875)/2 = 103.007 km      (f <= 40 GHz)
Table 3 dmax1  = 375 km    (zone A2)
Eq. 20  X(f)   = 15 × 0.8659 × (1.7781 - log10 6.2875) = 12.72 dB    (transmitting station, 4.2 < f <= 60 GHz)
Eq. 21  Z(f)   = X(f) / (375 - dmin) = 0.0468 dB/km
```
 
> **What changed:** the earlier example used dmin = dx = 86.15 km and N0 = 330 - 62.6·exp(...). The tool now uses Eq. 13 (`dmin = 100 + (βe - f)/2` = **103.007 km**,
> which is why 103.0 km appears so often in the CSV) and N0 = 330 + 62.6·exp(-((ζ - 2)/32.7)²).
 
### 6.3 Mode 1 for three representative azimuths (Eq. 32-54)
 
One-time terms (f = 6.2875 GHz, p = 0.0025 %, Lb = 151.70 dB, Gt = -10 dBi):
 
```
Eq. 37  Ac = 6/(1 + dc)
Eq. 38  A1 = 122.43 + 16.5 log f + Ah - Ac = 135.61 + Ah - Ac
Eq. 40  Lf = 25 log f - 2.5 [log(f/2)]² = 19.34
Eq. 41  A2 = 187.36 + 10·eh + Lf - 0.15·N0 - 10.1·(-log(p/50))^0.7 = 187.36 + 10·eh + 19.34 - 51.85 - 28.05
Eq. 39  L3 = Lb - A1          Eq. 42  L4 = Lb - A2
Stop when L5(p) >= L3 AND L6(p) >= L4 (Eq. 32a) or di >= dmax1 (Eq. 32b). di starts at dmin and grows by 1 km.
```
 
| | Az **15°** (low flat coast) | Az **60°** (hill nearby) | Az **240°** (inland, hills at 6 km) |
|---|---|---|---|
| εh / dh | -0.165° / 100 km | +0.688° / 1.5 km | +0.668° / 6.0 km |
| dtm / dlm / dc | 21.5 / 6.5 / 21.5 km | 39.0 / 6.0 / 24.5 km | 375 / 375 / 375 km |
| **Ah** (Eq. 23-25) | -0.82 dB | **22.07 dB** | **26.17 dB** |
| Ac | 0.27 dB | 0.24 dB | 0.02 dB |
| A1 / A2 | 134.52 / 125.16 dB | 157.44 / 133.68 dB | 161.76 / 133.49 dB |
| L3 / L4 | 17.18 / 26.54 dB | -5.74 / 18.02 dB | -10.06 / 18.21 dB |
| path incidence β | 1.72 % | 3.23 % | 1.58 % |
| Iterations | 119 | 1 | 1 |
| L5 / L6 at the stop | 17.25 / 62.58 dB | 5.63 / 47.48 dB | 6.25 / 47.48 dB |
| **Mode 1 distance** | **221.0 km** | **103.0 km** (= dmin) | **103.0 km** (= dmin) |
 
Reading it: on azimuth 15° there is no terrain shielding (Ah < 0), so the search runs 119 km beyond dmin until the ducting loss L5 reaches L3 (221.0 km).
On azimuths 60° and 240° a hill (Ah = 22-26 dB) makes L3 negative, so the loss condition is already met at the first iteration and the distance is the
**minimum distance 103.0 km**. All 72 azimuths stopped by the **loss condition** (none by dmax1) [CSV].
 
### 6.4 Mode 2: rain scatter (Annex 2, Eq. 62-83)
 
Mode 2 works from `L(p) = Pt - Pr(p) = 12.70 + 103.00 = 115.70 dB` (Gx = 46 dBi is inside Eq. 82). For BAKU:
 
```
Eq. 74   hR     = 3.2 - 0.075·(40.4678 - 35) = 2.79 km      (Europe west of 60°E, 35° <= zeta <= 70°)
         dmax2  = sqrt(17000 × (hR + 3))     = 313.73 km
Eq. 82   Lr(p)  = 168 + 20 log ri - 20 log f - 13.2 log R - Gx + Ab - 10 log cv + Gamma2 + Lar + do·gamma_o + dv·gamma_wr
```
 
At the first step ri = dmin = 103.007 km the path loss is already **Lr = 137.4 dB ≥ 115.7 dB** (zone K), so the loop ends by Eq. 62a:
**dr = 103.0 km**, and the contour offset is **Δd = hR / (2 tan εs) = 1.49 km** towards the satellite.
In Run S the offset is **not applied** because `sector_arc` has no single satellite direction: the circle is drawn **concentric**
(legend of the polar plot: *"centred on the station (concentric fallback)"*). With `fixed_pointing` the circle is centred 1.49 km towards azimuth 185.4°.
With the analogue row (Run G: L(p) = 119.72 dB) Mode 2 also gives dr = 103.0 km.
 
---
 
## 7. Step 6: the contour
 
`d_required(θ) = max( d_mode1(θ), d_mode2(θ) )` (AP7 §1.6).
 
![Polar contour](docs/images/contour_polar_baku_6_2875GHz.png)
 
Results of Run S [CSV]:
 
| Quantity | Value |
|---|---|
| Mode 1 minimum / median / mean / maximum | 103.0 / 103.0 / **133.7** / **266.0 km** (maximum at azimuth **120°**) |
| Azimuths at dmin (103.0 km) | **48 of 72** |
| Azimuths inside the operating sector 120°-240° | 25 (mean distance 152.7 km, maximum 266.0 km) |
| Largest Ah / εh | 33.17 dB (azimuth 70°) / 3.17° |
| Largest iteration count | 164 (azimuth 120°) |
| Mode 2 radius dr | 103.0 km (concentric in this run) |
| Final contour | max(mode 1, mode 2) = mode 1 everywhere; the mode 2 circle is visible only as the 103 km floor |
 
The contour is not a circle because εh, dh, dtm/dlm/dc and Gt change with azimuth. The "spikes" at 15-55° (about 220 km, over the flat Caspian shore) and at
120°-135° (266 km and 249 km) are the azimuths where the horizon is open (εh ≤ 0), while the hilly azimuths 60°-115° and 130°-145° collapse to 103 km.
 
![Contour on the map](docs/images/map_contour_baku.png)
 
The map shows the same contour (red dashed line), Natural Earth borders, relief and the operating-sector overlay. Use **Download CSV** and **Download PNG** under the plot.
 
### 7.1 The CSV, column by column
 
`coordination_distance_mode1.csv`: first line = where p came from; then one row per azimuth:
 
| Column | Meaning (example row: azimuth 15°) |
|---|---|
| `azimuth_deg`, `in_operating_sector` | 15, False |
| `eps_h_deg`, `dh_km` | -0.165, 100.0 |
| `phi_deg` | off-axis angle, 103.9° |
| `dtm_km`, `dlm_km`, `dc_km`, `land_fraction`, `path_composition_source` | 21.5, 6.5, 21.5, 0.059, GIS |
| `Gt_dBi`, `Gt_mode`, `Gt_fallback_to_step1` | -10.00, sector_arc, False |
| `p_percent`, `Lb_p_dB` | 0.0025, 151.70 |
| `mode1_distance_km`, `Ah_dB`, `iterations`, `terminated_by`, `note` | 221.0, -0.82, 119, loss_condition |
 
---
 
## 8. Step 7: border analysis
 
![Border analysis](docs/images/ui_border_analysis.png)
 
Settings: home country **Azerbaijan** (excluded), I/N limit derived **36.85 dB** (manual limit unticked), terrain recheck off. Press **Analyze borders**.
 
```
Limit = Pr(p) - N = -103.00 - (-139.85) = 36.85 dB
```
 
For every azimuth a ray of up to 2000 km is cast (WGS-84 geodesic) to the nearest foreign border (`border_km`, `border_country`). If the contour reaches the border
(`required_km > border_km`) the tool evaluates I/N there with the contour's own path-loss model; otherwise the row is `No overlap`.
 
| Foreign country | Azimuths (of 72) | Nearest border | Largest required distance on those azimuths |
|---|---|---|---|
| **Iran** | 24 | **151.8 km (azimuth 240°)** | 249.0 km |
| **Russia** | 10 | **155.3 km (azimuth 330°)** | 103.0 km |
| Georgia | 3 | 251.8 km | 103.0 km |
| Armenia | 9 | 273.3 km | 103.0 km |
| Turkmenistan | 15 | 274.5 km | 266.0 km |
| Kazakhstan | 11 | 290.5 km | 222.0 km |
 
Result of Run S: **all 72 azimuths are `No overlap`**, the screen says *"No azimuth both crosses the border and fails the I/N limit"* and
*"No administration is affected"*. The tightest case is azimuth 240°: border at 151.8 km against a required 103.0 km (margin 48.8 km).
`border_analysis_6_2875GHz.csv` therefore has empty I/N and diffraction columns; the last two columns still hold the **LOS horizon (13.03 km)** and the
**Earth-curve loss** for information (for example 302 dB at azimuth 240°).
 
**Status per azimuth**
 
| Status | Meaning |
|---|---|
| `No border found` | no foreign country within 2000 km |
| `No overlap` | `required_km ≤ border_km` |
| `PASS` | contour reaches the border, I/N ≤ limit |
| `FAIL` | contour reaches the border, I/N > limit |
| `PASS (diffraction)` | a FAIL that the Step 8 recheck brings below the limit; such a country is listed as *cleared*, not *affected* |
 
> **Important:** the limit (`Pr(p) - N`) and the contour both derive from Pr(p), so a plain FAIL means "the contour reaches the border". Only the diffraction recheck can discriminate further.
 
### 8.1 What the same border check gives with GIBC-like inputs (Run G)
 
With the GIBC inputs (analogue row, fixed pointing, flat horizon) the contour reaches **Iran on azimuths 220°-245°** and **Russia on 310°-340°**: the same two countries that the GIBC listing names.
With the DEM horizon of Run S the contour on those azimuths falls to 103 km, below both borders (152 km and 155 km), so no administration is affected. This is the practical effect of the site-shielding term Ah.
 
---
 
## 9. Step 8: terrain-diffraction recheck (not triggered in this run)
 
The recheck runs only for azimuths that **FAIL**. Run S has none, so the diffraction columns are empty. When a FAIL exists, the tool does the following (all formulas in DOCUMENTATION.md, Step 8):
 
1. samples the DEM along the geodesic from the station to the border point (50-500 samples, default 100), ignoring cells below -500 m;
2. finds the equivalent knife edge: `h = E_terrain + d1·d2/(2·k·Re) - LoS`, `ν = h·sqrt((2/λ)(1/d1 + 1/d2))`, `k = 4/3`;
3. `J(ν) = 6.9 + 20·log10( sqrt((ν-0.1)² + 1) + ν - 0.1 )` and `I/N_adj = I/N(Ah = 0) - J(ν)` (terrain is not counted twice);
4. writes `diffraction_loss_dB`, `adjusted_IN_dB`, `adjusted_status`, `knife_edge_nu`, `knife_edge_h_m`, `knife_edge_d1_km`, `earth_bulge_m`, `dem_samples`, `dem_max_elev_m`, `dem_max_at_km` to the CSV.
 
To see it, run a what-if that makes the border reachable (for example the analogue row, Run G, or a manual limit of 5 dB) and tick *Terrain diffraction recheck*.
 
## 10. Step 9: mitigation (not shown in this run)
 
The mitigation panel appears only when a FAIL remains. With no FAIL in Run S, nothing is offered. The three sliders (Pt, satellite longitude, diameter) are described in DOCUMENTATION.md, Step 9.
 
---
 
## 11. Comparison with the BR GIBC listing (summary)
 
The full comparison (per-azimuth table, figures) is in the technical report in `docs/` (*Earth Station Coordination Tool: method and comparison with BR GIBC*).
 
| Item | GIBC | Application (engine on GIBC inputs) | Application as run (Run S) |
|---|---|---|---|
| Table 7b row / p | analogue / 0.0050 % | analogue / 0.005 % | digital / 0.0025 % |
| Mode 1 loss | 165.7 dB | **165.7 dB** | 151.7-158.2 dB |
| Mode 2 loss | 119.7 dB | **119.7 dB** | 115.7 dB |
| Mode 2 distance | 103-104 km | **103.0 km** (Δd = 1.49 km) | 103.0 km (concentric) |
| Mode 1 distance | 188-246 km | within 10 km on 59 of 72 azimuths, median difference 1.0 km, 188 km level reproduced on all 27 azimuths 210°-340° | 103.0-266.0 km, mean 133.7 km |
| Horizon | none printed | none (flat) | DEM: -0.17° to 3.17°, Ah up to 33.2 dB |
| Affected countries | Iran, Russia | Iran, Russia | none |
 
Conclusion of the report: where results differ, the cause is an **input** (horizon from DEM, path composition, table row, Gt mode), not an equation.
Largest remaining difference with GIBC inputs: 56 km at azimuth 90° (path composition used by GIBC is not printed).
 
---
 
## 12. Reproduce the example
 
### In the application
 
1. Load the BAKU `.mdb` (Step 0), pick the station, the 6.2875 GHz transmit group.
2. Step 1: Gt model *Filed pointing* (Run G) or *Operating-sector what-if* (Run S); press **Auto-calculate α and εh from coordinates** (needs pyproj and the DEM). Expect α = 185.38°, φ = 43.09°.
3. Step 2: check Pt = 12.70 dBW (digital) or -11.28 dBW (analogue).
4. Step 3: choose the Table 7b **digital** (Run S) or **analogue** (Run G) row. Check Gr 46, Pr(p) -103 (or -131), Te 750, B 1 MHz (or 4 kHz), p 0.0025 % (or 0.005 %).
5. Step 5: open *Propagation Parameters*, **Compute horizon profile** (defaults: antenna 0 m, k = 0), check zone A2, **Calculate coordination distance**. Expect mode 1 = 103.0-266.0 km, mode 2 = 103.0 km.
6. Step 7: home country *Azerbaijan*, **Analyze borders**. Expect *No administration is affected*.
7. Download both CSVs and the PNG and compare with `docs/results/`.
 
### From the terminal (GIBC-comparable run, analogue row, flat horizon, GIS path composition)
 
```powershell
python run_step5_headless.py --lat 40.4678 --lon 49.4794 --freq 6.2875 --p 0.005 `
    --pt -11.28 --gr 46 --pr-p -131 --gmax 55.4 --sat-lon 46.0 --gx 46 `
    --use-gis --rain-zone K --borders Azerbaijan --te 750 --b 4000 --csv step5_diag.csv
```
 
For Run S (digital row, sector what-if) use `--p 0.0025 --pt 12.70 --pr-p -103 --b 1e6 --sector 120 240`.
 
### Quick numeric self-check (no GUI)
 
```python
from core import propagation_calculator as pc
pc.dmin(6.2875, 40.4678)          # 103.007 km
pc.dmax1(6.2875, "A2", 0.0025)    # 375.0 km
r = pc.run_mode1_790_60000(151.7, 6.2875, 0.0025, "A2", -0.165011, 100, 40.4678, None,
                           21.5, 6.5, 21.5, True, 0.1, 1.0)
r["required_distance_km"]          # 221.007 (azimuth 15° of the CSV)
```
 
