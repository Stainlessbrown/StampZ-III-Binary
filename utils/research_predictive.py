"""Frozen, experimental Semeuse predictive correction for research export only.

This is not part of Standard calibration. It predicts CR30-equivalent Lab
from uncalibrated device Lab for V600 and R50 historical ink samples.
"""

import json
from functools import lru_cache
from pathlib import Path

import numpy as np


@lru_cache(maxsize=1)
def _load_model():
    path = Path(__file__).with_name("research_predictive_model_001.json")
    with path.open(encoding="utf-8") as handle:
        model = json.load(handle)
    if model.get("model_type") != "quadratic_ridge_residual_from_off_lab":
        raise ValueError("Unknown research predictive model format.")
    return model


def predict_ink_lab(off_lab, group, *, device=None):
    """Return (prediction or None, model ID or blank, status).

    The device must be explicitly associated with the selected calibration
    profile. The profile's human-readable name never determines the model.
    Outside-hull outputs are flagged as extrapolation, never represented
    as verified improvements. The model was trained on specimen averages.
    """
    if group != "ink":
        return None, "", "Not trained for paper"
    if device not in ("V600", "R50"):
        return None, "", "No model for this profile"
    model = _load_model()
    parameters = model["devices"].get(device)
    if parameters is None:
        return None, "", "No model for this device"

    raw = np.asarray(off_lab, dtype=np.float64)
    if raw.shape != (3,) or not np.isfinite(raw).all():
        raise ValueError("Invalid uncalibrated Lab for research prediction.")
    x, y, z = (
        (raw - np.asarray(model["feature_offset"], dtype=np.float64))
        / np.asarray(model["feature_scale"], dtype=np.float64)
    )
    features = np.array([1, x, y, z, x*x, y*y, z*z, x*y, x*z, y*z])
    coefficients = np.asarray(parameters["coefficients"], dtype=np.float64)
    if coefficients.shape != (10, 3):
        raise ValueError("Invalid frozen predictive coefficients.")
    predicted = raw + features @ coefficients

    model_id = f"{model['model_id']}:{device}"
    if not np.isfinite(predicted).all() or not 0 <= predicted[0] <= 100:
        return None, model_id, "Invalid predicted Lab; omitted"
    hull = np.asarray(parameters["hull_equations"], dtype=np.float64)
    outside = np.any(hull[:, :3] @ [x, y, z] + hull[:, 3] > 1e-8)
    status = "Outside training hull (extrapolation)" if outside else "Inside training hull (experimental)"
    return tuple(float(v) for v in predicted), model_id, status
