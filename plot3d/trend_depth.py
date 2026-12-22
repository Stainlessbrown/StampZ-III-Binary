"""View-relative depth assistance for ordinary Cartesian data markers."""
import numpy as np

from .pair_geometry import visible_linear_trend_axis

MODES = ("Off", "Fade far side", "Fade near side")


def depth_plane(ax):
    """Return origin and normal in the scaled plotting box, or None end-on."""
    a, b = visible_linear_trend_axis(ax)
    spans = np.diff([ax.get_xlim(), ax.get_ylim(), ax.get_zlim()], axis=1).ravel()
    aspect = np.asarray(ax.get_box_aspect(), float)
    if not np.isfinite(spans).all() or np.any(spans == 0):
        raise ValueError("Invalid plot ranges.")
    scale = aspect / spans
    axis = (np.asarray(b.center) - np.asarray(a.center)) * scale
    axis /= np.linalg.norm(axis)
    elev, azim = np.radians([ax.elev, ax.azim])
    eye = np.array([np.cos(elev)*np.cos(azim),
                    np.cos(elev)*np.sin(azim), np.sin(elev)])
    radial = eye - (eye @ axis)*axis
    length = np.linalg.norm(radial)
    if length < 1e-6:
        return None
    return np.asarray(a.center), scale, radial / length


def _set_fade(artist, fade, opacity):
    # Restore the original alpha, including None, when no fade is wanted.
    if fade:
        base = artist._stampz_base_alpha
        target = opacity * (1.0 if base is None else base)
        if getattr(artist, "_stampz_faded", False) and artist.get_alpha() == target:
            return
        artist.set_alpha(target)
        artist._stampz_faded = True
    elif getattr(artist, "_stampz_faded", False):
        artist.set_alpha(artist._stampz_base_alpha)
        artist._stampz_faded = False


def apply_trend_depth(ax, mode, opacity):
    """Update marker alpha before rendering; never move or resize anything."""
    if mode not in MODES or not np.isfinite(opacity) or not 0.1 <= opacity <= 1:
        raise ValueError("Invalid depth assist settings.")
    if ax is None:
        return ""
    plane = None
    status = ""
    if mode != "Off":
        if not hasattr(ax, "get_zlim"):
            status = "Cartesian 3D only."
        else:
            try:
                plane = depth_plane(ax)
                if plane is None:
                    status = "End-on view: depth assist suspended."
            except ValueError:
                status = "Enable Linear Equation in Trend Lines."
    for artist in (*ax.collections, *ax.lines):
        point = getattr(artist, "_stampz_depth_position", None)
        if point is None:
            continue
        fade = False
        if plane is not None:
            origin, scale, normal = plane
            signed = ((point - origin) * scale) @ normal
            tol = 1e-10
            fade = ((mode == "Fade near side" and signed > tol) or
                    (mode == "Fade far side" and signed < -tol))
        _set_fade(artist, fade, opacity)
    return status
