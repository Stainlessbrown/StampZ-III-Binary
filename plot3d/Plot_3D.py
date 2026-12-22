#!/usr/bin/env python3
import numpy as np
import matplotlib
matplotlib.use('TkAgg')
import matplotlib.pyplot as plt
plt.rcParams["font.family"] = "sans-serif"
plt.rcParams["font.sans-serif"] = ["Arial", "DejaVu Sans", "Helvetica", "Calibri"]
plt.rcParams['axes.labelsize'] = 14
plt.rcParams['axes.titlesize'] = 14
from matplotlib.backends.backend_tkagg import NavigationToolbar2Tk, FigureCanvasTkAgg
from matplotlib import ticker
import tkinter as tk
from tkinter import ttk, messagebox
import subprocess
import sys
import pandas as pd
import platform
import threading
import os
# Optional seaborn import for styling
# Background color options for 3D plot pane:
# - 'white': Clean white background for high contrast
# - 'light_grey': Light grey (default seaborn whitegrid style)
# - 'light_blue': Light blue for softer contrast
# - 'light_yellow': Light yellow/cream for warm contrast
BG_COLOR_PANE = 'white'  # Change this to customize the plotted area background

try:
    import seaborn as sns
    sns.set_style("whitegrid", {'axes.grid': False})
    HAS_SEABORN = True
except ImportError:
    print("Warning: seaborn not available. Using default matplotlib styling.")
    HAS_SEABORN = False

from .logging_setup import setup_logging
from .template_selector import TemplateSelector
from .data_processor import load_data
from .plot_utils import (calculate_aspect_ratios, calculate_default_ranges, set_axis_labels)
from .axis_controls import AxisControls, create_button_frame
from .rotation_controls import RotationControls
from .highlight_manager import HighlightManager
from .k_means_manager import KmeansManager
from .trendline_manager import TrendlineManager
from .delta_e_manager import DeltaEManager
from .pairwise_delta_e import PairwiseDeltaEManager
from .sphere_manager import SphereManager
from .ellipsoid_manager import EllipsoidManager
from .reference_point_calculator import ReferencePointCalculator
from .group_display_manager import GroupDisplayManager
from .zoom_controls import ZoomControls
from .marker_scale import register_data_marker, apply_marker_scale
from gui.collapsible_controls import CollapsibleSection
from logging import getLogger
# Initialize logging
setup_logging()

class PlotCanvas(FigureCanvasTkAgg):
    """Apply view-relative display aids immediately before each canvas draw."""

    def draw(self):
        callback = getattr(self, "before_draw", None)
        if callback is not None:
            callback()
        super().draw()


