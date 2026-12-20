#!/usr/bin/env python3
"""
AP7 Annex 3 parameter calculations (ITU-R Appendix 7, equations 84-89).

Computes, given:
  zeta  - latitude of the earth station (deg, + North / - South)
  i     - latitude of the sub-satellite point (deg, + North / - South)
  delta - difference in longitude between earth station and space station
          (deg, + East / - West)
  K     - orbit radius / Earth radius (default 6.62 for the GSO)

the following:
  psi_s(i,delta)    - Eq. 84 - great-circle arc, earth station -> sub-satellite point
  eps_s(i,delta)    - Eq. 85 - space station elevation angle as seen from earth station
  alpha_s0(i,delta) - Eq. 86 - reference (unsigned) space station azimuth
  alpha_s(i,delta)  - Eq. 87/88 - signed space station azimuth (east/west branch)
  phi(alpha,i,delta)- Eq. 89 - off-axis angle between direction (alpha, eps_h) and
                                the space station direction (alpha_s, eps_s)
                                (requires the extra inputs alpha, eps_h)

Can be used either as a library (import calc) or as a CLI (see main()).
"""

import argparse
import math

K_DEFAULT = 6.62


def _clamp(x, lo=-1.0, hi=1.0):
    """Guard against floating point drift pushing acos/asin arguments
    just outside [-1, 1]."""
    return max(lo, min(hi, x))


def psi_s(zeta, i, delta):
    """Eq. 84: great-circle arc between the earth station and the sub-satellite point."""
    zeta_r, i_r, delta_r = math.radians(zeta), math.radians(i), math.radians(delta)
    val = math.sin(zeta_r) * math.sin(i_r) + math.cos(zeta_r) * math.cos(i_r) * math.cos(delta_r)
    return math.degrees(math.acos(_clamp(val)))


def eps_s(zeta, i, delta, K=K_DEFAULT):
    """Eq. 85: space station elevation angle as seen from the earth station."""
    psi = psi_s(zeta, i, delta)
    psi_r = math.radians(psi)
    cospsi = math.cos(psi_r)
    denom_sq = 1 + K * K - 2 * K * cospsi
    if denom_sq <= 0:
        raise ValueError("eps_s undefined: 1 + K^2 - 2K*cos(psi_s) <= 0")
    denom = math.sqrt(denom_sq)
    val = (K * cospsi - 1) / denom
    return math.degrees(math.asin(_clamp(val)))


def alpha_s0(zeta, i, delta):
    """Eq. 86: reference space station azimuth (0-180 deg, unsigned)."""
    psi = psi_s(zeta, i, delta)
    zeta_r, i_r, psi_r = math.radians(zeta), math.radians(i), math.radians(psi)
    sinpsi = math.sin(psi_r)
    coszeta = math.cos(zeta_r)
    if abs(sinpsi) < 1e-9 or abs(coszeta) < 1e-9:
        raise ValueError(
            "alpha_s0 undefined (earth station at sub-satellite point, "
            "at a pole, or psi_s = 0/180 deg)"
        )
    val = (math.sin(i_r) - math.sin(zeta_r) * math.cos(psi_r)) / (coszeta * sinpsi)
    return math.degrees(math.acos(_clamp(val)))


def alpha_s(zeta, i, delta):
    """Eq. 87/88: signed space station azimuth.
    delta >= 0 (space station east of earth station) -> Eq. 87
    delta <  0 (space station west of earth station) -> Eq. 88
    """
    a0 = alpha_s0(zeta, i, delta)
    if delta >= 0:
        return a0
    return 360.0 - a0


def phi(alpha, eps_h, zeta, i, delta, K=K_DEFAULT):
    """Eq. 89: off-axis angle between the direction under consideration
    (alpha, eps_h) and the space station direction (alpha_s, eps_s)."""
    es = eps_s(zeta, i, delta, K)
    as_ = alpha_s(zeta, i, delta)
    eps_h_r, es_r = math.radians(eps_h), math.radians(es)
    diff_r = math.radians(alpha - as_)
    val = math.cos(eps_h_r) * math.cos(es_r) * math.cos(diff_r) + math.sin(eps_h_r) * math.sin(es_r)
    return math.degrees(math.acos(_clamp(val)))


