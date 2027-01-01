"""Experimental v1 reference-target geometry. No color or database mutation."""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path

import numpy as np

from .alignment_sampling import native_sample_indices


class TargetGeometryError(ValueError):
    """Invalid or unverified reference-target geometry."""


def _require(condition, message):
    if not condition:
        raise TargetGeometryError(message)


def sha256_file(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _size(value):
    _require(isinstance(value, list) and len(value) == 2 and
             all(type(v) is int and v > 0 for v in value), "Invalid dimensions")
    return tuple(value)


def _matrix(value):
    a = np.asarray(value, dtype=float)
    _require(a.shape == (2, 3) and np.isfinite(a).all(), "Invalid 2x3 matrix")
    H = np.vstack((a, [0., 0., 1.]))
    _require(abs(np.linalg.det(H)) > 1e-12, "Singular geometry")
    return H


def validate_definition(d):
    """Validate schema v1; reject unsupported geometry instead of guessing."""
    _require(d.get("schema_version") == 1, "Unsupported target schema")
    _require(isinstance(d.get("target_id"), str) and d["target_id"], "Missing target ID")
    _require(type(d.get("revision")) is int and d["revision"] > 0, "Invalid revision")
    w, h = _size(d["master"]["size"])
    rw, rh = _size(d["reference"]["size"])
    digest = d["master"]["sha256"]
    _require(isinstance(digest, str) and len(digest) == 64 and
             all(c in "0123456789abcdef" for c in digest), "Invalid master SHA256")
    reg = d["registration"]
    _require(reg["dictionary"] == "DICT_4X4_50", "Unsupported marker dictionary")
    ids = reg["marker_ids"]
    _require(len(ids) == 4 and len(set(ids)) == 4 and all(type(i) is int and 0 <= i < 50 for i in ids),
             "Expected four distinct marker IDs")
    _require(set(reg["master_corners"]) == {str(i) for i in ids}, "Incomplete master corners")
    for i in ids:
        pts = np.asarray(reg["master_corners"][str(i)], dtype=float)
        _require(pts.shape == (4, 2) and np.isfinite(pts).all(), "Invalid master marker corners")
        _require(np.all((pts[:, 0] >= 0) & (pts[:, 0] < w) &
                        (pts[:, 1] >= 0) & (pts[:, 1] < h)), "Marker outside master")
        _require(abs(np.linalg.det(np.column_stack((pts[1]-pts[0], pts[3]-pts[0])))) > 1.,
                 "Degenerate master marker")
    preset = reg["preset"]
    _require(preset["method"] == "dark_pixel_density", "Unsupported detection preset")
    _require(0 < preset["resize"] <= 1 and 0 < preset["cutoff"] < 256 and
             0 < preset["fraction"] <= 1, "Invalid density settings")
    for key in ("smoothing", "closing"):
        _require(type(preset[key]) is int and 1 <= preset[key] <= 101 and preset[key] % 2,
                 "Invalid density kernel")
    lim = reg["review_limits"]
    _require(all(np.isfinite(lim[k]) and lim[k] > 0 for k in
                 ("corner_rms_px", "holdout_rms_px", "scale_min", "scale_max", "abs_rotation_degrees"))
             and lim["scale_min"] <= lim["scale_max"], "Invalid review limits")
    sampling = d["sampling"]
    _require(sampling["coordinate_origin"] == "bottom_left", "Unsupported coordinate convention")
    markers = sampling["markers"]
    marker_ids = [m["id"] for m in markers]
    _require(bool(markers) and len(set(marker_ids)) == len(markers), "Duplicate or missing samples")
    for m in markers:
        x, y = m["xy"]
        diam = m["diameter"]
        _require(m["type"] == "circle" and np.isfinite([x, y, diam]).all() and diam > 0 and
                 x-diam/2 >= 0 and x+diam/2 <= rw and y-diam/2 >= 0 and y+diam/2 <= rh,
                 "Invalid reference sample circle")
    stamps = d["stamps"]
    rows, cols = d["grid"]["rows"], d["grid"]["columns"]
    _require(type(rows) is int and type(cols) is int and rows > 0 and cols > 0 and len(stamps) == rows*cols,
             "Invalid grid")
    _require(len({s["id"] for s in stamps}) == len(stamps) and
             {(s["row"],s["column"]) for s in stamps} ==
             {(r,c) for r in range(1,rows+1) for c in range(1,cols+1)}, "Invalid stamp grid positions")
    for s in stamps:
        x0,y0,x1,y1 = s["roi"]
        _require(all(type(v) is int for v in s["roi"]) and
                 0 <= x0 < x1 <= w and 0 <= y0 < y1 <= h, "Invalid stamp ROI")
        _matrix(s["roi_to_reference"])
        _require(set(s["master_samples"]) == set(marker_ids), "Missing master sampling data")
        for m in s["master_samples"].values():
            _require(type(m["pixels"]) is int and m["pixels"] > 0 and
                     len(m["center_xy"]) == 2 and np.isfinite(m["center_xy"]).all(),
                     "Invalid verified master sample")
    return d


def load_target_definition(path):
    with Path(path).open(encoding="utf-8") as stream:
        return validate_definition(json.load(stream))


def verify_master_file(definition, path):
    if sha256_file(path) != definition["master"]["sha256"]:
        raise TargetGeometryError("Master fingerprint does not match target definition")
    return True


def _project(points, H):
    points = np.asarray(points, dtype=float)
    p = np.column_stack((points, np.ones(len(points))))
    q = (H @ p.T).T
    return q[:, :2] / q[:, 2:3]


def _fit_similarity(src, dst):
    x, y = np.asarray(src, dtype=float).T
    a = np.zeros((len(x)*2, 4))
    a[0::2] = np.column_stack((x, -y, np.ones(len(x)), np.zeros(len(x))))
    a[1::2] = np.column_stack((y, x, np.zeros(len(x)), np.ones(len(x))))
    u, v, tx, ty = np.linalg.lstsq(a, np.asarray(dst).ravel(), rcond=None)[0]
    return _matrix([[u,-v,tx],[v,u,ty]])


def registration_from_markers(definition, found, scan_size, *, expected_scale=1.0):
    """Fit scan -> master from four complete marker quadrilaterals."""
    w,h = _size(list(scan_size))
    reg = definition["registration"]
    ids = reg["marker_ids"]
    _require(set(found) == set(ids), "Expected exactly the four target marker IDs")
    ref = {i: np.asarray(reg["master_corners"][str(i)],dtype=float) for i in ids}
    source = {i: np.asarray(found[i],dtype=float) for i in ids}
    for pts in source.values():
        _require(pts.shape == (4,2) and np.isfinite(pts).all(), "Invalid detected corners")
        _require(np.all((pts[:,0]>=0)&(pts[:,0]<w)&(pts[:,1]>=0)&(pts[:,1]<h)),
                 "Detected marker outside scan")
    # Reject reversed or collapsed marker quadrilaterals.
    for i in ids:
        def orientation(p):
            return np.linalg.det(np.column_stack((p[1]-p[0],p[3]-p[0])))
        _require(orientation(source[i])*orientation(ref[i])>0, "Invalid marker orientation")
    src = np.vstack([source[i] for i in ids])
    dst = np.vstack([ref[i] for i in ids])
    H = _fit_similarity(src,dst)
    errors = np.linalg.norm(_project(src,H)-dst,axis=1)
    holdout = {}
    for i in ids:
        keep = [j for j in ids if j!=i]
        test = _fit_similarity(np.vstack([source[j] for j in keep]),np.vstack([ref[j] for j in keep]))
        e = _project(source[i],test)-ref[i]
        holdout[str(i)] = float(np.sqrt(np.mean(np.sum(e*e,axis=1))))
    scale = math.hypot(H[0,0],H[1,0])
    rotation = math.degrees(math.atan2(H[1,0],H[0,0]))
    rms = float(np.sqrt(np.mean(errors**2)))
    lim = reg["review_limits"]
    flags = []
    if rms > lim["corner_rms_px"]: flags.append("corner RMS")
    if max(holdout.values()) > lim["holdout_rms_px"]: flags.append("holdout RMS")
    _require(np.isfinite(expected_scale) and expected_scale > 0, "Invalid expected scale")
    if not lim["scale_min"] <= scale / expected_scale <= lim["scale_max"]: flags.append("scale")
    if abs(rotation) > lim["abs_rotation_degrees"]: flags.append("rotation")
    return {"status":"REVIEW" if flags else "CANDIDATE", "flags":flags,
            "scan_size":[w,h], "scan_to_master":H.tolist(), "scale":scale,
            "rotation_degrees":rotation, "corner_rms_px":rms,
            "max_corner_error_px":float(errors.max()), "holdout_rms_px":holdout}


def register_scan(definition, path):
    """Use the v1 fixed V600 density preset; no fallback or analytical image changes."""
    import cv2
    p = definition["registration"]["preset"]
    gray = cv2.imread(str(path),cv2.IMREAD_GRAYSCALE)
    if gray is None:
        raise TargetGeometryError("Cannot read scan")
    h,w=gray.shape
    dark=np.where(gray<p["cutoff"],255,0).astype(np.uint8)
    density=cv2.resize(dark,None,fx=p["resize"],fy=p["resize"],interpolation=cv2.INTER_AREA)
    avg=cv2.blur(density,(p["smoothing"],p["smoothing"]))
    ink=np.where(avg>=p["fraction"]*255,255,0).astype(np.uint8)
    enhanced=255-cv2.morphologyEx(ink,cv2.MORPH_CLOSE,np.ones((p["closing"],p["closing"]),np.uint8))
    dictionary=cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_4X4_50)
    corners,ids,_=cv2.aruco.ArucoDetector(dictionary).detectMarkers(enhanced)
    actual=[] if ids is None else sorted(int(i) for i in ids.ravel())
    _require(actual==sorted(definition["registration"]["marker_ids"]),
             f"Expected four unique target markers; detected {actual}")
    sy,sx=enhanced.shape[0]/h,enhanced.shape[1]/w
    found={}
    for i,c in zip(ids.ravel(),corners):
        pts=np.asarray(c,dtype=float).reshape(4,2)
        pts[:,0]=(pts[:,0]+.5)/sx-.5
        pts[:,1]=(pts[:,1]+.5)/sy-.5
        found[int(i)]=pts
    return registration_from_markers(definition,found,(w,h))


