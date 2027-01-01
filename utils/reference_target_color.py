"""Experimental SEM001 RGB16 repeatability backend (V600 linear RAW only).

Uses authenticated target geometry and the existing StampZ gamma, Lab,
standard calibration and DeltaE00 functions. No application state or DB writes.
"""
from __future__ import annotations

import csv
import json
from collections import defaultdict
from datetime import datetime
from pathlib import Path

import numpy as np

from .reference_target_geometry import (
    load_target_definition, verify_master_file, verify_master_geometry,
    register_scan, sampling_regions, sha256_file,
)

RGB = ("R", "G", "B")
RAW = ("R_linear16", "G_linear16", "B_linear16")
OFF = ("L*_OFF", "a*_OFF", "b*_OFF")
ON = ("L*_ON", "a*_ON", "b*_ON")
DE = ("DeltaE00_OFF_vs_master", "DeltaE00_ON_vs_master")
COLOR_FIELDS = RAW + RGB + OFF + ON
REGRESSION_FIELDS = COLOR_FIELDS + DE
STANDARD_THRESHOLD = 1.15


class TargetColorError(ValueError):
    """Incomplete, mismatched or unverified colorimetric evidence."""


def _require(condition, message):
    if not condition:
        raise TargetColorError(message)


def _triplet(values):
    a = np.asarray(values, dtype=np.float64)
    _require(a.shape == (3,) and np.isfinite(a).all(), "Invalid color triplet")
    return a


def _put_triplet(row, keys, values):
    row.update(zip(keys, map(float, _triplet(values))))


def validate_standard_calibration(calibration):
    """Never silently substitute OFF, legacy or predictive correction."""
    _require(calibration is not None and calibration.is_valid, "Invalid standard calibration")
    _require(calibration.reference_set == "scanner", "Select a scanner-reference profile")
    _require(str(calibration.correction_variant).lower() == "standard",
             "Select the standard correction variant")
    _require(bool(calibration.profile_name), "Calibration profile has no name")
    _require(len(calibration.patch_results) == 20, "Expected 20 calibration patches")
    matrix = np.asarray(calibration.calibration_matrix, dtype=float)
    _require(matrix.shape == (3, 3) and np.isfinite(matrix).all(), "Invalid calibration matrix")
    for patch in calibration.patch_results:
        _triplet(patch.scanned_lab)
        _triplet(patch.reference_lab)


def load_standard_profile(path):
    from .scanner_calibration import ScannerCalibration

    path = Path(path)
    digest = sha256_file(path)
    calibration = ScannerCalibration(reference_set="scanner")
    _require(calibration.load_profile(str(path)), "Failed to load selected calibration profile")
    validate_standard_calibration(calibration)
    _require(sha256_file(path) == digest, "Calibration profile changed during loading")
    return calibration, digest


def validate_native_source(source, metadata, expected_size):
    """Reject unknown transfer functions, 8-bit fallbacks and altered shapes."""
    array = getattr(source, "_stampz_16bit_data", None)
    w, h = expected_size
    _require(isinstance(array, np.ndarray) and array.dtype == np.uint16
             and array.shape == (h, w, 3) and source.size == (w, h),
             "Missing or invalid native RGB16 source; no fallback allowed")
    encoding = getattr(source, "_stampz_16bit_encoding", None)
    _require(encoding == "linear" and not metadata.get("raw_detection_uncertain"),
             f"Expected confirmed linear RAW; encoding={encoding!r}, "
             f"uncertainty={metadata.get('raw_detection_uncertain')!r}")
    _require(getattr(source, "_stampz_alpha_mask", None) is None, "Unexpected alpha mask")
    return array


def read_verified_native(path, expected_size):
    """Load through StampZ and prove that the native data equal the TIFF bytes decoded."""
    import tifffile
    from .image_processor import load_image

    source, metadata = load_image(path, display_only=True)
    array = validate_native_source(source, metadata, expected_size)
    with tifffile.TiffFile(path) as tf:
        page = tf.pages[0]
        tags = page.tags
        make = str(tags[271].value) if 271 in tags else ""
        model = str(tags[272].value) if 272 in tags else ""
        software = str(tags[305].value) if 305 in tags else ""
        _require("v600" in model.lower() and "vuescan" in software.lower(),
                 f"Unvalidated acquisition device/software: {make} {model}, {software}")
        native = page.asarray()
        _require(native.dtype == np.uint16 and native.shape == array.shape
                 and np.array_equal(native, array),
                 "Native loader pixels do not equal the decoded TIFF")
        del native
    return array, {"size": list(expected_size), "encoding": "linear",
                   "make": make, "model": model, "software": software}


