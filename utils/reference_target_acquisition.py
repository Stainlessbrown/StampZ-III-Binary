"""Device-independent scanner acquisition for SEM001; the analytical methods remain shared."""
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path

import numpy as np

from .reference_target_color import (
    RGB, OFF, ON, RAW, _require, _put_triplet, _off_lab, measure_native_pixels,
    validate_native_source, validate_standard_calibration,
)
from .reference_target_geometry import (
    register_scan, registration_from_markers, sampling_regions, sha256_file,
    TargetGeometryError,
)

SCANNER_MODES = {
    "RGB16 — confirmed linear RAW TIFF": (16, "linear"),
    "RGB8 — conventional sRGB TIFF": (8, "srgb"),
    "RGB16 — conventional sRGB TIFF": (16, "srgb"),
}
LINEAR_MODE = next(iter(SCANNER_MODES))


@dataclass(frozen=True)
class ScannerAcquisition:
    mode: str
    dpi: int
    confirmed: bool

    def __post_init__(self):
        _require(self.mode in SCANNER_MODES, "Choose a supported scanner acquisition")
        _require(type(self.dpi) is int and 600 <= self.dpi <= 2400,
                 "Declare the optical acquisition resolution (600–2400 dpi)")
        _require(self.confirmed is True,
                 "Confirm that device, software/version, settings and encoding match the calibration profile")

    @property
    def bit_depth(self):
        return SCANNER_MODES[self.mode][0]

    @property
    def encoding(self):
        return SCANNER_MODES[self.mode][1]


def verify_encoding(acquisition, *, icc_description=None, exif_color_space=None,
                    confirmed_linear=False, uncertain=False, camera_derived=False):
    """Declaration fills absent evidence only; never overrides contradictory evidence."""
    _require(not camera_derived, "Camera-derived TIFFs require a separately validated camera pathway")
    _require(not uncertain, "Ambiguous RAW encoding; use a confirmed acquisition")
    if acquisition.encoding == "linear":
        _require(confirmed_linear and icc_description is None and exif_color_space != 1,
                 "Linear RAW requires confirmation from StampZ and noncontradictory metadata")
        return "confirmed linear RAW metadata"
    _require(not confirmed_linear, "Image metadata indicates linear RAW, not conventional sRGB")
    if icc_description is not None:
        normalized = icc_description.lower().replace(" ", "")
        _require("srgb" in normalized and "linear" not in normalized and
                 "adobe" not in normalized and "p3" not in normalized and "not" not in normalized,
                 f"Embedded color profile is not recognized conventional sRGB: {icc_description}")
    _require(exif_color_space in (None, 1) or
             (exif_color_space == 65535 and icc_description is not None),
             "EXIF color space contradicts or does not verify sRGB")
    return "sRGB ICC/EXIF evidence" if icc_description is not None or exif_color_space == 1 else "user-declared sRGB; no conflicting metadata"


def _tiff_info(page):
    tags = page.tags
    def tag(n, default=None):
        item = tags.get(n)
        return item.value if item is not None else default
    exif = tag(34665, {})
    color_space = exif.get("ColorSpace") if isinstance(exif, dict) else None
    if color_space is None:
        color_space = tag(40961)
    icc = tag(34675)
    icc_description = None
    if icc is not None:
        from PIL import ImageCms
        try:
            profile = ImageCms.ImageCmsProfile(BytesIO(icc))
            icc_description = ImageCms.getProfileDescription(profile).strip()
        except Exception as exc:
            raise ValueError("Unreadable embedded ICC profile") from exc
    _require(int(page.photometric) == 2 and int(page.samplesperpixel) == 3,
             "Expected three-channel RGB TIFF; no grayscale, palette or alpha")
    _require(int(page.compression) in (1, 5, 8, 32946, 32773),
             "Use uncompressed or supported lossless TIFF")
    _require(int(tag(274, 1)) == 1, "TIFF orientation tag must be normal; scan without software rotation")
    # DPI metadata is recorded; the actual card scale is independently checked.
    def rational(value):
        if isinstance(value, (tuple, list)) and len(value) == 2:
            return float(value[0]) / float(value[1]) if value[1] else None
        return float(value) if value is not None else None
    resolution = [rational(tag(282)), rational(tag(283))]
    unit = int(tag(296, 1))
    dpi = [r * (2.54 if unit == 3 else 1) if r is not None and unit in (2, 3) else None for r in resolution]
    return {"make": str(tag(271, "")), "model": str(tag(272, "")), "software": str(tag(305, "")),
            "icc_description": icc_description, "exif_color_space": color_space, "reported_dpi": dpi}


