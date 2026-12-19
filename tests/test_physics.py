import datetime as dt
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import numpy as np
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
from winter_physics import (wet_bulb, es_water, layer_parts, ice_score, profile_diagnostics,
                             bourgouin_probabilities,classify,snow_fraction,slr,melt_efficiency,dominant,G)
import fetch_aifs_pipeline_2 as pipeline
from validate_data import validate_cycle

def arr(v):return np.array([[float(v)]])
def q_from_rh(t,p,rh=100):
    from winter_physics import es_ice
    e=es_ice(t)*rh/100
    return .62198*e/(p-(1-.62198)*e)

class PhysicsTests(unittest.TestCase):
    def test_saturated_wetbulb_exact(self):
        t=arr(-2)
        self.assertAlmostEqual(wet_bulb(t,es_water(t),arr(700)).item(),-2)
    def test_pressure_dependence(self):
        t,e=arr(3),arr(4)
        self.assertLess(wet_bulb(t,e,arr(700)).item(),wet_bulb(t,e,arr(1000)).item())
    def test_intersection_energy(self):
        pos,neg=layer_parts(arr(-2),arr(2),arr(1000))
        self.assertAlmostEqual(pos.item(),500*G/273.15)
        self.assertAlmostEqual(pos.item(),neg.item())
    def test_ice_probability(self):
        p=ice_score(np.array([-20.,-15.,-12.,-10.,-8.,-7.,0.]))
        self.assertEqual(p[0],100);self.assertEqual(p[-1],0)
        self.assertTrue(np.all(np.diff(p)<=0))
    def test_dry_gap_blocks_upper_ice(self):
        ps=[925,850,700,600,500,400]
        z=dict(zip(ps,map(arr,[700,1500,3000,4200,5500,7200])))
        t=dict(zip(ps,map(arr,[-2,-4,-7,-13,-20,-27])))
        q={p:q_from_rh(t[p],p,10 if p>=700 else 100) for p in ps}
        d=profile_diagnostics(arr(-2),arr(-2),arr(0),arr(1000),t,z,q)
        self.assertEqual(d[3].item(),0)
    def test_terrain_mask_and_no_drybulb_cutoff(self):
        ps=[1000,925,850,700,600,500]
        t=dict(zip(ps,map(arr,[20,20,-4,-12,-17,-25])))
        z=dict(zip(ps,map(arr,[100,650,1500,3000,4200,5500])))
        q={p:q_from_rh(t[p],p,100) for p in ps}
        d=profile_diagnostics(arr(2),arr(-5),arr(1200),arr(880),t,z,q)
        self.assertEqual(d[0].item(),0)  # all warm pressure levels below ground
        self.assertGreater(d[3].item(),80)
        probs=bourgouin_probabilities(*d[:4],d[4])
        code,mix=classify(probs,arr(3))
        self.assertEqual(code.item(),2)
    def test_rain_snow_mixed_and_freezing_rain(self):
        # Positive occurrence scores can overlap; neither is a fraction.
        for me,re,eme,ice,tw,expected in [(0,0,0,100,-2,2),(100,0,0,100,3,1),
                                          (100,0,0,100,-1,4),(40,400,40,100,-4,3)]:
            probs=bourgouin_probabilities(*map(arr,(me,re,eme,ice,tw)))
            code,mix=classify(probs,arr(5))
            self.assertEqual(code.item(),expected)
        probs=bourgouin_probabilities(*map(arr,(10,0,0,100,1)))
        _,m=classify(probs,arr(5))
        self.assertEqual(m.item(),1)
        _,m=classify(probs,arr(.1));self.assertEqual(m.item(),0)
    def test_endpoint_and_native_fraction_mix(self):
        rain=np.array([[[100.]],[[0.]],[[0.]],[[0.]]])
        snow=np.array([[[0.]],[[100.]],[[0.]],[[0.]]])
        self.assertEqual(classify(rain,arr(5),snow)[1].item(),1)
        self.assertEqual(classify(rain,arr(5),rain,arr(2))[1].item(),1)
        self.assertEqual(snow_fraction(rain).item(),0)
        fzra=np.array([[[0.]],[[0.]],[[0.]],[[100.]]])
        self.assertEqual(snow_fraction(fzra).item(),0)
    def test_slr_finite_bounded_and_terrain(self):
        t={p:arr(-15) for p in (400,500,600,700,850,925,1000)}
        q={p:q_from_rh(t[p],p) for p in t}
        r,_=slr(arr(-5),arr(-5),arr(800),t,q,{})
        self.assertTrue(4<=r.item()<=25)

