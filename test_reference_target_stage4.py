import copy
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from utils import reference_target_catalog as catalog
from utils import reference_target_validation as validation
from utils.reference_target_color import TargetColorError


class Stage4Tests(unittest.TestCase):
    def setUp(self):
        self.label = next(iter(catalog.CATALOG))
        self.target, self.baseline, self.expected = catalog.resolve_reference(self.label)

    def test_actual_bundled_reference(self):
        d, b, _, _ = validation.load_reference(self.target, self.baseline, expected_hashes=self.expected)
        self.assertEqual(d["target_id"], "SEM001")
        self.assertEqual(len(b["markers"]), 40)
        self.assertEqual(len(b["averages"]), 20)

    def test_frozen_resource_ignores_writable_data_location(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            shutil.copytree(catalog.reference_resource_root(), root / "resources" / "reference_targets")
            with patch.object(sys, "_MEIPASS", directory, create=True), \
                 patch.dict(os.environ, {"STAMPZ_DATA_DIR": str(root / "untrusted-user-data")}):
                t, b, _ = catalog.resolve_reference(self.label)
                self.assertTrue(t.is_relative_to(root / "resources"))
                self.assertTrue(b.is_relative_to(root / "resources"))
                b.write_bytes(b.read_bytes() + b" ")
                with self.assertRaisesRegex(TargetColorError, "integrity failure"):
                    catalog.resolve_reference(self.label)

    def test_missing_or_unknown_resource_blocked(self):
        with self.assertRaisesRegex(TargetColorError, "Unknown"):
            catalog.resolve_reference("../custom-target")
        with tempfile.TemporaryDirectory() as d:
            with patch.object(sys, "_MEIPASS", d, create=True):
                with self.assertRaisesRegex(TargetColorError, "missing"):
                    catalog.resolve_reference(self.label)

    def test_expected_hashes_checked_again_at_load(self):
        with self.assertRaisesRegex(TargetColorError, "integrity failure"):
            validation.load_reference(self.target, self.baseline, expected_hashes=("0"*64, self.expected[1]))

    @staticmethod
    def rows():
        return [
            {"Scan":scan, "Image":f"scan{scan}.tif", "Stamp":stamp, "Marker":"LR", "Pixels":100,
             "Profile SHA256":"p", "Source SHA256":f"src{scan}",
             **{k:float(scan*2) for k in validation.OFF + validation.ON}}
            for scan in (1,2,3) for stamp in ("R1C1","R1C2")
        ]

    def test_all_unordered_pairs_and_no_mutation(self):
        rows = self.rows()
        before = copy.deepcopy(rows)
        with patch.object(validation, "_delta_e", side_effect=lambda a,b: abs(a[0]-b[0])):
            detail, summary = validation.compare_within_device(rows,"Marker")
            reversed_detail, _ = validation.compare_within_device(list(reversed(rows)),"Marker")
        self.assertEqual(rows,before)
        self.assertEqual(len(detail),6)
        self.assertEqual(len(summary),6)
        self.assertEqual({(r["Scan A"],r["Scan B"]) for r in detail},{(1,2),(1,3),(2,3)})
        self.assertEqual({(r["Scan A"],r["Scan B"],r["Stamp"],r[validation.WITHIN_DE[0]]) for r in detail},
                         {(r["Scan A"],r["Scan B"],r["Stamp"],r[validation.WITHIN_DE[0]]) for r in reversed_detail})
        self.assertEqual(max(r["Maximum DeltaE00"] for r in summary),4)

    def test_single_scan_no_pairs_and_incomplete_blocked(self):
        self.assertEqual(validation.compare_within_device(self.rows()[:2],"Marker"),([],[]))
        with patch.object(validation,"_delta_e",return_value=0):
            with self.assertRaisesRegex(TargetColorError,"Unmatched"):
                validation.compare_within_device(self.rows()[:-1],"Marker")

    def test_cross_profile_pair_rejected(self):
        rows=self.rows()
        rows[2]["Profile SHA256"]="other"
        with self.assertRaisesRegex(TargetColorError,"profiles differ"):
            validation.compare_within_device(rows,"Marker")

    def test_bundled_run_passes_pins_and_generates_pairs(self):
        rows=self.rows()
        avg=[dict(r,Marker="AVG") for r in rows]
        provenance={"images":[{}, {}, {}]}
        with patch.object(validation,"run_validation",return_value=(rows,avg,[],provenance)) as run, \
             patch.object(validation,"_delta_e",return_value=0):
            result=validation.run_bundled_validation(self.label,["a","b","c"],"profile")
        self.assertEqual(run.call_args.kwargs["expected_hashes"],self.expected)
        self.assertEqual(result[3]["within_device_pair_count"],3)
        self.assertEqual(len(result[4]),6)
        self.assertEqual(len(result[5]),6)
        self.assertEqual(len(result[6]),12)

    def test_extended_report_export(self):
        r=[{"a":1}]
        with tempfile.TemporaryDirectory() as d:
            out=validation.write_validation_report(d,(r,r,r,{},r,r,r))
            self.assertEqual(len(list(out.iterdir())),7)
            self.assertTrue((out/"Within_Device_Summary.csv").exists())
            out2=validation.write_validation_report(d,(r,r,r,{},[],[],[]))
            self.assertEqual(len(list(out2.iterdir())),4)


if __name__ == "__main__":
    unittest.main()
