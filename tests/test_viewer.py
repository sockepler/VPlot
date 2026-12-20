import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
from matplotlib.backend_bases import MouseEvent

try:
    from tkinter import Entry
    from tkinter.ttk import Combobox

    from vplot.export_dialog import ExportDialog
    from vplot.plotting import export_waveforms
    from vplot.viewer import WaveformViewer
except ImportError:
    WaveformViewer = None


DEMO = Path(__file__).resolve().parents[1] / "examples/demo_waveform.vcsv"


@unittest.skipUnless(WaveformViewer is not None and os.environ.get("DISPLAY"),
                     "run desktop tests with xvfb-run")
class ViewerTest(unittest.TestCase):
    def setUp(self):
        self.app = WaveformViewer()
        self.addCleanup(self.app._on_close)
        self.addCleanup(self.app.update_idletasks)
        self.app.open_path(str(DEMO))
        self.app.update()

    def set_range(self, dimension, low, high):
        getattr(self.app, f"_{dimension}min_var").set(low)
        getattr(self.app, f"_{dimension}max_var").set(high)
        getattr(self.app, f"_apply_{dimension}range")()
        self.app.update()

    def click(self, ax, x, y):
        px, py = ax.transData.transform((x, y))
        event = MouseEvent("button_press_event", self.app.canvas, px, py, button=1)
        self.app.canvas.callbacks.process("button_press_event", event)

    def test_style_keeps_zoom_history_and_manual_labels(self):
        app = self.app
        ax, _ = app.axes
        self.assertTrue(app._box_frame.get())
        self.assertTrue(all(spine.get_visible() for spine in ax.spines.values()))
        home_x = ax.get_xlim()
        self.set_range("x", "1p", "800p")
        self.assertEqual(app.axes[-1].get_xlabel(), "time [ps]")
        app._xlabel_var.set("时间 [ps]")
        app._apply_xlabel()
        self.set_range("y", "100m", "900m")
        self.assertEqual(ax.get_ylabel(), "[mV]")
        app._ylabel_active_var.set("電圧 [mV]")
        app._apply_ylabel()
        app._box_frame.set(False)
        app._font_family.set("Serif")
        app._font_size.set(12)
        app._font_bold.set(True)
        app._line_width.set(2.5)
        app._use_lstyles.set(True)
        app._palette.set("Okabe–Ito")
        app._change_palette()
        app._toggle_grid()
        app.update()
        self.assertIs(app.axes[0], ax)
        self.assertFalse(ax.spines["top"].get_visible())
        self.assertEqual(ax.xaxis.get_major_formatter()(500e-12), "500")
        np.testing.assert_allclose(ax.get_xlim(), (1e-12, 8e-10), atol=0)
        self.assertEqual(ax.get_ylabel(), "電圧 [mV]")
        self.assertEqual(ax.yaxis.label.get_fontsize(), 12)
        self.assertEqual(ax.yaxis.label.get_fontweight(), "bold")
        self.assertEqual(ax.lines[1].get_linewidth(), 2.5)
        self.assertEqual(ax.lines[1].get_linestyle(), "--")
        self.assertFalse(any(line.get_visible() for line in ax.get_xgridlines()))
        app._nav_back()
        app._nav_back()
        np.testing.assert_allclose(ax.get_xlim(), home_x, atol=0)
        app._nav_forward()
        app._nav_forward()
        np.testing.assert_allclose(ax.get_xlim(), (1e-12, 8e-10), atol=0)
        self.assertEqual(app._xmax_var.get(), "800p")
        self.assertEqual(app.axes[-1].get_xlabel(), "时间 [ps]")

    def test_palette_choice_changes_first_waveform_color(self):
        app = self.app

        def descendants(widget):
            for child in widget.winfo_children():
                yield child
                yield from descendants(child)

        combo = next(widget for widget in descendants(app)
                     if isinstance(widget, Combobox)
                     and str(widget.cget("textvariable")) == str(app._palette))
        combo.set("Okabe–Ito")
        combo.event_generate("<<ComboboxSelected>>")
        app.update()
        self.assertEqual(app._plot_style().palette, "okabe-ito")
        self.assertEqual(app.axes[0].lines[0].get_color(), "#0072B2")

    def test_range_entry_keeps_ascii_minus(self):
        self.set_range("y", "-0.5", "1.5")
        self.assertEqual(self.app._ymin_var.get(), "-500m")
        ax = self.app.axes[0]
        self.assertEqual(ax.get_ylim(), (-0.5, 1.5))
        self.assertTrue(any(tick.get_text().startswith("−") for tick in ax.get_yticklabels()))

    def test_signal_edit_split_merge_delete_and_subplot_ranges(self):
        app = self.app
        name = "V(diff)"
        initial_group = app._signal_group[name]
        app._next_subplot()
        self.set_range("y", "-1.2m", "-0.8m")
        current_limits = app.axes[1].get_ylim()
        app._split_signal(name)
        self.assertEqual(len(app.axes), 3)
        var = app._label_vars[name]
        label = None
        for row in app._signal_inner.winfo_children():
            for widget in row.winfo_children():
                if "textvariable" in widget.keys() and str(widget.cget("textvariable")) == str(var):
                    label = widget
        self.assertIsNotNone(label)
        app._start_edit_label(name, label.master, label, var)
        editor = next(w for w in label.master.winfo_children() if isinstance(w, Entry))
        editor.delete(0, "end")
        editor.insert(0, "日本語 差分")
        app.update()
        editor.event_generate("<Return>")
        app.update()
        self.assertEqual(app.axes[-1].get_legend().get_texts()[0].get_text(), "日本語 差分")
        app._merge_signal(name, initial_group)
        self.assertEqual(len(app.axes), 2)
        np.testing.assert_allclose(app.axes[1].get_ylim(), current_limits)
        for voltage in ("V(out+)", "V(out-)", "V(diff)"):
            app.checked_signals[voltage].set(False)
        app._replot()
        np.testing.assert_allclose(app.axes[0].get_ylim(), current_limits)
        self.assertEqual(app._active_ax_idx, 0)
        app._delete_signal(name)
        app._reset_groups()
        app._select_all()
        self.assertNotIn(name, app.checked_signals)
        self.assertEqual(len(app.axes[0].lines), 2)
        app._deselect_all()
        self.assertEqual(app.axes, [])

    def test_log_range_cursor_and_gui_export(self):
        app = self.app
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "ac.csv"
            path.write_text("frequency,V(out)\n100,1\n1000,2\n10000,3\n100000,4\n")
            app.open_path(str(path))
            self.assertGreater(app.axes[0].get_xlim()[1], 100000)
            app._logx.set(True)
            app._logy.set(True)
            app._minor_ticks.set(True)
            app._change_scale()
            self.set_range("x", "100", "100k")
            self.set_range("y", "1", "5")
            ax, = app.axes
            self.assertEqual(ax.get_xscale(), "log")
            self.assertEqual(ax.get_yscale(), "log")
            self.assertEqual(ax.get_xlabel(), "frequency [Hz]")     # the column name
            self.set_range("x", "0", "100k")
            self.assertIn("positive", app._status_label.cget("text"))
            self.assertEqual(ax.get_xlim(), (100, 100000))
            app._set_mode("cursor")
            self.click(ax, 1000, 2)
            self.click(ax, 10000, 3)
            self.assertEqual(len(app.cursor_markers), 2)
            self.assertAlmostEqual(app.cursor_markers[1]["x"] - app.cursor_markers[0]["x"], 9000)
            self.assertIn("Δx=9 kHz", app._status_label.cget("text"))
            self.assertNotIn("1/Δx", app._status_label.cget("text"))
            app._draw_crosshair(MouseEvent("motion_notify_event", app.canvas,
                                          *ax.transData.transform((2000, 2.5))))
            svg = Path(temp) / "gui.svg"
            options = dict(width=3.5, height=2.5, dpi=600, svg_text=True,
                           font_size=9, line_width=1.25)
            size = app.fig.get_size_inches().copy()
            app._ylabel_active_var.set("Edited Y")
            app._apply_ylabel()
            with patch("vplot.viewer.ExportDialog", return_value=type("Options", (), {"result": options})()), \
                    patch("vplot.viewer.filedialog.asksaveasfilename", return_value=str(svg)), \
                    patch("vplot.viewer.export_waveforms", wraps=export_waveforms) as render:
                app._export("svg")
            exported = render.call_args.args[3]
            self.assertEqual((exported.font_size, exported.line_width), (9, 1.25))
            self.assertEqual(ax.yaxis.label.get_fontsize(), 10)
            self.assertEqual(ax.lines[0].get_linewidth(), 1.5)
            self.assertIn("Edited Y", svg.read_text())
            self.assertNotIn("10 kHz", svg.read_text())
            self.assertEqual(len(app.cursor_markers), 2)
            self.assertEqual(len(app.crosshair_lines), 2)
            self.assertEqual(ax.get_xlim(), (100, 100000))
            np.testing.assert_array_equal(app.fig.get_size_inches(), size)

    def test_csv_x_label_is_the_column_name(self):
        app = self.app
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "inl.csv"
            path.write_text("code,inl\n" + "".join(f"{n},{n % 5 - 2}\n" for n in range(0, 4096, 32)))
            app.open_path(str(path))
            app.update()
            ax, = app.axes
            self.assertEqual((ax.get_xlabel(), ax.get_ylabel()), ("code", "Value"))
            self.assertEqual(ax.xaxis.get_major_formatter().scale, 1.0)     # 4000, not "4"
            app._xlabel_var.set("Output code")
            app._apply_xlabel()
            app.update()
            ax, = app.axes
            self.assertEqual(ax.get_xlabel(), "Output code")
            self.assertEqual(ax.xaxis.get_major_formatter().scale, 1.0)     # still plain
            path.write_text("vin (V),V(out)\n0,0\n0.0005,0.0009\n0.001,0.0018\n")
            app.open_path(str(path))
            app.update()
            ax, = app.axes
            self.assertEqual((ax.get_xlabel(), ax.get_ylabel()), ("vin [mV]", "[mV]"))

    def test_controls_visible_at_minimum_window_size(self):
        app = self.app
        canvas_widget = app.canvas.get_tk_widget()
        self.assertEqual(app.canvas.get_width_height(physical=True),
                         (canvas_widget.winfo_width(), canvas_widget.winfo_height()))
        app.geometry("1000x640")
        app.update()
        right_arrow = next(w for w in app._subplot_label.master.winfo_children()
                           if "text" in w.keys() and w.cget("text") == "►")
        self.assertTrue(right_arrow.winfo_ismapped())
        self.assertTrue(app._status_label.winfo_ismapped())
        self.assertLessEqual(right_arrow.winfo_rootx() + right_arrow.winfo_width(),
                             app.winfo_rootx() + app.winfo_width())

    def test_publication_export_dialog_presets(self):
        app = self.app
        app._font_size.set(13)
        app._line_width.set(2.5)
        defaults = []

        def choose(preset):
            dialog = next(w for w in app.winfo_children() if isinstance(w, ExportDialog))
            dialog.preset.set(preset)
            dialog._update_size()
            defaults.append((int(dialog.font_size.get()), float(dialog.line_width.get()),
                             str(dialog.font_entry.cget("state"))))
            if preset == "IEEE double column":
                dialog.font_entry.delete(0, "end")
                dialog.font_entry.insert(0, "9")
                dialog.line_entry.delete(0, "end")
                dialog.line_entry.insert(0, "1.25")
            if preset == "Custom":
                dialog.width.set("5")
                dialog.height.set("4")
            dialog.dpi.set("600")
            dialog.svg_text.set(True)
            dialog.ok()

        for preset, size, default, final in (
            ("Current window", (8, 6), (13, 2.5, "readonly"), (13, 2.5)),
            ("IEEE single column", (3.5, 4.3), (8, 1.0, "normal"), (8, 1.0)),
            ("IEEE double column", (7.16, 5.3), (8, 1.0, "normal"), (9, 1.25)),
            ("Custom", (5, 4), (13, 2.5, "normal"), (13, 2.5)),
        ):
            with self.subTest(preset=preset):
                app.after(100, choose, preset)
                result = ExportDialog(app, "svg", (8, 6), 2, app._plot_style()).result
                self.assertEqual(defaults[-1], default)
                self.assertEqual((result["width"], result["height"]), size)
                self.assertEqual((result["font_size"], result["line_width"]), final)
                self.assertEqual(result["dpi"], 600)
                self.assertTrue(result["svg_text"])

    def test_time_cursor_and_invalid_log_y(self):
        app = self.app
        app._logy.set(True)
        app._change_scale()
        self.assertFalse(app._logy.get())
        self.assertEqual(app.axes[1].get_yscale(), "linear")
        self.assertIn("positive", app._status_label.cget("text"))
        self.assertIn("Hz", app._measure_labels["Freq"].cget("text"))
        app._set_mode("cursor")
        self.click(app.axes[0], 2e-9, 0.5)
        self.click(app.axes[0], 4e-9, 0.6)
        self.assertIn("1/Δx=500 MHz", app._status_label.cget("text"))


if __name__ == "__main__":
    unittest.main()
