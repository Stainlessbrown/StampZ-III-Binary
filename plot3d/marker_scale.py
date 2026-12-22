"""Screen-space scaling for explicitly registered data markers."""
import math
import numpy as np
from matplotlib.collections import PathCollection
from matplotlib.lines import Line2D


def _factor(percent):
    factor = float(percent) / 100.0
    if not math.isfinite(factor) or not 0.5 <= factor <= 2.0:
        raise ValueError("Marker scale must be between 50 and 200 percent.")
    return factor


def _resize(artist, base_area, factor):
    if isinstance(artist, PathCollection):
        # Scatter sizes are areas in points squared, not diameters.
        artist.set_sizes([base_area * factor ** 2])
    elif isinstance(artist, Line2D):
        artist.set_markersize(math.sqrt(base_area) * factor)
    else:
        raise TypeError("Unsupported data marker artist.")


def register_data_marker(artist, base_area, percent=100, depth_position=None):
    """Tag the actual measurement marker, not overlays, then size it."""
    factor = _factor(percent)
    base_area = float(base_area)
    if not math.isfinite(base_area) or base_area <= 0:
        raise ValueError("Base marker area must be finite and positive.")
    _resize(artist, base_area, factor)
    artist._stampz_base_marker_area = base_area
    if depth_position is not None:
        position = np.asarray(depth_position, float)
        if position.shape == (3,) and np.isfinite(position).all():
            artist._stampz_depth_position = position
            artist._stampz_base_alpha = artist.get_alpha()
    return artist


def apply_marker_scale(ax, percent):
    """Resize only live, registered markers; leave camera and limits alone."""
    factor = _factor(percent)
    if ax is None:
        return
    for artist in (*ax.collections, *ax.lines):
        base_area = getattr(artist, "_stampz_base_marker_area", None)
        if base_area is not None:
            _resize(artist, base_area, factor)
