"""Tests for lossless region exports and authoritative Lab calculations."""
import importlib.util
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from PIL import Image

from utils.segmentation_analytics import (
    native_region_rgb, rgba16_masked, encoding_description, standard_color,
    source_region_rgb, write_segmented_tiff,
)
from utils.stamp_layer_separator import LayerResult, StampLayerSeparator


class AnalyticsTest(unittest.TestCase):
    def test_native_linear_encoding_and_alpha(self):
        src = np.array([[[16384, 32768, 49152], [1000, 2000, 3000]]], dtype=np.uint16)
        mask = np.array([[True, False]])
        before = src.copy()
        encoded = native_region_rgb(src, mask, "linear")
        self.assertGreater(encoded[0, 0], 127)
        np.testing.assert_allclose(native_region_rgb(src, mask, "srgb"),
                                   src[mask] * (255.0 / 65535))
        np.testing.assert_array_equal(src, before)
        with self.assertRaises(ValueError):
            native_region_rgb(src, mask, None)

    def test_native_image_values_override_preview_and_alpha(self):
        im = Image.new("RGB", (2, 1), "white")
        im._stampz_16bit_data = np.array([[[100, 200, 300], [400, 500, 600]]], dtype=np.uint16)
        im._stampz_16bit_encoding = "srgb"
        im._stampz_alpha_mask = np.array([[255, 0]], dtype=np.uint8)
        np.testing.assert_allclose(source_region_rgb(im, np.ones((1, 2), bool)),
                                   [[100*255/65535, 200*255/65535, 300*255/65535]])

    def test_aggregate_uses_source_rgb_and_standard_lab(self):
        image = Image.new("RGB", (2, 1), "white")
        samples = np.array([[40., 50., 60.], [80., 90., 100.]])
        sep = StampLayerSeparator(image, pixel_provider=lambda mask: samples)
        r = LayerResult()
        r.ink_mask = r.paper_mask = r.ink2_mask = np.ones((1, 2), bool)
        with patch("utils.scanner_calibration.apply_calibration_to_lab_from_rgb",
                   return_value=(45., 20., 10.)) as fn:
            sep._compute_aggregates(r)
        self.assertEqual(r.ink_aggregate_rgb, (60., 70., 80.))
        self.assertEqual(r.ink_aggregate_lab, (45., 20., 10.))
        self.assertEqual(r.ink2_aggregate_lab, (45., 20., 10.))
        self.assertEqual(r.paper_aggregate_lab, (45., 20., 10.))
        self.assertEqual(fn.call_count, 5)

    def test_no_legacy_round_trip(self):
        with patch("utils.scanner_calibration.apply_calibration_to_lab_from_rgb",
                   return_value=(60., 140., -12.)) as fn:
            rgb, lab = standard_color((90., 20., 15.))
        fn.assert_called_once_with((90., 20., 15.))
        self.assertEqual(rgb, (90., 20., 15.))
        self.assertEqual(lab, (60., 140., -12.))

    def test_rgba16_exact_source_values(self):
        src = np.array([[[10, 20, 30, 65535], [40, 50, 60, 0]]], dtype=np.uint16)
        rgba = rgba16_masked(src, np.ones((1, 2), dtype=bool))
        np.testing.assert_array_equal(rgba[0, 0], src[0, 0])
        np.testing.assert_array_equal(rgba[0, 1], [65535, 65535, 65535, 0])

    def test_encoding_separate_from_raw_provenance(self):
        self.assertIn("StampZ Linear RAW", encoding_description("linear", True))
        self.assertNotIn("linear raw", encoding_description("srgb", True).lower())
        self.assertIn("RAW-derived=Yes", encoding_description("srgb", True))
        self.assertIn("RAW-derived=No", encoding_description("srgb", False))
        with self.assertRaises(ValueError):
            encoding_description(None, True)


@unittest.skipUnless(importlib.util.find_spec("tifffile"), "tifffile unavailable")
class TiffTest(unittest.TestCase):
    def test_round_trip_metadata_and_pixels(self):
        import tifffile
        rgb = np.array([[[100, 200, 300], [400, 500, 600]]], dtype=np.uint16)
        mask = np.array([[True, False]])
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "source.tif"
            out = Path(tmp) / "out.tif"
            tifffile.imwrite(src, rgb, photometric="rgb", resolution=(1200, 1200),
                             resolutionunit="INCH")
            write_segmented_tiff(out, rgb, mask, "linear", True, src)
            with tifffile.TiffFile(out) as f:
                page = f.pages[0]
                self.assertIn("StampZ Linear RAW", page.description)
                self.assertEqual(page.tags[296].value, 2)
                self.assertEqual(page.tags[282].value[0] / page.tags[282].value[1], 1200)
                self.assertEqual(page.tags[338].value[0], 2)
                np.testing.assert_array_equal(page.asarray(), rgba16_masked(rgb, mask))


if __name__ == "__main__":
    unittest.main()
