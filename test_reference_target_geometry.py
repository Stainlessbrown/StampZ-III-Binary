import copy
import hashlib
import tempfile
import unittest
from pathlib import Path

import numpy as np
from utils.reference_target_geometry import (
    TargetGeometryError, validate_definition, verify_master_file,
    registration_from_markers, sampling_regions,
)

def fixture():
    corners={str(i):[[x,y],[x+10,y],[x+10,y+10],[x,y+10]]
             for i,(x,y) in enumerate(((10,10),(180,10),(10,180),(180,180)),1)}
    return {"schema_version":1,"target_id":"TEST","revision":1,
            "master":{"size":[200,200],"sha256":hashlib.sha256(b"master").hexdigest()},
            "reference":{"size":[100,100]},
            "registration":{"dictionary":"DICT_4X4_50","marker_ids":[1,2,3,4],
                "master_corners":corners,"preset":{"method":"dark_pixel_density","resize":.35,
                    "cutoff":35,"smoothing":7,"fraction":.1,"closing":5},
                "review_limits":{"corner_rms_px":5,"holdout_rms_px":10,"scale_min":.98,
                    "scale_max":1.02,"abs_rotation_degrees":10}},
            "sampling":{"coordinate_origin":"bottom_left","markers":[
                {"id":"one","type":"circle","xy":[50,50],"diameter":20}]},
            "grid":{"rows":1,"columns":1},"stamps":[{"id":"R1C1","row":1,"column":1,
                "roi":[50,50,150,150],"roi_to_reference":[[1,0,0],[0,1,0]],
                "master_samples":{"one":{"pixels":315,"center_xy":[100,100]}}}]}

class TargetGeometryTests(unittest.TestCase):
    def test_definition(self):
        d=fixture()
        self.assertIs(validate_definition(d),d)
    def test_duplicate_marker(self):
        d=fixture(); d["registration"]["marker_ids"]=[1,2,3,3]
        with self.assertRaises(TargetGeometryError): validate_definition(d)
    def test_master_hash(self):
        with tempfile.TemporaryDirectory() as dir:
            p=Path(dir)/"master";p.write_bytes(b"master")
            self.assertTrue(verify_master_file(fixture(),p))
            p.write_bytes(b"changed")
            with self.assertRaises(TargetGeometryError): verify_master_file(fixture(),p)
    def test_registration_translation(self):
        d=fixture();found={int(k):np.array(v)+[4,5] for k,v in d["registration"]["master_corners"].items()}
        r=registration_from_markers(d,found,(210,210))
        self.assertEqual(r["status"],"CANDIDATE")
        np.testing.assert_allclose(r["scan_to_master"],[[1,0,-4],[0,1,-5],[0,0,1]],atol=1e-10)
        self.assertLess(r["corner_rms_px"],1e-10)
        sid,mid,rr,cc=next(sampling_regions(d,r))
        self.assertEqual((sid,mid),("R1C1","one"))
        self.assertAlmostEqual(float(rr.mean()),105,delta=.25)
        self.assertAlmostEqual(float(cc.mean()),104,delta=.25)
    def test_missing_marker(self):
        d=fixture();found={int(k):np.array(v) for k,v in d["registration"]["master_corners"].items() if k!="4"}
        with self.assertRaises(TargetGeometryError): registration_from_markers(d,found,(200,200))
    def test_review_blocks_sampling(self):
        d=fixture();found={int(k):np.array(v,dtype=float) for k,v in d["registration"]["master_corners"].items()}
        found[4]+=(-25,-15)
        r=registration_from_markers(d,found,(200,200))
        self.assertEqual(r["status"],"REVIEW")
        with self.assertRaises(TargetGeometryError): list(sampling_regions(d,r))

if __name__=="__main__": unittest.main()
