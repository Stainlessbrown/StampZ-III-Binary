"""Tests for conservative marker enhancement fallback."""
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import numpy as np

from utils import reference_target_acquisition as acq
from utils.reference_target_color import TargetColorError


class RegistrationFallbackTests(unittest.TestCase):
    def setUp(self):
        self.d = {"master":{"dpi":1200}, "registration":{"marker_ids":[1,2,3,4],
                  "review_limits":{"corner_rms_px":5}}}
        self.raw = np.arange(12*12*3,dtype=np.uint8).reshape(12,12,3)
        self.scanner = acq.ScannerAcquisition("RGB8 — conventional sRGB TIFF",600,True)
        self.cv2 = Mock()
        self.cv2.cvtColor.side_effect = lambda raw, _: raw[:,:,0].copy()
        self.cv2.resize.side_effect = lambda img,*args,**kwargs: img.copy()
        self.cv2.createCLAHE.return_value.apply.side_effect = lambda img: img.copy()
        self.cv2.blur.side_effect = lambda img,*args:img.copy()
        self.cv2.morphologyEx.side_effect = lambda img,*args:img.copy()
        self.detector = self.cv2.aruco.ArucoDetector.return_value
        self.corners = [np.array([[[1,1],[4,1],[4,4],[1,4]]], dtype=np.float32)]*4
        self.ids = np.array([[1],[2],[3],[4]])
        self.valid = {"status":"CANDIDATE","flags":[],"corner_rms_px":1.0,
                      "holdout_rms_px":{"1":2.0},"scan_to_master":np.eye(3).tolist()}

    def test_density_fallback_does_not_change_native_pixels(self):
        self.detector.detectMarkers.side_effect = (
            [((),None,())]*6 + [(self.corners,self.ids,())] + [((),None,())]*26)
        original = self.raw.copy()
        with patch.dict(sys.modules,{"cv2":self.cv2}), \
             patch.object(acq,"registration_from_markers",return_value=dict(self.valid)) as reg:
            result = acq.register_scanner(self.d,"scan.tif",self.scanner,self.raw)
        np.testing.assert_array_equal(original,self.raw)
        self.assertTrue(result["detection_method"].startswith("density cutoff"))
        self.assertEqual(result["preview_attempt_count"],33)
        self.assertEqual(reg.call_args.kwargs["expected_scale"],2.0)

    def test_four_markers_but_review_remains_error(self):
        self.detector.detectMarkers.side_effect = (
            [((),None,())]*6 + [(self.corners,self.ids,())] + [((),None,())]*26)
        review=dict(self.valid,status="REVIEW",flags=["corner RMS"],corner_rms_px=8.0)
        with patch.dict(sys.modules,{"cv2":self.cv2}), \
             patch.object(acq,"registration_from_markers",return_value=review):
            with self.assertRaisesRegex(TargetColorError,"four markers detected.*corner RMS 8.000"):
                acq.register_scanner(self.d,"scan.tif",self.scanner,self.raw)

    def test_partial_markers_are_reported_and_never_fitted(self):
        self.detector.detectMarkers.return_value=(self.corners[:2],self.ids[:2],())
        with patch.dict(sys.modules,{"cv2":self.cv2}), \
             patch.object(acq,"registration_from_markers") as reg:
            with self.assertRaisesRegex(TargetColorError,r"best expected marker IDs: \[1, 2\]"):
                acq.register_scanner(self.d,"scan.tif",self.scanner,self.raw)
            reg.assert_not_called()

    def test_original_linear_candidate_preserved(self):
        configuration=acq.ScannerAcquisition(acq.LINEAR_MODE,1200,True)
        with patch.object(acq,"register_scan",return_value=dict(self.valid)) as original:
            result=acq.register_scanner(self.d,"scan.tif",configuration,self.raw)
        original.assert_called_once_with(self.d,"scan.tif")
        self.assertEqual(result["detection_method"],"original density preset")
        self.assertEqual(result["corner_rms_px"],1.0)

if __name__=="__main__":
    unittest.main()
