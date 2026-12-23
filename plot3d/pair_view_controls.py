"""Interactive, camera-only navigation around a rendered pair or trendline."""
import math
import tkinter as tk
from tkinter import ttk
import numpy as np

from .pair_geometry import (pair_camera, pair_limits, pair_angles_from_camera,
                            visible_linear_trend_axis)
from .trend_depth import MODES, apply_trend_depth


class PairViewControls(ttk.LabelFrame):
    def __init__(self, master, app):
        super().__init__(master, text="Data-derived navigation")
        self.app = app
        self.axis_source = tk.StringVar(master=self, value="Object pair")
        self.a = tk.StringVar(master=self)
        self.b = tk.StringVar(master=self)
        self.angle = tk.DoubleVar(master=self, value=0)
        self.angle_label = tk.StringVar(master=self, value="0.0")
        self.inclination = tk.DoubleVar(master=self, value=90)
        self.inclination_label = tk.StringVar(master=self, value="90.0")
        self._syncing = False
        self.status = tk.StringVar(master=self, value="Load visible spheres / ellipsoids.")
        self._pending = None
        self.depth_mode = tk.StringVar(master=self, value="Off")
        self.depth_opacity = tk.DoubleVar(master=self, value=50)
        self.depth_label = tk.StringVar(master=self, value="50%")
        self.depth_status = tk.StringVar(master=self)
        self._depth_was_active = False

        ttk.Label(self, text="Axis source").grid(row=0, column=0, padx=3)
        source = ttk.Combobox(self, textvariable=self.axis_source,
                              values=("Object pair", "Linear trendline"),
                              state="readonly", width=24)
        source.grid(row=0, column=1, columnspan=2, sticky="ew", padx=3, pady=3)
        source.bind("<<ComboboxSelected>>", self._source_changed)
        self.load_button = ttk.Button(self, text="Load visible objects", command=self.load_objects)
        self.load_button.grid(row=1, column=0, columnspan=3, sticky="ew", padx=3, pady=3)
        self.selectors = []
        for row, (name, var) in enumerate((("A", self.a), ("B", self.b)), 2):
            ttk.Label(self, text=name).grid(row=row, column=0, padx=3)
            selector = ttk.Combobox(self, textvariable=var, width=24, state="readonly",
                                    postcommand=self.load_objects)
            selector.grid(row=row, column=1, columnspan=2, sticky="ew", padx=3, pady=2)
            self.selectors.append(selector)
            selector.bind("<<ComboboxSelected>>", self._sync_from_camera)
        for col, (name, command) in enumerate((
                ("Focus axis", lambda: self._navigate("focus")),
                ("Along axis", lambda: self._preset(0)),
                ("Across axis", self._across))):
            ttk.Button(self, text=name, command=command).grid(
                row=4, column=col, sticky="ew", padx=2, pady=4)
        ttk.Label(self, text="Inclination (°)").grid(row=5, column=0, sticky="w", padx=3)
        inclination_slider = ttk.Scale(self, from_=0, to=180, variable=self.inclination,
                                      command=self._queue_inclination)
        inclination_slider.grid(row=5, column=1, sticky="ew", padx=3)
        self._angle_spinbox(5, self.inclination, self.inclination_label, 180)
        ttk.Label(self, text="Orbit (°)").grid(row=6, column=0, sticky="w", padx=3)
        orbit_slider = ttk.Scale(self, from_=0, to=360, variable=self.angle,
                                 command=self._queue_orbit)
        orbit_slider.grid(row=6, column=1, sticky="ew", padx=3)
        self._angle_spinbox(6, self.angle, self.angle_label, 360)
        for slider in (inclination_slider, orbit_slider):
            slider.bind("<ButtonPress-1>", self._sync_from_camera)
        ttk.Button(self, text="−15° orbit", command=lambda: self._step(-15)).grid(
            row=7, column=0, sticky="ew", padx=2)
        ttk.Button(self, text="+15° orbit", command=lambda: self._step(15)).grid(
            row=7, column=2, sticky="ew", padx=2)
        ttk.Label(self, textvariable=self.status, wraplength=290, justify="left").grid(
            row=8, column=0, columnspan=3, sticky="w", padx=3, pady=4)
        ttk.Separator(self).grid(row=9, column=0, columnspan=3, sticky="ew", pady=3)
        ttk.Label(self, text="Depth assist").grid(row=10, column=0, sticky="w", padx=3)
        depth_selector = ttk.Combobox(self, textvariable=self.depth_mode,
                                      values=MODES, state="readonly", width=18)
        depth_selector.grid(row=10, column=1, columnspan=2, sticky="ew", padx=3)
        depth_selector.bind("<<ComboboxSelected>>", self._depth_changed)
        ttk.Label(self, text="Opacity").grid(row=11, column=0, sticky="w", padx=3)
        ttk.Scale(self, from_=10, to=100, variable=self.depth_opacity,
                  command=self._depth_changed).grid(row=11, column=1, sticky="ew", padx=3)
        ttk.Label(self, textvariable=self.depth_label, width=5).grid(row=11, column=2)
        ttk.Label(self, textvariable=self.depth_status, wraplength=290,
                  justify="left").grid(row=12, column=0, columnspan=3, sticky="w", padx=3)
        self._mouse_release_id = app.canvas.mpl_connect(
            "button_release_event", self._on_plot_release)
        self.columnconfigure(1, weight=1)

    def _angle_spinbox(self, row, angle, text, maximum):
        """Use separate entry text so incomplete typing never corrupts a slider."""
        commit = lambda: self._commit_angle(angle, text, maximum)
        spinbox = ttk.Spinbox(self, from_=0, to=maximum, increment=1,
                              format="%.1f", textvariable=text, width=6,
                              wrap=(maximum == 360), command=commit)
        spinbox.grid(row=row, column=2, padx=3)
        spinbox.bind("<Return>", lambda event: commit())
        spinbox.bind("<FocusOut>", lambda event: commit())
        return spinbox

    def _commit_angle(self, angle, text, maximum):
        current = angle.get()
        try:
            value = float(text.get())
            if not math.isfinite(value):
                raise ValueError("Angle must be finite")
        except (ValueError, tk.TclError):
            text.set(f"{current:.1f}")
            return
        value = round(max(0.0, min(float(maximum), value)), 1)
        text.set(f"{value:.1f}")
        # Leaving an unchanged entry should not move the camera or quantize
        # the angle obtained by dragging the slider / rotating with the mouse.
        if value == round(current, 1) or self._syncing:
            return
        self._syncing = True
        try:
            angle.set(value)
        finally:
            self._syncing = False
        self._schedule_view()

    def _depth_changed(self, event=None):
        self.depth_label.set(f"{self.depth_opacity.get():.0f}%")
        self.app.canvas.draw_idle()

    def update_depth(self):
        """Called before drawing, after any mouse, knob, orbit or zoom change."""
        app = self.app
        ax = app.current_ax
        mode = self.depth_mode.get()
        status = ""
        if mode != "Off" and (app._cylindrical_mode or app._is_2d_mode()):
            mode = "Off"
            status = "Cartesian 3D only."
        elif mode != "Off" and not app.show_trendline.get():
            mode = "Off"
            status = "Enable Linear Equation in Trend Lines."
        if mode != "Off" or self._depth_was_active:
            result = apply_trend_depth(ax, mode, self.depth_opacity.get()/100)
            status = status or result
        self._depth_was_active = mode != "Off"
        if self.depth_status.get() != status:
            self.depth_status.set(status)

    def _cartesian_axis(self):
        app = self.app
        ax = app.current_ax
        if app._cylindrical_mode or app._is_2d_mode() or not hasattr(ax, "get_zlim"):
            raise ValueError("Data-derived navigation is available in Cartesian 3D view.")
        return ax

    def _source_changed(self, event=None):
        self._cancel_pending()
        is_trend = self.axis_source.get() == "Linear trendline"
        self.load_button.configure(state="disabled" if is_trend else "normal")
        for selector in self.selectors:
            selector.configure(state="disabled" if is_trend else "readonly")
        try:
            self._pair()
            self.status.set("Linear trendline axis selected." if is_trend else "Object pair selected.")
        except ValueError as exc:
            self.status.set(str(exc))
        self._sync_from_camera()

    def _objects(self):
        app = self.app
        ax = self._cartesian_axis()
        objects = []
        if app.show_spheres_layer.get() and app.sphere_manager.ax is ax:
            objects.extend(app.sphere_manager.navigation_objects)
        if app.ellipsoid_manager.is_master_visible() and app.ellipsoid_manager.ax is ax:
            objects.extend(app.ellipsoid_manager.navigation_objects)
        return {obj.label: obj for obj in objects}

    def load_objects(self):
        try:
            labels = list(self._objects())
        except ValueError as exc:
            for selector in self.selectors:
                selector.configure(values=())
            self.status.set(str(exc))
            return
        for selector in self.selectors:
            selector.configure(values=labels)
        if self.a.get() not in labels:
            self.a.set(labels[0] if labels else "")
        if self.b.get() not in labels or self.b.get() == self.a.get():
            self.b.set(next((label for label in labels if label != self.a.get()), ""))
        if labels:
            self.status.set(f"{len(labels)} visible objects. Select two." if len(labels) >= 2
                            else "Show at least two objects.")
        else:
            self.status.set("No visible spheres or ellipsoids.")
        self._sync_from_camera()

    def _pair(self):
        if self.axis_source.get() == "Linear trendline":
            ax = self._cartesian_axis()
            if not self.app.show_trendline.get():
                raise ValueError("Enable Linear Equation in Trend Lines.")
            return visible_linear_trend_axis(ax)
        objects = self._objects()
        a, b = objects.get(self.a.get()), objects.get(self.b.get())
        if a is None or b is None or a == b:
            raise ValueError("Load visible objects and select two distinct objects.")
        return a, b

    def _set_angles(self, inclination, orbit):
        self._syncing = True
        try:
            self.inclination.set(inclination)
            self.inclination_label.set(f"{inclination:.1f}")
            self.angle.set(orbit)
            self.angle_label.set(f"{orbit:.1f}")
        finally:
            self._syncing = False

    def _sync_from_camera(self, event=None):
        if self._pending is not None:
            return
        try:
            a, b = self._pair()
            ax = self.app.current_ax
            inclination, orbit = pair_angles_from_camera(
                a, b, (ax.get_xlim(), ax.get_ylim(), ax.get_zlim()),
                ax.get_box_aspect(), ax.elev, ax.azim, ax.roll)
            self._set_angles(inclination, orbit)
        except (ValueError, AttributeError):
            pass

    def _on_plot_release(self, event):
        if event.inaxes is self.app.current_ax:
            self._sync_from_camera()

    def _cancel_pending(self):
        if self._pending is not None:
            self.after_cancel(self._pending)
            self._pending = None

    def destroy(self):
        self._cancel_pending()
        self.app.canvas.mpl_disconnect(self._mouse_release_id)
        super().destroy()

    def _preset(self, inclination):
        self._cancel_pending()
        self._sync_from_camera()
        self._set_angles(inclination, self.angle.get())
        self._navigate("orbit")

    def _across(self):
        self._preset(90)

    def _step(self, change):
        self._cancel_pending()
        self._sync_from_camera()
        value = (self.angle.get() + change) % 360
        self._set_angles(self.inclination.get(), value)
        self._navigate("orbit")

    def _queue_inclination(self, value):
        if not self._syncing:
            self.inclination_label.set(f"{float(value):.1f}")
            self._schedule_view()

    def _queue_orbit(self, value):
        if not self._syncing:
            self.angle_label.set(f"{float(value):.1f}")
            self._schedule_view()

    def _schedule_view(self):
        if self._pending is None:
            self._pending = self.after_idle(self._run_orbit)

    def _run_orbit(self):
        self._pending = None
        self._navigate("orbit")

    def _navigate(self, mode):
        self._cancel_pending()
        app = self.app
        try:
            a, b = self._pair()
            limits = pair_limits(a, b)
            ax = app.current_ax
            current = (ax.get_xlim(), ax.get_ylim(), ax.get_zlim())
            # A true orbit uses the pair midpoint, not the global plot center.
            # Keep zoom if it is already centered, unless Focus is requested.
            if mode == "focus" or not np.allclose(np.mean(current, axis=1),
                                                   np.mean(limits, axis=1), atol=1e-10, rtol=0):
                if mode != "focus" and self.axis_source.get() == "Linear trendline":
                    # Keep the current zoom when first orbiting a trendline.
                    midpoint = np.mean(limits, axis=1)
                    half = np.diff(current, axis=1).ravel() / 2
                    limits = tuple(zip(midpoint - half, midpoint + half))
                for set_limit, pair in zip((ax.set_xlim, ax.set_ylim, ax.set_zlim), limits):
                    set_limit(pair)
                app._apply_cartesian_aspect(ax)
                app.zoom_controls.update_current_limits()
            if mode != "focus":
                angles = pair_camera(a, b, (ax.get_xlim(), ax.get_ylim(), ax.get_zlim()),
                                     ax.get_box_aspect(), mode, self.angle.get(),
                                     inclination=self.inclination.get())
                # Use the live camera only: no reload, fit, or change to source data.
                ax.view_init(elev=angles[0], azim=angles[1], roll=angles[2])
                app.rotation_controls.update_values(*angles)
            else:
                app.rotation_controls.update_values(ax.elev, ax.azim, ax.roll)
                self._sync_from_camera()
            app.canvas.draw_idle()
            d = np.linalg.norm(np.asarray(b.center) - np.asarray(a.center))
            label = "Trendline length" if self.axis_source.get() == "Linear trendline" else "Center separation"
            self.status.set(f"{label}: {d:.4f} plot units")
        except (ValueError, AttributeError) as exc:
            self.status.set(str(exc))
