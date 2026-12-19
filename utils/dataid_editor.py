"""Literal DataID corrections; never rewrite analytical audit snapshots."""
import re
import sqlite3
from pathlib import Path
from datetime import datetime, timezone

_UUID = re.compile(r"Audit analysis_id=([0-9a-fA-F-]{36})")


def transform_dataid(name, operation, find="", replacement="", position="anywhere"):
    """Apply a literal, case-sensitive edit (not a regular expression)."""
    if operation == "rename":
        return replacement
    if operation == "add":
        if position not in ("beginning", "end"):
            raise ValueError("Select where to add text.")
        return replacement + name if position == "beginning" else name + replacement
    if operation not in ("replace", "remove"):
        raise ValueError("Unknown edit operation.")
    if not find:
        return name
    if operation == "remove":
        replacement = ""
    if position == "beginning":
        return replacement + name[len(find):] if name.startswith(find) else name
    if position == "end":
        return name[:-len(find)] + replacement if name.endswith(find) else name
    if position == "anywhere":
        return name.replace(find, replacement)
    raise ValueError("Unknown match position.")


def _uuid(description):
    match = _UUID.search(description or "")
    return match.group(1) if match else None


def _collection(path):
    return path.stem.removesuffix("_AVG")


def _open_existing(path):
    return sqlite3.connect(path.resolve().as_uri() + "?mode=rw", uri=True)


def _previous_names(conn, filename, set_id, uid, current):
    """Walk the uninterrupted rename chain backwards for this exact set."""
    names = set()
    events = conn.execute("""
        SELECT old_dataid, new_dataid FROM registry.dataid_rename_events
        WHERE database_file=? AND set_id=? AND analysis_id IS ?
        ORDER BY event_id DESC
    """, (filename, set_id, uid)).fetchall()
    for old, new in events:
        if new != current:
            break
        names.add(old)
        current = old
    return names


def _assert_name_available(conn, name, plan, folder, collection):
    """Allow a prior name only for its proven owner, never another set."""
    owners = [r for r in plan if r[4] == name]
    assignments = []
    for table in ("dataid_assignments", "companion_assignments"):
        assignments.extend(conn.execute(
            f"SELECT analysis_id FROM registry.{table} WHERE assigned_dataid=?",
            (name,)).fetchall())
    historical = conn.execute(
        "SELECT 1 FROM registry.historical_reservations WHERE dataid=?", (name,)
    ).fetchone()
    if not assignments and not historical:
        return

    # Retire names permanently for every other measurement, while permitting
    # a correction back to a former name in the same uninterrupted history.
    for _, filename, set_id, old, new, uid in owners:
        if name not in _previous_names(conn, filename, set_id, uid, old):
            raise ValueError(f"DataID already used or historically reserved: {name!r}")
        if assignments and (uid is None or any(a[0] != uid for a in assignments)):
            raise ValueError(f"DataID is assigned to a different analysis: {name!r}")
    # Live use in any measurement DB is always a conflict (including a
    # different set in the same database or a different group of the UUID).
    attached = {Path(p).resolve(): schema for _, schema, p in
                conn.execute("PRAGMA database_list") if p}
    for db in folder.glob("*.db"):
        if db.stem.endswith("_AUDIT") or db.name == "StampZ_DataID_Registry.db":
            continue
        schema = attached.get(db.resolve())
        check = conn if schema else sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True)
        schema = schema or "main"
        try:
            exists = check.execute(
                f"SELECT 1 FROM {schema}.sqlite_master WHERE type='table' AND name='measurement_sets'"
            ).fetchone()
            if exists and check.execute(
                f"SELECT 1 FROM {schema}.measurement_sets WHERE image_name=? LIMIT 1",
                (name,)).fetchone():
                raise ValueError(f"DataID already in use: {name!r}")
        finally:
            if check is not conn:
                check.close()

    if conn.execute("""
        SELECT 1 FROM registry.historical_locations
        WHERE dataid=? AND database_name<>? LIMIT 1
    """, (name, collection)).fetchone():
        raise ValueError(f"DataID historically used in another collection: {name!r}")

    owner_keys = {(r[1], r[2], r[5]) for r in owners}
    for filename, set_id, uid in conn.execute("""
        SELECT DISTINCT database_file, set_id, analysis_id
        FROM registry.dataid_rename_events
        WHERE old_dataid=? OR new_dataid=?
    """, (name, name)):
        if (filename, set_id, uid) not in owner_keys:
            raise ValueError(f"DataID historically used by another measurement set: {name!r}")


