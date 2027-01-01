"""Read-only reference-target validation against a frozen V600 analytical baseline."""
from __future__ import annotations

import csv
import hashlib
import json
from datetime import datetime
from itertools import combinations
from pathlib import Path
import shutil
import tempfile

import numpy as np

from .reference_target_geometry import (
    load_target_definition, verify_master_geometry, register_scan, sha256_file,
)
from .reference_target_color import (
    COLOR_FIELDS, RAW, RGB, OFF, ON, STANDARD_THRESHOLD, _require,
    _validate_target, _delta_e, equal_marker_average, load_standard_profile,
    analyze_scan,
)

DE = ("DeltaE00_OFF_vs_baseline", "DeltaE00_ON_vs_baseline")


def payload_digest(payload):
    data = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def _is_digest(value):
    return isinstance(value, str) and len(value) == 64 and all(
        c in "0123456789abcdef" for c in value)


def load_reference(definition_path, baseline_path, *, expected_hashes=None):
    definition_sha = sha256_file(definition_path)
    definition = load_target_definition(definition_path)
    _require(sha256_file(definition_path) == definition_sha, "Target changed during loading")
    _validate_target(definition)
    baseline_sha = sha256_file(baseline_path)
    envelope = json.loads(Path(baseline_path).read_text(encoding="utf-8"))
    _require(sha256_file(baseline_path) == baseline_sha, "Baseline changed during loading")
    if expected_hashes is not None:
        _require((definition_sha, baseline_sha) == expected_hashes, "Bundled reference integrity failure")
    b = envelope["payload"]
    _require(envelope["payload_sha256"] == payload_digest(b), "Baseline checksum mismatch")
    _require(b["schema_version"] == 1 and b["kind"] == "V600 analytical master",
             "Unsupported analytical baseline")
    _require(b["target_id"] == definition["target_id"] and b["target_revision"] == definition["revision"]
             and b["target_definition_sha256"] == definition_sha
             and b["master_sha256"] == definition["master"]["sha256"],
             "Baseline does not match this target definition")
    _require(_is_digest(b["profile_sha256"]) and bool(b["profile"])
             and b["reference_set"] == "scanner" and b["correction_variant"] == "standard",
             "Invalid baseline profile")
    stamps = {s["id"]: s for s in definition["stamps"]}
    markers = {m["id"] for m in definition["sampling"]["markers"]}
    for rows, expected in (
        (b["markers"], {(s, m) for s in stamps for m in markers}),
        (b["averages"], {(s, "AVG") for s in stamps}),
    ):
        keys = [(r["Stamp"], r["Marker"]) for r in rows]
        _require(len(keys) == len(expected) and set(keys) == expected, "Incomplete/duplicate baseline rows")
        for r in rows:
            _require(type(r["Pixels"]) is int and r["Pixels"] > 0
                     and all(type(r[k]) in (int, float) and np.isfinite(r[k]) for k in COLOR_FIELDS),
                     "Invalid baseline measurement")
            _require(all(0 <= r[k] <= 65535 for k in RAW)
                     and all(0 <= r[k] <= 255 for k in RGB), "Invalid baseline RGB")
            if r["Marker"] != "AVG":
                _require(r["Pixels"] == stamps[r["Stamp"]]["master_samples"][r["Marker"]]["pixels"],
                         "Baseline master sample count mismatch")
    for avg in b["averages"]:
        expected_avg = equal_marker_average([r for r in b["markers"] if r["Stamp"] == avg["Stamp"]])
        _require(avg["Pixels"] == expected_avg["Pixels"] and all(
            abs(avg[k] - expected_avg[k]) <= 1e-9 for k in COLOR_FIELDS), "Baseline average mismatch")
    return definition, b, definition_sha, baseline_sha


def compare_scan(rows, baseline_rows, level, threshold=STANDARD_THRESHOLD):
    refs = {(r["Stamp"], r["Marker"]): r for r in baseline_rows}
    keys = [(r["Stamp"], r["Marker"]) for r in rows]
    _require(bool(rows) and len(keys) == len(refs) and set(keys) == set(refs),
             "Incomplete or duplicate validation measurements")
    result = []
    for r in rows:
        ref = refs[(r["Stamp"], r["Marker"])]
        record = dict(r)
        record["Baseline Pixels"] = ref["Pixels"]
        for key in COLOR_FIELDS:
            record["Baseline " + key] = ref[key]
        for fields, dest in ((OFF, DE[0]), (ON, DE[1])):
            record[dest] = _delta_e([ref[k] for k in fields], [r[k] for k in fields])
        result.append(record)
    summary = []
    for mode, key in zip(("OFF", "ON"), DE):
        values = np.asarray([r[key] for r in result])
        summary.append({
            "Scan": rows[0]["Scan"], "Image": rows[0]["Image"], "Level": level,
            "Calibration": mode, "N": len(values),
            "Mean DeltaE00": float(values.mean()), "Median DeltaE00": float(np.median(values)),
            "Maximum DeltaE00": float(values.max()), "Threshold DeltaE00": threshold,
            "Count within threshold": int((values <= threshold).sum()),
            "Percent within threshold": float((values <= threshold).mean() * 100),
        })
    return result, summary


