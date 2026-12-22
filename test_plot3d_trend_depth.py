import unittest
import numpy as np
from matplotlib.figure import Figure
from matplotlib.backends.backend_agg import FigureCanvasAgg
from plot3d.marker_scale import register_data_marker, apply_marker_scale
from plot3d.trend_depth import apply_trend_depth
from plot3d.pair_geometry import visible_linear_trend_axis, pair_camera


class TrendDepthTest(unittest.TestCase):
    def setUp(self):
        self.fig = Figure()
        FigureCanvasAgg(self.fig)
        self.ax = self.fig.add_subplot(projection="3d")
        self.ax.set(xlim=(-1, 1), ylim=(-1, 1), zlim=(-1, 1))
        self.ax.set_box_aspect((1, 1, 1))
        self.trend, = self.ax.plot3D([-1, 1], [0, 0], [0, 0], label="Linear Trendline")
        self.near = register_data_marker(self.ax.scatter(0, .5, 0, c="red"),
                                         15, depth_position=(0, .5, 0))
        self.far = register_data_marker(self.ax.plot([0], [-.5], [0], marker="x",
                                        linestyle="none", color="blue")[0],
                                        25, depth_position=(0, -.5, 0))
        self.on = register_data_marker(self.ax.scatter(.25, 0, 0, c="green"),
                                       15, depth_position=(.25, 0, 0))
        self.overlay = self.ax.scatter(0, .7, 0, c="black", alpha=.8)
        self.ax.view_init(elev=0, azim=90)
        self.fig.canvas.draw()

    def test_modes_and_restore(self):
        apply_trend_depth(self.ax, "Fade near side", .5)
        self.assertEqual(self.near.get_alpha(), .5)
        self.assertIsNone(self.far.get_alpha())
        self.assertIsNone(self.on.get_alpha())
        apply_trend_depth(self.ax, "Fade far side", .3)
        self.assertIsNone(self.near.get_alpha())
        self.assertEqual(self.far.get_alpha(), .3)
        apply_trend_depth(self.ax, "Off", .5)
        self.assertIsNone(self.near.get_alpha())
        self.assertIsNone(self.far.get_alpha())
        self.assertEqual(self.overlay.get_alpha(), .8)

    def test_camera_reverses_near_and_far(self):
        apply_trend_depth(self.ax, "Fade near side", .4)
        self.assertEqual(self.near.get_alpha(), .4)
        self.ax.view_init(elev=0, azim=-90)
        apply_trend_depth(self.ax, "Fade near side", .4)
        self.assertIsNone(self.near.get_alpha())
        self.assertEqual(self.far.get_alpha(), .4)

    def test_end_on_suspends_and_missing_line_restores(self):
        apply_trend_depth(self.ax, "Fade near side", .5)
        self.ax.view_init(elev=0, azim=0)
        self.assertIn("End-on", apply_trend_depth(self.ax, "Fade near side", .5))
        self.assertIsNone(self.near.get_alpha())
        self.ax.view_init(elev=0, azim=90)
        apply_trend_depth(self.ax, "Fade near side", .5)
        self.trend.set_visible(False)
        self.assertIn("Linear Equation", apply_trend_depth(self.ax, "Fade near side", .5))
        self.assertIsNone(self.near.get_alpha())

    def test_oblique_orbit_and_scale_preserve_geometry_and_color(self):
        a, b = visible_linear_trend_axis(self.ax)
        limits = self.ax.get_xlim(), self.ax.get_ylim(), self.ax.get_zlim()
        pose = pair_camera(a, b, limits, self.ax.get_box_aspect(), "orbit", 270, 45)
        self.ax.view_init(elev=pose[0], azim=pose[1], roll=pose[2])
        projection = self.ax.get_proj().copy()
        rgb = self.near.get_facecolors()[0, :3].copy()
        apply_trend_depth(self.ax, "Fade near side", .4)
        apply_marker_scale(self.ax, 200)
        self.fig.canvas.draw()
        np.testing.assert_allclose(self.ax.get_proj(), projection)
        np.testing.assert_allclose(self.near.get_facecolors()[0, :3], rgb)
        self.assertEqual(self.near.get_sizes()[0], 60)
        self.assertEqual(self.near.get_alpha(), .4)
        self.assertIsNone(self.far.get_alpha())

    def test_restore_original_nondefault_alpha(self):
        marker = register_data_marker(self.ax.scatter(0, .6, 0, alpha=.8),
                                      15, depth_position=(0, .6, 0))
        apply_trend_depth(self.ax, "Fade near side", .5)
        self.assertAlmostEqual(marker.get_alpha(), .4)
        apply_trend_depth(self.ax, "Off", .5)
        self.assertAlmostEqual(marker.get_alpha(), .8)


if __name__ == "__main__":
    unittest.main()
