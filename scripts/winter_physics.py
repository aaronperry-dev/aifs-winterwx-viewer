"""Terrain-aware AIFS winter diagnosis: modified Bourgouin (Birk et al. 2021).

Probabilities follow the Birk et al. (2021, WAF 36, 425-438) appendix
equations applied to wet-bulb profiles sampled at AIFS pressure levels above
model terrain. They are conditional occurrence scores, not mutually exclusive
fractions or ensemble probabilities.

Viewer-specific adaptations (documented in README):
  * Ties between saturated (100%) scores are broken with the unclipped score.
  * Where the coarse cloud-ice check finds no ice, the native AIFS snow share
    of the interval (sf/tp) is used as ice-initiation evidence:
    ProbIce_eff = ProbIce + (100 - ProbIce) * sf/tp. With only 7 pressure
    levels below 400 hPa the cloud-top check misses shallow or poorly
    resolved ice clouds; without this, fully sub-freezing columns that AIFS
    snows in were labelled freezing drizzle. Where AIFS says liquid, genuine
    supercooled-drizzle (no-ice) diagnoses are unchanged.
    For models without native snowfall (AIGFS) the snow share is 1 where the
    column has no melting layer over a sub-freezing surface, else 0.
  * Snowfall = native AIFS snowfall water equivalent x DGZ-based SLR x a
    ground-melt efficiency that goes from 1 at surface Tw 1.5 C to 0 at 3 C.

All internal physics is SI / degrees C; the pipeline converts to display units.
"""
from __future__ import annotations
import numpy as np

G = 9.80665
EPS = 0.62198
T0 = 273.15
WET_MM = 0.6                 # 6-hour liquid equivalent needed to assign a type
MIX_MIN_SCORE = 25.0         # secondary occurrence score that flags "mix"
MIX_SF_FRACTION = (0.15, 0.85)
AIFS_LEVEL_TOP = 200         # highest pressure level scanned (hPa)


def es_water(t):
    t = np.asarray(t, dtype=float)
    return 6.1094 * np.exp(17.625 * t / (243.04 + t))


def es_ice(t):
    t = np.asarray(t, dtype=float)
    return np.where(t < 0, 6.1121 * np.exp(22.587 * t / (273.86 + t)), es_water(t))


def vapor_pressure(q, p):
    return q * p / (EPS + (1 - EPS) * q)


def wet_bulb(t, e, p):
    """Psychrometric wet-bulb (deg C) by bisection.

    Solves e = es_w(Tw) - 6.6e-4 (1 + 1.15e-3 Tw) p (T - Tw), p in hPa.
    Saturation over liquid water (including supercooled) is intentional.
    """
    t, e, p = np.broadcast_arrays(np.asarray(t, float), np.asarray(e, float), np.asarray(p, float))
    e = np.clip(e, 0, es_water(t))
    low, high = np.full(t.shape, -100.), t.astype(float).copy()
    for _ in range(24):
        mid = (low + high) / 2
        est = es_water(mid) - 0.00066 * (1 + 0.00115 * mid) * p * (t - mid)
        below = est < e
        low = np.where(below, mid, low)
        high = np.where(below, high, mid)
    return np.where(e >= es_water(t) * (1 - 1e-10), t, (low + high) / 2)


def layer_parts(a, b, dz):
    """Exact positive/negative g*dT/T0*dz areas for a linear Tw segment (J/kg)."""
    warm_a, warm_b = np.maximum(a, 0), np.maximum(b, 0)
    cold_a, cold_b = np.maximum(-a, 0), np.maximum(-b, 0)
    crossing = (a * b < 0)
    abs_sum = np.maximum(np.abs(a) + np.abs(b), 1e-12)
    pos = np.where(crossing, (warm_a + warm_b)**2 / abs_sum, warm_a + warm_b)
    neg = np.where(crossing, (cold_a + cold_b)**2 / abs_sum, cold_a + cold_b)
    return 0.5 * dz * G / T0 * pos, 0.5 * dz * G / T0 * neg


