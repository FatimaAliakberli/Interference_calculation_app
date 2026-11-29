# Example usage – earth station **BAKU**

A worked, step-by-step example of the Earth Station Interference & Coordination-Distance Tool for the first
imported station, **BAKU**. It shows, for every step, **where each value comes from** and **how each formula is evaluated**.

> **How to read this document – three kinds of numbers**
>
> | Tag | Meaning |
> |---|---|
> | **[FILING]** | Read from the ITU `.mdb` by the app. Taken from the two screenshots of the Step 0 import message. |
> | **[CALC]** | Computed from the formulas in the README. All of them were produced by calling the project's own functions (`core/calculations.py`, `core/propagation_calculator.py`), so they equal what the app computes for the same inputs. |
> | **[TABLE]** | Read from the official AP7 Annex 7 tables you attached (`Annex7_values.pdf`, Table 7b). |
> | **[ASSUMED]** | Not available to us (the `.mdb`, the horizon database, the DEM and the border shapefile were not attached). They are **placeholders chosen to demonstrate the method**: the radio-climatic zone (**A2**) and rain zone (**E**) you asked for, the horizon, the path composition, the border distance and the DEM ridge. Replace them with the values the app shows and the numbers below will change; the *method* does not. |
>
> The Step 3 values are now the real table values. The results below are still a **demonstration, not a coordination result for BAKU**, because the horizon, path and border inputs are assumed.

> **Revision of this file:** Step 3 now uses AP7 Table 7b (the previous version used placeholder Gr / B / Te); radio-climatic zone A2; rain zone E. Steps 4-9 and the summary were recomputed.

---

## 0. What the import (Step 0) told us

The Step 0 message in the app (screenshots) says, in substance:

| Item | Value | How the app obtained it |
|---|---|---|
| Station | **BAKU** | `e_stn` table, station name |
| Coordinates | **40.4678 °N, 49.4794 °E** | `e_stn` latitude / longitude stored as D-M-S + hemisphere, converted to decimal degrees |
| Operating azimuth sector | **120.0° → 240.0°** | `e_stn.azm_fr` / `azm_to`. Used only as a map overlay; the contour is still calculated for all 360° |
| Satellite orbital longitude | **46.0000 °E** | `e_stn.long_nom` (feeds the Gt / Gr geometry) |
| Main-beam gain **Gmax** | **55.4000 dBi** | `e_ant.gain`. This is the on-axis gain, **not** the gain towards the horizon |
| Frequency groups | 2 groups: **1 Tx, 1 Rx, 0 unassigned** | `grp` table; every group is kept for multi-frequency analysis |
| Frequency | **6.2875 GHz** (Tx, from `emi_rcp` = E) | centre of the group: (freq_min + freq_max) / 2 |
| Occupied bandwidth | **8 kHz** | assumed by the tool as half of the span freq_max − freq_min (so the filed span is 16 kHz). ⚠ *Verify* (README Section 9, item 5) |
| Max. transmit power | **35.2000 dBW** | `grp.pwr_max` |
| Beams found | **CUP** – Transmit (E), **CDN** – Receive (R) | `e_ant.emi_rcp`; the 6.2875 GHz group belongs to the Tx beam CUP, so Step 3 looks in Table 7 first (see 3.1) |
| Antenna D/λ | **252.74** | estimated from Gmax with ITU-R S.465/S.580, η = 0.55 (see 1.2) |

Quick sanity checks on these numbers:

* 35.2 dBW = 10^3.52 W ≈ **3 311 W**.
* EIRP = Pt + Gmax = 35.2 + 55.4 = **90.6 dBW**.
* λ = c / f = 0.299792458 / 6.2875 = **0.04768 m**, so D = (D/λ)·λ = 252.74 × 0.04768 ≈ **12.05 m**. A 12 m dish has about 55 dBi at 6 GHz, so the filing is consistent.

---