class ReviewRegressionTests(unittest.TestCase):
    """Regressions for the schema-8 review fixes."""
    def profile(self,temps,heights,rh=100,ps=(1000,925,850,700,600,500)):
        t=dict(zip(ps,map(arr,temps)));z=dict(zip(ps,map(arr,heights)))
        q={p:q_from_rh(t[p],p,rh) for p in ps}
        return t,z,q
    def test_wbz_is_highest_crossing_for_warm_nose(self):
        # Cold surface, warm nose near 850 hPa: WBZ is the TOP of the warm nose.
        t,z,q=self.profile([-3,-1,4,-6,-14,-24],[100,750,1500,3000,4200,5600])
        d=profile_diagnostics(arr(-4),arr(-4),arr(0),arr(1010),t,z,q)
        self.assertGreater(d[6].item(),1500);self.assertLess(d[6].item(),3000)
    def test_wbz_zero_when_whole_column_freezing_and_simple_warm_case(self):
        t,z,q=self.profile([-3,-6,-9,-15,-22,-30],[100,750,1500,3000,4200,5600])
        self.assertEqual(profile_diagnostics(arr(-2),arr(-3),arr(0),arr(1010),t,z,q)[6].item(),0)
        t,z,q=self.profile([8,4,0.5,-8,-15,-25],[100,750,1500,3000,4200,5600])
        h=profile_diagnostics(arr(9),arr(8),arr(0),arr(1010),t,z,q)[6].item()
        self.assertGreater(h,1400);self.assertLess(h,2400)
    def test_saturated_tie_breaks_by_unclipped_score(self):
        # Large RE: both PL and FZRA clip to 100; the stronger raw score wins.
        for re,expected in [(100,4),(150,3)]:
            probs,raw=bourgouin_probabilities(*map(arr,(20,re,20,100,-3)),return_raw=True)
            self.assertEqual(probs[2].item(),100);self.assertEqual(probs[3].item(),100)
            self.assertEqual(classify(probs,arr(5),raw=raw)[0].item(),expected)
    def test_native_snow_share_suppresses_false_freezing_drizzle(self):
        # No ice in cloud, all-subfreezing column: Birk gives FZDZ (100%).
        args=map(arr,(0,0,0,0,-4))
        probs,raw=bourgouin_probabilities(*args,return_raw=True)
        self.assertEqual(classify(probs,arr(3),raw=raw)[0].item(),4)
        # AIFS says the interval was 100% snow: treated as ice-initiated -> snow.
        probs,raw=bourgouin_probabilities(*map(arr,(0,0,0,0,-4)),liquid_share=arr(0),return_raw=True)
        self.assertEqual(probs[3].item(),0);self.assertEqual(probs[1].item(),100)
        self.assertEqual(classify(probs,arr(3),raw=raw)[0].item(),2)
        # Mostly snow (95%): still snow, not a near-zero-score freezing-rain pick.
        probs,raw=bourgouin_probabilities(*map(arr,(0,0,0,0,-4)),liquid_share=arr(.05),return_raw=True)
        self.assertEqual(classify(probs,arr(3),raw=raw)[0].item(),2)
        # AIFS says liquid: genuine freezing drizzle kept.
        probs,_=bourgouin_probabilities(*map(arr,(0,0,0,0,-4)),liquid_share=arr(1),return_raw=True)
        self.assertEqual(probs[3].item(),100)
    def test_sf_mix_band_only_where_profile_ambiguous(self):
        snow=np.array([[[0.]],[[100.]],[[0.]],[[0.]]])
        self.assertEqual(classify(snow,arr(5),sf_mm=arr(2.5),profile_ambiguous=np.array([[False]]))[1].item(),0)
        self.assertEqual(classify(snow,arr(5),sf_mm=arr(2.5),profile_ambiguous=np.array([[True]]))[1].item(),1)
    def test_melt_efficiency(self):
        self.assertEqual(melt_efficiency(np.array(0.)).item(),1)
        self.assertAlmostEqual(melt_efficiency(np.array(2.25)).item(),.5)
        self.assertEqual(melt_efficiency(np.array(5.)).item(),0)
    def test_interval_products_units_and_mass_consistency(self):
        prev=dict(me=arr(0),re=arr(0),eme=arr(0),ice=arr(100),t2m=arr(-5),tw=arr(-6),peak=arr(-4),
                  wbz=arr(0),thickness=arr(528),slr=arr(15),method="dgz_tw_omega",msl=arr(1004))
        d=dict(prev,t2m=arr(-1),tw=arr(-2),slr=arr(11))
        probs,_=pipeline.endpoint_probs(prev)
        a,method,_=pipeline.interval_products(prev,d,probs,arr(10),arr(10))
        self.assertEqual(method,"aifs_sf_dgz_tw_omega")
        self.assertAlmostEqual(a["precip_6h_in"].item(),10/25.4,5)
        self.assertAlmostEqual(a["swe_6h_in"].item(),10/25.4,5)
        self.assertAlmostEqual(a["snow_6h_in"].item(),13*10/25.4,3)   # mean SLR 13:1
        self.assertEqual(a["slr"].item(),13.0)
        self.assertAlmostEqual(a["t2m_f"].item(),30.2,4);self.assertAlmostEqual(a["tw2m_f"].item(),28.4,4)
        self.assertEqual(a["thickness_dam"].item(),528);self.assertEqual(a["msl_mb"].item(),1004)
        self.assertEqual(a["ptype"].item(),2)
        for k,v in a.items(): self.assertIn(k,pipeline.FIELDS)
        # Warm ground: snow aloft but no accumulation at Tw >= 3 C.
        warm=dict(d,tw=arr(3.5));warmprev=dict(prev,tw=arr(3.5))
        a,_,_=pipeline.interval_products(warmprev,warm,probs,arr(10),arr(4))
        self.assertEqual(a["snow_6h_in"].item(),0)