def ice_score(t):
    """Birk et al. (2021) Eq. 2: ice probability vs. cloud-top temperature."""
    t = np.asarray(t, dtype=float)
    tc = np.clip(t, -15., -7.)
    poly = -0.065*tc**4 - 3.1544*tc**3 - 56.414*tc**2 - 449.6*tc - 1308
    return np.where(t <= -15, 100., np.where(t >= -7, 0., np.clip(poly, 0, 100)))


def profile_diagnostics(t2, td2, sfc_z, sp, t_pl, z_pl, q_pl):
    """Scan from model terrain (+2 m) upward, using only above-ground levels.

    Returns (ME, RE, elevated ME, ProbIce, surface Tw, max Tw 925-700 hPa,
    wet-bulb-zero height AGL). The wet-bulb zero is the highest Tw = 0 C
    crossing (the level above which the sampled column stays below freezing);
    it is 0 m where the whole column, surface included, is at or below 0 C.
    """
    sfc_tw = wet_bulb(t2, es_water(np.minimum(td2, t2)), sp)
    shape = t2.shape
    z0 = sfc_z + 2
    prev_z, prev_t, prev_tw = z0.copy(), t2.copy(), sfc_tw.copy()
    prev_rh = 100 * es_water(np.minimum(td2, t2)) / es_ice(t2)
    me = np.zeros(shape); re = np.zeros(shape); running_cold = np.zeros(shape)
    elevated_me = np.zeros(shape)
    peak = np.full(shape, -np.inf)
    wbz = np.where(sfc_tw <= 0, 0., np.nan)
    moist_depth = np.zeros(shape); dry_depth = np.zeros(shape)
    moist_min = np.full(shape, np.inf); prob_ice = np.zeros(shape)
    blocked = np.zeros(shape, bool)
    for p in sorted(set(t_pl) & set(z_pl) & set(q_pl), reverse=True):
        if p < AIFS_LEVEL_TOP:
            continue
        t, z, q = t_pl[p], z_pl[p], q_pl[p]
        valid = (p < sp) & (z > prev_z) & np.isfinite(t + z + q)
        dz = np.where(valid, z-prev_z, 0)
        e = vapor_pressure(q, p)
        tw = wet_bulb(t, e, p)
        rh = 100*e/es_ice(t)
        # Melting energy: every warm area. Refreezing energy: cold area below
        # (and between) warm layers, counted when a warm layer is entered.
        pos, neg = layer_parts(prev_tw, tw, dz)
        me += pos
        entering_warm = (prev_tw < 0) & (tw > 0) & valid
        leaving_warm = (prev_tw > 0) & (tw < 0) & valid
        cold_below = np.where(entering_warm, neg, 0)
        re = np.where(valid & (pos > 0), re + running_cold + cold_below, re)
        elevated_me += np.where((pos > 0) & (re > 0), pos, 0)
        running_cold = np.where(valid & (pos > 0), np.where(leaving_warm, neg, 0), running_cold + neg)
        if 700 <= p <= 925:
            peak = np.where(valid, np.maximum(peak, tw), peak)
        # Wet-bulb zero: keep overwriting so the highest crossing wins.
        cross = valid & (prev_tw * tw <= 0) & (prev_tw != tw)
        frac = np.abs(prev_tw) / np.maximum(np.abs(tw - prev_tw), 1e-12)
        wbz = np.where(cross, np.maximum(0, prev_z - z0 + dz * frac), wbz)
        # Ice generation: moist (RH_i > 75%) layers deeper than 1 km, ignoring
        # sources above a >1.5 km dry gap. Split layers at RH_i = 75%.
        old_moist, new_moist = prev_rh > 75, rh > 75
        f = np.where(old_moist != new_moist,
                     np.clip((75-prev_rh)/np.where(rh != prev_rh, rh-prev_rh, 1), 0, 1), 1.)
        mid_t = prev_t + f*(t-prev_t)
        for depth, a, b, is_moist in ((dz*f, prev_t, mid_t, old_moist),
                                     (dz*(1-f), mid_t, t, new_moist)):
            active = valid & (depth > 0)
            moist = active & is_moist
            dry = active & ~is_moist
            moist_depth = np.where(moist, moist_depth+depth, np.where(dry, 0, moist_depth))
            moist_min = np.where(moist, np.minimum(moist_min, np.minimum(a, b)), np.where(dry, np.inf, moist_min))
            dry_depth = np.where(dry, dry_depth+depth, np.where(moist, 0, dry_depth))
            blocked |= dry_depth > 1500
            good = moist & (moist_depth > 1000) & ~blocked
            prob_ice = np.where(good, np.maximum(prob_ice, ice_score(moist_min)), prob_ice)
        prev_z = np.where(valid, z, prev_z)
        prev_t = np.where(valid, t, prev_t)
        prev_tw = np.where(valid, tw, prev_tw)
        prev_rh = np.where(valid, rh, prev_rh)
    peak = np.where(np.isfinite(peak), peak, np.nan)
    return me, re, elevated_me, prob_ice, sfc_tw, peak, wbz


