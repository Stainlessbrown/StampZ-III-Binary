import importlib.util
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import numpy as np

from utils import reference_target_acquisition as a
from utils import reference_target_geometry as geometry
from utils import reference_target_validation as v
from utils.reference_target_color import TargetColorError
from test_reference_target_geometry import fixture
from test_reference_target_color import Calibration

RGB8="RGB8 — conventional sRGB TIFF"
RGB16="RGB16 — conventional sRGB TIFF"


class ScannerAcquisitionTests(unittest.TestCase):
    def test_declaration_and_confirmation(self):
        self.assertEqual(a.ScannerAcquisition(RGB8,1200,True).bit_depth,8)
        for mode,dpi,confirmed in [(RGB8,1200,False),(RGB8,300,True),("unknown",1200,True)]:
            with self.assertRaises(TargetColorError):
                a.ScannerAcquisition(mode,dpi,confirmed)

    def test_encoding_evidence(self):
        acq=a.ScannerAcquisition(RGB8,1200,True)
        self.assertIn("declared",a.verify_encoding(acq))
        self.assertIn("evidence",a.verify_encoding(acq,icc_description="sRGB IEC61966-2.1",exif_color_space=65535))
        for kwargs in ({"icc_description":"Adobe RGB (1998)"},{"confirmed_linear":True},
                       {"uncertain":True},{"exif_color_space":65535},{"camera_derived":True}):
            with self.assertRaises(TargetColorError):
                a.verify_encoding(acq,**kwargs)
        linear=a.ScannerAcquisition(a.LINEAR_MODE,1200,True)
        with self.assertRaises(TargetColorError):a.verify_encoding(linear)
        self.assertIn("confirmed",a.verify_encoding(linear,confirmed_linear=True))
        with self.assertRaises(TargetColorError):
            a.verify_encoding(linear,confirmed_linear=True,icc_description="sRGB")

    def test_encoded_RGB8_RGB16_no_gamma_no_fake_linear_values(self):
        rgb8=np.array([[0,128,255],[64,80,200]],np.uint8)
        rgb16=rgb8.astype(np.uint16)*257
        with patch.object(a,"_off_lab",side_effect=lambda rgb:rgb):
            low=a.measure_encoded_pixels(rgb8,Calibration())
            high=a.measure_encoded_pixels(rgb16,Calibration())
        for field in a.RGB+a.OFF+a.ON:
            self.assertAlmostEqual(low[field],high[field],places=12)
        self.assertEqual(low["R"],32)
        self.assertEqual(low["G"],104)
        self.assertTrue(all(k not in low and k not in high for k in a.RAW))
        self.assertEqual(high["R_encoded16"],32*257)

    def test_resolution_geometry_and_wrong_resolution(self):
        d=fixture()
        corners={int(k):np.array(pts)/2 for k,pts in d["registration"]["master_corners"].items()}
        r=geometry.registration_from_markers(d,corners,(100,100),expected_scale=2)
        self.assertEqual(r["status"],"CANDIDATE")
        self.assertEqual(geometry.registration_from_markers(d,corners,(100,100))["status"],"REVIEW")
        np.testing.assert_allclose(r["scale"],2,atol=1e-12)
        region=list(geometry.sampling_regions(d,r))
        self.assertEqual(len(region),1)
        self.assertLess(len(region[0][2]),315)

    def test_generic_scanner_profile_has_no_model_whitelist(self):
        from utils.reference_target_catalog import resolve_reference,CATALOG
        target,baseline,_=resolve_reference(next(iter(CATALOG)))
        acq=a.ScannerAcquisition(RGB8,1200,True)
        calibration=SimpleNamespace(profile_name="Arbitrary scanner",scanner_info="New scanner",reference_set="scanner",correction_variant="standard")
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/"scan.tif";path.write_bytes(b"sample")
            digest=v.sha256_file(path)
            with patch.object(v,"verify_master_geometry",return_value=40), \
                 patch.object(v,"load_standard_profile",return_value=(calibration,"b"*64)), \
                 patch.object(a,"analyze_scanner",return_value=([{}]*40,[{}]*20,{"sha256":digest})) as analyze, \
                 patch.object(v,"compare_scan",return_value=([],[])):
                result=v.run_validation(target,baseline,[path],"profile",acquisition=acq)
            self.assertEqual(analyze.call_count,1)
            self.assertEqual(result[3]["acquisition_bit_depth"],8)
            self.assertTrue(result[3]["calibration_settings_match_confirmed"])

    @unittest.skipUnless(importlib.util.find_spec("tifffile"),"tifffile needed for actual TIFF integration")
    def test_real_RGB8_TIFF_and_wrong_depth(self):
        import tifffile
        raw=np.arange(12*12*3,dtype=np.uint8).reshape(12,12,3)
        with tempfile.TemporaryDirectory() as directory:
            p=Path(directory)/"scan.tif"
            tifffile.imwrite(p,raw,photometric="rgb",resolution=(1200,1200),resolutionunit="INCH")
            acq=a.ScannerAcquisition(RGB8,1200,True)
            decoded,info=a.read_scanner_native(p,acq)
            np.testing.assert_array_equal(decoded,raw)
            self.assertEqual(info["bit_depth"],8)
            self.assertIn("declared",info["encoding_evidence"])
            with self.assertRaises(TargetColorError):
                a.read_scanner_native(p,a.ScannerAcquisition(RGB16,1200,True))

    @unittest.skipUnless(importlib.util.find_spec("cv2"),"OpenCV needed for actual marker detection")
    def test_actual_aruco_detection_at_half_resolution(self):
        import cv2
        d=fixture()
        d["master"].update(size=[1000,1000],dpi=1200)
        starts=((80,80),(800,80),(80,800),(800,800))
        d["registration"]["master_corners"]={str(i):[[x,y],[x+118,y],[x+118,y+118],[x,y+118]]
                    for i,(x,y) in enumerate(starts,1)}
        image=np.full((500,500,3),230,np.uint8)
        dictionary=cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_4X4_50)
        for i,(x,y) in enumerate(starts,1):
            marker=cv2.aruco.generateImageMarker(dictionary,i,60)
            image[y//2:y//2+60,x//2:x//2+60]=marker[:,:,None]
        result=a.register_scanner(d,"unused",a.ScannerAcquisition(RGB8,600,True),image)
        self.assertEqual(result["status"],"CANDIDATE")
        self.assertAlmostEqual(result["scale"],2,delta=.04)


if __name__=="__main__":
    unittest.main()
