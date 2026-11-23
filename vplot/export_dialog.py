"""Desktop controls for publication export settings."""

import tkinter as tk
from tkinter import messagebox, simpledialog, ttk

from .plotting import (
    COLUMN_FONT_SIZE, COLUMN_LINE_WIDTH, COLUMN_WIDTHS, FONT_SIZES,
    LINE_WIDTH_LIMITS, publication_height, valid_limits,
)


class ExportDialog(simpledialog.Dialog):
    def __init__(self, parent, fmt, screen_size, panels, style):
        self.fmt = fmt
        self.screen_size = screen_size
        self.panels = panels
        self.style = style
        self.preset = tk.StringVar(parent, "Current window")
        self.width = tk.StringVar(parent)
        self.height = tk.StringVar(parent)
        self.dpi = tk.StringVar(parent, "300")
        self.font_size = tk.StringVar(parent)
        self.line_width = tk.StringVar(parent)
        self.svg_text = tk.BooleanVar(parent, False)
        super().__init__(parent, f"Export {fmt.upper()}")

    def body(self, master):
        def field(row, label, widget):
            ttk.Label(master, text=label).grid(row=row, column=0, sticky="w", padx=(0, 10))
            widget.grid(row=row, column=1, sticky="ew", pady=2)

        preset = ttk.Combobox(master, textvariable=self.preset, state="readonly", width=20,
                              values=("Current window", *COLUMN_WIDTHS, "Custom"))
        field(0, "Size", preset)
        preset.bind("<<ComboboxSelected>>", self._update_size)
        self.width_entry = ttk.Entry(master, textvariable=self.width, width=10)
        self.height_entry = ttk.Entry(master, textvariable=self.height, width=10)
        field(1, "Width (in)", self.width_entry)
        field(2, "Height (in)", self.height_entry)
        field(3, "DPI", ttk.Combobox(master, textvariable=self.dpi, state="readonly",
                                    values=("300", "600"), width=8))
        self.font_entry = ttk.Entry(master, textvariable=self.font_size, width=10)
        self.line_entry = ttk.Entry(master, textvariable=self.line_width, width=10)
        field(4, "Font size (pt)", self.font_entry)
        field(5, "Line width (pt)", self.line_entry)
        if self.fmt == "svg":
            ttk.Checkbutton(master, text="Keep labels as text", variable=self.svg_text).grid(
                row=6, columnspan=2, sticky="w", pady=(4, 0))
        self._update_size()
        return preset

    def _update_size(self, event=None):
        preset = self.preset.get()
        state = "normal" if preset == "Custom" else "readonly"
        self.width_entry.configure(state=state)
        self.height_entry.configure(state=state)
        style_state = "readonly" if preset == "Current window" else "normal"
        self.font_entry.configure(state=style_state)
        self.line_entry.configure(state=style_state)
        column = preset in COLUMN_WIDTHS
        self.font_size.set(str(COLUMN_FONT_SIZE if column else self.style.font_size))
        self.line_width.set(str(COLUMN_LINE_WIDTH if column else self.style.line_width))
        if preset == "Custom":
            return
        if preset == "Current window":
            width, height = self.screen_size
        else:
            width = COLUMN_WIDTHS[preset]
            height = publication_height(width, self.panels)
        self.width.set(str(round(width, 3)))
        self.height.set(str(round(height, 3)))

    def validate(self):
        try:
            width, height = float(self.width.get()), float(self.height.get())
            if not (valid_limits((0, width)) and valid_limits((0, height))):
                raise ValueError
        except ValueError:
            messagebox.showerror("Invalid figure size", "Enter positive width and height in inches.",
                                 parent=self)
            return False
        minimum, maximum = LINE_WIDTH_LIMITS
        try:
            font_size = int(self.font_size.get())
            line_width = float(self.line_width.get())
            if font_size not in FONT_SIZES or not minimum <= line_width <= maximum:
                raise ValueError
        except ValueError:
            messagebox.showerror(
                "Invalid figure style",
                f"Enter font size {FONT_SIZES[0]}–{FONT_SIZES[-1]} pt and line width "
                f"{minimum:g}–{maximum:g} pt.",
                parent=self,
            )
            return False
        self.result = dict(width=width, height=height, dpi=int(self.dpi.get()),
                           svg_text=self.svg_text.get(), font_size=font_size, line_width=line_width)
        return True