## 1. Step 1 – Gt, the antenna gain towards the horizon

### 1.1 Where is the satellite? (AP7 Annex 3, Eq. 84–88)

Inputs: ζ = 40.4678° (station latitude), i = 0 (geostationary satellite), K = 6.62, and

```
δ = satellite longitude − station longitude = 46.0000 − 49.4794 = −3.4794°     (negative: satellite is WEST of the station)
```

```
Eq. 84  cos ψs = sin ζ · sin i + cos ζ · cos i · cos δ
               = cos(40.4678°) · cos(3.4794°) = 0.76079 × 0.99816 ≈ 0.7594
        ψs  = 40.5914°                                           [CALC]

Eq. 85  εs  = asin( (K cos ψs − 1) / sqrt(1 + K² − 2K cos ψs) )
            = asin( (6.62 × 0.7594 − 1) / sqrt(1 + 43.824 − 13.24 × 0.7594) )
            = asin( 4.027 / 5.900 ) = asin(0.6826)
        εs  = 43.0734°                                           [CALC]  satellite elevation

Eq. 86  αs0 = acos( (sin i − sin ζ · cos ψs) / (cos ζ · sin ψs) ) = 174.648°
Eq. 88  δ < 0  ⇒  αs = 360° − αs0 = 185.352°                     [CALC]  satellite azimuth
```

So the dish looks to **azimuth 185.35°, elevation 43.07°**. Note that 185.35° lies inside the filed operating sector 120°–240°, as it should.

### 1.2 D/λ from Gmax (when only Gmax is known)

```
Gmax = 10 log10( η (π D/λ)² )     ⇒     D/λ = (1/π) · sqrt( 10^(Gmax/10) / η )
     = (1/π) · sqrt( 10^5.54 / 0.55 ) = 252.74                    [CALC]   (matches the 252.74 shown by the app)
```

### 1.3 Antenna pattern constants (Eq. 97, D/λ ≥ 100)

```
G1  = −1 + 15 log10(D/λ)               = −1 + 15 × 2.4027  = 35.04 dBi
φm  = (20 / (D/λ)) · sqrt(Gmax − G1)   = (20/252.74) × sqrt(20.36) = 0.357°
φr  = 15.85 · (D/λ)^−0.6               = 0.573°
```

```
G(φ) = Gmax − 2.5·10⁻³ (D/λ · φ)²   for 0   ≤ φ < 0.357°     (main lobe)
G(φ) = G1                           for 0.357 ≤ φ < 0.573°
G(φ) = 29 − 25 log10 φ              for 0.573 ≤ φ < 36°
G(φ) = −10 dBi                      for 36°  ≤ φ ≤ 180°
```

### 1.4 Off-axis angle towards the horizon and Gt(α) (Eq. 89)

For every azimuth α with horizon elevation εh:

```
φ = acos( cos εh · cos εs · cos(α − αs) + sin εh · sin εs )
```

| Azimuth α | εh | φ | Gt = G(φ) | Branch |
|---|---|---|---|---|
| 0° | 0° | 136.66° | **−10.00 dBi** | φ ≥ 36° |
| 90° | 0° | 93.91° | **−10.00 dBi** | φ ≥ 36° |
| 185° (towards the satellite) | 0° | 43.07° | **−10.00 dBi** | φ ≥ 36° |
| 270° | 0° | 86.09° | **−10.00 dBi** | φ ≥ 36° |
| 185° | 5° (hill) | 38.07° | **−10.00 dBi** | φ ≥ 36° |
| 185° | 8° (high hill) | 35.07° | **−9.62 dBi** | 29 − 25·log10(35.07) |