def compute_all(zeta, i, delta, K=K_DEFAULT, alpha=None, eps_h=None):
    """Convenience wrapper returning a dict of every computable quantity."""
    out = {}
    out["psi_s"] = psi_s(zeta, i, delta)
    out["eps_s"] = eps_s(zeta, i, delta, K)
    out["alpha_s0"] = alpha_s0(zeta, i, delta)
    out["alpha_s"] = alpha_s(zeta, i, delta)
    if alpha is not None and eps_h is not None:
        out["phi"] = phi(alpha, eps_h, zeta, i, delta, K)
    return out


# ---------------------------------------------------------------------------
# Annex 3 section 2, Case 1 / Case 2: determination of phi(alpha) (Eq. 90-96)
# ---------------------------------------------------------------------------

def delta_s(is_max):
    """Eq. 96: maximum longitude change from the nominal sub-satellite
    longitude, for a satellite with maximum orbital inclination is_max
    (degrees)."""
    return (is_max ** 2) / 15.0


def phi_case1(alpha, eps_h, zeta, delta0, K=K_DEFAULT):
    """Case 1 (Eq. 90): no orbital inclination.
    phi(alpha) = phi(alpha, 0, delta0) -- i.e. Eq. 84-89 applied directly
    with i = 0, delta = delta0."""
    out = compute_all(zeta, 0.0, delta0, K, alpha, eps_h)
    out["case"] = "1 (no inclination, Eq. 90)"
    return out


def _frange_inclusive(lo, hi, step):
    """Points from lo to hi (inclusive of both endpoints) spaced by step."""
    if step <= 0:
        raise ValueError("step must be positive")
    if hi < lo:
        lo, hi = hi, lo
    n_steps = int(math.floor((hi - lo) / step + 1e-9))
    pts = [lo + k * step for k in range(n_steps + 1)]
    if not pts or pts[-1] < hi - 1e-9:
        pts.append(hi)
    return pts


def _scan_min(alpha, eps_h, zeta, K, i_values, delta_values):
    """Evaluates Eq. 89 over every (i, delta) pair from the two supplied
    iterables (one of which is normally a single fixed value) and returns
    (min_phi, i_at_min, delta_at_min). Points where the geometry is
    undefined are skipped."""
    best = None
    for iv in i_values:
        for dv in delta_values:
            try:
                v = phi(alpha, eps_h, zeta, iv, dv, K)
            except ValueError:
                continue
            if best is None or v < best[0]:
                best = (v, iv, dv)
    if best is None:
        raise ValueError("phi undefined over the entire search range")
    return best


def phi_case2(alpha, eps_h, zeta, delta0, is_max, K=K_DEFAULT, step=1.0):
    """Case 2 (Eq. 91-96): slightly inclined orbit.
    Bounds the satellite's trajectory by a box in (i, delta) space and
    scans its 4 edges for the minimum off-axis angle."""
    ds = delta_s(is_max)
    d_lo, d_hi = delta0 - ds, delta0 + ds
    i_lo, i_hi = -is_max, is_max

    delta_pts = _frange_inclusive(d_lo, d_hi, step)
    i_pts = _frange_inclusive(i_lo, i_hi, step)

    # Eq. 92: top edge, i = +is, delta scanned
    phi1, _, d1 = _scan_min(alpha, eps_h, zeta, K, [is_max], delta_pts)
    # Eq. 93: bottom edge, i = -is, delta scanned
    phi2, _, d2 = _scan_min(alpha, eps_h, zeta, K, [-is_max], delta_pts)
    # Eq. 94: left edge, delta = delta0 - delta_s, i scanned
    phi3, i3, _ = _scan_min(alpha, eps_h, zeta, K, i_pts, [d_lo])
    # Eq. 95: right edge, delta = delta0 + delta_s, i scanned
    phi4, i4, _ = _scan_min(alpha, eps_h, zeta, K, i_pts, [d_hi])

    candidates = {
        "phi1": (phi1, "i=+is edge (Eq. 92), delta=%.3f" % d1),
        "phi2": (phi2, "i=-is edge (Eq. 93), delta=%.3f" % d2),
        "phi3": (phi3, "delta=delta0-delta_s edge (Eq. 94), i=%.3f" % i3),
        "phi4": (phi4, "delta=delta0+delta_s edge (Eq. 95), i=%.3f" % i4),
    }
    best_key = min(candidates, key=lambda k: candidates[k][0])

    return {
        "delta_s": ds,
        "phi1": phi1,
        "phi2": phi2,
        "phi3": phi3,
        "phi4": phi4,
        "phi": candidates[best_key][0],
        "phi_source": candidates[best_key][1],
        "case": "2 (slightly inclined orbit, Eq. 91-96)",
    }


