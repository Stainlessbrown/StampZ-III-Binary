"""Regression checks for detached controls and precision angles."""
import tkinter as tk
from tkinter import ttk
import unittest
from types import SimpleNamespace

from plot3d.control_workspace import ControlWorkspace, column_count
from plot3d.pair_view_controls import PairViewControls


class LayoutTests(unittest.TestCase):
    def test_column_count(self):
        for width, expected in [(0, 1), (300, 1), (859, 1),
                                (860, 2), (1289, 2), (1290, 3),
                                (3000, 3)]:
            with self.subTest(width=width):
                self.assertEqual(column_count(width, 430), expected)

    def test_wider_panel_requires_more_room(self):
        self.assertEqual(column_count(1000, 550), 1)
        self.assertEqual(column_count(1650, 550), 3)


class AngleTests(unittest.TestCase):
    def setUp(self):
        self.tcl = tk.Tcl()
        self.angle = tk.DoubleVar(master=self.tcl, value=90.0)
        self.text = tk.StringVar(master=self.tcl, value="90.0")
        self.calls = []
        self.controls = SimpleNamespace(
            _syncing=False, _schedule_view=lambda: self.calls.append("draw"))

    def commit(self, value, maximum=180):
        self.text.set(value)
        PairViewControls._commit_angle(self.controls, self.angle, self.text, maximum)

    def test_direct_entry_and_increment(self):
        self.commit("12.5")
        self.assertEqual(self.angle.get(), 12.5)
        self.commit("13.5")
        self.assertEqual(self.angle.get(), 13.5)
        self.assertEqual(self.calls, ["draw", "draw"])

    def test_clamp(self):
        self.commit("200")
        self.assertEqual(self.angle.get(), 180)
        self.commit("-12")
        self.assertEqual(self.angle.get(), 0)
        self.commit("361", 360)
        self.assertEqual(self.angle.get(), 360)

    def test_invalid_inputs_restore_value(self):
        for value in ("", "-", "bad", "nan", "inf"):
            self.commit(value)
            self.assertEqual(self.angle.get(), 90.0)
            self.assertEqual(self.text.get(), "90.0")
        self.assertEqual(self.calls, [])

    def test_unchanged_focus_preserves_camera_precision(self):
        self.angle.set(23.45678)
        self.commit("23.5")
        self.assertEqual(self.angle.get(), 23.45678)
        self.assertEqual(self.calls, [])


class WindowTests(unittest.TestCase):
    def test_reflow_preserves_widget_state_and_hide_reopen(self):
        try:
            root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(f"Tk display unavailable: {exc}")
        try:
            root.geometry("300x200")
            window = ControlWorkspace(root)
            sections = []
            for row in range(7):
                panel = ttk.Frame(window.frame)
                entry = ttk.Entry(panel)
                entry.insert(0, str(row))
                entry.pack()
                panel.grid(row=row, column=0)
                sections.append((panel, entry))
            window.finish()
            window.geometry("900x400")
            window.show()
            root.update()
            for count in (1, 2, 3, 1):
                window._reflow(count)
                self.assertEqual(window._active_columns, count)
                for row, (panel, entry) in enumerate(sections):
                    self.assertTrue(panel.grid_info())
                    self.assertEqual(entry.get(), str(row))
                    self.assertIn(panel.grid_info()["in"], window._columns[:count])
            window.withdraw()
            root.update()
            self.assertEqual(window.state(), "withdrawn")
            self.assertTrue(root.winfo_exists())
            window.show()
            root.update()
            self.assertNotEqual(window.state(), "withdrawn")
            for row, (_, entry) in enumerate(sections):
                self.assertEqual(entry.get(), str(row))
        finally:
            root.destroy()


if __name__ == "__main__":
    unittest.main()