**Important observation for BAKU.** The satellite is at 43° elevation. Even in the best case (azimuth 185°, flat horizon) the
horizon is 43° away from the beam axis, which is beyond 36°. Therefore **Gt(α) = −10 dBi for essentially every azimuth** unless
a horizon elevation of about 7° or more points at the satellite azimuth. In this case the contour is *not* shaped by Gt; it is shaped by the
horizon (Ah), the path composition (dtm, dlm, dc) and the distance limits. (If the optional *operating-sector* model is switched on,
the antenna is assumed to be able to point anywhere in 120°–240°, and Gt becomes much larger inside and near the sector.)

Values used from here on: **Gt = −10 dBi** [CALC].

---

## 2. Step 2 – Pt, transmit power

The filing gives the maximum power directly: `grp.pwr_max` = **35.2 dBW** [FILING], so **Pt = 35.2 dBW** (= 3 311 W).
(Other ways to enter it: `Pt = 10·log10(W)`, or `Pt = EIRP − Gmax` with **Gmax**, not Gt.)

### Bandwidth-mismatch correction (applied in Step 5)

The interferer's bandwidth is Bi = **8 kHz** [FILING / assumption]. The victim reference bandwidth Bv comes from Step 3: **4 kHz** (Table 7b, analogue row).

```
Bi (8 kHz) ≥ Bv (4 kHz)   ⇒   no correction:   ΔPt = 0 dB,   Pt_effective = 35.20 dBW             [CALC]
```

(The correction only exists when Bi < Bv; Pt is never increased. With the digital row of the same table, Bv = 1 MHz and ΔPt would be 10·log10(8·10³/10⁶) = −20.97 dB, see 3.4.)

---

## 3. Step 3 – victim parameters: Gr, Pr(p), Te, B

### 3.1 Which table does the app open?

`lookup_victim_for_frequency(6.2875, direction)` is used. BAKU's group at 6.2875 GHz is a **transmitting** group (`emi_rcp` = E, beam **CUP**), so the tool searches
the tables in the order **7 → 9 → 8** (a receiving group would use 8 → 7 → 9) and takes the first table that has a row covering this frequency with **both** Gr and Pr(p).

* Table 7a covers bands only up to 2.1 GHz. No row at 6.2875 GHz.
* **Table 7b** has the column **Fixed-satellite, 5.725–7.075 GHz** (receiving terrestrial service: *Fixed, mobile*; method § 2.1). **This row is used.**

### 3.2 The row for 5.725–7.075 GHz in Table 7b [TABLE]

The table gives two sub-columns, one for analogue (A) and one for digital (N) terrestrial modulation:

| Parameter | **A** (analogue) | **N** (digital) | Meaning |
|---|---|---|---|
| p0 (%) | 0.01 | 0.005 | time % for all interference sources |
| n | 2 | 2 | number of equal entries (p = p0 / n) |
| **p (%)** | **0.005** | 0.0025 | time % for one source |
| NL (dB) | 0 | 0 | link noise contribution |
| Ms (dB) | 33 | 37 | link performance margin |
| W (dB) | 0 | 0 | noise-equivalence factor |
| **Gx (dBi)** | **46** | 46 | terrestrial station antenna gain → app calls it **Gr** (and Gx in Mode 2 / border I/N) |
| **Te (K)** | **750** | 750 | terrestrial receiver noise temperature |
| **B (Hz)** | **4 × 10³** | 10⁶ | reference bandwidth |
| **Pr(p) (dBW) in B** | **−131** | −103 | permissible interference power |

The page of the PDF is a flattened text version of the table, so the pairing of numbers with columns was checked with equation (127), see 3.3.

### 3.3 Which sub-column? "Worst case" (the app default)

`victim_modulation = WORST` picks the row with the largest **Gr − Pr(p)** (largest required path loss):

```
A:  46 − (−131) = 177 dB        ← larger  ⇒ analogue row is chosen
N:  46 − (−103) = 149 dB
```

So the app returns, from one single table column: **Gr = 46 dBi, Pr(p) = −131 dBW, Te = 750 K, B = 4 kHz**, together with p = 0.005 % from the same column.
(The time percentage field in Step 5 has a default of 0.01 %; to follow the table, enter **p = 0.005 %**. This example uses 0.005 %.)