# ---------------------------------------------------------------------------
# Annex 3 section 3: antenna gain towards the horizon G(phi) (Eq. 97)
# ---------------------------------------------------------------------------

def estimate_d_over_lambda(gmax, frequency_ghz=None, eta=None):
    """Estimate D/lambda from the main beam axis gain Gmax (dBi), for use
    when D and/or lambda are not directly available.

    Standard parabolic-antenna relation (ITU-R S.465-6 / S.580-6):
        G = eta * (pi * D/lambda)^2
        => D/lambda = (1/pi) * sqrt(10^(Gmax/10) / eta),   eta = 0.55 (ETA_DEFAULT)

    Fallback: if Gmax is missing (None / 0 / negative / not a number) the
    ratio is taken from the standard 3.7 m Ku-band earth-station diameter
    (D_FALLBACK_M) at `frequency_ghz` (F_FALLBACK_GHZ = 14.25 GHz if no
    frequency is known), so the result is NEVER 0 and Eq. 97 never has to
    run with D/lambda = 0.

    (Previously this used the rougher Gmax ~ 20*log10(D/lambda) + 7.7
    approximation, which is the same relation with eta ~ 0.58; it also
    returned a tiny/zero-ish ratio for a missing Gmax.)
    """
    eta_use = ETA_DEFAULT if eta is None else eta
    g = _pos(gmax)
    if g is not None:
        return d_over_lambda_from_gmax(g, eta_use)
    f = _pos(frequency_ghz)
    return D_FALLBACK_M / wavelength_from_ghz(f if f is not None else F_FALLBACK_GHZ)


# ---------------------------------------------------------------------------
# Default / fallback antenna parameters (ITU-R S.465 / S.580 parabolic model)
# ---------------------------------------------------------------------------
# Used when D and/or D/lambda is missing (ITU import or manual entry), so the
# Eq. 97 gain calculation never has to run with D/lambda = 0.

ETA_DEFAULT = 0.55          # standard ITU aperture efficiency
D_FALLBACK_M = 3.7          # conservative Ku-band earth station diameter (m)
F_FALLBACK_GHZ = 14.25      # Ku-band uplink mid-band; only used when no frequency is known
_C_LIGHT = 299792458.0      # m/s
D_OVER_LAMBDA_MIN = 35.0    # Eq. 97 validity limit


def wavelength_from_ghz(frequency_ghz):
    """Wavelength (m) for a frequency in GHz."""
    if frequency_ghz is None or frequency_ghz <= 0:
        raise ValueError("frequency must be > 0 GHz")
    return _C_LIGHT / (frequency_ghz * 1e9)


def d_over_lambda_from_gmax(gmax_dbi, eta=ETA_DEFAULT):
    """D/lambda from the maximum isotropic gain, parabolic-antenna relation
    (ITU-R S.465 / S.580):  G = eta * (pi * D/lambda)^2
        => D/lambda = (1/pi) * sqrt(10^(Gmax/10) / eta)
    """
    if eta <= 0:
        raise ValueError("eta must be > 0")
    return math.sqrt(10 ** (gmax_dbi / 10.0) / eta) / math.pi


