"""
VPlot — Analog Circuit Waveform Viewer
CSV / VCSV / PSF ASCII  —  IEEE-style publication-quality output
Features: SI-prefix axes, editable labels, CJK legend, split/merge subplots,
          zoom back/forward, SVG/PDF/EPS/PNG export.
"""

from dataclasses import replace
from typing import Optional
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from pathlib import Path
from collections import defaultdict

import numpy as np
from matplotlib.axes import Axes
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg, NavigationToolbar2Tk
from matplotlib.figure import Figure
from matplotlib.lines import Line2D

from .export_dialog import ExportDialog
from .parsers import load_file, WaveformData
from .plotting import (
    LEGEND_LOCATIONS, PALETTE_CHOICES, SI_PREFIXES, LogDataError, PlotStyle, PlotView,
    default_groups, export_waveforms, figure_minus, group_signals, plain_tick_axes,
    render_waveforms, apply_plot_style, refresh_axis_labels, si_format, signal_color,
    signal_indices, valid_limits,
)

# ── Light academic theme ──────────────────────────────────────────
THEME = {
    "bg":         "#F4F4F4",
    "bg2":        "#EBEBEB",
    "fg":         "#1A1A1A",
    "fg_dim":     "#777777",
    "accent":     "#1565C0",
    "accent2":    "#C62828",
    "border":     "#C8C8C8",
    "toolbar_bg": "#DCDCDC",
    "range_bg":   "#E8E8E8",
    "entry_bg":   "#FFFFFF",
}

def _parse_float(s: str):
    """Parse user-entered float, supporting SI suffixes (1n, 2.5u, 3M …)."""
    s = s.strip()
    suffix_map = {"f":1e-15,"p":1e-12,"n":1e-9,"u":1e-6,"m":1e-3,
                  "k":1e3,"K":1e3,"M":1e6,"G":1e9,"T":1e12}
    if s and s[-1] in suffix_map:
        return float(s[:-1]) * suffix_map[s[-1]]
    return float(s)


def _si_range_str(value: float) -> str:
    """Format a value with SI prefix for the range toolbar entries."""
    if value == 0:
        return "0"
    av = abs(value)
    for scale, prefix in SI_PREFIXES:
        if av < scale * 1000:
            num = value / scale
            return f"{num:.6g}{prefix}"
    return f"{value:.6g}"