Check of the table value with Eq. 127 (S.1430 Eq. 3), using the row's own numbers:

```
N     = 10 log10(k · Te · B) = 10 log10(1.380649·10⁻²³ × 750 × 4000) = −163.83 dBW
Pr(p) = N + NL + 10 log10(10^(Ms/10) − 1) − W = −163.83 + 0 + 32.998 − 0 = −130.83 dBW  ≈ −131 dBW   ✔ (table)
```

The app uses the **tabulated** Pr(p) = −131 dBW for Lb(p), and the exact noise N = −163.83 dBW (from Te and B) for the border I/N. This tiny rounding difference is the reason why the border limit is 32.83 dB instead of exactly 33.00 dB (see 7.2).
The same check for the digital column: N = −139.85 dBW, Pr = −139.85 + 36.998 = −102.85 ≈ −103 dBW ✔.

### 3.4 What the digital column would give (for comparison)

Digital row: Pr = −103 dBW, B = 1 MHz, p = 0.0025 %. Then Bi (8 kHz) < Bv (1 MHz) ⇒ ΔPt = −20.97 dB, Pt_eff = 14.23 dBW and
Lb = 14.23 − 10 + 46 + 103 = 153.23 dB, which gives a Mode 1 distance of only **175.15 km** (flat horizon) against 375 km for the analogue row.
This is why "worst case" matters: the analogue row is the more severe one.

---

## 4. Step 4 – Lb(p), required basic transmission loss (AP7 Eq. 1 / 126)

```
Lb(p) = Pt_effective + Gt + Gr − Pr(p)
      = 35.20 + (−10) + 46 − (−131) = 202.20 dB                                         [CALC]
```

Meaning: the path between BAKU and a victim must attenuate the emission by at least **202.2 dB**. Because Gt depends on azimuth, Lb(p) is computed per azimuth;
here Gt is the same everywhere, so Lb is too.

---

## 5. Step 5 – coordination distance (Mode 1 and Mode 2)

### 5.1 Auxiliary inputs and where they come from

| Input | Value | Source |
|---|---|---|
| Frequency f, time % p | 6.2875 GHz, **0.005 %** | filing group; p from Table 7b (A column) |
| Station transmits | yes → X = 15 dB | beam CUP is Tx |
| Radio-climatic zone | **A2** (inland) | [ASSUMED] as requested. (Auto rule of the app: A1 if ≤ 100 m above water and ≤ 50 km from the sea, otherwise A2.) |
| Horizon elevation εh, distance dh | case a: 0°, 0.5 km; case b: 1.0°, 5 km | [ASSUMED]; the app reads them per azimuth from `horizon_grid.db` |
| dtm, dlm, dc | 300 km, 200 km, 60 km | [ASSUMED]; the app computes them from the land polygons / coastline per azimuth (`path_composition.py`). dc = 60 km and dlm = 200 km are chosen to be consistent with an inland (A2) path |
| Rain zone, elevation for Mode 2 | **E**, 43.07° | [ASSUMED] zone as requested; elevation = εs from Step 1 |
| Iteration step | 1 km | user |

### 5.2 Quantities that depend only on the station latitude and frequency

```
Eq. 9   ζr = |ζ| − 1.8 = 40.4678 − 1.8 = 38.668°
Eq. 7   βe = 10^(1.67 − 0.015 × 38.668) = 10^1.0899 = 12.30 %
Eq. 11  N0 = 330 − 62.6 · exp(−(40.4678/32.7)²) = 316.47
Eq. 12  dx = 100 + (βe − 40)/2 = 100 + (12.30 − 40)/2 = 86.15 km
Eq. 13  dmin = dx = 86.15 km           (f ≤ 40 GHz)
Table 3 dmax1 = 375 km                  (zone A2; it would be 500 km for A1)
```
[CALC] The search for the required distance starts at **86.15 km** and stops at the latest at **375 km**.