def bourgouin_probabilities(me, re, elevated_me, ice, tw, liquid_share=None, return_raw=False):
    """Birk et al. (2021) appendix equations, order (rain, snow, pellets, freezing).

    liquid_share (0-1, NaN = unknown) is the native liquid share of the
    interval (1 - sf/tp); its snow share raises ProbIce (see module notes).
    With return_raw, also returns unclipped scores used only for tie-breaks.
    """
    i = np.clip(np.asarray(ice, float)/100, 0, 1)
    if liquid_share is not None:
        snow_share = 1 - np.clip(np.nan_to_num(liquid_share, nan=1.0), 0, 1)
        i = i + (1 - i) * snow_share
    snow_raw = i * 1540*np.exp(-0.29*me)
    pellet_raw = np.where((elevated_me > 0) & (re > 0), i*(2.3*re - 42*np.log1p(elevated_me) + 3), 0)
    liquid_i = (-2.1*re + 0.2*me + 458) * np.minimum(me/5, 1)
    liquid_raw = 100*(1-i) + i*np.maximum(liquid_i, 0)
    liquid = 100*(1-i) + i*np.clip(liquid_i, 0, 100)
    raw = np.stack([np.where(tw > 0, liquid_raw, 0), snow_raw, pellet_raw, np.where(tw <= 0, liquid_raw, 0)])
    probs = np.stack([np.where(tw > 0, liquid, 0), np.clip(snow_raw, 0, 100),
                      np.clip(pellet_raw, 0, 100), np.where(tw <= 0, liquid, 0)]).clip(0, 100)
    return (probs, raw) if return_raw else probs


def dominant(probs, raw=None):
    """Index (0-3) of the highest score; saturated ties use unclipped scores."""
    if raw is None:
        return np.argmax(probs, axis=0)
    top = np.max(probs, axis=0)
    tied = probs >= top - 0.5
    return np.argmax(np.where(tied, np.maximum(raw, probs), -np.inf), axis=0)


def classify(probs, tp_mm, previous_probs=None, sf_mm=None, raw=None, profile_ambiguous=None):
    """Dominant ending type (0 none, 1 RA, 2 SN, 3 PL, 4 FZRA) and mix flag.

    Mix = secondary score >= 25%, a confident endpoint phase change, or a
    native snow share of 15-85% where the thermal profile is not unambiguously
    snow (profile_ambiguous). It marks a possible transition during the
    6-hour interval, not necessarily simultaneous types.
    """
    wet = tp_mm >= WET_MM
    code = (dominant(probs, raw) + 1).astype(np.uint8)
    top2 = np.sort(probs, axis=0)[-2]
    mix = top2 >= MIX_MIN_SCORE
    if previous_probs is not None:
        prev = np.argmax(previous_probs, axis=0) + 1
        mix |= (prev != code) & (np.max(previous_probs, axis=0) >= 50) & (np.max(probs, axis=0) >= 50)
    if sf_mm is not None:
        fraction = np.divide(sf_mm, tp_mm, out=np.zeros_like(tp_mm, dtype=float), where=tp_mm > 0)
        band = (fraction >= MIX_SF_FRACTION[0]) & (fraction <= MIX_SF_FRACTION[1])
        if profile_ambiguous is not None:
            band &= profile_ambiguous
        mix |= band
    return np.where(wet, code, 0).astype(np.uint8), (wet & mix).astype(np.uint8)


