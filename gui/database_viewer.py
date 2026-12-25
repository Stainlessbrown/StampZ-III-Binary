#!/usr/bin/env python3
"""Database viewer for StampZ color analysis data."""

import tkinter as tk
from tkinter import ttk, messagebox, filedialog, simpledialog
import os
import sqlite3
import csv
import shutil
from typing import Optional, List, Dict
from datetime import datetime

class DatabaseViewer:
    """GUI for viewing and managing color analysis database entries."""
    
    def __init__(self, parent: tk.Tk, app=None):
        # Store parent and app references
        self.parent = parent
        self.app = app  # Reference to StampZApp for current image access
        """Initialize the database viewer window.
        
        Args:
            parent: Parent tkinter window
            app: Optional reference to the StampZApp instance
        """
        self.dialog = tk.Toplevel(parent)
        self.dialog.title("StampZ Database Viewer")
        
        # Apply saved geometry (multi-monitor aware). We intentionally
        # do NOT pass the parent here because the helper's parent-
        # centered fallback uses 90% of the primary screen as the size,
        # which dwarfs and overlaps the main app window.
        try:
            from utils.window_geometry import apply_window_geometry, save_window_geometry
            apply_window_geometry(
                self.dialog,
                'database_viewer',
                parent=None,
                default_size_ratio=0.9,
                min_width=2000,
                min_height=600,
            )
            self._save_window_geometry = save_window_geometry
            self._window_geometry_key = 'database_viewer'
        except Exception as e:
            print(f"DatabaseViewer: falling back to fixed geometry ({e})")
            self.dialog.geometry("2000x600")
            self._save_window_geometry = None
            self._window_geometry_key = None
        self.dialog.minsize(800, 500)
        
        # Live-capture geometry plus macOS multi-monitor shrink guard.
        self._last_good_geometry = None
        self._geometry_save_after_id = None
        
        def _on_configure(event):
            if event.widget is not self.dialog:
                return
            try:
                w = self.dialog.winfo_width()
                h = self.dialog.winfo_height()
            except Exception:
                return
            if (w < 800 or h < 500) and self._last_good_geometry:
                try:
                    self.dialog.geometry(self._last_good_geometry)
                except Exception:
                    pass
                return
            try:
                self._last_good_geometry = self.dialog.geometry()
            except Exception:
                return
            if self._geometry_save_after_id:
                try:
                    self.dialog.after_cancel(self._geometry_save_after_id)
                except Exception:
                    pass
            if self._save_window_geometry and self._window_geometry_key:
                try:
                    self._geometry_save_after_id = self.dialog.after(
                        750,
                        lambda: self._save_window_geometry(
                            self.dialog, self._window_geometry_key
                        ),
                    )
                except Exception:
                    self._geometry_save_after_id = None
        
        self.dialog.bind('<Configure>', _on_configure)
        
        # Persist geometry when the user closes the window.
        def _on_close():
            if self._geometry_save_after_id:
                try:
                    self.dialog.after_cancel(self._geometry_save_after_id)
                except Exception:
                    pass
                self._geometry_save_after_id = None
            try:
                if self._save_window_geometry and self._window_geometry_key:
                    geom = self._last_good_geometry
                    if geom:
                        try:
                            from utils.user_preferences import get_preferences_manager
                            get_preferences_manager().set_window_geometry(
                                self._window_geometry_key, geom
                            )
                        except Exception:
                            self._save_window_geometry(self.dialog, self._window_geometry_key)
                    else:
                        self._save_window_geometry(self.dialog, self._window_geometry_key)
            except Exception:
                pass
            self.dialog.destroy()
        self.dialog.protocol("WM_DELETE_WINDOW", _on_close)
        
        # Configure as independent window
        self.dialog.wm_transient(None)  # Make window independent
        self.dialog.attributes('-topmost', False)  # Allow window to go behind other windows
        
        # Initialize variables
        self.current_sample_set = None
        self.measurements = []
        self.selected_items = set()
        self._all_tree_items = []
        self._show_avg_pixels = False
        self._ordinary_shape_visible = False
        
        # Column visibility state - True means visible
        self.column_visibility = {
            "set_id": False,           # Hidden by default
            "image_name": True,        # Always visible
            "measurement_date": False, # Hidden by default
            "point": False,            # Hidden by default
            "l_value": True,           # Visible by default
            "a_value": True,           # Visible by default
            "b_value": True,           # Visible by default
            "rgb_r": True,             # Visible by default
            "rgb_g": True,             # Visible by default
            "rgb_b": True,             # Visible by default
            "x_pos": False,            # Hidden by default
            "y_pos": False,            # Hidden by default
            "shape": False,            # Hidden by default
            "size": False,             # Hidden by default
            "notes": False,            # Hidden by default
            "sampled_pixel_count": self._load_sampled_pixels_pref()
        }
        
        self._create_widgets()
        self._load_sample_sets()
    
    def _create_widgets(self):
        """Create and arrange the GUI widgets."""
        # Main container
        main_frame = ttk.Frame(self.dialog, padding="5")
        main_frame.pack(fill=tk.BOTH, expand=True)
        
        # Data source selector at the very top
        source_frame = ttk.Frame(main_frame)
        source_frame.pack(fill=tk.X, pady=(0, 5))
        
        ttk.Label(source_frame, text="Data Source:").pack(side=tk.LEFT, padx=(0, 5))
        self.data_source = tk.StringVar(value="color_analysis")
        ttk.Radiobutton(source_frame, text="Color Analysis", variable=self.data_source, 
                       value="color_analysis", command=self._on_source_changed).pack(side=tk.LEFT, padx=5)
        ttk.Radiobutton(source_frame, text="Color Libraries", variable=self.data_source, 
                       value="color_libraries", command=self._on_source_changed).pack(side=tk.LEFT, padx=5)
        
        # Top controls - three stacked rows so the button bar fits without
        # overflowing the window. Row 1: sample-set selector + safe/quick
        # ops. Row 2: filter/sort. Row 3: management/destructive ops.
        controls_frame = ttk.Frame(main_frame)
        controls_frame.pack(fill=tk.X, pady=(0, 5))
        
        # Row 1 - Sample set selector + view/data ops
        top_row = ttk.Frame(controls_frame)
        top_row.pack(fill=tk.X, pady=(0, 5))
        
        ttk.Label(top_row, text="Sample Set:").pack(side=tk.LEFT, padx=(0, 5))
        self.sample_set_combo = ttk.Combobox(top_row, state="readonly", width=30)
        self.sample_set_combo.pack(side=tk.LEFT, padx=(0, 2))
        self.sample_set_combo.bind("<<ComboboxSelected>>", self._on_sample_set_changed)
        ttk.Button(top_row, text="Browse…", command=self._browse_databases).pack(side=tk.LEFT, padx=(0, 8))
        
        ttk.Button(top_row, text="Columns...", command=self._toggle_columns).pack(side=tk.LEFT, padx=5)
        ttk.Button(top_row, text="Refresh", command=self._refresh_data).pack(side=tk.LEFT, padx=5)
        ttk.Button(top_row, text="Export CSV", command=self._export_to_csv).pack(side=tk.LEFT, padx=5)
        ttk.Button(
            top_row,
            text="Audit Report...",
            command=self._open_audit_report_dialog
        ).pack(side=tk.LEFT, padx=5)
        ttk.Button(top_row, text="Import CSV", command=self._import_from_csv).pack(side=tk.LEFT, padx=5)
        self.resample_btn = ttk.Button(top_row, text="Resample...", command=self._resample_measurements)
        self.resample_btn.pack(side=tk.LEFT, padx=5)
        
        # Workspace filter toggle (packed on the right edge of row 1).
        # The button's label always describes the current mode so a user
        # can never be confused about why they see fewer or more DBs than
        # they expect. Click to flip between workspace-only and show-all.
        self.show_workspace_only = self._load_workspace_filter_pref()
        self.workspace_toggle_btn = ttk.Button(
            top_row, text="…", command=self._toggle_workspace_filter,
        )
        self.workspace_toggle_btn.pack(side=tk.RIGHT, padx=5)
        
        # Row 2 - Filtering and sorting
        filter_frame = ttk.Frame(controls_frame)
        filter_frame.pack(fill=tk.X, pady=(0, 5))
        
        # Filter controls
        ttk.Label(filter_frame, text="Filter:").pack(side=tk.LEFT, padx=(0, 5))
        self.filter_var = tk.StringVar()
        self.filter_combo = ttk.Combobox(filter_frame, values=['Set ID', 'Image Name', 'Date', 'Notes'], width=15)
        self.filter_combo.pack(side=tk.LEFT, padx=(0, 5))
        self.filter_combo.set('Image Name')
        
        self.filter_entry = ttk.Entry(filter_frame, textvariable=self.filter_var, width=20)
        self.filter_entry.pack(side=tk.LEFT, padx=(0, 10))
        self.filter_var.trace('w', self._apply_filter)
        
        # Sort controls
        ttk.Label(filter_frame, text="Sort by:").pack(side=tk.LEFT, padx=(10, 5))
        self.sort_combo = ttk.Combobox(filter_frame, values=['Set ID', 'Image Name', 'Date', 'Point'], width=15)
        self.sort_combo.pack(side=tk.LEFT, padx=(0, 5))
        self.sort_combo.set('Date')
        
        self.sort_order = tk.BooleanVar(value=False)  # False = descending (newest first)
        ttk.Radiobutton(filter_frame, text="Asc", variable=self.sort_order, value=True, command=self._apply_sort).pack(side=tk.LEFT)
        ttk.Radiobutton(filter_frame, text="Desc", variable=self.sort_order, value=False, command=self._apply_sort).pack(side=tk.LEFT, padx=(0, 10))
        
        # Row 3 - Management / destructive ops
        bottom_row = ttk.Frame(controls_frame)
        bottom_row.pack(fill=tk.X)
        
        # New cross-DB management buttons (color-analysis only). Tracked
        # on self so _on_source_changed can enable/disable them.
        self.edit_dataid_btn = ttk.Button(
            bottom_row, text="Edit DataID…", command=self._edit_dataid
        )
        self.edit_dataid_btn.pack(side=tk.LEFT, padx=5)
        self.rename_btn = ttk.Button(bottom_row, text="Rename…", command=self._rename_database)
        self.rename_btn.pack(side=tk.LEFT, padx=5)
        self.move_btn = ttk.Button(bottom_row, text="Move…", command=self._move_measurement_set)
        self.move_btn.pack(side=tk.LEFT, padx=5)
        self.merge_btn = ttk.Button(bottom_row, text="Merge…", command=self._merge_databases)
        self.merge_btn.pack(side=tk.LEFT, padx=5)
        
        ttk.Separator(bottom_row, orient=tk.VERTICAL).pack(side=tk.LEFT, fill=tk.Y, padx=8)
        
        ttk.Button(bottom_row, text="Manage Backups", command=self._manage_backups).pack(side=tk.LEFT, padx=5)
        ttk.Button(bottom_row, text="Manage Templates", command=self._open_template_manager).pack(side=tk.LEFT, padx=5)
        
        ttk.Separator(bottom_row, orient=tk.VERTICAL).pack(side=tk.LEFT, fill=tk.Y, padx=8)
        
        ttk.Button(bottom_row, text="Delete Selected", command=self._delete_selected).pack(side=tk.LEFT, padx=5)
        ttk.Button(bottom_row, text="Clear All", command=self._clear_all_data).pack(side=tk.LEFT, padx=5)
        ttk.Button(bottom_row, text="Delete Database", command=self._delete_sample_set).pack(side=tk.LEFT, padx=5)
        
        # Create treeview with scrollbars
        tree_frame = ttk.Frame(main_frame)
        tree_frame.pack(fill=tk.BOTH, expand=True)
        
        # Create treeview
        self.tree = ttk.Treeview(tree_frame, selectmode="extended")
        
        # Scrollbars
        vsb = ttk.Scrollbar(tree_frame, orient="vertical", command=self.tree.yview)
        hsb = ttk.Scrollbar(tree_frame, orient="horizontal", command=self.tree.xview)
        self.tree.configure(yscrollcommand=vsb.set, xscrollcommand=hsb.set)
        
        # Grid layout
        self.tree.grid(column=0, row=0, sticky="nsew")
        vsb.grid(column=1, row=0, sticky="ns")
        hsb.grid(column=0, row=1, sticky="ew")
        
        # Configure grid weights
        tree_frame.grid_columnconfigure(0, weight=1)
        tree_frame.grid_rowconfigure(0, weight=1)
        
        # Configure treeview columns
        columns = [
            "set_id", "image_name", "measurement_date", "point", "l_value", "a_value", "b_value",
            "rgb_r", "rgb_g", "rgb_b", "x_pos", "y_pos",
            "shape", "size", "notes", "sampled_pixel_count"
        ]
        
        self.tree["columns"] = columns
        self.tree["show"] = "headings"  # Hide the first empty column
        
        # Configure column headings and widths
        self.column_configs = {
            "set_id": ("Set ID", 20),
            "image_name": ("Image", 80),
            "measurement_date": ("Date/Time", 130),
            "point": ("Point", 50),
            "l_value": ("L*", 30),
            "a_value": ("a*", 30),
            "b_value": ("b*", 30),
            "rgb_r": ("R", 30),
            "rgb_g": ("G", 30),
            "rgb_b": ("B", 30),
            "x_pos": ("X", 30),
            "y_pos": ("Y", 30),
            "shape": ("Shape", 40),
            "size": ("Size", 20),
            "notes": ("Notes", 640),
            "sampled_pixel_count": ("Sampled Pixels", 110)
        }
        
        for col, (heading, width) in self.column_configs.items():
            self.tree.heading(col, text=heading)
            self.tree.column(col, width=width, minwidth=50)
        
        # Set initial displaycolumns based on visibility
        self._update_displayed_columns()
        
        # Bind selection event
        self.tree.bind("<<TreeviewSelect>>", self._on_selection_changed)
        
        # Status bar
        self.status_var = tk.StringVar()
        status_bar = ttk.Label(main_frame, textvariable=self.status_var, anchor=tk.W)
        status_bar.pack(fill=tk.X, pady=(5, 0))
    
    # --------------------------------------------------------------- #
    # Workspace filter helpers
    # --------------------------------------------------------------- #

    _SAMPLED_PIXELS_PREF_KEY = "database_viewer_show_sampled_pixels"

    def _load_sampled_pixels_pref(self) -> bool:
        """Show sampled pixels by default; remember the user's choice."""
        try:
            from utils.user_preferences import get_preferences_manager
            return bool(get_preferences_manager().get(self._SAMPLED_PIXELS_PREF_KEY, True))
        except Exception:
            return True

    def _save_sampled_pixels_pref(self, value: bool) -> None:
        """Persist the individual sample column preference across sessions."""
        try:
            from utils.user_preferences import get_preferences_manager
            if not get_preferences_manager().set(self._SAMPLED_PIXELS_PREF_KEY, bool(value)):
                print("DEBUG: Could not persist sampled pixels preference")
        except Exception as e:
            print(f"DEBUG: Could not persist sampled pixels preference: {e}")

    _WORKSPACE_FILTER_PREF_KEY = "database_viewer_show_workspace_only"

    def _load_workspace_filter_pref(self) -> bool:
        """Restore the persisted toggle state, defaulting to ON.

        Defaults to True so returning users with a workspace immediately
        see the curated list. The Show-All button is one click away if
        they want everything; that mode is also remembered for next time.
        """
        try:
            from utils.user_preferences import get_preferences_manager
            mgr = get_preferences_manager()
            return bool(mgr.get(self._WORKSPACE_FILTER_PREF_KEY, True))
        except Exception:
            return True

    def _save_workspace_filter_pref(self, value: bool) -> None:
        """Persist the toggle state across sessions."""
        try:
            from utils.user_preferences import get_preferences_manager
            mgr = get_preferences_manager()
            mgr.set(self._WORKSPACE_FILTER_PREF_KEY, bool(value))
        except Exception as e:
            print(f"DEBUG: Could not persist workspace filter pref: {e}")

    def _active_workspace_db_basenames(self) -> Optional[List[str]]:
        """Return the active workspace's DB basenames (no ``.db``).

        Returns ``None`` if there's no active workspace at all (which
        means there's nothing to filter against — the toggle will be
        disabled). Returns ``[]`` when an active workspace exists but
        contains zero databases (caller falls back to Show-All so the
        user never sees an empty combobox).
        """
        try:
            from utils.user_preferences import get_preferences_manager
            mgr = get_preferences_manager()
            if not mgr.get_active_workspace():
                return None
            # workspace stores filenames *with* .db, viewer uses basenames
            with_ext = mgr.get_active_databases()
            return [
                f[:-3] if f.endswith(".db") else f for f in with_ext
            ]
        except Exception:
            return None

    def _toggle_workspace_filter(self) -> None:
        """Flip the workspace-only / show-all mode and reload."""
        self.show_workspace_only = not self.show_workspace_only
        self._save_workspace_filter_pref(self.show_workspace_only)
        self._load_sample_sets()

    def _update_workspace_toggle_label(
        self, shown: int, total: int, workspace_active: bool,
    ) -> None:
        """Refresh the button text + enabled state from the live counts."""
        if not workspace_active:
            # No workspace at all — there's nothing to toggle.
            self.workspace_toggle_btn.configure(
                text=f"All databases ({total})", state="disabled",
            )
            return
        self.workspace_toggle_btn.configure(state="normal")
        if self.show_workspace_only:
            try:
                from utils.user_preferences import get_preferences_manager
                ws_name = get_preferences_manager().get_active_workspace()
            except Exception:
                ws_name = ""
            ws_label = ws_name or "workspace"
            self.workspace_toggle_btn.configure(
                text=f"Workspace: {ws_label} ({shown}) \u2014 Show All",
            )
        else:
            self.workspace_toggle_btn.configure(
                text=f"Showing all ({total}) \u2014 Use Workspace",
            )

    @staticmethod
    def _recent_database_first(databases, recent):
        """Sort names naturally, placing the last successfully opened one first."""
        import re

        def natural_key(name):
            return [(0, int(part)) if part.isdigit() else (1, part.casefold())
                    for part in re.split(r"(\d+)", name)]

        ordered = sorted(set(databases), key=natural_key)
        if recent in ordered:
            ordered.remove(recent)
            ordered.insert(0, recent)
        return ordered

    def _database_recency_key(self):
        """Keep DB Examine's Analysis and Libraries history independent."""
        if self.data_source.get() == "color_libraries":
            return "database_viewer_last_used_color_libraries"
        return "database_viewer_last_used_color_analysis"

    def _last_opened_database(self):
        try:
            from utils.user_preferences import get_preferences_manager
            return get_preferences_manager().get(self._database_recency_key(), "")
        except Exception as error:
            print(f"DB Examine: Could not read recent database preference: {error}")
            return ""

    def _remember_opened_database(self):
        """Called only after the selected database has loaded successfully."""
        name = self.current_sample_set
        if not name:
            return
        try:
            from utils.user_preferences import get_preferences_manager
            prefs = get_preferences_manager()
            key = self._database_recency_key()
            if prefs.get(key, "") != name:
                if not prefs.set(key, name):
                    print(f"DB Examine: Could not save recent database: {name}")
        except Exception as error:
            print(f"DB Examine: Could not remember recent database: {error}")

        # Keep the open dropdown current without changing its selection.
        values = self.sample_set_combo["values"]
        self.sample_set_combo["values"] = self._recent_database_first(values, name)

    def _load_sample_sets(self):
        """Load available databases into the combobox based on selected data source."""
        try:
            from utils.path_utils import get_color_analysis_dir, get_color_libraries_dir
            
            if self.data_source.get() == "color_analysis":
                from utils.color_analysis_db import ColorAnalysisDB
                data_dir = get_color_analysis_dir()
                all_databases = ColorAnalysisDB.get_all_sample_set_databases(data_dir)
                source_type = "sample sets"
            else:  # color_libraries
                data_dir = get_color_libraries_dir()
                if os.path.exists(data_dir):
                    # Color libraries have different naming - look for _library.db files
                    all_databases = []
                    for f in os.listdir(data_dir):
                        if f.endswith('_library.db'):
                            # Remove _library.db suffix to get library name
                            all_databases.append(f[:-11])
                        elif f.endswith('.db') and not f.endswith('_library.db'):
                            # Also include other .db files without suffix
                            all_databases.append(f[:-3])
                else:
                    all_databases = []
                source_type = "color libraries"
            
            # Apply the workspace filter when:
            #   1. We're looking at color-analysis sample sets (workspaces
            #      currently track those), and
            #   2. The user has the toggle on, and
            #   3. There's an active workspace with at least one DB in it.
            # If the workspace happens to be empty, we silently fall back
            # to Show-All so the user doesn't panic over an empty combo.
            workspace_basenames = None
            if self.data_source.get() == "color_analysis":
                workspace_basenames = self._active_workspace_db_basenames()
            workspace_active = workspace_basenames is not None
            
            if (
                self.show_workspace_only
                and workspace_basenames
            ):
                ws_set = set(workspace_basenames)
                databases = [d for d in all_databases if d in ws_set]
            else:
                databases = all_databases

            # Ordering only: never change, move, or modify a DB file.
            # Each data source retains its own last successfully opened DB.
            recent = self._last_opened_database()
            databases = self._recent_database_first(databases, recent)

            print(f"DEBUG: Loading {source_type} from: {data_dir}")
            print(
                f"DEBUG: Found {len(databases)}/{len(all_databases)} "
                f"{source_type} after workspace filter "
                f"(workspace_active={workspace_active}, "
                f"show_workspace_only={self.show_workspace_only}): "
                f"{databases}"
            )
            
            self._update_workspace_toggle_label(
                shown=len(databases),
                total=len(all_databases),
                workspace_active=workspace_active,
            )
            
            if databases:
                # Preserve the current selection if it's still in the new
                # filtered list — avoids yanking the user away when they
                # flip the toggle while inspecting a particular DB.
                current = self.sample_set_combo.get()
                self.sample_set_combo["values"] = databases
                if current in databases and self.current_sample_set == current:
                    self.sample_set_combo.set(current)
                else:
                    self.sample_set_combo.set(databases[0])
                    self._on_sample_set_changed(None)  # Load first database
            else:
                # Clear the dropdown and show appropriate message
                self.sample_set_combo["values"] = []
                self.sample_set_combo.set("")
                self.current_sample_set = None
                # Clear any existing data in the tree
                self._clear_tree_items()
                if (
                    self.show_workspace_only
                    and workspace_active
                    and all_databases
                ):
                    # Workspace exists but the filter hides everything
                    # currently on disk. Give a clear, non-alarming hint.
                    self.status_var.set(
                        "Current workspace has no matching databases — "
                        "click the button above to Show All."
                    )
                else:
                    self.status_var.set(
                        f"No {source_type} found. Please run color analysis first."
                    )
        
        except Exception as e:
            print(f"DEBUG: Error loading sample sets: {str(e)}")
            messagebox.showerror("Error", f"Failed to load sample sets: {str(e)}")
    
    def _browse_databases(self):
        """Open the tree picker dialog for grouped database selection."""
        if self.data_source.get() != "color_analysis":
            messagebox.showinfo(
                "Browse",
                "Group browsing is currently available for Color Analysis only.",
                parent=self.dialog
            )
            return
        try:
            from utils.path_utils import get_color_analysis_dir
            from utils.color_analysis_db import ColorAnalysisDB
            from utils.db_groups import GroupsManager
            from gui.db_tree_picker import DBTreePickerDialog

            data_dir = get_color_analysis_dir()
            all_dbs = ColorAnalysisDB.get_all_sample_set_databases(data_dir)
            groups_mgr = GroupsManager(data_dir)

            picker = DBTreePickerDialog(
                self.dialog, groups_mgr, all_dbs,
                title="Select Color Analysis Database"
            )
            if picker.result:
                # Set the combobox to the selected value and load it
                self.sample_set_combo.set(picker.result)
                self.current_sample_set = picker.result
                self._refresh_data()
        except Exception as e:
            messagebox.showerror("Error", f"Could not open browser:\n{e}", parent=self.dialog)

    def _on_source_changed(self):
        """Handle data source change."""
        # A name shared by Analysis and Libraries is NOT the same database.
        self.current_sample_set = None
        self.sample_set_combo.set("")
        self._load_sample_sets()
        # Update column headings based on source
        is_color_libs = self.data_source.get() == "color_libraries"
        if is_color_libs:
            self.tree.heading("image_name", text="Color Name")
            self.tree.heading("measurement_date", text="")
            self.tree.heading("point", text="")
            self.resample_btn.configure(state="disabled")
        else:
            self.tree.heading("image_name", text="Image")
            self.tree.heading("measurement_date", text="Date/Time")
            self.tree.heading("point", text="Point")
            self.resample_btn.configure(state="normal")
        # Rename / Move / Merge currently only support the color-analysis
        # schema; grey them out when the user is looking at color libraries.
        cross_db_state = "disabled" if is_color_libs else "normal"
        for btn in (self.edit_dataid_btn, self.rename_btn, self.move_btn, self.merge_btn):
            btn.configure(state=cross_db_state)
    
    def _on_sample_set_changed(self, event):
        """Handle database selection change."""
        selected = self.sample_set_combo.get()
        if selected:
            self.current_sample_set = selected
            self._refresh_data()
    
    def _apply_filter(self, *args):
        """Apply the current filter to the displayed data."""
        filter_text = self.filter_var.get().strip().lower()
        filter_field = self.filter_combo.get()
        
        # Show all items if filter is empty
        if not filter_text:
            for item in self._all_tree_items:
                if self.tree.exists(item):
                    self.tree.reattach(item, '', 'end')
            self._apply_sort()
            return
        
        # Map combo selection to column index
        field_map = {
            'Set ID': 0,
            'Image Name': 1,
            'Date': 2,
            'Notes': 14  # Adjust based on your column indices
        }
        
        col_idx = field_map.get(filter_field, 1)  # Default to Image Name
        
        # Hide items that don't match filter
        for item in self._all_tree_items:
            if not self.tree.exists(item):
                continue
            value = str(self.tree.item(item)['values'][col_idx]).lower()
            if filter_text not in value:
                self.tree.detach(item)
            else:
                self.tree.reattach(item, '', 'end')
        
        self._apply_sort()  # Maintain sort order after filtering
    
    def _apply_sort(self):
        """Sort the currently visible items."""
        sort_field = self.sort_combo.get()
        ascending = self.sort_order.get()
        
        # Map combo selection to column index
        # Define columns list at class level for consistent reference
        columns = [
            "set_id", "image_name", "measurement_date", "point", "l_value", "a_value", "b_value",
            "rgb_r", "rgb_g", "rgb_b", "x_pos", "y_pos", "shape", "size", "notes", "sampled_pixel_count"
        ]
        
        field_map = {
            'Set ID': 0,  # set_id column index
            'Image Name': 1,  # image_name column index
            'Date': 2,  # measurement_date column index
            'Point': 3  # point column index
        }
        
        col_idx = field_map.get(sort_field, 2)  # Default to Date
        
        # Get all visible items
        items = [(self.tree.item(item)['values'][col_idx], item) for item in self.tree.get_children()]
        
        # Sort items
        def sort_key(pair):
            value = pair[0]
            if sort_field in ("Set ID", "Point"):
                try:
                    return (0, int(value))
                except (ValueError, TypeError):
                    return (1, str(value).casefold())
            return (0, str(value).casefold())

        items.sort(key=sort_key, reverse=not ascending)
        
        # Rearrange items in the tree
        for idx, (_, item) in enumerate(items):
            self.tree.move(item, '', idx)
    
    def _clear_tree_items(self):
        """Delete both visible and detached rows before rebuilding."""
        for item in self._all_tree_items:
            if self.tree.exists(item):
                self.tree.delete(item)
        self._all_tree_items.clear()
        self.selected_items.clear()

    def _refresh_data(self):
        """Refresh the treeview with current database data."""
        if not self.current_sample_set:
            return
        
        try:
            # Clear existing items
            self._clear_tree_items()
            
            # Get current directory
            current_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            
            if self.data_source.get() == "color_analysis":
                from utils.color_analysis_db import ColorAnalysisDB
                db = ColorAnalysisDB(self.current_sample_set)
                self.measurements = db.get_all_measurements()
                avg_view = str(self.current_sample_set).upper().endswith("_AVG") or bool(
                    self.measurements and all(m.get("is_averaged") or m.get("coordinate_point") == 999
                                             for m in self.measurements)
                )
                self._set_average_pixels_column(avg_view)
                
                # Add to treeview
                for measurement in self.measurements:
                    # Map data to correct columns based on column definitions
                    # columns = ["set_id", "image_name", "measurement_date", "point", "l_value", "a_value", "b_value",
                    #           "rgb_r", "rgb_g", "rgb_b", "x_pos", "y_pos", "shape", "size", "notes"]
                    # Check if this is an averaged measurement and format point display accordingly
                    coordinate_point = measurement.get('coordinate_point', '')
                    is_averaged = measurement.get('is_averaged', False)
                    
                    # Format the point column to show "AVERAGE" instead of "999"
                    if coordinate_point == 999 or is_averaged:
                        point_display = "AVERAGE"
                    else:
                        point_display = str(coordinate_point)
                    
                    values = [
                        measurement.get('set_id', ''),           # set_id column
                        measurement.get('image_name', ''),       # image_name column 
                        measurement.get('measurement_date', ''), # measurement_date column
                        point_display,                           # point column - show "AVERAGE" for 999/averaged
                        f"{measurement.get('l_value', 0):.3f}",  # l_value column
                        f"{measurement.get('a_value', 0):.3f}",  # a_value column
                        f"{measurement.get('b_value', 0):.3f}",  # b_value column
                        f"{measurement.get('rgb_r', 0):.2f}",    # rgb_r column
                        f"{measurement.get('rgb_g', 0):.2f}",    # rgb_g column
                        f"{measurement.get('rgb_b', 0):.2f}",    # rgb_b column
                        f"{measurement.get('x_position', 0):.1f}", # x_pos column
                        f"{measurement.get('y_position', 0):.1f}", # y_pos column
                        (measurement.get('sampled_pixel_count') if measurement.get('sampled_pixel_count') is not None else '—')
                        if self._show_avg_pixels else measurement.get('sample_type', ''),  # shape/pixels column
                        measurement.get('sample_size', ''),      # size column
                        measurement.get('notes', ''),            # notes column
                        measurement.get('sampled_pixel_count') if measurement.get('sampled_pixel_count') is not None else '—'
                    ]
                    # Use measurement ID as the item ID for easier deletion
                    item_id = measurement.get('id', '')
                    self._all_tree_items.append(
                        self.tree.insert('', 'end', iid=str(item_id), values=values)
                    )
                
                self.status_var.set(f"Loaded {len(self.measurements)} measurements from {self.current_sample_set}")
            
            else:  # color_libraries
                self._set_average_pixels_column(False)
                from utils.path_utils import get_color_libraries_dir
                data_dir = get_color_libraries_dir()
                
                # Try different naming conventions for color libraries
                db_path = None
                if os.path.exists(os.path.join(data_dir, f"{self.current_sample_set}_library.db")):
                    db_path = os.path.join(data_dir, f"{self.current_sample_set}_library.db")
                elif os.path.exists(os.path.join(data_dir, f"{self.current_sample_set}.db")):
                    db_path = os.path.join(data_dir, f"{self.current_sample_set}.db")
                
                if not db_path or not os.path.exists(db_path):
                    raise Exception(f"Database file not found: {self.current_sample_set}")
                if os.path.getsize(db_path) == 0:
                    raise Exception(f"Database file is empty: {self.current_sample_set}\nTry creating a color library first.")
                
                with sqlite3.connect(db_path) as conn:
                    cursor = conn.cursor()
                    # First get the table name
                    cursor.execute("SELECT * FROM library_colors")
                    colors = cursor.fetchall()
                    
                    for color in colors:
                        # Adjust these indices based on your color library schema
                        values = [
                            color[0],  # ID
                            color[1],  # Name
                            color[11],  # date_added
                            "",  # No point number
                            f"{float(color[3]):.3f}",  # lab_l
                            f"{float(color[4]):.3f}",  # lab_a
                            f"{float(color[5]):.3f}",  # lab_b
                            f"{float(color[6]):.2f}",  # rgb_r
                            f"{float(color[7]):.2f}",  # rgb_g
                            f"{float(color[8]):.2f}",  # rgb_b
                            "",  # No position
                            "",
                            "",  # No shape
                            "",  # No size
                            color[12] if color[12] else "",  # notes
                            ""  # No sampled pixel count
                        ]
                        self._all_tree_items.append(self.tree.insert('', 'end', values=values))
                    
                    self.status_var.set(f"Loaded {len(colors)} colors from {self.current_sample_set}")

            # Successful DB Examine load is the sole trigger for recency.
            # An attempted load that raises must never become the preference.
            self._remember_opened_database()
            if self.filter_var.get().strip():
                self._apply_filter()
            else:
                self._apply_sort()

        except Exception as e:
            messagebox.showerror("Error", f"Failed to load data: {str(e)}")
    
    def _on_selection_changed(self, event):
        """Handle treeview selection changes."""
        self.selected_items = set(self.tree.selection())
        num_selected = len(self.selected_items)
        self.status_var.set(f"Selected {num_selected} item{'s' if num_selected != 1 else ''}")
    
    def _clear_all_data(self):
        """Clear all data from the current database."""
        if not self.current_sample_set:
            messagebox.showinfo("No Database Selected", "Please select a database first")
            return
        
        current_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        
        if self.data_source.get() == "color_analysis":
            if not messagebox.askyesno("Confirm Clear All",
                                      f"Clear ALL measurements from {self.current_sample_set}?\n\n"
                                      "This action cannot be undone."):
                return
            
            try:
                from utils.color_analysis_db import ColorAnalysisDB
                db = ColorAnalysisDB(self.current_sample_set)
                if db.clear_all_measurements():
                    self._refresh_data()
                    messagebox.showinfo("Success", "All measurements cleared from database")
                else:
                    messagebox.showerror("Error", "Failed to clear measurements")
            
            except Exception as e:
                messagebox.showerror("Error", f"Failed to clear measurements: {str(e)}")
        
        else:  # color_libraries
            if not messagebox.askyesno(
                "Confirm Clear All",
                f"Clear ALL colors from '{self.current_sample_set}'?\n\n"
                "The library itself will remain.\n"
                "This action cannot be undone."
            ):
                return
            
            try:
                from utils.path_utils import get_color_libraries_dir

                data_dir = get_color_libraries_dir()

                # Resolve the library exactly the same way _refresh_data() does.
                db_path = None

                candidate = os.path.join(
                    data_dir,
                    f"{self.current_sample_set}_library.db"
                )
                if os.path.exists(candidate):
                    db_path = candidate
                else:
                    candidate = os.path.join(
                        data_dir,
                        f"{self.current_sample_set}.db"
                    )
                    if os.path.exists(candidate):
                        db_path = candidate

                if not db_path:
                    raise FileNotFoundError(
                        f"Color library file not found: {self.current_sample_set}"
                    )

                print(f"DEBUG: Clearing color library: {db_path}")

                with sqlite3.connect(db_path) as conn:
                    conn.execute("DELETE FROM library_colors")
                    conn.commit()

                self._refresh_data()
                messagebox.showinfo(
                    "Success",
                    f"All colors cleared from library '{self.current_sample_set}'"
                )
            
            except Exception as e:
                messagebox.showerror("Error", f"Failed to delete color library: {str(e)}")

    def _delete_sample_set(self):
        """Delete the entire sample set database and its related coordinate template."""
        if not self.current_sample_set:
            messagebox.showinfo("No Sample Set Selected", "Please select a sample set first")
            return
        
        if self.data_source.get() == "color_analysis":
            if not messagebox.askyesno("⚠️ WARNING: PERMANENT DATABASE DELETION",
                                      f"You are about to PERMANENTLY DELETE the entire database:\n"
                                      f"'{self.current_sample_set}'\n\n"
                                      "This will delete:\n"
                                      "• All color measurements\n"
                                      "• The sample set database file\n"
                                      "• The coordinate template (if it exists)\n\n"
                                      "⚠️ THIS ACTION IS PERMANENT AND CANNOT BE UNDONE!\n\n"
                                      "Are you absolutely sure you want to proceed?",
                                      icon='warning'):
                return

            deleted_sample_set = self.current_sample_set
            
            try:
                from utils.color_analysis_db import ColorAnalysisDB
                from utils.coordinate_db import CoordinateDB
                from utils.path_utils import get_color_analysis_dir
                
                # Delete the color analysis database file
                data_dir = get_color_analysis_dir()
                db_path = os.path.join(data_dir, f"{self.current_sample_set}.db")
                
                if os.path.exists(db_path):
                    os.remove(db_path)
                    print(f"DEBUG: Deleted color analysis database: {db_path}")
                
                # Also try to delete the coordinate template
                try:
                    coord_db = CoordinateDB()
                    if coord_db.delete_coordinate_set(self.current_sample_set):
                        print(f"DEBUG: Deleted coordinate template: {self.current_sample_set}")
                    else:
                        print(f"DEBUG: No coordinate template found for: {self.current_sample_set}")
                except Exception as coord_e:
                    print(f"DEBUG: Error deleting coordinate template: {coord_e}")
                    # Don't fail the whole operation if coordinate deletion fails
                
                # Refresh the sample set list
                self._load_sample_sets()
                messagebox.showinfo("Success", 
                                   f"Sample set '{deleted_sample_set}' has been completely deleted.\n\n"
                                   "This included the color measurements database and coordinate template.")
                
            except Exception as e:
                messagebox.showerror("Error", f"Failed to delete sample set: {str(e)}")
        
        else:  # color_libraries
            if not messagebox.askyesno("⚠️ WARNING: PERMANENT LIBRARY DELETION",
                                      f"You are about to PERMANENTLY DELETE the entire library:\n"
                                      f"'{self.current_sample_set}'\n\n"
                                      "This will permanently delete the entire library file.\n\n"
                                      "⚠️ THIS ACTION IS PERMANENT AND CANNOT BE UNDONE!\n\n"
                                      "Are you absolutely sure you want to proceed?",
                                      icon='warning'):
                return

            deleted_library = self.current_sample_set
            
            try:
                from utils.path_utils import get_color_libraries_dir
                data_dir = get_color_libraries_dir()
                
                # Try different naming conventions for color libraries
                db_path = None
                if os.path.exists(os.path.join(data_dir, f"{self.current_sample_set}_library.db")):
                    db_path = os.path.join(data_dir, f"{self.current_sample_set}_library.db")
                elif os.path.exists(os.path.join(data_dir, f"{self.current_sample_set}.db")):
                    db_path = os.path.join(data_dir, f"{self.current_sample_set}.db")
                
                if db_path and os.path.exists(db_path):
                    os.remove(db_path)
                    print(f"DEBUG: Deleted color library: {db_path}")
                
                # Refresh the sample set list
                self._load_sample_sets()
                messagebox.showinfo("Success", f"Color library '{deleted_library}' has been deleted")
                
            except Exception as e:
                messagebox.showerror("Error", f"Failed to delete color library: {str(e)}")
    
    # --------------------------------------------------------------- #
    # Rename / Move / Merge — cross-DB management ops
    # --------------------------------------------------------------- #

    def _color_analysis_dir(self) -> Optional[str]:
        """Return the color-analysis data dir, or None on import failure."""
        try:
            from utils.path_utils import get_color_analysis_dir
            return get_color_analysis_dir()
        except Exception as e:
            messagebox.showerror(
                "Error",
                f"Could not locate color analysis data directory:\n{e}",
                parent=self.dialog,
            )
            return None

    def _other_databases(self) -> List[str]:
        """List sibling sample-set DBs excluding the currently selected one."""
        try:
            from utils.color_analysis_db import ColorAnalysisDB
            data_dir = self._color_analysis_dir()
            if not data_dir:
                return []
            all_dbs = ColorAnalysisDB.get_all_sample_set_databases(data_dir)
            return [d for d in all_dbs if d != self.current_sample_set]
        except Exception:
            return []

    def _rename_database(self):
        """Rename the currently selected color-analysis database file.

        Renames the .db on disk and the matching coordinate template so
        Plot_3D, Resample and template-driven re-analysis keep finding
        their template. Refuses to overwrite an existing DB; the user
        is asked to pick a unique name (we never auto-suffix).
        """
        if self.data_source.get() != "color_analysis":
            messagebox.showinfo(
                "Not Supported",
                "Rename is currently available for Color Analysis databases only.",
                parent=self.dialog,
            )
            return
        if not self.current_sample_set:
            messagebox.showinfo(
                "No Database Selected",
                "Please select a database first.",
                parent=self.dialog,
            )
            return

        data_dir = self._color_analysis_dir()
        if not data_dir:
            return

        from utils.naming_utils import standardize_name, validate_name

        new_name = simpledialog.askstring(
            "Rename Database",
            f"Rename '{self.current_sample_set}' to:",
            initialvalue=self.current_sample_set,
            parent=self.dialog,
        )
        if not new_name:
            return

        ok, err = validate_name(new_name)
        if not ok:
            messagebox.showerror("Invalid Name", err, parent=self.dialog)
            return

        standardized = standardize_name(new_name)
        if not standardized:
            messagebox.showerror(
                "Invalid Name",
                "Name could not be standardized.",
                parent=self.dialog,
            )
            return
        if standardized == self.current_sample_set:
            return  # no-op

        old_path = os.path.join(data_dir, f"{self.current_sample_set}.db")
        new_path = os.path.join(data_dir, f"{standardized}.db")

        if os.path.exists(new_path):
            messagebox.showerror(
                "Name In Use",
                f"A database named '{standardized}' already exists.\n"
                "Please pick a different name.",
                parent=self.dialog,
            )
            return
        if not os.path.exists(old_path):
            messagebox.showerror(
                "Not Found",
                f"Database file not found:\n{old_path}",
                parent=self.dialog,
            )
            return

        try:
            os.rename(old_path, new_path)
        except OSError as e:
            messagebox.showerror(
                "Rename Failed",
                f"Could not rename database file:\n{e}",
                parent=self.dialog,
            )
            return

        # Best-effort: keep the matching coordinate template in sync.
        try:
            from utils.coordinate_db import CoordinateDB
            coord_db = CoordinateDB()
            coord_db.rename_coordinate_set(self.current_sample_set, standardized)
        except Exception as e:
            print(f"DEBUG: Coordinate-template rename skipped: {e}")

        # Reload the combobox and reselect the renamed DB.
        self._load_sample_sets()
        try:
            self.sample_set_combo.set(standardized)
            self.current_sample_set = standardized
            self._refresh_data()
        except Exception:
            pass
        messagebox.showinfo(
            "Renamed",
            f"Database renamed to '{standardized}'.",
            parent=self.dialog,
        )

    @staticmethod
    def _next_free_name(base: str, taken: set) -> str:
        """Return ``base`` if free, otherwise ``base(2)``, ``base(3)``, …

        ``taken`` is treated as a live set of names already in use; the
        caller is expected to add the returned name back to ``taken``
        before computing the next one so a batch produces unique names.
        """
        if base not in taken:
            return base
        n = 2
        while f"{base}({n})" in taken:
            n += 1
        return f"{base}({n})"

    def _move_measurement_set(self):
        """Move one or more measurement sets from the current DB to another.

        Each measurement set in StampZ corresponds to one image (one row
        in ``measurement_sets``). The user picks any number of image_names
        to move — the list supports shift/cmd-click for multi-select —
        plus the destination DB. Collisions with the destination are
        resolved automatically by appending ``(2)``, ``(3)``, … to the
        DataID so nothing is silently merged. A summary of what was
        renamed is shown in the success message.
        """
        if self.data_source.get() != "color_analysis":
            messagebox.showinfo(
                "Not Supported",
                "Move is currently available for Color Analysis databases only.",
                parent=self.dialog,
            )
            return
        if not self.current_sample_set:
            messagebox.showinfo(
                "No Database Selected",
                "Please select a source database first.",
                parent=self.dialog,
            )
            return

        data_dir = self._color_analysis_dir()
        if not data_dir:
            return

        from utils import db_operations

        src_path = os.path.join(data_dir, f"{self.current_sample_set}.db")
        image_names = db_operations.list_image_names(src_path)
        if not image_names:
            messagebox.showinfo(
                "Nothing to Move",
                "The current database contains no measurement sets.",
                parent=self.dialog,
            )
            return

        targets = self._other_databases()
        if not targets:
            messagebox.showinfo(
                "No Destination",
                "There are no other color analysis databases to move into.\n"
                "Create a second sample set first.",
                parent=self.dialog,
            )
            return

        dialog = tk.Toplevel(self.dialog)
        dialog.title("Move Measurement Sets")
        dialog.transient(self.dialog)
        dialog.grab_set()
        dialog.geometry("+{}+{}".format(
            self.dialog.winfo_rootx() + 80,
            self.dialog.winfo_rooty() + 80,
        ))

        frame = ttk.Frame(dialog, padding=15)
        frame.pack(fill=tk.BOTH, expand=True)

        ttk.Label(
            frame,
            text=f"Move from: {self.current_sample_set}",
            font=("Arial", 11, "bold"),
        ).pack(anchor=tk.W, pady=(0, 8))

        ttk.Label(
            frame,
            text="Measurement sets to move (shift/cmd-click for multiple):",
        ).pack(anchor=tk.W)

        # Listbox with scrollbar so very long DBs stay navigable.
        list_frame = ttk.Frame(frame)
        list_frame.pack(fill=tk.BOTH, expand=True, pady=(2, 10))
        listbox = tk.Listbox(
            list_frame, selectmode=tk.EXTENDED, height=10,
            exportselection=False,
        )
        list_scroll = ttk.Scrollbar(
            list_frame, orient=tk.VERTICAL, command=listbox.yview,
        )
        listbox.configure(yscrollcommand=list_scroll.set)
        listbox.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        list_scroll.pack(side=tk.RIGHT, fill=tk.Y)
        for name in image_names:
            listbox.insert(tk.END, name)
        listbox.selection_set(0)

        # Convenience: Select-All / Clear buttons under the list.
        list_btns = ttk.Frame(frame)
        list_btns.pack(fill=tk.X, pady=(0, 10))
        ttk.Button(
            list_btns, text="Select All",
            command=lambda: listbox.selection_set(0, tk.END),
        ).pack(side=tk.LEFT)
        ttk.Button(
            list_btns, text="Clear",
            command=lambda: listbox.selection_clear(0, tk.END),
        ).pack(side=tk.LEFT, padx=(5, 0))

        ttk.Label(frame, text="Destination database:").pack(anchor=tk.W)
        target_var = tk.StringVar(value=targets[0])
        ttk.Combobox(
            frame, values=targets, textvariable=target_var,
            state="readonly", width=40,
        ).pack(fill=tk.X, pady=(2, 10))

        def do_move():
            selected_indices = listbox.curselection()
            if not selected_indices:
                messagebox.showinfo(
                    "Nothing Selected",
                    "Please select at least one measurement set to move.",
                    parent=dialog,
                )
                return
            selected_names = [image_names[i] for i in selected_indices]

            target_name = target_var.get()
            if not target_name:
                return

            dst_path = os.path.join(data_dir, f"{target_name}.db")
            if not os.path.exists(dst_path):
                messagebox.showerror(
                    "Destination Missing",
                    f"Destination database not found:\n{dst_path}",
                    parent=dialog,
                )
                return

            # Live view of what's in the destination; we append each
            # final name as it gets used so a batch of N items with the
            # same base all get unique suffixes.
            taken = set(db_operations.list_image_names(dst_path))
            total_moved = 0
            renamed: List[tuple] = []  # (original, final)
            errors: List[str] = []

            for image_name in selected_names:
                final_name = self._next_free_name(image_name, taken)
                rename_to = final_name if final_name != image_name else None
                try:
                    moved = db_operations.move_measurement_set(
                        src_path, dst_path, image_name, rename_to=rename_to,
                    )
                except Exception as e:
                    errors.append(f"{image_name}: {e}")
                    continue
                total_moved += moved
                taken.add(final_name)
                if rename_to:
                    renamed.append((image_name, final_name))

            dialog.destroy()
            self._refresh_data()

            msg = (
                f"Moved {len(selected_names) - len(errors)} measurement set"
                f"{'s' if len(selected_names) - len(errors) != 1 else ''} "
                f"({total_moved} rows) to '{target_name}'."
            )
            if renamed:
                rename_lines = "\n".join(
                    f"  • {orig} → {new}" for orig, new in renamed
                )
                msg += (
                    f"\n\nDataID collisions auto-renamed:\n{rename_lines}"
                )
            if errors:
                err_lines = "\n".join(f"  • {e}" for e in errors)
                msg += f"\n\nErrors:\n{err_lines}"
            messagebox.showinfo("Move Complete", msg, parent=self.dialog)

        btn_row = ttk.Frame(frame)
        btn_row.pack(fill=tk.X, pady=(5, 0))
        ttk.Button(btn_row, text="Move", command=do_move).pack(side=tk.RIGHT, padx=(5, 0))
        ttk.Button(btn_row, text="Cancel", command=dialog.destroy).pack(side=tk.RIGHT)

    def _merge_databases(self):
        """Non-destructively merge the current DB with one or more others.

        Creates a brand-new sample-set DB containing every measurement
        set from each source. The source files are opened read-only via
        ATTACH and never mutated.
        """
        if self.data_source.get() != "color_analysis":
            messagebox.showinfo(
                "Not Supported",
                "Merge is currently available for Color Analysis databases only.",
                parent=self.dialog,
            )
            return
        if not self.current_sample_set:
            messagebox.showinfo(
                "No Database Selected",
                "Please select the first source database first.",
                parent=self.dialog,
            )
            return

        data_dir = self._color_analysis_dir()
        if not data_dir:
            return

        from utils import db_operations
        from utils.color_analysis_db import ColorAnalysisDB
        from utils.naming_utils import standardize_name, validate_name

        others = self._other_databases()
        if not others:
            messagebox.showinfo(
                "No Second Source",
                "Merge needs a second source database.\n"
                "Create or import another sample set first.",
                parent=self.dialog,
            )
            return

        dialog = tk.Toplevel(self.dialog)
        dialog.title("Merge Databases")
        dialog.transient(self.dialog)
        dialog.grab_set()
        dialog.geometry("+{}+{}".format(
            self.dialog.winfo_rootx() + 80,
            self.dialog.winfo_rooty() + 80,
        ))

        frame = ttk.Frame(dialog, padding=15)
        frame.pack(fill=tk.BOTH, expand=True)

        ttk.Label(
            frame,
            text=f"First source: {self.current_sample_set}",
            font=("Arial", 11, "bold"),
        ).pack(anchor=tk.W, pady=(0, 8))

        ttk.Label(frame, text="Second source database:").pack(anchor=tk.W)
        other_var = tk.StringVar(value=others[0])
        ttk.Combobox(
            frame, values=others, textvariable=other_var,
            state="readonly", width=40,
        ).pack(fill=tk.X, pady=(2, 10))

        ttk.Label(frame, text="New merged database name:").pack(anchor=tk.W)
        default_name = f"{self.current_sample_set}_merged"
        name_var = tk.StringVar(value=default_name)
        ttk.Entry(frame, textvariable=name_var, width=40).pack(
            fill=tk.X, pady=(2, 10),
        )

        ttk.Label(
            frame,
            text="Both source databases are left untouched.\n"
                 "If they share DataIDs, the duplicates from the second\n"
                 "source are auto-renamed with (2), (3), … suffixes.",
            font=("Arial", 9), foreground="gray",
        ).pack(anchor=tk.W, pady=(0, 10))

        def do_merge():
            target_name = name_var.get().strip()
            other_name = other_var.get()
            if not target_name or not other_name:
                return

            ok, err = validate_name(target_name)
            if not ok:
                messagebox.showerror("Invalid Name", err, parent=dialog)
                return
            std_target = standardize_name(target_name)
            target_path = os.path.join(data_dir, f"{std_target}.db")
            if os.path.exists(target_path):
                messagebox.showerror(
                    "Name In Use",
                    f"A database named '{std_target}' already exists.\n"
                    "Pick a different name.",
                    parent=dialog,
                )
                return

            src_a = os.path.join(data_dir, f"{self.current_sample_set}.db")
            src_b = os.path.join(data_dir, f"{other_name}.db")

            # Auto-resolve collisions by appending (2), (3), … to the
            # second source's duplicate DataIDs. Source A keeps its
            # original names; source B yields where they overlap.
            names_a = db_operations.list_image_names(src_a)
            names_b = db_operations.list_image_names(src_b)
            taken = set(names_a)
            rename_map: Dict[tuple, str] = {}
            renamed: List[tuple] = []  # (original, final) for the summary
            for name in names_b:
                final = self._next_free_name(name, taken)
                taken.add(final)
                if final != name:
                    rename_map[(src_b, name)] = final
                    renamed.append((name, final))

            # Create the destination DB with the canonical schema.
            try:
                ColorAnalysisDB(std_target)
            except Exception as e:
                messagebox.showerror(
                    "Create Failed",
                    f"Could not create new database:\n{e}",
                    parent=dialog,
                )
                return

            try:
                rows = db_operations.merge_databases(
                    [src_a, src_b], target_path, rename_map=rename_map,
                )
            except Exception as e:
                # Roll back the empty file we just created.
                try:
                    if os.path.exists(target_path):
                        os.remove(target_path)
                except OSError:
                    pass
                messagebox.showerror(
                    "Merge Failed",
                    f"Could not merge databases:\n{e}",
                    parent=dialog,
                )
                return

            dialog.destroy()
            self._load_sample_sets()
            try:
                self.sample_set_combo.set(std_target)
                self.current_sample_set = std_target
                self._refresh_data()
            except Exception:
                pass

            msg = (
                f"Created '{std_target}' with {rows} measurement"
                f"{'s' if rows != 1 else ''}.\n"
                "Source databases were not modified."
            )
            if renamed:
                rename_lines = "\n".join(
                    f"  • {orig} → {new}" for orig, new in renamed
                )
                msg += (
                    f"\n\nDataID collisions auto-renamed "
                    f"(from '{other_name}'):\n{rename_lines}"
                )
            messagebox.showinfo("Merge Complete", msg, parent=self.dialog)

        btn_row = ttk.Frame(frame)
        btn_row.pack(fill=tk.X, pady=(5, 0))
        ttk.Button(btn_row, text="Merge", command=do_merge).pack(side=tk.RIGHT, padx=(5, 0))
        ttk.Button(btn_row, text="Cancel", command=dialog.destroy).pack(side=tk.RIGHT)

    def _open_template_manager(self):
        """Open the Template Manager window."""
        from gui.template_manager import TemplateManager
        TemplateManager(self.parent)
    
    def _edit_dataid(self):
        """Preview and rename complete selected measurement sets."""
        if self.data_source.get() != "color_analysis":
            return
        from utils.dataid_editor import transform_dataid, rename_dataids

        path = self._get_current_database_path()
        # Use the cached records, not Tk's display values (numeric-looking
        # DataIDs may otherwise be coerced to numbers and lose leading zeros).
        selected = set(self.tree.selection()).intersection(self.tree.get_children())
        sets = {}
        for measurement in self.measurements:
            if str(measurement.get("id")) in selected:
                sets[int(measurement["set_id"])] = measurement["image_name"]
        if not path or not sets:
            messagebox.showinfo("Edit DataID", "Select one or more measurements first.",
                                parent=self.dialog)
            return

        dialog = tk.Toplevel(self.dialog)
        dialog.title("Edit DataID")
        dialog.transient(self.dialog)
        dialog.grab_set()
        dialog.minsize(620, 370)
        frame = ttk.Frame(dialog, padding=14)
        frame.pack(fill=tk.BOTH, expand=True)
        ttk.Label(frame, text=f"{len(sets)} selected measurement set(s)").pack(anchor=tk.W)
        ttk.Label(frame, text="All points in each set and matching individual/AVG sets will be renamed.",
                  wraplength=590).pack(anchor=tk.W, pady=(3, 10))

        mode = tk.StringVar(value="Rename" if len(sets) == 1 else "Replace text")
        find = tk.StringVar()
        replacement = tk.StringVar(value=next(iter(sets.values())) if len(sets) == 1 else "")
        position = tk.StringVar(value="Anywhere")
        controls = ttk.Frame(frame)
        controls.pack(fill=tk.X)
        controls.columnconfigure(1, weight=1)
        ttk.Label(controls, text="Operation").grid(row=0, column=0, sticky=tk.W, pady=3)
        modes = ["Replace text", "Remove text", "Add text"]
        if len(sets) == 1:
            modes.insert(0, "Rename")
        ttk.Combobox(controls, textvariable=mode, values=modes,
                     state="readonly").grid(row=0, column=1, sticky=tk.EW, pady=3)
        find_label = ttk.Label(controls, text="Find")
        find_label.grid(row=1, column=0, sticky=tk.W, pady=3)
        find_entry = ttk.Entry(controls, textvariable=find)
        find_entry.grid(row=1, column=1, sticky=tk.EW, pady=3)
        replacement_label = ttk.Label(controls, text="Replace with")
        replacement_label.grid(row=2, column=0, sticky=tk.W, pady=3)
        replacement_entry = ttk.Entry(controls, textvariable=replacement)
        replacement_entry.grid(row=2, column=1, sticky=tk.EW, pady=3)
        position_label = ttk.Label(controls, text="Position")
        position_label.grid(row=3, column=0, sticky=tk.W, pady=3)
        position_combo = ttk.Combobox(controls, textvariable=position, state="readonly",
                                      values=["Anywhere", "Beginning", "End"])
        position_combo.grid(row=3, column=1, sticky=tk.EW, pady=3)

        ttk.Label(frame, text="Preview (literal, case-sensitive text)").pack(anchor=tk.W, pady=(10, 3))
        preview_frame = ttk.Frame(frame)
        preview_frame.pack(fill=tk.BOTH, expand=True)
        preview = ttk.Treeview(preview_frame, columns=("old", "new"),
                               show="headings", height=8, selectmode="none")
        for key, title in (("old", "Current DataID"), ("new", "Proposed DataID")):
            preview.heading(key, text=title)
            preview.column(key, width=285, minwidth=100)
        scroll = ttk.Scrollbar(preview_frame, orient=tk.VERTICAL, command=preview.yview)
        preview.configure(yscrollcommand=scroll.set)
        preview.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scroll.pack(side=tk.RIGHT, fill=tk.Y)
        status = tk.StringVar()
        ttk.Label(frame, textvariable=status, wraplength=590).pack(anchor=tk.W, pady=5)
        buttons = ttk.Frame(frame)
        buttons.pack(fill=tk.X)
        changes = {}

        def apply():
            try:
                count, rows, details = rename_dataids(path, changes, include_details=True)
            except Exception as exc:
                messagebox.showerror("DataID not changed", str(exc), parent=dialog)
                return
            if not count:
                messagebox.showinfo("No DataID changed",
                                    "No proposed changes were saved. Check the preview.",
                                    parent=dialog)
                return
            dialog.destroy()
            # Clear a potentially obsolete filter so renamed rows are visible.
            self._clear_tree_items()
            self.filter_var.set("")
            self._refresh_data()
            self.status_var.set(f"Renamed {count} set(s), {rows} measurement row(s)")
            summary = "\n".join(
                f"{name}: {entry['sets']} set(s), {entry['rows']} measurement row(s)"
                for name, entry in details.items()
            )
            messagebox.showinfo(
                "DataID updated",
                f"Updated databases:\n\n{summary}\n\n"
                f"Total: {count} set(s), {rows} measurement row(s).\n"
                "Analytical values unchanged.",
                parent=self.dialog,
            )

        apply_btn = ttk.Button(buttons, text="Apply Changes", command=apply)
        apply_btn.pack(side=tk.RIGHT, padx=(5, 0))
        ttk.Button(buttons, text="Cancel", command=dialog.destroy).pack(side=tk.RIGHT)

        def update_preview(*_):
            op = {"Rename": "rename", "Replace text": "replace",
                  "Remove text": "remove", "Add text": "add"}[mode.get()]
            find_state = "normal" if op in ("replace", "remove") else "disabled"
            find_entry.configure(state=find_state)
            replacement_entry.configure(state="disabled" if op == "remove" else "normal")
            replacement_label.configure(text={"rename": "New DataID", "add": "Text to add"}.get(op, "Replace with"))
            if op == "add":
                position_combo.configure(values=["Beginning", "End"], state="readonly")
                if position.get() == "Anywhere":
                    position.set("End")
                    return
            else:
                position_combo.configure(values=["Anywhere", "Beginning", "End"],
                                         state="disabled" if op == "rename" else "readonly")
            changes.clear()
            preview.delete(*preview.get_children())
            invalid = False
            for set_id, old in sets.items():
                new = transform_dataid(old, op, find.get(), replacement.get(), position.get().lower())
                preview.insert("", "end", values=(old, new))
                if new != old:
                    changes[set_id] = (old, new)
                    invalid |= not new.strip() or any(ord(c) < 32 or ord(c) == 127 for c in new)
            all_names = [changes.get(sid, (old, old))[1] for sid, old in sets.items()]
            duplicate = len(all_names) != len(set(all_names))
            if invalid:
                status.set("A proposed DataID is empty or contains invalid control characters.")
            elif duplicate:
                status.set("Two selected sets would have the same DataID.")
            else:
                status.set(f"{len(changes)} of {len(sets)} selected sets will change. "
                           "Existing identifiers and previous ownership are checked before saving.")
            apply_btn.configure(state="normal" if changes and not invalid and not duplicate else "disabled")

        def mode_changed(*_):
            # A new bulk operation should not inherit the initial single-ID
            # rename text (which would otherwise be appended/replaced by accident).
            replacement.set(next(iter(sets.values())) if mode.get() == "Rename" else "")
            find.set("")
            position.set("End" if mode.get() == "Add text" else "Anywhere")
            update_preview()

        mode.trace_add("write", mode_changed)
        for var in (find, replacement, position):
            var.trace_add("write", update_preview)
        dialog.bind("<Escape>", lambda _event: dialog.destroy())
        update_preview()
        if mode.get() == "Rename":
            replacement_entry.focus_set()
            replacement_entry.selection_range(0, tk.END)
        else:
            find_entry.focus_set()

    def _delete_selected(self):
        """Delete selected items from database."""
        if not self.selected_items:
            messagebox.showinfo("No Selection", "Please select items to delete")
            return
        
        current_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        
        if self.data_source.get() == "color_analysis":
            if not messagebox.askyesno("Confirm Delete",
                                      f"Delete {len(self.selected_items)} selected measurements?\n\n"
                                      "This action cannot be undone."):
                return
            
            try:
                from utils.color_analysis_db import ColorAnalysisDB
                db = ColorAnalysisDB(self.current_sample_set)
                
                # Get the IDs of selected items (using item IIDs which are the database IDs)
                selected_ids = list(self.selected_items)
                
                # Delete from database
                with sqlite3.connect(db.db_path) as conn:
                    cursor = conn.cursor()
                    deleted_count = 0
                    for measurement_id in selected_ids:
                        print(f"DEBUG: Attempting to delete measurement with ID: {measurement_id}")
                        cursor.execute(
                            "DELETE FROM color_measurements WHERE id = ?",
                            (measurement_id,)
                        )
                        deleted_count += cursor.rowcount
                        print(f"DEBUG: Rows affected: {cursor.rowcount}")
                    conn.commit()
                    print(f"DEBUG: Total deleted rows: {deleted_count}")
                    
                    if deleted_count == 0:
                        messagebox.showwarning("Delete Warning", 
                                             f"No rows were deleted. The selected items may no longer exist in the database.")
                        self._refresh_data()  # Refresh to show current state
                        return
                
                # Refresh display
                self._refresh_data()
                messagebox.showinfo("Success", f"Deleted {len(selected_ids)} measurements")
                
            except Exception as e:
                messagebox.showerror("Error", f"Failed to delete measurements: {str(e)}")
        
        else:  # color_libraries
            if not messagebox.askyesno("Confirm Delete",
                                      f"Delete {len(self.selected_items)} selected colors?\n\n"
                                      "This action cannot be undone."):
                return
            
            try:
                db_path = os.path.join(current_dir, "data", "color_libraries", self.current_sample_set)
                
                # Get the IDs of selected items
                selected_ids = []
                for item_id in self.selected_items:
                    values = self.tree.item(item_id)['values']
                    if values:
                        selected_ids.append(values[0])  # First column is ID
                
                # Delete from database
                with sqlite3.connect(db_path) as conn:
                    cursor = conn.cursor()
                    for color_id in selected_ids:
                        cursor.execute(
                            "DELETE FROM library_colors WHERE id = ?",
                            (color_id,)
                        )
                    conn.commit()
                
                # Refresh display
                self._refresh_data()
                messagebox.showinfo("Success", f"Deleted {len(selected_ids)} colors")
                
            except Exception as e:
                messagebox.showerror("Error", f"Failed to delete colors: {str(e)}")

    def _open_audit_report_dialog(self):
        """Export a read-only report for a saved set or database."""
        from pathlib import Path
        from tkinter import filedialog, messagebox
        from utils.audit_report import (
            export_audit_csv,
            export_database_audit_txt,
        )

        if self.data_source.get() != "color_analysis":
            messagebox.showinfo(
                "Audit Report",
                "Audit Reports are available for color-analysis databases."
            )
            return

        database_path = self._get_current_database_path()

        if not database_path or not Path(database_path).is_file():
            messagebox.showerror(
                "Audit Report",
                "Please select an existing analysis database."
            )
            return

        # Identify complete saved sets, not individual markers.
        selected_sets = set()
        for item in self.tree.selection():
            values = self.tree.item(item, "values")
            if values:
                selected_sets.add(int(values[0]))

        dialog = tk.Toplevel(self.dialog)
        dialog.title("Audit Report")
        dialog.transient(self.dialog)
        dialog.resizable(False, False)

        frame = ttk.Frame(dialog, padding=18)
        frame.pack(fill=tk.BOTH, expand=True)

        ttk.Label(
            frame,
            text=f"Database: {Path(database_path).name}"
        ).pack(anchor=tk.W, pady=(0, 12))

        report_scope = tk.StringVar(value="database")
        selected_set_id = None

        if len(selected_sets) == 1:
            selected_set_id = next(iter(selected_sets))
            report_scope.set("selected")

            ttk.Radiobutton(
                frame,
                text=f"Complete selected measurement set (Set ID {selected_set_id})",
                variable=report_scope,
                value="selected"
            ).pack(anchor=tk.W, pady=3)

        ttk.Radiobutton(
            frame,
            text="Entire selected database",
            variable=report_scope,
            value="database"
        ).pack(anchor=tk.W, pady=3)

        if len(selected_sets) > 1:
            ttk.Label(
                frame,
                text="Multiple saved sets selected; entire database report available."
            ).pack(anchor=tk.W, pady=(6, 0))

        report_format = tk.StringVar(value="txt")

        format_row = ttk.Frame(frame)
        format_row.pack(anchor=tk.W, pady=(14, 8))

        ttk.Label(format_row, text="Format:").pack(side=tk.LEFT)

        ttk.Radiobutton(
            format_row, text="TXT",
            variable=report_format, value="txt"
        ).pack(side=tk.LEFT, padx=10)

        ttk.Radiobutton(
            format_row, text="CSV",
            variable=report_format, value="csv"
        ).pack(side=tk.LEFT, padx=10)

        def save_report():
            extension = report_format.get()
            chosen_set = (
                selected_set_id
                if report_scope.get() == "selected"
                else None
            )

            stem = Path(database_path).stem
            if chosen_set is not None:
                stem += f"_Set_{chosen_set}"

            filename = f"{stem}_Audit_Report.{extension}"

            initial_dir = getattr(
                self.app,
                "_audit_report_last_directory",
                str(Path.home() / "Desktop")
            )

            output = filedialog.asksaveasfilename(
                parent=dialog,
                title="Save Audit Report",
                initialdir=initial_dir,
                initialfile=filename,
                defaultextension=f".{extension}",
                filetypes=[
                    (extension.upper() + " files", f"*.{extension}")
                ],
            )

            if not output:
                return

            output_path = Path(output)

            # Exporters use exclusive creation; never silently replace.
            if output_path.exists():
                messagebox.showerror(
                    "Audit Report",
                    "That report file already exists.\n"
                    "Please choose a new filename.",
                    parent=dialog,
                )
                return

            try:
                if extension == "txt":
                    export_database_audit_txt(
                        database_path,
                        output_path,
                        set_id=chosen_set,
                    )
                else:
                    export_audit_csv(
                        database_path,
                        output_path,
                        set_id=chosen_set,
                    )

                # Audit reports are reference documents, not editable exports.
                # Remove ordinary write permissions after successful creation.
                output_path.chmod(0o444)

                if output_path.stat().st_mode & 0o222:
                    raise PermissionError(
                        "Audit Report was created but could not be "
                        "made read-only."
                    )

                self.app._audit_report_last_directory = str(
                    output_path.parent
                )

                messagebox.showinfo(
                    "Audit Report",
                    f"Report saved successfully:\n\n{output_path}",
                    parent=dialog,
                )
                dialog.destroy()

            except Exception as exc:
                messagebox.showerror(
                    "Audit Report Error",
                    str(exc),
                    parent=dialog,
                )

        buttons = ttk.Frame(frame)
        buttons.pack(fill=tk.X, pady=(12, 0))

        ttk.Button(
            buttons,
            text="Cancel",
            command=dialog.destroy
        ).pack(side=tk.RIGHT, padx=(8, 0))

        ttk.Button(
            buttons,
            text="Save Report",
            command=save_report
        ).pack(side=tk.RIGHT)

        dialog.grab_set()
        dialog.wait_window()

    
    def _export_to_csv(self):
        """Export current database view to CSV file."""
        if not self.current_sample_set:
            messagebox.showinfo("No Database Selected", "Please select a database first")
            return
        
        try:
            # Get suggested filename
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            default_filename = f"{self.current_sample_set}_{timestamp}.csv"
            
            # Ask user for save location
            filepath = filedialog.asksaveasfilename(
                title="Export Database to CSV",
                defaultextension=".csv",
                filetypes=[
                    ('CSV files', '*.csv'),
                    ('All files', '*.*')
                ],
                initialfile=default_filename
            )
            
            if not filepath:
                return
            
            # Export based on data source
            if self.data_source.get() == "color_analysis":
                success = self._export_color_analysis_to_csv(filepath)
            else:  # color_libraries
                success = self._export_color_library_to_csv(filepath)
            
            if success:
                messagebox.showinfo(
                    "Export Successful",
                    f"Database exported successfully!\n\n"
                    f"File: {os.path.basename(filepath)}\n\n"
                    f"You can now edit this file in a spreadsheet application \n"
                    f"and reimport it using the 'Import CSV' button."
                )
            else:
                messagebox.showerror("Export Failed", "Failed to export database to CSV")
                
        except Exception as e:
            messagebox.showerror("Export Error", f"Failed to export database:\n\n{str(e)}")
    
    def _export_color_analysis_to_csv(self, filepath: str) -> bool:
        """Export color analysis database to CSV (respects normalization preference)."""
        try:
            from utils.color_analysis_db import ColorAnalysisDB
            db = ColorAnalysisDB(self.current_sample_set)
            measurements = db.get_all_measurements()
            
            if not measurements:
                messagebox.showinfo("No Data", "No measurements found to export")
                return False
            
            # Check user preferences for normalization
            try:
                from utils.user_preferences import get_preferences_manager
                prefs = get_preferences_manager()
                use_normalized = prefs.get_export_normalized_values()
            except:
                use_normalized = False
            
            # Define CSV headers based on normalization preference.
            # `sample_anchor` and the six stddev columns are always included so a
            # user can round-trip edit a CSV without losing those fields on import.
            stddev_headers = [
                'rgb_r_stddev', 'rgb_g_stddev', 'rgb_b_stddev',
                'lab_l_stddev', 'lab_a_stddev', 'lab_b_stddev',
            ]
            if use_normalized:
                headers = [
                    'id', 'set_id', 'image_name', 'measurement_date', 'coordinate_point',
                    'l_norm', 'a_norm', 'b_norm', 'r_norm', 'g_norm', 'b_norm_rgb',
                    'x_position', 'y_position',
                    'sample_type', 'sample_size', 'sample_anchor',
                    'notes', 'is_averaged',
                ] + stddev_headers + ['sampled_pixel_count']
            else:
                headers = [
                    'id', 'set_id', 'image_name', 'measurement_date', 'coordinate_point',
                    'l_value', 'a_value', 'b_value', 'rgb_r', 'rgb_g', 'rgb_b',
                    'x_position', 'y_position',
                    'sample_type', 'sample_size', 'sample_anchor',
                    'notes', 'is_averaged',
                ] + stddev_headers + ['sampled_pixel_count']
            
            with open(filepath, 'w', newline='', encoding='utf-8') as csvfile:
                writer = csv.writer(csvfile)
                writer.writerow(headers)
                
                for measurement in measurements:
                    # Get values from database
                    l_val = measurement.get('l_value', 0) or 0
                    a_val = measurement.get('a_value', 0) or 0
                    b_val = measurement.get('b_value', 0) or 0
                    r_val = measurement.get('rgb_r', 0) or 0
                    g_val = measurement.get('rgb_g', 0) or 0
                    b_rgb = measurement.get('rgb_b', 0) or 0
                    
                    # Detect if data is ALREADY normalized (0-1 range) vs raw
                    # Plot_3D imports SHOULD be converted to raw, but legacy data might be stored normalized
                    is_already_normalized = False
                    if l_val <= 1.0 and abs(a_val) <= 1.0 and abs(b_val) <= 1.0:
                        # Values are in 0-1 range, likely already normalized
                        is_already_normalized = True
                    
                    # Stddev fields are optional in the DB; fall back to empty
                    # string so users can see the column exists even when absent.
                    def _sd(key):
                        v = measurement.get(key)
                        return v if v is not None else ''
                    stddev_cells = [
                        _sd('rgb_r_stddev'), _sd('rgb_g_stddev'), _sd('rgb_b_stddev'),
                        _sd('lab_l_stddev'), _sd('lab_a_stddev'), _sd('lab_b_stddev'),
                    ]
                    
                    if use_normalized:
                        if is_already_normalized:
                            # Data is already in 0-1 range, use as-is (legacy Plot_3D import)
                            l_norm = round(l_val, 4)
                            a_norm = round(a_val, 4)
                            b_norm = round(b_val, 4)
                            r_norm = round(r_val, 4)
                            g_norm = round(g_val, 4)
                            b_rgb_norm = round(b_rgb, 4)
                        else:
                            # Normalize raw values for Plot_3D compatibility (0-1 range)
                            # L*: 0-100 → 0-1
                            l_norm = round(l_val / 100.0, 4) if l_val else 0.0
                            # a*, b*: -128 to +127 → 0-1
                            a_norm = round((a_val + 128.0) / 255.0, 4)
                            b_norm = round((b_val + 128.0) / 255.0, 4)
                            # RGB: 0-255 → 0-1
                            r_norm = round(r_val / 255.0, 4) if r_val else 0.0
                            g_norm = round(g_val / 255.0, 4) if g_val else 0.0
                            b_rgb_norm = round(b_rgb / 255.0, 4) if b_rgb else 0.0
                        
                        row = [
                            measurement.get('id', ''),
                            measurement.get('set_id', ''),
                            measurement.get('image_name', ''),
                            measurement.get('measurement_date', ''),
                            measurement.get('coordinate_point', ''),
                            l_norm,
                            a_norm,
                            b_norm,
                            r_norm,
                            g_norm,
                            b_rgb_norm,
                            measurement.get('x_position', ''),
                            measurement.get('y_position', ''),
                            measurement.get('sample_type', ''),
                            measurement.get('sample_size', ''),
                            measurement.get('sample_anchor', ''),
                            measurement.get('notes', ''),
                            measurement.get('is_averaged', ''),
                        ] + stddev_cells + [_sd('sampled_pixel_count')]
                    else:
                        # Export raw values
                        row = [
                            measurement.get('id', ''),
                            measurement.get('set_id', ''),
                            measurement.get('image_name', ''),
                            measurement.get('measurement_date', ''),
                            measurement.get('coordinate_point', ''),
                            l_val,
                            a_val,
                            b_val,
                            r_val,
                            g_val,
                            b_rgb,
                            measurement.get('x_position', ''),
                            measurement.get('y_position', ''),
                            measurement.get('sample_type', ''),
                            measurement.get('sample_size', ''),
                            measurement.get('sample_anchor', ''),
                            measurement.get('notes', ''),
                            measurement.get('is_averaged', ''),
                        ] + stddev_cells + [_sd('sampled_pixel_count')]
                    
                    writer.writerow(row)
            
            return True
            
        except Exception as e:
            print(f"Error exporting color analysis to CSV: {e}")
            import traceback
            traceback.print_exc()
            return False
    
    def _export_color_library_to_csv(self, filepath: str) -> bool:
        """Export color library database to CSV."""
        try:
            from utils.color_library import ColorLibrary
            library = ColorLibrary(self.current_sample_set)
            colors = library.get_all_colors()
            
            if not colors:
                messagebox.showinfo("No Data", "No colors found to export")
                return False
            
            # Use the same format as ColorLibrary.export_library method
            headers = ['name', 'description', 'lab_l', 'lab_a', 'lab_b', 'category', 'source', 'notes']
            
            with open(filepath, 'w', newline='', encoding='utf-8') as csvfile:
                writer = csv.writer(csvfile)
                writer.writerow(headers)
                
                for color in colors:
                    row = [
                        color.name,
                        color.description,
                        color.lab[0],  # L*
                        color.lab[1],  # a*
                        color.lab[2],  # b*
                        color.category,
                        color.source,
                        color.notes or ''
                    ]
                    writer.writerow(row)
            
            return True
            
        except Exception as e:
            print(f"Error exporting color library to CSV: {e}")
            return False
    
    def _import_from_csv(self):
        """Import CSV data back into the database with validation and safety checks."""
        if not self.current_sample_set:
            messagebox.showinfo("No Database Selected", "Please select a database first")
            return
        
        try:
            # Ask user to select CSV file
            filepath = filedialog.askopenfilename(
                title="Import CSV to Database",
                filetypes=[
                    ('CSV files', '*.csv'),
                    ('All files', '*.*')
                ]
            )
            
            if not filepath:
                return
            
            # Show import options dialog
            import_options = self._show_import_options_dialog()
            if not import_options:
                return
            
            # Create backup before import if requested
            backup_path = None
            if import_options['create_backup']:
                backup_path = self._create_database_backup()
                if not backup_path:
                    messagebox.showerror("Backup Failed", "Could not create backup. Import cancelled.")
                    return
            
            # Import based on data source
            if self.data_source.get() == "color_analysis":
                success = self._import_color_analysis_from_csv(filepath, import_options)
            else:  # color_libraries
                success = self._import_color_library_from_csv(filepath, import_options)
            
            if success:
                self._refresh_data()
                backup_msg = f"\n\nBackup created: {os.path.basename(backup_path)}" if backup_path else ""
                messagebox.showinfo(
                    "Import Successful",
                    f"CSV data imported successfully!{backup_msg}\n\n"
                    f"Database has been updated with the imported data."
                )
            else:
                messagebox.showerror("Import Failed", "Failed to import CSV data")
                
        except Exception as e:
            messagebox.showerror("Import Error", f"Failed to import CSV data:\n\n{str(e)}")
    
    def _show_import_options_dialog(self) -> Optional[Dict]:
        """Show dialog for import options."""
        dialog = tk.Toplevel(self.dialog)
        dialog.title("Import Options")
        dialog.geometry("400x300")
        dialog.transient(self.dialog)
        dialog.grab_set()
        
        # Center the dialog
        dialog.geometry("+{}+{}".format(
            self.dialog.winfo_rootx() + 50,
            self.dialog.winfo_rooty() + 50
        ))
        
        # Variables for options
        create_backup = tk.BooleanVar(value=True)
        replace_mode = tk.StringVar(value="replace")
        validate_data = tk.BooleanVar(value=True)
        
        result = {}
        
        # Main frame
        main_frame = ttk.Frame(dialog, padding="10")
        main_frame.pack(fill=tk.BOTH, expand=True)
        
        # Title
        ttk.Label(main_frame, text="Import CSV Options", font=("Arial", 12, "bold")).pack(pady=(0, 10))
        
        # Backup option
        backup_frame = ttk.LabelFrame(main_frame, text="Safety", padding="5")
        backup_frame.pack(fill=tk.X, pady=5)
        ttk.Checkbutton(backup_frame, text="Create backup before import (recommended)", 
                       variable=create_backup).pack(anchor=tk.W)
        
        # Replace mode
        mode_frame = ttk.LabelFrame(main_frame, text="Import Mode", padding="5")
        mode_frame.pack(fill=tk.X, pady=5)
        ttk.Radiobutton(mode_frame, text="Replace existing data", variable=replace_mode, 
                       value="replace").pack(anchor=tk.W)
        ttk.Radiobutton(mode_frame, text="Append to existing data", variable=replace_mode, 
                       value="append").pack(anchor=tk.W)
        
        # Validation option
        validation_frame = ttk.LabelFrame(main_frame, text="Validation", padding="5")
        validation_frame.pack(fill=tk.X, pady=5)
        ttk.Checkbutton(validation_frame, text="Validate data before import", 
                       variable=validate_data).pack(anchor=tk.W)
        
        # Info text
        info_text = (
            "• Replace mode will clear existing data first\n"
            "• Append mode will add to existing data\n"
            "• Validation checks for data format and ranges"
        )
        ttk.Label(main_frame, text=info_text, font=("Arial", 9), foreground="gray").pack(pady=10)
        
        # Buttons
        button_frame = ttk.Frame(main_frame)
        button_frame.pack(fill=tk.X, pady=(10, 0))
        
        def on_import():
            result.update({
                'create_backup': create_backup.get(),
                'replace_mode': replace_mode.get(),
                'validate_data': validate_data.get()
            })
            dialog.destroy()
        
        def on_cancel():
            dialog.destroy()
        
        ttk.Button(button_frame, text="Import", command=on_import).pack(side=tk.RIGHT, padx=(5, 0))
        ttk.Button(button_frame, text="Cancel", command=on_cancel).pack(side=tk.RIGHT)
        
        # Wait for dialog to close
        dialog.wait_window()
        
        return result if result else None
    
    def _create_database_backup(self) -> Optional[str]:
        """Create a backup of the current database."""
        try:
            if self.data_source.get() == "color_analysis":
                from utils.path_utils import get_color_analysis_dir
                source_dir = get_color_analysis_dir()
                source_file = os.path.join(source_dir, f"{self.current_sample_set}.db")
            else:  # color_libraries
                from utils.path_utils import get_color_libraries_dir
                source_dir = get_color_libraries_dir()
                # Try different naming conventions
                source_file = None
                if os.path.exists(os.path.join(source_dir, f"{self.current_sample_set}_library.db")):
                    source_file = os.path.join(source_dir, f"{self.current_sample_set}_library.db")
                elif os.path.exists(os.path.join(source_dir, f"{self.current_sample_set}.db")):
                    source_file = os.path.join(source_dir, f"{self.current_sample_set}.db")
                
                if not source_file:
                    raise Exception(f"Database file not found: {self.current_sample_set}")
            
            if not os.path.exists(source_file):
                raise Exception(f"Database file not found: {source_file}")
            
            # Create backup filename with timestamp
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            backup_filename = f"{os.path.basename(source_file)}.backup_{timestamp}"
            backup_path = os.path.join(source_dir, backup_filename)
            
            # Copy the file
            shutil.copy2(source_file, backup_path)
            
            print(f"Created backup: {backup_path}")
            return backup_path
            
        except Exception as e:
            print(f"Error creating backup: {e}")
            return None
    
    def _import_color_analysis_from_csv(self, filepath: str, options: Dict) -> bool:
        """Import color analysis data from CSV."""
        try:
            # Validate CSV format first
            if options['validate_data'] and not self._validate_color_analysis_csv(filepath):
                return False
            
            from utils.color_analysis_db import ColorAnalysisDB
            db = ColorAnalysisDB(self.current_sample_set)
            
            # Clear existing data if replace mode
            if options['replace_mode'] == 'replace':
                if not db.clear_all_measurements():
                    raise Exception("Failed to clear existing measurements")
            
            # Read and import CSV data
            with open(filepath, 'r', encoding='utf-8') as csvfile:
                reader = csv.DictReader(csvfile)
                headers = reader.fieldnames or []
                header_set = set(headers)
                # Detect which Lab/RGB family the CSV uses. The validator already
                # ensured at least one family is complete, so this is safe.
                using_norm = (
                    all(h in header_set for h in self._CSV_NORM_LAB_RGB)
                    and not all(h in header_set for h in self._CSV_RAW_LAB_RGB)
                )
                print(f"Importing color analysis CSV using {'normalised' if using_norm else 'raw'} Lab/RGB columns")
                
                def _opt_float(val):
                    """Parse a stddev-style optional float cell; '' / None -> None."""
                    if val is None:
                        return None
                    s = str(val).strip()
                    if not s:
                        return None
                    try:
                        return float(s)
                    except ValueError:
                        return None
                
                imported_count = 0
                # Track measurement sets to create them as needed
                created_sets = {}
                
                for row in reader:
                    # Skip empty rows
                    if not any(row.values()):
                        continue
                    
                    try:
                        # Handle set_id - create measurement set if needed
                        image_name = row.get('image_name', 'Imported_Image')
                        set_id = row.get('set_id')
                        
                        if set_id:
                            set_id = int(set_id)
                            # Create measurement set if not exists (keyed by image_name)
                            if image_name not in created_sets:
                                existing_set_id = db.create_measurement_set(image_name, "Imported from CSV")
                                created_sets[image_name] = existing_set_id
                            # Use the actual set_id from the created/existing set
                            actual_set_id = created_sets[image_name]
                        else:
                            # No set_id in CSV, create one
                            if image_name not in created_sets:
                                actual_set_id = db.create_measurement_set(image_name, "Imported from CSV")
                                created_sets[image_name] = actual_set_id
                            else:
                                actual_set_id = created_sets[image_name]
                        
                        # Decode Lab/RGB from whichever family the CSV uses.
                        if using_norm:
                            # Normalised inputs are on 0..1; map back to StampZ's
                            # canonical ranges (L*: 0..100, a*/b*: -128..+127,
                            # RGB: 0..255) so downstream code behaves the same
                            # regardless of how the CSV was written.
                            l_value = float(row['l_norm']) * 100.0
                            a_value = float(row['a_norm']) * 255.0 - 128.0
                            b_value = float(row['b_norm']) * 255.0 - 128.0
                            rgb_r = float(row['r_norm']) * 255.0
                            rgb_g = float(row['g_norm']) * 255.0
                            rgb_b = float(row['b_norm_rgb']) * 255.0
                        else:
                            l_value = float(row['l_value'])
                            a_value = float(row['a_value'])
                            b_value = float(row['b_value'])
                            rgb_r = float(row['rgb_r'])
                            rgb_g = float(row['rgb_g'])
                            rgb_b = float(row['rgb_b'])
                        
                        # Import measurement (without image_name parameter).
                        # sample_anchor + stddev fields are preserved when present.
                        success = db.save_color_measurement(
                            set_id=actual_set_id,
                            coordinate_point=int(row['coordinate_point']) if row.get('coordinate_point') else 1,
                            x_pos=float(row['x_position']) if row.get('x_position') else 0,
                            y_pos=float(row['y_position']) if row.get('y_position') else 0,
                            l_value=l_value,
                            a_value=a_value,
                            b_value=b_value,
                            rgb_r=rgb_r,
                            rgb_g=rgb_g,
                            rgb_b=rgb_b,
                            sample_type=row.get('sample_type', 'circle'),
                            sample_size=row.get('sample_size', '10x10'),
                            sample_anchor=row.get('sample_anchor', 'center'),
                            notes=row.get('notes', ''),
                            rgb_r_stddev=_opt_float(row.get('rgb_r_stddev')),
                            rgb_g_stddev=_opt_float(row.get('rgb_g_stddev')),
                            rgb_b_stddev=_opt_float(row.get('rgb_b_stddev')),
                            lab_l_stddev=_opt_float(row.get('lab_l_stddev')),
                            lab_a_stddev=_opt_float(row.get('lab_a_stddev')),
                            lab_b_stddev=_opt_float(row.get('lab_b_stddev')),
                            sampled_pixel_count=int(row['sampled_pixel_count']) if (row.get('sampled_pixel_count') or '').strip() else None,
                        )
                        
                        if success:
                            imported_count += 1
                            print(f"Successfully imported row {imported_count}: {image_name}, point {row.get('coordinate_point')}")
                        else:
                            print(f"Failed to save measurement for row: {row}")
                    except (ValueError, TypeError) as e:
                        print(f"Error importing row: {e}")
                        print(f"Row data: {row}")
                        print(f"Problematic values - set_id: {row.get('set_id')}, coord_point: {row.get('coordinate_point')}")
                        continue
                    except Exception as e:
                        print(f"Unexpected error importing row: {e}")
                        print(f"Row data: {row}")
                        continue
            
            print(f"Import complete: {imported_count} measurements imported successfully")
            if imported_count == 0:
                print("No measurements were imported. Check the CSV format and data.")
            return imported_count > 0
            
        except Exception as e:
            print(f"Error importing color analysis from CSV: {e}")
            return False
    
    def _import_color_library_from_csv(self, filepath: str, options: Dict) -> bool:
        """Import color library data from CSV."""
        try:
            # Validate CSV format first
            if options['validate_data'] and not self._validate_color_library_csv(filepath):
                return False
            
            from utils.color_library import ColorLibrary
            library = ColorLibrary(self.current_sample_set)
            
            # For color libraries, we use the existing import_library method
            # which handles replace vs append logic
            replace_existing = (options['replace_mode'] == 'replace')
            
            imported_count = library.import_library(
                filename=filepath,
                replace_existing=replace_existing
            )
            
            return imported_count > 0
            
        except Exception as e:
            print(f"Error importing color library from CSV: {e}")
            return False
    
    # Column groups recognised by the color-analysis CSV round-trip.
    # The importer accepts either the raw family (l_value, a_value, ..., rgb_b)
    # or the normalised family written when 'Export normalized values' is on
    # (l_norm, a_norm, b_norm, r_norm, g_norm, b_norm_rgb).
    _CSV_RAW_LAB_RGB = ['l_value', 'a_value', 'b_value', 'rgb_r', 'rgb_g', 'rgb_b']
    _CSV_NORM_LAB_RGB = ['l_norm', 'a_norm', 'b_norm', 'r_norm', 'g_norm', 'b_norm_rgb']
    
    def _validate_color_analysis_csv(self, filepath: str) -> bool:
        """Validate color analysis CSV format.
        
        Accepts either raw column names (l_value/... /rgb_b) or the normalised
        ones written when the 'Export normalized values' preference is on
        (l_norm/... /b_norm_rgb). Either family is treated as 'present';
        the importer will denormalise as needed.
        """
        try:
            raw_required = self._CSV_RAW_LAB_RGB
            norm_required = self._CSV_NORM_LAB_RGB
            recommended_headers = ['image_name', 'coordinate_point', 'x_position', 'y_position']
            
            with open(filepath, 'r', encoding='utf-8') as csvfile:
                reader = csv.DictReader(csvfile)
                headers = reader.fieldnames or []
                header_set = set(headers)
                
                print(f"CSV headers found: {headers}")
                
                has_raw = all(h in header_set for h in raw_required)
                has_norm = all(h in header_set for h in norm_required)
                
                if not has_raw and not has_norm:
                    # Report whichever family is closer to satisfied for a useful error.
                    missing_raw = [h for h in raw_required if h not in header_set]
                    missing_norm = [h for h in norm_required if h not in header_set]
                    closest = missing_raw if len(missing_raw) <= len(missing_norm) else missing_norm
                    closest_family = 'raw' if closest is missing_raw else 'normalised'
                    messagebox.showerror(
                        "Invalid CSV Format",
                        f"Missing required columns (closest match: {closest_family} family):\n\n"
                        f"{', '.join(closest)}\n\n"
                        f"Accepts either:\n  • {', '.join(raw_required)}\n"
                        f"  • {', '.join(norm_required)}"
                    )
                    return False
                
                use_norm = has_norm and not has_raw
                lab_rgb_cols = norm_required if use_norm else raw_required
                
                # Warn about missing recommended headers
                missing_recommended = [h for h in recommended_headers if h not in header_set]
                if missing_recommended:
                    if not messagebox.askyesno(
                        "Missing Recommended Columns",
                        f"The following recommended columns are missing:\n\n{', '.join(missing_recommended)}\n\n"
                        f"This may result in incomplete data import. Continue anyway?"
                    ):
                        return False
                
                # Validate a few rows for data format using the detected family.
                row_count = 0
                for row in reader:
                    if row_count >= 5:  # Check first 5 rows
                        break
                    
                    try:
                        for col in lab_rgb_cols:
                            float(row[col])
                        
                        # Validate optional numeric fields if present
                        if row.get('x_position'):
                            float(row['x_position'])
                        if row.get('y_position'):
                            float(row['y_position'])
                        if row.get('coordinate_point'):
                            int(row['coordinate_point'])
                        
                        row_count += 1
                    except (ValueError, KeyError) as e:
                        messagebox.showerror(
                            "Invalid Data Format",
                            f"Invalid numeric data in row {row_count + 2}:\n\n{str(e)}"
                        )
                        return False
            
            print(f"CSV validation passed for {row_count} sample rows (family: {'norm' if use_norm else 'raw'})")
            return True
            
        except Exception as e:
            messagebox.showerror("Validation Error", f"Failed to validate CSV:\n\n{str(e)}")
            return False
    
    def _validate_color_library_csv(self, filepath: str) -> bool:
        """Validate color library CSV format."""
        try:
            required_headers = ['name', 'lab_l', 'lab_a', 'lab_b']
            
            with open(filepath, 'r', encoding='utf-8') as csvfile:
                reader = csv.DictReader(csvfile)
                headers = reader.fieldnames
                
                # Check for required headers
                missing_headers = [h for h in required_headers if h not in headers]
                if missing_headers:
                    messagebox.showerror(
                        "Invalid CSV Format",
                        f"Missing required columns:\n\n{', '.join(missing_headers)}\n\n"
                        f"Required columns: {', '.join(required_headers)}"
                    )
                    return False
                
                # Validate a few rows
                row_count = 0
                for row in reader:
                    if row_count >= 5:  # Check first 5 rows
                        break
                    
                    try:
                        # Check name is not empty
                        if not row['name'].strip():
                            raise ValueError("Empty color name")
                        
                        # Try to convert Lab values
                        float(row['lab_l'])
                        float(row['lab_a']) 
                        float(row['lab_b'])
                        row_count += 1
                    except (ValueError, KeyError) as e:
                        messagebox.showerror(
                            "Invalid Data Format",
                            f"Invalid data in row {row_count + 2}:\n\n{str(e)}"
                        )
                        return False
            
            return True
            
        except Exception as e:
            messagebox.showerror("Validation Error", f"Failed to validate CSV:\n\n{str(e)}")
            return False
    
    def _manage_backups(self):
        """Show backup management dialog to view and delete backup files."""
        try:
            # Get backup files for current database
            backup_files = self._get_backup_files()
            
            if not backup_files:
                messagebox.showinfo(
                    "No Backups Found",
                    "No backup files found for the current database."
                )
                return
            
            # Create backup management dialog
            dialog = tk.Toplevel(self.dialog)
            dialog.title("Backup Management")
            dialog.geometry("600x400")
            dialog.transient(self.dialog)
            dialog.grab_set()
            
            # Center the dialog
            dialog.geometry("+{}+{}".format(
                self.dialog.winfo_rootx() + 100,
                self.dialog.winfo_rooty() + 100
            ))
            
            # Main frame
            main_frame = ttk.Frame(dialog, padding="10")
            main_frame.pack(fill=tk.BOTH, expand=True)
            
            # Title
            title_text = f"Backup files for: {self.current_sample_set}"
            ttk.Label(main_frame, text=title_text, font=("Arial", 12, "bold")).pack(pady=(0, 10))
            
            # Info label
            info_text = (
                "Backup files are created automatically before CSV imports.\n"
                "You can safely delete old backups to save disk space."
            )
            ttk.Label(main_frame, text=info_text, font=("Arial", 9)).pack(pady=(0, 10))
            
            # Listbox frame with scrollbar
            list_frame = ttk.Frame(main_frame)
            list_frame.pack(fill=tk.BOTH, expand=True, pady=(0, 10))
            
            # Listbox for backup files
            backup_listbox = tk.Listbox(list_frame, selectmode=tk.MULTIPLE, font=("Arial", 10))
            backup_listbox.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
            
            # Scrollbar
            scrollbar = ttk.Scrollbar(list_frame, orient="vertical", command=backup_listbox.yview)
            scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
            backup_listbox.config(yscrollcommand=scrollbar.set)
            
            # Populate listbox with backup files (newest first)
            backup_files.sort(key=lambda x: x['timestamp'], reverse=True)
            for backup in backup_files:
                display_text = f"{backup['filename']} ({backup['size']}) - {backup['date']}"
                backup_listbox.insert(tk.END, display_text)
            
            # Button frame
            button_frame = ttk.Frame(main_frame)
            button_frame.pack(fill=tk.X)
            
            def delete_selected_backups():
                selected_indices = backup_listbox.curselection()
                if not selected_indices:
                    messagebox.showinfo("No Selection", "Please select backup files to delete.")
                    return
                
                selected_files = [backup_files[i] for i in selected_indices]
                file_list = "\n".join([f"• {f['filename']}" for f in selected_files])
                
                if messagebox.askyesno(
                    "Confirm Delete",
                    f"Delete {len(selected_files)} backup file(s)?\n\n{file_list}\n\n"
                    "This action cannot be undone."
                ):
                    deleted_count = 0
                    for backup_file in selected_files:
                        try:
                            os.remove(backup_file['full_path'])
                            deleted_count += 1
                            print(f"Deleted backup: {backup_file['filename']}")
                        except Exception as e:
                            print(f"Error deleting {backup_file['filename']}: {e}")
                    
                    if deleted_count > 0:
                        messagebox.showinfo(
                            "Delete Complete",
                            f"Successfully deleted {deleted_count} backup file(s)."
                        )
                        dialog.destroy()
                    else:
                        messagebox.showerror("Delete Failed", "No backup files were deleted.")
            
            def delete_all_backups():
                if messagebox.askyesno(
                    "Confirm Delete All",
                    f"Delete ALL {len(backup_files)} backup files for {self.current_sample_set}?\n\n"
                    "This action cannot be undone."
                ):
                    deleted_count = 0
                    for backup_file in backup_files:
                        try:
                            os.remove(backup_file['full_path'])
                            deleted_count += 1
                        except Exception as e:
                            print(f"Error deleting {backup_file['filename']}: {e}")
                    
                    messagebox.showinfo(
                        "Delete Complete",
                        f"Successfully deleted {deleted_count} backup file(s)."
                    )
                    dialog.destroy()
            
            def restore_backup():
                selected_indices = backup_listbox.curselection()
                if len(selected_indices) != 1:
                    messagebox.showinfo("Selection Error", "Please select exactly one backup file to restore.")
                    return
                
                backup_file = backup_files[selected_indices[0]]
                
                if messagebox.askyesno(
                    "Confirm Restore",
                    f"Restore backup: {backup_file['filename']}?\n\n"
                    "This will replace the current database with the backup.\n"
                    "Current data will be lost unless you create a backup first."
                ):
                    try:
                        # Get current database path
                        current_db_path = self._get_current_database_path()
                        if not current_db_path:
                            messagebox.showerror("Error", "Could not determine current database path.")
                            return
                        
                        # Copy backup over current database
                        shutil.copy2(backup_file['full_path'], current_db_path)
                        
                        # Refresh the display
                        self._refresh_data()
                        
                        messagebox.showinfo(
                            "Restore Complete",
                            f"Successfully restored backup: {backup_file['filename']}\n\n"
                            "The database has been updated."
                        )
                        dialog.destroy()
                        
                    except Exception as e:
                        messagebox.showerror(
                            "Restore Failed",
                            f"Failed to restore backup:\n\n{str(e)}"
                        )
            
            # Buttons
            ttk.Button(button_frame, text="Delete Selected", command=delete_selected_backups).pack(side=tk.LEFT, padx=5)
            ttk.Button(button_frame, text="Delete All", command=delete_all_backups).pack(side=tk.LEFT, padx=5)
            ttk.Button(button_frame, text="Restore Selected", command=restore_backup).pack(side=tk.LEFT, padx=5)
            ttk.Button(button_frame, text="Close", command=dialog.destroy).pack(side=tk.RIGHT, padx=5)
            
        except Exception as e:
            messagebox.showerror("Error", f"Failed to manage backups:\n\n{str(e)}")
    
    def _get_backup_files(self) -> List[Dict]:
        """Get list of backup files for current database."""
        try:
            backup_files = []
            
            if self.data_source.get() == "color_analysis":
                from utils.path_utils import get_color_analysis_dir
                data_dir = get_color_analysis_dir()
                db_filename = f"{self.current_sample_set}.db"
            else:  # color_libraries
                from utils.path_utils import get_color_libraries_dir
                data_dir = get_color_libraries_dir()
                # Try different naming conventions
                if os.path.exists(os.path.join(data_dir, f"{self.current_sample_set}_library.db")):
                    db_filename = f"{self.current_sample_set}_library.db"
                else:
                    db_filename = f"{self.current_sample_set}.db"
            
            if not os.path.exists(data_dir):
                return backup_files
            
            # Find backup files
            backup_pattern = f"{db_filename}.backup_"
            for filename in os.listdir(data_dir):
                if filename.startswith(backup_pattern):
                    full_path = os.path.join(data_dir, filename)
                    
                    # Extract timestamp from filename
                    timestamp_str = filename[len(backup_pattern):]
                    try:
                        timestamp = datetime.strptime(timestamp_str, "%Y%m%d_%H%M%S")
                        date_str = timestamp.strftime("%Y-%m-%d %H:%M:%S")
                    except ValueError:
                        # Fallback to file modification time
                        timestamp = datetime.fromtimestamp(os.path.getmtime(full_path))
                        date_str = timestamp.strftime("%Y-%m-%d %H:%M:%S")
                    
                    # Get file size
                    size_bytes = os.path.getsize(full_path)
                    if size_bytes < 1024:
                        size_str = f"{size_bytes} B"
                    elif size_bytes < 1024 * 1024:
                        size_str = f"{size_bytes / 1024:.1f} KB"
                    else:
                        size_str = f"{size_bytes / (1024 * 1024):.1f} MB"
                    
                    backup_files.append({
                        'filename': filename,
                        'full_path': full_path,
                        'timestamp': timestamp,
                        'date': date_str,
                        'size': size_str
                    })
            
            return backup_files
            
        except Exception as e:
            print(f"Error getting backup files: {e}")
            return []
    
    def _get_current_database_path(self) -> Optional[str]:
        """Get the path to the current database file."""
        try:
            if self.data_source.get() == "color_analysis":
                from utils.path_utils import get_color_analysis_dir
                data_dir = get_color_analysis_dir()
                return os.path.join(data_dir, f"{self.current_sample_set}.db")
            else:  # color_libraries
                from utils.path_utils import get_color_libraries_dir
                data_dir = get_color_libraries_dir()
                # Try different naming conventions
                if os.path.exists(os.path.join(data_dir, f"{self.current_sample_set}_library.db")):
                    return os.path.join(data_dir, f"{self.current_sample_set}_library.db")
                else:
                    return os.path.join(data_dir, f"{self.current_sample_set}.db")
                    
        except Exception as e:
            print(f"Error getting current database path: {e}")
            return None
    
    def _set_average_pixels_column(self, enabled):
        """Reuse the Shape column in AVG views without changing ordinary views."""
        if enabled == self._show_avg_pixels:
            self._update_displayed_columns()
            return
        if enabled:
            self._ordinary_shape_visible = self.column_visibility["shape"]
            self.column_visibility["shape"] = True
        else:
            self.column_visibility["shape"] = self._ordinary_shape_visible
        self._show_avg_pixels = enabled
        self.tree.heading("shape", text="Pixels" if enabled else "Shape")
        self.tree.column("shape", width=85 if enabled else 40)
        self._update_displayed_columns()

    def _update_displayed_columns(self):
        """Update the treeview to show/hide columns based on visibility settings."""
        # Build list of visible columns in order
        visible_cols = []
        for col in self.tree["columns"]:
            if col == "sampled_pixel_count" and (self._show_avg_pixels or self.data_source.get() != "color_analysis"):
                continue  # AVG already displays its total in the Pixels column.
            if self.column_visibility.get(col, True):  # Default to True if not in dict
                visible_cols.append(col)
        
        # Update the treeview's displaycolumns
        self.tree["displaycolumns"] = visible_cols
    
    def _toggle_columns(self):
        """Open dialog to toggle column visibility."""
        dialog = tk.Toplevel(self.dialog)
        dialog.title("Column Visibility")
        dialog.geometry("350x450")
        dialog.transient(self.dialog)
        dialog.grab_set()
        
        # Center the dialog
        dialog.geometry("+{}+{}".format(
            self.dialog.winfo_rootx() + 50,
            self.dialog.winfo_rooty() + 50
        ))
        
        # Main frame
        main_frame = ttk.Frame(dialog, padding="10")
        main_frame.pack(fill=tk.BOTH, expand=True)
        
        # Title
        ttk.Label(main_frame, text="Column Visibility", font=("Arial", 12, "bold")).pack(pady=(0, 10))
        
        # Info text
        ttk.Label(main_frame, text="Select which columns to display:", font=("Arial", 9), foreground="gray").pack(pady=(0, 10))
        
        # Scrollable frame for checkboxes
        canvas = tk.Canvas(main_frame, highlightthickness=0)
        scrollbar = ttk.Scrollbar(main_frame, orient="vertical", command=canvas.yview)
        scrollable_frame = ttk.Frame(canvas)
        
        scrollable_frame.bind(
            "<Configure>",
            lambda e: canvas.configure(scrollregion=canvas.bbox("all"))
        )
        
        canvas.create_window((0, 0), window=scrollable_frame, anchor="nw")
        canvas.configure(yscrollcommand=scrollbar.set)
        
        # Create checkboxes for each column (except image_name which is always visible)
        checkbox_vars = {}
        column_labels = {
            "set_id": "Set ID",
            "measurement_date": "Date/Time",
            "point": "Point",
            "l_value": "L* (Lightness)",
            "a_value": "a* (Red-Green)",
            "b_value": "b* (Yellow-Blue)",
            "rgb_r": "R (Red)",
            "rgb_g": "G (Green)",
            "rgb_b": "B (Blue)",
            "x_pos": "X Position",
            "y_pos": "Y Position",
            "shape": "Pixels" if self._show_avg_pixels else "Shape Type",
            "size": "Sample Size",
            "notes": "Notes",
            "sampled_pixel_count": "Sampled Pixels"
        }
        
        if self._show_avg_pixels or self.data_source.get() != "color_analysis":
            column_labels.pop("sampled_pixel_count")
        for col, label in column_labels.items():
            checkbox_vars[col] = tk.BooleanVar(value=self.column_visibility[col])
            ttk.Checkbutton(
                scrollable_frame,
                text=label,
                variable=checkbox_vars[col]
            ).pack(anchor=tk.W, padx=10, pady=3)
        
        # Pack scrollable area
        canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
        
        # Button frame
        button_frame = ttk.Frame(main_frame)
        button_frame.pack(fill=tk.X, pady=(10, 0))
        
        def apply_visibility():
            # Update visibility settings
            for col, var in checkbox_vars.items():
                self.column_visibility[col] = var.get()
            if "sampled_pixel_count" in checkbox_vars:
                self._save_sampled_pixels_pref(self.column_visibility["sampled_pixel_count"])
            
            # Update displayed columns in treeview
            self._update_displayed_columns()
            
            dialog.destroy()
        
        def reset_defaults():
            # Reset to default visibility
            for col in checkbox_vars.keys():
                if col in ["l_value", "a_value", "b_value", "rgb_r", "rgb_g", "rgb_b", "image_name", "sampled_pixel_count"] or (col == "shape" and self._show_avg_pixels):
                    checkbox_vars[col].set(True)
                else:
                    checkbox_vars[col].set(False)
        
        ttk.Button(button_frame, text="Apply", command=apply_visibility).pack(side=tk.RIGHT, padx=(5, 0))
        ttk.Button(button_frame, text="Reset to Defaults", command=reset_defaults).pack(side=tk.RIGHT, padx=5)
        ttk.Button(button_frame, text="Cancel", command=dialog.destroy).pack(side=tk.RIGHT, padx=5)
    
    def _resample_measurements(self):
        """Resample the current sample set's coordinates on a target image.
        
        Reads sample points for a specific measurement set (by set_id/image),
        converts their stored positions into sampling coordinates, and re-runs
        color analysis at those exact positions on a user-chosen image.
        """
        if not self.current_sample_set:
            messagebox.showinfo("No Database Selected", "Please select a sample set database first.")
            return
        
        if self.data_source.get() != "color_analysis":
            messagebox.showinfo("Not Supported", "Resample is only available for Color Analysis databases.")
            return
        
        try:
            from utils.color_analysis_db import ColorAnalysisDB, measurements_to_canvas_coordinates
            import sqlite3
            
            # Load all measurements and group by set_id
            db = ColorAnalysisDB(self.current_sample_set)
            all_measurements = db.get_all_measurements()
            
            if not all_measurements:
                messagebox.showinfo("No Data", "No measurements found in the selected database.")
                return
            
            # Group measurements by set_id, collecting image_name for display
            sets_by_id = {}  # set_id -> {'image_name': str, 'measurements': list}
            for m in all_measurements:
                sid = m.get('set_id')
                if sid not in sets_by_id:
                    sets_by_id[sid] = {
                        'image_name': m.get('image_name', f'Set {sid}'),
                        'measurements': []
                    }
                sets_by_id[sid]['measurements'].append(m)
            
            # Build list of choices: "image_name (N points)" for each set_id
            set_choices = []  # list of (set_id, display_label, measurements)
            for sid, info in sorted(sets_by_id.items()):
                coords = measurements_to_canvas_coordinates(info['measurements'])
                if coords:  # only include sets that have resample-able points
                    label = f"{info['image_name']}  ({len(coords)} points, set {sid})"
                    set_choices.append((sid, label, coords))
            
            if not set_choices:
                messagebox.showinfo("No Sample Points",
                    "No individual sample points found to resample.\n"
                    "(Averaged measurements cannot be resampled.)")
                return
            
            # If only one set, skip the picker
            if len(set_choices) == 1:
                self._show_resample_dialog(set_choices[0][2], set_choices[0][1])
                return
            
            # Multiple sets: show a picker dialog first
            self._show_set_picker_dialog(set_choices)
            
        except Exception as e:
            messagebox.showerror("Error", f"Failed to prepare resample:\n\n{str(e)}")
    
    def _show_set_picker_dialog(self, set_choices: list):
        """Show a dialog to pick which measurement set (image) to resample from.
        
        Args:
            set_choices: List of (set_id, display_label, canvas_coords) tuples
        """
        dialog = tk.Toplevel(self.dialog)
        dialog.title("Select Measurement Set")
        
        import sys
        if sys.platform != 'darwin':
            dialog.transient(self.dialog)
            dialog.grab_set()
        
        dialog.update_idletasks()
        dialog_width = 450
        dialog_height = 300
        parent_x = self.dialog.winfo_x()
        parent_y = self.dialog.winfo_y()
        parent_w = self.dialog.winfo_width()
        parent_h = self.dialog.winfo_height()
        x = parent_x + (parent_w - dialog_width) // 2
        y = parent_y + (parent_h - dialog_height) // 2
        dialog.geometry(f"{dialog_width}x{dialog_height}+{x}+{y}")
        dialog.resizable(False, False)
        
        main_frame = ttk.Frame(dialog, padding=15)
        main_frame.pack(fill=tk.BOTH, expand=True)
        
        ttk.Label(main_frame, text="Select which measurement set to resample from:",
                  font=("Arial", 11)).pack(anchor=tk.W, pady=(0, 10))
        
        # Listbox with scrollbar
        list_frame = ttk.Frame(main_frame)
        list_frame.pack(fill=tk.BOTH, expand=True)
        
        listbox = tk.Listbox(list_frame, font=("Arial", 11), selectmode=tk.SINGLE)
        scrollbar = ttk.Scrollbar(list_frame, orient=tk.VERTICAL, command=listbox.yview)
        listbox.configure(yscrollcommand=scrollbar.set)
        listbox.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
        
        for _, label, _ in set_choices:
            listbox.insert(tk.END, label)
        listbox.selection_set(0)
        
        btn_frame = ttk.Frame(main_frame)
        btn_frame.pack(fill=tk.X, pady=(10, 0))
        
        def on_select():
            sel = listbox.curselection()
            if not sel:
                messagebox.showwarning("No Selection", "Please select a measurement set.", parent=dialog)
                return
            _, label, coords = set_choices[sel[0]]
            dialog.destroy()
            self._show_resample_dialog(coords, label)
        
        ttk.Button(btn_frame, text="Next", command=on_select).pack(side=tk.RIGHT, padx=(5, 0))
        ttk.Button(btn_frame, text="Cancel", command=dialog.destroy).pack(side=tk.RIGHT)
        
        listbox.bind('<Double-1>', lambda e: on_select())
    
    def _show_resample_dialog(self, canvas_coords: list, source_label: str = ""):
        """Show dialog to configure and execute resampling.
        
        Args:
            canvas_coords: List of canvas-marker-format dicts
            source_label: Display label for the source measurement set
        """
        from PIL import Image, ImageTk, ImageDraw, ImageFont
        
        dialog = tk.Toplevel(self.dialog)
        dialog.title("Resample from Results")
        
        # Don't use transient on macOS to allow free movement
        import sys
        if sys.platform != 'darwin':
            dialog.transient(self.dialog)
            dialog.grab_set()
        
        # Center relative to database viewer
        dialog.update_idletasks()
        dialog_width = 900
        dialog_height = 700
        parent_x = self.dialog.winfo_x()
        parent_y = self.dialog.winfo_y()
        parent_w = self.dialog.winfo_width()
        parent_h = self.dialog.winfo_height()
        x = parent_x + (parent_w - dialog_width) // 2
        y = parent_y + (parent_h - dialog_height) // 2
        dialog.geometry(f"{dialog_width}x{dialog_height}+{x}+{y}")
        dialog.resizable(True, True)
        
        main_frame = ttk.Frame(dialog, padding=15)
        main_frame.pack(fill=tk.BOTH, expand=True)
        
        # Title
        ttk.Label(main_frame, text="Resample from Results",
                  font=("Arial", 13, "bold")).pack(anchor=tk.W, pady=(0, 5))
        
        # Source info
        source_text = source_label or self.current_sample_set
        ttk.Label(main_frame,
                  text=f"Source: {source_text}\n"
                       f"Sample points to resample: {len(canvas_coords)}",
                  font=("Arial", 10)).pack(anchor=tk.W, pady=(0, 10))
        
        # Target image selection
        image_frame = ttk.LabelFrame(main_frame, text="Target Image", padding=8)
        image_frame.pack(fill=tk.X, pady=(0, 5))
        
        image_choice = tk.StringVar(value="choose")
        image_path_var = tk.StringVar()
        
        # Check if app has a current image loaded
        current_image_path = None
        if self.app and hasattr(self.app, 'current_file') and self.app.current_file:
            current_image_path = self.app.current_file
            image_choice.set("current")
        
        current_rb = ttk.Radiobutton(image_frame, text="Use current image",
                                      variable=image_choice, value="current")
        current_rb.pack(anchor=tk.W)
        if current_image_path:
            ttk.Label(image_frame, text=f"  ({os.path.basename(current_image_path)})",
                      font=("Arial", 9), foreground="gray").pack(anchor=tk.W)
        else:
            current_rb.configure(state="disabled")
            ttk.Label(image_frame, text="  (no image loaded)",
                      font=("Arial", 9), foreground="gray").pack(anchor=tk.W)
        
        choose_frame = ttk.Frame(image_frame)
        choose_frame.pack(fill=tk.X, pady=(5, 0))
        ttk.Radiobutton(choose_frame, text="Choose image file:",
                        variable=image_choice, value="choose").pack(side=tk.LEFT)
        
        path_entry = ttk.Entry(choose_frame, textvariable=image_path_var, width=30)
        path_entry.pack(side=tk.LEFT, padx=(5, 5), fill=tk.X, expand=True)
        
        # Image preview area
        preview_frame = ttk.LabelFrame(main_frame, text="Image Preview", padding=4)
        preview_frame.pack(fill=tk.BOTH, expand=True, pady=(5, 5))
        
        preview_label = ttk.Label(preview_frame, text="No image selected",
                                   anchor=tk.CENTER)
        preview_label.pack(fill=tk.BOTH, expand=True)
        
        # Keep reference to prevent garbage collection
        dialog._preview_photo = None
        
        def update_preview(image_path):
            """Update the image preview with sample marker overlays."""
            try:
                if not image_path or not os.path.exists(image_path):
                    preview_label.configure(image='', text="No image selected")
                    dialog._preview_photo = None
                    return
                
                img = Image.open(image_path).convert('RGB')
                orig_w, orig_h = img.size
                
                # Calculate scale to fit preview area
                max_w, max_h = 860, 380
                scale = min(max_w / orig_w, max_h / orig_h, 1.0)
                thumb_w = int(orig_w * scale)
                thumb_h = int(orig_h * scale)
                img = img.resize((thumb_w, thumb_h), Image.LANCZOS)
                
                # Draw markers on the thumbnail with enforced minimum sizes
                draw = ImageDraw.Draw(img)
                marker_color = '#CC0000'  # Red for high visibility
                line_w = 2  # Fixed line width for clarity
                min_marker_size = 14  # Minimum marker radius/half-size in preview pixels
                cross_size = 10  # Fixed crosshair arm length in preview pixels
                
                # Load font once
                try:
                    font = ImageFont.truetype('/System/Library/Fonts/Helvetica.ttc', 13)
                except Exception:
                    font = ImageFont.load_default()
                
                for marker in canvas_coords:
                    mx, my = marker['image_pos']
                    sample_type = marker.get('sample_type', 'circle')
                    sw = marker.get('sample_width', 20)
                    sh = marker.get('sample_height', 20)
                    anchor = marker.get('anchor', 'center')
                    idx = marker.get('index', '')
                    
                    if sample_type == 'circle':
                        sh = sw
                    
                    # Convert mathematical coords (y=0 bottom) to PIL (y=0 top), then scale
                    px = mx * scale
                    py = (orig_h - my) * scale
                    
                    # Scale sample size but enforce minimum visible size
                    psw = max(sw * scale, min_marker_size * 2)
                    psh = max(sh * scale, min_marker_size * 2)
                    
                    # Calculate bounds based on anchor
                    if anchor == 'center':
                        x1, y1 = px - psw / 2, py - psh / 2
                        x2, y2 = px + psw / 2, py + psh / 2
                    elif anchor == 'top_left':
                        x1, y1 = px, py
                        x2, y2 = px + psw, py + psh
                    elif anchor == 'top_right':
                        x1, y1 = px - psw, py
                        x2, y2 = px, py + psh
                    elif anchor == 'bottom_left':
                        x1, y1 = px, py - psh
                        x2, y2 = px + psw, py
                    else:  # bottom_right
                        x1, y1 = px - psw, py - psh
                        x2, y2 = px, py
                    
                    # Draw shape outline
                    if sample_type == 'circle':
                        r = psw / 2
                        draw.ellipse([px - r, py - r, px + r, py + r],
                                     outline=marker_color, width=line_w)
                    else:
                        draw.rectangle([x1, y1, x2, y2],
                                       outline=marker_color, width=line_w)
                    
                    # Draw crosshair at center
                    draw.line([px - cross_size, py, px + cross_size, py],
                              fill=marker_color, width=line_w)
                    draw.line([px, py - cross_size, px, py + cross_size],
                              fill=marker_color, width=line_w)
                    
                    # Draw sample number
                    draw.text((px + cross_size + 3, py - cross_size - 3), str(idx),
                              fill=marker_color, font=font, anchor='lb')
                
                photo = ImageTk.PhotoImage(img)
                dialog._preview_photo = photo
                preview_label.configure(image=photo, text="")
            except Exception as e:
                preview_label.configure(image='', text=f"Cannot preview: {e}")
                dialog._preview_photo = None
        
        def browse_image():
            filepath = filedialog.askopenfilename(
                title="Select Image for Resampling",
                filetypes=[
                    ('Image files', '*.png *.jpg *.jpeg *.tif *.tiff *.bmp'),
                    ('All files', '*.*')
                ]
            )
            if filepath:
                image_path_var.set(filepath)
                image_choice.set("choose")
                update_preview(filepath)
        
        ttk.Button(choose_frame, text="Browse...", command=browse_image).pack(side=tk.LEFT)
        
        # Show initial preview if current image is available
        if current_image_path:
            update_preview(current_image_path)
        
        # Update preview when radio selection changes
        def on_image_choice_changed(*args):
            if image_choice.get() == "current" and current_image_path:
                update_preview(current_image_path)
            elif image_choice.get() == "choose" and image_path_var.get().strip():
                update_preview(image_path_var.get().strip())
        
        image_choice.trace_add('write', on_image_choice_changed)
        
        # Target database name
        db_frame = ttk.LabelFrame(main_frame, text="Save Results To", padding=8)
        db_frame.pack(fill=tk.X, pady=(0, 5))
        
        db_name_var = tk.StringVar(value=self.current_sample_set)
        ttk.Label(db_frame, text="Database name:").pack(side=tk.LEFT)
        ttk.Entry(db_frame, textvariable=db_name_var, width=30).pack(side=tk.LEFT, padx=(5, 0), fill=tk.X, expand=True)
        
        # Note about alignment
        ttk.Label(main_frame,
                  text="Note: Coordinates assume the same image framing and resolution\n"
                       "as the original. Use alignment tools if images differ.",
                  font=("Arial", 9), foreground="gray").pack(anchor=tk.W, pady=(0, 3))
        
        # Buttons
        btn_frame = ttk.Frame(main_frame)
        btn_frame.pack(fill=tk.X, pady=(3, 0))
        
        def do_resample():
            # Determine target image path
            if image_choice.get() == "current" and current_image_path:
                target_path = current_image_path
            elif image_choice.get() == "choose" and image_path_var.get().strip():
                target_path = image_path_var.get().strip()
            else:
                messagebox.showwarning("No Image", "Please select a target image.", parent=dialog)
                return
            
            if not os.path.exists(target_path):
                messagebox.showerror("File Not Found", f"Image not found:\n{target_path}", parent=dialog)
                return
            
            target_db = db_name_var.get().strip()
            if not target_db:
                messagebox.showwarning("No Database Name", "Please enter a database name.", parent=dialog)
                return
            
            # Execute resampling
            try:
                from utils.color_analyzer import ColorAnalyzer
                analyzer = ColorAnalyzer()
                
                results = analyzer.resample_from_measurements(
                    image_path=target_path,
                    canvas_coordinates=canvas_coords,
                    target_sample_set=target_db,
                    source_sample_set=self.current_sample_set
                )
                
                if results:
                    dialog.destroy()
                    messagebox.showinfo(
                        "Resample Complete",
                        f"Successfully resampled {len(results)} points\n"
                        f"from: {os.path.basename(target_path)}\n"
                        f"saved to: {target_db}.db"
                    )
                    # Refresh if we saved to the current sample set
                    if target_db == self.current_sample_set:
                        self._refresh_data()
                else:
                    messagebox.showerror(
                        "Resample Failed",
                        "No measurements could be obtained. Check that the image\n"
                        "is compatible with the stored sample positions.",
                        parent=dialog
                    )
            except Exception as e:
                messagebox.showerror("Resample Error", f"Failed to resample:\n\n{str(e)}", parent=dialog)
        
        ttk.Button(btn_frame, text="Resample", command=do_resample).pack(side=tk.RIGHT, padx=(5, 0))
        ttk.Button(btn_frame, text="Cancel", command=dialog.destroy).pack(side=tk.RIGHT)