def sampling_regions(definition, registration):
    """Yield native row/column indices. Review registrations cannot be sampled."""
    _require(registration["status"]=="CANDIDATE","Registration requires review")
    w,h=_size(registration["scan_size"])
    H=np.asarray(registration["scan_to_master"],dtype=float)
    _require(H.shape==(3,3) and np.isfinite(H).all() and
             np.allclose(H[2],[0,0,1]) and abs(np.linalg.det(H))>1e-12,"Invalid scan transformation")
    for s in definition["stamps"]:
        x,y,*_=s["roi"]
        C=np.array([[1.,0.,-x],[0.,1.,-y],[0.,0.,1.]])
        combined=_matrix(s["roi_to_reference"])@C@H
        for m in definition["sampling"]["markers"]:
            mx,my=map(round,m["xy"])
            py=definition["reference"]["size"][1]-my
            rad=m["diameter"]/2
            left,right,top,bottom=int(mx-rad),int(mx+rad),int(py-rad),int(py+rad)
            extent=_project([[left,top],[right,top],[right,bottom],[left,bottom]],np.linalg.inv(combined))
            _require(np.all((extent[:,0]>=0)&(extent[:,0]<w)&(extent[:,1]>=0)&(extent[:,1]<h)),
                     f"Sample clipped: {s['id']} {m['id']}")
            rows,cols=native_sample_indices((h,w),definition["reference"]["size"],combined,
                       (0,0,w,h),m["xy"],(m["diameter"],m["diameter"]),"circle")
            _require(len(rows)>0,f"Empty sample: {s['id']} {m['id']}")
            yield s["id"], m["id"], rows, cols