### 5.3 Correction factor Ci (grows from 0 at dmin to X(f) at 375 km)

```
Eq. 20  X(f) = X · 0.8659 · (1.7781 − log10 f) = 15 × 0.8659 × (1.7781 − 0.7985) = 12.72 dB    (4.2 < f ≤ 60 GHz)
Eq. 21  Z(f) = X(f) / (375 − dmin) = 12.72 / 288.85 = 0.04405 dB/km
Eq. 22  Ci   = Z(f) · (min(di, 375) − dmin)
```

| di (km) | 86.2 | 200 | 300 | 375 |
|---|---|---|---|---|
| Ci (dB) | 0 | 5.02 | 9.42 | 12.72 |

(In zone A2 dmax1 equals 375 km, so Ci reaches its maximum exactly at the end of the search.)

### 5.4 Site shielding Ah from the horizon (Eq. 23–25)

* Case **a** (flat horizon, εh = 0°): **Ah = 0 dB**.
* Case **b** (εh = 1.0°, dh = 5 km, f = 6.2875 GHz):

```
Eq. 23   Ad = 15 · [1 − exp((0.5 − 5)/5)] · [1 − exp(−1.0 × 6.2875^(1/3))] = 7.50 dB
Eq. 24a  Ah = 20 log10(1 + 4.5 × 1.0 × √6.2875) + 1.0 × 6.2875^(1/3) + Ad
            = 21.79 + 1.85 + 7.50 = 31.13 dB
Eq. 25   clamp to ≤ 30 + εh = 31.0   ⇒   Ah = 31.0 dB
```
A hill on the horizon "hides" the station, so the needed distance gets **shorter**.

### 5.5 Mode 1 (790 MHz ≤ f < 60 GHz, Eq. 32–54)

One-time terms (dc = 60 km, N0 = 316.47, p = 0.005 %):

```
Eq. 37  Ac = 6 / (1 + dc) = 6 / 61 = 0.098 dB
Eq. 38  A1 = 122.43 + 16.5 log10 f + Ah − Ac = 135.60 + Ah − 0.098        (Ah = 0 → 135.51 ; Ah = 31 → 166.51)
Eq. 40  Lf = 25 log10 f − 2.5 [log10(f/2)]² = 19.34
Eq. 41  A2 = 187.36 + 10 εh + Lf − 0.15 N0 − 10.1 (−log10(p/50))^0.7
          = 187.36 + 10 εh + 19.34 − 47.47 − 26.65 = 132.58 + 10 εh        (εh = 0 → 132.58 ; εh = 1 → 142.58)
Eq. 39  L3(p) = Lb(p) − A1          Eq. 42  L4(p) = Lb(p) − A2
```
(The name "A2" in Eq. 41 is the minimum scatter loss; it has nothing to do with the radio-climatic zone A2.)

Iteration: starting at di = dmin = 86.15 km and adding 1 km at a time, the tool evaluates the ducting loss **L5(p)** (Eq. 53) and the
troposcatter loss **L6(p)** (Eq. 54) and stops when **both** L5 ≥ L3 **and** L6 ≥ L4 (Eq. 32a), or when di ≥ dmax1 (Eq. 32b).

| | Case a – flat horizon | Case b – 1° hill at 5 km |
|---|---|---|
| Ah | 0 dB | 31.0 dB |
| A1 / A2 | 135.51 / 132.58 dB | 166.51 / 142.58 dB |
| Target L3 / L4 | 66.69 / 69.62 dB | 35.69 / 59.62 dB |
| Path incidence β | 0.019 % | 0.191 % |
| Iterations | 290 | 192 |
| L5 / L6 at the stop | 57.4 / 90.5 dB (L5 still < L3) | 35.8 / 76.7 dB (L5 ≥ L3 and L6 ≥ L4) |
| **Stopped by** | **Eq. 32b: reached dmax1** | **Eq. 32a: loss condition** |
| **Mode 1 distance** | **375 km** | **277.15 km** (= 86.15 + 191 × 1 km) |