def _off_lab(rgb):
    from .scanner_calibration import srgb_to_lab
    return srgb_to_lab(np.asarray(rgb).reshape(1, 3) / 255.0)[0]


def measure_native_pixels(raw, calibration):
    """Gamma encode individual RGB16 pixels, then convert their mean RGB.

    The per-pixel gamma operation and equal-pixel mean match StampZ's
    authenticated aligned native sampling. A single RGB mean is authoritative
    for both OFF and ON. No active-calibration global is read or changed.
    """
    from .image_processor import _apply_srgb_gamma_16bit

    _require(isinstance(raw, np.ndarray) and raw.dtype == np.uint16
             and raw.ndim == 2 and raw.shape[1] == 3 and len(raw) > 0,
             "Expected nonempty native uint16 RGB rows")
    rgb_pixels = _apply_srgb_gamma_16bit(raw).astype(np.float64) * (255.0 / 65535.0)
    rgb = rgb_pixels.mean(axis=0)
    result = {"Pixels": len(raw)}
    _put_triplet(result, RAW, raw.mean(axis=0))
    _put_triplet(result, RGB, rgb)
    _put_triplet(result, OFF, _off_lab(rgb))
    _put_triplet(result, ON, calibration.apply_to_lab(tuple(rgb)))
    return result


def equal_marker_average(rows):
    """Match the existing Results average, not a pixel-weighted or re-converted mean."""
    _require(bool(rows), "No markers for average")
    result = {"Pixels": sum(int(row["Pixels"]) for row in rows)}
    for fields in (RAW, RGB, OFF, ON):
        _put_triplet(result, fields, np.mean([[r[k] for k in fields] for r in rows], axis=0))
    return result


def _validate_target(definition):
    # Scope this first analytical integration to the tested acquisition.
    master = definition["master"]
    preset = definition["registration"]["preset"]
    _require(master.get("bit_depth") == 16 and master.get("encoding") == "linear"
             and "v600" in str(preset.get("device", "")).lower(),
             "This analytical backend currently supports the validated V600 linear RGB16 target only")


def analyze_scan(definition, path, registration, calibration, profile_digest, scan_index):
    """Measure one already-registered acquisition; return rows without file writes."""
    _validate_target(definition)
    validate_standard_calibration(calibration)
    _require(registration.get("status") == "CANDIDATE", "Registration requires review")
    path = Path(path)
    digest = sha256_file(path)
    array, source_info = read_verified_native(path, tuple(registration["scan_size"]))
    _require(sha256_file(path) == digest, "Source image changed during loading")
    common = {
        "Image": path.name, "Scan": scan_index, "Source SHA256": digest,
        "Bit depth": 16, "Source encoding": "linear", "Analysis encoding": "sRGB",
        "Profile": calibration.profile_name, "Profile SHA256": profile_digest,
        "Reference set": calibration.reference_set,
        "Correction variant": calibration.correction_variant,
        "Target": definition["target_id"], "Target revision": definition["revision"],
    }
    groups = defaultdict(list)
    marker_rows = []
    expected_markers = {m["id"] for m in definition["sampling"]["markers"]}
    expected_stamps = {s["id"]: s for s in definition["stamps"]}
    seen = set()
    for sid, mid, rr, cc in sampling_regions(definition, registration):
        _require(sid in expected_stamps and mid in expected_markers and (sid, mid) not in seen,
                 f"Unexpected or duplicate sampling region: {sid} {mid}")
        seen.add((sid, mid))
        if scan_index == 0:
            expected = expected_stamps[sid]["master_samples"][mid]["pixels"]
            _require(len(rr) == expected, f"Master pixel count mismatch: {sid} {mid}")
        raw = array[rr, cc, :3].copy()
        measured = measure_native_pixels(raw, calibration)
        row = {**common, "Stamp": sid, "Marker": mid,
               "X": float(cc.mean()), "Y": float(rr.mean()), **measured}
        marker_rows.append(row)
        groups[sid].append(row)
    _require(seen == {(sid, mid) for sid in expected_stamps for mid in expected_markers},
             "Missing sampling regions")
    averages = [
        {**common, "Stamp": sid, "Marker": "AVG", **equal_marker_average(groups[sid])}
        for sid in expected_stamps
    ]
    source_info.update(image=path.name, sha256=digest, registration=registration)
    return marker_rows, averages, source_info


