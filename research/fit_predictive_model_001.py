"""Reproduce frozen Model 001 from its original A-AD ODS training workbook.

Requires NumPy and SciPy. Never runs in the StampZ Results workflow.
Usage: python research/fit_predictive_model_001.py INPUT.ods NEW_MODEL.json
"""
import argparse
import hashlib
import json
import math
import re
import zipfile
import xml.etree.ElementTree as E
from pathlib import Path

import numpy as np
from scipy.spatial import ConvexHull


def read_training_data(p):
    root=E.fromstring(zipfile.ZipFile(p).read('content.xml'))
    ns={'t':'urn:oasis:names:tc:opendocument:xmlns:table:1.0','o':'urn:oasis:names:tc:opendocument:xmlns:office:1.0'};T='{'+ns['t']+'}';O='{'+ns['o']+'}'
    data={}
    for s in root.findall('.//t:table',ns):
     if s.get(T+'name')!='A-AD':continue
     for row in s.findall('t:table-row',ns):
      v=[]
      for c in row.findall('t:table-cell',ns):v.extend([c.get(O+'value') or ' '.join(c.itertext()).strip()]*min(30,int(c.get(T+'number-columns-repeated','1'))))
      if len(v)>19 and v[3] and v[3]!='DataID':
       id=v[3]; m=re.match(r'^([A-Z]+\d+)[_ ]',id);assert m,id
       device='R50' if 'R50' in id else 'V600' if 'V600' in id else 'CR30' if 'CR30' in id.upper() else None
       mode='off' if 'nocal' in id.lower() else 'on'
       assert device is not None,id
       k=(device,mode);d=data.setdefault(m.group(1),{});assert k not in d,id;d[k]=list(map(float,v[17:20]))
    assert len(data)==120 and all(len(d)==5 for d in data.values())
    return data

def de(x,y):
 L1,a1,b1=x; L2,a2,b2=y
 C1=math.hypot(a1,b1);C2=math.hypot(a2,b2);C=(C1+C2)/2
 G=.5*(1-math.sqrt(C**7/(C**7+25**7)));a1*=1+G;a2*=1+G
 c1=math.hypot(a1,b1);c2=math.hypot(a2,b2)
 h1=math.degrees(math.atan2(b1,a1))%360;h2=math.degrees(math.atan2(b2,a2))%360
 dl=L2-L1;dc=c2-c1;dh=h2-h1
 if c1*c2==0:dh=0
 elif dh>180:dh-=360
 elif dh< -180:dh+=360
 dH=2*math.sqrt(c1*c2)*math.sin(math.radians(dh/2));l=(L1+L2)/2;c=(c1+c2)/2
 if c1*c2==0:h=h1+h2
 elif abs(h1-h2)<=180:h=(h1+h2)/2
 elif h1+h2<360:h=(h1+h2+360)/2
 else:h=(h1+h2-360)/2
 T=1-.17*math.cos(math.radians(h-30))+.24*math.cos(math.radians(2*h))+.32*math.cos(math.radians(3*h+6))-.2*math.cos(math.radians(4*h-63))
 Sl=1+.015*(l-50)**2/math.sqrt(20+(l-50)**2);Sc=1+.045*c;Sh=1+.015*c*T
 Rt=-2*math.sqrt(c**7/(c**7+25**7))*math.sin(math.radians(60*math.exp(-((h-275)/25)**2)))
 return math.sqrt((dl/Sl)**2+(dc/Sc)**2+(dH/Sh)**2+Rt*(dc/Sc)*(dH/Sh))
def feat(x,quad=True,scaled=True):
 if scaled:x=(x-np.array([50,0,0]))/30
 a,b,c=x.T
 vals=[np.ones(len(a)),a,b,c]
 if quad:vals.extend([a*a,b*b,c*c,a*b,a*c,b*c])
 return np.column_stack(vals)
def fit(x,y,alpha,quad,resid,scaled):
 F=feat(x,quad,scaled);P=np.eye(F.shape[1])*alpha;P[0,0]=0
 return np.linalg.solve(F.T@F+P,F.T@(y-x if resid else y))
def pred(x,B,quad,resid,scaled):return feat(x,quad,scaled)@B+(x if resid else 0)
def err(x,y):return np.array([de(a,b) for a,b in zip(x,y)])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workbook", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    p = args.workbook
    expected_sha256 = "adad28d4d5547304e4ad4a52efcab465e312399af2ae36bfdc6c49bf79b4df00"
    if hashlib.sha256(p.read_bytes()).hexdigest() != expected_sha256:
        raise ValueError("Model 001 requires its exact frozen training workbook; use a new model ID for other data.")
    data = read_training_data(p)
    groups = np.array([re.sub(r"\d+$", "", a) for a in data])
    assert len(set(groups)) == 30
    Y = np.array([d["CR30", "on"] for d in data.values()])
    model = {
        "model_id": "semeuse-quad-off-001-20261220",
        "model_type": "quadratic_ridge_residual_from_off_lab",
        "training_workbook": p.name,
        "training_sha256": hashlib.sha256(p.read_bytes()).hexdigest(),
        "training_sheet": "A-AD",
        "specimens": list(data),
        "training_count": len(data),
        "group_count": len(set(groups)),
        "features": ["1", "x", "y", "z", "x^2", "y^2", "z^2", "xy", "xz", "yz"],
        "feature_offset": [50, 0, 0],
        "feature_scale": [30, 30, 30],
        "ridge_alpha": 2,
        "intercept_penalized": False,
        "target": "CR30 Lab minus uncalibrated device Lab",
        "training_sampling": "specimen averaged ink measurements; no paper or Canon training",
        "evaluation": "leave-one-letter-group-out; 30 groups, four held-out stamps per fold; independent validation pending",
        "devices": {},
    }
    for dev in ("V600", "R50"):
        X = np.array([d[dev, "off"] for d in data.values()])
        S = np.array([d[dev, "on"] for d in data.values()])
        P = Y.copy()
        for g in set(groups):
            train = groups != g
            B = fit(X[train], Y[train], 2, True, True, True)
            P[~train] = pred(X[~train], B, True, True, True)
        B = fit(X, Y, 2, True, True, True)
        hull = ConvexHull((X - np.array([50, 0, 0])) / 30)
        model["devices"][dev] = {
            "coefficients": B.tolist(),
            "hull_equations": hull.equations.tolist(),
            "training_off_lab_min": X.min(axis=0).tolist(),
            "training_off_lab_max": X.max(axis=0).tolist(),
            "grouped_cv": {
                "off_mean_delta_e00": float(np.mean(err(X, Y))),
                "standard_mean_delta_e00": float(np.mean(err(S, Y))),
                "predicted_mean_delta_e00": float(np.mean(err(P, Y))),
                "predicted_median_delta_e00": float(np.median(err(P, Y))),
                "predicted_max_delta_e00": float(np.max(err(P, Y))),
                "improved_vs_standard_count": int(sum(err(P, Y) < err(S, Y))),
            },
            "full_fit_mean_delta_e00": float(np.mean(err(pred(X, B, True, True, True), Y))),
        }
    # The production research export must not silently retrain or overwrite a model.
    with args.output.open("x", encoding="utf-8") as handle:
        json.dump(model, handle, indent=2)
        handle.write("\n")


if __name__ == "__main__":
    main()
