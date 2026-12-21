#!/usr/bin/env python3
"""
Stamp Layer Separator for StampZ

Classifies a stamp image into spatial regions:
  1. Background (scanner lid / card behind stamp)
  2. Paper (unprinted substrate)
  3. Ink (printed design — engraved lines, solid areas)
  4. Cancellation (postmark — dark overprint)

Region masks classify existing RGB pixels; they do not isolate physical ink
from its substrate. Ink aggregate Lab describes the printed region only.

Usage from StampZ:
    separator = StampLayerSeparator(pil_image)
    separator.set_background_color(r, g, b)          # from user click
    result = separator.separate()
    ink_lab = result.ink_aggregate_lab                # printed-region color
"""

import numpy as np
from PIL import Image
from typing import Dict, Optional, Tuple
from colorspacious import cspace_convert


def exterior_connected_mask(candidate: np.ndarray) -> np.ndarray:
    """Keep candidate pixels connected by four-neighbor paths to an image edge.

    Interior color matches are protected unless connected to the exterior.
    This is a conservative restriction, not a stamp-outline detector.
    """
    from scipy.ndimage import binary_propagation

    candidate = np.asarray(candidate, dtype=bool)
    if candidate.ndim != 2 or min(candidate.shape) == 0:
        raise ValueError("Expected a nonempty 2D background candidate mask")

    seeds = np.zeros_like(candidate)
    seeds[0, :] = candidate[0, :]
    seeds[-1, :] = candidate[-1, :]
    seeds[:, 0] = candidate[:, 0]
    seeds[:, -1] = candidate[:, -1]
    four_neighbors = np.array([[0, 1, 0],
                               [1, 1, 1],
                               [0, 1, 0]], dtype=bool)
    return binary_propagation(seeds, structure=four_neighbors, mask=candidate)


class LayerResult:
    """Result of a layer separation."""

    def __init__(self):
        # Boolean masks (same shape as input image H×W)
        self.background_mask: Optional[np.ndarray] = None
        self.cancellation_mask: Optional[np.ndarray] = None
        self.paper_mask: Optional[np.ndarray] = None
        self.ink_mask: Optional[np.ndarray] = None

        # Aggregate color measurements
        self.ink_aggregate_rgb: Optional[Tuple[float, float, float]] = None
        self.ink_aggregate_lab: Optional[Tuple[float, float, float]] = None
        self.ink_median_rgb: Optional[Tuple[float, float, float]] = None
        self.ink_median_lab: Optional[Tuple[float, float, float]] = None
        self.paper_aggregate_rgb: Optional[Tuple[float, float, float]] = None
        self.paper_aggregate_lab: Optional[Tuple[float, float, float]] = None

        # Statistics
        self.total_pixels: int = 0
        self.background_pixels: int = 0
        self.cancellation_pixels: int = 0
        self.paper_pixels: int = 0
        self.ink_pixels: int = 0
        self.ink_percentage: float = 0.0
        self.paper_percentage: float = 0.0

        # Two-color ink (bicolor stamps, e.g. France Merson type)
        self.ink2_mask: Optional[np.ndarray] = None
        self.ink2_aggregate_rgb: Optional[Tuple[float, float, float]] = None
        self.ink2_aggregate_lab: Optional[Tuple[float, float, float]] = None
        self.ink2_median_rgb: Optional[Tuple[float, float, float]] = None
        self.ink2_median_lab: Optional[Tuple[float, float, float]] = None
        self.ink2_pixels: int = 0
        self.ink2_percentage: float = 0.0

    @property
    def stamp_mask(self) -> Optional[np.ndarray]:
        """All eligible stamp pixels, independent of ink/paper classification."""
        if self.background_mask is None or self.cancellation_mask is None:
            return None
        return ~(self.background_mask | self.cancellation_mask)