def _delta_e(a, b):
    from .delta_e_00 import delta_e_00
    value = float(delta_e_00(tuple(a), tuple(b)))
    _require(np.isfinite(value) and value >= 0, "Invalid DeltaE00")
    return value


def compare_to_master(rows, level, threshold=STANDARD_THRESHOLD):
    """Return copied rows with ΔE00 and a per-acquisition summary."""
    threshold = float(threshold)
    _require(np.isfinite(threshold) and threshold > 0, "Invalid threshold")
    baseline = {}
    seen = set()
    scans = defaultdict(list)
    for r in rows:
        key = (r["Stamp"], r["Marker"])
        scan = int(r["Scan"])
        _require((scan, key) not in seen, "Duplicate measurement")
        seen.add((scan, key))
        scans[scan].append(r)
        if scan == 0:
            baseline[key] = r
    _require(bool(baseline) and len(scans) > 1, "Master and repeat data required")
    output = []
    summary = []
    for scan, items in sorted(scans.items()):
        _require({(r["Stamp"], r["Marker"]) for r in items} == set(baseline),
                 f"Scan {scan}: unmatched or incomplete measurements")
        result = []
        for r in items:
            ref = baseline[(r["Stamp"], r["Marker"])]
            _require(r["Profile SHA256"] == ref["Profile SHA256"],
                     "Different calibration profiles within repeatability experiment")
            row = dict(r)
            for fields, dest in ((OFF, DE[0]), (ON, DE[1])):
                row[dest] = _delta_e([ref[k] for k in fields], [r[k] for k in fields])
            output.append(row)
            result.append(row)
        if scan == 0:
            continue
        for mode, key in zip(("OFF", "ON"), DE):
            values = np.asarray([r[key] for r in result])
            summary.append({
                "Scan": scan, "Image": result[0]["Image"], "Level": level,
                "Calibration": mode, "N": len(values),
                "Mean DeltaE00": float(values.mean()),
                "Median DeltaE00": float(np.median(values)),
                "Maximum DeltaE00": float(values.max()),
                "Threshold DeltaE00": threshold,
                "Count within threshold": int((values <= threshold).sum()),
                "Percent within threshold": float((values <= threshold).mean() * 100),
            })
    return output, summary


def read_csv(path):
    with Path(path).open(newline="", encoding="utf-8-sig") as stream:
        return list(csv.DictReader(stream))


def regression_compare(new_rows, prior_rows, *, tolerance=1e-9):
    """Compare previous and new results by source fingerprint, stamp and marker."""
    def keyed(rows):
        out = {}
        for row in rows:
            key = (row["Source SHA256"], row["Stamp"], row["Marker"])
            _require(key not in out, f"Duplicate regression record {key}")
            out[key] = row
        return out
    new = keyed(new_rows)
    old = keyed(prior_rows)
    _require(bool(new) and new.keys() == old.keys(), "Regression sources or sampling identities differ")
    max_diff = 0.0
    for key, r in new.items():
        prior = old[key]
        _require(r["Profile SHA256"] == prior["Profile SHA256"], "Regression calibration profile differs")
        _require(int(r["Pixels"]) == int(prior["Pixels"]), f"Regression pixel count differs: {key}")
        fields = REGRESSION_FIELDS + (("X", "Y") if "X" in r or "X" in prior else ())
        for field in fields:
            diff = abs(float(r[field]) - float(prior[field]))
            _require(np.isfinite(diff) and diff <= tolerance,
                     f"Regression mismatch {key}: {field} difference {diff:.9g}")
            max_diff = max(max_diff, diff)
    return {"records": len(new), "max_absolute_numeric_difference": max_diff,
            "tolerance": tolerance, "status": "PASS"}


