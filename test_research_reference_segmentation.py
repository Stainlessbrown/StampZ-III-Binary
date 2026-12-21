"""Research cancellation-mask regression tests."""
import importlib.util
import unittest

import numpy as np

from utils.reference_segmentation import (
    cancellation_distance_masks,
    reference_cancellation_masks,
)


class CancellationDistanceTest(unittest.TestCase):
    def test_cutoff_and_margin(self):
        selected, withheld = cancellation_distance_masks(
            [0., 6., 6., 6., 15.], [20., 9., 8., 2., 30.], 12., 3.
        )
        np.testing.assert_array_equal(selected, [True, True, False, False, False])
        np.testing.assert_array_equal(withheld, [False, False, True, True, False])

    def test_tie_is_protected_even_at_zero_margin(self):
        selected, withheld = cancellation_distance_masks([4.], [4.], 12., 0.)
        self.assertFalse(selected[0])
        self.assertTrue(withheld[0])

    def test_increasing_margin_protects_more(self):
        lo, _ = cancellation_distance_masks([2., 3., 4.], [4., 8., 12.], 12., 1.)
        hi, _ = cancellation_distance_masks([2., 3., 4.], [4., 8., 12.], 12., 5.)
        self.assertTrue((~hi | lo).all())
        self.assertLess(hi.sum(), lo.sum())

    def test_invalid_threshold_rejected(self):
        for value in (-1, np.nan, np.inf):
            with self.assertRaises(ValueError):
                cancellation_distance_masks([1.], [2.], value, 3.)
            with self.assertRaises(ValueError):
                cancellation_distance_masks([1.], [2.], 12., value)


@unittest.skipUnless(importlib.util.find_spec("skimage"), "scikit-image unavailable")
class ReferenceColorTest(unittest.TestCase):
    def test_protect_multiple_colors_and_exclude_background(self):
        rgb = np.array([[[15, 15, 15], [15, 15, 15], [25, 45, 30],
                         [35, 20, 45], [235, 220, 190]]], dtype=np.uint8)
        eligible = np.array([[True, False, True, True, True]])
        before = rgb.copy()
        selected, withheld = reference_cancellation_masks(
            rgb, eligible, [15, 15, 15],
            [[25, 45, 30], [35, 20, 45], [235, 220, 190]],
            max_distance=60, margin=3
        )
        np.testing.assert_array_equal(selected, [[True, False, False, False, False]])
        self.assertTrue(withheld[0, 2])
        self.assertTrue(withheld[0, 3])
        self.assertFalse(withheld[0, 1])
        np.testing.assert_array_equal(rgb, before)

    def test_identical_ink_and_cancel_are_not_removed(self):
        rgb = np.array([[[20, 25, 30]]], dtype=np.uint8)
        mask = np.ones((1, 1), dtype=bool)
        selected, withheld = reference_cancellation_masks(
            rgb, mask, [20, 25, 30], [[20, 25, 30]], 12, 0
        )
        self.assertFalse(selected[0, 0])
        self.assertTrue(withheld[0, 0])


if __name__ == "__main__":
    unittest.main()
