"""Regression tests for individual native pixel counts and database CSV export."""
import csv
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
from PIL import Image

from gui.database_viewer import DatabaseViewer
from utils.aligned_native_analysis import analyze_aligned_region
from utils.audit_measurement_schema import prepare_individual_schema
from utils.audit_save_coordinator import insert_audit_individual_samples
from utils.color_analysis_db import ColorAnalysisDB


class PixelCountTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.env = patch.dict(os.environ, {"STAMPZ_DATA_DIR": self.tmp.name})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.db = ColorAnalysisDB("PixelCountTest")

    def test_native_mask_counts_only_contributors(self):
        source = Image.new("RGB", (4, 4))
        source._stampz_16bit_data = np.full((4, 4, 3), 32768, dtype=np.uint16)
        source._stampz_16bit_encoding = "srgb"
        image = Image.new("RGB", (4, 4))
        image._stampz_alignment_record = {
            "geometry": {"transform_matrix": np.eye(3), "crop_box": (0, 0, 4, 4)},
            "aligned": {"size": (4, 4)},
        }
        image._stampz_alignment_source_image = source
        image._stampz_alignment_source_metadata = {"original_bit_depth": 16}
        analyzer = SimpleNamespace(rgb_to_lab_batch=lambda rgb: rgb)
        kind = SimpleNamespace(name="RECTANGLE")
        original = analyze_aligned_region(analyzer, image, (0, 0, 4, 4), kind)
        self.assertEqual(analyzer.last_sampling_pixel_count, 16)
        image._stampz_native_layer_mask = np.eye(4, dtype=bool)
        layer = analyze_aligned_region(analyzer, image, (0, 0, 4, 4), kind)
        self.assertEqual(analyzer.last_sampling_pixel_count, 4)
        self.assertEqual(original[0], layer[0])
        source._stampz_alpha_mask = np.ones((4, 4), dtype=np.uint8)
        source._stampz_alpha_mask[0, 0] = 0
        analyze_aligned_region(analyzer, image, (0, 0, 4, 4), kind, compute_stddev=False)
        self.assertEqual(analyzer.last_sampling_pixel_count, 3)

    def test_audit_insert_and_read(self):
        with sqlite3.connect(":memory:") as conn:
            conn.execute("ATTACH DATABASE ? AS individual", (self.db.db_path,))
            conn.execute("BEGIN")
            prepare_individual_schema(conn)
            set_id = conn.execute("INSERT INTO individual.measurement_sets(image_name) VALUES ('R4')").lastrowid
            samples = [
                dict(index=i, rgb=(120, 90, 80), lab=(40, 35, -5), position=(3, 4),
                     size=(189, 128), type="circle", anchor="center", sampled_pixel_count=count)
                for i, count in enumerate((12345, 9876, None), 1)
            ]
            self.assertEqual(insert_audit_individual_samples(conn, set_id, samples), 3)
        self.assertEqual([r["sampled_pixel_count"] for r in self.db.get_all_measurements()], [12345, 9876, None])

    def test_legacy_migration_and_regular_save(self):
        sid = self.db.create_measurement_set("original")
        args = (sid, 1, 3, 4, 40, 35, -5, 120, 90, 80)
        self.assertTrue(self.db.save_color_measurement(*args))
        with sqlite3.connect(self.db.db_path) as conn:
            conn.execute("ALTER TABLE color_measurements DROP COLUMN sampled_pixel_count")
        self.db._init_db()
        self.assertIsNone(self.db.get_all_measurements()[0]["sampled_pixel_count"])
        self.assertTrue(self.db.save_color_measurement(*args, sampled_pixel_count=12345))
        self.assertTrue(self.db.save_color_measurement(*args, replace_existing=False, sampled_pixel_count=9876))
        self.assertEqual([r["sampled_pixel_count"] for r in self.db.get_all_measurements()], [12345, 9876])

    def test_sampled_pixels_visibility_persists(self):
        from utils.user_preferences import PreferencesManager
        prefs = PreferencesManager.__new__(PreferencesManager)
        prefs.prefs_file = Path(self.tmp.name) / "prefs.json"
        with patch("utils.user_preferences.get_preferences_manager", return_value=prefs):
            viewer = DatabaseViewer.__new__(DatabaseViewer)
            self.assertTrue(viewer._load_sampled_pixels_pref())
            viewer._save_sampled_pixels_pref(False)
            reopened = DatabaseViewer.__new__(DatabaseViewer)
            self.assertFalse(reopened._load_sampled_pixels_pref())
            reopened._save_sampled_pixels_pref(True)
            self.assertTrue(DatabaseViewer.__new__(DatabaseViewer)._load_sampled_pixels_pref())

    def test_raw_and_normalized_csv_roundtrip(self):
        sid = self.db.create_measurement_set("R4")
        for point, count in [(1, 12345), (2, None)]:
            self.assertTrue(self.db.save_color_measurement(sid, point, 3, 4, 40, 35, -5, 120, 90, 80, sampled_pixel_count=count))
        viewer = DatabaseViewer.__new__(DatabaseViewer)
        viewer.current_sample_set = "PixelCountTest"
        for normalized in (False, True):
            path = Path(self.tmp.name) / f"{normalized}.csv"
            prefs = SimpleNamespace(get_export_normalized_values=lambda: normalized)
            with patch("utils.user_preferences.get_preferences_manager", return_value=prefs):
                self.assertTrue(viewer._export_color_analysis_to_csv(str(path)))
            with path.open(newline="") as f:
                rows = list(csv.DictReader(f))
            self.assertEqual([r["sampled_pixel_count"] for r in rows], ["12345", ""])
            self.assertIn("l_norm" if normalized else "l_value", rows[0])
            viewer.current_sample_set = f"Imported{normalized}"
            self.assertTrue(viewer._import_color_analysis_from_csv(str(path), {"validate_data": False, "replace_mode": "append"}))
            self.assertEqual([r["sampled_pixel_count"] for r in ColorAnalysisDB(viewer.current_sample_set).get_all_measurements()], [12345, None])
            viewer.current_sample_set = "PixelCountTest"


if __name__ == "__main__":
    unittest.main()
