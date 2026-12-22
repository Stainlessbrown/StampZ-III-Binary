"""Camera aspect policy in the plot's existing coordinate units."""
import math


def aspect_limits(limits, mode):
    """Return adjusted limits and physical box dimensions.

    Cubic pads shorter dimensions about their existing centers.
    Proportional keeps independent ranges with equal scale per unit.
    Stretch intentionally allows unequal scale per unit.
    """
    limits = tuple(tuple(map(float, pair)) for pair in limits)
    spans = tuple(hi - lo for lo, hi in limits)
    if len(spans) != 3 or any(not math.isfinite(v) or v <= 0 for v in spans):
        raise ValueError("Three finite positive axis spans required")
    if mode == "Cubic":
        half = max(spans) / 2
        limits = tuple(((lo + hi) / 2 - half, (lo + hi) / 2 + half)
                       for lo, hi in limits)
        return limits, (1., 1., 1.)
    if mode == "Proportional":
        return limits, tuple(v / max(spans) for v in spans)
    if mode == "Stretch to fit":
        return limits, (1., 1., 1.)
    raise ValueError(f"Unknown aspect mode: {mode}")
