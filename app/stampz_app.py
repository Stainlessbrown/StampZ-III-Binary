"""
Core StampZ Application Class

Main application window that coordinates all managers and UI components.
"""

import os
import tkinter as tk
from tkinter import ttk, messagebox
import logging

from gui.canvas import CropCanvas, ShapeType, ToolMode
from gui.controls_reorganized import ReorganizedControlPanel as ControlPanel
from utils.recent_files import RecentFilesManager
from utils.image_straightener import StraighteningTool
from utils.path_utils import ensure_data_directories

from .menu_manager import MenuManager
from .file_manager import FileManager
from .analysis_manager import AnalysisManager
from .settings_manager import SettingsManager
from utils.image_alignment import ImageAlignmentManager

logger = logging.getLogger(__name__)


class StampZApp:
    """Main application window for StampZ."""
    
    def __init__(self, root: tk.Tk):
        # Ensure data directories exist first
        ensure_data_directories()
        
        self.root = root
        self.root.title("StampZ-III")
        self._set_application_name()
        
        try:
            self.root.tk.call('wm', 'class', self.root, 'StampZ-III')
        except:
            pass
            
        # Initialize managers
        self.menu_manager = MenuManager(self)
        self.file_manager = FileManager(self)
        self.analysis_manager = AnalysisManager(self)
        self.settings_manager = SettingsManager(self)
        self.alignment_manager = ImageAlignmentManager()
        
        # Use the environment variable for recent files directory
        stampz_data_dir = os.getenv('STAMPZ_DATA_DIR')
        if stampz_data_dir:
            recent_dir = os.path.join(stampz_data_dir, 'recent')
            self.recent_files = RecentFilesManager(recent_dir=recent_dir)
        else:
            self.recent_files = RecentFilesManager()
            
        # Initialize window and UI
        self._setup_window()
        self.menu_manager.create_menu()
        self._create_widgets()
        self._bind_shortcuts()
        
        # Initialize state
        self.current_file = None
        self.current_image_metadata = None
        
        # Setup UI connections
        self._setup_ui_connections()
        self._apply_default_settings()
        
        # Load scanner calibration profile if active
        self._load_startup_calibration()
        
        # Check optional dependencies at startup
        self.settings_manager.check_dependencies()

    def _load_startup_calibration(self):
        """Load the active scanner calibration profile on startup."""
        try:
            from utils.user_preferences import get_preferences_manager
            prefs = get_preferences_manager()
            cal_prefs = prefs.preferences.calibration_prefs
            
            if cal_prefs.calibration_enabled and cal_prefs.active_profile_path:
                if os.path.exists(cal_prefs.active_profile_path):
                    from utils.scanner_calibration import ScannerCalibration, set_active_calibration
                    cal = ScannerCalibration()
                    if cal.load_profile(cal_prefs.active_profile_path):
                        set_active_calibration(cal)
                        logger.info(f"Loaded scanner calibration: {cal.profile_name}")
                    else:
                        logger.warning("Failed to load saved calibration profile")
                else:
                    logger.warning(f"Calibration profile not found: {cal_prefs.active_profile_path}")
        except Exception as e:
            logger.warning(f"Could not load startup calibration: {e}")

    def _set_application_name(self):
        """Set the application name for the system."""
        try:
            self.root.tk.call('tk', 'appname', 'StampZ-III')
        except:
            pass

    def _setup_window(self):
        """Configure the main window size and position."""
        # Get screen dimensions
        screen_width = self.root.winfo_screenwidth()
        screen_height = self.root.winfo_screenheight()
        
        # Account for dock/taskbar - be very conservative for smaller monitors
        # Base sizing on 13" MacBooks (1440x900) and smaller screens first
        if screen_height <= 768:  # 13" laptops and smaller (1366x768)
            window_height = int(screen_height * 0.55)  # Very aggressive - max 422px on 768px screen
        elif screen_height <= 900:  # 13" MacBooks (1440x900)
            window_height = int(screen_height * 0.58)  # Aggressive - max 522px on 900px screen
        elif screen_height <= 1080:  # 21.5" iMacs and similar (1920x1080)
            window_height = int(screen_height * 0.62)  # Conservative - max 670px on 1080px screen
        else:  # Larger monitors
            window_height = int(screen_height * 0.68)  # More room for large displays
        
        # For width, we can be more generous since horizontal space is less constrained
        window_width = int(screen_width * 0.85)
        
        # Position window from top with margin for menu bar
        x_position = (screen_width - window_width) // 2
        y_position = 50  # Fixed position from top
        
        self.root.geometry(f"{window_width}x{window_height}+{x_position}+{y_position}")
        
        # Set minimum size to ensure all UI elements can be visible, but adapt for small monitors
        min_height = min(780, int(screen_height * 0.7))  # Never exceed 70% of screen height
        min_width = min(900, int(screen_width * 0.8))
        self.root.minsize(min_width, min_height)
        self.root.protocol("WM_DELETE_WINDOW", self.file_manager.quit_app)
        self.root.resizable(True, True)
        
        self.main_container = ttk.Frame(self.root)
        self.main_container.pack(fill=tk.BOTH, expand=True)

    def _create_widgets(self):
        """Create the main UI widgets."""
        self.canvas = CropCanvas(self.main_container, bg='white', width=800, height=600)
        self.canvas.set_dimensions_callback(self._update_crop_dimensions)
        self.straightening_tool = StraighteningTool()
        self.canvas.main_app = self
        
        self.control_panel = ControlPanel(
            self.main_container,
            on_reset=self.reset_view,
            on_open=self.file_manager.open_image,
            on_save=self.file_manager.save_image,
            on_clear=self.file_manager.clear_image,
            on_quit=self.file_manager.quit_app,
            on_vertex_count_change=self._handle_vertex_count_change,
            on_fit_to_window=self.fit_to_window,
            on_transparency_change=self._handle_transparency_change,
            on_shape_type_change=self._handle_shape_type_change,
            on_tool_mode_change=self._handle_tool_mode_change,
        )
        
        self.control_panel.main_app = self
        self.control_panel.canvas = self.canvas
        
        self.canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=5, pady=5)
        self.control_panel.pack(side=tk.RIGHT, fill=tk.Y, padx=5, pady=5)

    def _setup_ui_connections(self):
        """Setup connections between UI components."""
        self.control_panel.on_ruler_toggle = self._handle_ruler_toggle
        self.control_panel.on_grid_toggle = self._handle_grid_toggle
        self.control_panel.tool_mode.set("view")
        self._handle_tool_mode_change("view")
        self._handle_shape_type_change(ShapeType.POLYGON)
        self.control_panel.on_line_color_change = self._handle_line_color_change
        
        # Initialize canvas with the control panel's default line color
        initial_color = self.control_panel.line_color.get()
        self._handle_line_color_change(initial_color)
        
        self.canvas.set_coordinate_callback(self.control_panel.update_mouse_coordinates)

    def _bind_shortcuts(self):
        """Bind keyboard shortcuts."""
        self.root.bind('<Control-o>', lambda e: self.file_manager.open_image())
        self.root.bind('<Control-s>', lambda e: self.file_manager.save_image())
        self.root.bind('<Control-q>', lambda e: self.file_manager.quit_app())
        self.root.bind('<Control-w>', lambda e: self.file_manager.clear_image())
        self.root.bind('<Control-r>', lambda e: self.reset_view())
        self.root.bind('<Escape>', lambda e: self.reset_view())
        self.root.bind('<F11>', lambda e: self.fit_to_window())
        self.root.bind('<Control-p>', lambda e: self.measure_perforations())
        self.root.bind('<plus>', lambda e: self._adjust_vertex_count(1))
        self.root.bind('<minus>', lambda e: self._adjust_vertex_count(-1))

    # Delegated methods to managers
    def open_image(self, filename=None):
        """Delegate to file manager."""
        return self.file_manager.open_image(filename)
        
    def save_image(self):
        """Delegate to file manager."""
        return self.file_manager.save_image()
        
    def clear_image(self):
        """Delegate to file manager."""
        return self.file_manager.clear_image()
        
    def quit_app(self):
        """Delegate to file manager."""
        return self.file_manager.quit_app()
        
    def export_color_data(self):
        """Delegate to analysis manager."""
        return self.analysis_manager.export_color_data()
        
    def open_color_library(self):
        """Delegate to analysis manager."""
        return self.analysis_manager.open_color_library()
        
    def compare_sample_to_library(self):
        """Delegate to analysis manager."""
        return self.analysis_manager.compare_sample_to_library()
        
    def close_all_color_library_windows(self):
        """Delegate to analysis manager."""
        return self.analysis_manager.close_all_color_library_windows()
        
    def create_standard_libraries(self):
        """Delegate to analysis manager."""
        return self.analysis_manager.create_standard_libraries()
        
    def export_with_library_matches(self):
        """Delegate to analysis manager."""
        return self.analysis_manager.export_with_library_matches()
        
    def open_3d_analysis(self):
        """Delegate to analysis manager."""
        return self.analysis_manager.open_3d_analysis()

    def open_ternary_plot(self):
        """Open the ternary plot window."""
        return self.analysis_manager.open_ternary_plot()
        
    def create_realtime_sheet_from_ods(self):
        """Create a new realtime datasheet from an external ODS/XLSX file."""
        return self.analysis_manager.create_realtime_sheet_from_ods()
        
    def show_about(self):
        """Delegate to settings manager."""
        return self.settings_manager.show_about()
        
    def open_preferences(self):
        """Delegate to settings manager."""
        return self.settings_manager.open_preferences()
    
    def open_scanner_calibration(self):
        """Delegate to settings manager."""
        return self.settings_manager.open_scanner_calibration()
        
    def open_black_ink_extractor(self):
        """Delegate to analysis manager."""
        return self.analysis_manager.open_black_ink_extractor()

    def open_color_key(self):
        """Open the Colour Key dialog."""
        try:
            from gui.color_key_dialog import open_color_key
            open_color_key(self.root, app=self)
        except Exception as e:
            from tkinter import messagebox
            messagebox.showerror("Error", f"Failed to open Colour Key:\n\n{str(e)}")

    def open_layer_separator(self):
        """Open the stamp layer separator dialog."""
        try:
            if not hasattr(self, 'canvas') or self.canvas.original_image is None:
                from tkinter import messagebox
                messagebox.showwarning("No Image", "Please open a stamp image first.")
                return
            from gui.layer_separator_dialog import open_layer_separator
            open_layer_separator(self.root, self.canvas.original_image,
                                image_filename=getattr(self, 'current_file', None),
                                app=self)
        except Exception as e:
            from tkinter import messagebox
            messagebox.showerror("Error", f"Failed to open Layer Separator:\n\n{str(e)}")
        
    def open_precision_measurements(self):
        """Delegate to analysis manager."""
        return self.analysis_manager.open_precision_measurements()
        
    # Measurement Methods
    def measure_perforations(self):
        """Launch perforation measurement dialog."""
        if hasattr(self.analysis_manager, 'measurement_manager') and self.analysis_manager.measurement_manager:
            return self.analysis_manager.measurement_manager.measure_perforations()
        else:
            # Fallback - direct method call
            try:
                from gui.perforation_ui import PerforationMeasurementDialog
                import numpy as np
                import cv2
                
                # Get image data
                image_array = None
                image_filename = ""
                
                if hasattr(self, 'canvas') and self.canvas.original_image:
                    from PIL import Image
                    pil_image = self.canvas.original_image
                    image_array = np.array(pil_image)
                    if len(image_array.shape) == 3:
                        image_array = cv2.cvtColor(image_array, cv2.COLOR_RGB2BGR)
                    
                    if hasattr(self, 'current_file') and self.current_file:
                        image_filename = self.current_file
                
                dialog = PerforationMeasurementDialog(
                    parent=self.root,
                    image_array=image_array,
                    image_filename=image_filename
                )
                
            except ImportError as e:
                from tkinter import messagebox
                messagebox.showerror(
                    "Feature Not Available",
                    f"Perforation measurement requires additional dependencies.\n"
                    f"Please install: pip install opencv-python\n\n"
                    f"Error: {str(e)}"
                )
            except Exception as e:
                from tkinter import messagebox
                messagebox.showerror(
                    "Error",
                    f"Failed to launch perforation measurement:\n{str(e)}"
                )
        
    def export_individual_to_unified_logger(self):
        """Export individual color measurements to unified data logger."""
        return self._export_to_unified_logger(export_type="individual")
        
    def export_averaged_to_unified_logger(self):
        """Export averaged color measurement to unified data logger."""
        return self._export_to_unified_logger(export_type="averaged")
        
    def export_both_to_unified_logger(self):
        """Export both individual and averaged measurements to unified data logger."""
        return self._export_to_unified_logger(export_type="both")
        
    def open_database_viewer(self):
        """Open the database viewer window."""
        try:
            from gui.database_viewer import DatabaseViewer
            DatabaseViewer(parent=self.root, app=self)
        except Exception as e:
            from tkinter import messagebox
            messagebox.showerror("Error", f"Failed to open database viewer:\\n\\n{str(e)}")
            
    def view_spreadsheet(self):
        """Delegate to analysis manager for spreadsheet viewing."""
        return self.analysis_manager.view_spreadsheet()
        
    def _view_spreadsheet(self):
        """Legacy method name for compatibility with control panel."""
        return self.analysis_manager.view_spreadsheet()
        
    def _analyze_colors(self):
        """Legacy method name for compatibility with control panel."""
        return self.analysis_manager.analyze_colors()
        
    def _load_sample_set(self):
        """Load coordinate template from database."""
        from utils.coordinate_db import CoordinateDB
        from tkinter import Toplevel, Listbox, Button, Frame, Label, Scrollbar, messagebox
        
        if not self.canvas:
            messagebox.showerror("Error", "Cannot access canvas for loading coordinates")
            return
        
        db = CoordinateDB()
        all_available = db.get_all_set_names()

        # Filter by active workspace if one is set
        try:
            from utils.user_preferences import get_preferences_manager
            prefs_mgr = get_preferences_manager()
            active_ws = prefs_mgr.get_active_workspace()
            if active_ws:
                ws_templates = prefs_mgr.get_active_templates()
                # Keep only templates that exist in both lists
                all_sets = [t for t in all_available if t in ws_templates] or all_available
                print(f"Workspace '{active_ws}': showing {len(all_sets)}/{len(all_available)} templates")
            else:
                all_sets = all_available
        except Exception:
            all_sets = all_available

        if not all_sets:
            messagebox.showinfo("No Sets", "No coordinate sets found in database")
            return
        
        # Bypass selection dialog when only one template is available
        if len(all_sets) == 1:
            selected_set = all_sets[0]
        else:
            dialog = Toplevel(self.root)
            dialog.title("Load Template")
            dialog.transient(self.root)
            # Note: Not using grab_set on macOS to prevent dialog disappearing issues
            import sys
            if sys.platform != 'darwin':
                dialog.grab_set()

            # Center dialog relative to parent window (multi-monitor aware)
            dialog.update_idletasks()
            dialog_width = 400
            dialog_height = 300
            parent_x = self.root.winfo_x()
            parent_y = self.root.winfo_y()
            parent_width = self.root.winfo_width()
            parent_height = self.root.winfo_height()
            x = parent_x + (parent_width - dialog_width) // 2
            y = parent_y + (parent_height - dialog_height) // 2
        
            dialog.geometry(f"{dialog_width}x{dialog_height}+{x}+{y}")
            dialog.resizable(False, False)
            dialog.focus_force()
        
            Label(dialog, text="Select a coordinate set to load:", font=("Arial", 12)).pack(pady=10)
        
            listbox_frame = Frame(dialog)
            listbox_frame.pack(fill="both", expand=True, padx=20)
        
            listbox = Listbox(listbox_frame, font=("Arial", 14))
            listbox.pack(side="left", fill="both", expand=True)
        
            scrollbar = Scrollbar(listbox_frame)
            scrollbar.pack(side="right", fill="y")
            listbox.config(yscrollcommand=scrollbar.set)
            scrollbar.config(command=listbox.yview)
        
            for set_name in all_sets:
                listbox.insert("end", set_name)
        
            # Check for default template preference and auto-select it
            from utils.user_preferences import get_preferences_manager
            prefs_manager = get_preferences_manager()
            default_template = prefs_manager.get_default_template()
        
            selected_set = None
        
            def on_load(event=None):
                nonlocal selected_set
                selection = listbox.curselection()
                if not selection:
                    messagebox.showwarning("No Selection", "Please select a coordinate set to load")
                    return
            
                selected_set = all_sets[selection[0]]
                dialog.quit()
                dialog.destroy()
        
            def on_cancel(event=None):
                dialog.quit()
                dialog.destroy()
        
            button_frame = Frame(dialog)
            button_frame.pack(pady=10)
        
            load_button = Button(button_frame, text="Load", command=on_load, width=10)
            load_button.pack(side="left", padx=5)
            cancel_button = Button(button_frame, text="Cancel", command=on_cancel, width=10)
            cancel_button.pack(side="left", padx=5)
        
            dialog.bind('<Return>', on_load)
            dialog.bind('<Escape>', on_cancel)
        
            listbox.bind("<Double-Button-1>", on_load)
        
            listbox.focus_set()
            if listbox.size() > 0:
                # Try to select the default template if it exists
                if default_template and default_template in all_sets:
                    try:
                        default_index = all_sets.index(default_template)
                        listbox.selection_set(default_index)
                        listbox.see(default_index)  # Scroll to show the selected item
                    except (ValueError, IndexError):
                        # If default not found, fall back to first item
                        listbox.selection_set(0)
                else:
                    # No default or not found, select first item
                    listbox.selection_set(0)
        
            dialog.mainloop()
        
        if not selected_set:
            return
        
        coordinates = db.load_coordinate_set(selected_set)
        
        if not coordinates:
            messagebox.showerror("Error", f"Failed to load coordinate set '{selected_set}'")
            return
        
        # Clear visual markers and cached live measurements.
        self.canvas.clear_coordinate_markers()

        # Load the coordinates as visual markers
        from utils.coordinate_db import SampleAreaType
        print(f"DEBUG: Loading {len(coordinates)} coordinates")
        print(f"DEBUG: Current image scale: {self.canvas.core.image_scale}")
        print(f"DEBUG: Current image offset: {self.canvas.core.image_offset}")
        print(f"DEBUG: Image dimensions: {self.canvas.original_image.width}x{self.canvas.original_image.height}")
        
        for i, coord in enumerate(coordinates):
            canvas_x, canvas_y = self.canvas._image_to_screen_coords(coord.x, coord.y)
            print(f"DEBUG: Coord {i+1}: image({coord.x:.1f}, {coord.y:.1f}) -> screen({canvas_x}, {canvas_y})")
            
            sample_type = 'circle' if coord.sample_type == SampleAreaType.CIRCLE else 'rectangle'
            
            marker = {
                'index': i + 1,  # 1-based sample numbering
                'image_pos': (coord.x, coord.y),
                'canvas_pos': (canvas_x, canvas_y),
                'sample_type': sample_type,
                'sample_width': coord.sample_size[0],
                'sample_height': coord.sample_size[1],
                'anchor': coord.anchor_position,
                'is_preview': False
            }
            
            tag = f"coord_marker_{len(self.canvas._coord_markers)}"
            marker['tag'] = tag
            
            # Register every loaded marker with the live sampling model.
            self.canvas._coord_markers.append(marker)
            try:
                self.canvas.live_model.upsert_sample(marker['index'], marker)
            except Exception as e:
                logger.exception("Live sampling failed for template marker %s", marker['index'])

            self.canvas._draw_coordinate_marker(marker)

        self.control_panel.sample_set_name.set(selected_set)
        self.control_panel.update_sample_controls_from_coordinates(coordinates)
        
    def _update_sample_set(self):
        """Update existing template with current changes (positions and settings)."""
        print("DEBUG: _update_sample_set() called in stampz_app.py")
        try:
            # Get the current template name
            sample_set_name = self.control_panel.sample_set_name.get().strip()
            if not sample_set_name:
                from tkinter import messagebox
                messagebox.showwarning(
                    "No Template",
                    "No template is currently loaded. Use Save to create a new template."
                )
                return
            
            # Check if we have sample markers to update
            if not hasattr(self.canvas, '_coord_markers') or not self.canvas._coord_markers:
                from tkinter import messagebox
                messagebox.showwarning(
                    "No Samples",
                    "No sample points found. Please place some sample markers first."
                )
                return

            if not self.canvas.original_image:
                from tkinter import messagebox
                messagebox.showwarning(
                    "No Image",
                    "Please open an image before updating samples."
                )
                return

            # Create coordinate points from current markers
            from utils.coordinate_db import CoordinateDB, CoordinatePoint, SampleAreaType
            coordinates = []
            for marker in self.canvas._coord_markers:
                if marker.get('is_preview', False):
                    continue

                # Get marker data
                image_x, image_y = marker['image_pos']
                sample_type = SampleAreaType.CIRCLE if marker['sample_type'] == 'circle' else SampleAreaType.RECTANGLE
                width = float(marker['sample_width'])
                height = float(marker['sample_height'])
                anchor = marker['anchor']

                # Create coordinate point
                coord = CoordinatePoint(
                    x=image_x,
                    y=image_y,
                    sample_type=sample_type,
                    sample_size=(width, height),
                    anchor_position=anchor
                )
                coordinates.append(coord)

            # Update in database (save_coordinate_set will overwrite existing)
            db = CoordinateDB()
            success, standardized_name = db.save_coordinate_set(
                name=sample_set_name,
                image_path=self.current_file,
                coordinates=coordinates
            )

            if success:
                # Update the template name in control panel to the standardized name
                self.control_panel.sample_set_name.set(standardized_name)
                
                # Update template protection with new coordinates
                if hasattr(self.control_panel, 'template_protection'):
                    self.control_panel.template_protection.protect_template(standardized_name, coordinates)
                
                # Refresh the template dropdown
                if hasattr(self.control_panel, '_refresh_sample_sets'):
                    self.control_panel._refresh_sample_sets(show_feedback=False)
                
                from tkinter import messagebox
                messagebox.showinfo(
                    "Success",
                    f"Successfully updated template '{standardized_name}' with {len(coordinates)} sample points."
                )
            else:
                from tkinter import messagebox
                messagebox.showerror(
                    "Update Error",
                    f"Failed to update template '{sample_set_name}'. {standardized_name}"
                )

        except Exception as e:
            import traceback
            traceback.print_exc()
            from tkinter import messagebox
            messagebox.showerror(
                "Update Error",
                f"Failed to update sample set:\\n\\n{str(e)}"
            )

    def _save_sample_set(self):
        """Save the current coordinate sample set."""
        print("DEBUG: _save_sample_set() called in main.py")
        try:
            # Check if we have sample markers to save
            print(f"DEBUG: Checking for coord markers: hasattr={hasattr(self.canvas, '_coord_markers')}")
            if hasattr(self.canvas, '_coord_markers'):
                print(f"DEBUG: Number of coord markers: {len(self.canvas._coord_markers)}")
            
            if not hasattr(self.canvas, '_coord_markers') or not self.canvas._coord_markers:
                print("DEBUG: No sample markers found")
                from tkinter import messagebox
                messagebox.showwarning(
                    "No Samples",
                    "No sample points found. Please place some sample markers first."
                )
                return

            if not self.canvas.original_image:
                print("DEBUG: No original image found")
                from tkinter import messagebox
                messagebox.showwarning(
                    "No Image",
                    "Please open an image before saving samples."
                )
                return

            # Get sample set name
            sample_set_name = self.control_panel.sample_set_name.get().strip()
            print(f"DEBUG: Sample set name: '{sample_set_name}'")
            if not sample_set_name:
                print("DEBUG: No sample set name provided")
                from tkinter import messagebox
                messagebox.showwarning(
                    "No Name",
                    "Please enter a name for the sample set in the Template field."
                )
                return

            # Create coordinate points from markers
            from utils.coordinate_db import CoordinateDB, CoordinatePoint, SampleAreaType
            print("DEBUG: About to create coordinates from markers")
            print(f"DEBUG: Current image scale: {self.canvas.core.image_scale}")
            print(f"DEBUG: Current image offset: {self.canvas.core.image_offset}")
            print(f"DEBUG: Image dimensions: {self.canvas.original_image.width}x{self.canvas.original_image.height}")
            coordinates = []
            for marker in self.canvas._coord_markers:
                if marker.get('is_preview', False):
                    continue

                # Get marker data
                image_x, image_y = marker['image_pos']
                sample_type = SampleAreaType.CIRCLE if marker['sample_type'] == 'circle' else SampleAreaType.RECTANGLE
                width = float(marker['sample_width'])
                height = float(marker['sample_height'])
                anchor = marker['anchor']

                # Create coordinate point
                coord = CoordinatePoint(
                    x=image_x,
                    y=image_y,
                    sample_type=sample_type,
                    sample_size=(width, height),
                    anchor_position=anchor
                )
                coordinates.append(coord)
                print(f"DEBUG: Added coordinate: x={image_x}, y={image_y}, type={sample_type}, size=({width}, {height})")

            print(f"DEBUG: Created {len(coordinates)} coordinates, about to save to database")
            # Save coordinates to database
            db = CoordinateDB()
            print("DEBUG: Created CoordinateDB instance")
            success, standardized_name = db.save_coordinate_set(
                name=sample_set_name,
                image_path=self.current_file,
                coordinates=coordinates
            )
            print(f"DEBUG: Database save result: success={success}, standardized_name={standardized_name}")

            if success:
                # Update the template name in control panel to the standardized name
                self.control_panel.sample_set_name.set(standardized_name)
                
                # Protect the newly saved template
                print(f"DEBUG: Protecting newly saved template '{standardized_name}'")
                if hasattr(self.control_panel, 'template_protection'):
                    self.control_panel.template_protection.protect_template(standardized_name, coordinates)
                
                # Refresh the template dropdown to show the new template
                print(f"DEBUG: Refreshing template dropdown after save")
                if hasattr(self.control_panel, '_refresh_sample_sets'):
                    self.control_panel._refresh_sample_sets(show_feedback=False)
                
                from tkinter import messagebox
                messagebox.showinfo(
                    "Success",
                    f"Successfully saved {len(coordinates)} sample points to set '{standardized_name}'.\\n\\n"
                    f"Template is now protected from accidental modification."
                )
            else:
                from tkinter import messagebox
                messagebox.showerror(
                    "Save Error",
                    f"Failed to save sample set '{sample_set_name}'. Please try again."
                )

        except Exception as e:
            from tkinter import messagebox
            messagebox.showerror(
                "Save Error",
                f"Failed to save sample set:\\n\\n{str(e)}"
            )

    # Core UI event handlers that need to stay in the main app
    def reset_view(self):
        """Reset the canvas view."""
        if self.canvas.original_image:
            self.canvas.reset_view()

    def fit_to_window(self):
        """Fit image to window."""
        if self.canvas and self.canvas.original_image:
            self.canvas.fit_to_window()

    def _handle_vertex_count_change(self, count: int):
        """Handle vertex count changes."""
        if self.canvas:
            self.canvas.set_max_vertices(count)
            self.control_panel.vertex_count.set(count)
            
            # Enable/disable Fine Square button based on vertex count
            if hasattr(self.control_panel, 'fine_square_btn'):
                if count == 4:
                    self.control_panel.fine_square_btn.config(state='normal')
                    print("DEBUG: Fine Square button enabled (4 vertices)")
                else:
                    self.control_panel.fine_square_btn.config(state='disabled')
                    print(f"DEBUG: Fine Square button disabled ({count} vertices, need 4)")

    def _adjust_vertex_count(self, delta: int):
        """Adjust vertex count by delta."""
        current = self.control_panel.vertex_count.get()
        new_count = current + delta
        if 3 <= new_count <= 8:
            self._handle_vertex_count_change(new_count)

    def _handle_transparency_change(self, value: int):
        """Handle transparency changes."""
        if self.canvas:
            self.canvas.set_mask_alpha(value)

    def _handle_tool_mode_change(self, mode: str):
        """Handle tool mode changes."""
        # Clear cached leveling image when leaving straighten mode
        if hasattr(self, 'control_panel') and hasattr(self.control_panel, '_true_original_image'):
            if mode != "straighten":
                self.control_panel._true_original_image = None
                print("DEBUG: Cleared cached leveling image on mode change")
        
        if self.canvas:
            if mode == "view":
                self.canvas.set_tool_mode(ToolMode.VIEW)
                self.canvas.configure(cursor='fleur')
            elif mode == "crop":
                self.canvas.set_tool_mode(ToolMode.CROP)
                self.canvas.configure(cursor='crosshair')
            elif mode == "coord":
                self.canvas.set_tool_mode(ToolMode.COORD)
                self.canvas.configure(cursor='crosshair')
            elif mode == "straighten":
                self.canvas.set_tool_mode(ToolMode.STRAIGHTENING)
                self.canvas.configure(cursor='crosshair')

    def _handle_ruler_toggle(self, show: bool):
        """Handle ruler visibility toggle."""
        if self.canvas:
            self.canvas.ruler_manager.toggle_visibility(show)
            self.canvas.update_display()

    def _handle_grid_toggle(self, show: bool):
        """Handle grid visibility toggle."""
        if self.canvas:
            self.canvas.ruler_manager.toggle_grid(show)
            self.canvas.update_display()

    def _handle_shape_type_change(self, shape_type: ShapeType):
        """Handle shape type changes."""
        if self.canvas:
            self.canvas.set_shape_type(shape_type)

    def _handle_line_color_change(self, color: str):
        """Handle line color changes."""
        if self.canvas:
            self.canvas.set_line_color(color)

    def _update_crop_dimensions(self, width: int, height: int):
        """Update crop dimensions in control panel."""
        if self.control_panel:
            self.control_panel.update_crop_dimensions(width, height)

    def _apply_crop_dimensions(self, width: int, height: int) -> None:
        """Apply user-entered crop dimensions in pixels."""
        if self.canvas:
            self.canvas.set_crop_dimensions(width, height)

    def _apply_default_settings(self):
        """Apply default settings from user preferences on startup."""
        try:
            from utils.user_preferences import get_preferences_manager
            prefs = get_preferences_manager()

            # Pre-fill the default template name in the Sample Tool entry
            default_template = prefs.get_default_template()
            if default_template and hasattr(self, 'control_panel'):
                current = self.control_panel.sample_set_name.get().strip()
                if not current:  # only set if nothing already entered
                    self.control_panel.sample_set_name.set(default_template)
                    print(f"Applied default template: {default_template}")

        except Exception as e:
            print(f"Warning: could not apply default settings: {e}")
        
    def _apply_fine_square(self):
        """Apply fine square adjustment to the current crop vertices."""
        print("DEBUG: _apply_fine_square called")
        
        if not self.canvas or not self.canvas.original_image:
            print("DEBUG: No canvas or image available for fine square")
            from tkinter import messagebox
            messagebox.showwarning("No Image", "Please open an image before using the Fine Square tool.")
            return
        
        # Get current vertices
        vertices = self.canvas.get_vertices()
        if len(vertices) != 4:
            print(f"DEBUG: Wrong number of vertices: {len(vertices)} (need 4)")
            from tkinter import messagebox
            messagebox.showwarning(
                "Invalid Shape", 
                "Fine Square adjustment requires exactly 4 vertices. "
                f"Current shape has {len(vertices)} vertices."
            )
            return
        
        try:
            # Import the fine square adjustment function
            from utils.auto_square import fine_square_adjustment
            
            # Apply fine square adjustment with level alignment (horizontal/vertical sides)
            adjusted_vertices = fine_square_adjustment(vertices, method='preserve_center_level')
            
            # Update the canvas with the adjusted vertices
            self.canvas.set_vertices(adjusted_vertices)
            
            print(f"DEBUG: Fine square adjustment applied successfully")
            print(f"DEBUG: Original vertices: {[(v.x, v.y) for v in vertices]}")
            print(f"DEBUG: Adjusted vertices: {[(v.x, v.y) for v in adjusted_vertices]}")
            
        except Exception as e:
            print(f"ERROR: Fine square adjustment failed: {e}")
            from tkinter import messagebox
            messagebox.showerror(
                "Fine Square Error", 
                f"Failed to apply fine square adjustment:\n\n{str(e)}"
            )
    
    def _clear_straightening_points(self):
        """Clear all straightening reference points."""
        if not hasattr(self, 'straightening_tool'):
            print("DEBUG: No straightening tool available")
            return
            
        self.straightening_tool.clear_points()
        self.control_panel.update_straightening_status(0)
        if self.canvas:
            self.canvas.delete('straightening_point')
        print("DEBUG: Cleared all straightening points")
    
    def _save_leveled_image(self):
        """Save the current leveled image, defaulting to overwriting the original."""
        if not self.canvas or not self.canvas.original_image:
            from tkinter import messagebox
            messagebox.showwarning("No Image", "Please open an image first.")
            return
        
        # Get the angle - if it's set, we need to apply leveling first
        angle = self.control_panel.straightening_angle_value.get() if hasattr(self.control_panel, 'straightening_angle_value') else 0.0
        
        # Determine which image to save
        if abs(angle) > 0.01:
            # There's a rotation angle set - apply it before saving
            from utils.image_straightener import ImageStraightener
            
            # Get the true original (before any preview)
            if hasattr(self.control_panel, '_true_original_image') and self.control_panel._true_original_image:
                original_to_rotate = self.control_panel._true_original_image
            else:
                original_to_rotate = self.canvas.original_image
            
            # Apply the rotation
            image_to_save = ImageStraightener.rotate_image(
                original_to_rotate,
                angle,
                background_color='white',
                expand=True,
                auto_crop=True
            )
            print(f"DEBUG: Applied {angle:.2f}° rotation before saving")
        else:
            # No rotation needed, save current image
            image_to_save = self.canvas.original_image
        
        try:
            from utils.save_as import SaveManager, SaveOptions, SaveFormat
            import os
            from tkinter import filedialog, messagebox
            
            # Determine target filepath
            if self.current_file:
                # Ask user if they want to overwrite the original or save as new file
                response = messagebox.askyesnocancel(
                    "Save Leveled Image",
                    f"Save leveled image:\n\n"
                    f"Yes - Overwrite original file (recommended)\n"
                    f"{os.path.basename(self.current_file)}\n\n"
                    f"No - Save as a new file with custom name\n\n"
                    f"Cancel - Don't save"
                )
                
                if response is None:  # Cancel
                    return
                elif response is True:  # Yes - overwrite original
                    filepath = self.current_file
                else:  # No - save as new file
                    # Let user choose new filename and location
                    initial_dir = os.path.dirname(self.current_file)
                    filepath = filedialog.asksaveasfilename(
                        initialdir=initial_dir,
                        initialfile=os.path.basename(self.current_file),
                        defaultextension=".tif",
                        filetypes=[
                            ('TIFF (Recommended)', '*.tif *.tiff'),
                            ('PNG (Lossless)', '*.png'),
                            ('All files', '*.*')
                        ]
                    )
                    if not filepath:
                        return  # User cancelled file dialog
            else:
                # No current file - ask for save location
                from utils.user_preferences import get_preferences_manager
                initial_dir = get_preferences_manager().get_last_open_directory()
                
                filepath = filedialog.asksaveasfilename(
                    initialdir=initial_dir,
                    initialfile="leveled.tif",
                    defaultextension=".tif",
                    filetypes=[
                        ('TIFF (Recommended)', '*.tif *.tiff'),
                        ('PNG (Lossless)', '*.png'),
                        ('All files', '*.*')
                    ]
                )
                
                if not filepath:
                    return  # User cancelled
            
            # Save the image
            save_manager = SaveManager()
            save_options = SaveOptions(
                format=SaveFormat.TIFF if filepath.lower().endswith(('.tif', '.tiff')) else SaveFormat.PNG,
                jpeg_quality=95,
                optimize=True
            )
            
            save_manager.save_image(
                image_to_save,
                filepath,
                save_options
            )
            
            messagebox.showinfo(
                "Save Successful",
                f"Leveled image saved successfully\n\n"
                f"File: {os.path.basename(filepath)}"
            )
            print(f"DEBUG: Saved leveled image to {filepath}")
        
        except Exception as e:
            from tkinter import messagebox
            messagebox.showerror(
                "Save Error",
                f"Failed to save leveled image:\n\n{str(e)}"
            )
            print(f"ERROR: Failed to save leveled image: {e}")
    
    def _apply_straightening(self):
        """Apply straightening/leveling to the current image."""
        if not self.canvas or not self.canvas.original_image:
            from tkinter import messagebox
            messagebox.showwarning("No Image", "Please open an image before straightening.")
            return

        # Get angle from spinbox
        if not hasattr(self, 'control_panel') or not hasattr(self.control_panel, 'straightening_angle_value'):
            from tkinter import messagebox
            messagebox.showwarning("Error", "Control panel not properly initialized.")
            return
        
        angle = self.control_panel.straightening_angle_value.get()
        
        if abs(angle) < 0.01:  # Nearly zero
            from tkinter import messagebox
            messagebox.showinfo(
                "No Rotation", 
                f"Angle is {angle:.1f}°\n\n"
                f"The image is already level. Set an angle if needed."
            )
            return

        try:
            # Get the original image before any preview modifications
            # Use _true_original_image if available (stores 16-bit data), otherwise use canvas image
            if hasattr(self.control_panel, '_true_original_image') and self.control_panel._true_original_image is not None:
                original_to_rotate = self.control_panel._true_original_image
                print(f"DEBUG: Using _true_original_image for rotation, has 16-bit data: {hasattr(original_to_rotate, '_stampz_16bit_data')}")
            else:
                original_to_rotate = self.canvas.original_image
                print(f"DEBUG: Using canvas.original_image for rotation, has 16-bit data: {hasattr(original_to_rotate, '_stampz_16bit_data')}")
            
            # Directly rotate by the specified angle
            from utils.image_straightener import ImageStraightener
            straightened_image = ImageStraightener.rotate_image(
                original_to_rotate,
                angle,
                background_color='white',
                expand=True,
                auto_crop=True
            )
            
            # Debug: check if rotated image has 16-bit data
            print(f"DEBUG: Rotated image has 16-bit data: {hasattr(straightened_image, '_stampz_16bit_data')}")
            
            self.canvas.load_image(straightened_image)
            self.straightening_tool.clear_points()
            self.control_panel.update_straightening_status(0)
            if self.canvas:
                self.canvas.delete('straightening_point')
            
            # Clear preview cache so next adjustment starts fresh
            if hasattr(self.control_panel, '_true_original_image'):
                self.control_panel._true_original_image = None
            
            # Reset angle spinbox after applying
            self.control_panel.straightening_angle_value.set(0.0)
            
            print(f"DEBUG: Applied straightening with angle {angle:.2f} degrees")
            
            # Provide user feedback about the leveling operation
            from tkinter import messagebox
            messagebox.showinfo(
                "Leveling Complete", 
                f"Image leveling applied successfully.\n\n"
                f"Rotation angle: {angle:.2f}°\n\n"
                f"The image has been straightened."
            )
                
        except Exception as e:
            print(f"ERROR: Straightening failed: {e}")
            from tkinter import messagebox
            messagebox.showerror("Straightening Error", f"Failed to straighten image: {str(e)}")
        
    # Sample management methods
    def _clear_samples(self, skip_confirmation=False, reset_all=False):
        """Clear all sample markers and reset sample-related UI elements.
        
        Args:
            skip_confirmation (bool): If True, skips the confirmation dialog
            reset_all (bool): If True, resets all UI elements to default state
        """
        if not hasattr(self.canvas, '_coord_markers'):
            self.canvas._coord_markers = []
        
        # Ask for confirmation if there are sample markers and confirmation is not skipped
        if self.canvas._coord_markers and not skip_confirmation:
            from tkinter import messagebox
            result = messagebox.askyesno(
                "Clear All Samples",
                f"This will clear all {len(self.canvas._coord_markers)} sample markers.\n\n"
                "Are you sure you want to continue?"
            )
            if not result:
                return
        
        try:
            # Delete visual markers from canvas
            for marker in self.canvas._coord_markers:
                tag = marker.get('tag')
                if tag:
                    self.canvas.delete(tag)
            
            # Clear the markers list
            self.canvas._coord_markers.clear()
            
            # Reset control UI to preference defaults
            if hasattr(self.control_panel, 'sample_controls'):
                from utils.user_preferences import get_preferences_manager
                defaults = get_preferences_manager().get_default_sample_settings()
                for control in self.control_panel.sample_controls:
                    control['shape'].set(defaults['shape'])
                    control['width'].set(str(defaults['width']))
                    control['height'].set(str(defaults['height']))
                    control['anchor'].set('center')
            
            # Clear template and analysis names
            if hasattr(self.control_panel, 'sample_set_name'):
                self.control_panel.sample_set_name.set("")
            if hasattr(self.control_panel, 'analysis_name'):
                self.control_panel.analysis_name.set("")
            
            # Reset offset values and status
            if hasattr(self.control_panel, 'global_x_offset'):
                self.control_panel.global_x_offset.set(0)
            if hasattr(self.control_panel, 'global_y_offset'):
                self.control_panel.global_y_offset.set(0)
            if hasattr(self.control_panel, 'individual_x_offset'):
                self.control_panel.individual_x_offset.set(0)
            if hasattr(self.control_panel, 'individual_y_offset'):
                self.control_panel.individual_y_offset.set(0)
            if hasattr(self.control_panel, 'offset_status'):
                self.control_panel.offset_status.set("No offsets applied")
            
            # If resetting all, also reset additional UI elements
            if reset_all:
                if hasattr(self.control_panel, 'sample_mode'):
                    self.control_panel.sample_mode.set("template")
                    # This will trigger the UI update for template mode
                    if hasattr(self.control_panel, '_set_template_mode_ui'):
                        self.control_panel._set_template_mode_ui()
                
                # Reset any manual mode settings if they exist
                if hasattr(self.control_panel, 'manual_shape'):
                    self.control_panel.manual_shape.set('circle')
                if hasattr(self.control_panel, 'manual_width'):
                    self.control_panel.manual_width.set('10')
                if hasattr(self.control_panel, 'manual_height'):
                    self.control_panel.manual_height.set('10')
                if hasattr(self.control_panel, 'manual_anchor'):
                    self.control_panel.manual_anchor.set('center')
            
            # Force canvas update
            self.canvas.update_display()
            
        except Exception as e:
            from tkinter import messagebox
            messagebox.showerror(
                "Clear Error", 
                f"Failed to clear sample markers:\\n\\n{str(e)}"
            )
            
    def _export_to_unified_logger(self, export_type="individual"):
        """Export color measurements to unified data logger with sample set selection.
        
        Args:
            export_type: Either "individual" or "averaged"
        """
        try:
            # Check if we have a current image
            if not self.current_file:
                messagebox.showerror(
                    "No Image", 
                    "Please open an image first. The unified data logger creates files alongside the current image."
                )
                return
            
            # Get available sample sets
            available_sets = self._get_available_sample_sets_for_export()
            
            if not available_sets:
                messagebox.showinfo(
                    "No Data",
                    "No color analysis data found. Please perform color analysis first."
                )
                return
            
            # Show sample set selection dialog
            selected_set = self._show_sample_set_selection_dialog(
                available_sets, 
                export_type
            )
            
            if not selected_set:
                return  # User cancelled
            
            # Extract just the sample set name (remove count info)
            sample_set_name = selected_set.split(" (")[0]
            
            # Export to unified logger based on type
            if export_type == "individual":
                success = self._export_individual_measurements_to_logger(sample_set_name)
            elif export_type == "averaged":
                success = self._export_averaged_measurements_to_logger(sample_set_name)
            else:  # both
                success = self._export_both_measurements_to_logger(sample_set_name)
            
            if not success:
                messagebox.showerror(
                    "Export Failed",
                    f"Failed to export {export_type} measurements to unified data logger."
                )
                
        except Exception as e:
            messagebox.showerror(
                "Export Error",
                f"Failed to export to unified data logger:\\n\\n{str(e)}"
            )
            
    def _get_available_sample_sets_for_export(self):
        """Get list of sample sets with measurement data."""
        try:
            import sqlite3
            from utils.path_utils import get_color_analysis_dir
            
            analysis_dir = get_color_analysis_dir()
            if not os.path.exists(analysis_dir):
                return []
                
            db_files = [f for f in os.listdir(analysis_dir) if f.endswith('.db')]
            
            sample_sets = []
            for db_file in db_files:
                # Extract sample set name from filename (remove .db extension)
                set_name = os.path.splitext(db_file)[0]
                
                # Skip averaged databases for this listing
                if set_name.endswith('_averages'):
                    continue
                
                # Verify it has data
                db_path = os.path.join(analysis_dir, db_file)
                try:
                    conn = sqlite3.connect(db_path)
                    cursor = conn.cursor()
                    cursor.execute("SELECT COUNT(*) FROM measurements")
                    count = cursor.fetchone()[0]
                    conn.close()
                    
                    if count > 0:
                        sample_sets.append(f"{set_name} ({count} measurements)")
                except:
                    # If we can't read it, skip it
                    pass
            
            return sorted(sample_sets)
            
        except Exception as e:
            print(f"Error getting sample sets for export: {e}")
            return []
            
    def _show_sample_set_selection_dialog(self, available_sets, export_type):
        """Show dialog to select sample set for export.
        
        Args:
            available_sets: List of available sample sets
            export_type: "individual" or "averaged"
            
        Returns:
            Selected sample set string or None if cancelled
        """
        try:
            from tkinter import Toplevel, Listbox, Scrollbar, Frame, Label, Button
            
            dialog = Toplevel(self.root)
            dialog.title(f"Export {export_type.title()} Measurements")
            
            dialog_width = 450
            dialog_height = 350
            
            screen_width = self.root.winfo_screenwidth()
            screen_height = self.root.winfo_screenheight()
            
            x = (screen_width - dialog_width) // 2
            y = (screen_height - dialog_height) // 2
            
            dialog.geometry(f"{dialog_width}x{dialog_height}+{x}+{y}")
            dialog.resizable(False, False)
            
            dialog.transient(self.root)
            dialog.grab_set()
            dialog.focus_force()
            
            # Header
            header_text = f"Export {export_type.title()} Measurements to Unified Data Logger"
            Label(dialog, text=header_text, font=("Arial", 12, "bold")).pack(pady=(15, 10))
            
            # Instructions
            instruction_text = (
                f"Select a sample set to export {export_type} measurements:\n"
                f"Data will be added to the unified log file for the current image."
            )
            Label(
                dialog, 
                text=instruction_text, 
                font=("Arial", 10),
                wraplength=400,
                justify="center"
            ).pack(pady=(0, 15))
            
            # Listbox frame
            listbox_frame = Frame(dialog)
            listbox_frame.pack(fill="both", expand=True, padx=20, pady=(0, 15))
            
            listbox = Listbox(listbox_frame, font=("Arial", 11))
            listbox.pack(side="left", fill="both", expand=True)
            
            scrollbar = Scrollbar(listbox_frame)
            scrollbar.pack(side="right", fill="y")
            listbox.config(yscrollcommand=scrollbar.set)
            scrollbar.config(command=listbox.yview)
            
            # Populate listbox
            for set_name in available_sets:
                listbox.insert("end", set_name)
            
            if available_sets:
                listbox.selection_set(0)  # Select first item
            
            # Result variable
            selected_set = None
            
            def on_export():
                nonlocal selected_set
                selection = listbox.curselection()
                if not selection:
                    messagebox.showwarning(
                        "No Selection", 
                        "Please select a sample set to export."
                    )
                    return
                
                selected_set = available_sets[selection[0]]
                dialog.quit()
                dialog.destroy()
            
            def on_cancel():
                dialog.quit()
                dialog.destroy()
            
            # Button frame
            button_frame = Frame(dialog)
            button_frame.pack(fill="x", padx=20, pady=(0, 20))
            
            export_button = Button(
                button_frame, 
                text=f"Export {export_type.title()}", 
                command=on_export, 
                width=15,
                bg="#4CAF50",
                fg="white",
                font=("Arial", 10, "bold")
            )
            export_button.pack(side="left", padx=(0, 10))
            
            cancel_button = Button(
                button_frame, 
                text="Cancel", 
                command=on_cancel, 
                width=10
            )
            cancel_button.pack(side="right")
            
            # Bind events
            dialog.bind('<Return>', lambda e: on_export())
            dialog.bind('<Escape>', lambda e: on_cancel())
            listbox.bind("<Double-Button-1>", lambda e: on_export())
            
            # Focus on listbox
            listbox.focus_set()
            
            dialog.mainloop()
            
            return selected_set
            
        except Exception as e:
            print(f"Error showing sample set selection dialog: {e}")
            return None
            
    def _export_individual_measurements_to_logger(self, sample_set_name):
        """Export individual measurements to unified data logger.
        
        Args:
            sample_set_name: Name of the sample set to export
            
        Returns:
            bool: True if successful, False otherwise
        """
        try:
            from utils.unified_data_logger import UnifiedDataLogger
            from utils.color_analysis_db import ColorAnalysisDB
            
            # Get measurements from database filtered by current image
            db = ColorAnalysisDB(sample_set_name)
            current_image_name = os.path.basename(self.current_file)
            
            # Debug: Check what's in the database vs what we're looking for
            all_measurements = db.get_all_measurements()
            if all_measurements:
                unique_image_names = set(m['image_name'] for m in all_measurements)
                print(f"DEBUG: Looking for image: '{current_image_name}'")
                print(f"DEBUG: Available images in database: {list(unique_image_names)}")
                
                # Try to find a match using the pattern extraction logic
                from utils.color_analyzer import ColorAnalyzer
                analyzer = ColorAnalyzer()
                sample_identifier = analyzer._extract_sample_identifier_from_filename(self.current_file)
                print(f"DEBUG: Sample identifier from filename: '{sample_identifier}'")
                
                # Try both full filename and extracted identifier
                db_measurements = db.get_measurements_for_image(current_image_name)
                if not db_measurements:
                    print(f"DEBUG: No measurements found for full filename, trying sample identifier...")
                    db_measurements = db.get_measurements_for_image(sample_identifier)
            else:
                print(f"DEBUG: No measurements found in database at all")
                db_measurements = []
            
            if not db_measurements:
                messagebox.showwarning(
                    "No Data",
                    f"No measurements found for sample set '{sample_set_name}'."
                )
                return False
            
            # Create data logger for current image
            logger = UnifiedDataLogger(self.current_file)
            
            # Log individual measurements
            log_file = logger.log_individual_color_measurements(
                db_measurements, sample_set_name, self.current_file
            )
            
            if log_file:
                messagebox.showinfo(
                    "Export Complete",
                    f"Individual color measurements exported to unified data logger.\n\n"
                    f"Sample Set: {sample_set_name}\n"
                    f"File: {log_file.name}\n"
                    f"Measurements: {len(db_measurements)} samples\n\n"
                    f"Data has been appended to your comprehensive analysis log."
                )
                return True
            else:
                return False
                
        except Exception as e:
            print(f"Error exporting individual measurements: {e}")
            return False
            
    def _export_averaged_measurements_to_logger(self, sample_set_name):
        """Export averaged measurement to unified data logger.
        
        Args:
            sample_set_name: Name of the sample set to export
            
        Returns:
            bool: True if successful, False otherwise
        """
        try:
            from utils.unified_data_logger import UnifiedDataLogger
            from utils.color_analyzer import ColorAnalyzer
            from utils.color_analysis_db import ColorAnalysisDB
            
            # Calculate averaged measurement from individual measurements
            analyzer = ColorAnalyzer()
            
            # Get individual measurements from database filtered by current image
            db = ColorAnalysisDB(sample_set_name)
            current_image_name = os.path.basename(self.current_file)
            
            # Debug: Check what's in the database vs what we're looking for
            all_measurements = db.get_all_measurements()
            if all_measurements:
                unique_image_names = set(m['image_name'] for m in all_measurements)
                print(f"DEBUG: Looking for image: '{current_image_name}'")
                print(f"DEBUG: Available images in database: {list(unique_image_names)}")
                
                # Try to find a match using the pattern extraction logic
                from utils.color_analyzer import ColorAnalyzer
                analyzer = ColorAnalyzer()
                sample_identifier = analyzer._extract_sample_identifier_from_filename(self.current_file)
                print(f"DEBUG: Sample identifier from filename: '{sample_identifier}'")
                
                # Try both full filename and extracted identifier
                db_measurements = db.get_measurements_for_image(current_image_name)
                if not db_measurements:
                    print(f"DEBUG: No measurements found for full filename, trying sample identifier...")
                    db_measurements = db.get_measurements_for_image(sample_identifier)
            else:
                print(f"DEBUG: No measurements found in database at all")
                db_measurements = []
            
            if not db_measurements:
                messagebox.showwarning(
                    "No Data",
                    f"No measurements found for sample set '{sample_set_name}'."
                )
                return False
            
            # Calculate quality-controlled average
            lab_values = [(m['l_value'], m['a_value'], m['b_value']) for m in db_measurements]
            rgb_values = [(m['rgb_r'], m['rgb_g'], m['rgb_b']) for m in db_measurements]
            
            averaging_result = analyzer._calculate_quality_controlled_average(lab_values, rgb_values)
            
            # Create averaged data dictionary
            averaged_data = {
                'l_value': averaging_result['avg_lab'][0],
                'a_value': averaging_result['avg_lab'][1], 
                'b_value': averaging_result['avg_lab'][2],
                'rgb_r': averaging_result['avg_rgb'][0],
                'rgb_g': averaging_result['avg_rgb'][1],
                'rgb_b': averaging_result['avg_rgb'][2],
                'notes': f"ΔE max: {averaging_result['max_delta_e']:.2f}, "
                        f"used {averaging_result['samples_used']}/{len(db_measurements)} samples"
            }
            
            # Create data logger for current image
            logger = UnifiedDataLogger(self.current_file)
            
            # Log averaged measurement
            log_file = logger.log_averaged_color_measurement(
                averaged_data, sample_set_name, self.current_file, len(db_measurements)
            )
            
            if log_file:
                messagebox.showinfo(
                    "Export Complete",
                    f"Averaged color measurement exported to unified data logger.\n\n"
                    f"Sample Set: {sample_set_name}\n"
                    f"File: {log_file.name}\n"
                    f"Source: {len(db_measurements)} individual samples\n"
                    f"Quality: ΔE max = {averaging_result['max_delta_e']:.2f}\n\n"
                    f"High-quality averaged data has been added to your comprehensive analysis log."
                )
                return True
            else:
                return False
                
        except Exception as e:
            print(f"Error exporting averaged measurement: {e}")
            return False
            
    def _export_both_measurements_to_logger(self, sample_set_name):
        """Export both individual and averaged measurements to unified data logger.
        
        Args:
            sample_set_name: Name of the sample set to export
            
        Returns:
            bool: True if successful, False otherwise
        """
        try:
            from utils.unified_data_logger import UnifiedDataLogger
            from utils.color_analyzer import ColorAnalyzer
            from utils.color_analysis_db import ColorAnalysisDB
            
            # Get measurements from database filtered by current image
            db = ColorAnalysisDB(sample_set_name)
            current_image_name = os.path.basename(self.current_file)
            
            # Debug: Check what's in the database vs what we're looking for
            all_measurements = db.get_all_measurements()
            if all_measurements:
                unique_image_names = set(m['image_name'] for m in all_measurements)
                print(f"DEBUG: Looking for image: '{current_image_name}'")
                print(f"DEBUG: Available images in database: {list(unique_image_names)}")
                
                # Try to find a match using the pattern extraction logic
                from utils.color_analyzer import ColorAnalyzer
                analyzer = ColorAnalyzer()
                sample_identifier = analyzer._extract_sample_identifier_from_filename(self.current_file)
                print(f"DEBUG: Sample identifier from filename: '{sample_identifier}'")
                
                # Try both full filename and extracted identifier
                db_measurements = db.get_measurements_for_image(current_image_name)
                if not db_measurements:
                    print(f"DEBUG: No measurements found for full filename, trying sample identifier...")
                    db_measurements = db.get_measurements_for_image(sample_identifier)
            else:
                print(f"DEBUG: No measurements found in database at all")
                db_measurements = []
            
            if not db_measurements:
                messagebox.showwarning(
                    "No Data",
                    f"No measurements found for sample set '{sample_set_name}'."
                )
                return False
            
            # Create data logger for current image
            logger = UnifiedDataLogger(self.current_file)
            
            # First export individual measurements
            individual_log_file = logger.log_individual_color_measurements(
                db_measurements, sample_set_name, self.current_file
            )
            
            if not individual_log_file:
                messagebox.showerror("Export Failed", "Failed to export individual measurements to data logger.")
                return False
            
            # Calculate and export averaged measurement
            analyzer = ColorAnalyzer()
            
            # Calculate quality-controlled average
            lab_values = [(m['l_value'], m['a_value'], m['b_value']) for m in db_measurements]
            rgb_values = [(m['rgb_r'], m['rgb_g'], m['rgb_b']) for m in db_measurements]
            
            averaging_result = analyzer._calculate_quality_controlled_average(lab_values, rgb_values)
            
            # Create averaged data dictionary
            averaged_data = {
                'l_value': averaging_result['avg_lab'][0],
                'a_value': averaging_result['avg_lab'][1], 
                'b_value': averaging_result['avg_lab'][2],
                'rgb_r': averaging_result['avg_rgb'][0],
                'rgb_g': averaging_result['avg_rgb'][1],
                'rgb_b': averaging_result['avg_rgb'][2],
                'notes': f"ΔE max: {averaging_result['max_delta_e']:.2f}, "
                        f"used {averaging_result['samples_used']}/{len(db_measurements)} samples"
            }
            
            # Export averaged measurement
            averaged_log_file = logger.log_averaged_color_measurement(
                averaged_data, sample_set_name, self.current_file, len(db_measurements)
            )
            
            if averaged_log_file:
                messagebox.showinfo(
                    "Export Complete",
                    f"BOTH individual and averaged measurements exported to unified data logger!\n\n"
                    f"Sample Set: {sample_set_name}\n"
                    f"File: {averaged_log_file.name}\n\n"
                    f"INDIVIDUAL DATA:\n"
                    f"  • {len(db_measurements)} sample measurements\n"
                    f"  • Complete L*a*b* and RGB values\n"
                    f"  • Position and sample details\n\n"
                    f"AVERAGED DATA:\n"
                    f"  • Quality-controlled average\n"
                    f"  • ΔE max = {averaging_result['max_delta_e']:.2f}\n"
                    f"  • Used {averaging_result['samples_used']}/{len(db_measurements)} samples\n\n"
                    f"Your comprehensive analysis log now contains both detailed individual \n"
                    f"measurements AND high-quality averaged data for complete documentation."
                )
                return True
            else:
                return False
                
        except Exception as e:
            print(f"Error exporting both measurements: {e}")
            return False
    
    def _add_analysis_to_library(self):
        """Add color analysis results to a color library (similar to Compare window functionality)."""
        try:
            # Check if we have analysis data
            if not hasattr(self.canvas, '_coord_markers') or not self.canvas._coord_markers:
                messagebox.showwarning(
                    "No Samples", 
                    "No sample points found. Please place some sample markers and analyze colors first."
                )
                return
            
            # Get sample set name for database lookup
            sample_set_name = self.control_panel.sample_set_name.get().strip()
            if not sample_set_name:
                sample_set_name = "Current_Analysis"
            
            
            # Try to get actual color analysis data from database
            color_data = []
            try:
                # Use the same standardization as analysis - don't clean, let ColorAnalysisDB handle it
                from utils.color_analysis_db import ColorAnalysisDB
                db = ColorAnalysisDB(sample_set_name)
                
                if self.current_file:
                    current_image_name = os.path.basename(self.current_file)
                    
                    # Try with current image name first
                    db_measurements = db.get_measurements_for_image(current_image_name)
                    
                    # If not found, try with sample identifier extraction like analysis does
                    if not db_measurements:
                        from utils.color_analyzer import ColorAnalyzer
                        analyzer = ColorAnalyzer()
                        sample_identifier = analyzer._extract_sample_identifier_from_filename(self.current_file)
                        if sample_identifier != current_image_name:
                            db_measurements = db.get_measurements_for_image(sample_identifier)
                    
                    if db_measurements:
                        color_data = db_measurements
                else:
                    pass  # No current file loaded
                    
            except Exception as db_error:
                messagebox.showwarning(
                    "No Analysis Data",
                    f"No color analysis data found.\n\n"
                    f"Please run 'Analyze' on your sample points first.\n\n"
                    f"If you have already run analysis, the data may be in a different sample set name."
                )
                return
            
            if not color_data:
                messagebox.showwarning(
                    "No Analysis Data",
                    f"No color measurements found for sample set '{sample_set_name}'.\n\n"
                    f"Please run 'Analyze' on your sample points first."
                )
                return
            
            # Show dialog to select which color to add and provide name/library
            self._show_add_color_dialog(color_data, sample_set_name)
                
        except Exception as e:
            messagebox.showerror(
                "Add to Library Error",
                f"Failed to add color to library:\n\n{str(e)}"
            )
    
    def _show_add_color_dialog(self, color_data, sample_set_name):
        """Show dialog to select and add a color from analysis data to library."""
        import tkinter as tk
        from tkinter import ttk
        from utils.color_library import ColorLibrary
        
        # Create dialog
        dialog = tk.Toplevel(self.root)
        dialog.title("Add Color to Library")
        dialog.geometry("500x600")
        dialog.transient(self.root)
        dialog.grab_set()
        
        # Center dialog
        dialog.update_idletasks()
        x = (dialog.winfo_screenwidth() // 2) - (dialog.winfo_width() // 2)
        y = (dialog.winfo_screenheight() // 2) - (dialog.winfo_height() // 2)
        dialog.geometry(f"+{x}+{y}")
        
        # Main frame
        main_frame = ttk.Frame(dialog, padding="10")
        main_frame.pack(fill=tk.BOTH, expand=True)
        
        # Title
        title_label = ttk.Label(main_frame, text="Add Color to Library", font=("Arial", 14, "bold"))
        title_label.pack(pady=(0, 10))
        
        # Sample selection
        ttk.Label(main_frame, text="Select color to add:", font=("Arial", 12, "bold")).pack(anchor="w", pady=(0, 5))
        
        # Frame for sample selection with scrollbar
        samples_frame = ttk.Frame(main_frame)
        samples_frame.pack(fill=tk.BOTH, expand=True, pady=(0, 10))
        
        # Create canvas and scrollbar for samples
        canvas = tk.Canvas(samples_frame, height=200)
        scrollbar = ttk.Scrollbar(samples_frame, orient="vertical", command=canvas.yview)
        scrollable_frame = ttk.Frame(canvas)
        
        scrollable_frame.bind(
            "<Configure>",
            lambda e: canvas.configure(scrollregion=canvas.bbox("all"))
        )
        
        canvas.create_window((0, 0), window=scrollable_frame, anchor="nw")
        canvas.configure(yscrollcommand=scrollbar.set)
        
        canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
        
        # Variable to store selected color
        selected_color_var = tk.StringVar()
        
        # Add radio buttons for each color
        for i, measurement in enumerate(color_data):
            rgb = (measurement.get('rgb_r', 0), measurement.get('rgb_g', 0), measurement.get('rgb_b', 0))
            lab = (measurement.get('l_value', 0), measurement.get('a_value', 0), measurement.get('b_value', 0))
            
            # Create frame for this sample
            sample_frame = ttk.Frame(scrollable_frame)
            sample_frame.pack(fill=tk.X, pady=2)
            
            # Radio button
            radio = ttk.Radiobutton(
                sample_frame, 
                text=f"Sample {i+1}", 
                variable=selected_color_var, 
                value=str(i)
            )
            radio.pack(side=tk.LEFT)
            
            # Color preview
            color_canvas = tk.Canvas(sample_frame, width=30, height=20, highlightthickness=1, highlightbackground='gray')
            color_canvas.pack(side=tk.LEFT, padx=(10, 5))
            try:
                # Round RGB values for hex color display
                hex_color = f"#{round(rgb[0]):02x}{round(rgb[1]):02x}{round(rgb[2]):02x}"
                color_canvas.create_rectangle(0, 0, 30, 20, fill=hex_color, outline='')
            except:
                color_canvas.create_rectangle(0, 0, 30, 20, fill='gray', outline='')
            
            # Color values - show decimal precision
            values_text = f"RGB({rgb[0]:.2f}, {rgb[1]:.2f}, {rgb[2]:.2f}) | L*a*b*({lab[0]:.1f}, {lab[1]:.1f}, {lab[2]:.1f})"
            ttk.Label(sample_frame, text=values_text, font=("Arial", 9)).pack(side=tk.LEFT, padx=(5, 0))
        
        # Select first color by default
        if color_data:
            selected_color_var.set("0")
        
        # Color name entry
        ttk.Label(main_frame, text="Color name:", font=("Arial", 12, "bold")).pack(anchor="w", pady=(10, 5))
        name_var = tk.StringVar()
        name_entry = ttk.Entry(main_frame, textvariable=name_var, width=40)
        name_entry.pack(fill=tk.X, pady=(0, 10))
        
        # Library selection
        ttk.Label(main_frame, text="Select library:", font=("Arial", 12, "bold")).pack(anchor="w", pady=(0, 5))
        
        # Load available libraries (same logic as Compare window)
        library_list = self._get_available_libraries()
        
        lib_var = tk.StringVar()
        lib_combo = ttk.Combobox(main_frame, textvariable=lib_var, values=library_list, width=37)
        lib_combo.pack(fill=tk.X, pady=(0, 15))
        
        def save_color():
            selected_idx = selected_color_var.get()
            name = name_var.get().strip()
            library = lib_var.get()
            
            if not selected_idx.isdigit():
                messagebox.showerror("Error", "Please select a color to add")
                return
            if not name:
                messagebox.showerror("Error", "Please enter a color name")
                return
            if not library:
                messagebox.showerror("Error", "Please select a library")
                return
            
            try:
                # Get selected measurement
                measurement = color_data[int(selected_idx)]
                rgb = (measurement.get('rgb_r', 0), measurement.get('rgb_g', 0), measurement.get('rgb_b', 0))
                lab = (measurement.get('l_value', 0), measurement.get('a_value', 0), measurement.get('b_value', 0))
                
                
                # Load the selected library and add color
                color_lib = ColorLibrary(library)
                success = color_lib.add_color(name=name, rgb=rgb, lab=lab)
                
                if success:
                    messagebox.showinfo(
                        "Success", 
                        f"Color '{name}' added to library '{library}' successfully!"
                    )
                    dialog.destroy()
                else:
                    messagebox.showerror("Error", f"Failed to add color '{name}' to library '{library}'")
                
            except Exception as e:
                messagebox.showerror("Error", f"Failed to add color: {str(e)}")
        
        # Buttons
        button_frame = ttk.Frame(main_frame)
        button_frame.pack(fill=tk.X, pady=(10, 0))
        
        ttk.Button(button_frame, text="Save", command=save_color).pack(side=tk.RIGHT, padx=(5, 0))
        ttk.Button(button_frame, text="Cancel", command=dialog.destroy).pack(side=tk.RIGHT)
        
        # Focus the name entry
        name_entry.focus_set()
    
    def _get_available_libraries(self):
        """Get list of available color libraries."""
        try:
            from utils.path_utils import get_color_libraries_dir
            library_dir = get_color_libraries_dir()
            
            if not os.path.exists(library_dir):
                return []
            
            library_files = []
            for f in os.listdir(library_dir):
                if f.endswith("_library.db") and not f.lower().startswith("all_libraries"):
                    library_name = f[:-11]  # Remove '_library.db' suffix
                    library_files.append(library_name)
            
            return sorted(library_files)
        except Exception as e:
            return []
    
    def _apply_global_offset(self):
        """Apply global position offset to all samples."""
        if not hasattr(self, 'control_panel') or not self.control_panel:
            return
            
        try:
            # Get offset values from control panel
            x_offset = self.control_panel.global_x_offset.get()
            y_offset = self.control_panel.global_y_offset.get()
            
            if x_offset == 0 and y_offset == 0:
                messagebox.showinfo("No Offset", "No offset specified. Adjust X and Y values before applying.")
                return
            
            # Apply offset to all sample areas on canvas
            offset_count = 0
            if hasattr(self.canvas, '_coord_markers') and self.canvas._coord_markers:
                for marker in self.canvas._coord_markers:
                    if 'image_pos' in marker and not marker.get('is_preview', False):
                        old_x, old_y = marker['image_pos']
                        marker['image_pos'] = (old_x + x_offset, old_y + y_offset)
                        offset_count += 1
                
                # Redraw canvas to show new positions
                self.canvas._redraw_all_coordinate_markers()
                
                # Update status
                self.control_panel.offset_status.set(f"Global offset applied: ({x_offset:+d}, {y_offset:+d})")
                messagebox.showinfo("Offset Applied", 
                    f"Applied offset ({x_offset:+d}, {y_offset:+d}) to {offset_count} sample areas")
            else:
                messagebox.showinfo("No Samples", "No sample areas found to apply offset to.")
                
        except Exception as e:
            messagebox.showerror("Error", f"Failed to apply global offset: {str(e)}")
    
    def _apply_individual_offset(self):
        """Apply individual position offset to selected sample."""
        if not hasattr(self, 'control_panel') or not self.control_panel:
            return
            
        try:
            # Get selected sample and offset values
            selected_sample = self.control_panel.selected_sample.get()
            x_offset = self.control_panel.individual_x_offset.get()
            y_offset = self.control_panel.individual_y_offset.get()
            
            if x_offset == 0 and y_offset == 0:
                messagebox.showinfo("No Offset", "No offset specified. Adjust X and Y values before applying.")
                return
            
            # Apply offset to specific sample area
            if hasattr(self.canvas, '_coord_markers') and self.canvas._coord_markers:
                # Convert from 1-based to 0-based index
                sample_index = selected_sample - 1
                
                if 0 <= sample_index < len(self.canvas._coord_markers):
                    marker = self.canvas._coord_markers[sample_index]
                    if 'image_pos' in marker and not marker.get('is_preview', False):
                        old_x, old_y = marker['image_pos']
                        marker['image_pos'] = (old_x + x_offset, old_y + y_offset)
                        new_x, new_y = marker['image_pos']
                        
                        # Redraw canvas to show new position
                        self.canvas._redraw_all_coordinate_markers()
                        
                        # Update status
                        self.control_panel.offset_status.set(
                            f"Sample {selected_sample} offset: ({x_offset:+d}, {y_offset:+d})")
                        messagebox.showinfo("Offset Applied", 
                            f"Applied offset ({x_offset:+d}, {y_offset:+d}) to sample {selected_sample}\n"
                            f"Moved from ({old_x:.1f}, {old_y:.1f}) to ({new_x:.1f}, {new_y:.1f})")
                    else:
                        messagebox.showwarning("Invalid Sample", 
                            f"Sample {selected_sample} does not have valid coordinates")
                else:
                    messagebox.showwarning("Sample Not Found", 
                        f"Sample {selected_sample} not found. Available samples: 1-{len(self.canvas._coord_markers)}")
            else:
                messagebox.showinfo("No Samples", "No sample areas found to apply offset to.")
                
        except Exception as e:
            messagebox.showerror("Error", f"Failed to apply individual offset: {str(e)}")
    
    def _reset_all_offsets(self):
        """Reset all position offsets."""
        if not hasattr(self, 'control_panel') or not self.control_panel:
            return
            
        try:
            # Reset offset values in the UI
            self.control_panel.global_x_offset.set(0)
            self.control_panel.global_y_offset.set(0)
            self.control_panel.individual_x_offset.set(0)
            self.control_panel.individual_y_offset.set(0)
            
            # Update status
            self.control_panel.offset_status.set("All offsets reset")
            
            messagebox.showinfo("Offsets Reset", 
                "All offset values have been reset to 0.\n\n"
                "Note: This does not move existing sample areas back to their original positions.\n"
                "To revert sample positions, you may need to reload your template.")
                
        except Exception as e:
            messagebox.showerror("Error", f"Failed to reset offsets: {str(e)}")
    
    # Image Alignment Methods
    def toggle_auto_crop(self):
        """Toggle auto-crop setting for alignment."""
        if hasattr(self.menu_manager, 'auto_crop_var'):
            enabled = self.menu_manager.auto_crop_var.get()
            self.alignment_manager.set_auto_crop(enabled)
    
    def open_alignment_reference_dialog(self):
        """Manage alignment references in a single dialog."""
        import os
        import tkinter as tk
        from tkinter import ttk

        window = tk.Toplevel(self.root)
        window.title("Alignment Reference")
        window.transient(self.root)
        window.resizable(True, False)
        window.grab_set()

        frame = ttk.Frame(window, padding=18)
        frame.pack(fill=tk.BOTH, expand=True)

        ttk.Label(
            frame,
            text="Alignment Reference",
            font=("Arial", 16, "bold")
        ).pack(pady=(0, 12))

        current_frame = ttk.LabelFrame(
            frame, text="Current Image", padding=10
        )
        current_frame.pack(fill=tk.X, pady=(0, 10))

        current_file = getattr(self, "current_file", None)
        current_name = (
            os.path.basename(current_file)
            if current_file else "No image filename available"
        )

        ttk.Label(
            current_frame,
            text=current_name,
            wraplength=480
        ).pack(anchor=tk.W)

        active_frame = ttk.LabelFrame(
            frame, text="Active Reference", padding=10
        )
        active_frame.pack(fill=tk.X, pady=(0, 10))

        status = ttk.Label(
            active_frame,
            text="",
            justify=tk.LEFT,
            wraplength=480
        )
        status.pack(anchor=tk.W)

        def refresh():
            from gui.bulk_alignment_dialog import reference_status

            text, ready = reference_status(self.alignment_manager)
            status.config(
                text=text,
                foreground="green" if ready else "black"
            )

            info = self.alignment_manager.get_reference_info()
            save_button.config(
                state=tk.NORMAL if info else tk.DISABLED
            )
            clear_button.config(
                state=tk.NORMAL if info else tk.DISABLED
            )
            bulk_button.config(
                state=tk.NORMAL if ready else tk.DISABLED
            )

        def perform(action):
            try:
                action()
            finally:
                refresh()

        select_button = ttk.Button(
            current_frame,
            text="Select Current Image as Reference",
            command=lambda: perform(
                lambda: self.set_alignment_reference(parent=window)
            )
        )
        select_button.pack(fill=tk.X, pady=(8, 5))

        if self.canvas.original_image is None:
            select_button.config(state=tk.DISABLED)

        ttk.Checkbutton(
            current_frame,
            text="Auto-Crop Content (Recommended)",
            variable=self.menu_manager.auto_crop_var,
            command=self.toggle_auto_crop
        ).pack(anchor=tk.W, pady=(3, 0))

        save_button = ttk.Button(
            frame,
            text="Save and Activate Reference...",
            command=lambda: perform(
                lambda: self.save_alignment_reference(parent=window)
            )
        )
        save_button.pack(fill=tk.X, pady=4)

        ttk.Button(
            frame,
            text="Load Existing Reference...",
            command=lambda: perform(
                lambda: self.load_alignment_reference(parent=window)
            )
        ).pack(fill=tk.X, pady=4)

        clear_button = ttk.Button(
            frame,
            text="Clear Reference",
            command=lambda: perform(
                lambda: self.clear_alignment_reference(parent=window)
            )
        )
        clear_button.pack(fill=tk.X, pady=4)

        ttk.Separator(frame).pack(fill=tk.X, pady=12)

        def continue_to_bulk():
            from gui.bulk_alignment_dialog import reference_status

            _, ready = reference_status(self.alignment_manager)
            if not ready:
                refresh()
                return

            window.destroy()
            self.bulk_align_images()

        bulk_button = ttk.Button(
            frame,
            text="Continue to Bulk Image Alignment...",
            command=continue_to_bulk
        )
        bulk_button.pack(fill=tk.X, pady=(0, 8))

        ttk.Button(
            frame,
            text="Close",
            command=window.destroy
        ).pack(anchor=tk.E)

        refresh()

        window.update_idletasks()
        width = max(520, window.winfo_reqwidth())
        height = window.winfo_reqheight()
        x = self.root.winfo_x() + (
            self.root.winfo_width() - width
        ) // 2
        y = self.root.winfo_y() + (
            self.root.winfo_height() - height
        ) // 2

        window.geometry(f"{width}x{height}+{max(0, x)}+{max(0, y)}")

    def set_alignment_reference(self, parent=None):
        """Set current image as reference template."""
        parent = parent or self.root

        if self.canvas.original_image is None:
            messagebox.showwarning(
                "No Image",
                "Please load an image first.",
                parent=parent
            )
            return False

        try:
            success = self.alignment_manager.set_reference_image(
                self.canvas.original_image
            )

            if not success:
                self.alignment_manager.clear_reference()
                messagebox.showerror(
                    "Reference Failed",
                    "Could not detect enough features in the image.",
                    parent=parent
                )
                return False

            if self.current_file:
                self.root.title(
                    f"StampZ - {os.path.basename(self.current_file)} [Reference]"
                )

            return True

        except Exception as e:
            self.alignment_manager.clear_reference()
            messagebox.showerror(
                "Error",
                f"Failed to set reference: {e}",
                parent=parent
            )
            return False

    def auto_align_image(self):
        """Auto-align current image to the reference template."""
        if not self.alignment_manager.has_reference():
            messagebox.showwarning(
                "No Reference",
                "Please set a reference template first using:\n"
                "File → Image Alignment → Alignment Reference..."
            )
            return
        
        if not self.canvas.original_image:
            messagebox.showwarning("No Image", "Please load an image to align.")
            return
        
        try:
            # Show progress
            messagebox.showinfo(
                "Aligning",
                "Aligning image to reference...\nThis may take a few seconds."
            )
            
            # Perform alignment
            aligned_image, info = self.alignment_manager.align_image(self.canvas.original_image)
            
            if info['success']:
                # Replace current image with aligned version
                self.canvas.load_image(aligned_image)
                
                # Update image dimensions display
                width, height = aligned_image.size
                self.control_panel.update_image_dimensions(width, height)
                
                # Update current file marker to indicate alignment
                if self.current_file:
                    self.root.title(f"StampZ - {os.path.basename(self.current_file)} [ALIGNED]")
                
                auto_crop_note = "\n(Auto-cropped and aligned)" if self.alignment_manager.is_auto_crop_enabled() else ""
                messagebox.showinfo(
                    "Alignment Successful",
                    f"✓ Image aligned successfully!{auto_crop_note}\n\n"
                    f"{info['message']}\n\n"
                    f"The image is now registered to the reference template.\n"
                    f"Aligned to: {aligned_image.size[0]}×{aligned_image.size[1]} pixels\n\n"
                    f"You can apply the same sampling markers."
                )
            else:
                messagebox.showerror(
                    "Alignment Failed",
                    f"Could not align image:\n\n{info['message']}\n\n"
                    f"This may happen if the images are too different or\n"
                    f"if the stamp design doesn't match the reference."
                )
        except Exception as e:
            messagebox.showerror("Error", f"Alignment error: {str(e)}")
    
    def save_alignment_reference(self, parent=None):
        """Save and activate a validated reference template."""
        from tkinter import filedialog

        parent = parent or self.root

        if not self.alignment_manager.has_reference():
            messagebox.showwarning(
                "No Reference",
                "No reference template to save.",
                parent=parent
            )
            return False

        try:
            filepath = filedialog.asksaveasfilename(
                parent=parent,
                title="Save Reference Template",
                defaultextension=".pkl",
                filetypes=[
                    ("Reference Template", "*.pkl"),
                    ("All Files", "*.*")
                ]
            )

            if not filepath:
                return False

            if not self.alignment_manager.save_reference(filepath):
                messagebox.showerror(
                    "Error",
                    "Failed to save reference template.",
                    parent=parent
                )
                return False

            # Preserve the engine's existing provenance validation.
            if not self.alignment_manager.load_reference(filepath):
                messagebox.showerror(
                    "Activation Failed",
                    "The reference was saved but could not be activated.",
                    parent=parent
                )
                return False

            self.root.title(
                f"StampZ - [Reference: {os.path.basename(filepath)}]"
            )

            return True

        except Exception as e:
            messagebox.showerror(
                "Error",
                f"Failed to save and activate reference: {e}",
                parent=parent
            )
            return False

    def load_alignment_reference(self, parent=None):
        """Load and activate an existing reference template."""
        from tkinter import filedialog

        parent = parent or self.root

        try:
            filepath = filedialog.askopenfilename(
                parent=parent,
                title="Load Reference Template",
                filetypes=[
                    ("Reference Template", "*.pkl"),
                    ("All Files", "*.*")
                ]
            )

            if not filepath:
                return False

            if not self.alignment_manager.load_reference(filepath):
                self.root.title("StampZ")
                messagebox.showerror(
                    "Error",
                    "Failed to load reference template.",
                    parent=parent
                )
                return False

            self.root.title(
                f"StampZ - [Reference: {os.path.basename(filepath)}]"
            )

            return True

        except Exception as e:
            messagebox.showerror(
                "Error",
                f"Failed to load reference: {e}",
                parent=parent
            )
            return False

    def clear_alignment_reference(self, parent=None):
        """Clear the current reference without deleting its files."""
        parent = parent or self.root

        try:
            self.alignment_manager.clear_reference()

            current_file = getattr(self, "current_file", None)
            self.root.title(
                f"StampZ - {os.path.basename(current_file)}"
                if current_file else "StampZ"
            )

            return True

        except Exception as e:
            messagebox.showerror(
                "Error",
                f"Failed to clear reference: {e}",
                parent=parent
            )
            return False

    def bulk_align_images(self):
        """Open dialog for bulk image alignment."""
        try:
            from gui.bulk_alignment_dialog import BulkAlignmentDialog
            BulkAlignmentDialog(parent=self.root, alignment_manager=self.alignment_manager)
        except Exception as e:
            messagebox.showerror("Error", f"Failed to open bulk alignment dialog:\n\n{str(e)}")