def snow_fraction(probs):
    """Uncalibrated phase-share proxy for the tp fallback (no native sf)."""
    total = probs.sum(axis=0)
    return np.divide(probs[1], total, out=np.zeros_like(total), where=total > 0)


def melt_efficiency(tw_sfc):
    """Share of falling snow that accumulates: 1 at Tw <= 1.5 C, 0 at Tw >= 3 C."""
    return np.interp(tw_sfc, [1.5, 3.0], [1.0, 0.0])


def slr(t2, tw, sp, t_pl, q_pl, w_pl):
    """Heuristic DGZ / ice-saturation / ascent / surface-Tw snow-to-liquid ratio.

    Returns (ratio 4-25, method tag). Samples 22 ln(p)-interpolated levels
    from 412.5 to 937.5 hPa, never extrapolating below model terrain.
    """
    common = sorted(set(t_pl) & set(q_pl))
    fallback = np.interp(t2, [-18, -12, -6, -1, 2], [20, 16, 12, 9, 6])
    if len(common) < 3:
        return fallback, "t2m_fallback"
    targets = np.arange(412.5, 950, 25.)
    tsum = np.zeros_like(t2); wsum = np.zeros_like(t2); neff = np.zeros_like(t2)
    omega_levels = sorted(set(w_pl) & set(common))
    has_omega = len(omega_levels) >= 3

    def interp(levels, values, p):
        j = np.searchsorted(levels, p)
        if j == 0 or j == len(levels):
            return np.full_like(t2, np.nan)
        a, b = levels[j-1:j+1]
        w = (np.log(p)-np.log(a))/(np.log(b)-np.log(a))
        return np.where((b < sp) & (p < sp), values[a]+w*(values[b]-values[a]), np.nan)

    for p in targets:
        t = interp(common, t_pl, p); q = interp(common, q_pl, p)
        valid = np.isfinite(t+q)
        rh = np.where(valid, 100*vapor_pressure(np.where(valid, q, 0), p)/es_ice(np.where(valid, t, 0)), 0)
        sat = np.clip((rh-80)/15, 0, 1)
        dgz = np.where(valid, np.minimum(np.clip((t+19)/2, 0, 1), np.clip((-11-t)/2, 0, 1)), 0)
        if has_omega:
            w = interp(omega_levels, w_pl, p)
            lift = np.where(np.isfinite(w), np.clip(-w/.15, 0, 1), 0.)
        else:
            lift = np.ones_like(t2)
        neff += dgz*sat*lift*.5
        weight = np.where(valid, sat*(.2+.8*lift), 0)
        tsum += np.where(valid, t*weight, 0); wsum += weight
    neff = np.clip(neff, 0, 5)
    if not has_omega:
        neff = np.clip(neff*.7, 0, 4)
    teff = np.divide(tsum, wsum, out=np.array(tw, dtype=float, copy=True), where=wsum > .25)
    base = np.interp(teff, [-28, -22, -18, -8, -3, 0, 2], [8.5, 9.5, 10, 10, 8.5, 7, 5])
    cap = np.interp(tw, [-3, -1.5, -.5, 0, .8, 1.5, 3], [25, 18, 13.5, 10, 7.5, 5.5, 4])
    comp = np.interp(tw, [-1.5, 1.5], [1, .75])
    result = np.clip(np.minimum((base+1.4*neff+.32*neff**2)*comp, cap), 4, 25)
    return result, "dgz_tw_omega" if has_omega else "dgz_tw_no_omega"


# Display-unit conversions shared by the pipeline and tests.
def c_to_f(c):
    return np.asarray(c) * 9 / 5 + 32


M_TO_FT = 3.280839895013123
MM_TO_IN = 1 / 25.4
