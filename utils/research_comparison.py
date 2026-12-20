"""Single-pass comparative research export from frozen Results measurements.

The standard Lab values are read from the analytical snapshot. OFF values
use the same uncalibrated conversion as the Results manager. Neither
sampling nor scanner-calibration state is changed.
"""

import csv
import os
import tempfile
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np


LEGACY_FIELDS = (
    "DataID", "Group", "Sample", "Pixels",
    "R", "G", "B", "L*_OFF", "a*_OFF", "b*_OFF",
    "L*_ON", "a*_ON", "b*_ON",
    "X", "Y", "Source image", "Source SHA256",
    "Comparison profile", "Profile created", "Correction variant",
    "Reference set", "Sampling bit depth", "Analysis ID", "Analysis UTC",
)

FIELDS = LEGACY_FIELDS[:13] + (
    "L*_PRED", "a*_PRED", "b*_PRED", "Predictive model", "Predictive status",
) + LEGACY_FIELDS[13:]


def _uncalibrated_lab(rgb_rows):
    from utils.scanner_calibration import srgb_to_lab

    rgb = np.asarray(rgb_rows, dtype=np.float64).reshape(-1, 3)
    return srgb_to_lab(rgb / 255.0)


def build_comparison_rows(snapshot, dataid, *, predictive_device=None):
    """Return marker rows and group-average rows with OFF/ON Lab side by side."""
    metadata = snapshot.get("metadata") or {}
    calibration = metadata.get("calibration") or {}
    if not calibration.get("enabled"):
        raise ValueError(
            "Open Results with Standard calibration ON to export paired OFF and ON measurements."
        )
    if str(calibration.get("correction_variant") or "").lower() != "standard":
        raise ValueError("Select the Standard calibration variant for this comparison.")
    if not calibration.get("profile_name"):
        raise ValueError("The Results session has no identified calibration profile.")
    if not dataid:
        raise ValueError("A DataID is required.")

    common = {
        "Source image": os.path.basename(metadata.get("source_image") or ""),
        "Source SHA256": metadata.get("source_sha256"),
        "Comparison profile": calibration["profile_name"],
        "Profile created": calibration.get("created_date"),
        "Correction variant": calibration.get("correction_variant"),
        "Reference set": calibration.get("reference_set"),
        "Sampling bit depth": metadata.get("sampling_bit_depth"),
        "Analysis ID": snapshot["analysis_id"],
        "Analysis UTC": snapshot["saved_at_utc"],
    }

    def make_row(group, sample, pixels, rgb, off, on, position=(None, None)):
        group_dataid = dataid
        if group == "paper" and not group_dataid.endswith("-p"):
            group_dataid += "-p"
        rgb = tuple(float(v) for v in rgb)
        off = tuple(float(v) for v in off)
        on = tuple(float(v) for v in on)
        for values in (rgb, off, on):
            if len(values) != 3 or not np.isfinite(values).all():
                raise ValueError("Invalid comparative RGB or Lab measurement.")
        from utils.research_predictive import predict_ink_lab
        prediction, model_id, status = predict_ink_lab(
            off, group, device=predictive_device
        )
        values = prediction if prediction is not None else (None, None, None)
        return {
            **common,
            "DataID": group_dataid,
            "Group": group,
            "Sample": sample,
            "Pixels": pixels,
            "R": rgb[0], "G": rgb[1], "B": rgb[2],
            "L*_OFF": off[0], "a*_OFF": off[1], "b*_OFF": off[2],
            "L*_ON": on[0], "a*_ON": on[1], "b*_ON": on[2],
            "L*_PRED": values[0], "a*_PRED": values[1], "b*_PRED": values[2],
            "Predictive model": model_id, "Predictive status": status,
            "X": position[0], "Y": position[1],
        }

    rows = []
    for group in ("ink", "paper"):
        samples = snapshot.get(f"{group}_samples") or []
        if not samples:
            continue
        average = snapshot.get(f"{group}_average")
        if average is None:
            raise ValueError(f"Missing {group} average.")
        off_labs = np.asarray(
            _uncalibrated_lab([s["rgb"] for s in samples]), dtype=np.float64
        )
        if off_labs.shape != (len(samples), 3):
            raise ValueError("Unexpected OFF Lab array shape.")
        for sample, off in zip(samples, off_labs):
            rows.append(make_row(
                group, sample["index"], sample.get("sampled_pixel_count"),
                sample["rgb"], off, sample["lab"], sample["position"],
            ))
        # Match Results' equal-marker average, not a pixel-weighted mean
        # or a conversion of the group's averaged RGB.
        off_average = tuple(
            sum(float(lab[i]) for lab in off_labs) / len(samples)
            for i in range(3)
        )
        rows.append(make_row(
            group, "AVG", average.get("sampled_pixel_count"),
            average["rgb"], off_average, average["lab"],
        ))

    if not rows:
        raise ValueError("No enabled markers to export.")
    return rows


def _row_signature(row):
    """Compare exported evidence, excluding the newly generated export IDs."""
    return tuple(
        "" if row.get(field) is None else str(row[field])
        for field in FIELDS
        if field not in ("Analysis ID", "Analysis UTC")
    )


def write_comparison_csv(path, rows, *, append=False):
    """Create or append a compatible CSV atomically.

    Returns (added_rows, total_rows). An identical complete analysis
    already in the collection is not written a second time.
    """
    target = Path(path)
    rows = list(rows)
    if not rows:
        raise ValueError("No research rows to write.")
    existing = []
    original_stat = None
    if append:
        original_stat = target.stat()
        with target.open(newline="", encoding="utf-8-sig") as handle:
            reader = csv.DictReader(handle)
            headers = tuple(reader.fieldnames or ())
            if headers not in (FIELDS, LEGACY_FIELDS):
                raise ValueError(
                    "This CSV does not have the expected research columns. "
                    "Choose a compatible collection or create a new one."
                )
            existing = list(reader)
        if any(None in row or any(v is None for v in row.values())
               or not row["Analysis ID"] for row in existing):
            raise ValueError("The existing research CSV contains incomplete rows.")
        # Exact recognized baseline format only: retain every historical
        # value and leave the new prediction columns unknown.
        if headers == LEGACY_FIELDS:
            for row in existing:
                for field in FIELDS:
                    row.setdefault(field, "")

        analyses = defaultdict(list)
        for row in existing:
            analyses[row["Analysis ID"]].append(row)
        proposed = Counter(_row_signature(row) for row in rows)
        if any(Counter(_row_signature(row) for row in group) == proposed
               for group in analyses.values()):
            return 0, len(existing)
    elif target.exists():
        raise FileExistsError("That file already exists. Choose Append to use it.")

    temporary_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", newline="", encoding="utf-8-sig",
            dir=target.parent, prefix=f".{target.name}.", suffix=".tmp",
            delete=False,
        ) as handle:
            temporary_path = Path(handle.name)
            writer = csv.DictWriter(handle, fieldnames=FIELDS)
            writer.writeheader()
            writer.writerows(existing)
            writer.writerows(rows)

        if append:
            current = target.stat()
            identity = lambda stat: (stat.st_ino, stat.st_size, stat.st_mtime_ns)
            if identity(current) != identity(original_stat):
                raise RuntimeError("Research CSV changed during export. Nothing was written.")
        elif target.exists():
            raise FileExistsError("That file now exists. Choose Append to use it.")

        os.replace(temporary_path, target)
        return len(rows), len(existing) + len(rows)
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)
