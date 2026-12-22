import unittest
import numpy as np
from matplotlib.figure import Figure
from matplotlib.backends.backend_agg import FigureCanvasAgg
from plot3d.marker_scale import apply_marker_scale, register_data_marker
from plot3d.pair_geometry import ViewObject, pair_camera, pair_limits


class MarkerScaleTest(unittest.TestCase):
    def setUp(self):
        self.fig = Figure()
        FigureCanvasAgg(self.fig)
        self.ax = self.fig.add_subplot(projection="3d")
        self.dot = register_data_marker(self.ax.scatter(.2, .3, .4, c="#b85b42"), 15)
        self.cross = register_data_marker(self.ax.plot([.1], [.2], [.5], marker="x",
                                                       linestyle="none")[0], 25)
        self.other = self.ax.scatter(.5, .5, .5, s=120)
        self.trend = self.ax.plot([0, 1], [0, 1], [0, 1], label="Linear Trendline")[0]
        self.surface = self.ax.plot_surface(*np.meshgrid([0, 1], [0, 1]),
                                            np.zeros((2, 2)), alpha=.2)
        self.fig.canvas.draw()

    def test_linear_size_and_reset(self):
        for percent in (50, 150, 200, 50, 100):
            apply_marker_scale(self.ax, percent)
            self.fig.canvas.draw()
            self.assertAlmostEqual(self.dot.get_sizes()[0], 15*(percent/100)**2)
            self.assertAlmostEqual(self.cross.get_markersize(), 5*percent/100)

    def test_does_not_modify_view_limits_or_geometry(self):
        a = ViewObject("a", (.1, .2, .3), (.1,)*3)
        b = ViewObject("b", (.8, .5, .6), (.1,)*3)
        limits = pair_limits(a, b)
        for setter, lim in zip((self.ax.set_xlim, self.ax.set_ylim, self.ax.set_zlim), limits):
            setter(lim)
        self.ax.set_box_aspect((1, 1, 1))
        pose = pair_camera(a, b, limits, self.ax.get_box_aspect(), "orbit", 75, 30)
        self.ax.view_init(elev=pose[0], azim=pose[1], roll=pose[2])
        projection = self.ax.get_proj().copy()
        colors = self.dot.get_facecolors().copy()
        other_sizes = self.other.get_sizes().copy()
        trend_width = self.trend.get_linewidth()
        apply_marker_scale(self.ax, 200)
        self.fig.canvas.draw()
        np.testing.assert_allclose(self.ax.get_proj(), projection)
        np.testing.assert_allclose(self.dot.get_facecolors(), colors)
        np.testing.assert_array_equal(self.other.get_sizes(), other_sizes)
        self.assertEqual(self.trend.get_linewidth(), trend_width)
        self.assertEqual(self.surface.get_alpha(), .2)

    def test_new_artist_keeps_scale_after_refresh_and_2d_view(self):
        self.ax.clear()
        new = register_data_marker(self.ax.scatter(1, 2, 3), 25, 150)
        self.assertAlmostEqual(new.get_sizes()[0], 56.25)
        ax2 = self.fig.add_subplot(122)
        marker = register_data_marker(ax2.scatter(1, 2), 25, 150)
        apply_marker_scale(ax2, 50)
        self.assertAlmostEqual(marker.get_sizes()[0], 6.25)
        self.assertAlmostEqual(new.get_sizes()[0], 56.25)

    def test_invalid_scale_rejected(self):
        for value in (0, 201, float("nan")):
            with self.assertRaises(ValueError):
                apply_marker_scale(self.ax, value)


if __name__ == "__main__":
    unittest.main()