# ══════════════════════════════════════════════════════════════════
class WaveformViewer(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("VPlot")
        self.geometry("1500x920")
        self.minsize(1000, 640)

        self.data: Optional[WaveformData] = None
        self.checked_signals: dict[str, tk.BooleanVar] = {}
        self._signal_indices: dict[str, int] = {}
        self._label_vars: dict[str, tk.StringVar] = {}

        # subplot grouping (Virtuoso-style split/merge)
        self._signal_group: dict[str, int] = {}
        self._next_gid = 0

        # axis label overrides
        self._xlabel_var  = tk.StringVar(value="time [s]")
        self._manual_xlabel: Optional[str] = None
        self._manual_ylabels: dict[int, str] = {}
        self._view = PlotView({}, {})

        # range toolbar vars
        self._xmin_var = tk.StringVar()
        self._xmax_var = tk.StringVar()
        self._ymin_var = tk.StringVar()
        self._ymax_var = tk.StringVar()
        self._active_ax_idx = 0
        self._range_updating = False   # prevent feedback loop

        # style
        self._font_size   = tk.IntVar(value=10)
        self._font_bold   = tk.BooleanVar(value=False)
        self._line_width  = tk.DoubleVar(value=1.5)
        self._use_lstyles = tk.BooleanVar(value=False)
        self._show_grid   = True
        self._show_legend = True
        self._box_frame = tk.BooleanVar(value=True)
        self._minor_ticks = tk.BooleanVar(value=False)
        self._font_family = tk.StringVar(value="Sans")
        self._legend_frame = tk.BooleanVar(value=True)
        self._legend_location = tk.StringVar(value="Upper right")
        self._logx = tk.BooleanVar(value=False)
        self._logy = tk.BooleanVar(value=False)
        self._palette = tk.StringVar(value="Default")

        self.mode = "navigate"
        self.cursor_markers: list[dict] = []
        self.crosshair_lines: list = []
        self.axes: list[Axes] = []
        self.recent_files: list[str] = []

        self._apply_theme()
        self._build_ui()
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    # ── Theme ──────────────────────────────────────────────────────
    def _apply_theme(self):
        self.configure(bg=THEME["bg"])
        s = ttk.Style(self)
        s.theme_use("clam")
        s.configure(".", background=THEME["bg"], foreground=THEME["fg"],
                    bordercolor=THEME["border"], focuscolor=THEME["accent"])
        s.configure("TFrame",      background=THEME["bg"])
        s.configure("TLabel",      background=THEME["bg"], foreground=THEME["fg"])
        s.configure("TButton",     background=THEME["bg2"], foreground=THEME["fg"],
                    borderwidth=1, relief="flat", padding=(8,4))
        s.map("TButton",
              background=[("active",THEME["border"]),("pressed",THEME["accent"])],
              foreground=[("active",THEME["fg"])])
        s.configure("TCheckbutton", background=THEME["bg2"], foreground=THEME["fg"],
                    indicatorbackground="white", indicatorforeground=THEME["accent"])
        s.map("TCheckbutton", background=[("active",THEME["bg2"])],
              indicatorbackground=[("selected",THEME["accent"])])
        s.configure("Toolbar.TFrame",  background=THEME["toolbar_bg"])
        s.configure("Range.TFrame",    background=THEME["range_bg"])
        s.configure("Toolbar.TButton", background=THEME["toolbar_bg"],
                    foreground=THEME["fg"], padding=(10,5), borderwidth=0, width=0)
        s.map("Toolbar.TButton",
              background=[("active",THEME["border"])], relief=[("active","flat")])
        s.configure("Active.Toolbar.TButton",
                    background=THEME["accent"], foreground="white")
        s.configure("Range.TButton",  background=THEME["range_bg"],
                    foreground=THEME["fg"], padding=(6,3), borderwidth=1, width=0)
        s.map("Range.TButton", background=[("active",THEME["border"])])
        s.configure("Panel.TFrame",    background=THEME["bg2"])
        s.configure("Panel.TLabel",    background=THEME["bg2"], foreground=THEME["fg"])
        s.configure("PanelDim.TLabel", background=THEME["bg2"], foreground=THEME["fg_dim"])
        s.configure("Measure.TLabel",  background=THEME["bg2"], foreground=THEME["accent"],
                    font=("Consolas",9))
        s.configure("Status.TLabel",   background=THEME["toolbar_bg"],
                    foreground=THEME["fg_dim"], font=("Consolas",9))
        s.configure("RangeStatus.TLabel", background=THEME["range_bg"],
                    foreground=THEME["fg_dim"], font=("Consolas",9))
        s.configure("Title.TLabel",    background=THEME["bg2"], foreground=THEME["accent"],
                    font=("Segoe UI",9,"bold"))

    # ── UI Build ───────────────────────────────────────────────────
    def _build_ui(self):
        self._build_menu()
        main = ttk.PanedWindow(self, orient=tk.HORIZONTAL)
        self._build_signal_panel(main)
        self._build_plot_area(main)
        self._build_toolbar()
        self._build_range_toolbar()
        self._build_status_bar()
        main.pack(fill=tk.BOTH, expand=True)

    # ── Menu ───────────────────────────────────────────────────────
    def _build_menu(self):
        mb = tk.Menu(self, bg=THEME["bg2"], fg=THEME["fg"],
                     activebackground=THEME["accent"], activeforeground="white",
                     borderwidth=0)
        fm_ = tk.Menu(mb, tearoff=0, bg=THEME["bg2"], fg=THEME["fg"],
                      activebackground=THEME["accent"], activeforeground="white")
        fm_.add_command(label="Open File…", accelerator="Ctrl+O",
                        command=self._open_file)
        fm_.add_separator()
        for fmt in ["PNG","PDF","SVG","EPS"]:
            fm_.add_command(label=f"Export {fmt}…",
                            command=lambda f=fmt.lower(): self._export(f))
        fm_.add_separator()
        fm_.add_command(label="Exit", command=self._on_close)
        mb.add_cascade(label="File", menu=fm_)

        vm = tk.Menu(mb, tearoff=0, bg=THEME["bg2"], fg=THEME["fg"],
                     activebackground=THEME["accent"], activeforeground="white")
        vm.add_command(label="Toggle Grid",   command=self._toggle_grid)
        vm.add_command(label="Toggle Legend", command=self._toggle_legend)
        vm.add_command(label="Auto Scale",    accelerator="Home",
                       command=self._auto_scale)
        vm.add_separator()
        vm.add_command(label="Select All",    command=self._select_all)
        vm.add_command(label="Deselect All",  command=self._deselect_all)
        vm.add_separator()
        vm.add_command(label="Reset Subplot Layout", command=self._reset_groups)
        mb.add_cascade(label="View", menu=vm)

        self.config(menu=mb)
        self.bind("<Control-o>", lambda e: self._open_file())
        self.bind("<Home>",      lambda e: self._auto_scale())

    # ── Main toolbar ───────────────────────────────────────────────
    def _build_toolbar(self):
        tb = ttk.Frame(self, style="Toolbar.TFrame")
        tb.pack(fill=tk.X)
        ttk.Button(tb, text="Open", style="Toolbar.TButton",
                   command=self._open_file).pack(side=tk.LEFT, padx=2, pady=3)
        ttk.Separator(tb, orient=tk.VERTICAL).pack(
            side=tk.LEFT, fill=tk.Y, padx=6, pady=4)

        self._mode_buttons: dict[str, ttk.Button] = {}
        for mn, ml in [("navigate","Select"),("pan","Pan"),
                       ("zoom","Zoom"),("cursor","Cursor")]:
            btn = ttk.Button(tb, text=ml, style="Toolbar.TButton",
                             command=lambda m=mn: self._set_mode(m))
            btn.pack(side=tk.LEFT, padx=2, pady=3)
            self._mode_buttons[mn] = btn

        ttk.Separator(tb, orient=tk.VERTICAL).pack(
            side=tk.LEFT, fill=tk.Y, padx=6, pady=4)
        ttk.Button(tb, text="Home", style="Toolbar.TButton",
                   command=self._auto_scale).pack(side=tk.LEFT, padx=2, pady=3)
        ttk.Button(tb, text="Back", style="Toolbar.TButton",
                   command=self._nav_back).pack(side=tk.LEFT, padx=2, pady=3)
        ttk.Button(tb, text="Fwd",  style="Toolbar.TButton",
                   command=self._nav_forward).pack(side=tk.LEFT, padx=2, pady=3)

        ttk.Separator(tb, orient=tk.VERTICAL).pack(
            side=tk.LEFT, fill=tk.Y, padx=6, pady=4)
        for fmt in ["PNG","PDF","SVG","EPS"]:
            ttk.Button(tb, text=fmt, style="Toolbar.TButton",
                       command=lambda f=fmt.lower(): self._export(f)
                       ).pack(side=tk.LEFT, padx=2, pady=3)

        self._file_label = ttk.Label(tb, text="  No file loaded",
                                     style="Status.TLabel")
        self._file_label.pack(side=tk.RIGHT, padx=10)
        self._set_mode("navigate")

    # ── Range toolbar ──────────────────────────────────────────────
    def _build_range_toolbar(self):
        rt = ttk.Frame(self, style="Range.TFrame")
        rt.pack(fill=tk.X)

        def _entry(parent, var, w=11):
            e = tk.Entry(parent, textvariable=var, width=w,
                         bg=THEME["entry_bg"], fg=THEME["fg"],
                         font=("Consolas",9), relief="solid", bd=1,
                         insertbackground=THEME["fg"])
            return e

        xbar = ttk.Frame(rt, style="Range.TFrame")
        ybar = ttk.Frame(rt, style="Range.TFrame")
        xbar.grid(row=0, column=0, sticky="w")
        ybar.grid(row=0, column=1, sticky="w")

        # ── X ──────────────────────────────────────────────────────
        ttk.Label(xbar, text=" X label:", style="RangeStatus.TLabel").pack(
            side=tk.LEFT, padx=(8,2), pady=3)
        self._xlabel_entry = _entry(xbar, self._xlabel_var, w=14)
        self._xlabel_entry.pack(side=tk.LEFT, padx=2, pady=3)
        self._xlabel_entry.bind("<Return>",   lambda e: self._apply_xlabel())
        self._xlabel_entry.bind("<FocusOut>", lambda e: self._apply_xlabel())

        ttk.Separator(xbar, orient=tk.VERTICAL).pack(
            side=tk.LEFT, fill=tk.Y, padx=6, pady=4)

        ttk.Label(xbar, text="X range:", style="RangeStatus.TLabel").pack(
            side=tk.LEFT, padx=(2,2), pady=3)
        self._xmin_entry = _entry(xbar, self._xmin_var)
        self._xmin_entry.pack(side=tk.LEFT, padx=2, pady=3)
        ttk.Label(xbar, text="~", style="RangeStatus.TLabel").pack(side=tk.LEFT)
        self._xmax_entry = _entry(xbar, self._xmax_var)
        self._xmax_entry.pack(side=tk.LEFT, padx=2, pady=3)
        ttk.Button(xbar, text="Apply", style="Range.TButton",
                   command=self._apply_xrange).pack(side=tk.LEFT, padx=2)
        ttk.Button(xbar, text="Auto",  style="Range.TButton",
                   command=self._auto_xrange).pack(side=tk.LEFT, padx=2)
        for e in (self._xmin_entry, self._xmax_entry):
            e.bind("<Return>", lambda ev: self._apply_xrange())

        ttk.Separator(xbar, orient=tk.VERTICAL).pack(
            side=tk.LEFT, fill=tk.Y, padx=8, pady=4)

        # ── Y ──────────────────────────────────────────────────────
        ttk.Label(ybar, text=" Y label:", style="RangeStatus.TLabel").pack(
            side=tk.LEFT, padx=(2,2), pady=3)
        self._ylabel_active_var = tk.StringVar(value="[V]")
        self._ylabel_entry = _entry(ybar, self._ylabel_active_var, w=10)
        self._ylabel_entry.pack(side=tk.LEFT, padx=2, pady=3)
        self._ylabel_entry.bind("<Return>",   lambda e: self._apply_ylabel())
        self._ylabel_entry.bind("<FocusOut>", lambda e: self._apply_ylabel())

        ttk.Separator(ybar, orient=tk.VERTICAL).pack(
            side=tk.LEFT, fill=tk.Y, padx=4, pady=4)

        ttk.Label(ybar, text="Y range:", style="RangeStatus.TLabel").pack(
            side=tk.LEFT, padx=(2,2), pady=3)
        self._ymin_entry = _entry(ybar, self._ymin_var)
        self._ymin_entry.pack(side=tk.LEFT, padx=2, pady=3)
        ttk.Label(ybar, text="~", style="RangeStatus.TLabel").pack(side=tk.LEFT)
        self._ymax_entry = _entry(ybar, self._ymax_var)
        self._ymax_entry.pack(side=tk.LEFT, padx=2, pady=3)
        ttk.Button(ybar, text="Apply", style="Range.TButton",
                   command=self._apply_yrange).pack(side=tk.LEFT, padx=2)
        ttk.Button(ybar, text="Auto",  style="Range.TButton",
                   command=self._auto_yrange).pack(side=tk.LEFT, padx=2)
        for e in (self._ymin_entry, self._ymax_entry):
            e.bind("<Return>", lambda ev: self._apply_yrange())

        # subplot indicator with prev/next
        ttk.Separator(ybar, orient=tk.VERTICAL).pack(
            side=tk.LEFT, fill=tk.Y, padx=6, pady=4)
        ttk.Button(ybar, text="◄", style="Range.TButton",
                   command=self._prev_subplot).pack(side=tk.LEFT, padx=1)
        self._subplot_label = ttk.Label(ybar, text="—", style="RangeStatus.TLabel",
                                        width=7, anchor="center")
        self._subplot_label.pack(side=tk.LEFT)
        ttk.Button(ybar, text="►", style="Range.TButton",
                   command=self._next_subplot).pack(side=tk.LEFT, padx=1)

        def arrange(event):
            row = int(event.width < xbar.winfo_reqwidth() + ybar.winfo_reqwidth())
            if ybar.grid_info()["row"] != row:
                ybar.grid_configure(row=row, column=1 - row)

        rt.bind("<Configure>", arrange)

    # ── Signal panel ───────────────────────────────────────────────
    def _build_signal_panel(self, parent):
        panel = ttk.Frame(parent, style="Panel.TFrame", width=260)
        parent.add(panel, weight=0)

        ttk.Label(panel, text="SIGNALS", style="Title.TLabel").pack(
            fill=tk.X, padx=10, pady=(10,4))

        signals = ttk.Frame(panel, style="Panel.TFrame")
        signals.pack(fill=tk.BOTH, expand=True)
        sig_cv = tk.Canvas(signals, bg=THEME["bg2"], highlightthickness=0, width=240, height=1)
        sig_sb = ttk.Scrollbar(signals, orient=tk.VERTICAL, command=sig_cv.yview)
        self._signal_inner = ttk.Frame(sig_cv, style="Panel.TFrame")
        self._signal_inner.bind(
            "<Configure>",
            lambda e: sig_cv.configure(scrollregion=sig_cv.bbox("all")))
        sig_cv.create_window((0,0), window=self._signal_inner, anchor="nw")
        sig_cv.configure(yscrollcommand=sig_sb.set)
        sig_sb.pack(side=tk.RIGHT, fill=tk.Y)
        sig_cv.pack(side=tk.TOP, fill=tk.BOTH, expand=True, padx=5)
        sig_cv.bind("<Enter>", lambda e: sig_cv.bind_all(
            "<MouseWheel>",
            lambda ev: sig_cv.yview_scroll(-1*(ev.delta//120),"units")))
        sig_cv.bind("<Leave>", lambda e: sig_cv.unbind_all("<MouseWheel>"))

        # Measurements
        ttk.Separator(panel, orient=tk.HORIZONTAL).pack(fill=tk.X, padx=10, pady=5)
        ttk.Label(panel, text="MEASUREMENTS", style="Title.TLabel").pack(
            fill=tk.X, padx=10, pady=(4,4))
        mf = ttk.Frame(panel, style="Panel.TFrame")
        mf.pack(fill=tk.X, padx=10)
        self._measure_labels: dict[str, ttk.Label] = {}
        for key in ["Signal","Min","Max","Vpp","RMS","Freq","Mean"]:
            row = ttk.Frame(mf, style="Panel.TFrame"); row.pack(fill=tk.X, pady=1)
            ttk.Label(row, text=f"{key}:", style="PanelDim.TLabel",
                      width=8).pack(side=tk.LEFT)
            lbl = ttk.Label(row, text="--", style="Measure.TLabel")
            lbl.pack(side=tk.LEFT, padx=4)
            self._measure_labels[key] = lbl

        # Style
        ttk.Separator(panel, orient=tk.HORIZONTAL).pack(fill=tk.X, padx=10, pady=5)
        ttk.Label(panel, text="STYLE", style="Title.TLabel").pack(
            fill=tk.X, padx=10, pady=(4,4))
        sf = ttk.Frame(panel, style="Panel.TFrame")
        sf.pack(fill=tk.X, padx=10, pady=(0,6))

        r1 = ttk.Frame(sf, style="Panel.TFrame"); r1.pack(fill=tk.X, pady=2)
        ttk.Label(r1, text="Font size:", style="PanelDim.TLabel", width=10).pack(side=tk.LEFT)
        self._fs_lbl = ttk.Label(r1, text="10", style="Measure.TLabel", width=3)
        self._fs_lbl.pack(side=tk.RIGHT)
        tk.Scale(r1, from_=7, to=20, orient=tk.HORIZONTAL,
                 variable=self._font_size, showvalue=False,
                 bg=THEME["bg2"], fg=THEME["fg"], troughcolor=THEME["border"],
                 highlightthickness=0, relief="flat",
                 command=lambda v: (self._fs_lbl.configure(text=str(int(float(v)))),
                                    self._update_style())
                 ).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=4)

        r2 = ttk.Frame(sf, style="Panel.TFrame"); r2.pack(fill=tk.X, pady=2)
        ttk.Checkbutton(r2, text="Bold font", variable=self._font_bold,
                        command=self._update_style, style="TCheckbutton").pack(side=tk.LEFT)

        r3 = ttk.Frame(sf, style="Panel.TFrame"); r3.pack(fill=tk.X, pady=2)
        ttk.Label(r3, text="Line width:", style="PanelDim.TLabel", width=10).pack(side=tk.LEFT)
        self._lw_lbl = ttk.Label(r3, text="1.5", style="Measure.TLabel", width=4)
        self._lw_lbl.pack(side=tk.RIGHT)
        tk.Scale(r3, from_=0.5, to=6.0, resolution=0.5, orient=tk.HORIZONTAL,
                 variable=self._line_width, showvalue=False,
                 bg=THEME["bg2"], fg=THEME["fg"], troughcolor=THEME["border"],
                 highlightthickness=0, relief="flat",
                 command=lambda v: (self._lw_lbl.configure(text=f"{float(v):.1f}"),
                                    self._update_style())
                 ).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=4)

        r4 = ttk.Frame(sf, style="Panel.TFrame"); r4.pack(fill=tk.X, pady=2)
        ttk.Checkbutton(r4, text="B&W line styles",
                        variable=self._use_lstyles,
                        command=self._update_style, style="TCheckbutton").pack(side=tk.LEFT)

        def checks(*settings):
            row = ttk.Frame(sf, style="Panel.TFrame")
            row.pack(fill=tk.X, pady=2)
            for label, variable, command in settings:
                ttk.Checkbutton(row, text=label, variable=variable, command=command).pack(
                    side=tk.LEFT, padx=(0, 7))

        def choices(label, variable, values, command):
            row = ttk.Frame(sf, style="Panel.TFrame")
            row.pack(fill=tk.X, pady=2)
            ttk.Label(row, text=label, style="PanelDim.TLabel", width=10).pack(side=tk.LEFT)
            combo = ttk.Combobox(row, textvariable=variable, values=values,
                                 state="readonly", width=13)
            combo.pack(side=tk.LEFT, fill=tk.X, expand=True)
            combo.bind("<<ComboboxSelected>>", lambda event: command())

        checks(("Box frame", self._box_frame, self._update_style),
               ("Minor ticks", self._minor_ticks, self._update_style))
        checks(("Log X", self._logx, self._change_scale),
               ("Log Y", self._logy, self._change_scale))
        checks(("Legend frame", self._legend_frame, self._update_style))
        choices("Font", self._font_family, ("Sans", "Serif"), self._update_style)
        choices("Legend", self._legend_location,
                tuple(loc.capitalize() for loc in LEGEND_LOCATIONS), self._update_style)
        choices("Palette", self._palette, tuple(PALETTE_CHOICES), self._change_palette)

    # ── Plot area ──────────────────────────────────────────────────
    def _build_plot_area(self, parent):
        pf = ttk.Frame(parent)
        parent.add(pf, weight=1)
        self.fig = Figure(facecolor="white", dpi=100)
        self.fig.subplots_adjust(left=0.09, right=0.97, top=0.96,
                                  bottom=0.08, hspace=0.30)
        self.canvas = FigureCanvasTkAgg(self.fig, master=pf)
        widget = self.canvas.get_tk_widget()
        widget.pack(fill=tk.BOTH, expand=True)
        widget.bind("<Map>", lambda event: widget.after_idle(self._sync_canvas_size), add="+")
        self._hidden_tb_frame = ttk.Frame(pf)
        self.nav_toolbar = NavigationToolbar2Tk(self.canvas, self._hidden_tb_frame)
        self.canvas.mpl_connect("motion_notify_event", self._on_mouse_move)
        self.canvas.mpl_connect("button_press_event", self._on_click)

    def _sync_canvas_size(self):
        # The Tk backend can change DPI while mapping a canvas that already fills its pane.
        # Synchronize the buffer if Tk kept the pane size and did not send another resize.
        widget = self.canvas.get_tk_widget()
        size = widget.winfo_width(), widget.winfo_height()
        if size != self.canvas.get_width_height(physical=True):
            widget.event_generate("<Configure>", width=size[0], height=size[1])

    def _build_status_bar(self):
        sb = ttk.Frame(self, style="Toolbar.TFrame")
        sb.pack(fill=tk.X, side=tk.BOTTOM)
        self._status_label = ttk.Label(sb, text="Ready", style="Status.TLabel")
        self._status_label.pack(side=tk.LEFT, padx=10, pady=3)
        self._cursor_label = ttk.Label(sb, text="", style="Status.TLabel")
        self._cursor_label.pack(side=tk.RIGHT, padx=10, pady=3)

    # ── File operations ────────────────────────────────────────────
    def _open_file(self):
        fp = filedialog.askopenfilename(
            title="Open Waveform File",
            filetypes=[("All Supported","*.csv *.vcsv *.psf *.txt *.dat *.tsv "
                                        "*.tran *.ac *.dc *.noise"),
                       ("CSV","*.csv"),("VCSV","*.vcsv"),
                       ("PSF ASCII","*.psf *.tran *.ac *.dc *.noise"),
                       ("Text","*.txt *.dat *.tsv"),("All","*.*")],
        )
        if fp:
            self.open_path(fp)

    def open_path(self, fp):
        try:
            self.data = load_file(fp)
        except Exception as exc:
            messagebox.showerror("Parse Error", str(exc), parent=self)
            return
        self._file_label.configure(text=f"  {Path(fp).name}")
        self.title(f"VPlot — {Path(fp).name}")
        self._assign_default_groups()
        self._manual_xlabel = None
        self._manual_ylabels.clear()
        self._active_ax_idx = 0
        self.selected_measure_signal = None
        self._populate_signals()
        self._replot(preserve_zoom=False)
        if fp not in self.recent_files:
            self.recent_files = ([fp] + self.recent_files)[:10]

    def _export(self, fmt: str):
        if not self.axes:
            messagebox.showwarning("No Plot", "Load a file and select signals first.", parent=self)
            return
        style = self._plot_style()
        options = ExportDialog(self, fmt, self.fig.get_size_inches(), len(self.axes), style).result
        if options is None:
            return
        ext = f".{fmt}"
        fp = filedialog.asksaveasfilename(
            parent=self, defaultextension=ext,
            filetypes=[(fmt.upper(), f"*{ext}"), ("All", "*.*")],
            initialfile=f"waveform{ext}",
        )
        if not fp:
            return
        try:
            export_style = replace(style, font_size=options.pop("font_size"),
                                   line_width=options.pop("line_width"))
            export_waveforms(fp, self.data, self._plot_view(), export_style, fmt=fmt, **options)
        except (OSError, ValueError) as exc:
            messagebox.showerror("Export Error", str(exc), parent=self)
            return
        self._status_label.configure(text=f"Exported: {Path(fp).name}")

    # ── Group / subplot management ─────────────────────────────────
    def _assign_default_groups(self):
        """Group signals by unit (like initial Virtuoso layout)."""
        if not self.data: return
        self._signal_group = default_groups(self.data)
        self._next_gid = len(set(self._signal_group.values()))

    def _split_signal(self, name: str):
        """Give the signal its own subplot (Virtuoso 'New Subwindow')."""
        new_gid = self._next_gid
        self._signal_group[name] = new_gid
        self._next_gid += 1
        self._populate_signals_keep()
        self._replot()

    def _merge_signal(self, name: str, target_gid: int):
        """Move a signal into an existing group."""
        self._signal_group[name] = target_gid
        self._populate_signals_keep()
        self._replot()

    def _reset_groups(self):
        self._assign_default_groups()
        self._signal_group = {
            name: gid for name, gid in self._signal_group.items() if name in self.checked_signals
        }
        gids = set(self._signal_group.values())
        self._manual_ylabels = {
            gid: label for gid, label in self._manual_ylabels.items() if gid in gids
        }
        self._populate_signals_keep()
        self._replot()

    def _delete_signal(self, name: str):
        """Remove a signal from the view (Virtuoso-style delete)."""
        self.checked_signals.pop(name, None)
        self._signal_group.pop(name, None)
        self._label_vars.pop(name, None)
        self._populate_signals_keep()
        self._replot()

    def _populate_signals(self):
        self.checked_signals.clear()
        self._label_vars.clear()
        groups = group_signals(self._signal_group, self.data.signals)
        self._signal_indices = signal_indices(groups)
        self._populate_signals_keep()

    def _populate_signals_keep(self):
        """Rebuild signal rows while retaining selections and edited labels."""
        for widget in self._signal_inner.winfo_children():
            widget.destroy()
        if not self.data:
            return

        style = self._plot_style()
        groups = group_signals(self._signal_group, self._signal_group)
        for gid, names in groups.items():
            unit = self.data.signal_units.get(names[0], "")
            header = f"── Subplot {gid+1}  [{unit}]" if unit else f"── Subplot {gid+1}"
            ttk.Label(self._signal_inner, text=header, style="PanelDim.TLabel").pack(
                fill=tk.X, pady=(8, 2), padx=6)
            for name in names:
                self._make_signal_row(name, signal_color(style, self._signal_indices[name]))

        ttk.Label(self._signal_inner,
                  text="  ✎ Double-click label to edit\n  ⊞ Right-click to split/merge",
                  style="PanelDim.TLabel",
                  font=("Segoe UI", 8, "italic")).pack(pady=(6, 2), padx=6)

    def _apply_xlabel(self):
        if self.axes and self._xlabel_var.get() != self.axes[-1].get_xlabel():
            self._manual_xlabel = self._xlabel_var.get()
            self._update_style()

    def _apply_ylabel(self):
        if self.axes and self._ylabel_active_var.get() != self.axes[self._active_ax_idx].get_ylabel():
            gid = list(self._view.groups)[self._active_ax_idx]
            self._manual_ylabels[gid] = self._ylabel_active_var.get()
            self._update_style()

    def _make_signal_row(self, name: str, color: str):
        frame = ttk.Frame(self._signal_inner, style="Panel.TFrame")
        frame.pack(fill=tk.X, padx=6, pady=2)

        if name in self.checked_signals:
            var = self.checked_signals[name]
        else:
            var = tk.BooleanVar(value=True)
            self.checked_signals[name] = var
        ttk.Checkbutton(frame, variable=var, command=self._replot,
                        style="TCheckbutton").pack(side=tk.LEFT)

        swatch = tk.Canvas(frame, width=22, height=14,
                           bg=THEME["bg2"], highlightthickness=0)
        swatch.pack(side=tk.LEFT, padx=(2,5))
        swatch.create_line(1, 7, 21, 7, fill=color, width=2)

        if name in self._label_vars:
            sv = self._label_vars[name]
        else:
            display = self.data.signal_labels.get(name, name) if self.data else name
            sv = tk.StringVar(value=display)
            self._label_vars[name] = sv

        lbl = tk.Label(frame, textvariable=sv, fg=color, bg=THEME["bg2"],
                       font=("Consolas",9), cursor="hand2", anchor="w")
        lbl.pack(side=tk.LEFT, fill=tk.X, expand=True)
        lbl.bind("<Button-1>",
                 lambda e, n=name: self._select_measure_signal(n))
        lbl.bind("<Double-Button-1>",
                 lambda e, n=name, f=frame, l=lbl, s=sv:
                 self._start_edit_label(n, f, l, s))
        lbl.bind("<Button-3>",
                 lambda e, n=name: self._show_signal_ctx_menu(e, n))
        frame.bind("<Button-3>",
                   lambda e, n=name: self._show_signal_ctx_menu(e, n))

    def _start_edit_label(self, name, frame, lbl_widget, sv: tk.StringVar):
        lbl_widget.pack_forget()
        entry = tk.Entry(frame, textvariable=sv, bg="white", fg=THEME["fg"],
                         font=("Consolas",9), relief="solid", bd=1,
                         insertbackground=THEME["fg"], width=18)
        entry.pack(side=tk.LEFT, fill=tk.X, expand=True)
        entry.focus_set(); entry.select_range(0, tk.END)

        def _commit(ev=None):
            if not sv.get().strip(): sv.set(name)
            if self.data: self.data.signal_labels[name] = sv.get()
            entry.pack_forget()
            lbl_widget.pack(side=tk.LEFT, fill=tk.X, expand=True)
            self._update_style()
        def _cancel(ev=None):
            entry.pack_forget()
            lbl_widget.pack(side=tk.LEFT, fill=tk.X, expand=True)

        entry.bind("<Return>", _commit)
        entry.bind("<FocusOut>", _commit)
        entry.bind("<Escape>", _cancel)

    # ── Context menu for split / merge ─────────────────────────────
    def _show_signal_ctx_menu(self, event, name: str):
        if not self.data: return
        menu = tk.Menu(self, tearoff=0, bg=THEME["bg2"], fg=THEME["fg"],
                       activebackground=THEME["accent"], activeforeground="white")
        menu.add_command(
            label="⊞  Split to own subplot",
            command=lambda: self._split_signal(name))

        # build per-group merge options
        by_group: dict[int, list[str]] = defaultdict(list)
        for n, g in self._signal_group.items():
            if n in self.data.signals:
                by_group[g].append(n)

        cur_gid = self._signal_group.get(name, 0)
        for gid in sorted(by_group):
            if gid == cur_gid: continue
            members = by_group[gid]
            preview = ", ".join(
                self._label_vars[m].get() if m in self._label_vars else m
                for m in members[:2])
            if len(members) > 2: preview += f" +{len(members)-2}"
            menu.add_command(
                label=f"⊟  Merge into: {preview}",
                command=lambda g=gid: self._merge_signal(name, g))

        menu.add_separator()
        menu.add_command(label="✕  Delete this signal",
                         command=lambda: self._delete_signal(name))
        menu.add_separator()
        menu.add_command(label="↺  Reset all subplots",
                         command=self._reset_groups)
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    def _select_all(self):
        for v in self.checked_signals.values(): v.set(True)
        self._replot()

    def _deselect_all(self):
        for v in self.checked_signals.values(): v.set(False)
        self._replot()

    def _select_measure_signal(self, name: str):
        self.selected_measure_signal = name
        self._update_measurements()

    # ── Plotting ───────────────────────────────────────────────────
    def _plot_style(self):
        return PlotStyle(
            box=self._box_frame.get(), minor=self._minor_ticks.get(),
            font=self._font_family.get().lower(), font_size=self._font_size.get(),
            bold=self._font_bold.get(), line_width=self._line_width.get(),
            line_styles=self._use_lstyles.get(), palette=PALETTE_CHOICES[self._palette.get()],
            grid=self._show_grid, legend=self._show_legend, legend_frame=self._legend_frame.get(),
            legend_location=self._legend_location.get().lower(),
            logx=self._logx.get(), logy=self._logy.get(),
        )

    def _plot_view(self, preserve_zoom=True):
        visible = (name for name, checked in self.checked_signals.items() if checked.get())
        groups = group_signals(self._signal_group, visible)
        return PlotView(
            groups=groups,
            # an axis without an SI unit keeps its plain values when its label is edited
            plain_ticks=plain_tick_axes(self.data, groups) if self.data else set(),
            signal_indices=self._signal_indices,
            labels={name: variable.get() for name, variable in self._label_vars.items()},
            xlabel=self._manual_xlabel, ylabels=self._manual_ylabels.copy(),
            xlim=self.axes[0].get_xlim() if self.axes and preserve_zoom else None,
            ylims={gid: ax.get_ylim() for gid, ax in zip(self._view.groups, self.axes)}
            if preserve_zoom else {},
        )

    def _replot(self, preserve_zoom=True, reject_invalid_scale=False):
        if not self.data:
            return
        view, style = self._plot_view(preserve_zoom), self._plot_style()
        errors = []
        while True:
            try:
                axes = render_waveforms(self.fig, self.data, view, style)
                break
            except LogDataError as exc:
                errors.append(str(exc))
                if reject_invalid_scale:
                    self._logx.set(self._drawn_style.logx)
                    self._logy.set(self._drawn_style.logy)
                    self._status_label.configure(text=str(exc))
                    return
                var = self._logx if exc.axis == "x" else self._logy
                var.set(False)
                style = replace(style, **{f"log{exc.axis}": False})
        old_groups = list(self._view.groups)
        active_gid = old_groups[self._active_ax_idx] if self._active_ax_idx < len(old_groups) else None
        new_groups = list(view.groups)
        self._active_ax_idx = new_groups.index(active_gid) if active_gid in new_groups else 0
        self.axes, self._view, self._drawn_style = axes, view, style
        self.cursor_markers.clear()
        self.crosshair_lines.clear()
        self.nav_toolbar.update()
        if self.axes:
            self._push_view()
            for ax in self.axes:
                ax.callbacks.connect("xlim_changed", self._on_limits_changed)
                ax.callbacks.connect("ylim_changed", self._on_limits_changed)
        self.canvas.draw_idle()
        self._update_range_display()
        self._update_measurements()
        self._update_subplot_indicator()
        if errors:
            self._status_label.configure(text="  ".join(errors))

    def _change_scale(self):
        self._replot(reject_invalid_scale=True)

    def _change_palette(self):
        self._populate_signals_keep()
        self._update_style()

    def _update_style(self):
        if not self.axes:
            return
        self._view = self._plot_view()
        self._drawn_style = self._plot_style()
        apply_plot_style(self.axes, self.data, self._view, self._drawn_style)
        self._update_range_display()
        self._update_measurements()
        self.canvas.draw_idle()

    # ── Range toolbar logic ────────────────────────────────────────
    def _on_limits_changed(self, ax):
        if self._range_updating:
            return
        self._range_updating = True
        try:
            refresh_axis_labels(self.axes, self.data, self._view, self._drawn_style)
            self._update_range_display()
        finally:
            self._range_updating = False

    def _update_range_display(self):
        if not self.axes:
            for variable in (self._xmin_var, self._xmax_var, self._ymin_var, self._ymax_var,
                             self._xlabel_var, self._ylabel_active_var):
                variable.set("")
            return
        xmin, xmax = self.axes[0].get_xlim()
        self._xmin_var.set(_si_range_str(xmin))
        self._xmax_var.set(_si_range_str(xmax))
        self._xlabel_var.set(self.axes[-1].get_xlabel())
        self._update_yrange_display()

    def _update_yrange_display(self):
        if not self.axes:
            return
        ax = self.axes[self._active_ax_idx]
        ymin, ymax = ax.get_ylim()
        self._ymin_var.set(_si_range_str(ymin))
        self._ymax_var.set(_si_range_str(ymax))
        self._ylabel_active_var.set(ax.get_ylabel())

    def _push_view(self):
        """Save current view to matplotlib's nav stack so Back/Fwd work."""
        if hasattr(self, "nav_toolbar"):
            self.nav_toolbar.push_current()

    def _apply_xrange(self):
        if self.axes:
            self._apply_range("x", self.axes[0], self._xmin_var, self._xmax_var)

    def _apply_yrange(self):
        if self.axes:
            self._apply_range("y", self.axes[self._active_ax_idx], self._ymin_var, self._ymax_var)

    def _apply_range(self, axis, ax, low_var, high_var):
        logarithmic = (ax.get_xscale() if axis == "x" else ax.get_yscale()) == "log"
        try:
            limits = (_parse_float(low_var.get()), _parse_float(high_var.get()))
            if not valid_limits(limits, logarithmic):
                raise ValueError
        except ValueError:
            detail = " (log limits must be positive)" if logarithmic else ""
            self._status_label.configure(text=f"Invalid {axis.upper()} range{detail}")
            return
        if axis == "x":
            ax.set_xlim(limits)
        else:
            ax.set_ylim(limits)
        self._push_view()
        self._update_measurements()
        self.canvas.draw_idle()

    def _auto_xrange(self):
        if not self.axes: return
        self.axes[0].autoscale(axis="x")
        self._push_view()
        self._update_measurements()
        self.canvas.draw_idle()

    def _auto_yrange(self):
        if not self.axes or self._active_ax_idx >= len(self.axes): return
        self.axes[self._active_ax_idx].autoscale(axis="y")
        self._push_view()
        self.canvas.draw_idle()

    def _prev_subplot(self):
        if self.axes:
            self._active_ax_idx = (self._active_ax_idx - 1) % len(self.axes)
            self._update_yrange_display()
            self._update_subplot_indicator()

    def _next_subplot(self):
        if self.axes:
            self._active_ax_idx = (self._active_ax_idx + 1) % len(self.axes)
            self._update_yrange_display()
            self._update_subplot_indicator()

    def _update_subplot_indicator(self):
        if self.axes:
            self._subplot_label.configure(
                text=f"sub {self._active_ax_idx+1}/{len(self.axes)}")
        else:
            self._subplot_label.configure(text="—")

    # ── Navigation ─────────────────────────────────────────────────
    def _toggle_grid(self):
        self._show_grid = not self._show_grid
        self._update_style()
    def _toggle_legend(self):
        self._show_legend = not self._show_legend
        self._update_style()
    def _auto_scale(self):
        for ax in self.axes:
            ax.autoscale()
        self._push_view()
        self._update_measurements()
        self.canvas.draw_idle()

    def _set_mode(self, mode: str):
        self.mode = mode
        for m, btn in self._mode_buttons.items():
            btn.configure(style="Active.Toolbar.TButton"
                          if m == mode else "Toolbar.TButton")
        if not hasattr(self, "nav_toolbar"): return
        tb_mode = getattr(self.nav_toolbar, "mode", "")
        if mode == "pan" and tb_mode != "pan/zoom":
            self.nav_toolbar.pan()
        elif mode == "zoom" and tb_mode != "zoom rect":
            self.nav_toolbar.zoom()
        elif mode in ("navigate", "cursor"):
            if tb_mode == "pan/zoom":
                self.nav_toolbar.pan()
            elif tb_mode == "zoom rect":
                self.nav_toolbar.zoom()
        if hasattr(self,"_status_label"):
            self._status_label.configure(text=f"Mode: {mode.capitalize()}")

    def _nav_back(self):
        self.nav_toolbar.back()
        self._update_range_display()
        self._update_measurements()

    def _nav_forward(self):
        self.nav_toolbar.forward()
        self._update_range_display()
        self._update_measurements()

    # ── Mouse events ───────────────────────────────────────────────
    def _on_mouse_move(self, event):
        if not event.inaxes or not self.data:
            self._cursor_label.configure(text=""); return
        # track active subplot
        if event.inaxes in self.axes:
            idx = self.axes.index(event.inaxes)
            if idx != self._active_ax_idx:
                self._active_ax_idx = idx
                self._update_yrange_display()
                self._update_subplot_indicator()
        xstr = si_format(event.xdata, self.data.x_unit) if event.xdata is not None else "--"
        ystr = f"{event.ydata:.5g}" if event.ydata is not None else "--"
        self._cursor_label.configure(text=f"x = {xstr}    y = {ystr}")
        if self.mode == "cursor" and event.xdata is not None and event.ydata is not None:
            self._draw_crosshair(event)

    def _draw_crosshair(self, event):
        for ln in self.crosshair_lines:
            try: ln.remove()
            except ValueError: pass
        self.crosshair_lines.clear()
        for ax in self.axes:
            vl = Line2D([event.xdata] * 2, [0, 1], transform=ax.get_xaxis_transform(),
                        color="#888888", linewidth=0.7, alpha=0.8, linestyle="--")
            ax.add_artist(vl)
            self.crosshair_lines.append(vl)
        ax = event.inaxes
        hl = Line2D([0, 1], [event.ydata] * 2, transform=ax.get_yaxis_transform(),
                    color="#888888", linewidth=0.7, alpha=0.6, linestyle="--")
        ax.add_artist(hl)
        self.crosshair_lines.append(hl)
        self.canvas.draw_idle()

    def _on_click(self, event):
        if self.mode != "cursor" or not event.inaxes or not self.data: return
        if event.button != 1 or event.xdata is None or event.ydata is None: return
        if len(self.cursor_markers) >= 2:
            for m in self.cursor_markers:
                for art in m["artists"]:
                    try: art.remove()
                    except ValueError: pass
            self.cursor_markers.clear()
        marker = {"x":event.xdata,"y":event.ydata,"ax":event.inaxes,"artists":[]}
        for ax in self.axes:
            vl = Line2D([event.xdata] * 2, [0, 1], transform=ax.get_xaxis_transform(),
                        color=THEME["accent2"], linewidth=1.0, linestyle="--", alpha=0.9)
            ax.add_artist(vl)
            marker["artists"].append(vl)
        font = self.axes[-1].xaxis.label.get_fontproperties()
        number, space, unit = si_format(event.xdata, self.data.x_unit).partition(" ")
        ann = event.inaxes.annotate(
            number.replace("-", figure_minus(font)) + space + unit,
            xy=(event.xdata, event.ydata),
            xytext=(8,12), textcoords="offset points",
            fontproperties=font, color=THEME["accent2"],
            bbox=dict(boxstyle="round,pad=0.3", facecolor="white",
                      edgecolor=THEME["accent2"], alpha=0.9))
        marker["artists"].append(ann)
        self.cursor_markers.append(marker)
        if len(self.cursor_markers) == 2:
            dx = self.cursor_markers[1]["x"] - self.cursor_markers[0]["x"]
            dy = self.cursor_markers[1]["y"] - self.cursor_markers[0]["y"]
            status = f"Δx={si_format(dx, self.data.x_unit)}   Δy={dy:.4g}"
            if self.data.x_unit == "s":
                freq = 1.0 / abs(dx) if dx else float("inf")
                status += f"   1/Δx={si_format(freq, 'Hz')}"
            self._status_label.configure(text=status)
        self.canvas.draw_idle()

    # ── Measurements ───────────────────────────────────────────────
    def _update_measurements(self):
        if not self.data or not self.axes:
            for label in self._measure_labels.values():
                label.configure(text="--")
            return
        sig = getattr(self, "selected_measure_signal", None)
        if sig not in self.checked_signals or not self.checked_signals[sig].get():
            sig = next(name for name, checked in self.checked_signals.items() if checked.get())
        y, x = self.data.signals[sig], self.data.signal_x.get(sig, self.data.x_data)
        length = min(len(x), len(y))
        x, y = x[:length], y[:length]
        xmin, xmax = self.axes[0].get_xlim()
        valid = np.isfinite(x) & np.isfinite(y) & (x >= xmin) & (x <= xmax)
        if self._drawn_style.logy:
            valid &= y > 0
        if not np.any(valid):
            for label in self._measure_labels.values():
                label.configure(text="--")
            return
        x, y = x[valid], y[valid]
        unit = self.data.signal_units.get(sig, "")
        y_min, y_max = np.min(y), np.max(y)
        y_rms = np.sqrt(np.mean(y**2))
        y_mean = np.mean(y)
        freq_str = "--"
        if self.data.x_unit == "s" and len(y) > 4:
            steps = np.diff(x)
            dx = np.mean(steps)
            if np.all(steps > 0):
                samples = y
                if not np.allclose(steps, dx, rtol=1e-3, atol=0):
                    samples = np.interp(np.linspace(x[0], x[-1], len(x)), x, y)
                mag = np.abs(np.fft.rfft(samples - np.mean(samples)))
                peak = np.argmax(mag[1:]) + 1
                freq_str = si_format(np.fft.rfftfreq(len(samples), d=dx)[peak], "Hz")
        dlbl = self._label_vars[sig].get() if sig in self._label_vars else sig
        self._measure_labels["Signal"].configure(text=dlbl)
        self._measure_labels["Min"].configure(text=si_format(y_min,unit))
        self._measure_labels["Max"].configure(text=si_format(y_max,unit))
        self._measure_labels["Vpp"].configure(text=si_format(y_max-y_min,unit))
        self._measure_labels["RMS"].configure(text=si_format(y_rms,unit))
        self._measure_labels["Mean"].configure(text=si_format(y_mean,unit))
        self._measure_labels["Freq"].configure(text=freq_str)

    def _on_close(self):
        self.destroy()


def main(argv=None):
    # Keep existing launchers that import vplot.viewer:main working.
    from .cli import main as cli_main

    return cli_main(argv)

if __name__ == "__main__":
    raise SystemExit(main())