def gmax_from_d_over_lambda(d_over_lambda, eta=ETA_DEFAULT):
    """Inverse of d_over_lambda_from_gmax(): Gmax = 10*log10(eta*(pi*D/lambda)^2)."""
    if d_over_lambda <= 0 or eta <= 0:
        raise ValueError("D/lambda and eta must be > 0")
    return 10.0 * math.log10(eta * (math.pi * d_over_lambda) ** 2)


def scale_gmax_for_d_over_lambda(gmax_old_dbi, d_over_lambda_old, d_over_lambda_new):
    """Main-beam gain after the dish size changes at a fixed frequency and efficiency:

        Gmax_new = Gmax_old + 20 * log10( (D/lambda)_new / (D/lambda)_old )

    This is the same G = eta * (pi * D/lambda)^2 law as gmax_from_d_over_lambda(), applied as a
    RATIO, so it keeps the antenna's own (e.g. filed) efficiency instead of silently replacing it
    with eta = 0.55, and it returns exactly Gmax_old when the diameter is unchanged. Used by the
    Step 9 mitigation panel: a bigger dish has a higher Gmax. Returns Gmax_old_dbi unchanged if
    any argument is missing / not positive."""
    try:
        g0, a, b = float(gmax_old_dbi), float(d_over_lambda_old), float(d_over_lambda_new)
    except (TypeError, ValueError):
        return gmax_old_dbi
    if not (a > 0 and b > 0) or g0 != g0:
        return gmax_old_dbi
    return g0 + 20.0 * math.log10(b / a)


def _pos(x):
    """float(x) if it is a finite number > 0, else None (0 / blank = 'missing')."""
    try:
        f = float(x)
    except (TypeError, ValueError):
        return None
    return f if (f == f and f > 0 and f != float("inf")) else None


def resolve_antenna_defaults(gmax_dbi=None, diameter_m=None, wavelength=None,
                             d_over_lambda=None, frequency_ghz=None, eta=ETA_DEFAULT):
    """Work out a usable D/lambda (and D, lambda, Gmax) from whatever is known.
    Values <= 0 or None count as missing. Priority:
      1. D/lambda given                         -> used as is
      2. D and lambda (or D and frequency)      -> D / lambda
      3. Gmax known                             -> S.465/S.580, eta = 0.55
      4. nothing usable                         -> D = 3.7 m (or the given D)
                                                   at the known frequency
                                                   (14.25 GHz if none is known)
    Returns a dict: d_over_lambda, diameter_m, wavelength_m, gmax_dbi,
    gmax_estimated (bool), source (str), note (str), warnings (list[str]).
    """
    D, lam = _pos(diameter_m), _pos(wavelength)
    f, g, dl_in = _pos(frequency_ghz), _pos(gmax_dbi), _pos(d_over_lambda)
    lam_from_freq = False
    if lam is None and f is not None:
        lam, lam_from_freq = wavelength_from_ghz(f), True

    warnings = []
    if dl_in is not None:
        dl, source, note = dl_in, "given", "D/λ as entered"
    elif D is not None and lam is not None:
        dl = D / lam
        source = "D_and_frequency" if lam_from_freq else "D_and_lambda"
        note = "D/λ = D / λ from the antenna diameter"
    elif g is not None:
        dl = d_over_lambda_from_gmax(g, eta)
        source = "gmax_S465"
        note = "D/λ estimated from Gmax (ITU-R S.465/S.580, η = %.2f)" % eta
    else:
        D_use = D if D is not None else D_FALLBACK_M
        if lam is None:
            lam = wavelength_from_ghz(F_FALLBACK_GHZ)
            warnings.append("No frequency known - assumed %.2f GHz (Ku-band uplink) "
                            "for the fallback D/λ." % F_FALLBACK_GHZ)
        dl = D_use / lam
        if D is None:
            D = D_use
            source = "fallback_3.7m"
            note = ("Gmax and D both missing - assumed D = %.1f m (Ku-band earth station default)"
                    % D_FALLBACK_M)
        else:
            source = "fallback_D_given"
            note = "D/λ from the given D at an assumed frequency"

    # Fill in the companions that can be derived consistently.
    if lam is not None and D is None:
        D = dl * lam
    if lam is None and D is not None:
        lam = D / dl
    if g is not None:
        gmax_out, gmax_est = g, False
    else:
        gmax_out, gmax_est = gmax_from_d_over_lambda(dl, eta), True

    if dl < D_OVER_LAMBDA_MIN:
        warnings.append("D/λ = %.2f is below %.0f - the Eq. 97 pattern is not valid "
                        "for such a small antenna." % (dl, D_OVER_LAMBDA_MIN))
    return {
        "d_over_lambda": dl, "diameter_m": D, "wavelength_m": lam,
        "gmax_dbi": gmax_out, "gmax_estimated": gmax_est,
        "source": source, "note": note, "warnings": warnings,
    }


