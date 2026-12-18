"""Terrain-aware AIFS winter diagnosis; modified Bourgouin (Birk et al. 2021).

Probabilities are conditional weather-type occurrence scores, not mutually
exclusive fractions or ensemble probabilities. Sparse pressure-level sampling
and a deterministic display rule are adaptations, not the NWS operational code.
"""
from __future__ import annotations
import numpy as np

G = 9.80665
EPS = 0.62198
WET_MM = 0.6
# Viewer-specific decision: second type >= 25% occurrence score -> mixed.
MIX_MIN_SCORE = 25.0


def es_water(t):
    t = np.asarray(t)
    return 6.1094 * np.exp(17.625 * t / (243.04 + t))


def es_ice(t):
    t = np.asarray(t)
    return np.where(t < 0, 6.1121 * np.exp(22.587 * t / (273.86 + t)), es_water(t))


def vapor_pressure(q, p):
    return q * p / (EPS + (1 - EPS) * q)


def wet_bulb(t, e, p):
    """Pressure-aware ventilated psychrometric approximation, degrees C.
    
    Solve e = es(Tw) - 0.00066(1+0.00115Tw) p (T-Tw) by bisection.
    Liquid-water saturation (including supercooled water) is intentional.
    """
    t, e, p = np.broadcast_arrays(t, e, p)
    e = np.clip(e, 0, es_water(t))
    low, high = np.full(t.shape, -100.), t.astype(float).copy()
    for _ in range(22):
        mid = (low + high) / 2
        est = es_water(mid) - 0.00066 * (1 + 0.00115 * mid) * p * (t - mid)
        low = np.where(est < e, mid, low)
        high = np.where(est >= e, mid, high)
    return np.where(e >= es_water(t) * (1 - 1e-10), t, (low + high) / 2)


def layer_parts(a, b, dz):
    """Exact positive/negative areas for a piecewise linear profile."""
    warm_a, warm_b = np.maximum(a, 0), np.maximum(b, 0)
    cold_a, cold_b = np.maximum(-a, 0), np.maximum(-b, 0)
    crossing = (a * b < 0)
    abs_sum = np.maximum(np.abs(a) + np.abs(b), 1e-12)
    pos = np.where(crossing, (warm_a + warm_b)**2 / abs_sum, warm_a + warm_b)
    neg = np.where(crossing, (cold_a + cold_b)**2 / abs_sum, cold_a + cold_b)
    return 0.5 * dz * G / 273.15 * pos, 0.5 * dz * G / 273.15 * neg


def ice_score(t):
    t = np.clip(t, -15., -7.)
    poly = -0.065*t**4 - 3.1544*t**3 - 56.414*t**2 - 449.6*t - 1308
    return np.where(t <= -15, 100., np.where(t >= -7, 0., np.clip(poly, 0, 100)))


