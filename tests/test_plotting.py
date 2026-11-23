import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import warnings
from dataclasses import replace
from unittest.mock import patch

import numpy as np
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure
from matplotlib.font_manager import FontProperties
from matplotlib.ticker import AutoMinorLocator, LogLocator, NullLocator
from PIL import Image

from vplot.cli import main
from vplot.parsers import WaveformData, load_file
from vplot.plotting import (
    OKABE_ITO, LogDataError, PlotStyle, PlotView, default_groups, export_waveforms,
    figure_minus, group_signals, render_waveforms, signal_indices,
)


ROOT = Path(__file__).resolve().parents[1]
DEMO = ROOT / "examples/demo_waveform.vcsv"


class PlotTest(unittest.TestCase):
    def setUp(self):
        self.data = WaveformData(
            np.array([0, 1e-9, 2e-9, 1000e-9]), signals={
                "V(out)": np.array([0, 1e-3, -2e-3, 3e-3]),
                "V(ref)": np.array([0, 2e-3, 3e-3, 4e-3]),
            }, signal_units={"V(out)": "V", "V(ref)": "V"},
        )
        groups = group_signals(default_groups(self.data), self.data.signals)
        self.view = PlotView(groups, signal_indices(groups))
        self.fig = Figure()
        FigureCanvasAgg(self.fig)

    def render(self, style=PlotStyle()):
        ax, = render_waveforms(self.fig, self.data, self.view, style)
        self.fig.canvas.draw()
        return ax

    def test_box_frame_inward_mirrored_ticks_and_major_grid(self):
        ax = self.render(PlotStyle(minor=True))
        self.assertTrue(all(spine.get_visible() for spine in ax.spines.values()))
        self.assertEqual({spine.get_linewidth() for spine in ax.spines.values()}, {0.8})
        for axis in (ax.xaxis, ax.yaxis):
            self.assertIsInstance(axis.get_minor_locator(), AutoMinorLocator)
            for kind, tick in (("major", axis.get_major_ticks()[0]),
                               ("minor", axis.get_minor_ticks()[0])):
                self.assertEqual(axis.get_tick_params(which=kind)["direction"], "in")
                self.assertTrue(tick.tick1line.get_visible())
                self.assertTrue(tick.tick2line.get_visible())
                self.assertFalse(tick.label2.get_visible())
            self.assertEqual(axis.get_gridlines()[0].get_linestyle(), ":")
            self.assertTrue(axis.get_gridlines()[0].get_visible())
            self.assertFalse(axis.get_minor_ticks()[0].gridline.get_visible())

    def test_open_axes_legend_frame_and_palette(self):
        ax = self.render(PlotStyle(box=False, grid=False, legend_frame=False,
                                   legend_location="lower left", palette="okabe-ito",
                                   line_styles=True, bold=True))
        self.assertFalse(ax.spines["top"].get_visible())
        self.assertFalse(ax.spines["right"].get_visible())
        self.assertFalse(ax.xaxis.get_major_ticks()[0].tick2line.get_visible())
        self.assertFalse(ax.yaxis.get_major_ticks()[0].tick2line.get_visible())
        self.assertIsInstance(ax.xaxis.get_minor_locator(), NullLocator)
        self.assertFalse(any(line.get_visible() for line in ax.get_xgridlines()))
        self.assertFalse(ax.get_legend().get_frame_on())
        self.assertEqual(ax.lines[0].get_color(), OKABE_ITO[0])
        self.assertEqual(ax.lines[1].get_linestyle(), "--")
        self.assertEqual(ax.get_legend().get_texts()[0].get_fontweight(), "bold")
        ax = self.render()
        self.assertEqual(ax.get_legend().get_frame().get_alpha(), 1)
        self.assertEqual(ax.get_legend().get_frame().get_boxstyle().__class__.__name__, "Square")

    def test_si_uses_restored_range_and_keeps_manual_label(self):
        self.view.xlim = (0, 10e-9)
        self.view.ylims[0] = (-0.005, 0.005)
        ax = self.render()
        self.assertEqual(ax.get_xlabel(), "time [ns]")
        self.assertEqual(ax.get_ylabel(), "[mV]")
        self.assertEqual(ax.xaxis.get_major_formatter()(4e-9), "4")
        self.view.ylabels[0] = "差分出力 [mV]"
        ax = self.render(PlotStyle(font="serif"))
        self.assertEqual(ax.get_ylabel(), "差分出力 [mV]")
        self.assertEqual(ax.yaxis.label.get_math_fontfamily(), "stix")

    def test_figure_minus_and_ascii_fallback(self):
        missing = "VPlot Missing Test Font"
        self.assertEqual(figure_minus(FontProperties(family=[missing])), "-")
        self.assertEqual(figure_minus(FontProperties(family=[missing, "DejaVu Sans"])), "−")
        self.view.ylims[0] = (-0.002, 0.004)
        for font in ("sans", "serif"):
            with self.subTest(font=font):
                ax = self.render(PlotStyle(font=font))
                self.assertEqual(ax.yaxis.get_major_formatter()(-0.5e-3), "−0.5")
                self.assertTrue(any(tick.get_text().startswith("−") for tick in ax.get_yticklabels()))
        with patch("vplot.plotting.figure_minus", return_value="-"):
            ax = self.render()
        self.assertEqual(ax.yaxis.get_major_formatter()(-0.5e-3), "-0.5")

    def test_log_scales_and_nonpositive_samples(self):
        self.view.xlim = (0, 1000e-9)
        self.view.ylims[0] = (-1, 1)
        ax = self.render(PlotStyle(logx=True, logy=True, minor=True))
        self.assertEqual((ax.get_xscale(), ax.get_yscale()), ("log", "log"))
        self.assertEqual((ax.get_xlabel(), ax.get_ylabel()), ("time [s]", "[V]"))
        self.assertGreater(ax.get_xlim()[0], 0)
        self.assertGreater(ax.get_ylim()[0], 0)
        self.assertTrue(np.isnan(ax.lines[0].get_ydata()[2]))
        for axis in (ax.xaxis, ax.yaxis):
            self.assertIsInstance(axis.get_major_locator(), LogLocator)
            self.assertIsInstance(axis.get_minor_locator(), LogLocator)
            np.testing.assert_allclose(axis.get_minor_locator().tick_values(1, 10)[8:16],
                                       np.arange(2, 10))
        self.assertIn("10", ax.xaxis.get_major_formatter()(1e-9))

    def test_invalid_log_rejected_before_existing_figure_changes(self):
        ax = self.render()
        nonpositive = replace(self.data, x_data=-abs(self.data.x_data))
        with self.assertRaisesRegex(LogDataError, "Log X"):
            render_waveforms(self.fig, nonpositive, self.view, PlotStyle(logx=True))
        self.assertEqual(self.fig.axes, [ax])

    def test_export_exact_size_and_no_cursor_artists(self):
        ax = self.render()
        ax.axvline(1e-9, label="Cursor marker")
        with tempfile.TemporaryDirectory() as temp:
            png = Path(temp) / "out.png"
            fig = export_waveforms(png, self.data, self.view, PlotStyle(),
                                   width=3.5, height=2.5, dpi=600)
            np.testing.assert_allclose(fig.get_size_inches(), [3.5, 2.5])
            with Image.open(png) as raster:
                self.assertEqual(raster.size, (2100, 1500))
            self.assertEqual(len(fig.axes[0].lines), 2)
            self.assertEqual(len(ax.lines), 3)
            for mode in (False, True):
                svg = Path(temp) / "out.svg"
                export_waveforms(svg, self.data, self.view, PlotStyle(),
                                 width=7.16, height=2.5, svg_text=mode)
                text = svg.read_text()
                self.assertEqual("<text" in text, mode)
                self.assertNotIn("Cursor marker", text)
            with self.assertRaisesRegex(ValueError, "positive"):
                export_waveforms(png, self.data, self.view, PlotStyle(), width=float("inf"), height=3)

    def test_cjk_legend_and_math_font(self):
        data = load_file(DEMO)
        data.signal_labels["V(diff)"] = "差分出力 日本語"
        groups = group_signals(default_groups(data), data.signals)
        view = PlotView(groups, signal_indices(groups))
        for font in ("sans", "serif"):
            ax, *_ = render_waveforms(self.fig, data, view, PlotStyle(font=font))
            labels = ax.get_legend().get_texts()
            self.assertEqual(labels[-1].get_text(), "差分出力 日本語")
            self.assertEqual(labels[-1].get_math_fontfamily(),
                             "stix" if font == "serif" else "dejavusans")
            with warnings.catch_warnings(record=True) as captured:
                self.fig.canvas.draw()
            self.assertFalse([w for w in captured if "Glyph" in str(w.message)])