def read_scanner_native(path, acquisition):
    """Strict native TIFF decoding and verification against StampZ's image loader."""
    import tifffile
    from .image_processor import load_image, _is_vuescan_linear_tiff, _is_stampz_linear_raw_tiff, _is_vuescan_raw_uncertain, _read_stampz_camera_tiff_provenance

    _require(Path(path).suffix.lower() in (".tif", ".tiff"), "Use original TIFF acquisitions")
    with tifffile.TiffFile(path) as tf:
        _require(len(tf.pages) == 1, "Use an original single-page scanner TIFF")
        p = tf.pages[0]
        info = _tiff_info(p)
        _require(int(p.bitspersample) == acquisition.bit_depth,
                 "Declared bit depth does not match the TIFF")
        raw = p.asarray()
    expected_dtype = np.uint8 if acquisition.bit_depth == 8 else np.uint16
    _require(raw.dtype == expected_dtype and raw.ndim == 3 and raw.shape[2] == 3,
             "Native RGB array does not match declared bit depth")
    # A non-default resolution tag should agree with the user's declaration.
    for dpi in info["reported_dpi"]:
        if dpi is not None and dpi > 0:
            _require(abs(dpi / acquisition.dpi - 1) <= .02,
                     f"Declared resolution disagrees with TIFF metadata ({dpi:g} dpi)")
    confirmed_linear = _is_vuescan_linear_tiff(path) or _is_stampz_linear_raw_tiff(path)
    evidence = verify_encoding(acquisition, icc_description=info["icc_description"],
                               exif_color_space=info["exif_color_space"], confirmed_linear=confirmed_linear,
                               uncertain=_is_vuescan_raw_uncertain(path),
                               camera_derived=bool(_read_stampz_camera_tiff_provenance(path)))
    h,w = raw.shape[:2]
    source, metadata = load_image(path, display_only=True)
    _require(source.size == (w,h) and getattr(source, "_stampz_alpha_mask", None) is None,
             "StampZ loader dimensions or alpha do not match source")
    if acquisition.encoding == "linear":
        checked = validate_native_source(source, metadata, (w,h))
    elif acquisition.bit_depth == 16:
        checked = getattr(source, "_stampz_16bit_data", None)
        _require(getattr(source, "_stampz_16bit_encoding", None) == "srgb",
                 "StampZ did not preserve encoded RGB16")
    else:
        _require(source.mode == "RGB" and getattr(source, "_stampz_16bit_data", None) is None,
                 "StampZ did not preserve native RGB8")
        checked = np.asarray(source)
    _require(isinstance(checked,np.ndarray) and checked.dtype == expected_dtype and
             checked.shape == raw.shape and np.array_equal(checked,raw),
             "StampZ analytical pixels differ from native TIFF; no silent conversion")
    del checked,source
    info.update(size=[w,h], bit_depth=acquisition.bit_depth, encoding=acquisition.encoding,
                encoding_evidence=evidence, declared_dpi=acquisition.dpi)
    return raw, info


def _density_previews(cv2, gray, factor):
    """Bounded, device-neutral search of dark-pixel density on a disposable preview."""
    kernel = np.ones((5, 5), np.uint8)
    for cutoff in (55, 70, 80, 95, 110, 125, 140, 155, 170):
        dark = np.where(gray < cutoff, 255, 0).astype(np.uint8)
        density = cv2.resize(dark, None, fx=factor, fy=factor, interpolation=cv2.INTER_AREA)
        del dark
        avg = cv2.blur(density, (7, 7))
        for fraction in (.10, .20, .30):
            ink = np.where(avg >= fraction * 255, 255, 0).astype(np.uint8)
            enhanced = 255 - cv2.morphologyEx(ink, cv2.MORPH_CLOSE, kernel)
            yield (f"density cutoff {cutoff}, fraction {fraction:g}, scale {factor:g}", enhanced)