def g1_gain(d_over_lambda):
    """First side-lobe gain G1 (dBi). Valid for D/lambda >= 35."""
    if d_over_lambda >= 100:
        return -1.0 + 15.0 * math.log10(d_over_lambda)
    elif d_over_lambda >= 35:
        return -21.0 + 25.0 * math.log10(d_over_lambda)
    raise ValueError("This pattern requires D/lambda >= 35 (got %.3f)" % d_over_lambda)


def phi_m_deg(d_over_lambda, gmax, g1):
    """phi_m (degrees): off-axis angle where the main-lobe curve meets G1."""
    diff = gmax - g1
    if diff < 0:
        raise ValueError("Gmax must be >= G1 (got Gmax=%.3f, G1=%.3f)" % (gmax, g1))
    return (20.0 / d_over_lambda) * math.sqrt(diff)


def phi_r_deg(d_over_lambda):
    """phi_r (degrees): off-axis angle where G1 meets the 29-25*log(phi) curve."""
    if d_over_lambda >= 100:
        return 15.85 * (d_over_lambda ** -0.6)
    elif d_over_lambda >= 35:
        return 100.0 / d_over_lambda
    raise ValueError("This pattern requires D/lambda >= 35 (got %.3f)" % d_over_lambda)


# Far-side-lobe envelope used beyond phi_r. The main lobe and the first side lobe G1 are the same
# for every pattern (RR Appendix 7 Annex 3, Eq. 97); only the envelope beyond phi_r differs.
#   "ap7"  : RR Appendix 7 Annex 3 Eq. 97  ->  29 - 25 log(phi) up to 36 deg, then -10 dBi.
#   "s580" : Rec. ITU-R S.580-6 envelope, which is the ITU antenna pattern APEREC015V01
#            (AP30B / S.580-6 reference earth-station pattern); S.465 is used beyond 20 deg:
#            29 - 25 log(phi) up to 20 deg, -3.5 dBi for 20-26.3 deg,
#            32 - 25 log(phi) for 26.3-48 deg, -10 dBi beyond 48 deg.
PATTERN_AP7 = "ap7"
PATTERN_S580 = "s580"
PATTERN_DEFAULT = PATTERN_S580
PATTERN_LABELS = {
    PATTERN_AP7: "RR Appendix 7 Annex 3, Eq. 97 (29 - 25 log \u03c6, floor -10 dBi from 36\u00b0)",
    PATTERN_S580: "APEREC015V01 / ITU-R S.580-6 (32 - 25 log \u03c6 up to 48\u00b0, floor -10 dBi)",
}


