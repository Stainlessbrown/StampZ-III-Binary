"""Independent reference target validation window; no changes to active analysis."""
from pathlib import Path
from queue import Empty, Queue
from threading import Thread
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from utils.reference_target_catalog import CATALOG
from utils.reference_target_acquisition import ScannerAcquisition, SCANNER_MODES, LINEAR_MODE
from utils.reference_target_validation import run_bundled_validation, write_validation_report


class ReferenceTargetDialog(tk.Toplevel):
    PREF_KEY = "reference_target_last_selection"

    def __init__(self, parent):
        super().__init__(parent)
        self.title("Reference Targets — Validation")
        self.minsize(700, 460)
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.busy = False
        self.result = None
        self.events = Queue()
        self.scans = ()
        self.prefs = None
        saved = {}
        active = ""
        try:
            from utils.user_preferences import get_preferences_manager
            self.prefs = get_preferences_manager()
            active = self.prefs.preferences.calibration_prefs.active_profile_path
            if self.prefs.get_remember_directories():
                saved = self.prefs.get(self.PREF_KEY, {})
                if not isinstance(saved, dict):
                    saved = {}
        except Exception:
            saved = {}
        label = saved.get("target_label")
        self.target = tk.StringVar(self, label if isinstance(label, str) and label in CATALOG else next(iter(CATALOG)))
        mode = saved.get("acquisition_mode")
        self.mode = tk.StringVar(self, mode if isinstance(mode,str) and mode in SCANNER_MODES else LINEAR_MODE)
        self.dpi = tk.StringVar(self, str(saved.get("dpi",1200)))
        self.confirmed = tk.BooleanVar(self, False)
        self.profile = tk.StringVar(self, self._existing(saved.get("profile")) or self._existing(active))
        self.scan_label = tk.StringVar(self, "No scans selected")
        self.status = tk.StringVar(self, "Select a target, matching standard profile and original scanner TIFF(s).")
        self.context = tk.StringVar(self, "Original RGB8/RGB16 scanner TIFFs. Comparison to a V600 reference, not CR30.")
        frame = ttk.Frame(self, padding=12)
        frame.pack(fill="both", expand=True)
        frame.columnconfigure(1, weight=1)
        frame.rowconfigure(10, weight=1)
        self.controls = []
        ttk.Label(frame, text="Reference target").grid(row=0, column=0, sticky="w", pady=4)
        self.target_selector = ttk.Combobox(frame, textvariable=self.target, values=tuple(CATALOG), state="readonly")
        self.target_selector.grid(row=0, column=1, columnspan=2, sticky="ew", padx=(8, 0))
        self.target_selector.bind("<<ComboboxSelected>>", lambda event: self._reset_results())
        for i, (label, variable, command) in enumerate((
            ("Standard calibration", self.profile, self.choose_profile),
            ("Repeat scan(s)", self.scan_label, self.choose_scans),
        ), start=1):
            ttk.Label(frame, text=label).grid(row=i, column=0, sticky="w", pady=4)
            ttk.Entry(frame, textvariable=variable, state="readonly").grid(
                row=i, column=1, sticky="ew", padx=8)
            btn = ttk.Button(frame, text="Choose…", command=command)
            btn.grid(row=i, column=2)
            self.controls.append(btn)
        ttk.Label(frame,text="Acquisition type").grid(row=3,column=0,sticky="w",pady=4)
        self.mode_selector = ttk.Combobox(frame,textvariable=self.mode,values=tuple(SCANNER_MODES),state="readonly")
        self.mode_selector.grid(row=3,column=1,columnspan=2,sticky="ew",padx=(8,0))
        self.mode_selector.bind("<<ComboboxSelected>>",lambda event:self._input_changed())
        ttk.Label(frame,text="Acquisition DPI").grid(row=4,column=0,sticky="w",pady=4)
        self.dpi_selector=ttk.Combobox(frame,textvariable=self.dpi,values=("600","800","1200","2400"),state="normal",width=10)
        self.dpi_selector.grid(row=4,column=1,sticky="w",padx=8)
        self.dpi.trace_add("write",lambda *_: self._input_changed())
        self.confirm_button=ttk.Checkbutton(frame,variable=self.confirmed,
            text="Device, software/version, settings and encoding match selected calibration profile")
        self.confirm_button.grid(row=5,column=0,columnspan=3,sticky="w",pady=4)
        ttk.Label(frame, textvariable=self.context, wraplength=650).grid(
            row=6, column=0, columnspan=3, sticky="w", pady=(10, 4))
        actions = ttk.Frame(frame)
        actions.grid(row=7, column=0, columnspan=3, sticky="ew", pady=6)
        self.run_button = ttk.Button(actions, text="Run Validation", command=self.run)
        self.run_button.pack(side="left")
        self.save_button = ttk.Button(actions, text="Export Report…", command=self.export, state="disabled")
        self.save_button.pack(side="left", padx=8)
        ttk.Button(actions, text="Close", command=self.close).pack(side="right")
        self.progress = ttk.Progressbar(frame, mode="indeterminate")
        self.progress.grid(row=8, column=0, columnspan=3, sticky="ew", pady=(0, 5))
        notebook = ttk.Notebook(frame)
        notebook.grid(row=10, column=0, columnspan=3, sticky="nsew")
        self.tree = self._make_table(notebook, "Against reference", "Scan")
        self.within_tree = self._make_table(notebook, "Within-device repeatability", "Scan pair")
        ttk.Label(frame, textvariable=self.status, wraplength=650).grid(
            row=11, column=0, columnspan=3, sticky="w", pady=(8, 0))

    @staticmethod
    def _make_table(notebook, title, image_label):
        table = ttk.Frame(notebook)
        notebook.add(table, text=title)
        table.rowconfigure(0, weight=1)
        table.columnconfigure(0, weight=1)
        tree = ttk.Treeview(table, columns=("image", "level", "mode", "mean", "max", "within"),
                                 show="headings", height=12)
        for col, label, width in (
            ("image", image_label, 220), ("level", "Level", 100), ("mode", "Cal.", 48),
            ("mean", "Mean ΔE00", 90), ("max", "Max ΔE00", 90), ("within", "≤ 1.15", 84),
        ):
            tree.heading(col, text=label)
            tree.column(col, width=width, minwidth=width, stretch=col == "image")
        tree.grid(row=0, column=0, sticky="nsew")
        scroll = ttk.Scrollbar(table, orient="vertical", command=tree.yview)
        scroll.grid(row=0, column=1, sticky="ns")
        tree.configure(yscrollcommand=scroll.set)
        horizontal = ttk.Scrollbar(table, orient="horizontal", command=tree.xview)
        horizontal.grid(row=1, column=0, sticky="ew")
        tree.configure(xscrollcommand=horizontal.set)
        return tree

    @staticmethod
    def _existing(value):
        return value if isinstance(value, str) and value and Path(value).is_file() else ""

    def _choose_json(self, title, current=""):
        initial = str(Path(current).parent) if current else str(Path.home())
        return filedialog.askopenfilename(parent=self, title=title, initialdir=initial,
                                          filetypes=[("JSON files", "*.json")])

    def _reset_results(self):
        self.result = None
        for tree in (self.tree, self.within_tree):
            tree.delete(*tree.get_children())
        self.save_button.configure(state="disabled")
        self.status.set("Ready to validate when all inputs are selected.")
        self.context.set("Original RGB8/RGB16 scanner TIFFs. Comparison to a V600 reference, not CR30.")

    def _input_changed(self):
        self.confirmed.set(False)
        self._reset_results()

    def choose_profile(self):
        path = self._choose_json("Select standard scanner calibration profile", self.profile.get())
        if path:
            self.profile.set(path)
            self._input_changed()

    def choose_scans(self):
        initial = str(Path(self.scans[0]).parent) if self.scans else str(Path.home())
        if not self.scans and self.prefs:
            initial = self.prefs.get_last_open_directory() or initial
        paths = filedialog.askopenfilenames(parent=self, title="Select original scanner TIFF(s)",
                                           initialdir=initial, filetypes=[("TIFF files", ("*.tif", "*.tiff"))])
        if paths:
            self.scans = tuple(paths)
            self.scan_label.set(f"{len(paths)} selected: " + ", ".join(Path(p).name for p in paths))
            self._input_changed()

    def run(self):
        if self.busy:
            return
        target, profile = self.target.get(), self.profile.get()
        scans = self.scans
        if not all((target, profile, scans)):
            messagebox.showwarning("Missing input", "Select a target, profile and at least one scan.", parent=self)
            return
        try:
            acquisition=ScannerAcquisition(self.mode.get(),int(self.dpi.get()),bool(self.confirmed.get()))
        except (ValueError,TypeError) as exc:
            messagebox.showwarning("Acquisition configuration",str(exc),parent=self)
            return
        self._reset_results()
        self.busy = True
        for btn in self.controls + [self.run_button]:
            btn.configure(state="disabled")
        for control in (self.target_selector,self.mode_selector,self.dpi_selector,self.confirm_button):
            control.configure(state="disabled")
        self.progress.start(12)
        self.status.set("Checking target and baseline…")

        def worker():
            try:
                result = run_bundled_validation(target, scans, profile,
                                        progress=lambda s: self.events.put(("progress", s)), acquisition=acquisition)
                self.events.put(("result", result))
            except Exception as exc:
                self.events.put(("error", f"{type(exc).__name__}: {exc}"))

        Thread(target=worker, daemon=True).start()
        self.after(100, self._poll)

    def _poll(self):
        try:
            while True:
                kind, value = self.events.get_nowait()
                if kind == "progress":
                    self.status.set(value)
                    continue
                self.busy = False
                self.progress.stop()
                self.target_selector.configure(state="readonly")
                self.mode_selector.configure(state="readonly")
                self.dpi_selector.configure(state="normal")
                self.confirm_button.configure(state="normal")
                for btn in self.controls + [self.run_button]:
                    btn.configure(state="normal")
                if kind == "error":
                    self.status.set("Validation stopped. No results exported.")
                    messagebox.showerror("Reference target validation", value, parent=self)
                    return
                self.result = value
                markers, avg, summary, p, marker_pairs, average_pairs, within_summary = value
                for row in summary:
                    self.tree.insert("", "end", values=(
                        row["Image"], row["Level"], row["Calibration"], f"{row['Mean DeltaE00']:.4f}",
                        f"{row['Maximum DeltaE00']:.4f}", f"{row['Count within threshold']}/{row['N']}"))
                for row in within_summary:
                    pair = f"{row['Image A']} ↔ {row['Image B']}"
                    self.within_tree.insert("", "end", values=(
                        pair, row["Level"], row["Calibration"], f"{row['Mean DeltaE00']:.4f}",
                        f"{row['Maximum DeltaE00']:.4f}", f"{row['Count within threshold']}/{row['N']}"))
                same = "same profile" if p["same_profile_as_baseline"] else "different profiles"
                self.context.set(f"{p['target']} rev. {p['target_revision']} | {p['selected_profile']} | "
                                 f"Baseline: {p['baseline_profile']} ({same}). Not CR30 accuracy.")
                self.status.set(f"Completed: {len(markers)} marker measurements, {len(avg)} stamp averages. "
                                f"{p['within_device_pair_count']} scan pairs. " +
                                ("Review both tabs and export if desired." if marker_pairs else
                                 "Within-device repeatability requires two or more scans."))
                self.save_button.configure(state="normal")
                try:
                    if self.prefs and self.prefs.get_remember_directories():
                        self.prefs.set(self.PREF_KEY, {"target_label": self.target.get(), "profile": self.profile.get(),
                                                       "acquisition_mode":self.mode.get(),"dpi":self.dpi.get()})
                except Exception:
                    pass  # Preference persistence must not invalidate analytical results.
                return
        except Empty:
            if self.busy:
                self.after(100, self._poll)

    def export(self):
        if self.busy or self.result is None:
            return
        parent = filedialog.askdirectory(parent=self, title="Choose report destination")
        if not parent:
            return
        try:
            out = write_validation_report(parent, self.result)
        except Exception as exc:
            messagebox.showerror("Report export failed", str(exc), parent=self)
            return
        messagebox.showinfo("Report exported", str(out), parent=self)

    def close(self):
        if self.busy:
            messagebox.showinfo("Validation running", "Please wait for validation to finish.", parent=self)
            return
        self.destroy()
