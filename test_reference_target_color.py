import copy
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

from utils import reference_target_color as color
from utils.image_processor import _apply_srgb_gamma_16bit


class Calibration:
    is_valid = True
    reference_set = "scanner"
    correction_variant = "standard"
    profile_name = "Test"
    calibration_matrix = np.eye(3)
    patch_results = [SimpleNamespace(scanned_lab=(1.,2.,3.), reference_lab=(4.,5.,6.)) for _ in range(20)]

    def apply_to_lab(self, rgb):
        return np.asarray(rgb) + 1.


class ReferenceTargetColorTests(unittest.TestCase):
    def test_native_16bit_guard(self):
        raw = np.zeros((3, 4, 3), dtype=np.uint16)
        src = SimpleNamespace(size=(4, 3), _stampz_16bit_data=raw, _stampz_16bit_encoding="linear")
        self.assertIs(color.validate_native_source(src, {}, (4, 3)), raw)
        for bad in (raw.astype(np.uint8), raw[:, :, :2]):
            src._stampz_16bit_data = bad
            with self.assertRaises(color.TargetColorError):
                color.validate_native_source(src, {}, (4, 3))

    def test_uncertain_encoding_rejected(self):
        src = SimpleNamespace(size=(4, 3), _stampz_16bit_data=np.zeros((3,4,3), dtype=np.uint16),
                              _stampz_16bit_encoding="linear")
        with self.assertRaises(color.TargetColorError):
            color.validate_native_source(src, {"raw_detection_uncertain": True}, (4,3))
        src._stampz_16bit_encoding = "srgb"
        with self.assertRaises(color.TargetColorError):
            color.validate_native_source(src, {}, (4,3))

    def test_profile_guard(self):
        c = Calibration()
        color.validate_standard_calibration(c)
        for name, value in (("reference_set","camera"), ("correction_variant","predictive"),
                            ("is_valid",False), ("patch_results",[])):
            bad = Calibration()
            setattr(bad,name,value)
            with self.assertRaises(color.TargetColorError):
                color.validate_standard_calibration(bad)

    def test_gamma_then_average_same_rgb_for_both_modes(self):
        raw = np.array([[0,1000,3000],[65535,30000,12000]], dtype=np.uint16)
        original = raw.copy()
        expected = _apply_srgb_gamma_16bit(raw).astype(float).mean(axis=0) * (255./65535.)
        with patch.object(color, "_off_lab", side_effect=lambda rgb: np.asarray(rgb)) as off:
            c = Calibration()
            row = color.measure_native_pixels(raw, c)
            np.testing.assert_allclose([row[x] for x in color.RGB], expected, atol=1e-12)
            np.testing.assert_allclose([row[x] for x in color.OFF], expected, atol=1e-12)
            np.testing.assert_allclose([row[x] for x in color.ON], expected+1, atol=1e-12)
            np.testing.assert_allclose(off.call_args.args[0], expected, atol=1e-12)
        np.testing.assert_array_equal(raw, original)

    def test_empty_or_8bit_sample_rejected(self):
        for arr in (np.empty((0,3),np.uint16), np.zeros((1,3),np.uint8)):
            with self.assertRaises(color.TargetColorError):
                color.measure_native_pixels(arr, Calibration())

    def test_average_is_equal_marker_not_pixel_weighted(self):
        a = {k: 10. for k in color.COLOR_FIELDS}
        b = {k: 30. for k in color.COLOR_FIELDS}
        a["Pixels"], b["Pixels"] = 10, 50
        avg = color.equal_marker_average([a,b])
        self.assertEqual(avg["Pixels"], 60)
        for k in color.COLOR_FIELDS:
            self.assertEqual(avg[k], 20.)

    def _row(self, scan, value):
        return {"Scan":scan, "Image":str(scan), "Source SHA256":str(scan),
                "Stamp":"R1C1", "Marker":"TL", "Profile SHA256":"profile",
                "Pixels":10, **{k:float(value) for k in color.COLOR_FIELDS}}

    def test_repeatability_and_no_mutation(self):
        rows = [self._row(0,10), self._row(1,11)]
        original = copy.deepcopy(rows)
        with patch.object(color,"_delta_e",side_effect=lambda a,b: float(np.linalg.norm(np.array(a)-b))):
            out, summary = color.compare_to_master(rows,"Marker")
        self.assertEqual(rows,original)
        self.assertEqual(out[0][color.DE[0]],0)
        self.assertAlmostEqual(out[1][color.DE[0]],np.sqrt(3))
        self.assertEqual(summary[0]["Count within threshold"],0)
        self.assertEqual(len(summary),2)

    def test_incomplete_repeat_rejected(self):
        rows = [self._row(0,10), self._row(1,11)]
        other = self._row(0,10); other["Marker"]="LR"
        with patch.object(color,"_delta_e",return_value=0):
            with self.assertRaises(color.TargetColorError):
                color.compare_to_master(rows+[other],"Marker")

    def test_regression_checks_identity_count_profile_and_values(self):
        rows = [self._row(0,10), self._row(1,11)]
        for r in rows:
            r.update({k:0.1 for k in color.DE})
        self.assertEqual(color.regression_compare(rows,list(reversed(rows)))["records"],2)
        for field,value in (("Pixels",11), ("Profile SHA256","different"), ("L*_ON",11.2),
                            ("Source SHA256","different")):
            prior = copy.deepcopy(rows)
            prior[0][field] = value
            with self.assertRaises(color.TargetColorError):
                color.regression_compare(rows,prior)


if __name__ == "__main__":
    unittest.main()
