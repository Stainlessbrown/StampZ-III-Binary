"""Experimental color-reference masks for segmentation, not analytical Lab."""
import numpy as np


def cancellation_distance_masks(d_cancel, d_protected, max_distance, margin):
    """Candidate if near cancel AND strictly closer to it than protected colors.

    The second mask marks near-cancel pixels withheld for protection/ambiguity.
    No pixel is removed solely because it is dark.
    """
    dc = np.asarray(d_cancel)
    dp = np.asarray(d_protected)
    if dc.shape != dp.shape:
        raise ValueError("Distance arrays must have matching shapes")
    if not np.isfinite(max_distance) or max_distance < 0:
        raise ValueError("Cancellation distance must be nonnegative and finite")
    if not np.isfinite(margin) or margin < 0:
        raise ValueError("Protection margin must be nonnegative and finite")
    near = np.isfinite(dc) & np.isfinite(dp) & (dc <= max_distance)
    gap = dp - dc
    selected = near & (gap > 0) & (gap >= margin)
    return selected, near & ~selected


def reference_cancellation_masks(rgb, eligible, cancel_rgb, protected_rgbs,
                                 max_distance=12.0, margin=3.0):
    """Score display-grid RGB pixels using CIEDE2000 in an sRGB Lab proxy.

    References are RGB (0..255) from the same unmodified segmentation image.
    Analytical/native RGB values are never changed by this operation.
    """
    from skimage.color import rgb2lab, deltaE_ciede2000

    rgb = np.asarray(rgb)
    eligible = np.asarray(eligible, dtype=bool)
    if rgb.ndim != 3 or rgb.shape[-1] != 3 or eligible.shape != rgb.shape[:2]:
        raise ValueError("Image and eligibility mask shapes do not match")
    protected = np.asarray(protected_rgbs, dtype=np.float64)
    cancel = np.asarray(cancel_rgb, dtype=np.float64)
    if protected.ndim != 2 or protected.shape[1] != 3 or not len(protected):
        raise ValueError("At least one protected color reference is required")
    if cancel.shape != (3,):
        raise ValueError("Cancellation reference must be RGB")
    refs = np.vstack((cancel, protected))
    if not np.isfinite(refs).all() or (refs < 0).any() or (refs > 255).any():
        raise ValueError("References must be finite RGB values from 0 to 255")
    # Validate even when the eligible mask is empty.
    cancellation_distance_masks(np.empty(0), np.empty(0), max_distance, margin)
    lab_refs = rgb2lab((refs / 255.0).reshape(-1, 1, 3)).reshape(-1, 3)
    selected = np.zeros(eligible.size, dtype=bool)
    withheld = np.zeros_like(selected)
    indices = np.flatnonzero(eligible.ravel())
    flat = rgb.reshape(-1, 3)
    # Limit temporary Lab and distance arrays on high-resolution scans.
    for start in range(0, len(indices), 100_000):
        idx = indices[start:start + 100_000]
        samples = rgb2lab(
            (flat[idx].astype(np.float64) / 255.0).reshape(-1, 1, 3)
        ).reshape(-1, 3)
        dc = deltaE_ciede2000(samples, np.broadcast_to(lab_refs[0], samples.shape))
        dp = np.full(len(idx), np.inf)
        for anchor in lab_refs[1:]:
            dp = np.minimum(dp, deltaE_ciede2000(samples, np.broadcast_to(anchor, samples.shape)))
        selected[idx], withheld[idx] = cancellation_distance_masks(
            dc, dp, max_distance, margin
        )
    return selected.reshape(eligible.shape), withheld.reshape(eligible.shape)
