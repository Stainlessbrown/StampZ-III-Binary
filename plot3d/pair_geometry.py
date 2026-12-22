"""Geometry for pair-centered camera navigation, in existing plot units."""
from dataclasses import dataclass
import numpy as np


@dataclass(frozen=True)
class ViewObject:
    label: str
    center: tuple
    extent: tuple  # maximum offset of rendered object in each axis


def _unit(v):
    v = np.asarray(v, dtype=float)
    norm = np.linalg.norm(v)
    if v.shape != (3,) or not np.isfinite(v).all() or norm < 1e-12:
        raise ValueError("Select two objects with distinct, finite centers.")
    return v / norm


def visible_linear_trend_axis(ax):
    """Use the endpoints of the actual rendered Cartesian linear trend."""
    lines = [line for line in ax.lines
             if line.get_visible() and line.get_label() == "Linear Trendline"
             and hasattr(line, "get_data_3d")]
    if len(lines) != 1:
        raise ValueError("Show one Linear Trendline in Cartesian 3D view.")
    points = np.asarray(lines[0].get_data_3d(), dtype=float).T
    if (points.ndim != 2 or points.shape[1] != 3 or len(points) < 2
            or not np.isfinite(points).all()):
        raise ValueError("Linear trendline has insufficient finite geometry.")
    start, end = points[0], points[-1]
    direction = end - start
    length = np.linalg.norm(direction)
    if length < 1e-12:
        raise ValueError("Linear trendline has coincident endpoints.")
    axis = direction / length
    relative = points - start
    residuals = relative - np.outer(relative @ axis, axis)
    if np.max(np.linalg.norm(residuals, axis=1)) > 1e-8 * length:
        raise ValueError("The displayed trendline is not straight.")
    # Prevent a sign flip in a refit from reversing the orbit convention.
    if direction[np.argmax(np.abs(direction))] < 0:
        start, end = end, start
    return (ViewObject("Linear trend start", tuple(start), (0.,) * 3),
            ViewObject("Linear trend end", tuple(end), (0.,) * 3))


def pair_limits(a, b, margin=1.12):
    """Cubic limits centered exactly on the midpoint, enclosing both objects."""
    ac, bc = np.asarray(a.center, float), np.asarray(b.center, float)
    _unit(bc - ac)
    ae, be = np.asarray(a.extent, float), np.asarray(b.extent, float)
    if (ae.shape != (3,) or be.shape != (3,) or
            not np.isfinite([ae, be]).all() or np.any(ae < 0) or np.any(be < 0)):
        raise ValueError("Object bounds unavailable.")
    mid = (ac + bc) / 2
    half = float(max(np.max(abs(ac - mid) + ae),
                     np.max(abs(bc - mid) + be))) * margin
    return tuple((float(x - half), float(x + half)) for x in mid)


def _pair_basis(a, b, limits, box_aspect):
    spans = np.diff(np.asarray(limits, float), axis=1).ravel()
    aspect = np.asarray(box_aspect, float)
    if (not np.isfinite(spans).all() or np.any(spans <= 0) or
            not np.isfinite(aspect).all() or np.any(aspect <= 0)):
        raise ValueError("Invalid plotting ranges.")
    axis = _unit((np.asarray(b.center) - np.asarray(a.center)) * aspect / spans)
    ref = np.array([0., 0., 1.])
    if abs(axis @ ref) > .95:
        ref = np.array([0., 1., 0.])
    side = _unit(ref - (ref @ axis) * axis)
    return axis, side, np.cross(axis, side)


def _camera_basis(elev, azim):
    direction = np.array([np.cos(elev)*np.cos(azim),
                          np.cos(elev)*np.sin(azim), np.sin(elev)])
    right = np.array([-np.sin(azim), np.cos(azim), 0.])
    up = np.cross(direction, right)
    return direction, right, up


def pair_camera(a, b, limits, box_aspect, mode, angle=0, inclination=90):
    """Camera pose relative to the pair axis, in Matplotlib's scaled box.

    Inclination 0° looks along the axis, 90° looks across it, and 180°
    looks from the other end. Orbit changes the azimuth around that axis
    while retaining inclination. The projected A–B line stays horizontal;
    at the end-on views this means rotating the camera roll only.
    """
    axis, side, cross = _pair_basis(a, b, limits, box_aspect)
    if mode == "along":
        inclination = 0
    elif mode != "orbit":
        raise ValueError("Unknown pair view.")
    if not np.isfinite([inclination, angle]).all() or not 0 <= inclination <= 180:
        raise ValueError("Inclination must be between 0 and 180 degrees.")
    theta = np.radians(float(angle))
    phi = np.radians(float(inclination))
    radial = np.cos(theta)*side + np.sin(theta)*cross
    direction = _unit(np.cos(phi)*axis + np.sin(phi)*radial)
    # Right is proportional to the projected axis. The analytic limit
    # avoids dividing by sin(phi) and preserves a defined roll at 0 and 180.
    screen_right = _unit(np.sin(phi)*axis - np.cos(phi)*radial)
    horizontal = np.hypot(*direction[:2])
    elev = np.arctan2(direction[2], horizontal)
    azim = np.arctan2(direction[1], direction[0])
    if horizontal < 1e-10:
        # Matplotlib obtains its basis by subtracting the box center from
        # the eye position; at an exact pole, rounding makes azimuth
        # ambiguous. A sub-nanoradian-scale tilt fixes the basis.
        azim = 0.
        elev = np.copysign(np.pi/2 - 1e-9, direction[2])
    _, right, up = _camera_basis(elev, azim)
    roll = -np.degrees(np.arctan2(screen_right @ up, screen_right @ right))
    return float(np.degrees(elev)), float(np.degrees(azim)), float(roll)


def pair_angles_from_camera(a, b, limits, box_aspect, elev, azim, roll):
    """Convert a free camera pose into pair inclination and orbit."""
    axis, side, cross = _pair_basis(a, b, limits, box_aspect)
    direction, right, up = _camera_basis(np.radians(elev), np.radians(azim))
    axial = float(np.clip(direction @ axis, -1, 1))
    radial = direction - axial*axis
    length = np.linalg.norm(radial)
    inclination = float(np.degrees(np.arctan2(length, axial)))
    if length < 1e-8:
        # At an end-on pose, roll determines the otherwise ambiguous orbit.
        r = np.radians(roll)
        screen_right = np.cos(r)*right - np.sin(r)*up
        radial = -np.sign(axial)*screen_right
    orbit = float(np.degrees(np.arctan2(radial @ cross, radial @ side)) % 360)
    return inclination, orbit