def run_repeatability(definition_path, master_path, scan_paths, profile_path, *, baseline_dir=None):
    """Re-register scans and build reports. Does not write anything."""
    definition_path = Path(definition_path)
    definition_digest = sha256_file(definition_path)
    definition = load_target_definition(definition_path)
    _require(sha256_file(definition_path) == definition_digest, "Target definition changed during loading")
    _validate_target(definition)
    master_path = Path(master_path)
    scan_paths = [Path(path) for path in scan_paths]
    _require(bool(scan_paths), "At least one repeat scan required")
    verify_master_file(definition, master_path)
    count = verify_master_geometry(definition)
    calibration, profile_digest = load_standard_profile(profile_path)
    marker_rows, average_rows, sources = [], [], []
    seen_hashes = set()
    for index, path in enumerate([master_path] + scan_paths):
        print(f"Scan {index}: {path.name}", flush=True)
        if index == 0:
            reg = {"status": "CANDIDATE", "scan_size": definition["master"]["size"],
                   "scan_to_master": np.eye(3).tolist()}
        else:
            before = sha256_file(path)
            reg = register_scan(definition, path)
            _require(sha256_file(path) == before, f"Source changed during registration: {path.name}")
            _require(reg["status"] == "CANDIDATE", f"{path.name}: registration requires review {reg['flags']}")
            print(f"  Corner RMS: {reg['corner_rms_px']:.3f} px; rotation: {reg['rotation_degrees']:.4f}°",
                  flush=True)
        rows, averages, info = analyze_scan(definition, path, reg, calibration, profile_digest, index)
        _require(info["sha256"] == (definition["master"]["sha256"] if index == 0 else before),
                 f"Source differs from authenticated or registered image: {path.name}")
        _require(info["sha256"] not in seen_hashes, "Duplicate image acquisition")
        seen_hashes.add(info["sha256"])
        _require(len(rows) == count, "Incomplete marker measurements")
        marker_rows.extend(rows)
        average_rows.extend(averages)
        sources.append(info)
        print(f"  PASS: native RGB16; {len(rows)} markers, {len(averages)} stamp averages", flush=True)
    marker_rows, marker_summary = compare_to_master(marker_rows, "Marker")
    average_rows, average_summary = compare_to_master(average_rows, "Stamp average")
    provenance = {
        "target": definition["target_id"], "target_revision": definition["revision"],
        "target_definition_sha256": definition_digest,
        "profile": calibration.profile_name, "profile_sha256": profile_digest,
        "profile_scanner_info": calibration.scanner_info,
        "profile_reference_set": calibration.reference_set,
        "profile_variant": calibration.correction_variant,
        "images": sources,
        "method": "Native linear RGB16, StampZ gamma16 per selected pixel, "
                  "equal-pixel encoded RGB mean, StampZ OFF and standard ON Lab, "
                  "equal-marker stamp average, DeltaE00 vs master.",
    }
    if baseline_dir is not None:
        base = Path(baseline_dir)
        provenance["regression"] = {
            "markers": regression_compare(marker_rows, read_csv(base / "SEM001_Color_Markers.csv")),
            "averages": regression_compare(average_rows, read_csv(base / "SEM001_Color_Stamp_Averages.csv")),
        }
    return marker_rows, average_rows, marker_summary + average_summary, provenance


def write_reports(output_dir, result):
    """Write a new report directory only after all calculations pass."""
    markers, averages, summary, provenance = result
    out = Path(output_dir)
    out.mkdir(parents=False, exist_ok=False)
    for name, rows in (
        ("SEM001_Color_Markers.csv", markers),
        ("SEM001_Color_Stamp_Averages.csv", averages),
        ("SEM001_Color_Repeatability_Summary.csv", summary),
    ):
        _require(bool(rows), f"Empty {name}")
        fields = list(dict.fromkeys(k for r in rows for k in r))
        with (out / name).open("w", newline="", encoding="utf-8") as stream:
            writer = csv.DictWriter(stream, fieldnames=fields)
            writer.writeheader()
            writer.writerows(rows)
    (out / "SEM001_Color_Provenance.json").write_text(
        json.dumps(provenance, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    return out


def main():
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("definition")
    parser.add_argument("master")
    parser.add_argument("profile")
    parser.add_argument("scans", nargs="+")
    parser.add_argument("--baseline-dir", help="Optional original experimental CSV folder")
    parser.add_argument("--output", help="New output directory (default: timestamped Desktop folder)")
    args = parser.parse_args()
    result = run_repeatability(args.definition, args.master, args.scans, args.profile,
                               baseline_dir=args.baseline_dir)
    output = args.output or (Path.home() / "Desktop" / (
        "SEM001_Integrated_Color_" + datetime.now().strftime("%Y%m%d_%H%M%S")))
    out = write_reports(output, result)
    markers, averages, summary, provenance = result
    for row in summary:
        print(f"Scan {row['Scan']} {row['Level']} {row['Calibration']}: "
              f"mean {row['Mean DeltaE00']:.4f}, max {row['Maximum DeltaE00']:.4f}, "
              f"within {row['Count within threshold']}/{row['N']}")
    if "regression" in provenance:
        for name, check in provenance["regression"].items():
            print(f"PASS: {name} regression, {check['records']} records, "
                  f"max numeric discrepancy {check['max_absolute_numeric_difference']:.3g}")
    print(f"PASS: {len(markers)} marker measurements, {len(averages)} stamp averages")
    print("Results:", out)


if __name__ == "__main__":
    main()
