"""Preserve analytical source pixels and use the Standard Lab pathway."""
from pathlib import Path

import numpy as np


def source_region_rgb(image, mask):
    """Native selected pixels in StampZ's encoded RGB 0..255 convention."""
    mask = np.asarray(mask, dtype=bool).copy()
    alpha = getattr(image, "_stampz_alpha_mask", None)
    if alpha is None and "A" in image.getbands():
        alpha = np.asarray(image.getchannel("A"))
    if alpha is not None:
        alpha = np.asarray(alpha)
        if alpha.shape != mask.shape:
            raise ValueError("Transparency and segmentation shapes differ")
        mask &= alpha == (65535 if alpha.dtype == np.uint16 else 255)
    native = getattr(image, "_stampz_16bit_data", None)
    if native is None:
        rgb = np.asarray(image.convert("RGB"))
        if rgb.shape[:2] != mask.shape:
            raise ValueError("Image and segmentation shapes differ")
        return rgb[mask].astype(np.float64)
    return native_region_rgb(native, mask,
                             getattr(image, "_stampz_16bit_encoding", None))


def native_region_rgb(native, mask, encoding):
    """Convert a temporary copy of selected RGB16 values, not source pixels."""
    native = np.asarray(native)
    mask = np.asarray(mask, dtype=bool)
    if (native.dtype != np.uint16 or native.ndim != 3
            or native.shape[2] not in (3, 4) or native.shape[:2] != mask.shape):
        raise ValueError("Invalid native 16-bit source")
    if encoding not in ("linear", "srgb"):
        raise ValueError("Unknown source RGB16 encoding")
    if native.shape[2] == 4:
        mask = mask & (native[:, :, 3] == 65535)
    rgb = native[:, :, :3][mask].astype(np.float64) / 65535
    if encoding == "linear":
        rgb = np.where(rgb <= 0.0031308, 12.92 * rgb,
                       1.055 * np.power(np.maximum(rgb, 1e-12), 1 / 2.4) - 0.055)
        # Match StampZ's existing 16-bit gamma encoding convention.
        rgb = (np.clip(rgb, 0, 1) * 65535).astype(np.uint16).astype(float) / 65535
    return rgb * 255


def standard_color(rgb):
    """Return source encoded RGB and analytical Lab without RGB round trips."""
    from utils.scanner_calibration import apply_calibration_to_lab_from_rgb

    rgb = tuple(float(v) for v in rgb)
    return rgb, tuple(apply_calibration_to_lab_from_rgb(rgb))


def lab_swatch(lab):
    """Render analytical Lab for display only."""
    from utils.scanner_calibration import lab_to_srgb

    return tuple(np.clip(np.rint(lab_to_srgb(lab)[0] * 255), 0, 255).astype(int))


def rgba16_masked(native, mask):
    """Retain original RGB16 exactly; omitted pixels receive transparent alpha."""
    native = np.asarray(native)
    mask = np.asarray(mask, dtype=bool)
    if (native.dtype != np.uint16 or native.ndim != 3
            or native.shape[2] not in (3, 4) or native.shape[:2] != mask.shape):
        raise ValueError("Invalid RGB16 source or mask")
    if native.shape[2] == 4:
        mask = mask & (native[:, :, 3] == 65535)
    rgba = np.full((*mask.shape, 4), 65535, dtype=np.uint16)
    rgba[:, :, 3] = 0
    rgba[mask, :3] = native[mask, :3]
    rgba[mask, 3] = 65535
    return rgba


def encoding_description(encoding, raw_derived):
    if encoding not in ("linear", "srgb") or type(raw_derived) is not bool:
        raise ValueError("Missing source RGB encoding or RAW provenance")
    if encoding == "linear":
        if not raw_derived:
            raise ValueError("Unsupported linear source without RAW provenance")
        return "StampZ Linear RAW; Encoding=linear; RAW-derived=Yes"
    return "StampZ; Encoding=sRGB; RAW-derived=" + ("Yes" if raw_derived else "No")


def write_segmented_tiff(path, native, mask, encoding, raw_derived, source_path=None):
    """Lossless masked TIFF; explicit encoding and physical resolution if known."""
    import tifffile

    description = encoding_description(encoding, raw_derived)
    rgba = rgba16_masked(native, mask)
    kwargs = {}
    if source_path and Path(source_path).suffix.lower() in (".tif", ".tiff"):
        with tifffile.TiffFile(source_path) as original:
            tags = original.pages[0].tags
            if all(tag in tags for tag in (282, 283, 296)):
                unit = int(tags[296].value)
                if unit in (2, 3):
                    kwargs["resolution"] = (tags[282].value, tags[283].value)
                    kwargs["resolutionunit"] = unit
            # Retain recognized camera decoding provenance, when the source
            # encoding and designation match the exported pixels.
            source_description = str(original.pages[0].description or "")
            fields = {}
            for part in source_description.split(";"):
                if "=" in part:
                    key, val = part.split("=", 1)
                    fields[key.strip().lower()] = val.strip()
            if (encoding == "srgb" and raw_derived
                    and fields.get("source-type") == "camera_raw"
                    and fields.get("transfer") == "libraw_2222_45"
                    and fields.get("original-file")):
                description += ("; Source-Type=camera_raw; Transfer=libraw_2222_45"
                                "; Original-File=" + fields["original-file"])
    tifffile.imwrite(path, rgba, photometric="rgb", extrasamples="UNASSALPHA",
                     metadata=None, description=description, **kwargs)
