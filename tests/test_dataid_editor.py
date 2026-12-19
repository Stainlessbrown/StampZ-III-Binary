"""Isolated SQLite tests; never use real StampZ measurement files."""
import sqlite3
import tempfile
import unittest
from pathlib import Path

from utils.dataid_editor import rename_dataids, transform_dataid
from utils.audit_dataid_registry import initialize_registry, allocate_registry_dataid
from utils.audit_database import initialize_audit_database

UID = "12345678-1234-1234-1234-123456789abc"
DESC = f"Audit analysis_id={UID}"


class DataIDTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.folder = self.root / "color_analysis"
        self.folder.mkdir()
        self.ind = self.folder / "Stamps.db"
        self.avg = self.folder / "Stamps_AVG.db"
        self.audit = self.folder / "Stamps_AUDIT.db"
        self.reg = self.root / "StampZ_DataID_Registry.db"
        for path in (self.ind, self.avg):
            self.create_db(path)
        with sqlite3.connect(self.audit) as c:
            initialize_audit_database(c)
            c.execute("INSERT INTO audit_records VALUES (?, ?, ?, ?, ?)",
                      (UID, "001_bad", "001_bad", "date", "{}"))

    def create_db(self, path, name="001_bad", desc=DESC):
        with sqlite3.connect(path) as c:
            c.executescript("""
                CREATE TABLE measurement_sets (
                    set_id INTEGER PRIMARY KEY, image_name TEXT NOT NULL,
                    measurement_date TEXT, description TEXT);
                CREATE TABLE color_measurements (
                    id INTEGER PRIMARY KEY, set_id INTEGER NOT NULL,
                    l_value REAL, a_value REAL, b_value REAL,
                    FOREIGN KEY(set_id) REFERENCES measurement_sets(set_id));
            """)
            c.execute("INSERT INTO measurement_sets VALUES (1, ?, 'date', ?)", (name, desc))
            c.executemany("INSERT INTO color_measurements VALUES (?, 1, ?, ?, ?)",
                          [(1, 72.1, 4.5, -2.2), (2, 71.9, 4.6, -2.1)])

    def query(self, path, statement):
        with sqlite3.connect(path) as c:
            return c.execute(statement).fetchall()

    def rename(self, changes, path=None):
        return rename_dataids(path or self.ind, changes, self.reg)

    def test_literal_operations(self):
        self.assertEqual(transform_dataid("01_bad.bad", "replace", ".", "_"), "01_bad_bad")
        self.assertEqual(transform_dataid("01_bad_bad", "remove", "_bad", position="end"), "01_bad")
        self.assertEqual(transform_dataid("01_bad", "add", replacement="X-", position="beginning"), "X-01_bad")
        self.assertEqual(transform_dataid("01_bad", "add", replacement="-r", position="end"), "01_bad-r")
        self.assertEqual(transform_dataid("01_bad", "rename", replacement="002"), "002")
        self.assertEqual(transform_dataid("A_a", "replace", "a", "b"), "A_b")

    def test_rename_both_preserves_values_and_audit(self):
        before = [self.query(p, "SELECT * FROM color_measurements") for p in (self.ind, self.avg)]
        audit_before = self.query(self.audit, "SELECT * FROM audit_records")
        self.assertEqual(self.rename({1: ("001_bad", "001")}), (2, 4))
        for p, records in zip((self.ind, self.avg), before):
            self.assertEqual(self.query(p, "SELECT * FROM measurement_sets"), [(1, "001", "date", DESC)])
            self.assertEqual(self.query(p, "SELECT * FROM color_measurements"), records)
        self.assertEqual(self.query(self.audit, "SELECT * FROM audit_records"), audit_before)
        self.assertEqual(self.query(self.reg, "SELECT old_dataid, new_dataid, analysis_id FROM dataid_rename_events"),
                         [("001_bad", "001", UID)] * 2)

    def test_rename_from_avg(self):
        self.assertEqual(self.rename({1: ("001_bad", "001")}, self.avg), (2, 4))

    def test_new_name_reserved_for_future_saves(self):
        self.rename({1: ("001_bad", "001")})
        with sqlite3.connect(":memory:") as c:
            c.execute("ATTACH DATABASE ? AS registry", (str(self.reg),))
            c.execute("BEGIN IMMEDIATE")
            initialize_registry(c)
            actual = allocate_registry_dataid(c, "001", "Other", "new-uuid", "date")
            self.assertEqual(actual, "001_(2)")
            c.rollback()

    def test_other_collection_collision(self):
        self.create_db(self.folder / "Other.db", "001")
        with self.assertRaisesRegex(ValueError, "reserved|in use"):
            self.rename({1: ("001_bad", "001")})
        self.assertEqual(self.query(self.ind, "SELECT image_name FROM measurement_sets"), [("001_bad",)])

    def test_stale_preview_rolls_back_batch(self):
        with sqlite3.connect(self.ind) as c:
            c.execute("INSERT INTO measurement_sets VALUES (2, '02_bad', 'date', NULL)")
        with self.assertRaisesRegex(ValueError, "changed since preview"):
            self.rename({1: ("001_bad", "001"), 2: ("wrong", "02")})
        self.assertEqual(self.query(self.ind, "SELECT image_name FROM measurement_sets ORDER BY set_id"),
                         [("001_bad",), ("02_bad",)])
        self.assertEqual(self.query(self.avg, "SELECT image_name FROM measurement_sets"), [("001_bad",)])

    def test_mid_batch_sql_failure_rolls_back(self):
        with sqlite3.connect(self.avg) as c:
            c.execute("CREATE TRIGGER reject BEFORE UPDATE ON measurement_sets BEGIN SELECT RAISE(ABORT,'test'); END")
        with self.assertRaises(sqlite3.IntegrityError):
            self.rename({1: ("001_bad", "001")})
        self.assertEqual(self.query(self.ind, "SELECT image_name FROM measurement_sets"), [("001_bad",)])

    def test_ambiguous_counterpart_blocked(self):
        with sqlite3.connect(self.avg) as c:
            c.execute("UPDATE measurement_sets SET description=NULL")
        with self.assertRaisesRegex(ValueError, "Ambiguous"):
            self.rename({1: ("001_bad", "001")})

    def test_archived_audit_and_missing_avg(self):
        self.audit.unlink()
        self.avg.unlink()
        self.assertEqual(self.rename({1: ("001_bad", "001")}), (1, 2))
        self.assertFalse(self.audit.exists())
        self.assertFalse(self.avg.exists())

    def test_legacy_pair(self):
        for p in (self.ind, self.avg):
            with sqlite3.connect(p) as c:
                c.execute("UPDATE measurement_sets SET description=NULL")
        self.assertEqual(self.rename({1: ("001_bad", "001")}), (2, 4))

    def test_empty_and_duplicate_proposal(self):
        with self.assertRaisesRegex(ValueError, "empty"):
            self.rename({1: ("001_bad", " ")})
        with self.assertRaisesRegex(ValueError, "same DataID"):
            self.rename({1: ("001_bad", "new"), 2: ("other", "new")})

    def test_batch_leaves_unselected_paper_group_alone(self):
        for p in (self.ind, self.avg):
            with sqlite3.connect(p) as c:
                c.execute("INSERT INTO measurement_sets VALUES (2, '001_bad-p', 'date', ?)", (DESC,))
                c.execute("INSERT INTO measurement_sets VALUES (3, '002_bad', 'date', NULL)")
        self.assertEqual(self.rename({1: ("001_bad", "001"), 3: ("002_bad", "002")}), (4, 4))
        for p in (self.ind, self.avg):
            self.assertEqual(self.query(p, "SELECT image_name FROM measurement_sets ORDER BY set_id"),
                             [("001",), ("001_bad-p",), ("002",)])

    def test_audit_report_uses_current_dataid_and_original_uuid(self):
        from utils.audit_report import get_database_measurements, get_measurement_provenance
        self.rename({1: ("001_bad", "001")})
        records = get_database_measurements(self.ind)["measurements"]
        self.assertEqual(records[0]["image_name"], "001")
        provenance = get_measurement_provenance(self.ind, records[0])
        self.assertEqual(provenance["original_dataid"], "001_bad")
        self.assertEqual(provenance["analysis_id"], UID)

    def test_remove_restores_previous_name(self):
        original = "001_bad"
        changed = "001_corrected"
        self.rename({1: (original, changed)}, self.avg)
        self.rename({1: (changed, changed + "-test")}, self.avg)
        restored = transform_dataid(changed + "-test", "remove", "-test", position="end")
        self.assertEqual(self.rename({1: (changed + "-test", restored)}, self.avg), (2, 4))
        for p in (self.ind, self.avg):
            self.assertEqual(self.query(p, "SELECT image_name FROM measurement_sets"), [(changed,)])
        self.assertEqual(self.rename({1: (changed, original)}, self.avg), (2, 4))

    def test_other_set_cannot_claim_previous_name(self):
        self.rename({1: ("001_bad", "001")})
        with sqlite3.connect(self.ind) as c:
            c.execute("INSERT INTO measurement_sets VALUES (2, '002', 'date', NULL)")
        with self.assertRaisesRegex(ValueError, "reserved"):
            self.rename({2: ("002", "001_bad")})

    def test_previous_name_live_collision_blocks_restore(self):
        self.rename({1: ("001_bad", "001")})
        with sqlite3.connect(self.ind) as c:
            c.execute("INSERT INTO measurement_sets VALUES (2, '001_bad', 'date', NULL)")
        with self.assertRaisesRegex(ValueError, "in use"):
            self.rename({1: ("001", "001_bad")})

    def test_other_collection_history_blocks_restore(self):
        self.rename({1: ("001_bad", "001")})
        with sqlite3.connect(self.reg) as c:
            c.execute("INSERT INTO historical_locations VALUES ('001_bad', 'Other', 'AVG')")
        with self.assertRaisesRegex(ValueError, "another collection"):
            self.rename({1: ("001", "001_bad")})

    def test_legacy_restoration_after_two_edits(self):
        for p in (self.ind, self.avg):
            with sqlite3.connect(p) as c:
                c.execute("UPDATE measurement_sets SET description=NULL")
        self.rename({1: ("001_bad", "001")})
        self.rename({1: ("001", "001-test")})
        self.assertEqual(self.rename({1: ("001-test", "001")}), (2, 4))

    def test_registered_original_can_be_restored_by_same_uuid(self):
        with sqlite3.connect(":memory:") as c:
            c.execute("ATTACH DATABASE ? AS registry", (str(self.reg),))
            c.execute("BEGIN IMMEDIATE")
            self.assertEqual(allocate_registry_dataid(c, "001_bad", "Stamps", UID, "date"), "001_bad")
            c.commit()
        self.rename({1: ("001_bad", "001")})
        self.assertEqual(self.rename({1: ("001", "001_bad")}), (2, 4))
        with sqlite3.connect(self.reg) as c:
            self.assertEqual(c.execute("SELECT assigned_dataid, analysis_id FROM dataid_assignments").fetchall(),
                             [("001_bad", UID)])

    def test_confirmation_details_for_each_database(self):
        # Different measurement row counts, starting from the AVG database.
        with sqlite3.connect(self.avg) as c:
            c.execute("DELETE FROM color_measurements WHERE id=2")
        count, rows, details = rename_dataids(
            self.avg, {1: ("001_bad", "001")}, self.reg, include_details=True
        )
        self.assertEqual((count, rows), (2, 3))
        self.assertEqual(details, {
            "Stamps_AVG.db": {"sets": 1, "rows": 1},
            "Stamps.db": {"sets": 1, "rows": 2},
        })

    def test_confirmation_details_for_one_database(self):
        self.avg.unlink()
        self.assertEqual(rename_dataids(
            self.ind, {1: ("001_bad", "001")}, self.reg, include_details=True
        ), (1, 2, {"Stamps.db": {"sets": 1, "rows": 2}}))

    def test_noop(self):
        self.assertEqual(self.rename({1: ("001_bad", "001_bad")}), (0, 0))
        self.assertFalse(self.reg.exists())


if __name__ == "__main__":
    unittest.main()
