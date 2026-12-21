"""Regression tests for optional exterior-connected background segmentation."""
import unittest

import numpy as np

from utils.stamp_layer_separator import exterior_connected_mask


class ExteriorBackgroundTest(unittest.TestCase):
    def test_protect_isolated_printed_color_match(self):
        candidate = np.zeros((7, 7), dtype=bool)
        candidate[0, :] = True
        candidate[1:3, 3] = True
        candidate[4, 4] = True
        expected = candidate.copy()
        expected[4, 4] = False
        np.testing.assert_array_equal(exterior_connected_mask(candidate), expected)
        self.assertTrue(candidate[4, 4])  # non-destructive

    def test_each_edge_can_supply_seeds(self):
        candidate = np.zeros((5, 5), dtype=bool)
        candidate[0, 2] = candidate[4, 2] = True
        candidate[2, 0] = candidate[2, 4] = True
        np.testing.assert_array_equal(exterior_connected_mask(candidate), candidate)

    def test_diagonal_contact_does_not_connect_regions(self):
        candidate = np.eye(5, dtype=bool)
        expected = np.zeros_like(candidate)
        expected[0, 0] = expected[-1, -1] = True
        np.testing.assert_array_equal(exterior_connected_mask(candidate), expected)

    def test_no_edge_candidates(self):
        candidate = np.zeros((5, 5), dtype=bool)
        candidate[2, 2] = True
        self.assertFalse(exterior_connected_mask(candidate).any())

    def test_all_background(self):
        candidate = np.ones((5, 7), dtype=bool)
        np.testing.assert_array_equal(exterior_connected_mask(candidate), candidate)


if __name__ == "__main__":
    unittest.main()