def profile_diagnostics(t2, td2, sfc_z, sp, t_pl, z_pl, q_pl):
    """Scan ground to top, connecting only atmospheric levels, no below-ground data.

    Surface is model terrain + 2 m. Compute thermal energies on all available
    levels, ice generation from >75% ice RH and >1 km moist layers, excluding
    upper sources separated from the ground by >1.5 km dry layers. RH crossing
    heights are linearly interpolated from the sampled profile.
    """
    sfc_tw = wet_bulb(t2, es_water(np.minimum(td2, t2)), sp)
    shape = t2.shape
    z0 = sfc_z + 2
    prev_z, prev_t, prev_tw = z0.copy(), t2.copy(), sfc_tw.copy()
    prev_rh = 100 * es_water(np.minimum(td2, t2)) / es_ice(t2)
    me = np.zeros(shape); re = np.zeros(shape); running_cold = np.zeros(shape)
    elevated_me = np.zeros(shape)
    seen_warm = np.zeros(shape, bool)
    peak = np.full(shape, -np.inf)
    zero_height = np.full(shape, np.nan)
    moist_depth = np.zeros(shape); dry_depth = np.zeros(shape)
    moist_min = np.full(shape, np.inf); prob_ice = np.zeros(shape)
    blocked = np.zeros(shape, bool)
    for p in sorted(set(t_pl) & set(z_pl) & set(q_pl), reverse=True):
        t, z, q = t_pl[p], z_pl[p], q_pl[p]
        valid = (p < sp) & (z > prev_z) & np.isfinite(t + z + q)
        dz = np.where(valid, z-prev_z, 0)
        e = vapor_pressure(q, p)
        tw = wet_bulb(t, e, p)
        rh = 100*e/es_ice(t)
        # Thermal energy: scan upwards and retain cold energy under a warm layer.
        pos, neg = layer_parts(prev_tw, tw, dz)
        me += pos
        # Cold depth below first warm layer and between warm layers. A cold
        # portion above the current warm layer is not counted until another
        # warm layer is encountered aloft.
        entering_warm = (prev_tw < 0) & (tw > 0) & valid
        leaving_warm = (prev_tw > 0) & (tw < 0) & valid
        cold_below = np.where(entering_warm, neg, 0)
        re = np.where(valid & (pos > 0), re + running_cold + cold_below, re)
        elevated_me += np.where((pos > 0) & (re > 0), pos, 0)
        running_cold = np.where(valid & (pos > 0), np.where(leaving_warm, neg, 0), running_cold + neg)
        seen_warm |= (pos > 0)
        if 700 <= p <= 925:
            peak = np.where(valid, np.maximum(peak, tw), peak)
        cross = valid & (prev_tw * tw <= 0) & (prev_tw != tw) & np.isnan(zero_height)
        zero_height = np.where(cross, np.maximum(0, prev_z-z0 + dz*np.abs(prev_tw)/np.maximum(np.abs(tw-prev_tw), 1e-12)), zero_height)
        # Split a layer at RH_i=75%. Process the two segments in bottom-up order.
        old_moist, new_moist = prev_rh > 75, rh > 75
        frac = np.where(old_moist != new_moist, np.clip((75-prev_rh)/np.where(rh != prev_rh, rh-prev_rh, 1),0,1), 1.)
        mid_t = prev_t + frac*(t-prev_t)
        for depth, a, b, is_moist in ((dz*frac, prev_t, mid_t, old_moist),
                                     (dz*(1-frac), mid_t, t, new_moist)):
            active = valid & (depth > 0)
            moist = active & is_moist
            dry = active & ~is_moist
            moist_depth = np.where(moist, moist_depth+depth, np.where(dry,0,moist_depth))
            moist_min = np.where(moist, np.minimum(moist_min,np.minimum(a,b)),np.where(dry,np.inf,moist_min))
            dry_depth = np.where(dry,dry_depth+depth,np.where(moist,0,dry_depth))
            blocked |= dry_depth > 1500
            good = moist & (moist_depth > 1000) & ~blocked
            prob_ice = np.where(good, np.maximum(prob_ice, ice_score(moist_min)), prob_ice)
        prev_z = np.where(valid,z,prev_z)
        prev_t = np.where(valid,t,prev_t)
        prev_tw = np.where(valid,tw,prev_tw)
        prev_rh = np.where(valid,rh,prev_rh)
    peak = np.where(np.isfinite(peak),peak,np.nan)
    return me, re, elevated_me, prob_ice, sfc_tw, peak, zero_height


def bourgouin_probabilities(me, re, elevated_me, ice, tw):
    """Birk et al. 2021 Appendix equations and ice-probability adjustment."""
    i = np.clip(ice/100,0,1)
    snow = i * np.clip(1540*np.exp(-0.29*me),0,100)
    pellets = i * np.clip(2.3*re-42*np.log1p(elevated_me)+3,0,100)
    pellets = np.where((elevated_me > 0)&(re > 0),pellets,0)
    liquid = np.clip(-2.1*re+0.2*me+458,0,100)*np.minimum(me/5,1)
    liquid = 100-ice + i*liquid
    rain = np.where(tw > 0,liquid,0)
    freezing = np.where(tw <= 0,liquid,0)
    return np.stack([rain,snow,pellets,freezing]).clip(0,100)