class InputAndCliTest(unittest.TestCase):
    def test_load_all_readme_input_formats(self):
        with tempfile.TemporaryDirectory() as temp:
            cases = {
                "input.csv": "time,V(out)\n0,1\n1e-9,2\n",
                "input.tsv": "time\tV(out)\n0\t1\n1e-9\t2\n",
                "input.dat": "time V(out)\n0 1\n1e-9 2\n",
                "input.psf": 'SWEEP\n"time" "float"\nTRACE\n"V(out)" "float"\n'
                             'VALUE\n0\n1\n1e-9\n2\nEND\n',
            }
            for name, text in cases.items():
                with self.subTest(name=name):
                    path = Path(temp) / name
                    path.write_text(text)
                    data = load_file(path)
                    np.testing.assert_allclose(data.x_data, [0, 1e-9])
                    np.testing.assert_allclose(data.signals["V(out)"], [1, 2])
            self.assertEqual(len(load_file(DEMO).signals), 4)

    def test_cli_headless_without_tk_or_display(self):
        env = dict(os.environ)
        env.pop("DISPLAY", None)
        env.pop("WAYLAND_DISPLAY", None)
        entry = ("import sys; from vplot.cli import main; "
                 "code = main(); assert 'tkinter' not in sys.modules; sys.exit(code)")
        with tempfile.TemporaryDirectory() as temp:
            svg = Path(temp) / "one.svg"
            command = [sys.executable, "-c", entry, str(DEMO), "--export", str(svg),
                       "--signals", "V(diff)", "--font", "serif", "--width-in", "3.5",
                       "--minor", "--no-grid", "--svg-text", "--palette", "okabe-ito"]
            result = subprocess.run(command, cwd=ROOT, env=env, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            rendered = svg.read_text()
            self.assertIn("差分输出", rendered)
            self.assertNotIn("偏置电流", rendered)
            self.assertIn("stroke: #009e73", rendered)
            command[command.index("V(diff)")] = "V(out+)"
            result = subprocess.run(command, cwd=ROOT, env=env, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("stroke: #0072b2", svg.read_text())
            command[command.index("--signals") + 1] = "absent"
            result = subprocess.run(command, cwd=ROOT, env=env, capture_output=True, text=True)
            self.assertEqual(result.returncode, 2)
            self.assertIn("unknown signals", result.stderr)

    def test_cli_column_style_defaults_and_overrides(self):
        for flags, expected in (
            ([], (8, 1.0)),
            (["--width-in", "3.5"], (8, 1.0)),
            (["--width-in", "5"], (10, 1.5)),
            (["--width-in", "3.5", "--font-size", "11", "--line-width", "2.5"], (11, 2.5)),
        ):
            with self.subTest(flags=flags), patch("vplot.cli.export_waveforms") as export:
                self.assertEqual(main([str(DEMO), "--export", "out.svg", *flags]), 0)
                style = export.call_args.args[3]
                self.assertEqual((style.font_size, style.line_width), expected)

    def test_module_help_uses_vplot_name(self):
        command = [sys.executable, "-m", "vplot", "--help"]
        result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(result.stdout.startswith("usage: vplot "))


if __name__ == "__main__":
    unittest.main()