def normalize_pattern(pattern):
    """Return a valid pattern key (None / '' -> the default); raise ValueError otherwise."""
    if pattern in (None, ""):
        return PATTERN_DEFAULT
    key = str(pattern).strip().lower()
    if key not in PATTERN_LABELS:
        raise ValueError("unknown antenna pattern %r (use one of %s)" % (pattern, sorted(PATTERN_LABELS)))
    return key


def gain_at_phi(phi_val, d_over_lambda, gmax, pattern=PATTERN_DEFAULT):
    """Eq. 97: horizon antenna gain G(phi) (dBi) at off-axis angle phi_val (deg).

    ``pattern`` selects the far-side-lobe envelope beyond phi_r (see PATTERN_LABELS). The default
    "ap7" is exactly the previous behaviour."""
    if not (0 <= phi_val <= 180):
        raise ValueError("phi must be between 0 and 180 degrees")
    pattern = normalize_pattern(pattern)

    g1 = g1_gain(d_over_lambda)
    phim = phi_m_deg(d_over_lambda, gmax, g1)
    phir = phi_r_deg(d_over_lambda)

    if phim > phir:
        raise ValueError(
            "phi_m (%.4f deg) > phi_r (%.4f deg): the antenna parameters given "
            "do not produce a physically ordered pattern; double-check Gmax / D/lambda." % (phim, phir)
        )

    if phi_val < phim:
        g = gmax - 2.5e-3 * (d_over_lambda * phi_val) ** 2
        branch = "0 <= phi < phi_m (main lobe)"
    elif phi_val < phir:
        g = g1
        branch = "phi_m <= phi < phi_r (near side lobes, G1)"
    elif pattern == PATTERN_S580:
        if phi_val <= 20.0:
            g = 29.0 - 25.0 * math.log10(phi_val)
            branch = "S.580-6: phi_r <= phi <= 20 deg (29 - 25 log phi)"
        elif phi_val <= 26.3:
            g = -3.5
            branch = "S.580-6: 20 < phi <= 26.3 deg (-3.5 dBi)"
        elif phi_val < 48.0:
            g = 32.0 - 25.0 * math.log10(phi_val)
            branch = "S.580-6/S.465: 26.3 < phi < 48 deg (32 - 25 log phi)"
        else:
            g = -10.0
            branch = "S.580-6/S.465: 48 <= phi <= 180 deg (-10 dBi)"
    elif phi_val < 36:
        g = 29.0 - 25.0 * math.log10(phi_val)
        branch = "phi_r <= phi < 36 deg"
    else:
        g = -10.0
        branch = "36 <= phi <= 180 deg"

    return {
        "pattern": pattern,
        "d_over_lambda": d_over_lambda,
        "g1": g1,
        "phi_m": phim,
        "phi_r": phir,
        "gain": g,
        "branch": branch,
    }


# ---------------------------------------------------------------------------
# Per-azimuth horizon gain Gt(alpha): the "teardrop" (Eq. 89 + Eq. 97)
# ---------------------------------------------------------------------------

def off_axis_angle_deg(azimuth, sat_az, sat_el, horizon_el):
    """Off-axis angle phi (deg, 0-180) between the satellite direction (sat_az, sat_el) and the
    horizon direction (azimuth, horizon_el). All inputs in degrees:

        cos(phi) = cos(eps_h) cos(eps_s) cos(alpha - alpha_s) + sin(eps_h) sin(eps_s)
    """
    eh, es = math.radians(horizon_el), math.radians(sat_el)
    d_az = math.radians(azimuth - sat_az)
    val = math.cos(eh) * math.cos(es) * math.cos(d_az) + math.sin(eh) * math.sin(es)
    return math.degrees(math.acos(_clamp(val)))


def get_gain_details_for_azimuth(azimuth, sat_az, sat_el, horizon_el, gmax, d_over_lambda,
                                 pattern=PATTERN_DEFAULT):
    """Like get_gain_for_azimuth() but returns the Eq. 97 dict from gain_at_phi() (gain, branch,
    g1, phi_m, phi_r, ...) with the off-axis angle added as ``phi``."""
    phi_val = off_axis_angle_deg(azimuth, sat_az, sat_el, horizon_el)
    out = gain_at_phi(phi_val, d_over_lambda, gmax, pattern)
    out["phi"] = phi_val
    return out