def run_validation(definition_path, baseline_path, scan_paths, profile_path, *, progress=None, expected_hashes=None, acquisition=None):
    """No master TIFF needed, no profile activation or database writes."""
    definition, baseline, definition_sha, baseline_sha = load_reference(definition_path, baseline_path, expected_hashes=expected_hashes)
    count = verify_master_geometry(definition)
    calibration, profile_sha = load_standard_profile(profile_path)
    if acquisition is None:
        # Retain the original experimental API, with its original limited scope.
        _require(profile_sha == baseline["profile_sha256"] or
                 "v600" in (str(calibration.profile_name) + " " + str(calibration.scanner_info)).lower(),
                 "Use a declared scanner acquisition for other devices")
    elif profile_sha == baseline["profile_sha256"]:
        _require(acquisition.encoding == "linear" and acquisition.bit_depth == 16
                 and acquisition.dpi == definition["master"]["dpi"],
                 "The baseline profile was verified with linear RGB16 at the master resolution")
    paths = [Path(p) for p in scan_paths]
    _require(bool(paths), "Select at least one scan")
    markers, averages, summary, sources = [], [], [], []
    seen_hashes = set()
    for index, path in enumerate(paths, 1):
        if progress:
            progress(f"Analyzing {index}/{len(paths)}: {path.name}")
        before = sha256_file(path)
        _require(before != baseline["master_sha256"], "Select a repeat scan, not the baseline master")
        _require(before not in seen_hashes, "Duplicate scan acquisition")
        seen_hashes.add(before)
        if acquisition is None:
            reg = register_scan(definition, path)
            _require(sha256_file(path) == before, "Source changed during registration")
            _require(reg["status"] == "CANDIDATE",
                     f"{path.name}: registration requires review: {reg.get('flags', [])}")
            rows, avg, info = analyze_scan(definition, path, reg, calibration, profile_sha, index)
        else:
            from .reference_target_acquisition import analyze_scanner
            rows, avg, info = analyze_scanner(definition, path, acquisition, calibration, profile_sha, index, before)
            # Reject known acquisition changes within a session; absent metadata
            # remains explicitly covered by the user's calibration confirmation.
            for previous in sources:
                for field in ("make", "model", "software", "icc_description"):
                    _require(not previous.get(field) or not info.get(field) or
                             previous[field] == info[field],
                             f"Acquisition metadata differs between scans: {field}")
        _require(info["sha256"] == before and len(rows) == count, "Incomplete or changed source")
        m, ms = compare_scan(rows, baseline["markers"], "Marker")
        a, aas = compare_scan(avg, baseline["averages"], "Stamp average")
        markers.extend(m)
        averages.extend(a)
        summary.extend(ms + aas)
        sources.append(info)
    provenance = {
        "target": definition["target_id"], "target_revision": definition["revision"],
        "target_definition_sha256": definition_sha, "baseline_file_sha256": baseline_sha,
        "baseline_kind": baseline["kind"], "baseline_master_sha256": baseline["master_sha256"],
        "baseline_profile": baseline["profile"], "baseline_profile_sha256": baseline["profile_sha256"],
        "selected_profile": calibration.profile_name, "selected_profile_sha256": profile_sha,
        "selected_profile_scanner_info": calibration.scanner_info,
        "same_profile_as_baseline": profile_sha == baseline["profile_sha256"],
        "profile_reference_set": calibration.reference_set,
        "profile_variant": calibration.correction_variant, "images": sources,
        "threshold_delta_e00": STANDARD_THRESHOLD,
        "method": "Native linear RGB16, per-pixel StampZ gamma16, encoded RGB mean, OFF and standard ON Lab, "
                  "equal-marker averages, DeltaE00 versus matching frozen V600 baseline values.",
        "interpretation": "Agreement with a V600 analytical reference, not CR30 accuracy. "
                          "OFF and ON are separate comparisons; profile differences may affect ON.",
    }
    if acquisition is not None:
        provenance.update(
            acquisition_mode=acquisition.mode, acquisition_bit_depth=acquisition.bit_depth,
            acquisition_encoding=acquisition.encoding, acquisition_declared_dpi=acquisition.dpi,
            calibration_settings_match_confirmed=acquisition.confirmed,
            method=("Native RGB16 linear, per-pixel StampZ gamma16 then encoded RGB mean"
                    if acquisition.encoding == "linear" else
                    "Native encoded RGB" + str(acquisition.bit_depth) + ", mean RGB scaled to 0–255")
                   + "; existing StampZ OFF and standard ON Lab; equal-marker averages; DeltaE00.",
        )
    return markers, averages, summary, provenance