def verify_master_geometry(definition):
    """Check all frozen master pixel counts/centers using the existing sampler."""
    expected={(s["id"],k):v for s in definition["stamps"] for k,v in s["master_samples"].items()}
    registration={"status":"CANDIDATE","scan_size":definition["master"]["size"],
                  "scan_to_master":np.eye(3).tolist()}
    total=0
    for sid,mid,rows,cols in sampling_regions(definition,registration):
        reference=expected.pop((sid,mid))
        _require(len(rows)==reference["pixels"],f"Master count mismatch: {sid} {mid}")
        _require(np.linalg.norm(np.array([cols.mean(),rows.mean()])-reference["center_xy"])<.01,
                 f"Master center mismatch: {sid} {mid}")
        total+=1
    _require(not expected,"Missing master samples")
    return total


def main():
    import argparse
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("definition")
    p.add_argument("master")
    p.add_argument("--scan")
    args=p.parse_args()
    d=load_target_definition(args.definition)
    verify_master_file(d,args.master)
    count=verify_master_geometry(d)
    print(f"PASS: {d['target_id']} revision {d['revision']}; master fingerprint and {count} sampling regions verified")
    if args.scan:
        reg=register_scan(d,args.scan)
        print(json.dumps(reg,indent=2))
        if reg["status"]!="CANDIDATE":
            raise SystemExit("Registration requires review")
        print("PASS: transferred",sum(1 for _ in sampling_regions(d,reg)),"sampling regions")


if __name__=="__main__":
    main()