[CALC] **Reading it:** with the analogue Table 7b row the required loss (202.2 dB) is so high that, on a flat horizon, the ducting loss does not reach the target before the 375 km cap.
A 1° hill on the horizon removes 31 dB of the required loss and pulls the distance in to 277 km. This is why the contour of a real station is not a circle:
εh, dh and the land/sea composition change from azimuth to azimuth.

### 5.6 Mode 2 – rain scatter (Annex 2, Eq. 62–83), rain zone E

Mode 2 works from `L(p) = Pt_effective − Pr(p) = 35.20 + 131 = 166.20 dB` (Gx = 46 dBi is inside Eq. 82). It gives one number (a circle).

```
R(p)  = 11.65 mm/h  (zone E belongs to group C, D, E → Eq. 64, p = 0.005 %)   Eq. 63-67
γR    = k · R^α = 0.041 dB/km   (k, α from Table 5, log-log in f)             Eq. 69/70
ds    = 3.3 · R^−0.08 = 2.71 km                                               Eq. 71
cv    = (1 − exp(−2.17 γR ds)) / (γR ds) = 1.93                               Eq. 72
hR    = 3.705 km  (Eq. 74, BAKU lies in the Europe box)                       Eq. 74/75
dmax2 = sqrt(17000 · hR) = 250.95 km                                          ⚠ Verify
Eq. 82  Lr(p) = 168 + 20 log10 ri − 20 log10 f − Gx + 13.2 log10 cv − Ab − R + Lar + do·γo + dv·γwr
```
Starting at ri = dmin = 86.15 km, Lr(p) reaches only 147.5 dB at ri = dmax2, still below 166.20 dB, so the loop ends by Eq. 62b:
**dr = 250.95 km** [CALC]. (Contour offset Δd = hR / (2 tan εs) = 1.98 km, reported but not applied.)

Note: zones C, D and E use the same equation (64), so rain zone E and D give identical Mode 2 results. Eq. 64 gives R(p) = 11.65 mm/h at p = 0.005 % but 23.42 mm/h at p = 0.01 %
(the shape of Eq. 63–67 as implemented; see README Section 9 for the items to verify against the ITU text).

---

## 6. Step 6 – combined contour

```
d_required(α) = max( d_mode1(α), d_mode2 )
```

| Case | Mode 1 | Mode 2 | **Contour** |
|---|---|---|---|
| a – flat horizon | 375 km | 250.95 km | **375 km** |
| b – 1° hill at 5 km | 277.15 km | 250.95 km | **277.15 km** |

Mode 2 only becomes visible where it is larger than Mode 1 (for example at azimuths where a high hill shortens Mode 1 below 251 km).

---

## 7. Step 7 – border distance and I/N at the border

### 7.1 Border distance (ray casting)

From BAKU the app casts a ray of up to 2000 km on every azimuth, WGS-84 geodesic, and intersects it with the boundaries of the non-home country polygons
(`ne_10m_admin_0_countries.shp`); the nearest crossing is the border distance.
For this example we assume one azimuth, **α ≈ 193°** (towards the Azerbaijan–Iran border on the Caspian coast, the Astara area), with the border at
about **233 km** [ASSUMED] (a rough estimate from the coordinates, not a result of the app).

Overlap test: required distance (375 km, case a) ≥ border distance (233 km) ⇒ **the contour crosses the border**. (Case b, 277 km, also crosses it.)

### 7.2 Noise floor and limit

```
N     = 10 log10(k · Te · B) = −163.83 dBW
Limit = Pr(p) − N = −131 − (−163.83) = +32.83 dB
```
(Limit = NL + 10 log10(10^(Ms/10) − 1) = 0 + 33.00 = 33.00 dB, less 0.17 dB because the table rounds Pr(p) to −131 dBW. This is the I/N that is just tolerable.)

