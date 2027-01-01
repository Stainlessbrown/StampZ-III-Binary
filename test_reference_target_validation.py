import copy
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch, Mock

from test_reference_target_geometry import fixture
from utils import reference_target_validation as v
from utils.reference_target_color import TargetColorError


class ValidationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.definition = fixture()
        self.definition["master"].update(bit_depth=16, encoding="linear")
        self.definition["registration"]["preset"]["device"] = "V600"
        self.target = self.root / "target.json"
        self.target.write_text(json.dumps(self.definition))
        row = dict(Stamp="R1C1", Marker="one", Pixels=315,
                   **{k: 10. for k in v.COLOR_FIELDS})
        self.payload = dict(schema_version=1, kind="V600 analytical master", target_id="TEST",
                            target_revision=1, target_definition_sha256=v.sha256_file(self.target),
                            master_sha256=self.definition["master"]["sha256"], profile="V600 Base",
                            profile_sha256="a"*64, reference_set="scanner", correction_variant="standard",
                            markers=[row], averages=[dict(row, Marker="AVG")])
        self.baseline = self.root / "baseline.json"
        self.write_baseline()

    def write_baseline(self, checksum=None):
        self.baseline.write_text(json.dumps(dict(payload=self.payload,
                    payload_sha256=checksum or v.payload_digest(self.payload))))

    def test_baseline_load_without_master(self):
        d,b,ds,bs = v.load_reference(self.target,self.baseline)
        self.assertEqual(b,self.payload)
        self.assertEqual(ds,v.sha256_file(self.target))
        self.assertEqual(bs,v.sha256_file(self.baseline))

    def test_tampering_and_wrong_target(self):
        checksum = v.payload_digest(self.payload)
        self.payload["markers"][0]["L*_ON"] = 15
        self.write_baseline(checksum)
        with self.assertRaisesRegex(TargetColorError,"checksum"):
            v.load_reference(self.target,self.baseline)
        self.payload["markers"][0]["L*_ON"] = 10
        self.write_baseline()
        self.target.write_text(json.dumps(self.definition,indent=2))
        with self.assertRaisesRegex(TargetColorError,"does not match"):
            v.load_reference(self.target,self.baseline)

    def test_missing_marker_and_inconsistent_average(self):
        self.payload["markers"].append(self.payload["markers"][0])
        self.write_baseline()
        with self.assertRaisesRegex(TargetColorError,"duplicate"):
            v.load_reference(self.target,self.baseline)
        self.payload["markers"].pop()
        self.payload["averages"][0]["L*_ON"] = 11
        self.write_baseline()
        with self.assertRaisesRegex(TargetColorError,"average mismatch"):
            v.load_reference(self.target,self.baseline)

    def test_compare_scan_different_profile_and_no_mutation(self):
        ref=self.payload["markers"]
        rows=[dict(ref[0], Scan=1, Image="scan.tif", **{"Profile SHA256":"b"*64,"L*_ON":12})]
        original=copy.deepcopy(rows)
        with patch.object(v,"_delta_e",side_effect=lambda a,b: abs(a[0]-b[0])):
            out,summary=v.compare_scan(rows,ref,"Marker")
        self.assertEqual(rows,original)
        self.assertEqual(out[0][v.DE[0]],0)
        self.assertEqual(out[0][v.DE[1]],2)
        self.assertEqual(summary[1]["Count within threshold"],0)
        with self.assertRaises(TargetColorError):
            v.compare_scan(rows+rows,ref,"Marker")

    def test_run_without_master_and_review_blocks(self):
        scan=self.root/"scan.tif"; scan.write_bytes(b"repeat")
        prof=SimpleNamespace(profile_name="V600 Alternate", scanner_info="Epson V600",
                             reference_set="scanner",correction_variant="standard")
        row=dict(self.payload["markers"][0], Scan=1, Image=scan.name)
        info={"sha256":v.sha256_file(scan)}
        reg={"status":"CANDIDATE"}
        with patch.object(v,"verify_master_geometry",return_value=1), \
             patch.object(v,"load_standard_profile",return_value=(prof,"b"*64)), \
             patch.object(v,"register_scan",return_value=reg), \
             patch.object(v,"analyze_scan",return_value=([row],[dict(row,Marker="AVG")],info)) as analyze, \
             patch.object(v,"_delta_e",return_value=0):
            result=v.run_validation(self.target,self.baseline,[scan],"profile")
            self.assertEqual(len(result[0]),1)
            self.assertFalse(result[3]["same_profile_as_baseline"])
            self.assertEqual(analyze.call_count,1)
            reg["status"]="REVIEW"
            with self.assertRaisesRegex(TargetColorError,"requires review"):
                v.run_validation(self.target,self.baseline,[scan],"profile")
            self.assertEqual(analyze.call_count,1)

    def test_report_separate_and_atomic(self):
        r=({"a":1},)
        result=(r,r,r,{"note":"test"})
        out=v.write_validation_report(self.root,result)
        self.assertEqual({p.name for p in out.iterdir()},
                         {"Markers.csv","Stamp_Averages.csv","Summary.csv","Provenance.json"})
        before=set(self.root.iterdir())
        with self.assertRaises(TargetColorError):
            v.write_validation_report(self.root,(r,[],r,{}))
        self.assertEqual(set(self.root.iterdir()),before)

    def test_menu_window_reused(self):
        from app.menu_manager import MenuManager
        import sys
        dialog = Mock()
        dialog.return_value.winfo_exists.return_value = True
        with patch.dict(sys.modules, {"gui.reference_target_dialog":
                                      SimpleNamespace(ReferenceTargetDialog=dialog)}):
            menu=MenuManager(SimpleNamespace(root=Mock()))
            menu.open_reference_targets()
            menu.open_reference_targets()
        dialog.assert_called_once_with(menu.root)
        dialog.return_value.lift.assert_called_once()


if __name__=="__main__":
    unittest.main()