def get_gain_for_azimuth(azimuth, sat_az, sat_el, horizon_el, gmax, d_over_lambda,
                         pattern=PATTERN_DEFAULT):
    """Horizon antenna gain Gt(alpha) in dBi for ONE azimuth.

    Step A - off-axis angle phi from the satellite direction (sat_az, sat_el) to the horizon
             direction (azimuth, horizon_el)           [off_axis_angle_deg()]
    Step B - Eq. 97 pattern G(phi) (ITU-R S.465 / AP7 Annex 3):
               0      <= phi < phi_m : Gmax - 2.5e-3 * (D/lambda * phi)^2   (main beam)
               phi_m  <= phi < phi_r : G1                                   (first side lobe)
               phi_r  <= phi < 36    : 29 - 25 log10(phi)                   (far side lobes)
               phi    >= 36          : -10 dBi                              (back-lobe floor)

    Nothing here knows about an operating azimuth sector: pointing away from the satellite
    drops the gain to the -10 dBi floor purely through phi. Call it for all 0-360 degrees.
    """
    return float(get_gain_details_for_azimuth(
        azimuth, sat_az, sat_el, horizon_el, gmax, d_over_lambda, pattern)["gain"])


def satellite_azimuth_elevation(zeta, delta, i=0.0, K=K_DEFAULT):
    """(alpha_s, eps_s) in degrees, Eq. 85-88, for an earth station at latitude ``zeta``, a
    satellite at sub-satellite latitude ``i`` (0 for the GSO) and longitude difference ``delta``
    (satellite minus station, + East)."""
    return alpha_s(zeta, i, delta), eps_s(zeta, i, delta, K)