class IngestionTests(unittest.TestCase):
    def test_accumulation_cumulative_interval_and_metadata(self):
        acc=pipeline.Accumulation("tp")
        def field(v,start,end,typ="accum"):
            return arr(v),{"units":"kg m**-2","start_step":start,"end_step":end,"step_type":typ}
        self.assertEqual(acc.increment(field(2,0,6),6).item(),2)
        self.assertEqual(acc.increment(field(5,0,12),12).item(),3)
        self.assertEqual(acc.increment(field(4,12,18),18).item(),4)
        self.assertEqual(acc.increment(field(10,0,24),24).item(),1)
        with self.assertRaises(ValueError):acc.increment(field(1,0,30),30)
        with self.assertRaises(ValueError):pipeline.Accumulation("tp").increment(field(1,0,6,"instant"),6)
        with self.assertRaises(ValueError):pipeline.Accumulation("sf").increment(field(3,0,12),12)
        with self.assertRaises(ValueError):pipeline.convert((arr(1),{"units":"bad"}),"precip")
        with self.assertRaises(ValueError):pipeline.convert((arr(np.nan),{"units":"mm"}),"precip")
    def test_range_coalescing(self):
        r=[({"key":"b"},{"_offset":12,"_length":4}),({"key":"a"},{"_offset":0,"_length":10}),({"key":"c"},{"_offset":100,"_length":5})]
        groups=pipeline.coalesce_records(r,max_gap=2,max_range=100)
        self.assertEqual([(o,n) for o,n,_ in groups],[(0,16),(100,5)])
        self.assertEqual([s["key"] for s,_ in groups[0][2]],["a","b"])
    def test_required_missing_mirror_failover(self):
        class Fake:
            def get(self,url,allow_404=False):return None
        with self.assertRaises(RuntimeError) as cm:pipeline.read_step(Fake(),dt.datetime(2026,12,18,12,tzinfo=dt.timezone.utc),6,"ecmwf")
        self.assertIn("all mirrors",str(cm.exception))
    def test_incomplete_or_older_schema_not_reusable(self):
        self.assertFalse(pipeline.valid_cached_cycle({"schema_version":5},Path(".")))
        self.assertFalse(pipeline.valid_cached_cycle({"schema_version":7},Path(".")))
    def test_fixture_integrity(self):
        for root in (Path(__file__).parent/"fixtures", Path(__file__).parent/"fixtures/legacy"):
            m=json.loads((root/"data/manifest.json").read_text())
            for c in m["cycles"]:
                self.assertGreater(validate_cycle(c,root,expected_steps=c["steps"]),0)
    def test_missing_frame_or_invalid_header_fails(self):
        root=Path(__file__).parent/"fixtures"
        c=json.loads((root/"data/manifest.json").read_text())["cycles"][0]
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(FileNotFoundError):validate_cycle(c,Path(tmp),expected_steps=c["steps"])

if __name__=="__main__":unittest.main()