class Plot3DApp:
    # Dictionary of marker sizes for different marker types
    # Sizes reduced to better show gaps between points and ΔE sphere boundaries
    MARKER_SIZES = {
        '.': 12,  # Dot - smaller for precise positioning
        'o': 15,  # Circle - reduced from 25
        '*': 35,  # Star - reduced from 60
        '^': 25,  # Triangle up - reduced from 40
        '<': 25,  # Triangle left - reduced from 40
        '>': 25,  # Triangle right - reduced from 40
        'v': 25,  # Triangle down - reduced from 40
        's': 25,  # Square - reduced from 40
        'D': 25,  # Diamond - reduced from 40
        '+': 30,  # Plus - reduced from 50
        'x': 25,  # Cross - reduced from 40
    }
    
    def __init__(self, parent=None, data_path=None, dataframe=None, worksheet_update_callback=None, label_type='LAB', sheet_name=None):
        """Initialize the Plot3DApp
        
        Args:
            parent: Parent tkinter window (if integrating with another app)
            data_path: Optional path to data file (skip file dialog)
            dataframe: Optional DataFrame for direct integration (no file needed)
            worksheet_update_callback: Optional callback to update parent worksheet with changes
            label_type: Type of axis labels - 'LAB' (L*a*b*), 'RGB', or 'CMY'
            sheet_name: Optional sheet name for multi-sheet files (ODS/XLSX)
        """
        self._refresh_in_progress = False
        self._marker_scale_percent = 100.0
        self.axis_range_changed = False  # Flag to track when axis ranges change
        self.label_type = label_type  # Store label type
        self.use_rgb = (label_type in ['RGB', 'CMY'])  # Set for compatibility with existing code
        print(f"DEBUG: Plot_3D initialized with label_type={label_type}")
        self.highlight_manager = None
        self.group_display_manager = None  # Will be initialized in _init_ui
        self.file_opener_state = {"attempted": False, "completed": False, "error": None}
        self.file_opener_state = {"attempted": False, "completed": False, "error": None}
        self.trendline_manager = TrendlineManager()
        self.show_trendline = None  # Will be initialized in _init_ui
        self.current_ax = None  # Store reference to current axes for direct rotation
        self.show_trendline = None  # Will
        
        # Store the worksheet update callback for bidirectional data flow
        self.worksheet_update_callback = worksheet_update_callback
        
        # Detect realtime mode (when DataFrame is provided with callback)
        self.is_realtime_mode = (dataframe is not None and worksheet_update_callback is not None)
        
        # Handle data source - DataFrame, file path, or file dialog
        if dataframe is not None:
            # Direct DataFrame integration (no file needed!)
            self.df = dataframe
            self.file_path = None  # No file path needed
            print(f"Using provided DataFrame with {len(dataframe)} rows - no external file required!")
        elif data_path:
            # Use provided data path (file-based mode)
            self.file_path = data_path
            self.sheet_name = sheet_name  # Store sheet name if provided
            print(f"Using provided data path: {self.file_path}")
            if self.sheet_name:
                print(f"Using provided sheet name: {self.sheet_name}")
        else:
            # Get file path from template selector (standalone mode)
            try:
                print("Opening template selector dialog...")
                
                # Check if we're in embedded mode (has parent) - if so, show warning
                if parent is not None:
                    messagebox.showinfo(
                        "File Selection Required",
                        "Please select a data file to analyze in 3D.\n\n"
                        "Supported formats: .ods (OpenDocument Spreadsheet)"
                    )
                
                template_selector = TemplateSelector(parent=parent)
                
                # Check if template_selector has the file_path attribute
                if template_selector is None or not hasattr(template_selector, 'file_path'):
                    print("No file selected or invalid template selector")
                    if parent is None:  # Only exit in standalone mode
                        sys.exit(0)
                    else:
                        return  # Just return in embedded mode
                    
                # Get the file path with proper null checking
                self.file_path = template_selector.file_path if template_selector.file_path else None
                
                # Get sheet name from template selector if available (for multi-sheet files)
                self.sheet_name = None
                print(f"DEBUG: Checking for sheet_name on template_selector")
                print(f"DEBUG: hasattr(template_selector, 'sheet_name'): {hasattr(template_selector, 'sheet_name')}")
                if hasattr(template_selector, 'sheet_name'):
                    self.sheet_name = template_selector.sheet_name
                    print(f"DEBUG: Got sheet_name from template_selector: '{self.sheet_name}'")
                    if self.sheet_name:
                        print(f"Using sheet: {self.sheet_name}")
                else:
                    print(f"DEBUG: template_selector has NO sheet_name attribute")
                
                # Get label type from template selector if available (for external files)
                if hasattr(template_selector, 'label_type'):
                    label_type = template_selector.label_type
                    print(f"External file - using label type: {label_type}")
                
                # Check if file path is valid
                if self.file_path is None or not self.file_path:
                    print("No file path obtained from template selector")
                    if parent is None:  # Only exit in standalone mode
                        sys.exit(0)
                    else:
                        return  # Just return in embedded mode
                    
                print(f"Template selector provided file path: {self.file_path}")
                    
            except Exception as e:
                print(f"Error initializing template selector: {str(e)}")
                messagebox.showerror("Error", f"Failed to initialize template selector: {str(e)}")
                if parent is None:  # Only exit in standalone mode
                    sys.exit(1)
                else:
                    return  # Just return in embedded mode
        
        # Verify file exists before proceeding (only if using file-based mode)
        if self.file_path and not os.path.exists(self.file_path):
            print(f"Error: File does not exist: {self.file_path}")
            messagebox.showerror("File Not Found", f"The file {self.file_path} does not exist.")
            if parent is None:  # Only exit in standalone mode
                sys.exit(1)
            else:
                return  # Just return in embedded mode
            
        if self.file_path:
            print(f"Selected file: {self.file_path}")

        # Open the file in LibreOffice so the user can view/edit the raw
        # spreadsheet alongside the 3D plot.
        # NOTE: If you need to run K-means / K-medoids and save back to this
        # file, close the ODS in LibreOffice first to release its write lock.
        if self.file_path:
            try:
                print(f"Opening selected file: {self.file_path}")
                if not self._open_file_immediate(self.file_path):
                    print("Warning: Could not open file immediately")
            except Exception as e:
                print(f"Warning: Failed to open file: {str(e)}")
        else:
            print("Using DataFrame mode - no file to open")
    
        # Create main window - either standalone or as child window
        # Build descriptive window title including sheet name when available
        sheet_label = getattr(self, 'sheet_name', None)
        if sheet_label:
            standalone_title = f"Plot 3D App — {sheet_label}"
            embedded_title = f"3D Color Space Analysis — {sheet_label}"
        else:
            standalone_title = "Plot 3D App"
            embedded_title = "3D Color Space Analysis"
        
        if parent is None:
            # Standalone mode - create root window
            self.root = tk.Tk()
            self.root.title(standalone_title)
            self.is_embedded = False
        else:
            # Embedded mode - create child window
            self.root = tk.Toplevel(parent)
            self.root.title(embedded_title)
            # NOTE: On macOS, transient() can cause window disappearing issues when moved
            # Use a more stable approach for window management
            if platform.system() == 'Darwin':
                # On macOS, don't use transient - just ensure proper window attributes
                self.root.attributes('-topmost', False)  # Don't force always on top
                # Store parent reference for cleanup but don't make transient
                self._parent_window = parent
            else:
                # On other platforms, transient works better
                self.root.transient(parent)
            # NOTE: Removed grab_set() to allow non-modal operation so StampZ remains interactive
            self.is_embedded = True
            
        # Common window configuration
        self.root.resizable(True, True)
        
        # Calculate appropriate window size based on screen dimensions
        self._configure_window_geometry()
        
        # Configure main window grid
        self.root.grid_rowconfigure(0, weight=1)
        self.root.grid_columnconfigure(0, weight=1)
        
        # Load initial data (only if not already provided as DataFrame)
        if not hasattr(self, 'df') or self.df is None:
            # Pass sheet_name if available (from template selector)
            sheet_name = getattr(self, 'sheet_name', None)
            self.df = load_data(self.file_path, sheet_name=sheet_name)
            if self.df is None:
                messagebox.showerror("Error", "Failed to load data")
                sys.exit(1)
        else:
            print(f"Using provided DataFrame with {len(self.df)} rows")
            print(f"DEBUG: DataFrame columns: {list(self.df.columns)}")
            # If DataFrame was provided directly, ensure it has required columns for Plot3D
            from .data_processor import process_dataframe
            self.df = process_dataframe(self.df)
            
            # CRITICAL: Check if process_dataframe returned None (failure)
            if self.df is None:
                print("ERROR: process_dataframe returned None - DataFrame processing failed!")
                messagebox.showerror(
                    "Data Processing Error", 
                    "Failed to process DataFrame for plotting.\n\n"
                    "Please check the console output for details."
                )
                if parent is None:
                    sys.exit(1)
                else:
                    return
            else:
                print(f"DEBUG: Processed DataFrame has {len(self.df)} rows")
                print(f"DEBUG: valid_data count: {self.df['valid_data'].sum() if 'valid_data' in self.df.columns else 'N/A'}")
                print(f"DEBUG: trendline_valid count: {self.df['trendline_valid'].sum() if 'trendline_valid' in self.df.columns else 'N/A'}")
            
        # Initialize variables first
        self._init_variables()
        
        # Define callback for K-means manager to update main DataFrame
        def on_kmeans_update(updated_df):
            self.df = updated_df
            
            # IMPORTANT: Update Delta E manager with the new data that includes centroids
            if hasattr(self, 'delta_e_manager') and self.delta_e_manager:
                print("DEBUG: Updating Delta E manager with new centroid data")
                self.delta_e_manager.load_data(updated_df)
            
            # Update Pairwise ΔE manager too
            if hasattr(self, 'pairwise_delta_e_manager') and self.pairwise_delta_e_manager:
                self.pairwise_delta_e_manager.load_data(updated_df)
                self.pairwise_delta_e_manager._refresh_cluster_list()
            
            self.refresh_plot()
            
            # Also update the parent worksheet if callback is provided
            if self.worksheet_update_callback:
                try:
                    # Check if row selection info is available from K-means manager
                    start_row = getattr(on_kmeans_update, '_kmeans_start_row', None)
                    end_row = getattr(on_kmeans_update, '_kmeans_end_row', None)
                    
                    if start_row is not None and end_row is not None:
                        # Pass row selection info to worksheet callback
                        if hasattr(self.worksheet_update_callback, '__code__') and self.worksheet_update_callback.__code__.co_argcount > 2:
                            self.worksheet_update_callback(updated_df, start_row, end_row)
                        else:
                            self.worksheet_update_callback(updated_df)
                    else:
                        self.worksheet_update_callback(updated_df)
                    print(f"Successfully updated parent worksheet with {len(updated_df)} rows")
                except Exception as e:
                    print(f"Warning: Failed to update parent worksheet: {e}")
        
        # Initialize K-means manager with data and file path (if available)
        self.kmeans_manager = KmeansManager(on_data_update=on_kmeans_update)
        if self.file_path:  # Only set file path if we're in file-based mode
            self.kmeans_manager.set_file_path(self.file_path)
            # Also set sheet name for multi-sheet files
            sheet_name = getattr(self, 'sheet_name', None)
            if sheet_name:
                self.kmeans_manager.set_sheet_name(sheet_name)
        self.kmeans_manager.load_data(self.df)
        
        # Initialize Delta E manager with the same callback and color space info
        self.delta_e_manager = DeltaEManager(on_data_update=on_kmeans_update, color_space=self.label_type)
        if self.file_path:  # Only set file path if we're in file-based mode
            self.delta_e_manager.set_file_path(self.file_path)
            # Also set sheet name for multi-sheet files
            sheet_name = getattr(self, 'sheet_name', None)
            if sheet_name:
                self.delta_e_manager.set_sheet_name(sheet_name)
        self.delta_e_manager.load_data(self.df)
        
        # Initialize Pairwise ΔE manager with same settings
        self.pairwise_delta_e_manager = PairwiseDeltaEManager(color_space=self.label_type)
        if self.file_path:
            self.pairwise_delta_e_manager.set_file_path(self.file_path)
            sheet_name = getattr(self, 'sheet_name', None)
            if sheet_name:
                self.pairwise_delta_e_manager.set_sheet_name(sheet_name)
        self.pairwise_delta_e_manager.load_data(self.df)
        
        # Initialize logger for custom delta E calculator
        logger = getLogger(__name__)
        
        # Initialize Custom Delta E calculator
        self.custom_delta_e_calculator = ReferencePointCalculator(logger=logger)
        if self.file_path:  # Only set file path if we're in file-based mode
            self.custom_delta_e_calculator.set_file_path(self.file_path)
            sheet_name = getattr(self, 'sheet_name', None)
            if sheet_name:
                self.custom_delta_e_calculator.set_sheet_name(sheet_name)
        self.custom_delta_e_calculator.load_data(self.df)
        
        # Create figure AFTER data is loaded and BEFORE UI creation
        print("Creating initial figure...")
        # Larger figure size for better display on modern monitors (14x10 inches)
        self.fig = plt.figure(figsize=(14, 10))
        if not self.fig:
            messagebox.showerror("Error", "Failed to create figure")
            sys.exit(1)
        
        # Create UI components (which will use the figure)
        print("Initializing UI components...")
        self._init_ui()
        
        # Window size already set in _configure_window_geometry()
        
        # Create initial plot
        self.refresh_plot()
        
        # Configure window protocol first
        self.root.protocol("WM_DELETE_WINDOW", self.cleanup_and_exit)
        
        # Schedule delayed file opening only as a backup
        # in case the immediate opening failed
        # Focus on the main window
        self.root.focus_force()
        
        # Start main loop only in standalone mode
        if not self.is_embedded:
            print("Starting standalone mainloop...")
            self.root.mainloop()
        else:
            print("Embedded mode - not starting mainloop (parent app handles this)")
    
    def refresh_plot(self):
        """Refresh the plot with current data"""
        try:
            # Prevent multiple refresh operations
            if hasattr(self, '_refresh_in_progress') and self._refresh_in_progress:
                print("Refresh already in progress, skipping...")
                return
            self._refresh_in_progress = True
            
            # Load and process data (only if in file-based mode)
            if self.file_path:
                sheet_name = getattr(self, 'sheet_name', None)
                self.df = load_data(self.file_path, sheet_name=sheet_name)
                if self.df is None:
                    self._refresh_in_progress = False
                    return
            else:
                # In DataFrame mode, data is already loaded - just ensure it's valid
                if self.df is None or len(self.df) == 0:
                    print("No data available for plotting")
                    self._refresh_in_progress = False
                    return
            
            # ===== CYLINDRICAL L*C*h* MODE BRANCH =====
            if self._cylindrical_mode:
                try:
                    self._refresh_plot_cylindrical()
                finally:
                    self._refresh_in_progress = False
                return
            
            # ===== 2D MODE BRANCH =====
            # If the "Use 2D Plot" toggle is on and a plane view is selected,
            # delegate to the dedicated 2D renderer and skip all 3D code.
            if self._is_2d_mode():
                try:
                    self._refresh_plot_2d()
                finally:
                    self._refresh_in_progress = False
                return
            
            # Store current view angles and zoom level before clearing
            current_elev = None
            current_azim = None
            current_roll = None
            current_xlim = None
            current_ylim = None
            current_zlim = None
            
            if hasattr(self, 'fig') and hasattr(self.fig, 'axes') and len(self.fig.axes) > 0:
                try:
                    current_ax = self.fig.axes[0]  # Get the first (and likely only) axes
                    # Store rotation angles
                    if hasattr(current_ax, 'elev'):
                        current_elev = current_ax.elev
                    if hasattr(current_ax, 'azim'):
                        current_azim = current_ax.azim
                    if hasattr(current_ax, 'roll'):  # Only in newer matplotlib versions
                        current_roll = current_ax.roll
                        
                    # Store zoom level (axis limits)
                    current_xlim = current_ax.get_xlim()
                    current_ylim = current_ax.get_ylim()
                    current_zlim = current_ax.get_zlim()
                    print(f"Stored current zoom levels: X={current_xlim}, Y={current_ylim}, Z={current_zlim}")
                except Exception as e:
                    print(f"Warning: Could not retrieve current view state: {e}")
            
            # Properly clean up existing artists to prevent "cannot remove artist" errors
            try:
                for ax in self.fig.axes:
                    try:
                        # Clear existing collections (scatter plots, etc.)
                        for collection in ax.collections[:]:
                            try:
                                collection.remove()
                            except Exception as e:
                                print(f"Warning: Could not remove collection: {e}")
                        
                        # Clear existing lines
                        for line in ax.lines[:]:
                            try:
                                line.remove()
                            except Exception as e:
                                print(f"Warning: Could not remove line: {e}")
                                
                        # Clear text objects
                        for text in ax.texts[:]:
                            try:
                                text.remove()
                            except Exception as e:
                                print(f"Warning: Could not remove text: {e}")
                    except Exception as inner_e:
                        print(f"Warning: Error cleaning up axis artists: {inner_e}")
            except Exception as outer_e:
                print(f"Warning: Error in axes cleanup: {outer_e}")
            
            # Clear the current figure with proper error handling
            try:
                plt.clf()  # Clear current figure
                self.fig.clear()
            except Exception as e:
                print(f"Warning: Error clearing figure: {e}")
                # If clearing fails, create a new figure with larger size
                self.fig = plt.figure(figsize=(14, 10))
                self.canvas.figure = self.fig
            
            # Create 3D subplot and maximize plot area
            ax = self.fig.add_subplot(111, projection='3d')
            
            # Aggressively minimize all margins to maximize plot area usage
            self.fig.subplots_adjust(left=0.0, right=1.0, bottom=0.0, top=1.0)
            
            # Force axes position to fill entire figure
            ax.set_position([0, 0, 1, 1])
            
            # Disable automatic margins on 3D axes
            try:
                ax.margins(0, 0, 0)  # Set x, y, z margins to zero
            except:
                pass
            
            # Adjust 3D projection to make the plot larger in the window
            # Lower dist value = larger plot (default is 10, minimum ~4 before clipping)
            # This significantly increases the wireframe box size in the window
            try:
                ax.dist = 4.5  # Aggressive reduction to maximize wireframe visibility
                print(f"Set projection distance to {ax.dist} for maximum wireframe size")
            except AttributeError:
                print("Note: Unable to adjust projection distance (older matplotlib version)")
            
            # Disable auto-scaling margins
            try:
                ax.autoscale(enable=False)
            except:
                pass
            
            # Store reference to current axes for direct rotation
            self.current_ax = ax
            
            # Apply background color to the 3D plot pane
            ax.xaxis.pane.set_facecolor(BG_COLOR_PANE)
            ax.yaxis.pane.set_facecolor(BG_COLOR_PANE)
            ax.zaxis.pane.set_facecolor(BG_COLOR_PANE)
            
            # Update zoom controls with new axes reference if available
            if hasattr(self, 'zoom_controls') and self.zoom_controls:
                self.zoom_controls.update_axes_reference(ax)
            
            # Use the applied range settings, or the actual pre-refresh axes limits.
            if self.axis_range_changed or current_xlim is None or current_ylim is None or current_zlim is None:
                for axis, setter in zip("xyz", (ax.set_xlim, ax.set_ylim, ax.set_zlim)):
                    try:
                        lo = float(self.axis_vars[f'{axis}_min'].get())
                        hi = float(self.axis_vars[f'{axis}_max'].get())
                        if not np.isfinite([lo, hi]).all() or lo >= hi:
                            lo, hi = 0.0, 1.0
                    except (ValueError, tk.TclError):
                        lo, hi = 0.0, 1.0
                    setter(lo, hi)
                self.axis_range_changed = False
            else:
                ax.set_xlim(current_xlim)
                ax.set_ylim(current_ylim)
                ax.set_zlim(current_zlim)
            self._apply_cartesian_aspect(ax)
            if hasattr(self, 'zoom_controls') and self.zoom_controls:
                self.zoom_controls.update_current_limits()
            print("Applying rotation values to plot")
            # Preserve actual mouse-driven orientation before consulting controls.
            if current_elev is not None and current_azim is not None:
                ax.view_init(elev=current_elev, azim=current_azim, roll=current_roll or 0)
            elif hasattr(self, 'rotation_controls'):
                try:
                    elev = self.rotation_controls.elevation
                    azim = self.rotation_controls.azimuth
                    roll = self.rotation_controls.roll
                    print(f"Using rotation control values: elev={elev}, azim={azim}, roll={roll}")
                    
                    # Handle roll parameter depending on matplotlib version
                    try:
                        ax.view_init(elev=elev, azim=azim, roll=roll)
                    except TypeError:
                        # Older matplotlib versions don't support roll
                        ax.view_init(elev=elev, azim=azim)
                        print("Note: Roll parameter not supported in this matplotlib version")
                except Exception as e:
                    print(f"Error applying rotation from controls: {e}")
                    # Use cached values as fallback
                    if current_elev is not None and current_azim is not None:
                        try:
                            if current_roll is not None:
                                ax.view_init(elev=current_elev, azim=current_azim, roll=current_roll)
                            else:
                                ax.view_init(elev=current_elev, azim=current_azim)
                            print(f"Using cached rotation values: elev={current_elev}, azim={current_azim}, roll={current_roll}")
                        except Exception as e2:
                            print(f"Error applying cached rotation: {e2}")
                            # Last resort: Set default rotation
                            ax.view_init(elev=30, azim=-60)
                            print("Falling back to default rotation")
            # Second priority: Use cached values from the previous view
            elif current_elev is not None and current_azim is not None:
                try:
                    if current_roll is not None:
                        ax.view_init(elev=current_elev, azim=current_azim, roll=current_roll)
                    else:
                        ax.view_init(elev=current_elev, azim=current_azim)
                    print(f"Using cached rotation values: elev={current_elev}, azim={current_azim}, roll={current_roll}")
                except Exception as e:
                    print(f"Error applying cached rotation: {e}")
                    # Last resort: Set default rotation
                    ax.view_init(elev=30, azim=-60)
                    print("Falling back to default rotation")
            else:
                # Last resort: Set default rotation
                ax.view_init(elev=30, azim=-60)
                print("Using default rotation")
            # Draw data points with appropriate markers
                
            # Get visibility mask first with error handling
            visible_mask = pd.Series(True, index=self.df.index)  # Default to all visible
            if hasattr(self, 'group_display_manager') and self.group_display_manager:
                try:
                    visible_mask = self.group_display_manager.get_visible_mask()
                    print(f"Got visibility mask with {visible_mask.sum()} visible points out of {len(visible_mask)}")
                except Exception as e:
                    print(f"Error getting visibility mask: {e}")
                    print(f"Using default all-visible mask")
                    visible_mask = pd.Series(True, index=self.df.index)

            # Only plot points that should be visible with additional safety check
            try:
                # Ensure mask index aligns with DataFrame index
                if not visible_mask.index.equals(self.df.index):
                    print(f"Warning: Visibility mask index mismatch, realigning...")
                    print(f"DataFrame index: {list(self.df.index)[:10]}... (len={len(self.df.index)})")
                    print(f"Mask index: {list(visible_mask.index)[:10]}... (len={len(visible_mask.index)})")
                    # Create a new aligned mask
                    aligned_mask = pd.Series(True, index=self.df.index)  # Default to show all
                    visible_mask = aligned_mask
                
                visible_df = self.df[visible_mask]
                print(f"Successfully created visible DataFrame with {len(visible_df)} rows")
            except Exception as e:
                print(f"Error filtering DataFrame with visibility mask: {e}")
                print(f"Using complete DataFrame as fallback")
                visible_df = self.df  # Use all data as fallback
            print("Plotting points with specific markers...")
            for idx, row in visible_df.iterrows():
                data_id = row.get('DataID', f'Row {idx}')
                
                # Log centroid identification (for debugging only)
                if 'Cluster' in row and pd.notna(row.get('Cluster')):
                    if pd.notna(row.get('Centroid_X')) and pd.notna(row.get('Centroid_Y')) and pd.notna(row.get('Centroid_Z')):
                        print(f"Point {data_id}: Identified as centroid for cluster {row.get('Cluster')}")
                
                # Validate marker to prevent 'nan' errors
                marker = row['Marker'] if pd.notna(row['Marker']) else 'o'
                color = row['Color'] if pd.notna(row['Color']) else 'blue'
                
                # Check if this point has ∆E value - log but don't let it affect marker
                delta_e = row.get('∆E', 'N/A')
                print(f"Point {data_id}: Plotting with marker '{marker}', color '{color}', ΔE: {delta_e}")
                
                # Get marker-specific size from dictionary
                marker_size = self.MARKER_SIZES.get(marker, 25)
                if idx == visible_df.index[0]:  # Debug: print first point's marker size
                    print(f"DEBUG: Using marker size {marker_size} for marker '{marker}' (MARKER_SIZES={self.MARKER_SIZES})")

                # Special handling for line-type markers (x and +)
                if marker in ['x', '+']:
                    # Use plot for line markers instead of scatter
                    artist, = ax.plot(
                        [row['Xnorm']], 
                        [row['Ynorm']], 
                        [row['Znorm']],
                        color=color,
                        marker=marker,
                        markersize=np.sqrt(marker_size),  # Convert scatter size to markersize
                        linestyle='none',  # Only show markers, no connecting lines
                        label=data_id,
                        zorder=20,  # Higher zorder to ensure visibility
                        clip_on=False  # Prevent clipping
                    )
                else:
                    # Original scatter plot for other markers
                    artist = ax.scatter(
                        row['Xnorm'], 
                        row['Ynorm'], 
                        row['Znorm'],
                        c=color,
                        marker=marker,  # Use original marker value
                        s=marker_size,  # Use marker-specific size
                        label=data_id,
                        zorder=10,  # Ensure points are always on top
                        edgecolors='none',  # No edges for filled markers
                        linewidths=0  # No line width
                    )
                register_data_marker(
                    artist, marker_size, self._marker_scale_percent,
                    depth_position=(row['Xnorm'], row['Ynorm'], row['Znorm']))
            # Group visibility is now handled at the beginning of plotting
            # No need for duplicate code here
            
            set_axis_labels(ax, using_rgb=self.use_rgb, label_type=self.label_type)
            
            # Apply tick label visibility settings from axis controls
            if hasattr(self, 'axis_controls'):
                try:
                    # Get visibility settings from axis controls
                    x_tick_visible = self.axis_controls.x_tick_visible.get()
                    y_tick_visible = self.axis_controls.y_tick_visible.get()
                    z_tick_visible = self.axis_controls.z_tick_visible.get()
                    
                    # Apply visibility settings to tick labels while preserving axis labels
                    if not x_tick_visible:
                        ax.xaxis.set_ticklabels([])
                    if not y_tick_visible:
                        ax.yaxis.set_ticklabels([])
                    if not z_tick_visible:
                        ax.zaxis.set_ticklabels([])
                        
                    print(f"Applied tick label visibility: X={x_tick_visible}, Y={y_tick_visible}, Z={z_tick_visible}")
                except Exception as e:
                    print(f"Error applying tick label visibility: {e}")
            
            # Update sphere manager references and render spheres
            # Update sphere manager references and render spheres
            self.sphere_manager.update_references(ax, self.canvas, self.df)
            self._update_sphere_toggles()  # Update sphere visibility toggles
            if self.show_spheres_layer.get():
                self.sphere_manager.render_spheres()
            else:
                self.sphere_manager.clear_spheres()
            # Update + render ellipsoids (additive layer; does not affect spheres or scatter)
            try:
                if hasattr(self, 'ellipsoid_manager') and self.ellipsoid_manager is not None:
                    self.ellipsoid_manager.update_references(ax, self.canvas, self.df)
                    if hasattr(self, '_update_ellipsoid_toggles'):
                        self._update_ellipsoid_toggles()
                    self.ellipsoid_manager.render()
            except Exception as _ell_e:
                print(f"Warning: ellipsoid render failed: {_ell_e}")
            # Draw any pinned DataID labels on top of the 3D scatter
            self._draw_pinned_labels(ax)
            # Adjust layout and refresh
            self.fig.tight_layout()
            
            # Update highlight manager references
            if self.highlight_manager:
                self.highlight_manager.update_references(ax, self.df, self.use_rgb)
            
            # Update group display manager references
            if hasattr(self, 'group_display_manager') and self.group_display_manager:
                self.group_display_manager.update_references(self.df)
            
            # Handle trendline drawing if checkbox is checked
            # Handle trendline drawing if checkbox is checked
            if self.show_trendline.get():
                try:
                    print("Starting linear trendline calculation...")
                    # Only use valid data points for trendline calculation
                    # Specifically use trendline_valid flag to ensure only points with all three coordinates are used
                    valid_df = self.df[self.df['trendline_valid']].copy()
                    print(f"Found {len(valid_df)} valid points for trendline calculation")
                    
                    if len(valid_df) > 2:  # Need at least 3 points for a 3D trendline
                        self.trendline_manager.calculate_linear_regression(valid_df)
                        
                        # Get the fitted plane parameters
                        a, b, c = self.trendline_manager.get_line_equation()
                        print(f"Linear regression parameters: a={a}, b={b}, c={c}")
                        
                        # Calculate the centroid of the data
                        x_mean = valid_df['Xnorm'].mean()
                        y_mean = valid_df['Ynorm'].mean() 
                        z_mean = valid_df['Znorm'].mean()
                        print(f"Data centroid: ({x_mean}, {y_mean}, {z_mean})")
                        
                        # Get min/max values for plotting extent
                        x_values = valid_df['Xnorm'].values
                        y_values = valid_df['Ynorm'].values
                        
                        # Calculate the ranges
                        x_min, x_max = min(x_values), max(x_values)
                        y_min, y_max = min(y_values), max(y_values)
                        x_range = x_max - x_min
                        y_range = y_max - y_min
                        
                        # Find principal direction of data variance for line direction
                        # For a more representative line through the data
                        try:
                            from sklearn.decomposition import PCA
                            HAS_SKLEARN = True
                        except ImportError:
                            print("Warning: scikit-learn not available. Using fallback method for trendline direction.")
                            HAS_SKLEARN = False
                        
                        try:
                            # Try PCA approach first for better directional visualization
                            xy_data = np.vstack([x_values, y_values]).T
                            pca = PCA(n_components=1)
                            pca.fit(xy_data)
                            
                            # Get principal direction
                            direction = pca.components_[0]
                            print(f"Principal direction: {direction}")
                            
                            # Scale to create a line that spans the data extent
                            # Calculate appropriate scale based on data range
                            scale = max(x_range, y_range) * 1.5
                            
                            # Create points along this principal direction
                            t = np.linspace(-scale, scale, 100)
                            line_x = x_mean + direction[0] * t
                            line_y = y_mean + direction[1] * t
                            
                            # Calculate z from the plane equation z = ax + by + c
                            line_z = a * line_x + b * line_y + c
                            
                            print(f"Generated {len(line_x)} points for trendline visualization")
                        except Exception as pca_error:
                            print(f"PCA approach failed: {pca_error}. Using fallback method.")
                            # Fallback to simpler approach if PCA fails
                            # Extend ranges by 20% on each end
                            extended_x_min = x_min - 0.2 * x_range
                            extended_x_max = x_max + 0.2 * x_range
                            extended_y_min = y_min - 0.2 * y_range
                            extended_y_max = y_max + 0.2 * y_range
                            
                            # Create line passing through data centroid along both x and y directions
                            num_points = 100
                            t = np.linspace(-1, 1, num_points)
                            line_x = x_mean + t * x_range
                            line_y = y_mean + t * y_range
                            line_z = a * line_x + b * line_y + c
                        
                        # Plot the trendline as a continuous line
                        print("Plotting trendline...")
                        ax.plot3D(
                            line_x,
                            line_y,
                            line_z,
                            color=self.trendline_manager.get_color(),
                            linewidth=0.8,  # Thinner to avoid obscuring data points
                            label='Linear Trendline',
                            zorder=30  # Higher zorder to ensure it's visible above other elements
                        )
                    else:
                        # Not enough valid data points for trendline
                        print(f"Warning: Not enough valid data points for trendline calculation. Need at least 3, got {len(valid_df)}")
                    
                    # Get line equation parameters for display
                    eq_text = f"z = {a:.4f}x + {b:.4f}y + {c:.4f}"
                    ax.text2D(0.05, 0.95, eq_text, transform=ax.transAxes, 
                             fontsize=10, color='black', bbox=dict(facecolor='white', alpha=0.7))
                except Exception as e:
                    print(f"Error plotting trendline: {str(e)}")
            
            # Handle color-filtered trend lines
            colors = ['red', 'green', 'blue']
            color_vars = [self.show_red_trendline, self.show_green_trendline, self.show_blue_trendline]
            line_styles = ['--', '-.', ':']
            equation_y_positions = [0.85, 0.80, 0.75]  # Y positions for equations display
            
            for color, show_var, line_style, eq_y_pos in zip(colors, color_vars, line_styles, equation_y_positions):
                if show_var.get():
                    try:
                        print(f"Starting {color} trendline calculation...")
                        valid_df = self.df[self.df['trendline_valid']].copy()
                        
                        # Get color-filtered trend line points
                        points = self.trendline_manager.get_color_trendline_points(valid_df, color)
                        
                        if points is not None:
                            # Get equation parameters for display
                            equation = self.trendline_manager.get_color_line_equation(color)
                            
                            if equation is not None:
                                a, b, c = equation
                                print(f"{color.capitalize()} regression parameters: a={a}, b={b}, c={c}")
                                
                                # Use PCA approach for better line visualization (similar to main trendline)
                                color_df = valid_df[valid_df['Color'].str.lower() == color.lower()].copy()
                                color_clean = color_df.dropna(subset=['Xnorm', 'Ynorm', 'Znorm'])
                                
                                if len(color_clean) > 2:
                                    x_values = color_clean['Xnorm'].values
                                    y_values = color_clean['Ynorm'].values
                                    
                                    # Calculate centroid
                                    x_mean = color_clean['Xnorm'].mean()
                                    y_mean = color_clean['Ynorm'].mean()
                                    
                                    # Calculate ranges using ALL data points (like main trendline)
                                    all_data_df = valid_df  # This contains all points
                                    all_x_values = all_data_df['Xnorm'].values  
                                    all_y_values = all_data_df['Ynorm'].values
                                    all_x_min, all_x_max = min(all_x_values), max(all_x_values)
                                    all_y_min, all_y_max = min(all_y_values), max(all_y_values) 
                                    x_range = all_x_max - all_x_min  # Use ALL data range
                                    y_range = all_y_max - all_y_min  # Use ALL data range
                                    
                                    try:
                                        # Use PCA for better directional visualization
                                        try:
                                            from sklearn.decomposition import PCA
                                        except ImportError:
                                            print(f"Warning: scikit-learn not available for {color} trendline PCA. Using fallback.")
                                            raise Exception("sklearn not available")
                                        
                                        xy_data = np.vstack([x_values, y_values]).T
                                        pca = PCA(n_components=1)
                                        pca.fit(xy_data)
                                        
                                        direction = pca.components_[0]
                                        scale = max(x_range, y_range) * 1.5
                                        
                                        t = np.linspace(-scale, scale, 100)
                                        line_x = x_mean + direction[0] * t
                                        line_y = y_mean + direction[1] * t
                                        line_z = a * line_x + b * line_y + c
                                        
                                    except Exception as pca_error:
                                        print(f"PCA failed for {color}: {pca_error}. Using fallback.")
                                        # Fallback method
                                        num_points = 100
                                        t = np.linspace(-1, 1, num_points)
                                        line_x = x_mean + t * x_range
                                        line_y = y_mean + t * y_range
                                        line_z = a * line_x + b * line_y + c
                                    
                                    # Plot the color-filtered trendline
                                    ax.plot3D(
                                        line_x,
                                        line_y,
                                        line_z,
                                        color=color,
                                        linestyle=line_style,
                                        linewidth=1.0,
                                        alpha=0.8,
                                        label=f'{color.capitalize()} Trendline',
                                        zorder=25
                                    )
                                    
                                    # Display equation
                                    eq_text = f"{color[0].upper()}: z = {a:.4f}x + {b:.4f}y + {c:.4f}"
                                    ax.text2D(0.05, eq_y_pos, eq_text, transform=ax.transAxes,
                                             fontsize=9, color=color, 
                                             bbox=dict(facecolor='white', alpha=0.7))
                                else:
                                    print(f"Not enough {color} data points for trendline")
                            else:
                                print(f"No valid equation for {color} trendline")
                        else:
                            print(f"No valid points for {color} trendline")
                            
                    except Exception as e:
                        print(f"Error plotting {color} trendline: {str(e)}")
                
            # Handle polynomial surface drawing if checkbox is checked
            if self.show_polynomial.get():
                try:
                    print("Starting polynomial surface calculation...")
                    # Use trendline_valid flag to ensure only points with all three coordinates are used
                    valid_df = self.df[self.df['trendline_valid']].copy()
                    print(f"Found {len(valid_df)} valid points for polynomial calculation")
                    
                    # Need at least 6 points for a proper polynomial surface (one for each coefficient)
                    if len(valid_df) > 5:  
                        self.trendline_manager.calculate_polynomial_regression(valid_df)
                        
                        # Get the polynomial equation parameters for validation
                        a, b, c, d, e, f = self.trendline_manager.get_polynomial_equation()
                        print(f"Polynomial regression parameters: a={a}, b={b}, c={c}, d={d}, e={e}, f={f}")
                        
                        # Calculate adaptive grid size based on dataset size
                        # More points for smaller datasets, fewer for larger ones to maintain performance
                        num_data_points = len(valid_df)
                        if num_data_points < 20:
                            grid_size = 15  # Smaller grid for very small datasets
                        elif num_data_points < 50:
                            grid_size = 20  # Medium resolution for small datasets
                        elif num_data_points < 200:
                            grid_size = 15  # Lower resolution for medium datasets
                        else:
                            grid_size = 10  # Lowest resolution for large datasets
                        
                        print(f"Using grid size {grid_size} for polynomial surface")
                        
                        # Calculate the range of data for better surface boundaries
                        x_values = valid_df['Xnorm'].values
                        y_values = valid_df['Ynorm'].values
                        
                        x_min, x_max = min(x_values), max(x_values)
                        y_min, y_max = min(y_values), max(y_values)
                        
                        # Extend the range slightly to show a little beyond the data points
                        # but not too much to avoid extrapolation issues
                        x_range = x_max - x_min
                        y_range = y_max - y_min
                        
                        x_min -= 0.05 * x_range
                        x_max += 0.05 * x_range
                        y_min -= 0.05 * y_range
                        y_max += 0.05 * y_range
                        
                        # Get polynomial points for visualization with adaptive grid size
                        # Create custom grid ranges to avoid extrapolation issues
                        x = np.linspace(x_min, x_max, grid_size)
                        y = np.linspace(y_min, y_max, grid_size)
                        X, Y = np.meshgrid(x, y)
                        
                        # Calculate Z values using the polynomial equation
                        Z = (
                            a * X**2 +     # ax²
                            b * Y**2 +     # by²
                            c * X * Y +    # cxy
                            d * X +        # dx
                            e * Y +        # ey
                            f              # f
                        )
                        
                        points = {'x': X, 'y': Y, 'z': Z}
                        print(f"Generated polynomial surface with dimensions: {Z.shape}")
                        
                        try:
                            print("Plotting polynomial surface as wireframe...")
                            # Plot the polynomial surface as a wireframe
                            ax.plot_wireframe(
                                points['x'],
                                points['y'],
                                points['z'],
                                color=self.trendline_manager.get_polynomial_color(),
                                linewidth=0.5,  # Thinner lines to avoid obscuring data points
                                alpha=0.7,      # Slight transparency
                                label='Polynomial Surface',
                                rstride=1,      # Row stride for wireframe
                                cstride=1,      # Column stride for wireframe
                                zorder=20       # Ensure visibility above points
                            )
                            print("Successfully plotted polynomial surface wireframe")
                        except ValueError as wireframe_error:
                            print(f"Error plotting wireframe: {wireframe_error}")
                            # Fallback to scatter plot if wireframe fails
                            print("Falling back to scatter plot visualization for polynomial surface")
                            try:
                                # Flatten arrays for scatter plot
                                x_flat = points['x'].flatten()
                                y_flat = points['y'].flatten()
                                z_flat = points['z'].flatten()
                                print(f"Created {len(x_flat)} flattened points for scatter visualization")
                                
                                ax.scatter(
                                    x_flat, 
                                    y_flat, 
                                    z_flat,
                                    color=self.trendline_manager.get_polynomial_color(),
                                    s=2,  # Small point size
                                    alpha=0.7,
                                    label='Polynomial Surface (scatter fallback)',
                                    zorder=19  # Just below the primary trendline but above data points
                                )
                                print("Successfully plotted polynomial surface as scatter points")
                            except Exception as scatter_error:
                                print(f"Error in scatter fallback: {scatter_error}")
                                # Last resort - try another wireframe with different settings
                                try:
                                    ax.plot_wireframe(
                                        points['x'],
                                        points['y'],
                                        points['z'],
                                        color=self.trendline_manager.get_polynomial_color(),
                                        linewidth=0.5,     # Thinner lines to avoid obscuring data points
                                        alpha=0.8,         # Slightly reduced opacity but still clearly visible
                                        label='Polynomial Surface',
                                        rstride=1,         # Include all rows for complete visualization
                                        cstride=1,         # Include all columns
                                        zorder=25          # Ensure visibility above points
                                    )
                                    print("Successfully plotted fallback wireframe")
                                except Exception as last_error:
                                    print(f"All surface plotting methods failed: {last_error}")
                        except Exception as general_error:
                            print(f"Unexpected error in polynomial plotting: {general_error}")
                        
                        # Display the polynomial equation below the trendline equation
                        # Linear trendline is at 0.95, so position this at 0.90 (5% lower)
                        y_pos = 0.90  # Position below the linear trendline equation
                        eq_text = f"z = {a:.4f}x² + {b:.4f}y² + {c:.4f}xy + {d:.4f}x + {e:.4f}y + {f:.4f}"
                        ax.text2D(0.05, y_pos, eq_text, transform=ax.transAxes, 
                                 fontsize=10, color=self.trendline_manager.get_polynomial_color(), 
                                 bbox=dict(facecolor='white', alpha=0.7))
                except Exception as e:
                    print(f"Error plotting polynomial surface: {str(e)}")
            
            # Handle cubic surface drawing if checkbox is checked
            if self.show_cubic.get():
                try:
                    print("Starting cubic surface calculation...")
                    # Use trendline_valid flag to ensure only points with all three coordinates are used
                    valid_df = self.df[self.df['trendline_valid']].copy()
                    print(f"Found {len(valid_df)} valid points for cubic calculation")
                    
                    # Need at least 10 points for a proper cubic surface (one for each coefficient)
                    if len(valid_df) > 9:
                        self.trendline_manager.calculate_cubic_regression(valid_df)
                        
                        # Get the cubic equation parameters for validation
                        a, b, c, d, e, f, g, h, i, j = self.trendline_manager.get_cubic_equation()
                        print(f"Cubic regression parameters: a={a}, b={b}, c={c}, d={d}, e={e}, f={f}, g={g}, h={h}, i={i}, j={j}")
                        
                        # Calculate adaptive grid size based on dataset size
                        num_data_points = len(valid_df)
                        if num_data_points < 20:
                            grid_size = 15  # Smaller grid for very small datasets
                        elif num_data_points < 50:
                            grid_size = 20  # Medium resolution for small datasets
                        elif num_data_points < 200:
                            grid_size = 15  # Lower resolution for medium datasets
                        else:
                            grid_size = 10  # Lowest resolution for large datasets
                        
                        print(f"Using grid size {grid_size} for cubic surface")
                        
                        # Calculate the range of data for better surface boundaries
                        x_values = valid_df['Xnorm'].values
                        y_values = valid_df['Ynorm'].values
                        
                        x_min, x_max = min(x_values), max(x_values)
                        y_min, y_max = min(y_values), max(y_values)
                        
                        # Extend the range slightly to show a little beyond the data points
                        x_range = x_max - x_min
                        y_range = y_max - y_min
                        
                        x_min -= 0.05 * x_range
                        x_max += 0.05 * x_range
                        y_min -= 0.05 * y_range
                        y_max += 0.05 * y_range
                        
                        # Get cubic points for visualization with adaptive grid size
                        x = np.linspace(x_min, x_max, grid_size)
                        y = np.linspace(y_min, y_max, grid_size)
                        X, Y = np.meshgrid(x, y)
                        
                        # Calculate Z values using the cubic equation
                        # z = ax³ + by³ + cx²y + dxy² + ex² + fy² + gxy + hx + iy + j
                        Z = (
                            a * X**3 +          # ax³
                            b * Y**3 +          # by³
                            c * (X**2) * Y +    # cx²y
                            d * X * (Y**2) +    # dxy²
                            e * X**2 +          # ex²
                            f * Y**2 +          # fy²
                            g * X * Y +         # gxy
                            h * X +             # hx
                            i * Y +             # iy
                            j                   # j
                        )
                        
                        points = {'x': X, 'y': Y, 'z': Z}
                        print(f"Generated cubic surface with dimensions: {Z.shape}")
                        
                        try:
                            print("Plotting cubic surface as wireframe...")
                            # Plot the cubic surface as a wireframe
                            ax.plot_wireframe(
                                points['x'],
                                points['y'],
                                points['z'],
                                color=self.trendline_manager.get_cubic_color(),
                                linewidth=0.5,  # Thinner lines
                                alpha=0.7,      # Slight transparency
                                label='Cubic Surface',
                                rstride=1,      # Row stride for wireframe
                                cstride=1,      # Column stride for wireframe
                                zorder=18       # Below polynomial but above points
                            )
                            print("Successfully plotted cubic surface wireframe")
                        except ValueError as wireframe_error:
                            print(f"Error plotting cubic wireframe: {wireframe_error}")
                            # Fallback to scatter plot if wireframe fails
                            print("Falling back to scatter plot visualization for cubic surface")
                            try:
                                x_flat = points['x'].flatten()
                                y_flat = points['y'].flatten()
                                z_flat = points['z'].flatten()
                                print(f"Created {len(x_flat)} flattened points for cubic scatter visualization")
                                
                                ax.scatter(
                                    x_flat, 
                                    y_flat, 
                                    z_flat,
                                    color=self.trendline_manager.get_cubic_color(),
                                    s=2,  # Small point size
                                    alpha=0.7,
                                    label='Cubic Surface (scatter fallback)',
                                    zorder=17
                                )
                                print("Successfully plotted cubic surface as scatter points")
                            except Exception as scatter_error:
                                print(f"Error in cubic scatter fallback: {scatter_error}")
                        except Exception as general_error:
                            print(f"Unexpected error in cubic plotting: {general_error}")
                        
                        # Display the cubic equation below the polynomial equation
                        # Polynomial is at 0.90, so position this at 0.85 (5% lower)
                        y_pos = 0.85
                        # Simplified equation display due to length
                        eq_text = f"Cubic: z = {a:.3f}x³ + {b:.3f}y³ + {c:.3f}x²y + {d:.3f}xy² + ..."
                        ax.text2D(0.05, y_pos, eq_text, transform=ax.transAxes, 
                                 fontsize=9, color=self.trendline_manager.get_cubic_color(), 
                                 bbox=dict(facecolor='white', alpha=0.7))
                    else:
                        print(f"Not enough valid data points for cubic calculation. Need at least 10, got {len(valid_df)}")
                except Exception as e:
                    print(f"Error plotting cubic surface: {str(e)}")
            
            # Handle exponential curve drawing if checkbox is checked
            if self.show_exponential.get():
                try:
                    print("Starting exponential curve calculation...")
                    # Use trendline_valid flag to ensure only points with all three coordinates are used
                    valid_df = self.df[self.df['trendline_valid']].copy()
                    print(f"Found {len(valid_df)} valid points for exponential curve calculation")
                    
                    # Need at least 4 points for exponential curve
                    if len(valid_df) > 3:
                        self.trendline_manager.calculate_exponential_curve(valid_df)
                        
                        # Get curve points
                        curve_points = self.trendline_manager.get_exponential_curve_points(valid_df, num_points=100)
                        
                        if curve_points is not None:
                            print(f"Generated exponential curve with {len(curve_points['x'])} points")
                            
                            # Plot the exponential curve as a smooth line (not wireframe)
                            ax.plot3D(
                                curve_points['x'],
                                curve_points['y'],
                                curve_points['z'],
                                color=self.trendline_manager.get_exponential_color(),
                                linewidth=2.5,  # Thicker for visibility
                                alpha=0.9,
                                label='Exponential Curve',
                                zorder=35  # Above everything else for visibility
                            )
                            print("Successfully plotted exponential curve")
                            
                            # Display curve type on plot
                            y_pos = 0.80  # Position below cubic equation
                            if self.trendline_manager.exponential_params:
                                curve_type = self.trendline_manager.exponential_params.get('type', 'unknown')
                                if curve_type == 'power_law':
                                    params = self.trendline_manager.exponential_params
                                    a = params.get('a', 0)
                                    b = params.get('b', 0)
                                    eq_text = f"Exp Curve: z ≈ {a:.3f} * d^{b:.3f}"
                                else:
                                    eq_text = f"Exp Curve: {curve_type}"
                                
                                ax.text2D(0.05, y_pos, eq_text, transform=ax.transAxes, 
                                         fontsize=9, color=self.trendline_manager.get_exponential_color(), 
                                         bbox=dict(facecolor='white', alpha=0.7))
                        else:
                            print("Failed to generate exponential curve points")
                    else:
                        print(f"Not enough valid data points for exponential curve. Need at least 4, got {len(valid_df)}")
                except Exception as e:
                    print(f"Error plotting exponential curve: {str(e)}")
                    import traceback
                    traceback.print_exc()
            
            # Update the rotation controls with current view angles
            if hasattr(self, 'rotation_controls'):
                try:
                    print(f"DEBUG: matplotlib axes angles: elev={ax.elev}, azim={ax.azim}, roll={ax.roll if hasattr(ax, 'roll') else 0}")
                    self.rotation_controls.update_values(
                        ax.elev,
                        ax.azim,
                        ax.roll if hasattr(ax, 'roll') else 0
                    )
                except Exception as e:
                    print(f"Warning: Could not update rotation controls: {e}")
            
            # Redraw the canvas with proper error handling
            try:
                self.canvas.draw()
            except Exception as e:
                print(f"Error drawing canvas: {str(e)}")
                try:
                    # Fall back to draw_idle if draw fails
                    self.canvas.draw_idle()
                except Exception as e2:
                    print(f"Error in draw_idle fallback: {str(e2)}")
        except Exception as e:
            print(f"Error in refresh_plot: {str(e)}")
            import traceback
            traceback.print_exc()
        finally:
            # Always ensure the refresh lock is released
            self._refresh_in_progress = False
    
    def _apply_cartesian_aspect(self, ax):
        """Preserve normalized plot-space geometry unless stretch is requested."""
        from .view_geometry import aspect_limits
        mode = getattr(self.axis_controls, '_applied_aspect_mode', 'Cubic')
        limits, aspect = aspect_limits((ax.get_xlim(), ax.get_ylim(), ax.get_zlim()), mode)
        for setter, pair in zip((ax.set_xlim, ax.set_ylim, ax.set_zlim), limits):
            setter(pair)
        ax.set_box_aspect(aspect)

    def _sync_mouse_rotation(self, event=None):
        ax = self.current_ax
        if ax is not None and hasattr(ax, 'elev') and hasattr(self, 'rotation_controls'):
            self.rotation_controls.update_values(ax.elev, ax.azim, ax.roll)

    def _apply_rotation(self, elev=None, azim=None, roll=None):
        """Apply rotation directly to the current plot without full refresh"""
        if not hasattr(self, 'current_ax') or self.current_ax is None:
            print("No axes available for rotation")
            return False
        
        # In 2D mode, rotation doesn't apply – fall back to full refresh
        if self._is_2d_mode():
            return False
            
        try:
            # Get current values if not specified
            if elev is None and hasattr(self, 'rotation_controls'):
                elev = self.rotation_controls.elevation
            if azim is None and hasattr(self, 'rotation_controls'):
                azim = self.rotation_controls.azimuth
            if roll is None and hasattr(self, 'rotation_controls'):
                roll = self.rotation_controls.roll
                
            print(f"Directly applying rotation: elev={elev}, azim={azim}, roll={roll}")
            
            # Apply rotation
            try:
                self.current_ax.view_init(elev=elev, azim=azim, roll=roll)
            except TypeError:
                # Older matplotlib versions don't support roll
                self.current_ax.view_init(elev=elev, azim=azim)
                
            # Redraw the canvas - use draw_idle for better performance
            try:
                self.canvas.draw_idle()
            except Exception as e:
                print(f"Error in draw_idle: {e}")
                # Fall back to regular draw
                self.canvas.draw()
                
            return True
        except Exception as e:
            print(f"Error applying direct rotation: {e}")
    
    def _is_2d_mode(self):
        """Check if we should render in 2D mode.
        
        Returns True when the '2D Plot' toggle is checked AND a plane view is selected.
        """
        try:
            if (hasattr(self, 'rotation_controls') and
                self.rotation_controls is not None and
                self.rotation_controls.use_2d_view.get() and
                self.rotation_controls.current_plane is not None):
                return True
        except Exception:
            pass
        return False
    
    def _refresh_plot_2d(self):
        """Render the plot as a true 2D view for the currently selected plane.
        
        This eliminates 3D perspective projection so that points and spheres
        stay strictly within the axis frame.
        """
        plane = self.rotation_controls.current_plane
        print(f"\n=== 2D PLOT REFRESH for plane '{plane}' ===")
        
        # --- Coordinate mapping ---------------------------------------------------
        # Each plane selects two of the three normalized axes.
        # 'h' = horizontal axis column, 'v' = vertical axis column
        label_sets = {
            'LAB': {'x': 'L*', 'y': 'a*', 'z': 'b*'},
            'RGB': {'x': 'R', 'y': 'G', 'z': 'B'},
            'CMY': {'x': 'C', 'y': 'M', 'z': 'Y'},
        }
        labels = label_sets.get(self.label_type, label_sets['LAB'])
        
        plane_config = {
            'xy': {'h_col': 'Xnorm', 'v_col': 'Ynorm', 'h_label': labels['x'], 'v_label': labels['y']},
            'xz': {'h_col': 'Xnorm', 'v_col': 'Znorm', 'h_label': labels['x'], 'v_label': labels['z']},
            'yz': {'h_col': 'Ynorm', 'v_col': 'Znorm', 'h_label': labels['y'], 'v_label': labels['z']},
        }
        
        if plane not in plane_config:
            print(f"Unknown plane '{plane}' – falling back to 3D")
            return  # caller will continue with normal 3D
        
        cfg = plane_config[plane]
        
        # --- Figure / axes setup --------------------------------------------------
        try:
            plt.clf()
            self.fig.clear()
        except Exception:
            self.fig = plt.figure(figsize=(14, 10))
            self.canvas.figure = self.fig
        
        # The 3D renderer sets subplots_adjust(left=0.0, right=1.0, bottom=0.0, top=1.0)
        # to maximize the 3D box. Those settings persist on figure.subplotpars after
        # fig.clear(), so a fresh 2D axes would inherit zero margins and clip the
        # y-axis tick labels on the left. Restore reasonable 2D margins so tick
        # labels (and axis labels) have room to render and the plot is centered.
        self.fig.subplots_adjust(left=0.10, right=0.95, bottom=0.10, top=0.92)
        
        ax = self.fig.add_subplot(111)  # TRUE 2D axes – no projection='3d'
        self.current_ax = ax
        
        # Apply axis limits from the axis controls
        try:
            min_val = float(self.axis_vars['x_min'].get())
            max_val = float(self.axis_vars['x_max'].get())
            if min_val >= max_val:
                min_val, max_val = 0.0, 1.0
        except (ValueError, tk.TclError):
            min_val, max_val = 0.0, 1.0
        
        ax.set_xlim(min_val, max_val)
        ax.set_ylim(min_val, max_val)
        ax.set_aspect('equal', adjustable='box')
        ax.grid(True, alpha=0.5, linestyle='--', color='gray')
        
        # Axis labels with consistent styling
        ax.set_xlabel(cfg['h_label'], fontsize=16, fontweight='bold')
        ax.set_ylabel(cfg['v_label'], fontsize=16, fontweight='bold')
        sheet_label = getattr(self, 'sheet_name', None)
        if sheet_label:
            ax.set_title(f"{cfg['h_label']} / {cfg['v_label']}  (2D View) — {sheet_label}",
                         fontsize=14, fontweight='bold', pad=12)
        else:
            ax.set_title(f"{cfg['h_label']} / {cfg['v_label']}  (2D View)",
                         fontsize=14, fontweight='bold', pad=12)
        
        # --- Visibility mask ------------------------------------------------------
        visible_mask = pd.Series(True, index=self.df.index)
        if hasattr(self, 'group_display_manager') and self.group_display_manager:
            try:
                visible_mask = self.group_display_manager.get_visible_mask()
            except Exception:
                visible_mask = pd.Series(True, index=self.df.index)
        
        try:
            if not visible_mask.index.equals(self.df.index):
                visible_mask = pd.Series(True, index=self.df.index)
            visible_df = self.df[visible_mask]
        except Exception:
            visible_df = self.df
        
        # --- Plot data points -----------------------------------------------------
        h_col = cfg['h_col']
        v_col = cfg['v_col']
        
        for idx, row in visible_df.iterrows():
            marker = row['Marker'] if pd.notna(row['Marker']) else 'o'
            color = row['Color'] if pd.notna(row['Color']) else 'blue'
            data_id = row.get('DataID', f'Row {idx}')
            marker_size = self.MARKER_SIZES.get(marker, 25)
            
            artist = ax.scatter(
                row[h_col], row[v_col],
                c=color,
                marker=marker,
                s=marker_size,
                label=data_id,
                zorder=10,
                edgecolors='none',
                linewidths=0
            )
            register_data_marker(artist, marker_size, self._marker_scale_percent)
        
        # --- Sphere circles -------------------------------------------------------
        self.sphere_manager.update_references(ax, self.canvas, self.df)
        self._update_sphere_toggles()
        if self.show_spheres_layer.get():
            self.sphere_manager.render_spheres_2d(ax, plane)
        
        # --- Linear trendline (projected) -----------------------------------------
        if self.show_trendline.get():
            try:
                valid_df = self.df[self.df['trendline_valid']].copy()
                if len(valid_df) > 2:
                    self.trendline_manager.calculate_linear_regression(valid_df)
                    a, b, c = self.trendline_manager.get_line_equation()
                    
                    h_vals = valid_df[h_col].values
                    v_vals = valid_df[v_col].values
                    
                    # Draw a best-fit line in the chosen plane
                    from numpy.polynomial import polynomial as P
                    coeffs = np.polyfit(h_vals, v_vals, 1)
                    h_line = np.linspace(min_val, max_val, 100)
                    v_line = np.polyval(coeffs, h_line)
                    
                    ax.plot(h_line, v_line,
                            color=self.trendline_manager.get_color(),
                            linewidth=0.8, zorder=30,
                            label='Linear Trendline')
                    eq_text = f"{cfg['v_label']} = {coeffs[0]:.4f}·{cfg['h_label']} + {coeffs[1]:.4f}"
                    ax.text(0.05, 0.95, eq_text, transform=ax.transAxes,
                            fontsize=10, verticalalignment='top',
                            bbox=dict(facecolor='white', alpha=0.7))
            except Exception as e:
                print(f"Error plotting 2D trendline: {e}")
        
        # --- Color-filtered trendlines (projected) --------------------------------
        colors_list = ['red', 'green', 'blue']
        color_vars = [self.show_red_trendline, self.show_green_trendline, self.show_blue_trendline]
        line_styles = ['--', '-.', ':']
        eq_y_positions = [0.89, 0.83, 0.77]
        
        for tl_color, show_var, ls, eq_y in zip(colors_list, color_vars, line_styles, eq_y_positions):
            if show_var.get():
                try:
                    valid_df = self.df[self.df['trendline_valid']].copy()
                    color_df = valid_df[valid_df['Color'].str.lower() == tl_color.lower()].copy()
                    color_clean = color_df.dropna(subset=[h_col, v_col])
                    if len(color_clean) > 2:
                        h_vals = color_clean[h_col].values
                        v_vals = color_clean[v_col].values
                        coeffs = np.polyfit(h_vals, v_vals, 1)
                        h_line = np.linspace(min_val, max_val, 100)
                        v_line = np.polyval(coeffs, h_line)
                        ax.plot(h_line, v_line, color=tl_color, linestyle=ls,
                                linewidth=1.0, alpha=0.8, zorder=25)
                        eq_text = f"{tl_color[0].upper()}: {cfg['v_label']} = {coeffs[0]:.4f}·{cfg['h_label']} + {coeffs[1]:.4f}"
                        ax.text(0.05, eq_y, eq_text, transform=ax.transAxes,
                                fontsize=9, color=tl_color,
                                bbox=dict(facecolor='white', alpha=0.7))
                except Exception as e:
                    print(f"Error plotting 2D {tl_color} trendline: {e}")
        
        # --- Polynomial surface (projected as curve) ------------------------------
        if self.show_polynomial.get():
            try:
                valid_df = self.df[self.df['trendline_valid']].copy()
                if len(valid_df) > 5:
                    h_vals = valid_df[h_col].values
                    v_vals = valid_df[v_col].values
                    coeffs = np.polyfit(h_vals, v_vals, 2)
                    h_line = np.linspace(min_val, max_val, 100)
                    v_line = np.polyval(coeffs, h_line)
                    ax.plot(h_line, v_line,
                            color=self.trendline_manager.get_polynomial_color(),
                            linewidth=0.8, alpha=0.8, zorder=20,
                            label='Polynomial (deg 2)')
            except Exception as e:
                print(f"Error plotting 2D polynomial: {e}")
        
        # --- Cubic (projected as curve) -------------------------------------------
        if self.show_cubic.get():
            try:
                valid_df = self.df[self.df['trendline_valid']].copy()
                if len(valid_df) > 9:
                    h_vals = valid_df[h_col].values
                    v_vals = valid_df[v_col].values
                    coeffs = np.polyfit(h_vals, v_vals, 3)
                    h_line = np.linspace(min_val, max_val, 100)
                    v_line = np.polyval(coeffs, h_line)
                    ax.plot(h_line, v_line,
                            color=self.trendline_manager.get_cubic_color(),
                            linewidth=0.8, alpha=0.8, zorder=18,
                            label='Cubic (deg 3)')
            except Exception as e:
                print(f"Error plotting 2D cubic: {e}")
        
        # --- Exponential curve (projected from 3D) --------------------------------
        if self.show_exponential.get():
            try:
                valid_df = self.df[self.df['trendline_valid']].copy()
                if len(valid_df) > 3:
                    self.trendline_manager.calculate_exponential_curve(valid_df)
                    curve_pts = self.trendline_manager.get_exponential_curve_points(
                        valid_df, num_points=100
                    )
                    if curve_pts is not None:
                        # Map 3D curve coordinates to the chosen 2D plane
                        col_map = {'Xnorm': curve_pts['x'],
                                   'Ynorm': curve_pts['y'],
                                   'Znorm': curve_pts['z']}
                        h_curve = col_map[cfg['h_col']]
                        v_curve = col_map[cfg['v_col']]
                        ax.plot(h_curve, v_curve,
                                color=self.trendline_manager.get_exponential_color(),
                                linewidth=2.0, alpha=0.9, zorder=35,
                                label='Exponential Curve')
                        # Equation text
                        if self.trendline_manager.exponential_params:
                            ctype = self.trendline_manager.exponential_params.get('type', '')
                            if ctype == 'power_law':
                                a = self.trendline_manager.exponential_params.get('a', 0)
                                b = self.trendline_manager.exponential_params.get('b', 0)
                                eq_text = f"Exp: z ≈ {a:.3f}·d^{b:.3f}"
                            else:
                                eq_text = f"Exp: {ctype}"
                            ax.text(0.05, 0.71, eq_text, transform=ax.transAxes,
                                    fontsize=9,
                                    color=self.trendline_manager.get_exponential_color(),
                                    bbox=dict(facecolor='white', alpha=0.7))
            except Exception as e:
                print(f"Error plotting 2D exponential curve: {e}")
        
        # --- DataID labels --------------------------------------------------------
        if self.show_data_ids.get():
            try:
                for idx, row in visible_df.iterrows():
                    data_id = row.get('DataID', '')
                    if data_id:
                        ax.annotate(
                            str(data_id),
                            (row[h_col], row[v_col]),
                            textcoords='offset points',
                            xytext=(4, 4),
                            fontsize=7,
                            alpha=0.85,
                            zorder=50
                        )
            except Exception as e:
                print(f"Error plotting DataID labels: {e}")
        
        # --- Apply tick visibility from axis controls -----------------------------
        if hasattr(self, 'axis_controls'):
            try:
                if not self.axis_controls.x_tick_visible.get():
                    ax.xaxis.set_ticklabels([])
                if not self.axis_controls.y_tick_visible.get():
                    ax.yaxis.set_ticklabels([])
            except Exception:
                pass
        
        # --- Update managers ------------------------------------------------------
        if hasattr(self, 'zoom_controls') and self.zoom_controls:
            self.zoom_controls.update_axes_reference(ax)
        if self.highlight_manager:
            self.highlight_manager.update_references(ax, self.df, self.use_rgb)
        if hasattr(self, 'group_display_manager') and self.group_display_manager:
            self.group_display_manager.update_references(self.df)
        
        # --- Final draw -----------------------------------------------------------
        # NOTE: We intentionally do NOT call fig.tight_layout() here. tight_layout
        # interacts poorly with set_aspect('equal', adjustable='box'): it computes
        # axes positions before matplotlib shrinks the box to a square, which can
        # push tick labels outside the figure on tall/narrow canvases. The
        # explicit subplots_adjust() above gives stable margins for tick labels
        # while the default anchor ('C') centers the square box within them.
        try:
            self.canvas.draw()
        except Exception:
            self.canvas.draw_idle()
        
        print(f"=== 2D plot refresh complete ({plane} plane) ===")

    def _init_variables(self):
        """Initialize tkinter variables with shared axis ranges.
        
        Sets up the axis range variables with default values and prepares for UI initialization.
        """
        default_min = 0.0
        default_max = 1.0
        
        self.axis_vars = {
            'x_min': tk.DoubleVar(master=self.root, value=default_min),
            'x_max': tk.DoubleVar(master=self.root, value=default_max),
            'y_min': tk.DoubleVar(master=self.root, value=default_min),
            'y_max': tk.DoubleVar(master=self.root, value=default_max),
            'z_min': tk.DoubleVar(master=self.root, value=default_min),
            'z_max': tk.DoubleVar(master=self.root, value=default_max)
        }
        
        # Initialize show_trendline and show_polynomial variables here instead of in _init_ui
        self.show_trendline = tk.BooleanVar(value=False)
        self.show_polynomial = tk.BooleanVar(value=False)
        self.show_cubic = tk.BooleanVar(value=False)
        self.show_exponential = tk.BooleanVar(value=False)
        
        # DataID labels toggle (most useful in 2D mode)
        self.show_data_ids = tk.BooleanVar(value=False)
        
        # Cylindrical L*C*h* 3D mode
        self._cylindrical_mode = False

        # Layer visibility: show spheres and/or ellipsoids independently
        self.show_spheres_layer    = tk.BooleanVar(value=True)

        # Pinned DataID labels (persist across refreshes for PNG export)
        self._pinned_labels: list = []   # list of {data_id, x, y, z}
        # ellipsoid_master_visible is initialised later (after Tk root exists)
        # here we just document that the pair lives in _init_variables.
        
        # Initialize color-filtered trend line variables
        self.show_red_trendline = tk.BooleanVar(value=False)
        self.show_green_trendline = tk.BooleanVar(value=False)
        self.show_blue_trendline = tk.BooleanVar(value=False)
        
    def _create_sphere_visibility_frame(self):
        """Create frame for sphere visibility toggles."""
        try:
            # Create a labeled frame for sphere visibility controls
            sphere_frame = ttk.LabelFrame(self.control_frame, text="Sphere/Ellipsoid Visibility")
            sphere_frame.grid(row=10, column=0, sticky='nsew', padx=5, pady=5)
            
            # Force minimum size and prevent frame from shrinking
            sphere_frame.grid_propagate(False)
            sphere_frame.configure(height=120)  # Minimum height to show toggles
            
            # Initialize sphere toggle variables dictionary if not exists
            if not hasattr(self, 'sphere_toggle_vars'):
                self.sphere_toggle_vars = {}
            
            # Create frame for toggles
            self.toggle_frame = ttk.Frame(sphere_frame)
            self.toggle_frame.grid(row=0, column=0, sticky='nsew', padx=5, pady=5)
            
            # Configure grid weights for proper expansion
            sphere_frame.grid_columnconfigure(0, weight=1)
            self.toggle_frame.grid_columnconfigure(0, weight=1)
            
            # Create initial toggles
            self._update_sphere_toggles()
            
            return sphere_frame
            
        except Exception as e:
            print(f"Error creating sphere visibility frame: {str(e)}")
            import traceback
            traceback.print_exc()
    
    # Methods removed since we're now using the main scrollbar
    
    # ------------------------------------------------------------------ #
    # Pinned labels
    # ------------------------------------------------------------------ #

    def _pin_current_point(self):
        """Pin the currently highlighted point's DataID label on the plot."""
        if len(self._pinned_labels) >= 10:
            messagebox.showinfo("Pin Limit", "Maximum 10 labels pinned. Remove one first.")
            return
        if not self.highlight_manager or not self.highlight_manager.last_highlighted_data_id:
            messagebox.showinfo("No Point Selected",
                                "Select a point first (click in the plot or use Find by Row).")
            return
        data_id = str(self.highlight_manager.last_highlighted_data_id)
        if any(p['data_id'] == data_id for p in self._pinned_labels):
            return   # already pinned
        idx = self.highlight_manager.last_highlighted_index
        if idx is not None and self.df is not None and idx in self.df.index:
            row = self.df.loc[idx]
            x, y, z = row.get('Xnorm'), row.get('Ynorm'), row.get('Znorm')
            if pd.notna(x) and pd.notna(y) and pd.notna(z):
                self._pinned_labels.append({
                    'data_id': data_id,
                    'x': float(x), 'y': float(y), 'z': float(z),
                })
                self._refresh_pin_ui()
                self.refresh_plot()

    def _clear_pinned_labels(self):
        """Remove all pinned labels."""
        self._pinned_labels.clear()
        self._refresh_pin_ui()
        self.refresh_plot()

    def _remove_selected_pin(self):
        """Remove the label currently selected in the listbox."""
        if not hasattr(self, '_pin_listbox'):
            return
        sel = self._pin_listbox.curselection()
        if not sel:
            return
        del self._pinned_labels[sel[0]]
        self._refresh_pin_ui()
        self.refresh_plot()

    def _refresh_pin_ui(self):
        """Sync the listbox and count label with _pinned_labels."""
        if not hasattr(self, '_pin_listbox'):
            return
        self._pin_listbox.delete(0, tk.END)
        for p in self._pinned_labels:
            self._pin_listbox.insert(tk.END, p['data_id'])
        if hasattr(self, '_pin_count_label'):
            self._pin_count_label.configure(text=f"{len(self._pinned_labels)} / 10")

    def _draw_pinned_labels(self, ax) -> None:
        """Render pinned DataID labels on the 3D axes so they appear in PNG exports.

        Each label consists of:
          • a small red × marker at the exact data-point coordinates
          • a short dotted grey connector line
          • a text box at a small offset so the label doesn't sit on the point
        """
        if not self._pinned_labels:
            return
        for pin in self._pinned_labels:
            try:
                x, y, z = pin['x'], pin['y'], pin['z']

                # Exact-point marker so it's clear which scatter dot is labelled
                ax.scatter([x], [y], [z],
                           c='red', s=55, marker='x',
                           linewidths=1.8, zorder=62)

                # Offset for the text box (normalised space)
                tx, ty, tz = x + 0.025, y + 0.025, z + 0.015

                # Dotted connector line from point to label
                ax.plot3D(
                    [x, tx], [y, ty], [z, tz],
                    linestyle=':', color='#444',
                    linewidth=0.9, zorder=59,
                )

                # Label box at the offset position
                ax.text(
                    tx, ty, tz,
                    f" {pin['data_id']}",
                    fontsize=8, fontweight='bold',
                    color='black',
                    bbox=dict(
                        boxstyle='round,pad=0.25',
                        facecolor='lightyellow',
                        alpha=0.88,
                        edgecolor='#555',
                        linewidth=0.5,
                    ),
                    zorder=60,
                )
            except Exception as _e:
                print(f"DEBUG: pinned label draw failed for {pin.get('data_id')}: {_e}")

    # ------------------------------------------------------------------ #

    def _on_sphere_layer_toggle(self):
        """Master toggle for the sphere layer."""
        if self.show_spheres_layer.get():
            self.sphere_manager.render_spheres()
        else:
            self.sphere_manager.clear_spheres()
            try:
                self.canvas.draw_idle()
            except Exception:
                pass

    def _update_sphere_toggles(self):
        """Update sphere visibility toggles based on current data."""
        try:
            # Clear existing toggles
            for widget in self.toggle_frame.winfo_children():
                widget.destroy()

            # ── Layer selector — show spheres and/or ellipsoids ──────────────
            layer_row = ttk.Frame(self.toggle_frame)
            layer_row.grid(row=0, column=0, sticky='ew', padx=5, pady=(4, 2))
            ttk.Label(layer_row, text="Show:",
                      font=("Arial", 9, "bold")).pack(side=tk.LEFT, padx=(0, 6))
            ttk.Checkbutton(
                layer_row, text="Spheres",
                variable=self.show_spheres_layer,
                command=self._on_sphere_layer_toggle,
            ).pack(side=tk.LEFT, padx=4)
            if hasattr(self, 'ellipsoid_master_visible'):
                ttk.Checkbutton(
                    layer_row, text="Ellipsoids",
                    variable=self.ellipsoid_master_visible,
                    command=self._on_ellipsoid_master_toggle,
                ).pack(side=tk.LEFT, padx=4)
            ttk.Separator(self.toggle_frame,
                          orient=tk.HORIZONTAL).grid(row=1, column=0,
                                                     sticky='ew', pady=3)
            # ──────────────────────────────────────────────────────────

            # Get active colors from sphere manager
            active_colors = self.sphere_manager.get_active_colors()

            if not active_colors:
                msg_label = ttk.Label(
                    self.toggle_frame,
                    text="No cluster colours set",
                    foreground='gray'
                )
                msg_label.grid(row=2, column=0, padx=5, pady=5)
                return

            # Get DataID mapping for each sphere color
            color_data_ids = self.sphere_manager.get_color_data_ids()

            # Per-colour toggles (rows 2+)
            for i, color in enumerate(active_colors):
                if color not in self.sphere_toggle_vars:
                    self.sphere_toggle_vars[color] = tk.BooleanVar(value=True)

                toggle_container = ttk.Frame(self.toggle_frame)
                toggle_container.grid(row=i + 2, column=0, sticky='ew', padx=5, pady=2)
                toggle_container.grid_columnconfigure(1, weight=1)
                
                # Build label: color name + DataIDs (if any)
                label_text = color.capitalize()
                
                # Create checkbutton with explicit width and padding
                cb = ttk.Checkbutton(
                    toggle_container,
                    text=label_text,
                    variable=self.sphere_toggle_vars[color],
                    command=lambda c=color: self._on_sphere_toggle(c),
                    padding=5
                )
                cb.grid(row=0, column=0, sticky='w')
                
                # Show DataIDs next to the checkbox if present
                data_ids = color_data_ids.get(color, [])
                if data_ids:
                    # Join multiple IDs with commas, truncate if very long
                    ids_text = ", ".join(data_ids)
                    if len(ids_text) > 30:
                        ids_text = ids_text[:27] + "..."
                    id_label = ttk.Label(
                        toggle_container,
                        text=ids_text,
                        foreground='black',
                        font=('Arial', 12)
                    )
                    id_label.grid(row=0, column=1, sticky='w', padx=(2, 5))
            
            # Force toggle frame update
            self.toggle_frame.update_idletasks()
            
        except Exception as e:
            print(f"Error updating sphere toggles: {str(e)}")
    
    def _on_sphere_toggle(self, color: str):
        """Handle sphere/ellipsoid visibility toggle."""
        if hasattr(self, 'sphere_manager'):
            self.sphere_manager.toggle_visibility(color)
        # Re-render ellipsoids so the per-colour toggle isolates individual
        # cluster ellipsoids (is_color_visible is checked inside _render_tone).
        if hasattr(self, 'ellipsoid_manager') and self.ellipsoid_manager:
            self.ellipsoid_manager.render()

    # ------------------------------------------------------------------ #
    # Ellipsoid visibility wiring (peer of the sphere panel above)
    # ------------------------------------------------------------------ #

    def _update_ellipsoid_toggles(self):
        """Rebuild the per-stamp checkbox list to match current data."""
        if not hasattr(self, 'ellipsoid_toggle_frame') or self.ellipsoid_toggle_frame is None:
            return
        try:
            for w in self.ellipsoid_toggle_frame.winfo_children():
                w.destroy()
            stamps = self.ellipsoid_manager.get_active_stamps()
            if not stamps:
                ttk.Label(
                    self.ellipsoid_toggle_frame,
                    text="No stamps detected",
                    foreground='gray',
                ).grid(row=0, column=0, padx=5, pady=5)
                return
            counts = self.ellipsoid_manager.get_stamp_sample_counts()
            for i, stamp in enumerate(stamps):
                if stamp not in self.ellipsoid_toggle_vars:
                    self.ellipsoid_toggle_vars[stamp] = tk.BooleanVar(value=True)
                has_tones = self.ellipsoid_manager.stamp_has_tone_data(stamp)
                tone_marker = "" if has_tones else "  (whole-stamp only)"
                cb = ttk.Checkbutton(
                    self.ellipsoid_toggle_frame,
                    text=f"stamp {stamp}  (n={counts.get(stamp, '?')}){tone_marker}",
                    variable=self.ellipsoid_toggle_vars[stamp],
                    command=lambda s=stamp: self._on_ellipsoid_toggle(s),
                    padding=5,
                )
                cb.grid(row=i, column=0, sticky='w', padx=5, pady=2)
        except Exception as e:
            print(f"Error updating ellipsoid toggles: {e}")

    def _on_ellipsoid_toggle(self, stamp: str):
        """Toggle a single stamp's ellipsoid visibility and re-render."""
        if not hasattr(self, 'ellipsoid_manager') or self.ellipsoid_manager is None:
            return
        self.ellipsoid_manager.toggle_visibility(stamp)
        self.ellipsoid_manager.render()

    def _on_ellipsoid_master_toggle(self):
        """Master on/off for the ellipsoid layer."""
        if not hasattr(self, 'ellipsoid_manager') or self.ellipsoid_manager is None:
            return
        self.ellipsoid_manager.set_master_visible(self.ellipsoid_master_visible.get())
        self.ellipsoid_manager.render()

    def _on_ellipsoid_mode_change(self):
        """Switch between whole-stamp and per-tone ellipsoid views."""
        if not hasattr(self, 'ellipsoid_manager') or self.ellipsoid_manager is None:
            return
        self.ellipsoid_manager.set_mode(self.ellipsoid_mode_var.get())
        self.ellipsoid_manager.render()
            
    def _on_marker_scale(self, value):
        """Scale only measurement markers, without a plot refresh."""
        self._marker_scale_percent = float(value)
        self._marker_scale_label.set(f"{self._marker_scale_percent:.0f}%")
        apply_marker_scale(self.current_ax, self._marker_scale_percent)
        if self.current_ax is not None:
            self.canvas.draw_idle()

    def _reset_marker_scale(self):
        self._marker_scale_var.set(100)
        self._on_marker_scale(100)

    def _before_plot_draw(self):
        controls = getattr(self, "pair_view_controls", None)
        if controls is not None:
            controls.update_depth()

    def _init_ui(self):
        """
        Creates and arranges all UI elements including the plot canvas, 
        controls, toolbars, and visualization options.
        """
        # Variables should already be initialized in _init_variables
        
        # Create main container frame
        main_container = ttk.Frame(self.root)
        main_container.grid(row=0, column=0, sticky='nsew')
        
        # Configure main container grid
        main_container.grid_columnconfigure(0, weight=1)  # Canvas area
        main_container.grid_columnconfigure(1, weight=0)  # Controls area
        main_container.grid_rowconfigure(0, weight=1)
        
        # Create canvas frame FIRST before any controls
        canvas_frame = ttk.Frame(main_container)
        canvas_frame.grid(row=0, column=0, sticky='nsew')  # Removed padding to maximize space
        canvas_frame.grid_columnconfigure(0, weight=1)
        canvas_frame.grid_rowconfigure(0, weight=1)
        
        # Use the figure created before _init_ui and create canvas
        self.canvas = PlotCanvas(self.fig, master=canvas_frame)
        self.canvas.before_draw = self._before_plot_draw
        self.canvas.draw()
        canvas_widget = self.canvas.get_tk_widget()
        canvas_widget.grid(row=0, column=0, sticky='nsew')
        
        # Make figure resize with window - bind to configure event
        def _on_resize(event):
            # Get new size in pixels
            width_px = event.width
            height_px = event.height
            # Convert to inches (assuming 100 DPI)
            dpi = self.fig.dpi
            width_inches = width_px / dpi
            height_inches = height_px / dpi
            # Resize figure
            self.fig.set_size_inches(width_inches, height_inches, forward=True)
            self.canvas.draw_idle()
        
        canvas_widget.bind('<Configure>', _on_resize)
        
        # Create toolbar frame and toolbar
        toolbar_frame = ttk.Frame(canvas_frame)
        toolbar_frame.grid(row=1, column=0, sticky='ew')
        toolbar = NavigationToolbar2Tk(self.canvas, toolbar_frame)
        toolbar.update()
        
        # Initialize sphere manager now that figure exists
        self.sphere_manager = SphereManager(self.fig.gca(), self.canvas, self.df)
        # Initialize ellipsoid manager (purely additive — sphere behaviour unchanged).
        # Wire its colour-visibility callback to the sphere panel so toggling a
        # sphere colour hides the matching per-tone ellipsoids too. We map the
        # raw worksheet colour name through the same `_get_color` used by the
        # sphere renderer, then look it up in `visibility_states`.
        def _is_ellipsoid_color_visible(raw_color: str) -> bool:
            try:
                mapped = self.sphere_manager._get_color(raw_color)
                return bool(self.sphere_manager.visibility_states.get(mapped, True))
            except Exception:
                return True
        self.ellipsoid_manager = EllipsoidManager(
            self.fig.gca(), self.canvas, self.df,
            is_color_visible=_is_ellipsoid_color_visible,
        )
        # Tk variables backing the ellipsoid UI panel
        self.ellipsoid_master_visible = tk.BooleanVar(value=False)
        self.ellipsoid_mode_var = tk.StringVar(value=EllipsoidManager.MODE_WHOLE)
        self.ellipsoid_toggle_vars = {}
        self.ellipsoid_toggle_frame = None  # populated when the panel is built
        
        # NOW create controls container
        controls_container = ttk.Frame(main_container)
        controls_container.grid(row=0, column=1, sticky='nsew', padx=5, pady=5)
        controls_container.grid_rowconfigure(0, weight=1)
        controls_container.grid_columnconfigure(0, weight=1)
        
        # Create scrollable canvas for controls
        # Increased width from 300 to 400 to accommodate all rotation controls
        control_canvas = tk.Canvas(controls_container, width=400)  
        control_scrollbar = ttk.Scrollbar(controls_container, orient="vertical", command=control_canvas.yview)
        control_canvas.configure(yscrollcommand=control_scrollbar.set)
        
        # Create control frame inside canvas
        self.control_frame = ttk.Frame(control_canvas)
        
        # IMPORTANT: Configure grid for control frame to display grid-based widgets (collapsible sections)
        self.control_frame.grid_columnconfigure(0, weight=1)  # Make column expandable
        
        # Add control frame to canvas with proper width (370px to match the increased canvas width)
        canvas_frame_window = control_canvas.create_window((0, 0), window=self.control_frame, anchor='nw', width=370)  # Slightly less than canvas width
        
        # Configure grid weights and sticky settings
        control_canvas.grid(row=0, column=0, sticky='nsew', padx=(5,0))  # Add padding on left
        control_scrollbar.grid(row=0, column=1, sticky='ns', padx=(0,5))  # Add padding on right
        
        # Configure column weights
        controls_container.grid_columnconfigure(0, weight=1)
        controls_container.grid_columnconfigure(1, weight=0)  # Scrollbar column should not expand
        
        # Initialize axis controls first
        self.axis_controls = AxisControls(
            self.control_frame,
            self.axis_vars,
            on_update=self._on_axis_range_changed
        )
        self.axis_controls.grid(row=0, column=0, sticky='ew', padx=5, pady=5)
        
        # Create Refresh Data button at top (always visible, not collapsible)
        button_frame = create_button_frame(
            self.control_frame, 
            on_refresh=self.refresh_plot
        )
        button_frame.grid(row=1, column=0, sticky='ew', padx=5, pady=5)
        
        # Axis label toggle (cosmetic — data is normalized regardless)
        label_frame = ttk.Frame(self.control_frame)
        label_frame.grid(row=2, column=0, sticky='ew', padx=5, pady=2)
        ttk.Label(label_frame, text="Axis Labels:", font=("Arial", 9, "bold")).pack(side=tk.LEFT, padx=(0, 6))
        self._label_type_var = tk.StringVar(value=self.label_type)
        for lbl_text, lbl_val in [("L*a*b*", "LAB"), ("RGB", "RGB"), ("CMY", "CMY")]:
            ttk.Radiobutton(
                label_frame, text=lbl_text,
                variable=self._label_type_var,
                value=lbl_val,
                command=self._on_label_type_changed
            ).pack(side=tk.LEFT, padx=2)
        
        # Rotation & Views — collapsible (collapsed by default to save panel space)
        rotation_section = CollapsibleSection(
            self.control_frame, "🔄 Rotation & Views", expanded=False
        )
        rotation_section.grid(row=3, column=0, sticky='ew', padx=5, pady=5)
        self.rotation_controls = RotationControls(
            rotation_section.content_frame,
            on_rotation_change=self._rotation_changed_callback,
            trendline_manager=self.trendline_manager,
            plotly_callback=self._open_plotly_view,
            hue_wheel_callback=self._open_hue_wheel_view,
            hue_wheel_3d_callback=self._toggle_cylindrical_view
        )
        self.rotation_controls.pack(fill=tk.BOTH, expand=True)
        self.canvas.mpl_connect('button_release_event', self._sync_mouse_rotation)
        from .pair_view_controls import PairViewControls
        self.pair_view_controls = PairViewControls(rotation_section.content_frame, self)
        self.pair_view_controls.pack(fill=tk.X, expand=False, padx=3, pady=5)
        
        # Initialize zoom controls in a collapsible section (expanded by default)
        zoom_section = CollapsibleSection(self.control_frame, "🔍 Zoom Controls", expanded=True)
        zoom_section.grid(row=4, column=0, sticky='ew', padx=5, pady=5)
        marker_frame = ttk.Frame(zoom_section.content_frame)
        marker_frame.pack(fill=tk.X, padx=4, pady=3)
        self._marker_scale_var = tk.DoubleVar(value=self._marker_scale_percent)
        self._marker_scale_label = tk.StringVar(value=f"{self._marker_scale_percent:.0f}%")
        ttk.Label(marker_frame, text="Marker scale").grid(row=0, column=0, sticky="w", padx=2)
        ttk.Scale(marker_frame, from_=50, to=200, variable=self._marker_scale_var,
                  command=self._on_marker_scale).grid(row=0, column=1, sticky="ew", padx=3)
        ttk.Label(marker_frame, textvariable=self._marker_scale_label, width=5).grid(row=0, column=2)
        ttk.Button(marker_frame, text="100%", width=5, command=self._reset_marker_scale).grid(
            row=0, column=3, padx=2)
        marker_frame.columnconfigure(1, weight=1)
        
        try:
            # Ensure figure exists
            if not hasattr(self, 'fig') or self.fig is None:
                print("Warning: Figure doesn't exist yet, creating a new one")
                # Larger figure size for better display on modern monitors
                self.fig = plt.figure(figsize=(14, 10))
                
            # Ensure canvas exists
            if not hasattr(self, 'canvas') or self.canvas is None:
                print("Warning: Canvas doesn't exist yet, skipping zoom controls initialization")
                return
                
            # Update canvas figure reference if needed
            if self.canvas.figure is not self.fig:
                self.canvas.figure = self.fig
            
            # Get axes for zoom controls - create if needed
            ax = None
            if hasattr(self.fig, 'axes') and len(self.fig.axes) > 0:
                ax = self.fig.axes[0]
            else:
                # Create a 3D axes if none exists
                ax = self.fig.add_subplot(111, projection='3d')
                
            # Initialize the zoom controls with all required components
            self.zoom_controls = ZoomControls(
                zoom_section.content_frame,
                self.fig,
                self.canvas, 
                ax,
                on_zoom_change=self._on_zoom_change
            )
            self.zoom_controls.pack(fill=tk.BOTH, expand=True)
            print("Successfully initialized zoom controls")
        except Exception as e:
            print(f"Error initializing zoom controls: {e}")
            import traceback
            traceback.print_exc()
        
        # Note: Canvas frame, figure, and toolbar are now created BEFORE controls
        
        # Configure column weights
        controls_container.grid_columnconfigure(0, weight=1)
        controls_container.grid_columnconfigure(1, weight=0)  # Scrollbar column should not expand
        
        # Bind frame configuration to update scroll region
        def _on_control_frame_configure(event):
            # Update scrollregion to include all of the control frame
            control_canvas.configure(scrollregion=control_canvas.bbox("all"))
            # Update the width of the canvas window to fit the control frame
            control_canvas.itemconfig(canvas_frame_window, width=control_canvas.winfo_width())
        
        # Bind events for scrolling
        self.control_frame.bind('<Configure>', _on_control_frame_configure)
        
        # Add mouse wheel scrolling with platform-specific handling
        def _on_control_mousewheel(event):
            if platform.system() == 'Windows':
                control_canvas.yview_scroll(int(-1*(event.delta/120)), "units")
            elif platform.system() == 'Darwin':  # macOS
                control_canvas.yview_scroll(int(-1*event.delta), "units")
            else:  # Linux
                if hasattr(event, 'num'):
                    if event.num == 4:
                        control_canvas.yview_scroll(-1, "units")
                    elif event.num == 5:
                        control_canvas.yview_scroll(1, "units")
        
        # Bind mouse wheel events
        control_canvas.bind_all('<MouseWheel>', _on_control_mousewheel)  # Windows and macOS
        control_canvas.bind_all('<Button-4>', _on_control_mousewheel)    # Linux scroll up
        control_canvas.bind_all('<Button-5>', _on_control_mousewheel)    # Linux scroll down
        
        # Note: Axis controls, label toggle, and rotation controls are now initialized earlier
        
        # Ensure the control frame can expand properly
        self.control_frame.grid_columnconfigure(0, weight=1)
        
        # Create highlight frame and manager in a collapsible section
        point_id_section = CollapsibleSection(self.control_frame, "📍 Point Identification", expanded=False)
        point_id_section.grid(row=5, column=0, sticky='ew', padx=5, pady=5)
        
        self.highlight_frame = ttk.Frame(point_id_section.content_frame)
        self.highlight_frame.pack(fill=tk.BOTH, expand=True)
        # Initialize highlight manager
        self.highlight_manager = HighlightManager(
            self.root,
            self.highlight_frame,
            self.fig.gca(),
            self.canvas,
            self.df,
            self.use_rgb,
            rotation_controls=self.rotation_controls,
        )

        # ── Pinned labels panel (inside Point ID section) ────────────────
        pin_frame = ttk.LabelFrame(point_id_section.content_frame,
                                   text="📌 Pinned Labels (max 10)")
        pin_frame.pack(fill=tk.X, padx=5, pady=(4, 5))

        btn_row = ttk.Frame(pin_frame)
        btn_row.pack(fill=tk.X, padx=4, pady=(4, 2))
        ttk.Button(btn_row, text="📌 Pin", width=6,
                   command=self._pin_current_point).pack(side=tk.LEFT, padx=2)
        ttk.Button(btn_row, text="🗑 Clear All", width=9,
                   command=self._clear_pinned_labels).pack(side=tk.LEFT, padx=2)
        self._pin_count_label = ttk.Label(btn_row, text="0 / 10",
                                          font=("Arial", 8), foreground="gray")
        self._pin_count_label.pack(side=tk.LEFT, padx=6)

        self._pin_listbox = tk.Listbox(pin_frame, height=4,
                                       font=("Arial", 8), selectmode=tk.SINGLE)
        self._pin_listbox.pack(fill=tk.X, padx=4, pady=2)
        ttk.Button(pin_frame, text="Remove Selected",
                   command=self._remove_selected_pin).pack(fill=tk.X, padx=4, pady=(0, 4))
        # ───────────────────────────────────────────────────────────

        # K-means section
        kmeans_section = CollapsibleSection(self.control_frame, "📊 K-means", expanded=False)
        kmeans_section.grid(row=6, column=0, sticky='ew', padx=5, pady=5)
        
        # Create group display frame inside collapsible section
        group_display_frame = ttk.Frame(kmeans_section.content_frame)
        group_display_frame.pack(fill=tk.BOTH, expand=True, padx=5, pady=5)

        # Initialize group display manager
        self.group_display_manager = GroupDisplayManager(
            self.root,
            group_display_frame,
            self.df,
            on_visibility_change=self.refresh_plot
        )
        
        # K-medoids section (separate from K-means)
        kmedoids_section = CollapsibleSection(self.control_frame, "📐 K-medoids", expanded=False)
        kmedoids_section.grid(row=7, column=0, sticky='ew', padx=5, pady=5)

        # Create trendline section in a collapsible section
        trendline_section = CollapsibleSection(self.control_frame, "📏 Trend Lines", expanded=False)
        trendline_section.grid(row=8, column=0, sticky='ew', padx=5, pady=5)
        
        # Create inner frame for trendline controls
        self.trendline_frame = ttk.Frame(trendline_section.content_frame)
        self.trendline_frame.pack(fill=tk.BOTH, expand=True, padx=5, pady=5)

        # Add linear trendline toggle
        ttk.Checkbutton(
            self.trendline_frame,
            text="Linear Equation",
            variable=self.show_trendline,
            command=self.refresh_plot
        ).grid(row=0, column=0, sticky='w', padx=5, pady=5)
        
        # Add color-filtered trendline toggles (R, G, B) on the same row
        ttk.Checkbutton(
            self.trendline_frame,
            text="R",
            variable=self.show_red_trendline,
            command=self.refresh_plot,
            width=3
        ).grid(row=0, column=1, sticky='w', padx=2, pady=5)
        
        ttk.Checkbutton(
            self.trendline_frame,
            text="G",
            variable=self.show_green_trendline,
            command=self.refresh_plot,
            width=3
        ).grid(row=0, column=2, sticky='w', padx=2, pady=5)
        
        ttk.Checkbutton(
            self.trendline_frame,
            text="B",
            variable=self.show_blue_trendline,
            command=self.refresh_plot,
            width=3
        ).grid(row=0, column=3, sticky='w', padx=2, pady=5)
        
        # Add polynomial toggle (quadratic)
        ttk.Checkbutton(
            self.trendline_frame,
            text="Polynomial (degree 2)",
            variable=self.show_polynomial,
            command=self.refresh_plot
        ).grid(row=1, column=0, columnspan=2, sticky='w', padx=5, pady=5)
        
        # Add cubic polynomial toggle
        ttk.Checkbutton(
            self.trendline_frame,
            text="Cubic (degree 3)",
            variable=self.show_cubic,
            command=self.refresh_plot
        ).grid(row=2, column=0, columnspan=2, sticky='w', padx=5, pady=5)
        
        # Add exponential curved line toggle
        ttk.Checkbutton(
            self.trendline_frame,
            text="Exponential Curve",
            variable=self.show_exponential,
            command=self.refresh_plot
        ).grid(row=3, column=0, columnspan=2, sticky='w', padx=5, pady=5)

        # Add DataID labels toggle (especially useful in 2D views)
        ttk.Checkbutton(
            self.trendline_frame,
            text="Show DataID Labels",
            variable=self.show_data_ids,
            command=self.refresh_plot
        ).grid(row=4, column=0, columnspan=2, sticky='w', padx=5, pady=5)

        # Create ΔE Analysis section in a collapsible section
        delta_e_section = CollapsibleSection(self.control_frame, "🔬 ΔE Analysis", expanded=False)
        delta_e_section.grid(row=9, column=0, sticky='ew', padx=5, pady=5)
        
        # Create ΔE Manager GUI inside collapsible section
        if hasattr(self, 'delta_e_manager') and self.delta_e_manager:
            try:
                delta_e_frame = self.delta_e_manager.create_gui(delta_e_section.content_frame)
                if delta_e_frame:
                    delta_e_frame.pack(fill=tk.BOTH, expand=True)
                    print("ΔE Manager GUI created successfully")
                else:
                    print("Warning: Failed to create ΔE Manager GUI")
            except Exception as e:
                print(f"Warning: Error creating ΔE Manager GUI: {e}")
        else:
            print("Warning: ΔE Manager not available")
        
        # Create Reference Point ΔE GUI inside the same ΔE Analysis section
        if hasattr(self, 'custom_delta_e_calculator') and self.custom_delta_e_calculator:
            try:
                ref_frame = self.custom_delta_e_calculator.create_gui(delta_e_section.content_frame)
                if ref_frame:
                    ref_frame.pack(fill=tk.BOTH, expand=True)
                    print("Reference Point ΔE GUI created successfully")
                else:
                    print("Warning: Failed to create Reference Point ΔE GUI")
            except Exception as e:
                print(f"Warning: Error creating Reference Point ΔE GUI: {e}")
        
        # Create Pairwise ΔE section as its own collapsible section
        pairwise_section = CollapsibleSection(self.control_frame, "🔬 Pairwise ΔE", expanded=False)
        pairwise_section.grid(row=10, column=0, sticky='ew', padx=5, pady=5)
        print(f"DEBUG PAIRWISE: manager exists={hasattr(self, 'pairwise_delta_e_manager')}")
        if hasattr(self, 'pairwise_delta_e_manager') and self.pairwise_delta_e_manager:
            try:
                pairwise_frame = self.pairwise_delta_e_manager.create_gui(pairwise_section.content_frame)
                print(f"DEBUG: pairwise create_gui returned: {pairwise_frame}, type: {type(pairwise_frame)}")
                if pairwise_frame:
                    pairwise_frame.pack(fill=tk.BOTH, expand=True)
                    print("Pairwise ΔE GUI created successfully")
                else:
                    print("Warning: Failed to create Pairwise ΔE GUI - returned None/falsy")
            except Exception as e:
                import traceback
                print(f"Warning: Error creating Pairwise ΔE GUI: {e}")
                traceback.print_exc()
        else:
            print("WARNING: pairwise_delta_e_manager not available - GUI will be empty")
        
        # Compact K-means panel inside kmeans_section
        if hasattr(self, 'kmeans_manager') and self.kmeans_manager:
            km_panel = self.kmeans_manager.create_compact_gui(
                kmeans_section.content_frame, 'K-means'
            )
            km_panel.pack(fill=tk.BOTH, expand=True)
            # Compact K-medoids panel in its own section
            kmed_panel = self.kmeans_manager.create_compact_gui(
                kmedoids_section.content_frame, 'K-medoids'
            )
            kmed_panel.pack(fill=tk.BOTH, expand=True)
        
        # Create sphere visibility section in a collapsible section
        sphere_section = CollapsibleSection(self.control_frame, "🚪 Sphere Visibility", expanded=False)
        sphere_section.grid(row=11, column=0, sticky='ew', padx=5, pady=5)
        
        # Create sphere visibility frame inside the section with grid layout for canvas + scrollbar
        sphere_frame = ttk.Frame(sphere_section.content_frame)
        sphere_frame.pack(fill=tk.BOTH, expand=True, padx=5, pady=5)
        
        sphere_frame.grid_columnconfigure(0, weight=1)
        sphere_frame.grid_rowconfigure(0, weight=1)

        # Create scrollable canvas
        canvas = tk.Canvas(sphere_frame, height=280)
        canvas.grid(row=0, column=0, sticky='nsew', padx=5, pady=5)

        # Add scrollbar
        scrollbar = ttk.Scrollbar(sphere_frame, orient="vertical", command=canvas.yview)
        scrollbar.grid(row=0, column=1, sticky='ns')
        canvas.configure(yscrollcommand=scrollbar.set)

        # Create frame for toggles inside canvas
        self.toggle_frame = ttk.Frame(canvas)
        self.toggle_frame.grid_columnconfigure(0, weight=1)

        # Create window for toggle frame in canvas
        canvas_window = canvas.create_window((0, 0), window=self.toggle_frame, anchor='nw')

        # Configure canvas and scrolling
        def _configure_toggle_frame(event):
            # Update scroll region to include all toggle buttons
            canvas.configure(scrollregion=canvas.bbox("all"))
            # Set window width to match canvas
            canvas.itemconfig(canvas_window, width=canvas.winfo_width())

        self.toggle_frame.bind('<Configure>', _configure_toggle_frame)

        # Initialize sphere toggle variables
        if not hasattr(self, 'sphere_toggle_vars'):
            self.sphere_toggle_vars = {}

        # Create initial toggles
        self._update_sphere_toggles()

        # Force frame updates
        sphere_frame.update()
        sphere_frame.update_idletasks()

        # ------------------------------------------------------------------ #
        # Ellipsoid Visibility section (peer of the Sphere Visibility panel)
        # ------------------------------------------------------------------ #
        ellipsoid_section = CollapsibleSection(self.control_frame, "🥚 Ellipsoid Visibility", expanded=False)
        ellipsoid_section.grid(row=12, column=0, sticky='ew', padx=5, pady=5)
        ell_frame = ttk.Frame(ellipsoid_section.content_frame)
        ell_frame.pack(fill=tk.BOTH, expand=True, padx=5, pady=5)
        # Master on/off
        ttk.Checkbutton(
            ell_frame,
            text="Show Ellipsoids",
            variable=self.ellipsoid_master_visible,
            command=self._on_ellipsoid_master_toggle,
        ).grid(row=0, column=0, sticky='w', padx=5, pady=(2, 6))
        # Mode selector: whole-stamp vs per-tone
        mode_frame = ttk.LabelFrame(ell_frame, text="Mode")
        mode_frame.grid(row=1, column=0, sticky='ew', padx=5, pady=(0, 6))
        ttk.Radiobutton(
            mode_frame, text="Whole stamp",
            variable=self.ellipsoid_mode_var, value=EllipsoidManager.MODE_WHOLE,
            command=self._on_ellipsoid_mode_change,
        ).grid(row=0, column=0, sticky='w', padx=5, pady=2)
        ttk.Radiobutton(
            mode_frame, text="Per tone (uses Cluster column)",
            variable=self.ellipsoid_mode_var, value=EllipsoidManager.MODE_TONE,
            command=self._on_ellipsoid_mode_change,
        ).grid(row=1, column=0, sticky='w', padx=5, pady=2)
        # Per-stamp toggles container — populated dynamically on each render.
        toggles_label = ttk.Label(ell_frame, text="Per-stamp visibility:", foreground='gray')
        toggles_label.grid(row=2, column=0, sticky='w', padx=5, pady=(4, 2))
        self.ellipsoid_toggle_frame = ttk.Frame(ell_frame)
        self.ellipsoid_toggle_frame.grid(row=3, column=0, sticky='ew', padx=5, pady=2)
        self._update_ellipsoid_toggles()
        
        # No duplicate zoom controls needed - already initialized after rotation controls
        
        # Configure control frame grid
        self.control_frame.grid_columnconfigure(0, weight=1)
                    
    def _configure_window_geometry(self):
        """Calculate and set optimal window size and position based on screen dimensions."""
        try:
            # Get available screen dimensions
            screen_width = self.root.winfo_screenwidth()
            screen_height = self.root.winfo_screenheight()
            
            # Default to larger size for multi-monitor setups (1600x1000)
            # but scale down for smaller screens
            if screen_width >= 3000:  # Likely multi-monitor setup
                window_width = 1600
                window_height = 1000
            elif screen_width >= 1920:  # Standard desktop/larger laptop
                window_width = 1400
                window_height = 900
            else:  # Smaller screens
                window_width = min(1200, int(screen_width * 0.8))
                window_height = min(800, int(screen_height * 0.8))
            
            # Try to detect multiple monitors and position on second monitor if available
            # This is approximate since Tkinter doesn't have direct multi-monitor API
            if screen_width > 2000:  # Likely multiple monitors
                # Position on second monitor - assume first monitor ends around screen_width/2
                # This is a simplification but works for common side-by-side monitor setups
                x_position = max(screen_width // 2, screen_width - window_width - 50)
                y_position = (screen_height - window_height) // 2
            else:
                # Center on primary monitor
                x_position = (screen_width - window_width) // 2
                y_position = (screen_height - window_height) // 2
            
            # Set the geometry
            self.root.geometry(f"{window_width}x{window_height}+{x_position}+{y_position}")
            
            # Set minimum size to ensure controls remain usable
            self.root.minsize(900, 700)
        except Exception as e:
            # Fall back to default size if anything goes wrong
            print(f"Warning: Could not calculate optimal window size: {e}")
            self.root.geometry("1200x800")
    
    def _open_plotly_view(self):
        """Open an interactive Plotly view of the current data in a browser."""
        try:
            # Import the plotly viewer function
            from .plotly_viewer import open_interactive_view
            
            # Check if we have valid data
            if self.df is None or len(self.df) == 0:
                print("No data available for Plotly view")
                return
            
            # Determine if we should show trendlines and spheres
            show_trendline = False
            if hasattr(self, 'show_trendline') and self.show_trendline:
                show_trendline = self.show_trendline.get()
            
            show_polynomial = False
            if hasattr(self, 'show_polynomial') and self.show_polynomial:
                show_polynomial = self.show_polynomial.get()
            
            show_cubic = False
            if hasattr(self, 'show_cubic') and self.show_cubic:
                show_cubic = self.show_cubic.get()
            
            show_exponential = False
            if hasattr(self, 'show_exponential') and self.show_exponential:
                show_exponential = self.show_exponential.get()
            
            # Get color-filtered trendline states
            show_red_trendline = False
            if hasattr(self, 'show_red_trendline') and self.show_red_trendline:
                show_red_trendline = self.show_red_trendline.get()
            
            show_green_trendline = False
            if hasattr(self, 'show_green_trendline') and self.show_green_trendline:
                show_green_trendline = self.show_green_trendline.get()
            
            show_blue_trendline = False
            if hasattr(self, 'show_blue_trendline') and self.show_blue_trendline:
                show_blue_trendline = self.show_blue_trendline.get()
            
            show_spheres = False
            sphere_data = None
            if (
                self.show_spheres_layer.get()
                and hasattr(self, 'sphere_manager')
                and self.sphere_manager
            ):
                # Extract sphere data from sphere_manager which has access to all rows
                sphere_df = self.sphere_manager.data_df
                # Filter to rows with valid centroid data
                valid_centroids = sphere_df.dropna(subset=['Centroid_X', 'Centroid_Y', 'Centroid_Z'])
                if len(valid_centroids) > 0:
                    sphere_data = valid_centroids[['Centroid_X', 'Centroid_Y', 'Centroid_Z', 'Sphere', 'Radius']].copy()
                    
                    # Filter out spheres that are toggled off
                    visible_spheres = []
                    for idx, row in sphere_data.iterrows():
                        color_name = row.get('Sphere')
                        if pd.notna(color_name):
                            color = self.sphere_manager._get_color(str(color_name))
                        else:
                            color = 'gray'
                        # Check if this sphere color is visible
                        if self.sphere_manager.visibility_states.get(color, True):
                            visible_spheres.append(idx)
                    
                    sphere_data = sphere_data.loc[visible_spheres]
                    print(f"DEBUG: Extracted {len(sphere_data)} visible sphere definitions from sphere_manager")
                    
                    if len(sphere_data) > 0:
                        show_spheres = True
            
            # Get current rotation angles from matplotlib
            initial_elev = 30
            initial_azim = -60
            initial_roll = 0
            if hasattr(self, 'rotation_controls') and self.rotation_controls:
                initial_elev = self.rotation_controls.elevation
                initial_azim = self.rotation_controls.azimuth
                initial_roll = self.rotation_controls.roll
                print(f"Starting Plotly with matplotlib angles: elev={initial_elev:.1f}, azim={initial_azim:.1f}, roll={initial_roll:.1f}")
            
            # Get current axis limits from matplotlib to match the zoom level
            axis_ranges = None
            if hasattr(self, 'current_ax') and self.current_ax:
                try:
                    axis_ranges = {
                        'x': self.current_ax.get_xlim(),
                        'y': self.current_ax.get_ylim(),
                        'z': self.current_ax.get_zlim()
                    }
                    print(f"Syncing Plotly axis ranges with matplotlib: X={axis_ranges['x']}, Y={axis_ranges['y']}, Z={axis_ranges['z']}")
                except Exception as e:
                    print(f"Could not get axis limits: {e}")
            
            # Gather ellipsoid traces (a snapshot of the manager's current
            # state — master toggle, mode, per-stamp + per-colour visibility).
            # The manager returns a renderer-agnostic list which plotly_viewer
            # turns into go.Surface/Scatter3d traces.
            ellipsoid_traces = []
            if hasattr(self, 'ellipsoid_manager') and self.ellipsoid_manager is not None:
                try:
                    ellipsoid_traces = self.ellipsoid_manager.get_render_traces()
                    print(f"DEBUG: Exporting {len(ellipsoid_traces)} ellipsoid trace(s) to Plotly")
                except Exception as e:
                    print(f"Warning: could not fetch ellipsoid traces for Plotly: {e}")
            
            # Open the interactive view
            print(f"Opening Plotly interactive view... show_spheres={show_spheres}, sphere_data is None: {sphere_data is None}")
            if sphere_data is not None:
                print(f"DEBUG: sphere_data shape: {sphere_data.shape}, columns: {sphere_data.columns.tolist()}")
                print(f"DEBUG: sphere_data first row:\n{sphere_data.head()}")
            open_interactive_view(self.df,
                                show_trendline=show_trendline,
                                show_polynomial=show_polynomial,
                                show_cubic=show_cubic,
                                show_exponential=show_exponential,
                                show_red_trendline=show_red_trendline,
                                show_green_trendline=show_green_trendline,
                                show_blue_trendline=show_blue_trendline,
                                trendline_manager=self.trendline_manager,
                                show_spheres=show_spheres, 
                                sphere_data=sphere_data, 
                                initial_elev=initial_elev, 
                                initial_azim=initial_azim, 
                                initial_roll=initial_roll,
                                axis_ranges=axis_ranges,
                                ellipsoid_traces=ellipsoid_traces)
            
        except Exception as e:
            print(f"Error opening Plotly view: {e}")
            import traceback
            traceback.print_exc()
    
    # ── 3D Cylindrical L*C*h* view ──────────────────────────────────

    def _toggle_cylindrical_view(self):
        """Toggle in/out of the 3D cylindrical L*C*h* hue-wheel view."""
        self._cylindrical_mode = not self._cylindrical_mode
        if not self._cylindrical_mode:
            self.axis_range_changed = True
        print(f"Cylindrical L*C*h* mode: {'ON' if self._cylindrical_mode else 'OFF'}")
        # Update button text to indicate toggle state
        if hasattr(self, 'rotation_controls') and self.rotation_controls:
            btn = getattr(self.rotation_controls, '_hue_3d_btn', None)
            if btn is not None:
                try:
                    if self._cylindrical_mode:
                        btn.configure(text="🌀 Return to Scatter Plot")
                    else:
                        btn.configure(text="🌀 3D Hue Wheel (L*C*h*)")
                except Exception:
                    pass
        self.refresh_plot()

    def _identify_lch_columns(self):
        """Identify L*C*h columns in the dataframe. Returns (l_col, c_col, h_col) or None."""
        col_names = [col.lower() for col in self.df.columns]
        l_col = c_col = h_col = None
        for i, name in enumerate(col_names):
            if l_col is None and ('lightness' in name or 'l*' in name or name == 'l'):
                l_col = self.df.columns[i]
            if c_col is None and ('chroma' in name or 'c*' in name or name == 'c'):
                c_col = self.df.columns[i]
            if h_col is None and ('hue' in name or name == 'h' or name == 'h*'):
                h_col = self.df.columns[i]
        # Positional fallback (columns N=13, O=14, P=15)
        if l_col is None and len(self.df.columns) > 13:
            l_col = self.df.columns[13]
        if c_col is None and len(self.df.columns) > 14:
            c_col = self.df.columns[14]
        if h_col is None and len(self.df.columns) > 15:
            h_col = self.df.columns[15]
        if l_col and c_col and h_col:
            return l_col, c_col, h_col
        return None

    def _refresh_plot_cylindrical(self):
        """Render L*C*h* data in a 3D cylindrical coordinate system.

        Hue → angle, Chroma → radius, L* → vertical axis.
        """
        print("\n=== 3D CYLINDRICAL L*C*h* REFRESH ===")

        # ── Identify L*C*h* columns ──────────────────────────────────
        lch = self._identify_lch_columns()
        if lch is None:
            messagebox.showwarning(
                "Missing Data",
                "L*C*h columns not found in the data.\n\n"
                "Expected columns named Lightness/L*, Chroma/C*, Hue/h\n"
                "or positional columns N, O, P in the template."
            )
            self._cylindrical_mode = False
            return
        l_col, c_col, h_col = lch

        # ── Extract and validate data ────────────────────────────────
        l_data = pd.to_numeric(self.df[l_col], errors='coerce')
        c_data = pd.to_numeric(self.df[c_col], errors='coerce')
        h_data = pd.to_numeric(self.df[h_col], errors='coerce')
        valid = ~l_data.isna() & ~c_data.isna() & ~h_data.isna()

        if valid.sum() == 0:
            messagebox.showwarning("No Data", "No valid L*C*h data points found.")
            self._cylindrical_mode = False
            return

        l_vals = l_data[valid].values
        c_vals = c_data[valid].values
        h_vals = h_data[valid].values
        valid_indices = valid[valid].index.tolist()

        # ── Convert to Cartesian ─────────────────────────────────────
        h_rad = np.deg2rad(h_vals)
        x_pts = c_vals * np.cos(h_rad)
        y_pts = c_vals * np.sin(h_rad)
        z_pts = l_vals

        max_c = np.max(c_vals) * 1.15  # padding

        # ── Figure / axes setup ──────────────────────────────────────
        try:
            plt.clf()
            self.fig.clear()
        except Exception:
            self.fig = plt.figure(figsize=(14, 10))
            self.canvas.figure = self.fig

        self.fig.subplots_adjust(left=0.0, right=1.0, bottom=0.0, top=1.0)
        ax = self.fig.add_subplot(111, projection='3d')
        ax.set_position([0, 0, 1, 1])
        self.current_ax = ax

        # Zoom in closer (lower dist = larger plot in window)
        try:
            ax.dist = 6
        except AttributeError:
            pass

        # Hide the rectangular 3D box — we draw our own cylindrical frame.
        # Keep ticks but make them invisible; removing them entirely causes
        # matplotlib's 3D bbox calculation to crash with "bboxes cannot be empty".
        ax.xaxis.pane.set_visible(False)
        ax.yaxis.pane.set_visible(False)
        ax.zaxis.pane.set_visible(False)
        ax.xaxis.line.set_visible(False)
        ax.yaxis.line.set_visible(False)
        ax.zaxis.line.set_visible(False)
        ax.set_xticklabels([])
        ax.set_yticklabels([])
        ax.set_zticklabels([])
        ax.tick_params(axis='x', length=0)
        ax.tick_params(axis='y', length=0)
        ax.tick_params(axis='z', length=0)

        # ── Cylinder wireframe ──────────────────────────────────────
        theta_grid = np.linspace(0, 2 * np.pi, 180)

        # Outer cylinder wall — horizontal rings every 10 L* units
        for z_level in range(0, 101, 10):
            cx = max_c * np.cos(theta_grid)
            cy = max_c * np.sin(theta_grid)
            cz = np.full_like(cx, z_level)
            alpha = 0.35 if z_level in (0, 50, 100) else 0.15
            lw = 0.8 if z_level in (0, 50, 100) else 0.4
            ax.plot(cx, cy, cz, color='gray', alpha=alpha, linewidth=lw)

        # Inner chroma circles at floor only (for reference)
        for radius in np.linspace(max_c * 0.25, max_c * 0.75, 3):
            cx = radius * np.cos(theta_grid)
            cy = radius * np.sin(theta_grid)
            cz = np.zeros_like(cx)
            ax.plot(cx, cy, cz, color='gray', alpha=0.12, linewidth=0.4)

        # Vertical staves every 30° — forms the cylinder wall
        for angle_deg in range(0, 360, 30):
            a_rad = np.deg2rad(angle_deg)
            # Radial spoke on the floor
            ax.plot(
                [0, max_c * np.cos(a_rad)],
                [0, max_c * np.sin(a_rad)],
                [0, 0],
                color='gray', alpha=0.15, linewidth=0.4
            )
            # Vertical stave at the outer edge
            ax.plot(
                [max_c * np.cos(a_rad)] * 2,
                [max_c * np.sin(a_rad)] * 2,
                [0, 100],
                color='gray', alpha=0.25, linewidth=0.6
            )
            # Hue degree label just outside the floor
            ax.text(
                max_c * 1.12 * np.cos(a_rad),
                max_c * 1.12 * np.sin(a_rad),
                -2, f"{angle_deg}°",
                fontsize=8, ha='center', va='center', color='#555'
            )

        # ── Colored hue ring at floor (CIELab hue colors) ───────────
        # Use actual CIELab→sRGB conversion so ring colors match the
        # L*C*h* hue angles of the data (not HSV, which is offset ~30°).
        from colorspacious import cspace_convert
        ring_angles = np.linspace(0, 360, 360, endpoint=False)
        ring_rad = np.deg2rad(ring_angles)
        ring_x = max_c * np.cos(ring_rad)
        ring_y = max_c * np.sin(ring_rad)
        ring_z = np.full_like(ring_x, 1.0)  # Slightly above z=0
        ring_colors = []
        for h_deg in ring_angles:
            h_rad_i = np.deg2rad(h_deg)
            cos_h, sin_h = np.cos(h_rad_i), np.sin(h_rad_i)
            # Find the most saturated in-gamut CIELab colour for this hue
            # direction by stepping down from high chroma until the sRGB
            # conversion fits inside [0, 1].  This avoids the fixed-parameter
            # problem where yellow (h≈90°) looked chartreuse because
            # L*=65, C*=55 in that direction renders greenish rather than vivid
            # yellow (which needs L*≈80, C*≈80+).
            best_rgb = None
            for L_try in (80, 70, 85, 60, 90, 50):
                for C_try in range(100, 9, -10):
                    lab_try = np.array([L_try,
                                        C_try * cos_h,
                                        C_try * sin_h])
                    rgb_try = cspace_convert(lab_try, 'CIELab', 'sRGB1')
                    if np.all(rgb_try >= -0.01) and np.all(rgb_try <= 1.01):
                        best_rgb = np.clip(rgb_try, 0.0, 1.0)
                        break
                if best_rgb is not None:
                    break
            if best_rgb is None:
                best_rgb = np.array([0.5, 0.5, 0.5])  # fallback
            ring_colors.append(best_rgb)
        ax.scatter(ring_x, ring_y, ring_z, c=ring_colors, s=80, alpha=0.9,
                   edgecolors='none', zorder=5, depthshade=False)

        # ── Plot data points ─────────────────────────────────────────
        for i, idx in enumerate(valid_indices):
            row = self.df.loc[idx]
            marker = row.get('Marker', 'o')
            if pd.isna(marker):
                marker = 'o'
            color = row.get('Color', 'blue')
            if pd.isna(color):
                color = 'blue'
            marker_size = self.MARKER_SIZES.get(marker, 25)
            data_id = row.get('DataID', f'Row {idx}')

            artist = ax.scatter(
                x_pts[i], y_pts[i], z_pts[i],
                c=color, marker=marker, s=marker_size,
                label=data_id, zorder=10,
                edgecolors='black', linewidths=0.3
            )
            register_data_marker(artist, marker_size, self._marker_scale_percent)

        # ── Central L* axis with tick labels inside the cylinder ─────
        ax.plot([0, 0], [0, 0], [0, 100], color='black', linewidth=1.0,
                alpha=0.6, zorder=5)
        for l_tick in range(0, 101, 10):
            ax.text(0, max_c * 0.12, l_tick, f"{l_tick}",
                    fontsize=7, ha='left', va='center', color='black',
                    alpha=0.7, zorder=6)
        ax.text(0, 0, 105, "L*", fontsize=10, ha='center', va='bottom',
                fontweight='bold', color='black', zorder=6)

        # ── Axis configuration ───────────────────────────────────────
        ax.set_xlim(-max_c, max_c)
        ax.set_ylim(-max_c, max_c)
        ax.set_zlim(0, 100)
        ax.set_xlabel('')
        ax.set_ylabel('')
        ax.set_zlabel('')
        # Proportional aspect: keep the cylinder roughly as wide as it is tall
        # Cap z_ratio so the cylinder doesn't become a needle or a pancake
        z_ratio = 100.0 / (2.0 * max_c) if max_c > 0 else 1.0
        z_ratio = max(0.6, min(z_ratio, 1.8))  # keep between 0.6 and 1.8
        ax.set_box_aspect([1, 1, z_ratio])

        sheet_label = getattr(self, 'sheet_name', None)
        title = f"3D Hue Wheel — {len(valid_indices)} points"
        if sheet_label:
            title += f" — {sheet_label}"
        ax.set_title(title, fontsize=13, fontweight='bold', pad=10)

        # ── Apply rotation from controls ─────────────────────────────
        if hasattr(self, 'rotation_controls') and self.rotation_controls:
            try:
                elev = self.rotation_controls.elevation
                azim = self.rotation_controls.azimuth
                roll = self.rotation_controls.roll
                try:
                    ax.view_init(elev=elev, azim=azim, roll=roll)
                except TypeError:
                    ax.view_init(elev=elev, azim=azim)
            except Exception:
                ax.view_init(elev=25, azim=-45)
        else:
            ax.view_init(elev=25, azim=-45)

        # ── Update managers ──────────────────────────────────────────
        if hasattr(self, 'zoom_controls') and self.zoom_controls:
            self.zoom_controls.update_axes_reference(ax)
        if self.highlight_manager:
            self.highlight_manager.update_references(ax, self.df, self.use_rgb)

        # ── Draw ─────────────────────────────────────────────────────
        try:
            self.canvas.draw()
        except Exception:
            self.canvas.draw_idle()

        print(f"=== 3D cylindrical refresh complete ({len(valid_indices)} points) ===")

    def _open_hue_wheel_view(self):
        """Open the Hue Wheel polar plot viewer."""
        try:
            # Close any existing hue wheel viewer first
            if hasattr(self, '_hue_wheel_viewer') and self._hue_wheel_viewer is not None:
                try:
                    if hasattr(self._hue_wheel_viewer, 'root'):
                        self._hue_wheel_viewer.root.destroy()
                    print("DEBUG: Closed previous Hue Wheel instance")
                except:
                    pass
                self._hue_wheel_viewer = None
            
            # Import the hue wheel viewer function
            from .hue_wheel_view import open_hue_wheel_view
            
            # Check if we have valid data
            if self.df is None or len(self.df) == 0:
                print("No data available for Hue Wheel view")
                from tkinter import messagebox
                messagebox.showwarning("No Data", "No color data available to visualize.")
                return
            
            print(f"Opening Hue Wheel view with {len(self.df)} data points...")
            
            # Open the hue wheel viewer and store the instance
            self._hue_wheel_viewer = open_hue_wheel_view(parent=self.root, dataframe=self.df)
            
        except Exception as e:
            print(f"Error opening Hue Wheel view: {e}")
            import traceback
            traceback.print_exc()
            from tkinter import messagebox
            messagebox.showerror("Error", f"Failed to open Hue Wheel view:\n\n{str(e)}")
    
    def cleanup_and_exit(self):
        # App cleanup and shutdown handler
        print(f"Plot_3D closing (embedded mode: {self.is_embedded})...")
        
        # Clean up parent window reference if stored (macOS fix)
        if hasattr(self, '_parent_window'):
            self._parent_window = None
        
        try:
            if hasattr(self, 'custom_delta_e_calculator'):
                self.custom_delta_e_calculator.save_to_file()
                
            if hasattr(self, 'kmeans_manager'):
                self.kmeans_manager.save_to_file()
                
            if hasattr(self, 'delta_e_manager'):
                self.delta_e_manager.save_to_file()
                
            # Save zoom presets before exit
            if hasattr(self, 'zoom_controls'):
                try:
                    self.zoom_controls.save_presets_to_file()
                    print("Saved zoom presets")
                except Exception as e:
                    print(f"Warning: Error saving zoom presets: {str(e)}")
                
        except Exception as e:
            print(f"Warning: Error during manager cleanup: {str(e)}")
        
        if hasattr(self, 'file_opener_state'):
            print("File opener status - Attempted: {}, Completed: {}, Error: {}".format(
                self.file_opener_state.get('attempted', False),
                self.file_opener_state.get('completed', False),
                self.file_opener_state.get('error', None)
            ))
        
        # Close hue wheel viewer if open
        if hasattr(self, '_hue_wheel_viewer') and self._hue_wheel_viewer is not None:
            try:
                if hasattr(self._hue_wheel_viewer, 'root'):
                    self._hue_wheel_viewer.root.destroy()
                print("Closed Hue Wheel viewer")
            except Exception as e:
                print(f"Warning: Error closing Hue Wheel: {e}")
        
        try:
            plt.close('all')
        except Exception as e:
            print(f"Warning: Error closing plots: {str(e)}")
            
        try:
            self.root.destroy()
        except Exception as e:
            print(f"Warning: Error destroying root window: {str(e)}")
        
        # Only exit the entire application if running standalone
        if not self.is_embedded:
            print("Standalone mode - exiting application")
            sys.exit(0)
        else:
            print("Embedded mode - Plot_3D window closed, parent app continues")

    def _on_label_type_changed(self):
        """Handle axis label type toggle (LAB/RGB/CMY)."""
        new_type = self._label_type_var.get()
        self.label_type = new_type
        self.use_rgb = (new_type in ['RGB', 'CMY'])
        print(f"Axis labels changed to: {new_type}")
        self.refresh_plot()

    def _rotation_changed_callback(self):
        """Handle rotation changes from rotation controls"""
        try:
            # Special handling for rotation controls to avoid full refresh
            if not hasattr(self, 'rotation_controls') or self.rotation_controls is None:
                print("Rotation controls not yet initialized, skipping callback")
                return
                
            # Get rotation values directly from controls
            elev = self.rotation_controls.elevation
            azim = self.rotation_controls.azimuth
            roll = self.rotation_controls.roll
                
            # Try direct rotation first for better performance
            if self._apply_rotation(elev, azim, roll):
                print(f"Applied rotation directly (fast path): elev={elev}, azim={azim}, roll={roll}")
            else:
                # Fall back to full refresh if direct rotation fails
                self.refresh_plot()
        except Exception as e:
            print(f"Error during rotation control callback: {e}")
            
    def _on_axis_range_changed(self):
        """Handle axis range changes from controls."""
        # Set flag to indicate axis ranges were manually changed
        self.axis_range_changed = True
        # Refresh the plot with the new ranges
        self.refresh_plot()
    
    def _on_zoom_change(self, axis_ranges=None):
        """Handle zoom changes from the zoom controls.
        
        Args:
            axis_ranges: Optional dictionary containing axis min/max values
                         when loading a complete view preset
        """
        try:
            # This is called when zoom is changed through the zoom controls
            # We don't need to do a full refresh because the zoom controls
            # already update the plot. We just need to update any related UI
            
            if (not self._cylindrical_mode and not self._is_2d_mode()
                    and hasattr(self.current_ax, 'get_zlim')):
                self._apply_cartesian_aspect(self.current_ax)
                # Keep the user's zoom center, but synchronize the adjusted limits.
                self.zoom_controls.current_xlim = self.current_ax.get_xlim()
                self.zoom_controls.current_ylim = self.current_ax.get_ylim()
                self.zoom_controls.current_zlim = self.current_ax.get_zlim()
                self.canvas.draw_idle()

            # If axis ranges were provided (from a preset load)
            if axis_ranges:
                print(f"Updating axis ranges from preset: {axis_ranges}")
                # Update the axis control variables
                for axis in ['x', 'y', 'z']:
                    min_key = f'{axis}_min'
                    max_key = f'{axis}_max'
                    if min_key in axis_ranges and max_key in axis_ranges:
                        self.axis_vars[min_key].set(axis_ranges[min_key])
                        self.axis_vars[max_key].set(axis_ranges[max_key])
                
                # Update rotation controls with new view if available (3D only)
                if (hasattr(self, 'rotation_controls') and hasattr(self, 'current_ax')
                        and not self._is_2d_mode() and hasattr(self.current_ax, 'elev')):
                    self.rotation_controls.update_values(
                        self.current_ax.elev,
                        self.current_ax.azim,
                        self.current_ax.roll if hasattr(self.current_ax, 'roll') else 0
                    )
        except Exception as e:
            print(f"Error in zoom change handler: {e}")
    
    def _get_platform_open_command(self):
        """
        Get the platform-specific command to open a file with its default application.
        
        Returns:
            tuple: (command, extra_args) where command is the platform-specific command,
                  and extra_args is a list of additional arguments to pass before the filename.
        """
        system = platform.system()
        
        if system == 'Darwin':  # macOS
            # On macOS, the 'open' command is used to open files with default applications
            # The -g flag prevents the opener from taking focus (more stable)
            return 'open', ['-g']
            
        elif system == 'Windows':
            # On Windows, 'start' is a shell command, not an executable
            # The empty string as the first argument prevents the command window from opening
            return 'start', ['""']
            
        elif system == 'Linux':
            # Try different commands that might be available on Linux
            for cmd in ['xdg-open', 'gnome-open', 'kde-open']:
                try:
                    if subprocess.run(['which', cmd], 
                                     stdout=subprocess.DEVNULL, 
                                     stderr=subprocess.DEVNULL).returncode == 0:
                        return cmd, []
                except:
                    pass
                    
        # Return None, [] if we can't determine the command
        print(f"Warning: Could not determine file open command for {system} platform")
        return None, []
    
    def _open_file_immediate(self, file_path):
        """
        Open .ods file immediately using LibreOffice.
        
        Args:
            file_path: Path to the file to open
            
        Returns:
            bool: True if file was opened successfully, False otherwise
        """
        try:
            print(f"Opening file immediately with LibreOffice: {file_path}")
            if platform.system() == 'Darwin':
                # Use LibreOffice on macOS
                try:
                    # First try with soffice command (LibreOffice binary)
                    process = subprocess.Popen(
                        ['soffice', file_path],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        start_new_session=True
                    )
                    print("Successfully launched LibreOffice using soffice command")
                    self.file_opened = True
                    return True
                except Exception as e:
                    print(f"soffice command failed: {e}, trying direct LibreOffice path")
                    try:
                        # Try direct path to LibreOffice
                        process = subprocess.Popen(
                            ['/Applications/LibreOffice.app/Contents/MacOS/soffice', file_path],
                            stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL,
                            start_new_session=True
                        )
                        print("Successfully launched LibreOffice using direct path")
                        self.file_opened = True
                        return True
                    except Exception as e:
                        print(f"Failed to open with LibreOffice: {e}, trying default handler")
                        # Fall back to default handler as last resort
                        try:
                            subprocess.Popen(
                                ['open', file_path],
                                stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL,
                                start_new_session=True
                            )
                            print("Successfully launched with default handler")
                            self.file_opened = True
                            return True
                        except Exception as e:
                            print(f"Default open failed: {e}")
                            return False
            elif platform.system() == 'Windows':
                try:
                    # Try LibreOffice on Windows
                    subprocess.Popen(
                        ['soffice', file_path],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        start_new_session=True
                    )
                    print("Successfully launched LibreOffice on Windows")
                    self.file_opened = True
                    return True
                except:
                    # Fallback to default Windows handler
                    os.startfile(file_path)
                    print("Launched with default Windows handler")
                    self.file_opened = True
                    return True
            else:
                # Linux handlers with LibreOffice first
                commands = ['soffice', 'libreoffice', 'xdg-open', 'gnome-open', 'kde-open']
                for cmd in commands:
                    try:
                        subprocess.Popen(
                            [cmd, file_path],
                            stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL,
                            start_new_session=True
                        )
                        print(f"Successfully launched with {cmd}")
                        self.file_opened = True
                        return True
                    except:
                        continue
                        
            # If we get here, all immediate methods failed
            print("All file opening methods failed")
            return False
        except Exception as e:
            print(f"Error in immediate file opening: {str(e)}")
            return False


if __name__ == '__main__':
    Plot3DApp()
