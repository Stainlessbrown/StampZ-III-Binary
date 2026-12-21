"""Regression tests for the whole-stamp spatial mask."""
import unittest

import numpy as np
from PIL import Image

from utils.aligned_layer_mask import native_layer_from_aligned_mask
from utils.stamp_layer_separator import LayerResult, StampLayerSeparator


class WholeStampMaskTest(unittest.TestCase):
    def setUp(self):
        r = self.result = LayerResult()
        r.background_mask = np.array([[1, 0, 0], [0, 0, 1]], dtype=bool)
        r.cancellation_mask = np.array([[0, 0, 1], [0, 0, 0]], dtype=bool)
        r.ink_mask = np.array([[0, 1, 0], [0, 0, 0]], dtype=bool)
        r.ink2_mask = np.array([[0, 0, 0], [1, 0, 0]], dtype=bool)
        r.paper_mask = np.array([[0, 0, 0], [0, 1, 0]], dtype=bool)

    def test_whole_mask_includes_both_printed_regions_and_paper(self):
        r = self.result
        self.assertIsNone(LayerResult().stamp_mask)
        np.testing.assert_array_equal(
            r.stamp_mask, r.ink_mask | r.ink2_mask | r.paper_mask
        )
        self.assertEqual(r.stamp_mask.sum(), 3)

    def test_mask_does_not_depend_on_ink_paper_classification(self):
        r = self.result
        expected = r.stamp_mask.copy()
        r.ink_mask = r.ink2_mask = r.paper_mask = None
        np.testing.assert_array_equal(r.stamp_mask, expected)

    def test_preview_keeps_original_rgb(self):
        rgb = np.arange(18, dtype=np.uint8).reshape(2, 3, 3)
        sep = StampLayerSeparator(Image.fromarray(rgb))
        mask = self.result.stamp_mask
        view = np.asarray(sep.get_layer_image(self.result, "stamp"))
        np.testing.assert_array_equal(view[mask], rgb[mask])
        self.assertTrue((view[~mask] == 255).all())

    def test_native_transfer_keeps_original_rgb16(self):
        rgb = np.arange(18, dtype=np.uint16).reshape(2, 3, 3) * 3000 + 17
        mask = self.result.stamp_mask
        rgba = native_layer_from_aligned_mask(
            rgb, mask, np.eye(3), (0, 0, 3, 2)
        )
        np.testing.assert_array_equal(rgba[mask, :3], rgb[mask])
        np.testing.assert_array_equal(rgba[:, :, 3] == 65535, mask)


if __name__ == "__main__":
    unittest.main()
