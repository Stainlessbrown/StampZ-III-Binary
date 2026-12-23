"""Modeless, responsive window for the Plot3D controls."""
import tkinter as tk
from tkinter import ttk


def column_count(available_width, panel_width):
    """Fit up to three usable-width panel columns."""
    return max(1, min(3, available_width // max(1, panel_width)))


class ControlWorkspace(tk.Toplevel):
    """Own the controls, not the data or the Matplotlib canvas."""

    MIN_PANEL_WIDTH = 430

    def __init__(self, plot_window):
        super().__init__(plot_window)
        self.withdraw()
        self.title(f"{plot_window.title()} — Controls")
        self.resizable(True, True)
        self.minsize(300, 260)
        # No transient/grab: both windows can be used and moved independently.
        self.protocol("WM_DELETE_WINDOW", self.withdraw)
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        self.canvas = tk.Canvas(self, highlightthickness=0)
        self.canvas.grid(row=0, column=0, sticky="nsew")
        vertical = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        vertical.grid(row=0, column=1, sticky="ns")
        self.horizontal = ttk.Scrollbar(self, orient="horizontal", command=self.canvas.xview)
        self.horizontal.grid(row=1, column=0, sticky="ew")
        self.canvas.configure(yscrollcommand=vertical.set, xscrollcommand=self.horizontal.set)
        self.frame = ttk.Frame(self.canvas)
        self._item = self.canvas.create_window((0, 0), window=self.frame, anchor="nw")
        self._sections = []
        self._columns = []
        self._active_columns = 0
        self._layout_job = None
        self.canvas.bind("<Configure>", self._schedule_layout)
        self.frame.bind("<Configure>", self._update_scrollregion)
        # Bind only to this toplevel's bindtag, not every widget in StampZ.
        self.bind("<MouseWheel>", self._wheel, add="+")
        self.bind("<Button-4>", self._wheel, add="+")
        self.bind("<Button-5>", self._wheel, add="+")
        self.bind("<Destroy>", self._on_destroy, add="+")

    def finish(self):
        """Capture existing direct children once, in their original grid order."""
        self._sections = sorted(self.frame.grid_slaves(),
                                key=lambda widget: int(widget.grid_info()["row"]))
        for section in self._sections:
            section.grid_forget()
            section.bind("<Configure>", self._schedule_layout, add="+")
        for index in range(3):
            column = ttk.Frame(self.frame)
            column.columnconfigure(0, weight=1)
            self._columns.append(column)
        self._reflow(1)
        self._schedule_layout()

    def _reflow(self, count):
        if count == self._active_columns:
            return
        for section in self._sections:
            section.grid_forget()
        for index, column in enumerate(self._columns):
            column.grid_forget()
            self.frame.columnconfigure(index, weight=0, uniform="")
            if index < count:
                self.frame.columnconfigure(index, weight=1, uniform="panels")
                column.grid(row=0, column=index, sticky="new")
        # Each column flows independently, so expanded sections do not leave
        # large gaps underneath unrelated controls in the other columns.
        total = len(self._sections)
        for index, section in enumerate(self._sections):
            col = min(count - 1, index * count // max(1, total))
            row = index - (col * total + count - 1) // count
            section.grid(in_=self._columns[col], row=row, column=0,
                         sticky="ew", padx=5, pady=4)
            section.lift()
        self._active_columns = count

    def _schedule_layout(self, event=None):
        if self._columns and self._layout_job is None:
            self._layout_job = self.after_idle(self._layout)

    def _layout(self):
        self._layout_job = None
        available = max(1, self.canvas.winfo_width())
        # Respect the natural size of the widest currently visible panel.
        panel = max(self.MIN_PANEL_WIDTH,
                    max((section.winfo_reqwidth() + 10 for section in self._sections),
                        default=0))
        count = column_count(available, panel)
        self._reflow(count)
        width = max(available, panel * count)
        if int(float(self.canvas.itemcget(self._item, "width"))) != width:
            self.canvas.itemconfigure(self._item, width=width)
        if width > available:
            self.horizontal.grid()
        else:
            self.horizontal.grid_remove()
            self.canvas.xview_moveto(0)
        self._update_scrollregion()

    def _update_scrollregion(self, event=None):
        bounds = self.canvas.bbox("all")
        if bounds:
            self.canvas.configure(scrollregion=bounds)
        if event is not None:
            self._schedule_layout()

    def _wheel(self, event):
        if not isinstance(event.widget, tk.Misc):
            return
        if event.widget.winfo_toplevel() != self:
            return
        # Keep native scrolling and selection in nested lists/entries/spinboxes.
        if event.widget.winfo_class() in {
            "Listbox", "Text", "Treeview", "TCombobox", "TSpinbox", "Spinbox"
        }:
            return
        if getattr(event, "num", None) in (4, 5):
            units = -1 if event.num == 4 else 1
        else:
            delta = getattr(event, "delta", 0)
            if not delta:
                return
            units = (-1 if delta > 0 else 1) * max(1, abs(delta) // 120)
        self.canvas.yview_scroll(units, "units")
        return "break"

    def show(self):
        self.deiconify()
        self.lift()
        self._schedule_layout()

    def _on_destroy(self, event):
        if event.widget == self and self._layout_job is not None:
            self.after_cancel(self._layout_job)
            self._layout_job = None