WITHIN_DE = ("DeltaE00_OFF_between_scans", "DeltaE00_ON_between_scans")


def compare_within_device(rows, level):
    """Compare every unordered scan pair at corresponding locations, with one profile.

    This quantifies repeatability separately from agreement with the V600 baseline.
    No scan is privileged as the reference, and no additional pixel loading occurs.
    """
    groups = {}
    for r in rows:
        scan = int(r["Scan"])
        key = (r["Stamp"], r["Marker"])
        group = groups.setdefault(scan, {})
        _require(key not in group, "Duplicate within-device measurement")
        group[key] = r
    details, summary = [], []
    for a, b in combinations(sorted(groups), 2):
        left, right = groups[a], groups[b]
        _require(bool(left) and left.keys() == right.keys(), "Unmatched within-device sampling regions")
        pair_rows = []
        for key, r1 in left.items():
            r2 = right[key]
            _require(r1["Profile SHA256"] == r2["Profile SHA256"], "Within-device profiles differ")
            _require(r1["Source SHA256"] != r2["Source SHA256"], "Duplicate within-device acquisition")
            row = {
                "Scan A": a, "Scan B": b, "Image A": r1["Image"], "Image B": r2["Image"],
                "Source A SHA256": r1["Source SHA256"], "Source B SHA256": r2["Source SHA256"],
                "Profile SHA256": r1["Profile SHA256"], "Stamp": key[0], "Marker": key[1],
                "Pixels A": r1["Pixels"], "Pixels B": r2["Pixels"],
            }
            for fields, dest in ((OFF, WITHIN_DE[0]), (ON, WITHIN_DE[1])):
                row[dest] = _delta_e([r1[k] for k in fields], [r2[k] for k in fields])
            pair_rows.append(row)
        details.extend(pair_rows)
        for mode, field in zip(("OFF", "ON"), WITHIN_DE):
            values = np.asarray([r[field] for r in pair_rows])
            summary.append({
                "Scan A": a, "Scan B": b, "Image A": pair_rows[0]["Image A"],
                "Image B": pair_rows[0]["Image B"], "Level": level, "Calibration": mode,
                "N": len(values), "Mean DeltaE00": float(values.mean()),
                "Median DeltaE00": float(np.median(values)), "Maximum DeltaE00": float(values.max()),
                "Threshold DeltaE00": STANDARD_THRESHOLD,
                "Count within threshold": int((values <= STANDARD_THRESHOLD).sum()),
                "Percent within threshold": float((values <= STANDARD_THRESHOLD).mean() * 100),
            })
    return details, summary


def run_bundled_validation(label, scan_paths, profile_path, *, progress=None, acquisition=None):
    from .reference_target_catalog import resolve_reference

    target, baseline, expected = resolve_reference(label)
    markers, averages, summary, provenance = run_validation(
        target, baseline, scan_paths, profile_path, progress=progress, expected_hashes=expected, acquisition=acquisition)
    if progress:
        progress("Calculating within-device repeatability…")
    marker_pairs, marker_summary = compare_within_device(markers, "Marker")
    average_pairs, average_summary = compare_within_device(averages, "Stamp average")
    provenance.update(
        bundled_reference=label,
        within_device_method="All unordered pairs of distinct scans, matching stamp and marker, "
                             "same selected profile; DeltaE00 computed separately for OFF and ON.",
        within_device_pair_count=len(provenance["images"]) * (len(provenance["images"]) - 1) // 2,
        within_device_status="computed" if marker_pairs else "not available with a single scan",
    )
    return markers, averages, summary, provenance, marker_pairs, average_pairs, marker_summary + average_summary


def write_validation_report(parent, result):
    """Publish a newly named report directory only when all files have been written."""
    markers, averages, summary, provenance = result[:4]
    parent = Path(parent)
    stem = "Reference_Target_Validation_" + datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    target = parent / stem
    temp = Path(tempfile.mkdtemp(prefix=".reference_target_", dir=parent))
    try:
        reports = [("Markers.csv", markers), ("Stamp_Averages.csv", averages),
                   ("Summary.csv", summary)]
        if len(result) == 7 and result[4]:
            reports.extend((("Within_Device_Markers.csv", result[4]),
                            ("Within_Device_Stamp_Averages.csv", result[5]),
                            ("Within_Device_Summary.csv", result[6])))
        for filename, rows in reports:
            _require(bool(rows), "Empty validation report")
            fields = list(dict.fromkeys(k for r in rows for k in r))
            with (temp / filename).open("w", newline="", encoding="utf-8") as stream:
                writer = csv.DictWriter(stream, fieldnames=fields)
                writer.writeheader()
                writer.writerows(rows)
        (temp / "Provenance.json").write_text(json.dumps(provenance, indent=2, allow_nan=False) + "\n",
                                               encoding="utf-8")
        _require(not target.exists(), "Report directory already exists")
        temp.rename(target)
    except Exception:
        shutil.rmtree(temp, ignore_errors=True)
        raise
    return target
