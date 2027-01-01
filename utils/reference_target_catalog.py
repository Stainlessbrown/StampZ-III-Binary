"""Application-supplied, revision-pinned reference targets (read-only)."""
from pathlib import Path
from types import MappingProxyType
import sys

from .reference_target_geometry import sha256_file
from .reference_target_color import TargetColorError

# Source and frozen layouts use the same relative resource path. Never consult
# STAMPZ_DATA_DIR, Application Support, current working directory or preferences.
CATALOG = MappingProxyType({
    "SEM001 — Revision 1": (
        "SEM001/v1/SEM001_Target_v1.json",
        "f7fb7819127c0d13d904a628b88b7fed13b17e914056da5fa30e54ded7921564",
        "SEM001/v1/SEM001_Baseline_v1.json",
        "fbfa8697b280921627ba22024062cd349fed317d4034e5447e50b4163f1dcc49",
    ),
})


def reference_resource_root():
    base = Path(sys._MEIPASS) if hasattr(sys, "_MEIPASS") else Path(__file__).resolve().parent.parent
    return base / "resources" / "reference_targets"


def resolve_reference(label):
    """Resolve exactly one trusted catalog entry; no arbitrary user paths."""
    if label not in CATALOG:
        raise TargetColorError("Unknown bundled reference target")
    target, target_sha, baseline, baseline_sha = CATALOG[label]
    root = reference_resource_root()
    paths = (root / target, root / baseline)
    for path, expected in zip(paths, (target_sha, baseline_sha)):
        if not path.is_file():
            raise TargetColorError(f"Bundled reference missing: {path.name}. Reinstall the correct build.")
        if sha256_file(path) != expected:
            raise TargetColorError(f"Bundled reference integrity failure: {path.name}. Reinstall the correct build.")
    return paths[0], paths[1], (target_sha, baseline_sha)
