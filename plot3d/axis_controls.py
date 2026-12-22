import math
import tkinter as tk
from tkinter import ttk

def create_button_frame(parent, on_refresh, on_plotly_view=None):
    """Create a frame with refresh and plotly buttons"""
    button_frame = tk.Frame(parent)
    refresh_button = tk.Button(button_frame, text='Refresh Data', command=on_refresh)
    refresh_button.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=2, pady=2)
    
    if on_plotly_view:
        plotly_button = tk.Button(
            button_frame, 
            text='🔍 Interactive View', 
            command=on_plotly_view,
            bg='#E8F4F8'  # Light blue background
        )
        plotly_button.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=2, pady=2)
    
    return button_frame

class AxisControls(tk.LabelFrame):
    def __init__(self, parent, axis_vars, on_update=None):
        super().__init__(parent, text="Axis Range Adjust", font=('Arial', 9, 'bold'))
        self.parent = parent
        self.axis_vars = axis_vars
        self.on_update = on_update
        self.using_rgb = False  # Default to L*a*b* mode
        
        # Create shared variables for all axes
        self.min_var = tk.StringVar(value="0.0")
        self.max_var = tk.StringVar(value="1.0")
        self.aspect_mode = tk.StringVar(value="Cubic")
        self._applied_aspect_mode = "Cubic"
        self.range_fields = {
            'x': (self.min_var, self.max_var),
            'y': (tk.StringVar(value="0.0"), tk.StringVar(value="1.0")),
            'z': (tk.StringVar(value="0.0"), tk.StringVar(value="1.0")),
        }
        
        # Create variables for tick label visibility
        self.x_tick_visible = tk.BooleanVar(value=True)
        self.y_tick_visible = tk.BooleanVar(value=True)
        self.z_tick_visible = tk.BooleanVar(value=True)
        
        # Create controls
        self._create_controls()
    def _create_controls(self):
        # Main container
        control_frame = tk.Frame(self)
        control_frame.grid(padx=2, pady=2)
        
        # Range entry frame
        range_frame = tk.Frame(control_frame)
        range_frame.grid(row=0, column=0, sticky='ew')
        
        ttk.Label(range_frame, text="3D aspect:").grid(row=0, column=0, padx=2)
        ttk.Combobox(range_frame, textvariable=self.aspect_mode,
                     values=("Cubic", "Proportional", "Stretch to fit"),
                     state="readonly", width=16).grid(row=0, column=1, columnspan=3)
        self._range_rows = []
        for row, (axis, fields) in enumerate(self.range_fields.items(), 1):
            label = ttk.Label(range_frame, text=axis.upper())
            lo = ttk.Entry(range_frame, textvariable=fields[0], width=7)
            mid = ttk.Label(range_frame, text="to")
            hi = ttk.Entry(range_frame, textvariable=fields[1], width=7)
            widgets = (label, lo, mid, hi)
            for col, widget in enumerate(widgets):
                widget.grid(row=row, column=col, padx=2)
            self._range_rows.append(widgets)
        self.aspect_mode.trace_add("write", lambda *_: self._update_range_rows())
        self._update_range_rows()

        # Button frame under the range controls
        button_frame = tk.Frame(control_frame)
        button_frame.grid(row=1, column=0, sticky='ew', pady=(2, 0))
        
        # Apply and Reset buttons in the button frame
        tk.Button(
            button_frame,
            text="Apply",
            command=self._apply_changes,
            width=8
        ).grid(row=0, column=0, padx=1)
        
        tk.Button(
            button_frame,
            text="Reset",
            command=self._reset_range,
            width=8
        ).grid(row=0, column=1, padx=1)
        
        # Tick label visibility frame
        tick_frame = tk.Frame(control_frame)
        tick_frame.grid(row=2, column=0, sticky='ew', pady=(2, 0))
        
        # Label for tick visibility section
        tk.Label(tick_frame, text="Show Tick Labels:", anchor='w').grid(row=0, column=0, sticky='w', columnspan=3, padx=2)
        
        # X axis tick label checkbox - save reference to update text later
        self.x_checkbox = tk.Checkbutton(
            tick_frame,
            text="L* (Lightness)",  # Initial label
            variable=self.x_tick_visible,
            command=self._on_tick_visibility_changed
        )
        self.x_checkbox.grid(row=1, column=0, sticky='w', padx=2)
        
        # Y axis tick label checkbox - save reference to update text later
        self.y_checkbox = tk.Checkbutton(
            tick_frame,
            text="a* (Green-Red)",  # Initial label
            variable=self.y_tick_visible,
            command=self._on_tick_visibility_changed
        )
        self.y_checkbox.grid(row=1, column=1, sticky='w', padx=2)
        
        # Z axis tick label checkbox - save reference to update text later
        self.z_checkbox = tk.Checkbutton(
            tick_frame,
            text="b* (Blue-Yellow)",  # Initial label
            variable=self.z_tick_visible,
            command=self._on_tick_visibility_changed
        )
        self.z_checkbox.grid(row=1, column=2, sticky='w', padx=2)
    
    def _on_tick_visibility_changed(self):
        """Called when any tick label visibility checkbox is toggled"""
        if self.on_update:
            self.on_update()
    
    def _update_range_rows(self):
        cubic = self.aspect_mode.get() == "Cubic"
        self._range_rows[0][0].configure(text="All" if cubic else "X")
        for row in self._range_rows[1:]:
            for widget in row:
                if cubic:
                    widget.grid_remove()
                else:
                    widget.grid()

    def _apply_changes(self):
        mode = self.aspect_mode.get()
        try:
            axes = ('x',) if mode == "Cubic" else ('x', 'y', 'z')
            ranges = {axis: tuple(float(v.get()) for v in self.range_fields[axis])
                      for axis in axes}
            if any(not math.isfinite(lo) or not math.isfinite(hi) or lo >= hi
                   for lo, hi in ranges.values()):
                raise ValueError("Invalid range")
            if mode == "Cubic":
                ranges = dict.fromkeys(('x', 'y', 'z'), ranges['x'])
            for axis, (lo, hi) in ranges.items():
                self.axis_vars[f'{axis}_min'].set(lo)
                self.axis_vars[f'{axis}_max'].set(hi)
                for field, value in zip(self.range_fields[axis], (lo, hi)):
                    field.set(str(value))
            self._applied_aspect_mode = mode
            if self.on_update:
                self.on_update()
        except (ValueError, tk.TclError):
            from tkinter import messagebox
            messagebox.showerror("Invalid Range", "Enter finite minimum and maximum values, with minimum < maximum.", parent=self)

    def _reset_range(self):
        for fields in self.range_fields.values():
            fields[0].set("0.0")
            fields[1].set("1.0")
        self._apply_changes()

    def update_checkbox_labels(self, using_rgb=False):
        """Update the checkbox labels based on the axis labeling system"""
        self.using_rgb = using_rgb
        
        if using_rgb:
            # RGB mode
            self.x_checkbox.config(text="R (Red)")
            self.y_checkbox.config(text="G (Green)")
            self.z_checkbox.config(text="B (Blue)")
        else:
            # L*a*b* mode
            self.x_checkbox.config(text="L* (Lightness)")
            self.y_checkbox.config(text="a* (Green-Red)")
            self.z_checkbox.config(text="b* (Blue-Yellow)")