class StampLayerSeparator:
    """Classifies a stamp image into background, paper, ink, and cancellation regions."""

    def __init__(self, image: Image.Image):
        """
        Args:
            image: PIL Image (RGB mode)
        """
        self._original = image.convert('RGB')
        self._arr = np.array(self._original, dtype=np.float32)
        self._bg_rgb: Optional[Tuple[float, float, float]] = None

        # Tunable thresholds
        self.background_delta_e_threshold = 12.0   # ΔE tolerance for background removal
        self.cancellation_brightness_max = 60       # Max brightness for cancellation ink
        self.cancellation_saturation_max = 30       # Max saturation for cancellation ink
        self.ink_outlier_delta_e = 0.0              # ΔE filter for ink outliers (0 = off)
        self.background_exterior_only = False   # optional spatial restriction
        self.num_ink_colors: int = 1               # set to 2 for bicolor stamps

    # ------------------------------------------------------------------ #
    # Configuration
    # ------------------------------------------------------------------ #

    def set_background_color(self, r: float, g: float, b: float) -> None:
        """Set the sampled background color (from user click).

        Args:
            r, g, b: Background color in 0-255 range
        """
        self._bg_rgb = (float(r), float(g), float(b))

    def set_thresholds(
        self,
        background_delta_e: Optional[float] = None,
        cancellation_brightness: Optional[int] = None,
        cancellation_saturation: Optional[int] = None,
    ) -> None:
        """Override default thresholds."""
        if background_delta_e is not None:
            self.background_delta_e_threshold = background_delta_e
        if cancellation_brightness is not None:
            self.cancellation_brightness_max = cancellation_brightness
        if cancellation_saturation is not None:
            self.cancellation_saturation_max = cancellation_saturation

    # ------------------------------------------------------------------ #
    # Core separation
    # ------------------------------------------------------------------ #

    def separate(self) -> LayerResult:
        """Run the full layer separation pipeline.

        Returns:
            LayerResult with masks and aggregate measurements
        """
        result = LayerResult()
        h, w = self._arr.shape[:2]
        result.total_pixels = h * w

        # Step 1: Background mask
        if self._bg_rgb is not None:
            result.background_mask = self._mask_background()
        else:
            result.background_mask = np.zeros((h, w), dtype=bool)

        # Step 2: Cancellation mask (within non-background area)
        result.cancellation_mask = self._mask_cancellation(result.background_mask)

        # Step 3: Separate remaining pixels into ink vs paper
        # "Stamp area" = everything that isn't background or cancellation
        stamp_area = ~result.background_mask & ~result.cancellation_mask
        result.ink_mask, result.paper_mask = self._separate_ink_paper(stamp_area)

        # Step 3b (optional): split ink into two color groups for bicolor stamps
        if self.num_ink_colors == 2 and result.ink_mask is not None and np.any(result.ink_mask):
            result.ink_mask, result.ink2_mask = self._separate_ink_colors(result.ink_mask)

        # Step 4: Compute aggregate colors
        self._compute_aggregates(result)

        # Step 5: Statistics
        result.background_pixels = int(np.sum(result.background_mask))
        result.cancellation_pixels = int(np.sum(result.cancellation_mask))
        result.ink_pixels = int(np.sum(result.ink_mask))
        result.paper_pixels = int(np.sum(result.paper_mask))
        result.ink2_pixels = int(np.sum(result.ink2_mask)) if result.ink2_mask is not None else 0

        stamp_total = result.ink_pixels + result.paper_pixels + result.ink2_pixels
        if stamp_total > 0:
            result.ink_percentage = result.ink_pixels / stamp_total * 100
            result.paper_percentage = result.paper_pixels / stamp_total * 100
            result.ink2_percentage = result.ink2_pixels / stamp_total * 100

        return result

    # ------------------------------------------------------------------ #
    # Layer extraction helpers
    # ------------------------------------------------------------------ #

    def _mask_background(self) -> np.ndarray:
        """Create a boolean mask of background pixels using ΔE from sampled color."""
        bg = np.array(self._bg_rgb) / 255.0
        bg_lab = cspace_convert(bg, 'sRGB1', 'CIELab')

        # Convert entire image to Lab
        img_norm = self._arr / 255.0
        # Reshape for batch conversion: (H*W, 3)
        flat = img_norm.reshape(-1, 3)
        flat_lab = cspace_convert(flat, 'sRGB1', 'CIELab')

        # ΔE (Euclidean in Lab space — fast approximation)
        diff = flat_lab - bg_lab
        delta_e = np.sqrt(np.sum(diff ** 2, axis=1))

        mask = (delta_e < self.background_delta_e_threshold).reshape(img_norm.shape[:2])
        if self.background_exterior_only:
            mask = exterior_connected_mask(mask)
        return mask

    def _mask_cancellation(self, background_mask: np.ndarray) -> np.ndarray:
        """Identify cancellation (dark, low-saturation) pixels outside background.

        Uses the user-adjustable brightness and saturation thresholds.
        Pixels must be BOTH darker than brightness_max AND less saturated
        than saturation_max to be classified as cancellation.
        """
        r, g, b = self._arr[:, :, 0], self._arr[:, :, 1], self._arr[:, :, 2]
        brightness = (r + g + b) / 3.0
        max_ch = np.maximum(np.maximum(r, g), b)
        min_ch = np.minimum(np.minimum(r, g), b)
        saturation = max_ch - min_ch

        is_dark = brightness < self.cancellation_brightness_max
        is_neutral = saturation < self.cancellation_saturation_max
        is_cancel = is_dark & is_neutral & ~background_mask

        return is_cancel

    def _separate_ink_paper(
        self, stamp_area: np.ndarray
    ) -> Tuple[np.ndarray, np.ndarray]:
        """Split the stamp area into ink and paper using Otsu's method on L*.

        Args:
            stamp_area: boolean mask of pixels that are part of the stamp
                        (not background, not cancellation)

        Returns:
            (ink_mask, paper_mask) — both same shape as stamp_area
        """
        h, w = stamp_area.shape

        # Convert to L* for lightness-based separation
        img_norm = self._arr / 255.0
        flat = img_norm.reshape(-1, 3)
        flat_lab = cspace_convert(flat, 'sRGB1', 'CIELab')
        l_channel = flat_lab[:, 0].reshape(h, w)

        # Extract L* values within the stamp area only
        stamp_l = l_channel[stamp_area]
        if len(stamp_l) == 0:
            return np.zeros((h, w), dtype=bool), np.zeros((h, w), dtype=bool)

        # Otsu's threshold on L* values
        threshold = self._otsu_threshold(stamp_l)

        # Paper = high L* (light), Ink = low L* (dark)
        ink_mask = stamp_area & (l_channel <= threshold)
        paper_mask = stamp_area & (l_channel > threshold)

        return ink_mask, paper_mask

    def _separate_ink_colors(
        self, ink_mask: np.ndarray
    ) -> Tuple[np.ndarray, np.ndarray]:
        """Split ink pixels into two color groups using k-means in L*a*b* space.

        Intended for bicolor stamps where the design is printed in two distinct
        ink colors (e.g. France Merson type: orange frame + blue vignette).
        scikit-learn's KMeans is used because it handles the perceptual geometry
        of L*a*b* well and is already a project dependency.

        Returns:
            (ink1_mask, ink2_mask) ordered by pixel count:
            ink1 = dominant (larger area), ink2 = secondary (smaller area).
        """
        try:
            from sklearn.cluster import KMeans
        except ImportError:
            # scikit-learn not available — fall back to single-color
            return ink_mask, np.zeros_like(ink_mask)

        h, w = ink_mask.shape
        if int(np.sum(ink_mask)) < 20:
            return ink_mask, np.zeros((h, w), dtype=bool)

        # Convert ink pixels to L*a*b*
        img_norm = self._arr / 255.0
        flat_lab = cspace_convert(img_norm.reshape(-1, 3), 'sRGB1', 'CIELab')
        lab_image = flat_lab.reshape(h, w, 3)
        ink_pixels_lab = lab_image[ink_mask]  # shape (N, 3)

        # K-means (k=2) with k-means++ initialisation for stability
        km = KMeans(n_clusters=2, n_init=10, random_state=42)
        labels = km.fit_predict(ink_pixels_lab)

        # Map cluster labels back onto the full image grid
        label_image = np.full((h, w), -1, dtype=np.int8)
        label_image[ink_mask] = labels

        # ink1 = dominant (more pixels), ink2 = secondary
        count = [int(np.sum(labels == k)) for k in range(2)]
        dominant = 0 if count[0] >= count[1] else 1
        secondary = 1 - dominant

        return (label_image == dominant), (label_image == secondary)

    @staticmethod
    def _otsu_threshold(values: np.ndarray) -> float:
        """Compute Otsu's optimal threshold for a 1D array of values.

        Pure numpy implementation — no OpenCV dependency.
        """
        # Histogram with 256 bins spanning the data range
        hist, bin_edges = np.histogram(values, bins=256)
        bin_centers = (bin_edges[:-1] + bin_edges[1:]) / 2.0

        total = hist.sum()
        if total == 0:
            return float(np.median(values))

        sum_total = np.sum(bin_centers * hist)
        sum_bg = 0.0
        weight_bg = 0.0
        max_variance = 0.0
        best_threshold = bin_centers[0]

        for i in range(len(hist)):
            weight_bg += hist[i]
            if weight_bg == 0:
                continue
            weight_fg = total - weight_bg
            if weight_fg == 0:
                break

            sum_bg += bin_centers[i] * hist[i]
            mean_bg = sum_bg / weight_bg
            mean_fg = (sum_total - sum_bg) / weight_fg

            variance = weight_bg * weight_fg * (mean_bg - mean_fg) ** 2
            if variance > max_variance:
                max_variance = variance
                best_threshold = bin_centers[i]

        return best_threshold

    # ------------------------------------------------------------------ #
    # Aggregate color computation
    # ------------------------------------------------------------------ #

    def _compute_aggregates(self, result: LayerResult) -> None:
        """Compute mean and median RGB/Lab for ink and paper layers.

        When ``ink_outlier_delta_e > 0``, an iterative ΔE filter removes
        ink pixels that are farther than the threshold from the median.
        This catches cancel remnants and other noise that escaped the
        cancel mask without requiring brightness/saturation heuristics.
        """
        # Ink aggregate
        if result.ink_mask is not None and np.any(result.ink_mask):
            ink_pixels = self._arr[result.ink_mask]  # shape (N, 3)

            # ΔE-based outlier rejection (iterative)
            if self.ink_outlier_delta_e > 0 and len(ink_pixels) > 20:
                clean_ink = self._filter_ink_outliers(
                    ink_pixels, self.ink_outlier_delta_e
                )
            else:
                clean_ink = ink_pixels

            if len(clean_ink) < 10:
                clean_ink = ink_pixels  # fallback

            raw_mean = tuple(np.mean(clean_ink, axis=0).tolist())
            raw_median = tuple(np.median(clean_ink, axis=0).tolist())

            # Apply scanner calibration if active (matches sample mode)
            result.ink_aggregate_rgb = self._apply_calibration(raw_mean)
            result.ink_median_rgb = self._apply_calibration(raw_median)

            # Convert calibrated RGB to Lab
            mean_norm = np.array(result.ink_aggregate_rgb) / 255.0
            result.ink_aggregate_lab = tuple(
                cspace_convert(mean_norm, 'sRGB1', 'CIELab').tolist()
            )
            median_norm = np.array(result.ink_median_rgb) / 255.0
            result.ink_median_lab = tuple(
                cspace_convert(median_norm, 'sRGB1', 'CIELab').tolist()
            )

            # Store how many pixels survived the filter
            result.ink_filtered_pixels = len(clean_ink)
            result.ink_rejected_pixels = len(ink_pixels) - len(clean_ink)

        # Paper aggregate
        if result.paper_mask is not None and np.any(result.paper_mask):
            paper_pixels = self._arr[result.paper_mask]
            raw_paper = tuple(np.mean(paper_pixels, axis=0).tolist())
            result.paper_aggregate_rgb = self._apply_calibration(raw_paper)
            mean_norm = np.array(result.paper_aggregate_rgb) / 255.0
            result.paper_aggregate_lab = tuple(
                cspace_convert(mean_norm, 'sRGB1', 'CIELab').tolist()
            )

        # Ink 2 aggregate (bicolor stamps)
        if result.ink2_mask is not None and np.any(result.ink2_mask):
            ink2_pixels = self._arr[result.ink2_mask]
            raw_mean2 = tuple(np.mean(ink2_pixels, axis=0).tolist())
            raw_median2 = tuple(np.median(ink2_pixels, axis=0).tolist())
            result.ink2_aggregate_rgb = self._apply_calibration(raw_mean2)
            result.ink2_median_rgb = self._apply_calibration(raw_median2)
            mean2_norm = np.array(result.ink2_aggregate_rgb) / 255.0
            result.ink2_aggregate_lab = tuple(
                cspace_convert(mean2_norm, 'sRGB1', 'CIELab').tolist()
            )
            median2_norm = np.array(result.ink2_median_rgb) / 255.0
            result.ink2_median_lab = tuple(
                cspace_convert(median2_norm, 'sRGB1', 'CIELab').tolist()
            )

    def _filter_ink_outliers(self, pixels: np.ndarray, max_delta_e: float) -> np.ndarray:
        """Remove ink pixels farther than max_delta_e from the median.

        Uses the median as the anchor (robust to outliers), converts
        each pixel to L*a*b*, computes ΔE, and keeps only those within
        the threshold. One pass is usually enough; a second pass refines
        after the first round of outliers is removed.
        """
        for _ in range(2):  # two passes for refinement
            # Compute median in RGB, convert to Lab
            median_rgb = np.median(pixels, axis=0)
            median_norm = median_rgb / 255.0
            median_lab = cspace_convert(median_norm, 'sRGB1', 'CIELab')

            # Convert all pixels to Lab
            pixels_norm = pixels / 255.0
            pixels_lab = cspace_convert(pixels_norm, 'sRGB1', 'CIELab')

            # ΔE from median
            diff = pixels_lab - median_lab
            delta_e = np.sqrt(np.sum(diff ** 2, axis=1))

            keep = delta_e <= max_delta_e
            if np.sum(keep) < 10:
                break  # don't over-filter
            pixels = pixels[keep]

        return pixels
    @staticmethod
    def _apply_calibration(rgb):
        """Apply active scanner calibration to an RGB tuple, if available."""
        try:
            from utils.scanner_calibration import get_active_calibration
            cal = get_active_calibration()
            if cal and cal.is_valid:
                corrected = cal.apply_correction(rgb)
                if corrected:
                    return corrected
        except Exception:
            pass
        return rgb

    @staticmethod
    def _make_checkerboard(h: int, w: int, square: int = 16) -> np.ndarray:
        """Create a checkerboard transparency pattern."""
        rows = np.arange(h) // square
        cols = np.arange(w) // square
        grid = (rows[:, None] + cols[None, :]) % 2
        board = np.where(grid[:, :, None] == 0, 204, 255).astype(np.uint8)
        return np.broadcast_to(board, (h, w, 3)).copy()

    def get_layer_image(
        self, result: LayerResult, layer: str,
        background_color=(255, 255, 255), checkerboard: bool = False
    ) -> Image.Image:
        """Generate a PIL image showing only one layer.

        Args:
            result: LayerResult from separate()
            layer: 'ink', 'paper', 'cancellation', or 'stamp' (ink+paper)
            background_color: RGB tuple for masked-out areas
            checkerboard: if True, use transparency checkerboard instead of solid color

        Returns:
            PIL Image with only the requested layer visible
        """
        mask_map = {
            'ink': result.ink_mask,
            'ink2': result.ink2_mask,
            'paper': result.paper_mask,
            'cancellation': result.cancellation_mask,
            'stamp': result.stamp_mask,
        }
        mask = mask_map.get(layer)
        if mask is None:
            return self._original.copy()

        arr = np.array(self._original)
        if checkerboard:
            out = self._make_checkerboard(arr.shape[0], arr.shape[1])
        else:
            out = np.full_like(arr, background_color, dtype=np.uint8)
        out[mask] = arr[mask]
        return Image.fromarray(out)