def register_scanner(definition, path, acquisition, raw):
    """Detect on disposable grayscale previews; fit native corners to master coordinates."""
    reviews = []
    # Preserve the exactly validated 1200 dpi linear workflow wherever it works.
    if acquisition.encoding == "linear" and acquisition.dpi == definition["master"]["dpi"]:
        try:
            result = register_scan(definition, path)
        except TargetGeometryError:
            pass
        else:
            result["detection_method"] = "original density preset"
            if result["status"] == "CANDIDATE":
                return result
            reviews.append(result)
    import cv2
    h, w = raw.shape[:2]
    preview = raw if raw.dtype == np.uint8 else (raw >> 8).astype(np.uint8)
    gray = cv2.cvtColor(preview, cv2.COLOR_RGB2GRAY)
    del preview
    expected_scale = definition["master"]["dpi"] / acquisition.dpi
    dictionary = cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_4X4_50)
    detector = cv2.aruco.ArucoDetector(dictionary)
    ids_expected = sorted(definition["registration"]["marker_ids"])
    candidates = []
    attempts = 0
    best_ids = []

    def detect(img, method):
        nonlocal attempts, best_ids
        attempts += 1
        corners, ids, _ = detector.detectMarkers(img)
        actual = [] if ids is None else sorted(int(i) for i in ids.ravel())
        matched = sorted(set(actual) & set(ids_expected))
        if len(matched) > len(best_ids):
            best_ids = matched
        if actual != ids_expected:
            return
        sx, sy = img.shape[1] / w, img.shape[0] / h
        found = {}
        for i, c in zip(ids.ravel(), corners):
            pts = np.asarray(c, dtype=float).reshape(4, 2)
            pts[:, 0] = (pts[:, 0] + .5) / sx - .5
            pts[:, 1] = (pts[:, 1] + .5) / sy - .5
            found[int(i)] = pts
        try:
            result = registration_from_markers(definition, found, (w, h),
                                               expected_scale=expected_scale)
        except TargetGeometryError:
            return
        result["detection_method"] = method
        result["expected_scale"] = expected_scale
        (candidates if result["status"] == "CANDIDATE" else reviews).append(result)

    # First try the existing direct detectors at normalized and native scale.
    factor = min(1.0, .35 * expected_scale)
    for resize in (factor, 1.0):
        resized = gray if resize == 1.0 else cv2.resize(
            gray, None, fx=resize, fy=resize, interpolation=cv2.INTER_AREA)
        lo, hi = np.percentile(resized, (1, 99))
        stretched = np.clip((resized.astype(np.float32)-lo)*255/max(hi-lo,1),0,255).astype(np.uint8)
        clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8,8)).apply(resized)
        for name, img in (("original", resized), ("contrast stretch", stretched),
                          ("local contrast", clahe)):
            detect(img, f"{name}, scale {resize:g}")
        del resized, stretched, clahe, img

    # Dark printed markers on textured card can need density enhancement rather
    # than global contrast. Only registration sees these binary images.
    if not candidates:
        for method, img in _density_previews(cv2, gray, factor):
            detect(img, method)

    if not candidates:
        message = f"No complete four-marker registration within geometric review limits ({attempts} preview attempts)"
        if reviews:
            r = min(reviews, key=lambda x: (max(x["holdout_rms_px"].values()), x["corner_rms_px"]))
            message += (f"; four markers detected, best review: {r['detection_method']}; "
                        f"corner RMS {r['corner_rms_px']:.3f} px, "
                        f"max holdout RMS {max(r['holdout_rms_px'].values()):.3f} px; "
                        f"flags: {', '.join(r['flags'])}")
        else:
            message += f"; best expected marker IDs: {best_ids}"
        _require(False, message)

    candidates.sort(key=lambda r: (max(r["holdout_rms_px"].values()), r["corner_rms_px"]))
    best = candidates[0]
    # Preserve the existing consistency gate across the whole scan.
    probe = np.array([[0,0,1],[w-1,0,1],[0,h-1,1],[w-1,h-1,1]],float).T
    for other in candidates[1:]:
        diff = (np.asarray(best["scan_to_master"])-np.asarray(other["scan_to_master"])) @ probe
        _require(float(np.linalg.norm(diff[:2],axis=0).max()) <= definition["registration"]["review_limits"]["corner_rms_px"],
                 "Registration methods disagree; rescan with clear markers")
    best["candidate_count"] = len(candidates)
    best["preview_attempt_count"] = attempts
    return best