def main():
    parser = argparse.ArgumentParser(description="AP7 Annex 3 calculator")
    sub = parser.add_subparsers(dest="mode", required=True)

    geo = sub.add_parser("geometry", help="Eq. 84-89: general geometry for given zeta, i, delta")
    geo.add_argument("--zeta", type=float, required=True, help="Earth station latitude (deg)")
    geo.add_argument("--i", type=float, required=True, help="Sub-satellite latitude (deg)")
    geo.add_argument("--delta", type=float, required=True, help="Longitude difference (deg)")
    geo.add_argument("--K", type=float, default=K_DEFAULT, help="Orbit radius / Earth radius")
    geo.add_argument("--alpha", type=float, default=None, help="Azimuth under consideration (deg)")
    geo.add_argument("--eps_h", type=float, default=None, help="Horizon elevation at that azimuth (deg)")

    c1 = sub.add_parser("case1", help="Eq. 90: phi(alpha) with no orbital inclination")
    c1.add_argument("--zeta", type=float, required=True, help="Earth station latitude (deg)")
    c1.add_argument("--delta0", type=float, required=True, help="Nominal longitude difference (deg)")
    c1.add_argument("--K", type=float, default=K_DEFAULT, help="Orbit radius / Earth radius")
    c1.add_argument("--alpha", type=float, required=True, help="Azimuth under consideration (deg)")
    c1.add_argument("--eps_h", type=float, required=True, help="Horizon elevation at that azimuth (deg)")

    c2 = sub.add_parser("case2", help="Eq. 91-96: phi(alpha) with a slightly inclined orbit")
    c2.add_argument("--zeta", type=float, required=True, help="Earth station latitude (deg)")
    c2.add_argument("--delta0", type=float, required=True, help="Nominal longitude difference (deg)")
    c2.add_argument("--is_max", type=float, required=True, help="Maximum orbital inclination is (deg)")
    c2.add_argument("--K", type=float, default=K_DEFAULT, help="Orbit radius / Earth radius")
    c2.add_argument("--step", type=float, default=1.0, help="Grid search step in i/delta (deg), 0.5-1.0 recommended")
    c2.add_argument("--alpha", type=float, required=True, help="Azimuth under consideration (deg)")
    c2.add_argument("--eps_h", type=float, required=True, help="Horizon elevation at that azimuth (deg)")

    dfl = sub.add_parser("antenna_defaults", help="ITU default D/lambda (S.465/S.580, eta=0.55; 3.7 m fallback)")
    dfl.add_argument("--gmax", type=float, default=None, help="Main beam axis gain (dBi)")
    dfl.add_argument("--diameter", type=float, default=None, help="Antenna diameter D (m)")
    dfl.add_argument("--frequency_ghz", type=float, default=None, help="Frequency (GHz)")

    est = sub.add_parser("estimate_dl", help="Estimate D/lambda from Gmax (S.465/S.580, eta=0.55; 3.7 m fallback if Gmax is missing)")
    est.add_argument("--gmax", type=float, default=None, help="Main beam axis antenna gain (dBi); omit to use the 3.7 m fallback")
    est.add_argument("--frequency_ghz", type=float, default=None, help="Frequency (GHz), only used by the 3.7 m fallback")

    gain = sub.add_parser("gain", help="Eq. 97: horizon antenna gain G(phi)")
    gain.add_argument("--phi", type=float, required=True, help="Off-axis angle (deg)")
    gain.add_argument("--gmax", type=float, required=True, help="Main beam axis antenna gain (dBi)")
    gain.add_argument("--wavelength", type=float, default=None, help="Wavelength lambda (m)")
    gain.add_argument("--diameter", type=float, default=None, help="Antenna diameter D (m)")
    gain.add_argument("--d_over_lambda", type=float, default=None,
                       help="D/lambda directly (overrides wavelength/diameter if given)")
    gain.add_argument("--pattern", default=PATTERN_DEFAULT, choices=sorted(PATTERN_LABELS),
                       help="far-side-lobe envelope: ap7 = RR App.7 Annex 3 Eq. 97 (default), "
                            "s580 = APEREC015V01 / S.580-6")

    args = parser.parse_args()

    # Simple "key=value" output, one per line: easy for any caller (Java, shell, etc.)
    # to parse without needing a JSON library.
    try:
        if args.mode == "geometry":
            results = compute_all(args.zeta, args.i, args.delta, args.K, args.alpha, args.eps_h)
        elif args.mode == "case1":
            results = phi_case1(args.alpha, args.eps_h, args.zeta, args.delta0, args.K)
        elif args.mode == "case2":
            results = phi_case2(args.alpha, args.eps_h, args.zeta, args.delta0, args.is_max, args.K, args.step)
        elif args.mode == "antenna_defaults":
            r = resolve_antenna_defaults(args.gmax, args.diameter, None, None, args.frequency_ghz)
            results = {k: ("; ".join(v) if isinstance(v, list) else v) for k, v in r.items()}
        elif args.mode == "estimate_dl":
            results = {"d_over_lambda": estimate_d_over_lambda(args.gmax, args.frequency_ghz)}
        elif args.mode == "gain":
            if args.d_over_lambda is not None:
                dl = args.d_over_lambda
            elif args.wavelength is not None and args.diameter is not None:
                if args.wavelength <= 0:
                    raise ValueError("wavelength must be > 0")
                dl = args.diameter / args.wavelength
            else:
                raise ValueError(
                    "Provide D/lambda directly, or both wavelength and diameter, "
                    "or first use 'Estimate D/lambda from Gmax'."
                )
            results = gain_at_phi(args.phi, dl, args.gmax, args.pattern)
        else:
            raise ValueError(f"unknown mode: {args.mode}")

        for k, v in results.items():
            if isinstance(v, float):
                print(f"{k}={v:.6f}")
            else:
                print(f"{k}={v}")
        print("status=OK")
    except Exception as e:
        print(f"error={e}")
        print("status=ERROR")


if __name__ == "__main__":
    main()