### 7.3 Interference at the border (Eq. 1)

For f = 6.2875 GHz the path loss is the same model as the contour: `L_path = min( L5(d) + A1 , L6(d) + A2 )`.

**Case a (flat horizon, Ah = 0), d = 233 km:**

```
L5 = 28.01 dB,  L6 = 70.14 dB
L5 + A1 = 28.01 + 135.51 = 163.51 dB      ← smaller ⇒ mechanism = ducting
L6 + A2 = 70.14 + 132.58 = 202.72 dB
L_path = 163.51 dB

I   = Pt_effective + Gt + Gx − L_path = 35.20 − 10 + 46 − 163.51 = −92.31 dBW
I/N = I − N = −92.31 − (−163.83) = +71.51 dB                                             [CALC]
```

**Case b (1° hill, Ah = 31 dB):** L_path = 28.01 + 166.51 = 194.51 dB, I = −123.31 dBW, **I/N = +40.51 dB**.

### 7.4 Status

| Case | I/N | Limit | Margin | Status |
|---|---|---|---|---|
| a – flat horizon | +71.51 dB | +32.83 dB | −38.7 dB | **FAIL** |
| b – 1° hill | +40.51 dB | +32.83 dB | −7.7 dB | **FAIL** |

As explained in README Step 7, a plain FAIL means "the contour reaches the border" (the limit and the contour both derive from Pr(p)). Only the diffraction recheck
and mitigation can change it. The rest of the example continues with case a.

---

## 8. Step 8 – terrain-diffraction recheck (for the FAIL azimuth)

Inputs: DEM (`azerbaijan_dem_16bit.tif`), station antenna height above ground 10 m, far-end height 0 m, 100 samples per path (default).
The app samples the DEM along the geodesic (void cells below −500 m are skipped) and finds the worst point. Because we have no DEM, here is **one hypothetical worst sample** [ASSUMED] to show the arithmetic:

| Quantity | Value | Comment |
|---|---|---|
| Station ground / antenna | 10 m + 10 m = 20 m | [ASSUMED] ground height |
| Border point | 100 m ground, 0 m height | [ASSUMED] |
| Path length d | 233 km | |
| Worst sample: d1 = 100 km, d2 = 133 km, terrain 900 m | | [ASSUMED] ridge |
| λ | 0.04768 m | c / f |

```
LoS(d1)  = 20 + (100 − 20) × 100/233 = 54.33 m
bulge    = d1 · d2 / (2 · k · R_E) = (100 000 × 133 000) / (2 × 4/3 × 6 371 000) = 782.8 m          (k = 4/3)
h        = E_terrain + bulge − LoS = 900 + 782.8 − 54.3 = 1628.5 m
ν        = h · sqrt( (2/λ)(1/d1 + 1/d2) ) = 1628.5 × sqrt( 41.94 × 1.75·10⁻⁵ ) = 44.15
J(ν)     = 6.9 + 20 log10( sqrt((ν − 0.1)² + 1) + ν − 0.1 ) = 45.80 dB
```
(The 2026-11-28 fix added the Earth bulge: without it h = 845.7 m, ν = 22.9, J = 40.1 dB.)

Re-evaluating I/N **without counting the terrain twice** (base loss without Ah; here Ah = 0 so nothing changes):

```
L_path,adj = 163.51 + 45.80 = 209.31 dB
I/N,adj    = 71.51 − 45.80 = +25.71 dB
+25.71 dB ≤ Limit (+32.83 dB)   ⇒   adjusted status = PASS (diffraction), margin +7.1 dB
```
The number depends entirely on the (hypothetical) ridge: without the bulge term (J = 40.1 dB) the adjusted I/N would be +31.42 dB, still a PASS but with only +1.4 dB margin.
In the app, open **DEM diagnostics** under the border table to see the real valid/total samples, highest terrain, ν, h, d1,
bulge and loss for each rechecked azimuth, and raise "DEM samples per path" for long paths.

