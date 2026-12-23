"""Shared authenticated source loader for native layers."""

from pathlib import Path


def load_authenticated_layer_source(aligned_path):
    """Return alignment, native source image and provenance identity."""

    from utils.alignment_provenance import (
        companion_path,
        read_alignment_provenance,
        sha256_file,
    )
    from utils.self_contained_tiff import is_self_contained_tiff

    aligned = Path(aligned_path).resolve(strict=True)

    if is_self_contained_tiff(aligned):
        from utils.portable_alignment_adapter import (
            load_portable_aligned_image,
        )

        aligned_image, _ = load_portable_aligned_image(aligned)

        alignment = aligned_image._stampz_alignment_record
        source_image = aligned_image._stampz_alignment_source_image

        identity = {
            "path": str(aligned),
            "kind": "portable-tiff-v1",
            "portable_sha256": sha256_file(aligned),
            "source_sha256": alignment["source"]["sha256"],
        }

    else:
        from utils.image_processor import load_image

        alignment = read_alignment_provenance(aligned)

        source_image, _ = load_image(
            alignment["source"]["path"],
            display_only=True,
        )

        companion = companion_path(aligned)

        identity = {
            "path": str(aligned),
            "companion_path": str(companion),
            "companion_sha256": sha256_file(companion),
            "source_sha256": alignment["source"]["sha256"],
        }

    return alignment, source_image, identity