def classify(probs, tp_mm, previous_probs=None, sf_mm=None):
    """Choose dominant ending type; flag ambiguous or interval-changing cases.

    Native snowfall/total proportion is independent evidence of a mixed 6h
    interval, not a measurement of simultaneous surface phase.
    """
    wet = tp_mm >= WET_MM
    code = np.argmax(probs, axis=0).astype(np.uint8)+1
    top2 = np.sort(probs,axis=0)[-2]
    mix = top2 >= MIX_MIN_SCORE
    if previous_probs is not None:
        prev = np.argmax(previous_probs,axis=0)+1
        mix |= (prev != code) & (np.max(previous_probs,axis=0)>=50) & (np.max(probs,axis=0)>=50)
    if sf_mm is not None:
        fraction = np.divide(sf_mm,tp_mm,out=np.zeros_like(tp_mm),where=tp_mm>0)
        # Native sf supports snow occurring during the window, and substantial
        # non-snow precip supports a mixed interval. This is an advisory flag.
        mix |= (fraction >= .15) & (fraction <= .85)
    return np.where(wet,code,0).astype(np.uint8), (wet & mix).astype(np.uint8)


def snow_fraction(probs):
    """Uncalibrated phase-share proxy for tp fallback, not PoWT itself."""
    total = probs.sum(axis=0)
    return np.divide(probs[1],total,out=np.zeros_like(total),where=total>0)


def slr(t2, tw, sp, t_pl, q_pl, w_pl):
    """Existing heuristic DGZ SLR, corrected for terrain and missing-level limits."""
    common = sorted(set(t_pl)&set(q_pl))
    fallback = np.interp(t2,[-18,-12,-6,-1,2],[20,16,12,9,6])
    if len(common)<3:
        return fallback, "t2m_fallback"
    targets = np.arange(412.5,950,25.)
    # Interpolate only between two available pressure levels; avoid extrapolation
    # and avoid any interpolation from pressure samples below model terrain.
    tsum=np.zeros_like(t2); wsum=np.zeros_like(t2); neff=np.zeros_like(t2)
    omega_levels=sorted(set(w_pl)&set(common))
    has_omega=len(omega_levels)>=3
    def interp(levels, values,p, allow_surface=False):
        j=np.searchsorted(levels,p)
        if j==0 or j==len(levels):
            return np.full_like(t2,np.nan)
        a,b=levels[j-1:j+1]
        w=(np.log(p)-np.log(a))/(np.log(b)-np.log(a))
        return np.where((b<sp)&(p<sp),values[a]+w*(values[b]-values[a]),np.nan)
    for p in targets:
        t=interp(common,t_pl,p); q=interp(common,q_pl,p)
        valid=np.isfinite(t+q)
        rh=np.where(valid,100*vapor_pressure(q,p)/es_ice(t),0)
        sat=np.clip((rh-80)/15,0,1)
        dgz=np.where(valid,np.minimum(np.clip((t+19)/2,0,1),np.clip((-11-t)/2,0,1)),0)
        if has_omega:
            w=interp(omega_levels,w_pl,p)
            lift=np.where(np.isfinite(w),np.clip(-w/.15,0,1),0.)
        else:
            lift=np.ones_like(t2)
        neff += dgz*sat*lift*.5
        weight=sat*(.2+.8*lift)
        tsum+=np.where(valid,t*weight,0);wsum+=weight
    neff=np.clip(neff,0,5)
    if not has_omega: neff=np.clip(neff*.7,0,4)
    teff=np.divide(tsum,wsum,out=tw.copy(),where=wsum>.25)
    base=np.interp(teff,[-28,-22,-18,-8,-3,0,2],[8.5,9.5,10,10,8.5,7,5])
    cap=np.interp(tw,[-3,-1.5,-.5,0,.8,1.5,3],[25,18,13.5,10,7.5,5.5,4])
    comp=np.interp(tw,[-1.5,1.5],[1,.75])
    result=np.clip(np.minimum((base+1.4*neff+.32*neff**2)*comp,cap),4,25)
    return result, "dgz_tw_omega" if has_omega else "dgz_tw_no_omega"