---

## 9. Step 9 – mitigation (if a FAIL remains)

Without the diffraction help (status FAIL, I/N exceeds the limit by **38.7 dB** in case a), the app offers three sliders for the worst FAIL azimuth:

| Slider | Effect on this example |
|---|---|
| Pt (range base − 20 … base + 5 dBW) | each dB removed lowers I/N by 1 dB. The maximum reduction (−20 dB) is **not enough** alone for a 38.7 dB excess |
| Satellite longitude | changes δ and therefore φ and Gt(α). Since Gt is already at the −10 dBi floor, it cannot decrease further here |
| Antenna diameter D | D/λ scales with D and Gmax by 20·log10(D/λ ratio); a smaller dish lowers Gmax, but Gt stays at −10 dBi on the far side lobes |

On release of a slider the whole chain (Mode 1 + Mode 2 + contour + border table) is recomputed. So for BAKU, with these assumed inputs, the border is only
"saved" by terrain shielding (Step 8), which is exactly why the diffraction recheck and an accurate DEM matter. (Note that after a Pt change the bandwidth rule still
applies: Bi = 8 kHz is not below Bv = 4 kHz, so Pt_effective follows Pt one-to-one.)

---

## 10. Summary of the chain for BAKU

| Step | Result | Key values |
|---|---|---|
| 0 Import | station data | 40.4678 °N, 49.4794 °E; sat 46.0 °E; Gmax 55.4 dBi; f 6.2875 GHz; Pt 35.2 dBW; B 8 kHz |
| 1 Gt | −10 dBi at all azimuths (flat horizon) | αs = 185.35°, εs = 43.07°, D/λ = 252.74 |
| 2 Pt | 35.2 dBW, no bandwidth correction | Bi 8 kHz ≥ Bv 4 kHz |
| 3 Victim (Table 7b, 5.725–7.075 GHz, analogue = worst case) | Gr 46 dBi, Pr(p) −131 dBW, Te 750 K, B 4 kHz, p 0.005 % | N = −163.83 dBW, limit +32.83 dB |
| 4 Lb | 202.20 dB | |
| 5 Mode 1 / 2 (zone A2, rain zone E) | 375 km (flat) or 277 km (1° hill) / 250.95 km | dmin 86.15 km, dmax1 375 km, dmax2 250.95 km |
| 6 Contour | max(Mode 1, Mode 2) | 375 km / 277 km |
| 7 Border (233 km, assumed) | I/N = +71.51 dB (flat) vs limit +32.83 dB | **FAIL** |
| 8 Diffraction (hypothetical ridge) | I/N,adj = +25.71 dB | **PASS (diffraction)**, margin +7.1 dB |
| 9 Mitigation | not needed after Step 8 | otherwise Pt, satellite longitude or D |

### To turn this into the real BAKU result

1. Run the same station in the app: with beam CUP / 6.2875 GHz, "Worst case" modulation, the Step 3 panel should show **Table 7, 5.725-7.075 GHz, Gr 46, Pr(p) −131, Te 750, B 4000**. If it shows something different, send me a screenshot.
2. Enter p = 0.005 % in Step 5 (the field defaults to 0.01 %).
3. Take εh / dh, dtm / dlm / dc, the zone and the border distance per azimuth from the Step 5 diagnostics (`last_step5_debug.txt`, `last_step9_debug.txt`).
4. Take the DEM facts from the *DEM diagnostics* table, or from the CSV export.
5. Send me those values (or the two debug text files) and I will update this document with the real numbers.

*Reminder (README Section 9):* equations marked TIER B and the Eq. 97 constants are not yet verified against the official ITU text; do not use these figures in a filing.