def rename_dataids(database_path, changes, registry_path=None, *, include_details=False):
    """Rename complete sets and verified same-name AVG/individual counterparts.

    changes maps set_id to (expected_old_name, proposed_new_name).
    An archived audit is not recreated. The installation-wide registry retains
    all original reservations and an append-only journal of corrections.
    Returns (changed_sets, changed_measurement_rows), or the same counts
    plus a per-database summary when include_details is True.
    """
    from utils.audit_dataid_registry import (
        initialize_registry, inventory_analysis_directory,
        register_historical_dataids, registry_database_path,
    )

    path = Path(database_path).resolve()
    if not path.is_file() or path.stem.endswith("_AUDIT") or path.suffix != ".db":
        raise ValueError("Select an existing measurement database.")
    new_changes = {}
    for set_id, (old, new) in changes.items():
        if old == new:
            continue
        if not isinstance(new, str) or not new.strip():
            raise ValueError("DataID cannot be empty.")
        if any(ord(c) < 32 or ord(c) == 127 for c in new):
            raise ValueError("DataID cannot contain control characters.")
        new_changes[int(set_id)] = (old, new)
    if not new_changes:
        return (0, 0, {}) if include_details else (0, 0)
    targets = [new for old, new in new_changes.values()]
    if len(set(targets)) != len(targets):
        raise ValueError("Multiple selected sets would have the same DataID.")

    collection = _collection(path)
    is_avg = path.stem.endswith("_AVG")
    other = path.with_name(collection + (".db" if is_avg else "_AVG.db"))
    registry = Path(registry_path or registry_database_path()).resolve()
    if registry in (path, other):
        raise ValueError("Invalid registry path.")
    registry.parent.mkdir(parents=True, exist_ok=True)
    other_schema = "individual" if is_avg else "avg"
    conn = _open_existing(path)
    try:
        conn.execute("ATTACH DATABASE ? AS registry", (str(registry),))
        has_other = other.is_file()
        if has_other:
            conn.execute(f"ATTACH DATABASE ? AS {other_schema}",
                         (other.resolve().as_uri() + "?mode=rw",))
        # Use rollback journaling for atomic multi-file commits, as in saves.
        for _, schema, filename in conn.execute("PRAGMA database_list").fetchall():
            mode = conn.execute(f"PRAGMA {schema}.journal_mode=DELETE").fetchone()[0]
            if mode.lower() != "delete":
                raise RuntimeError(f"Cannot establish rollback journal for {schema}.")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("BEGIN IMMEDIATE")
        initialize_registry(conn)
        # Inventory all existing names, including pre-registry databases.
        inventory_analysis_directory(conn, path.parent,
                                     datetime.now(timezone.utc).isoformat())
        plan = []
        for set_id, (old, new) in new_changes.items():
            row = conn.execute(
                "SELECT image_name, description FROM main.measurement_sets WHERE set_id=?",
                (set_id,)).fetchone()
            if row is None or row[0] != old:
                raise ValueError(f"Set {set_id} changed since preview; refresh and retry.")
            uid = _uuid(row[1])
            plan.append(("main", path.name, set_id, old, new, uid))
            if has_other:
                matches = conn.execute(
                    f"SELECT set_id, description FROM {other_schema}.measurement_sets "
                    "WHERE image_name=?", (old,)).fetchall()
                # Never associate a modern audited set with a different UUID;
                # legacy duplicates cannot be safely disambiguated either.
                if matches:
                    if uid:
                        verified = [r for r in matches if _uuid(r[1]) == uid]
                    else:
                        count = conn.execute(
                            "SELECT COUNT(*) FROM main.measurement_sets WHERE image_name=?",
                            (old,)).fetchone()[0]
                        verified = matches if count == 1 and all(not _uuid(r[1]) for r in matches) else []
                    if len(matches) != 1 or len(verified) != 1:
                        raise ValueError(f"Ambiguous companion DataID {old!r}; no changes made.")
                    plan.append((other_schema, other.name, verified[0][0], old, new, uid))
        if len({(r[0], r[2]) for r in plan}) != len(plan):
            raise ValueError("Two edits refer to the same measurement set.")
        conn.execute("""
            CREATE TABLE IF NOT EXISTS registry.dataid_rename_events (
                event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                database_file TEXT NOT NULL,
                set_id INTEGER NOT NULL,
                analysis_id TEXT,
                old_dataid TEXT NOT NULL,
                new_dataid TEXT NOT NULL,
                renamed_at_utc TEXT NOT NULL
            )
        """)
        for name in targets:
            _assert_name_available(conn, name, plan, path.parent, collection)
        for action in ("UPDATE", "DELETE"):
            conn.execute(f"""
                CREATE TRIGGER IF NOT EXISTS registry.rename_no_{action.lower()}
                BEFORE {action} ON dataid_rename_events
                BEGIN
                    SELECT RAISE(ABORT, 'DataID rename history is append-only');
                END
            """)
        stamp = datetime.now(timezone.utc).isoformat()
        measurement_count = 0
        details = {}
        for schema, filename, set_id, old, new, uid in plan:
            cursor = conn.execute(
                f"UPDATE {schema}.measurement_sets SET image_name=? "
                "WHERE set_id=? AND image_name=?", (new, set_id, old))
            if cursor.rowcount != 1:
                raise RuntimeError("Measurement set changed during rename.")
            row_count = conn.execute(
                f"SELECT COUNT(*) FROM {schema}.color_measurements WHERE set_id=?",
                (set_id,)).fetchone()[0]
            measurement_count += row_count
            item = details.setdefault(filename, {"sets": 0, "rows": 0})
            item["sets"] += 1
            item["rows"] += row_count
            kind = "AVG" if filename.endswith("_AVG.db") else "INDIVIDUAL"
            register_historical_dataids(conn, [old, new], collection, kind, stamp)
            conn.execute("""
                INSERT INTO registry.dataid_rename_events
                    (database_file, set_id, analysis_id, old_dataid, new_dataid, renamed_at_utc)
                VALUES (?, ?, ?, ?, ?, ?)
            """, (filename, set_id, uid, old, new, stamp))
        conn.commit()
        return (len(plan), measurement_count, details) if include_details else (len(plan), measurement_count)
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
