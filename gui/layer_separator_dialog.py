#!/usr/bin/env python3
"""
Layer Separator Dialog for StampZ — Stepped Wizard

Guides the user through layer separation one step at a time:
  Step 1: Sample & remove background
  Step 2: Remove cancellation (adjustable, multi-pass)
  Step 3: Separate ink from paper (automatic Otsu)
  Step 4: View results, compare to library, save

Each step locks its result before proceeding to the next.
"""

import os
from pathlib import Path
import tkinter as tk
from tkinter import ttk, messagebox, filedialog
from PIL import Image, ImageTk
import numpy as np


class LayerSeparatorDialog:
    """Stepped wizard for stamp layer separation."""

    STEPS = ["1. Background", "2. Cancellation", "3. Ink / Paper", "4. Results"]

    def __init__(self, parent, pil_image: Image.Image, image_filename: str = None, app=None):
        self.parent = parent
        self._app = app  # StampZApp reference for "Open in StampZ"
        # Preserve 16-bit source data before RGB conversion discards the
        # _stampz_16bit_data attribute.  Shape: (H, W, 3) uint16, or None.
        print(
            "DEBUG LAYER INPUT RAW:",
            getattr(pil_image, '_stampz_is_raw', False)
        )        
        # Preserve authenticated native-source provenance before RGB conversion.
        # The aligned display pixels are never authoritative source pixels.
        from utils.alignment_provenance import companion_path

        self._alignment_record = getattr(
            pil_image, '_stampz_alignment_record', None
        )
        self._alignment_source_image = getattr(
            pil_image, '_stampz_alignment_source_image', None
        )
        self._alignment_source_metadata = getattr(
            pil_image, '_stampz_alignment_source_metadata', None
        )

        if image_filename:
            candidate = Path(image_filename)
            alignment_expected = (
                candidate.stem.lower().endswith('_aligned')
                or companion_path(candidate).exists()
            )
        else:
            alignment_expected = False

        if alignment_expected and (
            self._alignment_record is None
            or self._alignment_source_image is None
        ):
            raise ValueError(
                "Aligned Layer Separator input lacks authenticated "
                "original-source provenance"
            )

        self._authenticated_alignment = alignment_expected

        self._input_image = pil_image
        self._16bit_source = getattr(pil_image, '_stampz_16bit_data', None)
        self._source_encoding = getattr(pil_image, '_stampz_16bit_encoding', None)
        self._source_raw = getattr(pil_image, '_stampz_is_raw', False)
        self.original_image = pil_image.convert('RGB'
                                                )
        # Preserve RAW provenance across PIL RGB conversion.
        self.original_image._stampz_is_raw = getattr(
            pil_image, '_stampz_is_raw', False
        )

        print(
            "DEBUG LAYER ORIGINAL RAW:",
            getattr(self.original_image, '_stampz_is_raw', False)
        )

        self._source_filename = image_filename  # original image path/name
        self._arr = np.array(self.original_image, dtype=np.float32)
        self._photo_ref = None
        self._current_pil = self.original_image
        self._zoom = 1.0
        self._pan_x = 0
        self._pan_y = 0
        self._drag_start = None
        self._display_offset = (0, 0)
        self._display_scale = 1.0

        # Layer state
        self._bg_rgb = None
        self._bg_mask = None       # locked background mask
        self._cancel_mask = None   # locked cancellation mask
        self._cancel_references = {}
        self._ink_mask = None
        self._ink2_mask = None     # second ink color (bicolor stamps)
        self._paper_mask = None
        self._result = None        # LayerResult after step 3
        self._separator = None
        self._current_step = 0     # 0-based

        self.root = tk.Toplevel(parent)
        self.root.title("Image Segmentation")
        # Open at the same size as the main StampZ window when possible
        try:
            w = app.root.winfo_width() if (app is not None and hasattr(app, 'root')) else 0
            h = app.root.winfo_height() if (app is not None and hasattr(app, 'root')) else 0
            if w > 400 and h > 300:
                self.root.geometry(f"{w}x{h}")
            else:
                self.root.geometry("920x780")
        except Exception:
            self.root.geometry("920x780")
        self.root.minsize(720, 580)

        self._build_ui()
        self.root.after(50, self._fit_to_canvas)
        self._update_step_ui()

    # ================================================================== #
    # UI construction
    # ================================================================== #

    def _build_ui(self):
        top = ttk.Frame(self.root)
        top.pack(fill=tk.X, padx=8, pady=4)

        # Step indicator
        step_frame = ttk.Frame(top)
        step_frame.pack(fill=tk.X, pady=(0, 4))
        self._step_labels = []
        for i, name in enumerate(self.STEPS):
            lbl = ttk.Label(step_frame, text=name, font=("Arial", 10),
                            foreground="gray", padding=(6, 2))
            lbl.pack(side=tk.LEFT, padx=2)
            self._step_labels.append(lbl)

        # Status
        self.status_label = ttk.Label(top, text="", font=("Arial", 11, "bold"))
        self.status_label.pack(anchor=tk.W, pady=(0, 2))

        # ── Step-specific controls (stacked frames, only one visible) ──
        self._step_frames = []

        # Step 0: Background
        f0 = ttk.Frame(top)
        r0 = ttk.Frame(f0)
        r0.pack(fill=tk.X)
        ttk.Label(r0, text="Sample:").pack(side=tk.LEFT)
        self.bg_display = tk.Label(r0, text="  (click image)  ",
                                   bg="#cccccc", relief=tk.SUNKEN, width=18)
        self.bg_display.pack(side=tk.LEFT, padx=4)
        ttk.Label(r0, text="ΔE:").pack(side=tk.LEFT, padx=(10, 2))
        self.bg_threshold = tk.DoubleVar(value=12.0)
        ttk.Spinbox(r0, from_=2, to=50, increment=1,
                    textvariable=self.bg_threshold, width=5).pack(side=tk.LEFT)
        ttk.Button(r0, text="Preview", command=self._preview_background).pack(side=tk.LEFT, padx=6)
        ttk.Button(r0, text="Reset", command=lambda: self._show_image(self.original_image)).pack(side=tk.LEFT, padx=2)
        ttk.Button(r0, text="Lock & Next ▸", command=self._lock_background).pack(side=tk.LEFT, padx=4)
        ttk.Button(r0, text="Skip (no BG)", command=self._skip_background).pack(side=tk.LEFT, padx=4)
        r0b = ttk.Frame(f0)
        r0b.pack(fill=tk.X, pady=(2, 0))
        self.bg_exterior_only = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            r0b, text="Exterior-connected only (experimental)",
            variable=self.bg_exterior_only
        ).pack(side=tk.LEFT, padx=4)
        ttk.Label(r0b, text="Protect isolated color matches inside the stamp.").pack(side=tk.LEFT)
        self._step_frames.append(f0)

        # Step 1: Cancellation (two rows)
        f1 = ttk.Frame(top)
        r1a = ttk.Frame(f1)
        r1a.pack(fill=tk.X)
        ttk.Label(r1a, text="Brightness:").pack(side=tk.LEFT)
        self.cancel_brightness = tk.IntVar(value=80)
        ttk.Spinbox(r1a, from_=20, to=180, increment=5,
                    textvariable=self.cancel_brightness, width=4).pack(side=tk.LEFT)
        ttk.Label(r1a, text="Sat:").pack(side=tk.LEFT, padx=(8, 2))
        self.cancel_saturation = tk.IntVar(value=40)
        ttk.Spinbox(r1a, from_=10, to=100, increment=5,
                    textvariable=self.cancel_saturation, width=4).pack(side=tk.LEFT)
        ttk.Button(r1a, text="Preview", command=self._preview_cancel).pack(side=tk.LEFT, padx=4)
        ttk.Button(r1a, text="+ Add", command=self._add_cancel_pass).pack(side=tk.LEFT, padx=2)
        ttk.Button(r1a, text="Reset", command=self._reset_cancel).pack(side=tk.LEFT, padx=2)
        r1b = ttk.Frame(f1)
        r1b.pack(fill=tk.X, pady=(2, 0))
        ttk.Button(r1b, text="⬪ Black Ink Preview", command=lambda: self._use_black_ink_extractor(preview=True)).pack(side=tk.LEFT, padx=2)
        ttk.Button(r1b, text="⬪ Black Ink Add", command=lambda: self._use_black_ink_extractor(preview=False)).pack(side=tk.LEFT, padx=2)
        ttk.Button(r1b, text="Lock & Next ▸", command=self._lock_cancel).pack(side=tk.LEFT, padx=4)
        ttk.Button(r1b, text="Skip (no cancel)", command=self._skip_cancel).pack(side=tk.LEFT, padx=2)
        ttk.Button(r1b, text="◂ Back", command=lambda: self._go_step(0)).pack(side=tk.LEFT, padx=4)
        r1c = ttk.Frame(f1)
        r1c.pack(fill=tk.X, pady=(2, 0))
        self.cancel_guided = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            r1c, text="Reference-guided (experimental)", variable=self.cancel_guided,
            command=self._reference_mode_changed
        ).pack(side=tk.LEFT, padx=2)
        ttk.Label(r1c, text="Sample:").pack(side=tk.LEFT, padx=(6, 2))
        self.cancel_reference_role = tk.StringVar(value="Ink 1")
        ttk.Combobox(r1c, textvariable=self.cancel_reference_role, state="readonly",
                     values=("Ink 1", "Ink 2", "Paper", "Cancel"), width=7).pack(side=tk.LEFT)
        ttk.Button(r1c, text="Clear refs", command=self._clear_cancel_references).pack(side=tk.LEFT, padx=4)
        ttk.Button(r1c, text="Original view", command=self._show_cancel_original).pack(side=tk.LEFT, padx=2)
        r1d = ttk.Frame(f1)
        r1d.pack(fill=tk.X, pady=(2, 0))
        ttk.Label(r1d, text="Cancel ΔE00 max:").pack(side=tk.LEFT)
        self.cancel_reference_distance = tk.DoubleVar(value=12.0)
        ttk.Spinbox(r1d, from_=0, to=60, increment=1,
                    textvariable=self.cancel_reference_distance, width=4).pack(side=tk.LEFT)
        ttk.Label(r1d, text="Protection margin:").pack(side=tk.LEFT, padx=(8, 2))
        self.cancel_reference_margin = tk.DoubleVar(value=3.0)
        ttk.Spinbox(r1d, from_=0, to=30, increment=1,
                    textvariable=self.cancel_reference_margin, width=4).pack(side=tk.LEFT)
        self.cancel_reference_summary = ttk.Label(r1d, text="No references sampled")
        self.cancel_reference_summary.pack(side=tk.LEFT, padx=6)
        self._step_frames.append(f1)

        # Step 2: Ink/Paper
        f2 = ttk.Frame(top)
        r2 = ttk.Frame(f2)
        r2.pack(fill=tk.X)
        ttk.Label(r2, text="Classify printed ink and unprinted paper.").pack(side=tk.LEFT)
        ttk.Label(r2, text="Ink ΔE filter:").pack(side=tk.LEFT, padx=(10, 2))
        self.ink_delta_e_filter = tk.DoubleVar(value=10.0)
        ttk.Spinbox(r2, from_=0, to=30, increment=1,
                    textvariable=self.ink_delta_e_filter, width=4).pack(side=tk.LEFT)
        ttk.Label(r2, text="(0=off)").pack(side=tk.LEFT, padx=(2, 8))
        ttk.Button(r2, text="Separate & Next ▸", command=self._lock_ink_paper).pack(side=tk.LEFT, padx=6)
        ttk.Button(r2, text="◂ Back", command=lambda: self._go_step(1)).pack(side=tk.LEFT, padx=4)
        r2b = ttk.Frame(f2)
        r2b.pack(fill=tk.X, pady=(2, 0))
        self._two_color_ink = tk.BooleanVar(value=False)
        ttk.Checkbutton(r2b,
                        text="Two-color ink (bicolor stamp — k-means split into dominant + secondary)",
                        variable=self._two_color_ink).pack(side=tk.LEFT, padx=4)
        self._step_frames.append(f2)

        # Step 3: Results (two rows)
        f3 = ttk.Frame(top)
        r3a = ttk.Frame(f3)
        r3a.pack(fill=tk.X, pady=2)
        ttk.Label(r3a, text="View:").pack(side=tk.LEFT)
        for lbl, lay in [("Original", "original"), ("Ink 1", "ink"), ("Ink 2", "ink2"),
                         ("Paper", "paper"), ("Cancel", "cancellation"),
                         ("Whole stamp", "stamp")]:
            ttk.Button(r3a, text=lbl, width=12 if lay == "stamp" else 7,
                       command=lambda l=lay: self._show_layer(l)).pack(side=tk.LEFT, padx=2)
        r3b = ttk.Frame(f3)
        r3b.pack(fill=tk.X, pady=2)
        self._save_ink = tk.BooleanVar(value=True)
        self._save_ink2 = tk.BooleanVar(value=False)
        self._save_paper = tk.BooleanVar(value=True)
        self._save_cancel = tk.BooleanVar(value=False)
        self._save_stamp = tk.BooleanVar(value=False)
        ttk.Checkbutton(r3b, text="Ink 1", variable=self._save_ink).pack(side=tk.LEFT, padx=2)
        ttk.Checkbutton(r3b, text="Ink 2", variable=self._save_ink2).pack(side=tk.LEFT, padx=2)
        ttk.Checkbutton(r3b, text="Paper", variable=self._save_paper).pack(side=tk.LEFT, padx=2)
        ttk.Checkbutton(r3b, text="Cancel", variable=self._save_cancel).pack(side=tk.LEFT, padx=2)
        ttk.Checkbutton(r3b, text="Whole stamp", variable=self._save_stamp).pack(side=tk.LEFT, padx=2)
        ttk.Button(r3b, text="Save...", command=self._save_layers).pack(side=tk.LEFT, padx=4)
        ttk.Button(r3b, text="Open in StampZ ▸", command=self._open_layer_in_stampz).pack(side=tk.LEFT, padx=4)
        ttk.Button(r3b, text="◂ Back", command=lambda: self._go_step(2)).pack(side=tk.LEFT, padx=4)
        self._step_frames.append(f3)

        # ── Zoom controls + checkerboard toggle (always visible) ──────
        zf = ttk.Frame(top)
        zf.pack(fill=tk.X, pady=2)
        ttk.Button(zf, text="Fit", width=4, command=self._fit_to_canvas).pack(side=tk.LEFT, padx=2)
        ttk.Button(zf, text="1:1", width=4, command=self._zoom_actual).pack(side=tk.LEFT, padx=2)
        ttk.Button(zf, text="+", width=2, command=lambda: self._zoom_by(1.25)).pack(side=tk.LEFT)
        ttk.Button(zf, text="\u2212", width=2, command=lambda: self._zoom_by(0.8)).pack(side=tk.LEFT)
        self.zoom_label = ttk.Label(zf, text="100%", width=6)
        self.zoom_label.pack(side=tk.LEFT, padx=4)
        ttk.Separator(zf, orient=tk.VERTICAL).pack(side=tk.LEFT, fill=tk.Y, padx=6)
        self._use_checkerboard = tk.BooleanVar(value=False)
        ttk.Checkbutton(zf, text="\u2591 Transparency grid",
                        variable=self._use_checkerboard,
                        command=self._refresh_current_layer).pack(side=tk.LEFT)

        # ── Canvas ────────────────────────────────────────────────────
        cf = ttk.Frame(self.root)
        cf.pack(fill=tk.BOTH, expand=True, padx=8, pady=4)
        self.canvas = tk.Canvas(cf, bg="#333333", cursor="crosshair")
        self.canvas.pack(fill=tk.BOTH, expand=True)
        self.canvas.bind("<Button-1>", self._on_canvas_click)
        self.canvas.bind("<Button-2>", self._on_pan_start)
        self.canvas.bind("<B2-Motion>", self._on_pan_drag)
        self.canvas.bind("<Button-3>", self._on_pan_start)
        self.canvas.bind("<B3-Motion>", self._on_pan_drag)
        self.canvas.bind("<Shift-Button-1>", self._on_pan_start)
        self.canvas.bind("<Shift-B1-Motion>", self._on_pan_drag)
        self.canvas.bind("<MouseWheel>", self._on_scroll)
        self.canvas.bind("<Button-4>", lambda e: self._zoom_by(1.15))
        self.canvas.bind("<Button-5>", lambda e: self._zoom_by(0.87))

        # ── Status panel ──────────────────────────────────────────────
        rf = ttk.Frame(self.root)
        rf.pack(fill=tk.X, padx=8, pady=(0, 4))
        self.results_label = ttk.Label(rf, text="Complete all steps, then Save regions to analyze in Sample mode.",
                                       font=("Arial", 10), foreground="gray")
        self.results_label.pack(anchor=tk.W, padx=8)

        # ── Color info panel (hidden until results are ready) ─────────
        self._color_info_frame = ttk.Frame(self.root)
        # Not packed yet — shown by _update_results_display
        self._color_note = ttk.Label(self._color_info_frame,
            text="(May include portions of cancellation — estimate only. Analyze in Sample Mode.)",
            font=("Arial", 9, "italic"), foreground="gray")
        self._color_note.pack(anchor=tk.W, padx=12)
        # Ink 1 row
        self._ink_info_frame = ttk.Frame(self._color_info_frame)
        self._ink_info_frame.pack(fill=tk.X, padx=12)
        self._ink_swatch = tk.Label(self._ink_info_frame, text="  ", width=3,
                                    relief=tk.SUNKEN, bg="#808080")
        self._ink_swatch.pack(side=tk.LEFT, padx=(0, 6))
        self._ink_values_label = ttk.Label(self._ink_info_frame, text="Ink:  —",
                                           font=("Arial", 10))
        self._ink_values_label.pack(side=tk.LEFT)
        # Ink 2 row (bicolor stamps — hidden until 2-color separation is done)
        self._ink2_info_frame = ttk.Frame(self._color_info_frame)
        # Not packed yet — shown by _update_results_display when ink2 is available
        self._ink2_swatch = tk.Label(self._ink2_info_frame, text="  ", width=3,
                                     relief=tk.SUNKEN, bg="#808080")
        self._ink2_swatch.pack(side=tk.LEFT, padx=(0, 6))
        self._ink2_values_label = ttk.Label(self._ink2_info_frame, text="Ink 2:  —",
                                            font=("Arial", 10))
        self._ink2_values_label.pack(side=tk.LEFT)
        # Paper row
        self._paper_info_frame = ttk.Frame(self._color_info_frame)
        self._paper_info_frame.pack(fill=tk.X, padx=12, pady=(2, 4))
        self._paper_swatch = tk.Label(self._paper_info_frame, text="  ", width=3,
                                      relief=tk.SUNKEN, bg="#808080")
        self._paper_swatch.pack(side=tk.LEFT, padx=(0, 6))
        self._paper_values_label = ttk.Label(self._paper_info_frame, text="Paper:  —",
                                             font=("Arial", 10))
        self._paper_values_label.pack(side=tk.LEFT)

    # ================================================================== #
    # Step management
    # ================================================================== #

    def _go_step(self, step):
        self._current_step = step
        # Reset downstream locks when going back
        if step <= 0:
            self._cancel_references.clear()
            self._update_cancel_reference_summary()
            self._bg_mask = None
            self._cancel_mask = None
            self._ink_mask = None
            self._ink2_mask = None
            self._paper_mask = None
            self._result = None
        elif step <= 1:
            self._cancel_mask = None
            self._ink_mask = None
            self._ink2_mask = None
            self._paper_mask = None
            self._result = None
        elif step <= 2:
            self._ink_mask = None
            self._ink2_mask = None
            self._paper_mask = None
            self._result = None
        self._update_step_ui()
        self._show_image(self.original_image)

    def _update_step_ui(self):
        """Show only the current step's controls; highlight step indicator."""
        for i, f in enumerate(self._step_frames):
            if i == self._current_step:
                f.pack(fill=tk.X, pady=2)
            else:
                f.pack_forget()
        for i, lbl in enumerate(self._step_labels):
            if i == self._current_step:
                lbl.configure(foreground="blue", font=("Arial", 10, "bold"))
            elif i < self._current_step:
                lbl.configure(foreground="green", font=("Arial", 10))
            else:
                lbl.configure(foreground="gray", font=("Arial", 10))

        messages = [
            "Click on the background area outside the stamp to sample its color.",
            "Adjust brightness/saturation to capture cancellation. Preview, then Lock.",
            "Click 'Separate' to auto-split remaining pixels into ink and paper.",
            "View or save masked regions, or compare printed color to your library.",
        ]
        self.status_label.configure(text=messages[self._current_step])

    # ================================================================== #
    # Zoom / pan / display
    # ================================================================== #

    def _render(self):
        if self._current_pil is None:
            return
        iw, ih = self._current_pil.size
        nw, nh = max(1, int(iw * self._zoom)), max(1, int(ih * self._zoom))
        disp = self._current_pil.resize((nw, nh), Image.LANCZOS)
        self._photo_ref = ImageTk.PhotoImage(disp)
        self.canvas.delete("all")
        cw = max(self.canvas.winfo_width(), 400)
        ch = max(self.canvas.winfo_height(), 300)
        cx = cw // 2 + int(self._pan_x * self._zoom)
        cy = ch // 2 + int(self._pan_y * self._zoom)
        self.canvas.create_image(cx, cy, image=self._photo_ref, anchor=tk.CENTER)
        self._display_scale = self._zoom
        self._display_offset = (cx - nw // 2, cy - nh // 2)
        self.zoom_label.configure(text=f"{int(self._zoom * 100)}%")

    def _fit_to_canvas(self):
        cw = max(self.canvas.winfo_width(), 400)
        ch = max(self.canvas.winfo_height(), 300)
        iw, ih = self._current_pil.size
        self._zoom = min(cw / iw, ch / ih, 1.0)
        self._pan_x = self._pan_y = 0
        self._render()

    def _zoom_actual(self):
        self._zoom = 1.0
        self._pan_x = self._pan_y = 0
        self._render()

    def _zoom_by(self, f):
        self._zoom = max(0.1, min(self._zoom * f, 10.0))
        self._render()

    def _on_scroll(self, e):
        self._zoom_by(1.15 if e.delta > 0 else 0.87)

    def _on_pan_start(self, e):
        self._drag_start = (e.x, e.y)

    def _on_pan_drag(self, e):
        if not self._drag_start:
            return
        dx, dy = e.x - self._drag_start[0], e.y - self._drag_start[1]
        self._drag_start = (e.x, e.y)
        self._pan_x += dx / self._zoom
        self._pan_y += dy / self._zoom
        self._render()

    def _show_image(self, pil):
        self._current_pil = pil
        self._fit_to_canvas()

    def _canvas_to_image(self, cx, cy):
        ox, oy = self._display_offset
        return int((cx - ox) / self._display_scale), int((cy - oy) / self._display_scale)

    # ================================================================== #
    # Canvas click (background sampling in step 0)
    # ================================================================== #

    def _on_canvas_click(self, event):
        if self._current_step == 1 and self.cancel_guided.get():
            self._sample_cancel_reference(event)
            return
        if self._current_step != 0:
            return
        if self._photo_ref is None:
            return
        img_x, img_y = self._canvas_to_image(event.x, event.y)
        iw, ih = self.original_image.size
        if not (0 <= img_x < iw and 0 <= img_y < ih):
            return
        arr = np.array(self.original_image)
        x1, x2 = max(0, img_x - 2), min(iw, img_x + 3)
        y1, y2 = max(0, img_y - 2), min(ih, img_y + 3)
        avg = np.mean(arr[y1:y2, x1:x2].reshape(-1, 3), axis=0)
        self._bg_rgb = tuple(avg.tolist())
        r, g, b = int(avg[0]), int(avg[1]), int(avg[2])
        self.bg_display.configure(
            text=f"  RGB({r},{g},{b})  ", bg=f"#{r:02x}{g:02x}{b:02x}",
            fg="white" if (r + g + b) / 3 < 128 else "black")
        # indicator
        self.canvas.delete("bg_indicator")
        rad = max(4, int(3 * self._display_scale))
        self.canvas.create_oval(event.x - rad, event.y - rad,
                                event.x + rad, event.y + rad,
                                outline="yellow", width=2, tags="bg_indicator")

    # ================================================================== #
    # Step 0: Background
    # ================================================================== #

    def _region_pixels(self, mask):
        from utils.segmentation_analytics import source_region_rgb, native_region_rgb
        if not self._authenticated_alignment:
            return source_region_rgb(self._input_image, mask)
        from utils.aligned_layer_mask import native_layer_from_aligned_mask
        source = self._alignment_source_image
        native = getattr(source, "_stampz_16bit_data", None)
        if native is None:
            raise ValueError("Authenticated source lacks native RGB16 data")
        geometry = self._alignment_record["geometry"]
        rgba = native_layer_from_aligned_mask(
            native, mask, geometry["transform_matrix"], geometry["crop_box"])
        keep = rgba[:, :, 3] == 65535
        alpha = getattr(source, "_stampz_alpha_mask", None)
        if alpha is not None:
            alpha = np.asarray(alpha)
            if alpha.shape != keep.shape:
                raise ValueError("Native transparency shape mismatch")
            keep &= alpha == (65535 if alpha.dtype == np.uint16 else 255)
        return native_region_rgb(rgba, keep, getattr(source, "_stampz_16bit_encoding", None))

    def _write_local_tiff(self, path, mask):
        from utils.segmentation_analytics import write_segmented_tiff
        eligible = np.asarray(mask, dtype=bool).copy()
        alpha = getattr(self._input_image, "_stampz_alpha_mask", None)
        if alpha is not None:
            alpha = np.asarray(alpha)
            if alpha.shape != eligible.shape:
                raise ValueError("Transparency and segmentation shapes differ")
            eligible &= alpha == (65535 if alpha.dtype == np.uint16 else 255)
        write_segmented_tiff(path, self._16bit_source, eligible,
                             self._source_encoding, self._source_raw,
                             self._source_filename)

    def _get_separator(self):
        from utils.stamp_layer_separator import StampLayerSeparator
        sep = StampLayerSeparator(self.original_image, pixel_provider=self._region_pixels)
        sep.background_exterior_only = self.bg_exterior_only.get()
        if self._bg_rgb:
            sep.set_background_color(*self._bg_rgb)
        sep.set_thresholds(
            background_delta_e=self.bg_threshold.get(),
            cancellation_brightness=self.cancel_brightness.get(),
            cancellation_saturation=self.cancel_saturation.get())
        return sep

    def _preview_background(self):
        if self._bg_rgb is None:
            messagebox.showinfo("Sample First", "Click on the background area first.")
            return
        sep = self._get_separator()
        mask = sep._mask_background()
        self._show_masked(mask, "background")
        self.status_label.configure(
            text=f"Background preview: {int(mask.sum()):,} of {mask.size:,} pixels."
                 + (" No edge-connected matches." if self.bg_exterior_only.get() and not mask.any() else ""))

    def _skip_background(self):
        """Skip background removal for pre-cropped images with no background."""
        h, w = self.original_image.size[1], self.original_image.size[0]
        self._bg_mask = np.zeros((h, w), dtype=bool)
        self._separator = self._get_separator()
        self._current_step = 1
        self._update_step_ui()
        self.status_label.configure(text="Background skipped. Adjust cancellation thresholds.")
        self._show_image(self.original_image)

    def _lock_background(self):
        if self._bg_rgb is None:
            messagebox.showinfo("Sample First", "Click on the background area first.")
            return
        sep = self._get_separator()
        mask = sep._mask_background()
        if self.bg_exterior_only.get() and not mask.any():
            messagebox.showinfo(
                "No Exterior Matches",
                "No matching background pixels reach an image edge. "
                "Adjust the threshold, disable exterior-only, or Skip if no background is present."
            )
            return
        self._bg_mask = mask
        self._separator = sep
        n = int(np.sum(self._bg_mask))
        self._current_step = 1
        self._update_step_ui()
        self.status_label.configure(
            text=f"Background locked ({n:,} pixels). Now adjust cancellation thresholds.")
        # Show image with background removed
        arr = np.array(self.original_image).copy()
        arr[self._bg_mask] = [255, 255, 255]
        self._show_image(Image.fromarray(arr))

    # ================================================================== #
    # Step 1: Cancellation
    # ================================================================== #

    def _update_cancel_reference_summary(self):
        roles = [r for r in ("Ink 1", "Ink 2", "Paper", "Cancel")
                 if r in self._cancel_references]
        self.cancel_reference_summary.configure(
            text="Sampled: " + ", ".join(roles) if roles else "No references sampled")

    def _reference_mode_changed(self):
        if self.cancel_guided.get():
            self.status_label.configure(
                text="Select a reference type and click the image. Sample Ink 1 and Cancel first.")
        else:
            self.status_label.configure(text="Brightness/saturation mode. Preview or Add.")
        if self._cancel_mask is not None:
            self.status_label.configure(text="Prior passes remain accepted. Reset to start over.")

    def _show_cancel_original(self):
        # Reveal the underlying colors for reference sampling without
        # undoing previously accepted cancellation masks or changing zoom.
        self._current_pil = self.original_image
        self._render()

    def _clear_cancel_references(self):
        self._cancel_references.clear()
        self._update_cancel_reference_summary()
        self.status_label.configure(text="References cleared. Prior passes unchanged; Reset to clear.")

    def _sample_cancel_reference(self, event):
        if self._photo_ref is None or self._bg_mask is None:
            return
        x, y = self._canvas_to_image(event.x, event.y)
        w, h = self.original_image.size
        if not (0 <= x < w and 0 <= y < h):
            return
        role = self.cancel_reference_role.get()
        invalid = self._bg_mask
        if role != "Cancel" and self._cancel_mask is not None:
            invalid = invalid | self._cancel_mask
        if invalid[y, x]:
            self.status_label.configure(text="Choose a retained reference pixel, not an excluded region.")
            return
        # Match the existing 5-by-5 background sample size. The underlying
        # original image, not the cyan/magenta preview, supplies the RGB.
        y1, y2 = max(y - 2, 0), min(y + 3, h)
        x1, x2 = max(x - 2, 0), min(x + 3, w)
        valid = ~invalid[y1:y2, x1:x2]
        pixels = self._arr[y1:y2, x1:x2][valid]
        rgb = np.median(pixels, axis=0)
        self._cancel_references[role] = tuple(rgb.tolist())
        self._update_cancel_reference_summary()
        r, g, b = (int(round(v)) for v in rgb)
        self.status_label.configure(
            text=f"{role}: RGB({r}, {g}, {b}) from {len(pixels)} pixels. Select another reference or Preview.")

    def _cancel_candidates(self):
        # One candidate path shared by Preview, Add and the legacy Lock.
        try:
            if not self.cancel_guided.get():
                return (self._get_separator()._mask_cancellation(self._bg_mask),
                        np.zeros_like(self._bg_mask))
            refs = self._cancel_references
            if "Cancel" not in refs or "Ink 1" not in refs:
                messagebox.showinfo("Sample References", "Sample Ink 1 and Cancel before previewing.")
                return None
            from utils.reference_segmentation import reference_cancellation_masks
            protected = [refs[r] for r in ("Ink 1", "Ink 2", "Paper") if r in refs]
            return reference_cancellation_masks(
                self._arr, ~self._bg_mask, refs["Cancel"], protected,
                self.cancel_reference_distance.get(), self.cancel_reference_margin.get())
        except Exception as exc:
            messagebox.showerror("Cancellation Preview", str(exc))
            return None

    def _preview_cancel(self):
        """Preview what CURRENT thresholds would catch (cyan), plus already-added (magenta)."""
        if self._bg_mask is None:
            return
        candidates = self._cancel_candidates()
        if candidates is None:
            return
        new_cancel, withheld = candidates
        # Exclude already-accumulated pixels from the new detection
        if self._cancel_mask is not None:
            new_cancel = new_cancel & ~self._cancel_mask
            withheld = withheld & ~self._cancel_mask

        arr = np.array(self.original_image).copy()
        arr[self._bg_mask] = [255, 255, 255]
        # Show accumulated cancel in magenta, new preview in cyan
        if self._cancel_mask is not None:
            arr[self._cancel_mask] = [255, 0, 255]  # magenta = already added
        arr[withheld] = [255, 180, 0]  # amber = protected/uncertain, retained
        arr[new_cancel] = [0, 255, 255]  # cyan = would be added
        self._current_pil = Image.fromarray(arr)
        self._render()
        n_new = int(np.sum(new_cancel))
        n_total = n_new + (int(np.sum(self._cancel_mask)) if self._cancel_mask is not None else 0)
        self.status_label.configure(
            text=f"Preview: {n_new:,} new (cyan) + {n_total - n_new:,} added (magenta)"
                 + (f"; {int(withheld.sum()):,} retained (amber)" if self.cancel_guided.get() else ""))

    def _add_cancel_pass(self):
        """Add current threshold detection to the accumulated cancel mask."""
        if self._bg_mask is None:
            return
        candidates = self._cancel_candidates()
        if candidates is None:
            return
        new_cancel, _ = candidates
        if self._cancel_mask is None:
            self._cancel_mask = new_cancel
        else:
            self._cancel_mask = self._cancel_mask | new_cancel
        n = int(np.sum(self._cancel_mask))
        self.status_label.configure(
            text=f"Cancel accumulated: {n:,} pixels total. Adjust thresholds and Add more, or Lock.")
        # Show accumulated state
        arr = np.array(self.original_image).copy()
        arr[self._bg_mask] = [255, 255, 255]
        arr[self._cancel_mask] = [255, 0, 255]
        self._show_image(Image.fromarray(arr))

    def _use_black_ink_extractor(self, preview=False):
        """Run the Black Ink Extractor. Preview shows cyan, Add accumulates."""
        if self._bg_mask is None:
            return
        if self.cancel_guided.get():
            messagebox.showinfo("Reference Mode",
                                "Use Preview / + Add in reference mode, or disable it for Black Ink Extractor.")
            return
        try:
            from black_ink_extractor import extract_black_ink
            arr = np.array(self.original_image)
            _, black_mask, analysis = extract_black_ink(
                arr,
                black_threshold=self.cancel_brightness.get(),
                saturation_threshold=self.cancel_saturation.get()
            )
            # Exclude background pixels, but retain pixels that are strongly dark
            # regardless of the background mask.  Cancellation ink sitting over
            # uninked stamp areas (paper colour similar to background) was
            # previously lost because those pixels were included in _bg_mask.
            # The extract_black_ink thresholds already prevent a typical light
            # scan background from appearing here; we only need to guard against
            # genuinely dark scan backgrounds by keeping the exclusion, but
            # exempting pixels whose brightness is clearly below the threshold.
            brightness = np.mean(arr, axis=2)
            strong_black = brightness < (self.cancel_brightness.get() * 0.6)
            black_mask = black_mask & (~self._bg_mask | strong_black)

            view = np.array(self.original_image).copy()
            view[self._bg_mask] = [255, 255, 255]

            if preview:
                # Show what would be detected in cyan, existing in magenta
                if self._cancel_mask is not None:
                    new_only = black_mask & ~self._cancel_mask
                    view[self._cancel_mask] = [255, 0, 255]
                else:
                    new_only = black_mask
                view[new_only] = [0, 255, 255]
                n_new = int(np.sum(new_only))
                n_exist = int(np.sum(self._cancel_mask)) if self._cancel_mask is not None else 0
                self.status_label.configure(
                    text=f"Black Ink preview: {n_new:,} new (cyan) + {n_exist:,} existing (magenta). "
                         f"Coverage: {analysis['coverage_percentage']:.1f}%. Adjust or Add.")
            else:
                # Accumulate
                if self._cancel_mask is None:
                    self._cancel_mask = black_mask
                else:
                    self._cancel_mask = self._cancel_mask | black_mask
                view[self._cancel_mask] = [255, 0, 255]
                n = int(np.sum(self._cancel_mask))
                self.status_label.configure(
                    text=f"Black Ink added: {n:,} total cancel pixels. "
                         f"Coverage: {analysis['coverage_percentage']:.1f}%. Adjust or Lock.")

            self._show_image(Image.fromarray(view))
        except ImportError:
            messagebox.showerror("Not Available", "black_ink_extractor.py not found.")
        except Exception as e:
            messagebox.showerror("Extraction Error", f"Black Ink Extractor failed:\n\n{str(e)}")

    def _reset_cancel(self):
        """Clear all accumulated cancel detections."""
        self._cancel_mask = None
        self.status_label.configure(text="Cancel reset. Adjust thresholds and Preview/Add.")
        arr = np.array(self.original_image).copy()
        arr[self._bg_mask] = [255, 255, 255]
        self._show_image(Image.fromarray(arr))

    def _skip_cancel(self):
        """Skip cancellation removal (no postmark on this stamp)."""
        if self._bg_mask is None:
            return
        h, w = self._bg_mask.shape
        self._cancel_mask = np.zeros((h, w), dtype=bool)
        self._separator = self._get_separator()
        self._current_step = 2
        self._update_step_ui()
        self.status_label.configure(text="Cancellation skipped. Click Separate to split ink from paper.")
        arr = np.array(self.original_image).copy()
        arr[self._bg_mask] = [255, 255, 255]
        self._show_image(Image.fromarray(arr))

    def _lock_cancel(self):
        if self._bg_mask is None:
            return
        # If nothing was added yet, do a single pass with current thresholds
        if self._cancel_mask is None:
            if self.cancel_guided.get():
                messagebox.showinfo("Review First", "Preview and + Add the desired candidate mask before locking.")
                return
            candidates = self._cancel_candidates()
            if candidates is None:
                return
            self._cancel_mask = candidates[0]
        self._separator = self._get_separator()
        n = int(np.sum(self._cancel_mask))
        self._current_step = 2
        self._update_step_ui()
        self.status_label.configure(
            text=f"Cancellation locked ({n:,} pixels). Click Separate to split ink from paper.")
        arr = np.array(self.original_image).copy()
        arr[self._bg_mask] = [255, 255, 255]
        arr[self._cancel_mask] = [255, 255, 255]
        self._show_image(Image.fromarray(arr))

    # ================================================================== #
    # Step 2: Ink / Paper
    # ================================================================== #

    def _lock_ink_paper(self):
        if self._bg_mask is None or self._cancel_mask is None:
            return
        sep = self._get_separator()
        # Set the ink ΔE outlier filter from the UI
        sep.ink_outlier_delta_e = self.ink_delta_e_filter.get()
        sep.num_ink_colors = 2 if self._two_color_ink.get() else 1
        stamp_area = ~self._bg_mask & ~self._cancel_mask
        self._ink_mask, self._paper_mask = sep._separate_ink_paper(stamp_area)

        # Two-color split: k-means divides ink into dominant + secondary color
        if sep.num_ink_colors == 2 and self._ink_mask is not None and np.any(self._ink_mask):
            self._ink_mask, self._ink2_mask = sep._separate_ink_colors(self._ink_mask)
        else:
            self._ink2_mask = None

        self._separator = sep

        # Build a full LayerResult for the results step
        from utils.stamp_layer_separator import LayerResult
        r = LayerResult()
        r.background_mask = self._bg_mask
        r.cancellation_mask = self._cancel_mask
        r.ink_mask = self._ink_mask
        r.ink2_mask = self._ink2_mask
        r.paper_mask = self._paper_mask
        r.total_pixels = self._bg_mask.size
        r.background_pixels = int(np.sum(self._bg_mask))
        r.cancellation_pixels = int(np.sum(self._cancel_mask))
        r.ink_pixels = int(np.sum(self._ink_mask))
        r.ink2_pixels = int(np.sum(self._ink2_mask)) if self._ink2_mask is not None else 0
        r.paper_pixels = int(np.sum(self._paper_mask))
        stamp_total = r.ink_pixels + r.ink2_pixels + r.paper_pixels
        if stamp_total > 0:
            r.ink_percentage = r.ink_pixels / stamp_total * 100
            r.ink2_percentage = r.ink2_pixels / stamp_total * 100
            r.paper_percentage = r.paper_pixels / stamp_total * 100
        try:
            sep._compute_aggregates(r)
        except Exception as exc:
            # Keep visual segmentation/export available but never display a
            # preview-derived or partially computed analytical estimate.
            for prefix in ("ink", "ink2", "paper"):
                for suffix in ("aggregate_rgb", "aggregate_lab", "median_rgb", "median_lab"):
                    if hasattr(r, prefix + "_" + suffix):
                        setattr(r, prefix + "_" + suffix, None)
            messagebox.showwarning("Region measurements unavailable", str(exc))
        self._result = r

        # Update results display
        self._update_results_display(r)

        self._current_step = 3
        self._update_step_ui()
        self._show_layer("stamp")

    # ================================================================== #
    # Helpers
    # ================================================================== #

    def _get_image_basename(self) -> str:
        """Get the source image filename without extension for save naming."""
        if self._source_filename:
            return os.path.splitext(os.path.basename(self._source_filename))[0]
        return "stamp"

    def _show_masked(self, mask, label="preview"):
        """Show image with masked pixels replaced by white."""
        arr = np.array(self.original_image)
        out = arr.copy()
        out[mask] = [255, 255, 255]
        self._show_image(Image.fromarray(out))

    def _show_layer(self, layer):
        self._current_layer_name = layer
        if layer == "original":
            self._show_image(self.original_image)
            return
        if self._result is None or self._separator is None:
            return
        checker = self._use_checkerboard.get()
        self._show_image(self._separator.get_layer_image(
            self._result, layer, checkerboard=checker))

    def _refresh_current_layer(self):
        """Re-render the current layer view (called when checkerboard toggles)."""
        layer = getattr(self, '_current_layer_name', None)
        if layer:
            self._show_layer(layer)

    def _export_authenticated_layer(self, layer_name, mask, output_path):
        """Export an aligned layer using authenticated original RGB16 pixels."""
        if not self._authenticated_alignment:
            raise ValueError(
                "Native-layer export requires authenticated alignment"
            )

        if (
            self._alignment_record is None
            or self._alignment_source_image is None
            or not self._source_filename
        ):
            raise ValueError("Authenticated alignment information missing")

        from utils.native_layer_export import export_native_layer

        output, companion = export_native_layer(
            aligned_path=self._source_filename,
            output_path=output_path,
            layer_type=layer_name,
            aligned_mask=mask,
        )

        return output, companion

    def _open_layer_in_stampz(self):
        """Save the currently viewed layer and open it in StampZ's main window."""
        if self._result is None or self._separator is None:
            messagebox.showinfo("Not Ready", "Complete separation first.")
            return
        layer = getattr(self, '_current_layer_name', 'ink')
        if layer == 'original':
            messagebox.showinfo("Select Region", "Select a masked region or Whole stamp to open.")
            return
        import tempfile
        base = self._get_image_basename()
        mask = {'ink': self._result.ink_mask,
                'ink2': self._result.ink2_mask,
                'paper': self._result.paper_mask,
                'cancellation': self._result.cancellation_mask,
                'stamp': self._result.stamp_mask}.get(layer)
        if mask is None:
            return

        if self._authenticated_alignment:
            try:
                from tempfile import mkdtemp

                # Each Open operation gets a unique directory.
                # Never overwrite an existing analytical layer.
                temp_dir = mkdtemp(prefix="stampz_native_layer_")
                native_path = os.path.join(
                    temp_dir, f"{base}_{layer}.tif"
                )

                output, companion = (
                    self._export_authenticated_layer(
                        layer, mask, native_path
                    )
                )

                if self._app and hasattr(self._app, 'open_image'):
                    self._app.open_image(str(output))
                    self.status_label.configure(
                        text=f"Opened authenticated {layer} layer in StampZ."
                    )
                else:
                    messagebox.showinfo(
                        "Native Layer Saved",
                        f"Authenticated layer saved to:\\n{output}\\n\\n"
                        f"Provenance:\\n{companion}"
                    )

            except Exception as exc:
                messagebox.showerror(
                    "Native Layer Open Failed",
                    f"Could not open authenticated {layer} layer:\\n\\n"
                    f"{exc}\\n\\nNo 8-bit fallback was performed."
                )

            return

        if self._16bit_source is not None:
            # Preserve 16-bit depth — save as TIFF so StampZ can use full precision
            try:
                ext = '.tif'
                if self._source_filename:
                    src_dir = os.path.dirname(self._source_filename)
                    path = os.path.join(src_dir, f"{base}_{layer}{ext}")
                else:
                    path = os.path.join(tempfile.gettempdir(), f"{base}_{layer}{ext}")
                self._write_local_tiff(path, mask)
            except Exception as e:
                messagebox.showerror("16-bit export failed", f"{e}\nNo 8-bit fallback was performed.")
                return
        if self._16bit_source is None:
            arr = np.array(self.original_image)
            rgba = np.full((arr.shape[0], arr.shape[1], 4), 255, dtype=np.uint8)
            rgba[mask, :3] = arr[mask]
            rgba[mask, 3] = 255
            rgba[~mask, :3] = 255
            rgba[~mask, 3] = 0
            if self._source_filename:
                src_dir = os.path.dirname(self._source_filename)
                path = os.path.join(src_dir, f"{base}_{layer}.png")
            else:
                path = os.path.join(tempfile.gettempdir(), f"{base}_{layer}.png")
            Image.fromarray(rgba, 'RGBA').save(path)
        if self._app and hasattr(self._app, 'open_image'):
            self._app.open_image(path)
            self.status_label.configure(text=f"Opened {os.path.basename(path)} in StampZ.")
        else:
            messagebox.showinfo("Saved", f"Layer saved to:\n{path}\n\nOpen it manually in StampZ.")

    def _update_results_display(self, r):
        from utils.segmentation_analytics import lab_swatch
        two_color = r.ink2_mask is not None and r.ink2_pixels > 0
        for label, swatch in ((self._ink_values_label, self._ink_swatch),
                              (self._ink2_values_label, self._ink2_swatch),
                              (self._paper_values_label, self._paper_swatch)):
            label.configure(text="Region measurement unavailable")
            swatch.configure(bg="#808080")
        if two_color:
            self.results_label.configure(
                text=f"Separation: {r.ink_pixels:,} Ink 1 / {r.ink2_pixels:,} Ink 2 / {r.paper_pixels:,} paper. Save regions to analyze."
            )
        else:
            self.results_label.configure(
                text=f"Separation complete: {r.ink_pixels:,} ink / {r.paper_pixels:,} paper pixels. Save regions to analyze."
            )
        # Show color info panel
        self._color_info_frame.pack(fill=tk.X, padx=8, pady=(0, 8))
        # Ink 1 values
        if r.ink_aggregate_lab and r.ink_aggregate_rgb:
            L, a, b = r.ink_aggregate_lab
            ir, ig, ib = r.ink_aggregate_rgb
            lbl = "Ink 1:" if two_color else "Ink:"
            self._ink_values_label.configure(
                text=f"{lbl}  L*={L:.1f}  a*={a:.1f}  b*={b:.1f}   │   Source R={ir:.0f}  G={ig:.0f}  B={ib:.0f}"
            )
            sr, sg, sb = lab_swatch(r.ink_aggregate_lab)
            self._ink_swatch.configure(bg=f"#{sr:02x}{sg:02x}{sb:02x}")
        # Ink 2 values (bicolor stamps)
        if two_color and r.ink2_aggregate_lab and r.ink2_aggregate_rgb:
            L2, a2, b2 = r.ink2_aggregate_lab
            ir2, ig2, ib2 = r.ink2_aggregate_rgb
            self._ink2_values_label.configure(
                text=f"Ink 2:  L*={L2:.1f}  a*={a2:.1f}  b*={b2:.1f}   │   Source R={ir2:.0f}  G={ig2:.0f}  B={ib2:.0f}"
            )
            sr, sg, sb = lab_swatch(r.ink2_aggregate_lab)
            self._ink2_swatch.configure(bg=f"#{sr:02x}{sg:02x}{sb:02x}")
            self._ink2_info_frame.pack(fill=tk.X, padx=12, pady=(2, 0))
        else:
            self._ink2_info_frame.pack_forget()
        # Paper values
        if r.paper_aggregate_lab and r.paper_aggregate_rgb:
            L, a, b = r.paper_aggregate_lab
            pr, pg, pb = r.paper_aggregate_rgb
            self._paper_values_label.configure(
                text=f"Paper:  L*={L:.1f}  a*={a:.1f}  b*={b:.1f}   │   Source R={pr:.0f}  G={pg:.0f}  B={pb:.0f}"
            )
            sr, sg, sb = lab_swatch(r.paper_aggregate_lab)
            self._paper_swatch.configure(bg=f"#{sr:02x}{sg:02x}{sb:02x}")

    # ================================================================== #
    # Save
    # ================================================================== #

    def _save_layers(self):
        if self._result is None:
            messagebox.showinfo("Not Ready", "Complete all steps first.")
            return
        # Default to source image's folder
        initial_dir = None
        if self._source_filename:
            initial_dir = os.path.dirname(self._source_filename)
        d = filedialog.askdirectory(
            title="Save region images", parent=self.root,
            initialdir=initial_dir)
        if not d:
            return
        # Build list of selected layers
        selected = []
        if self._save_ink.get(): selected.append('ink')
        if self._save_ink2.get() and self._result.ink2_mask is not None: selected.append('ink2')
        if self._save_paper.get(): selected.append('paper')
        if self._save_cancel.get(): selected.append('cancellation')
        if self._save_stamp.get(): selected.append('stamp')
        if not selected:
            messagebox.showinfo("Nothing Selected", "Check at least one region to save.")
            return
        base = self._get_image_basename()
        use_16bit = self._16bit_source is not None
        saved_as = []
        for ln in selected:
            # Save with alpha channel — masked-out areas become transparent
            mask = {'ink': self._result.ink_mask,
                    'ink2': self._result.ink2_mask,
                    'paper': self._result.paper_mask,
                    'cancellation': self._result.cancellation_mask,
                    'stamp': self._result.stamp_mask}.get(ln)
            if mask is not None:
                if self._authenticated_alignment:
                    try:
                        out_path = os.path.join(
                            d, f"{base}_{ln}.tif"
                        )

                        output, companion = (
                            self._export_authenticated_layer(
                                ln, mask, out_path
                            )
                        )

                        saved_as.append(
                            f"{ln}: authenticated native RGB16 TIFF"
                        )
                        continue

                    except Exception as exc:
                        messagebox.showerror(
                            "Native Layer Export Failed",
                            f"Could not export {ln}:\\n\\n{exc}\\n\\n"
                            "No 8-bit fallback was performed."
                        )
                        return

                if use_16bit:
                    # Preserve 16-bit depth from the original TIFF scan.
                    # tifffile handles uint16 RGBA natively; PNG 16-bit RGBA
                    # is not reliably supported by PIL.
                    try:
                        out_path = os.path.join(d, f"{base}_{ln}.tif")
                        self._write_local_tiff(out_path, mask)
                        saved_as.append(f"{ln}: 16-bit TIFF")
                        continue
                    except Exception as e:
                        messagebox.showerror("16-bit export failed", f"{e}\nNo 8-bit fallback was performed.")
                        return
                # 8-bit fallback (or tifffile unavailable)
                arr = np.array(self.original_image)
                rgba = np.full((arr.shape[0], arr.shape[1], 4), 255, dtype=np.uint8)
                rgba[mask, :3] = arr[mask]   # visible pixels keep original color
                rgba[mask, 3] = 255          # visible pixels fully opaque
                rgba[~mask, :3] = 255        # non-visible pixels white RGB
                rgba[~mask, 3] = 0           # non-visible pixels fully transparent
                Image.fromarray(rgba, 'RGBA').save(
                    os.path.join(d, f"{base}_{ln}.png"))
                saved_as.append(f"{ln}: 8-bit PNG")
            else:
                self._separator.get_layer_image(self._result, ln).save(
                    os.path.join(d, f"{base}_{ln}.png"))
                saved_as.append(f"{ln}: 8-bit PNG")
        depth_note = "16-bit TIFF" if use_16bit else "8-bit PNG"
        messagebox.showinfo("Saved",
            f"Region images saved to:\n{d}\n\n"
            f"Format: {depth_note} (matches source image bit depth)")

    # ================================================================== #
    # Compare ink to library
    # ================================================================== #

    def _compare_to_library(self):
        """Open the Color Library Manager with the ink aggregate injected
        into the Results/Compare tabs as a pre-computed sample."""
        if self._result is None or self._result.ink_aggregate_lab is None:
            messagebox.showinfo("Not Ready", "Complete all steps first.")
            return

        ink_rgb = self._result.ink_aggregate_rgb
        ink_lab = self._result.ink_aggregate_lab
        if ink_rgb is None:
            messagebox.showinfo("No Data", "Ink aggregate RGB not available.")
            return

        try:
            from gui.color_library_manager import ColorLibraryManager
            from utils.color_library import ColorLibrary

            # Open the library manager
            mgr = ColorLibraryManager(parent=self.root)

            # Ensure it has a library loaded
            if not mgr.library:
                from utils.path_utils import get_color_libraries_dir
                lib_dir = get_color_libraries_dir()
                db_files = sorted(
                    f for f in os.listdir(lib_dir) if f.endswith('_library.db')
                ) if os.path.isdir(lib_dir) else []
                if db_files:
                    mgr.library = ColorLibrary(db_files[0][:-11])

            # Inject the ink aggregate as a synthetic sample into the
            # Results tab — bypasses set_analyzed_data (which re-samples
            # from the image) and directly populates sample_points.
            rgb = (float(ink_rgb[0]), float(ink_rgb[1]), float(ink_rgb[2]))
            sample_point = {
                'rgb': rgb,
                'rgb_stddev': None,
                'lab_stddev': None,
                'position': (0, 0),
                'enabled': tk.BooleanVar(value=True),
                'is_paper': tk.BooleanVar(value=False),
                'index': 1,
                'type': 'aggregate',
                'size': (0, 0),
                'anchor': 'center',
            }

            rm = mgr.results_manager
            rm.current_file_path = "Layer Separator — Ink Aggregate"
            rm.current_image = self.original_image
            rm.sample_points = [sample_point]
            rm.filename_label.config(text="Image Segmentation — Printed Ink Aggregate")
            rm._display_sample_points()
            rm._update_average_display()

            # Populate Compare tab with precomputed data (no file needed)
            if hasattr(mgr, 'comparison_manager'):
                try:
                    mgr.comparison_manager.set_precomputed_data(
                        rgb=rgb, lab=ink_lab,
                        label=f"Ink Aggregate — {self._get_image_basename()}"
                    )
                except Exception as e:
                    print(f"DEBUG: Compare tab precomputed injection failed: {e}")

            # Switch to Compare tab and bring to front
            mgr.notebook.select(2)
            mgr.root.update()
            mgr.root.lift()
            mgr.root.focus_force()

        except Exception as e:
            import traceback
            traceback.print_exc()
            messagebox.showerror("Compare Error", f"Failed:\n\n{str(e)}")


def open_layer_separator(parent, pil_image, image_filename=None, app=None):
    """Convenience function to open the dialog."""
    return LayerSeparatorDialog(parent, pil_image, image_filename=image_filename, app=app)
