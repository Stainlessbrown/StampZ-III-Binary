import unittest
import numpy as np
import pandas as pd
from matplotlib.figure import Figure
from matplotlib.backends.backend_agg import FigureCanvasAgg
from mpl_toolkits.mplot3d.proj3d import proj_transform

from plot3d.pair_geometry import (ViewObject, pair_limits, pair_camera,
                                  pair_angles_from_camera, visible_linear_trend_axis)
from plot3d.sphere_manager import SphereManager


class PairTests(unittest.TestCase):
    def setUp(self):
        # Two artificial geometric objects, independent of measured color.
        self.a = ViewObject("red", (.43, .556, .429), (.115,) * 3)
        self.b = ViewObject("blue", (.4001, .0578, .046), (.115,) * 3)
        self.fig = Figure()
        FigureCanvasAgg(self.fig)
        self.ax = self.fig.add_subplot(projection="3d")
        self.limits = pair_limits(self.a, self.b)
        for setter, lim in zip((self.ax.set_xlim, self.ax.set_ylim, self.ax.set_zlim),
                               self.limits):
            setter(lim)
        self.ax.set_box_aspect((1, 1, 1))

    def projection_delta(self, mode, angle=0, inclination=90):
        cam = pair_camera(self.a, self.b, self.limits, self.ax.get_box_aspect(),
                          mode, angle, inclination)
        self.ax.view_init(elev=cam[0], azim=cam[1], roll=cam[2])
        mat = self.ax.get_proj()
        a, b = [proj_transform(*obj.center, mat) for obj in (self.a, self.b)]
        return np.subtract(b, a)

    def test_focus_encloses_both(self):
        np.testing.assert_allclose(np.mean(self.limits, axis=1),
                                   np.mean([self.a.center, self.b.center], axis=0))
        np.testing.assert_allclose(np.diff(self.limits, axis=1),
                                   np.repeat(np.diff(self.limits, axis=1)[0, 0], 3).reshape(3, 1))
        for obj in (self.a, self.b):
            self.assertTrue(np.all(np.asarray(obj.center) - obj.extent >= np.asarray(self.limits)[:, 0]))
            self.assertTrue(np.all(np.asarray(obj.center) + obj.extent <= np.asarray(self.limits)[:, 1]))

    def test_along_axis_centers_project_together(self):
        np.testing.assert_allclose(self.projection_delta("along")[:2], (0, 0), atol=1e-9)

    def test_entire_orbit_same_depth_and_horizontal(self):
        first = self.projection_delta("orbit", 0)
        self.assertGreater(first[0], 0)
        for angle in range(0, 361, 15):
            np.testing.assert_allclose(self.projection_delta("orbit", angle),
                                       first, atol=1e-9)

    def test_oblique_orbits_keep_inclination(self):
        across = self.projection_delta("orbit", 0, 90)
        for inclination in (0, 15, 30, 45, 90, 135, 165, 180):
            first = self.projection_delta("orbit", 0, inclination)
            for angle in range(0, 361, 30):
                np.testing.assert_allclose(self.projection_delta("orbit", angle, inclination),
                                           first, atol=1e-9)
            self.assertLessEqual(abs(first[0]), across[0] + 1e-6)
            self.assertAlmostEqual(first[1], 0, places=9)
        np.testing.assert_allclose(self.projection_delta("orbit", 120, 0)[:2],
                                   (0, 0), atol=1e-9)
        np.testing.assert_allclose(self.projection_delta("orbit", 120, 180)[:2],
                                   (0, 0), atol=1e-9)

    def test_inverse_angles_after_free_rotation(self):
        for inclination in (0, 10, 45, 90, 150, 180):
            for orbit in range(0, 360, 30):
                pose = pair_camera(self.a, self.b, self.limits,
                                   self.ax.get_box_aspect(), "orbit", orbit, inclination)
                measured = pair_angles_from_camera(self.a, self.b, self.limits,
                                                   self.ax.get_box_aspect(), *pose)
                self.assertAlmostEqual(measured[0], inclination, places=6)
                self.assertAlmostEqual((measured[1] - orbit + 180) % 360 - 180,
                                       0, places=6)

    def test_reversing_inclination_reverses_depth(self):
        a = self.projection_delta("orbit", 0, 0)
        b = self.projection_delta("orbit", 0, 180)
        self.assertLess(a[2] * b[2], 0)

    def test_vertical_and_horizontal_pair(self):
        for center in ((.43, .556, 1.), (1., .556, .429)):
            self.b = ViewObject("other", center, (.12, .05, .08))
            self.limits = pair_limits(self.a, self.b)
            for setter, lim in zip((self.ax.set_xlim, self.ax.set_ylim, self.ax.set_zlim),
                                   self.limits):
                setter(lim)
            for angle in range(0, 361, 45):
                delta = self.projection_delta("orbit", angle)
                self.assertGreater(delta[0], 0)
                np.testing.assert_allclose(delta[1:], 0, atol=1e-9)

    def test_coincident_centers_rejected(self):
        with self.assertRaises(ValueError):
            pair_limits(self.a, self.a)
        with self.assertRaises(ValueError):
            pair_camera(self.a, self.a, self.limits, (1, 1, 1), "along")

    def test_rendered_trendline_supplies_axis_and_projects_end_on(self):
        start = np.array([.1, .2, .7])
        end = np.array([.9, .4, .3])
        points = np.linspace(start, end, 100)
        self.ax.plot3D(*points.T, label="Linear Trendline")
        self.a, self.b = visible_linear_trend_axis(self.ax)
        np.testing.assert_allclose(self.a.center, start)
        np.testing.assert_allclose(self.b.center, end)
        self.limits = pair_limits(self.a, self.b)
        for setter, lim in zip((self.ax.set_xlim, self.ax.set_ylim, self.ax.set_zlim),
                               self.limits):
            setter(lim)
        for angle in (0, 45, 90, 180, 270, 360):
            np.testing.assert_allclose(self.projection_delta("orbit", angle, 0)[:2],
                                       (0, 0), atol=1e-9)
            delta = self.projection_delta("orbit", angle, 90)
            self.assertGreater(delta[0], 0)
            np.testing.assert_allclose(delta[1:], 0, atol=1e-9)

    def test_trendline_tracks_visibility_and_redraw(self):
        line, = self.ax.plot3D([0, 1], [0, 1], [0, 1], label="Linear Trendline")
        self.ax.plot3D([0, 2], [0, 2], [0, 2], label="Other line")
        line.set_visible(False)
        with self.assertRaises(ValueError):
            visible_linear_trend_axis(self.ax)
        line.remove()
        self.ax.plot3D([4, 2], [1, 0], [2, 1], label="Linear Trendline")
        a, b = visible_linear_trend_axis(self.ax)
        np.testing.assert_allclose(a.center, (2, 0, 1))
        np.testing.assert_allclose(b.center, (4, 1, 2))

    def test_curved_trendline_and_degenerate_line_rejected(self):
        line, = self.ax.plot3D([0, 1, 2], [0, 2, 0], [0, 0, 0],
                               label="Linear Trendline")
        with self.assertRaises(ValueError):
            visible_linear_trend_axis(self.ax)
        line.set_data_3d([1, 1], [0, 0], [0, 0])
        with self.assertRaises(ValueError):
            visible_linear_trend_axis(self.ax)

    def test_ambiguous_trendline_rejected(self):
        for _ in range(2):
            self.ax.plot3D([0, 1], [0, 1], [0, 1], label="Linear Trendline")
        with self.assertRaises(ValueError):
            visible_linear_trend_axis(self.ax)

    def test_render_manifest_tracks_visibility(self):
        # Use fake worksheet rows, rather than deriving spheres from ink colors.
        df = pd.DataFrame([
            dict(zip(("Centroid_X", "Centroid_Y", "Centroid_Z"), obj.center),
                 Sphere=obj.label, Radius=.115, DataID=None)
            for obj in (self.a, self.b)])
        manager = SphereManager(self.ax, self.fig.canvas, df)
        manager.render_spheres()
        self.assertEqual(len(manager.navigation_objects), 2)
        self.assertEqual(manager.navigation_objects[0].center, self.a.center)
        manager.visibility_states["blue"] = False
        manager.render_spheres()
        self.assertEqual(len(manager.navigation_objects), 1)
        manager.clear_spheres()
        self.assertEqual(manager.navigation_objects, [])


if __name__ == "__main__":
    unittest.main()
