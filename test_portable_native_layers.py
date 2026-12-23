"""Regression tests for authenticated native-layer export."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np
import tifffile
from PIL import Image

from utils.self_contained_tiff import (
    write_self_contained_tiff,
    PortableTiffError,
)
from utils.native_layer_export import export_native_layer
from utils.layer_provenance import read_layer_provenance
from utils.alignment_provenance import (
    write_alignment_provenance,
    companion_path,
)


class NativeLayerTests(unittest.TestCase):

    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

        rng = np.random.default_rng(20261223)

        self.native = rng.integers(
            0, 65536, (6, 8, 3), dtype=np.uint16
        )
        self.preview = rng.integers(
            0, 256, (6, 8, 3), dtype=np.uint8
        )

        self.mask = np.zeros((6, 8), dtype=bool)
        self.mask[1:4, 2:5] = True

        self.geometry = {
            "transform_matrix": [[1, 0, 0], [0, 1, 0]],
            "crop_box": [0, 0, 8, 6],
        }

        self.aligned = self.root / "portable.tif"

    def write_portable(self):
        write_self_contained_tiff(
            self.aligned,
            aligned_display=self.preview,
            native_source=self.native,
            source_preview=self.preview,
            geometry=self.geometry,
            analytical_encoding="linear",
            aligned_display_encoding="srgb",
            source_display_encoding="srgb",
            raw_derived=True,
            source_identity={
                "original_file": str(self.root / "missing.CR3"),
                "source_sha256": "0" * 64,
            },
        )

    def check_pixels(self, output):
        actual = tifffile.imread(output)

        self.assertEqual(actual.dtype, np.uint16)
        self.assertEqual(actual.shape, (6, 8, 4))

        np.testing.assert_array_equal(
            actual[self.mask, :3],
            self.native[self.mask],
        )

        np.testing.assert_array_equal(
            actual[:, :, 3],
            self.mask.astype(np.uint16) * 65535,
        )

    def test_all_portable_layers_preserve_pixels(self):
        self.write_portable()

        self.assertFalse(companion_path(self.aligned).exists())
        self.assertFalse((self.root / "missing.CR3").exists())

        with patch(
            "utils.image_processor.load_image",
            side_effect=AssertionError("Legacy loading attempted"),
        ):
            for kind in (
                "ink", "ink2", "paper", "cancellation", "stamp"
            ):
                with self.subTest(layer=kind):
                    output, _ = export_native_layer(
                        self.aligned,
                        self.root / f"{kind}.tif",
                        kind,
                        self.mask,
                    )

                    self.check_pixels(output)
                    record = read_layer_provenance(output)

                    self.assertEqual(
                        record["alignment"]["kind"],
                        "portable-tiff-v1",
                    )
                    self.assertEqual(
                        record["source_encoding"], "linear"
                    )
                    self.assertTrue(record["raw_derived"])

    def test_corrupted_portable_source_rejected(self):
        self.write_portable()

        with tifffile.TiffFile(self.aligned) as tif:
            description = tif.pages[0].description
            pages = [page.asarray() for page in tif.pages]

        pages[1][0, 0, 0] ^= 1

        damaged = self.root / "damaged.tif"
        output = self.root / "rejected.tif"

        with tifffile.TiffWriter(damaged) as writer:
            for i, pixels in enumerate(pages):
                writer.write(
                    pixels,
                    photometric="rgb",
                    metadata=None,
                    description=description if i == 0 else None,
                )

        with self.assertRaises(PortableTiffError):
            export_native_layer(
                damaged, output, "ink", self.mask
            )

        self.assertFalse(output.exists())
        self.assertFalse(output.with_suffix(".layer.json").exists())

    def test_legacy_provenance_compatible(self):
        source = self.root / "source.tif"
        aligned = self.root / "legacy.tif"
        reference = self.root / "reference.tif"

        for path, pixels in (
            (source, self.native),
            (aligned, self.preview),
            (reference, self.preview),
        ):
            tifffile.imwrite(path, pixels, photometric="rgb")

        write_alignment_provenance(
            source_path=source,
            aligned_path=aligned,
            reference_path=reference,
            transform_matrix=self.geometry["transform_matrix"],
            crop_box=self.geometry["crop_box"],
            reference_size=(8, 6),
            source_size=(8, 6),
        )

        source_image = Image.fromarray(self.preview)
        source_image._stampz_16bit_data = self.native
        source_image._stampz_16bit_encoding = "srgb"
        source_image._stampz_is_raw = False

        with patch(
            "utils.image_processor.load_image",
            return_value=(source_image, {}),
        ) as loader:

            output, _ = export_native_layer(
                aligned,
                self.root / "legacy_ink.tif",
                "ink",
                self.mask,
            )

            self.check_pixels(output)
            record = read_layer_provenance(output)

            loader.assert_called_with(
                str(source.resolve()),
                display_only=True,
            )

            self.assertNotIn("kind", record["alignment"])
            self.assertIn(
                "companion_sha256", record["alignment"]
            )

            # Change the sidecar bytes without changing its JSON.
            with companion_path(aligned).open("a") as f:
                f.write("\n")

            with self.assertRaisesRegex(ValueError, "SHA-256"):
                read_layer_provenance(output)


if __name__ == "__main__":
    unittest.main()