def measure_encoded_pixels(raw, calibration):
    """Encoded native RGB8/16 -> mean RGB 0–255 -> existing OFF and ON Lab."""
    _require(raw.dtype in (np.uint8,np.uint16) and raw.ndim==2 and raw.shape[1]==3 and len(raw)>0,
             "Invalid encoded RGB samples")
    result={"Pixels":len(raw)}
    native=raw.mean(axis=0)
    if raw.dtype==np.uint16:
        _put_triplet(result,("R_encoded16","G_encoded16","B_encoded16"),native)
    rgb=native*(255./65535. if raw.dtype==np.uint16 else 1.)
    _put_triplet(result,RGB,rgb)
    _put_triplet(result,OFF,_off_lab(rgb))
    _put_triplet(result,ON,calibration.apply_to_lab(tuple(rgb)))
    return result


def analyze_scanner(definition,path,acquisition,calibration,profile_sha,index, before):
    validate_standard_calibration(calibration)
    raw,info=read_scanner_native(path,acquisition)
    _require(sha256_file(path)==before,"Source changed during loading")
    registration=register_scanner(definition,path,acquisition,raw)
    _require(sha256_file(path)==before,"Source changed during registration")
    _require(registration["status"]=="CANDIDATE",f"{Path(path).name}: registration requires review {registration['flags']}")
    common={"Image":Path(path).name,"Scan":index,"Source SHA256":before,
            "Bit depth":acquisition.bit_depth,"Source encoding":acquisition.encoding,"Analysis encoding":"sRGB",
            "Profile":calibration.profile_name,"Profile SHA256":profile_sha,
            "Reference set":calibration.reference_set,"Correction variant":calibration.correction_variant,
            "Target":definition["target_id"],"Target revision":definition["revision"]}
    markers=[];groups={}
    measure=measure_native_pixels if acquisition.encoding=="linear" else measure_encoded_pixels
    for sid,mid,rr,cc in sampling_regions(definition,registration):
        row={**common,"Stamp":sid,"Marker":mid,"X":float(cc.mean()),"Y":float(rr.mean()),
             **measure(raw[rr,cc,:3].copy(),calibration)}
        markers.append(row);groups.setdefault(sid,[]).append(row)
    expected={(s["id"],m["id"]) for s in definition["stamps"] for m in definition["sampling"]["markers"]}
    _require(len(markers)==len(expected) and {(r["Stamp"],r["Marker"]) for r in markers}==expected,
             "Incomplete or duplicate scanner sample regions")
    averages=[]
    for sid,rows in groups.items():
        result={**common,"Stamp":sid,"Marker":"AVG","Pixels":sum(r["Pixels"] for r in rows)}
        triplets=[RGB,OFF,ON]
        if acquisition.encoding=="linear":
            triplets.insert(0,RAW)
        elif acquisition.bit_depth==16:
            triplets.insert(0,("R_encoded16","G_encoded16","B_encoded16"))
        for keys in triplets:
            _put_triplet(result,keys,np.mean([[r[k] for k in keys] for r in rows],axis=0))
        averages.append(result)
    info.update(image=Path(path).name,sha256=before,registration=registration)
    return markers,averages,info
