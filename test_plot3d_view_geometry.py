import unittest
import numpy as np
from plot3d.view_geometry import aspect_limits
from plot3d.rotation_controls import RotationControls

class AspectTests(unittest.TestCase):
    def setUp(self):
        self.limits = ((0.1, 0.7), (0.2, 0.5), (0.3, 0.4))

    def test_cubic_preserves_centers_and_equalizes_spans(self):
        limits, aspect = aspect_limits(self.limits, "Cubic")
        np.testing.assert_allclose(np.mean(limits, axis=1), np.mean(self.limits, axis=1))
        np.testing.assert_allclose(np.diff(limits, axis=1), .6)
        self.assertEqual(aspect, (1, 1, 1))

    def test_proportional_preserves_limits_and_unit_lengths(self):
        limits, aspect = aspect_limits(self.limits, "Proportional")
        self.assertEqual(limits, self.limits)
        np.testing.assert_allclose(np.array(aspect) / np.diff(limits, axis=1).ravel(),
                                   np.repeat(1/.6, 3))

    def test_stretch_does_not_change_limits(self):
        limits, aspect = aspect_limits(self.limits, "Stretch to fit")
        self.assertEqual(limits, self.limits)
        self.assertEqual(aspect, (1, 1, 1))

    def test_bad_ranges(self):
        for bad in (0, -1, float("nan"), float("inf")):
            with self.assertRaises(ValueError):
                aspect_limits(((0, bad), (0, 1), (0, 1)), "Proportional")

    def test_cubic_equal_spans_unchanged(self):
        limits, _ = aspect_limits(((0, 1), (1, 2), (2, 3)), "Cubic")
        self.assertEqual(limits, ((0, 1), (1, 2), (2, 3)))

class RotationTests(unittest.TestCase):
    def test_round_trip_all_three_knobs(self):
        for axis in ("elevation", "azimuth", "roll"):
            forward = getattr(RotationControls, f"_plot_to_knob_{axis}")
            backward = getattr(RotationControls, f"_knob_to_plot_{axis}")
            for angle in range(-180, 180):
                self.assertEqual(backward(None, forward(None, angle)), angle)

if __name__ == "__main__":
    unittest.main()
