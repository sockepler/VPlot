"""Offline tests of the headless commands: vplot render / inspect / schema / mcp.

Run with:  python -m pytest tests/test_agent_cli.py   (no display, no network, no simulator)
"""

import io
import json
import os
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

from vplot.cli import main
from vplot.parsers import WaveformData, load_file, read_psf_ascii, x_axis_from_header
from vplot.plotting import (PlotStyle, PlotView, default_groups, export_waveforms,
                            group_signals, plain_tick_axes, takes_si_prefix)
from vplot.render import (
    LAB_FONTS, SPEC_SCHEMA, InputError, RuleError, UsageError, _envelope, _validate,
    inspect_path, render_spec,
)

ROOT = Path(__file__).resolve().parents[1]
DEMO = ROOT / "examples/demo_waveform.vcsv"
FREQ = np.logspace(1, 9, 81)
GAIN = 80.0 / (1 + 1j * FREQ / 1e5)
SUPPLY = -1e-6 * (1 + 1j * FREQ / 1e7)


def cli(*args, stdin=""):
    """Run the command line in this process. Return (exit code, stdout, stderr)."""
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err), patch("sys.stdin", io.StringIO(stdin)):
        try:
            code = main([str(arg) for arg in args])
        except SystemExit as exc:
            code = exc.code
    return code, out.getvalue(), err.getvalue()


def cli_json(*args, stdin=""):
    code, out, _ = cli(*args, "--json", stdin=stdin)
    return code, json.loads(out)


def spectre_ac(path):
    """Write an AC result in the layout of 'spectre -format psfascii'."""
    lines = [
        "HEADER", '"PSFversion" "1.00"', '"simulator" "spectre"', '"analysis type" "ac"',
        '"analysis description" "AC Analysis `ac1\': freq = (10 Hz -> 1 GHz)"', '"start" 10.0000',
        "TYPE", '"sweep" FLOAT DOUBLE PROP(', '"key" "sweep"', ")",
        '"V" COMPLEX DOUBLE PROP(', '"units" "V"', '"key" "node"', '"tolerance" 1.00000e-07', ")",
        '"I" COMPLEX DOUBLE PROP(', '"key" "node"', '"tolerance" 1.00000e-15', ")",
        "SWEEP", '"freq" "sweep" PROP(', '"sweep_direction" 0', '"units" "Hz"', '"plot" 0',
        '"grid" 3', ")",
        "TRACE", '"VDD:p" "I"', '"out" "V"', "VALUE",
    ]
    for freq, supply, gain in zip(FREQ, SUPPLY, GAIN):
        lines += [f'"freq" {freq:.15e}', f'"VDD:p" ({supply.real:.15e} {supply.imag:.15e})',
                  f'"out" ({gain.real:.15e} {gain.imag:.15e})']
    path.write_text("\n".join([*lines, "END", ""]))


def spectre_tran(path, points=40):
    lines = [
        "HEADER", '"PSFversion" "1.00"', '"analysis type" "tran"',
        "TYPE", '"sweep" FLOAT DOUBLE PROP(', '"key" "sweep"', ")",
        '"V" FLOAT DOUBLE PROP(', '"units" "V"', '"key" "node"', ")",
        '"I" FLOAT DOUBLE PROP(', '"units" "A"', '"key" "branch"', ")",
        "SWEEP", '"time" "sweep" PROP(', '"sweep_direction" 0', '"units" "s"', '"grid" 1', ")",
        "TRACE", '"I0:1" "I" PROP(', '"units" "A"', ")", '"VOP" "V"', '"VON" "V"', "VALUE",
    ]
    for index in range(points):
        lines += [f'"time" {index * 1e-10:.15e}', f'"I0:1" {1e-5 * index:.15e}',
                  f'"VOP" {0.9 + 0.01 * index:.15e}', f'"VON" {0.9 - 0.01 * index:.15e}']
    path.write_text("\n".join([*lines, "END", ""]))


def spectre_dcop(path):
    path.write_text("\n".join([
        "HEADER", '"PSFversion" "1.00"', '"analysis type" "dc"',
        "TYPE", '"V" FLOAT DOUBLE PROP(', '"units" "V"', '"key" "node"', ")",
        '"I" FLOAT DOUBLE PROP(', '"units" "A"', '"key" "branch"', ")",
        "VALUE", '"VDD:p" "I" -5.000000000000000e-05 PROP(', '"units" "A"', ")",
        '"out" "V" 1.000000000000000e+00', "END", ""]))


def spectre_devices(path):
    """Operating-point data of devices: STRUCT values with units, text and a note."""
    path.write_text("\n".join([
        "HEADER", '"PSFversion" "1.00"', '"analysis type" "info"',
        "TYPE", '"mos" STRUCT(', '"region" INT BYTE PROP(', '"key" "region"', ")",
        '"ids" FLOAT DOUBLE PROP(', '"units" "A"', '"description" "Drain current"', ")",
        '"vgs" FLOAT DOUBLE PROP(', '"units" "V"', ")", '"gm" FLOAT DOUBLE PROP(', '"units" "S"',
        ")", ") PROP(", '"key" "inst"', ")",
        '"state" STRING *', '"dB" FLOAT DOUBLE PROP(', '"units" "dB"', ")",
        "VALUE", '"M0" "mos" (', "2", "1.000000e-05", "6.000000e-01", "2.000000e-04",
        ") PROP(", '"model" "nch"', ")",
        '"M1" "mos" (2 2.000000e-05 -7.000000e-01 3.000000e-04)',
        '"gainMargin" "dB" nan PROP(', '"gainMarginInfo" "No gain margin. Phase does not reach 0 Deg"',
        ")", '"stb_state" "state" "The circuit is stable."', "END", ""]))


def spectre_groups(path, points=5):
    """A swept result with a GROUP of traces and a STRUCT trace."""
    lines = [
        "HEADER", '"PSFversion" "1.00"', '"analysis type" "noise"',
        "TYPE", '"sweep" FLOAT DOUBLE PROP(', '"key" "sweep"', ")",
        '"V" FLOAT DOUBLE PROP(', '"units" "V"', ")", '"I" COMPLEX DOUBLE PROP(', '"units" "A"', ")",
        '"parts" STRUCT(', '"flicker" FLOAT DOUBLE PROP(', '"units" "V^2/Hz"', ")",
        '"thermal" FLOAT DOUBLE PROP(', '"units" "V^2/Hz"', ")", ")",
        "SWEEP", '"freq" "sweep" PROP(', '"units" "Hz"', ")",
        "TRACE", '"group" GROUP 3', '"a" "V"', '"b" "I"', '"c" "V"', '"M0" "parts"', '"out" "V"',
        "VALUE",
    ]
    for index in range(points):
        lines += [f'"freq" {10.0 ** index:.6e}', f'"group" {index:.6e}', f"({index}.5 -{index}.5)",
                  f"{10 + index:.6e}", '"M0" (', f"{index}e-18", f"{2 * index}e-18", ")",
                  f'"out" {-index:.6e}']
    path.write_text("\n".join([*lines, "END", ""]))


def tick_scale(axis):
    return axis.get_major_formatter().scale


class AgentCliTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._temp = tempfile.TemporaryDirectory()
        cls.dir = Path(cls._temp.name)
        time = np.arange(200) * 1e-10
        rows = ["time,V(outp),V(outn),I(load)"] + [
            f"{t:.6e},{0.9 + 0.3 * np.sin(2e8 * t):.6f},{0.9 - 0.3 * np.sin(2e8 * t):.6f},"
            f"{1e-3 * np.cos(2e8 * t):.6e}" for t in time]
        (cls.dir / "tran.csv").write_text("\n".join(rows) + "\n")
        (cls.dir / "tran_pex.csv").write_text(
            "time,V(outp)\n" + "".join(f"{t:.6e},{0.85 + 0.25 * np.sin(2e8 * t):.6f}\n"
                                       for t in time[::3]))
        (cls.dir / "sweep.csv").write_text("vin (V),vout\n0,0\n0.5,0.9\n1,1.8\n")
        spectre_ac(cls.dir / "ac1.ac")
        spectre_tran(cls.dir / "tran.tran")
        spectre_dcop(cls.dir / "dcop.dc")

    @classmethod
    def tearDownClass(cls):
        cls._temp.cleanup()

    def out(self, name):
        return self.dir / self.id().rsplit(".", 1)[-1] / name

    # ── discovery ──
    def test_help_and_schema_describe_the_interface(self):
        code, text, _ = cli("--help")
        self.assertEqual(code, 0)
        self.assertIn("vplot render", text)
        code, text, _ = cli("render", "--help")
        self.assertEqual(code, 0)
        for expected in ("exit codes:", "rule_violation", "db20", "--json", "lab"):
            self.assertIn(expected, text)
        code, text, _ = cli("schema")
        schema = json.loads(text)
        self.assertEqual(code, 0)
        self.assertIn("traces", schema["properties"])
        self.assertEqual(schema["x-vplot"]["exit_codes"]["4"][:14], "rule_violation")
        for index, example in enumerate(SPEC_SCHEMA["examples"]):
            for figure in example.get("figures", [example]):
                _validate({**example.get("defaults", {}), **figure}, SPEC_SCHEMA, f"example{index}")

    def test_inspect_csv_psf_scalars_and_directory(self):
        code, info = cli_json("inspect", self.dir / "tran.csv")
        self.assertEqual((code, info["ok"], info["kind"]), (0, True, "waveforms"))
        self.assertEqual(info["x"], {"name": "Time", "unit": "s", "points": 200,
                                     "range": [0.0, 1.99e-08], "spacing": "linear"})
        self.assertEqual([(s["name"], s["unit"], s["kind"]) for s in info["signals"]],
                         [("V(outp)", "V", "real"), ("V(outn)", "V", "real"),
                          ("I(load)", "A", "real")])

        code, info = cli_json("inspect", self.dir / "ac1.ac")
        self.assertEqual((code, info["format"], info["analysis"]), (0, "PSF ASCII", "ac"))
        self.assertEqual((info["x"]["name"], info["x"]["unit"], info["x"]["spacing"]),
                         ("Frequency", "Hz", "log"))
        out = info["signals"][1]
        self.assertEqual((out["name"], out["unit"], out["kind"]), ("out", "V", "complex"))
        self.assertEqual(out["use"], ["db20(out)", "phase(out)"])
        self.assertAlmostEqual(out["db20_range"][1], 20 * np.log10(80), places=3)
        self.assertEqual(info["signals"][0]["unit"], "A")      # type "I" without units

        code, info = cli_json("inspect", self.dir / "dcop.dc")
        self.assertEqual((code, info["kind"]), (0, "scalars"))
        self.assertEqual(info["scalars"], [
            {"name": "VDD:p", "type": "I", "value": -5e-05, "unit": "A"},
            {"name": "out", "type": "V", "value": 1.0, "unit": "V"}])

        self.assertEqual(inspect_path(self.dir / "dcop.dc")["scalars"], info["scalars"])

        code, info = cli_json("inspect", self.dir)
        listed = {item["name"]: item for item in info["files"]}
        self.assertEqual(info["kind"], "directory")
        self.assertEqual((listed["ac1.ac"]["format"], listed["ac1.ac"]["analysis"]), ("psf", "ac"))
        self.assertEqual(listed["tran.csv"]["format"], "csv")
        code, text, _ = cli("inspect", self.dir / "ac1.ac")
        self.assertEqual(code, 0)
        self.assertIn("complex", text)

    # ── readers ──
    def test_spectre_psf_reader(self):
        ac = read_psf_ascii(self.dir / "ac1.ac")
        np.testing.assert_allclose(ac.x, FREQ, rtol=1e-14)
        np.testing.assert_allclose(ac.signals["out"], GAIN, rtol=1e-14)
        np.testing.assert_allclose(ac.signals["VDD:p"], SUPPLY, rtol=1e-14)
        self.assertEqual((ac.sweep, ac.sweep_unit, ac.header["analysis type"]), ("freq", "Hz", "ac"))
        self.assertEqual(ac.header["start"], 10.0)

        viewer = load_file(str(self.dir / "ac1.ac"))       # what the viewer opens
        self.assertEqual(list(viewer.signals), ["dB20(VDD:p)", "phase(VDD:p)", "dB20(out)",
                                                "phase(out)"])
        self.assertEqual(viewer.signal_units["phase(out)"], "deg")
        np.testing.assert_allclose(viewer.signals["dB20(out)"], 20 * np.log10(np.abs(GAIN)))
        self.assertAlmostEqual(viewer.signals["phase(out)"][-1], -90, delta=0.1)

        tran = read_psf_ascii(self.dir / "tran.tran")
        self.assertEqual(tran.units, {"I0:1": "A", "VOP": "V", "VON": "V"})
        self.assertEqual(tran.signals["VOP"].dtype, float)
        np.testing.assert_allclose(tran.signals["VON"], 0.9 - 0.01 * np.arange(40))

        text = (self.dir / "tran.tran").read_text().splitlines()
        cut = self.dir / "cut.tran"                       # a run that is still writing
        cut.write_text("\n".join(text[:-3]) + "\n")
        partial = read_psf_ascii(cut)
        self.assertTrue(partial.truncated)
        self.assertEqual({len(values) for values in partial.signals.values()} | {len(partial.x)},
                         {39})
        with self.assertRaisesRegex(ValueError, "no sweep"):
            load_file(str(self.dir / "dcop.dc"))

    def test_spectre_psf_structs_groups_and_text_values(self):
        spectre_devices(self.dir / "devices.info")
        info = inspect_path(self.dir / "devices.info")
        self.assertEqual((info["kind"], info["analysis"]), ("scalars", "info"))
        device, second, margin, state = info["scalars"]
        self.assertEqual(device, {
            "name": "M0", "type": "mos", "unit": "",
            "value": {"region": 2.0, "ids": 1e-05, "vgs": 0.6, "gm": 2e-04},
            "units": {"region": "", "ids": "A", "vgs": "V", "gm": "S"},
            "properties": {"model": "nch"}})
        self.assertEqual(second["value"]["vgs"], -0.7)      # the struct on one line
        self.assertEqual((margin["value"], margin["unit"], margin["properties"]),
                         (None, "dB", {"gainMarginInfo": "No gain margin. Phase does not reach 0 Deg"}))
        self.assertEqual((state["value"], state["type"]), ("The circuit is stable.", "state"))
        code, text, _ = cli("inspect", self.dir / "devices.info")
        self.assertEqual(code, 0)
        for expected in ("M0  (mos)", "ids                        1e-05 A", "gainMargin",
                         " nan dB", "gainMarginInfo: No gain margin", "The circuit is stable."):
            self.assertIn(expected, text)

        spectre_groups(self.dir / "groups.noise")
        psf = read_psf_ascii(self.dir / "groups.noise")
        steps = np.arange(5.0)
        self.assertEqual(list(psf.signals), ["a", "b", "c", "M0:flicker", "M0:thermal", "out"])
        np.testing.assert_allclose(psf.x, 10.0 ** steps)
        np.testing.assert_allclose(psf.signals["a"], steps)
        np.testing.assert_allclose(psf.signals["b"], (steps + 0.5) - 1j * (steps + 0.5))
        np.testing.assert_allclose(psf.signals["c"], 10 + steps)
        np.testing.assert_allclose(psf.signals["M0:thermal"], 2e-18 * steps)
        np.testing.assert_allclose(psf.signals["out"], -steps)
        self.assertEqual((psf.units["b"], psf.units["M0:flicker"]), ("A", "V^2/Hz"))
        self.assertFalse(psf.truncated)
        text = (self.dir / "groups.noise").read_text()      # group members under their names
        for index in range(5):
            text = text.replace(f'"group" {index:.6e}\n({index}.5 -{index}.5)\n{10 + index:.6e}\n',
                                f'"a" {index:.6e}\n"b" ({index}.5 -{index}.5)\n"c" {10 + index:.6e}\n')
        (self.dir / "named.noise").write_text(text)
        named = read_psf_ascii(self.dir / "named.noise")
        self.assertEqual(list(named.signals), list(psf.signals))
        for name in psf.signals:
            np.testing.assert_allclose(named.signals[name], psf.signals[name])

    def test_csv_x_axis_follows_the_header(self):
        for header, expected in {
                "time": ("time", "s"), "t": ("t", "s"), "Time (ns)": ("Time", "ns"),
                "freq": ("freq", "Hz"), "Frequency [MHz]": ("Frequency", "MHz"),
                "vin (V)": ("vin", "V"), "V(in)": ("V(in)", "V"), "code": ("code", ""),
                "Temperature [°C]": ("Temperature", "°C"), "": ("x", ""),
                "Unnamed: 0": ("x", "")}.items():
            with self.subTest(header=header):
                self.assertEqual(x_axis_from_header(header), expected)
        code = self.dir / "code.csv"
        code.write_text("code,inl\n" + "".join(f"{n},{1e-3 * (n % 7)}\n" for n in range(0, 4096, 64)))
        data = load_file(str(code))
        self.assertEqual((data.x_label, data.x_unit), ("code", ""))
        groups = group_signals(default_groups(data), data.signals)
        figure = export_waveforms(io.BytesIO(), data, PlotView(groups, {"inl": 0}), PlotStyle(),
                                  width=6, height=4, fmt="png")
        axis = figure.axes[0]                 # no unit: the values are drawn as they are
        self.assertEqual((axis.get_xlabel(), axis.get_ylabel()), ("code", "Value"))
        self.assertEqual((tick_scale(axis.xaxis), tick_scale(axis.yaxis)), (1.0, 1.0))
        self.assertEqual(plain_tick_axes(data, groups), {"x", 0})

        bare = self.dir / "bare.dat"          # no header row: the first row is data
        bare.write_text("0 1.0 5\n1e-9 2.0 6\n2e-9 3.0 7\n")
        data = load_file(str(bare))
        self.assertEqual((list(data.signals), data.x_label, len(data.x_data)), (["y1", "y2"], "x", 3))
        np.testing.assert_allclose(data.signals["y1"], [1.0, 2.0, 3.0])
        bare.write_text("# written by a script\n# time vout\n0 1.0\n1e-9 2.0\n")
        data = load_file(str(bare))           # numpy.savetxt(header="time vout")
        self.assertEqual((list(data.signals), data.x_label, data.x_unit, len(data.x_data)),
                         (["vout"], "time", "s", 2))
        noted = self.dir / "noted.vcsv"
        noted.write_text(";; X Axis: vin V\nvin,vout\n0,0\n0.5,0.9\n1,1.8\n")
        data = load_file(str(noted))
        self.assertEqual((data.x_label, data.x_unit), ("vin", "V"))
        data = load_file(str(DEMO))
        self.assertEqual((data.x_label, data.x_unit), ("time", "s"))

    def test_tick_values_follow_the_label(self):
        for unit, expected in {"V": True, "A": True, "Hz": True, "s": True, "Ohm": True,
                               "": False, "dB": False, "dBm": False, "deg": False, "Deg": False,
                               "LSB": False, "%": False, "ns": False, "mV": False,
                               "MHz": False}.items():
            with self.subTest(unit=unit):
                self.assertEqual(takes_si_prefix(unit), expected)
        x = np.array([0, 1e-9, 2e-9, 3e-9])
        data = WaveformData(x, "Time", "s", {"v": np.array([1e-3, 2e-3, 1.5e-3, 3e-3]),
                                             "ripple": np.array([0.01, 0.02, 0.015, 0.03])},
                            {"v": "V", "ripple": "dB"})

        def axes(view):
            return export_waveforms(io.BytesIO(), data, view, PlotStyle(), width=6, height=4,
                                    fmt="png").axes

        ax_v, ax_db = axes(PlotView({0: ["v"], 1: ["ripple"]}, {"v": 0, "ripple": 1}))
        self.assertEqual((ax_db.get_xlabel(), ax_v.get_ylabel(), ax_db.get_ylabel()),
                         ("Time [ns]", "[mV]", "[dB]"))
        self.assertEqual([tick_scale(ax_v.xaxis), tick_scale(ax_v.yaxis), tick_scale(ax_db.yaxis)],
                         [1e-9, 1e-3, 1.0])
        # a label written by the caller keeps the SI scale, as in VPlot 1.2.0 ...
        (ax,) = axes(PlotView({0: ["v"]}, {"v": 0}, xlabel="Time [ns]", ylabels={0: "Out [mV]"}))
        self.assertEqual([tick_scale(ax.xaxis), tick_scale(ax.yaxis)], [1e-9, 1e-3])
        # ... unless the view asks for the plain values
        (ax,) = axes(PlotView({0: ["v"]}, {"v": 0}, xlabel="Time [s]", ylabels={0: "Out [V]"},
                              plain_ticks={"x", 0}))
        self.assertEqual([tick_scale(ax.xaxis), tick_scale(ax.yaxis)], [1.0, 1.0])

        spec = {"output": str(self.out("plain.svg")), "svg_text": True, "data": {
            "x": x.tolist(), "xname": "Time", "xunit": "s",
            "signals": {"v": {"y": [1e-3, 2e-3, 1.5e-3, 3e-3], "unit": "V"}}}}
        (item,) = render_spec({**spec, "xlabel": "Time [s]", "ylabel": "Output [V]"})["outputs"]
        svg = Path(item["path"]).read_text()
        self.assertEqual((item["xlabel"], item["panels"][0]["ylabel"]), ("Time [s]", "Output [V]"))
        self.assertIn(">0.002<", svg)                       # not "2" under a label in volts
        self.assertIn(">2e\u221209<", svg)
        (item,) = render_spec({**spec, "yname": "Output"})["outputs"]
        self.assertEqual((item["xlabel"], item["panels"][0]["ylabel"]), ("Time [ns]", "Output [mV]"))
        self.assertIn(">2<", Path(item["path"]).read_text())

    def test_virtuoso_vcsv_and_csv_errors(self):
        vcsv = self.dir / "viva.vcsv"
        vcsv.write_text(";Version, 1, 0\n;/INN,;/OUT\n;X, Y,;X, Y\n;Re, Re,;Re, Re\n"
                        ";time, V,;time, V\n;s, V,;s, V\n0,0.9,0,1.8\n1e-9,0.8,1e-9,1.7\n"
                        "2e-9,0.7,2e-9,1.6\n")
        data = load_file(str(vcsv))
        self.assertEqual((list(data.signals), data.x_label, data.x_unit, data.signal_units),
                         (["/INN", "/OUT"], "time", "s", {"/INN": "V", "/OUT": "V"}))
        np.testing.assert_allclose(data.signals["/OUT"], [1.8, 1.7, 1.6])   # first row kept
        self.assertEqual(data.signal_x, {})
        vcsv.write_text(";Version, 1, 0\n;/A,;/B\n;X, Y,;X, Y\n;Re, Re,;Re, Re\n"
                        ";time, V,;time, V\n;s, V,;s, V\n0,1,0,5\n1e-9,2,5e-10,6\n,,1e-9,7\n")
        data = load_file(str(vcsv))
        self.assertEqual((len(data.signals["/A"]), len(data.signals["/B"])), (2, 3))
        np.testing.assert_allclose(data.signal_x["/B"], [0, 5e-10, 1e-9])
        result = render_spec({"input": str(vcsv), "output": str(self.out("own_x.svg"))})
        self.assertEqual(result["outputs"][0]["xlim"][1] > 1e-9, True)

        cases = {"empty.csv": ("", "is empty"), "head.csv": ("time,V(out)\n", "no numeric data"),
                 "words.csv": ("hello world\nfoo bar\n", "no numeric data"),
                 "blob.csv": (None, "binary")}
        for name, (text, message) in cases.items():
            with self.subTest(name=name):
                path = self.dir / name
                path.write_bytes(bytes(range(256)) * 4 if text is None else text.encode())
                with self.assertRaisesRegex(ValueError, message):
                    load_file(str(path))
        euro = self.dir / "euro.csv"                       # ';' with decimal commas
        euro.write_text("time;V(out)\n0;1,5\n1e-9;2,5\n2e-9;3,25\n")
        np.testing.assert_allclose(load_file(str(euro)).signals["V(out)"], [1.5, 2.5, 3.25])
        only_x = self.dir / "only_x.csv"
        only_x.write_text("time,note\n0,a\n1,b\n")
        with self.assertRaisesRegex(InputError, "no numeric signal column"):
            inspect_path(only_x)
        with self.assertRaises(InputError) as caught:
            inspect_path(self.dir / "blob.csv")
        self.assertIn("psfascii", caught.exception.hint)   # the advice is the hint
        mixed = self.dir / "mixed.csv"                     # a text cell must not stop the load
        mixed.write_text("time,V(out),note\n0,1,ok\n1e-9,n/a,ok\n2e-9,3,ok\n")
        data = load_file(str(mixed))
        self.assertEqual(list(data.signals), ["V(out)"])
        self.assertTrue(np.isnan(data.signals["V(out)"][1]))

    # ── rendering ──
    def test_render_csv_follows_the_figure_rules(self):
        target = self.out("vout.svg")
        code, result = cli_json("render", self.dir / "tran.csv", "-o", target,
                                "-s", "V(outp)=Positive", "-s", "V(outn)=Negative",
                                "--yname", "Output", "--xlim", "0", "1e-8", "--preview")
        self.assertEqual((code, result["ok"], result["warnings"][:0]), (0, True, []))
        (item,) = result["outputs"]
        svg = target.read_text()
        self.assertEqual(item["path"], str(target.resolve()))
        self.assertEqual((item["format"], item["width_in"], item["height_in"]), ("svg", 6.4, 4.0))
        self.assertEqual((item["xlabel"], item["xlim"]), ("Time [ns]", [0.0, 1e-8]))
        self.assertEqual(item["panels"], [{"ylabel": "Output [V]", "ylim": item["panels"][0]["ylim"],
                                           "signals": ["V(outp)", "V(outn)"],
                                           "labels": ["Positive", "Negative"]}])
        self.assertEqual(item["bytes"], target.stat().st_size)
        self.assertLessEqual(item["bytes"], 1_000_000)
        self.assertEqual(len(re.findall(r'stroke-width: ?2\.5', svg)), 4)   # 2 curves + legend
        self.assertNotIn("<text", svg)                                      # text as outlines
        self.assertEqual(svg.count('id="axes_'), 1)                         # one plot per file
        self.assertIn('id="legend_1"', svg)
        if item["font"] in LAB_FONTS:
            self.assertEqual(result["warnings"], [])
        else:
            self.assertIn("serif font resolved", result["warnings"][0])
        self.assertEqual(Path(item["preview"]).read_bytes()[:4], b"\x89PNG")
        self.assertEqual(sorted(path.name for path in target.parent.iterdir()),
                         ["vout.png", "vout.svg"])                           # no partial files

        code, result = cli_json("render", self.dir / "tran.csv", "-o", self.out("all.svg"))
        self.assertEqual(code, 0)                         # V and A signals: one file per unit
        self.assertEqual([(Path(item["path"]).name, item["panels"][0]["ylabel"])
                          for item in result["outputs"]],
                         [("all_p1.svg", "Voltage [V]"), ("all_p2.svg", "Current [mA]")])
        code, result = cli_json("render", self.dir / "tran.csv", "-o", self.out("named.svg"),
                                "--yname", "V=Output", "--yname", "A=Load current")
        self.assertEqual([item["panels"][0]["ylabel"] for item in result["outputs"]],
                         ["Output [V]", "Load current [mA]"])
        code, text, _ = cli("render", self.dir / "sweep.csv", "-o", self.out("dc.svg"))
        self.assertEqual(code, 0)
        self.assertIn("wrote", text)
        code, result = cli_json("render", self.dir / "sweep.csv", "-o", self.out("dc.svg"))
        self.assertEqual(result["outputs"][0]["xlabel"], "vin [V]")         # not "time [s]"

    def test_render_spectre_ac_as_bode_files(self):
        code, result = cli_json("render", self.dir / "ac1.ac", "-o", self.out("bode.svg"),
                                "-s", "db20(out)=Gain", "-s", "phase(out)=Phase")
        self.assertEqual(code, 0)
        gain, phase = result["outputs"]
        self.assertEqual((Path(gain["path"]).name, Path(phase["path"]).name),
                         ("bode_p1.svg", "bode_p2.svg"))
        self.assertTrue(gain["logx"] and phase["logx"])                     # log-spaced sweep
        self.assertEqual((gain["xlabel"], gain["panels"][0]["ylabel"], gain["panels"][0]["labels"]),
                         ("Frequency [Hz]", "Magnitude [dB]", ["Gain"]))
        self.assertEqual(phase["panels"][0]["ylabel"], "Phase [deg]")
        self.assertLess(gain["panels"][0]["ylim"][1], 45)
        code, result = cli_json("render", self.dir / "ac1.ac", "-o", self.out("raw.svg"),
                                "-s", "out")
        self.assertEqual((code, result["error"]["code"]), (3, "input_error"))
        self.assertIn("db20(out)", result["error"]["hint"])
        code, result = cli_json("render", self.dir / "tran.tran", "-o", self.out("tran.svg"),
                                "-s", "VOP", "-s", "VON", "--linx")
        self.assertEqual((code, result["outputs"][0]["panels"][0]["ylabel"]), (0, "Voltage [V]"))

    def test_render_spec_json_yaml_stdin_and_inline_data(self):
        spec = {"version": 1, "defaults": {"input": "tran.csv", "xlim": [0, 1e-8]}, "figures": [
            {"output": "figs/vout.svg", "yname": "Output",
             "traces": [{"signal": "V(outp)", "label": "Positive"}, "V(outn)=Negative"]},
            {"output": "figs/compare.svg", "style": {"line_styles": True}, "traces": [
                {"signal": "V(outp)", "label": "Schematic"},
                {"signal": "V(outp)", "label": "Post-layout", "input": "tran_pex.csv"}]},
            {"output": "figs/bode.svg", "input": "ac1.ac", "xlim": [10, 1e9],
             "traces": ["db20(out)", "phase(out)"], "yname": {"dB": "Gain", "deg": "Phase"}},
        ]}
        path = self.dir / "figures.json"
        path.write_text(json.dumps(spec))
        code, result = cli_json("render", path)
        self.assertEqual(code, 0, result)
        names = [Path(item["path"]).relative_to(self.dir).as_posix() for item in result["outputs"]]
        self.assertEqual(names, ["figs/vout.svg", "figs/compare.svg", "figs/bode_p1.svg",
                                 "figs/bode_p2.svg"])                       # relative to the spec
        compare = result["outputs"][1]["panels"][0]
        self.assertEqual((compare["signals"], compare["labels"]),
                         (["V(outp)", "V(outp) #2"], ["Schematic", "Post-layout"]))
        self.assertEqual(result["outputs"][2]["panels"][0]["ylabel"], "Gain [dB]")

        inline = {"output": str(self.out("inline.svg")), "yname": "INL", "data": {
            "x": [0, 1, 2, 3], "xname": "Code", "signals": {
                "inl": {"y": [0, 0.2, -0.1, 0.05], "unit": "LSB", "label": "INL"}}}}
        code, result = cli_json("render", "-", stdin=json.dumps(inline))
        self.assertEqual(code, 0, result)
        self.assertEqual((result["outputs"][0]["xlabel"], result["outputs"][0]["panels"][0]["ylabel"]),
                         ("Code", "INL [LSB]"))       # LSB takes no SI prefix
        try:
            import yaml  # noqa: F401
        except ImportError:
            self.skipTest("PyYAML is not installed")
        text = ("input: tran.csv\noutput: yaml/vout.svg\ntraces:\n  - V(outp)=Positive\n"
                "ylim: [0.5, 1.3]\n")
        (self.dir / "figure.yaml").write_text(text)
        code, result = cli_json("render", self.dir / "figure.yaml")
        self.assertEqual((code, result["outputs"][0]["panels"][0]["ylim"]), (0, [0.5, 1.3]))
        code, result = cli_json("render", "-", "--base-dir", self.dir,
                                stdin=text.replace("yaml/", "yaml2/"))
        self.assertEqual(code, 0, result)
        self.assertTrue((self.dir / "yaml2/vout.svg").exists())

    def test_render_is_reproducible_and_presets_differ(self):
        spec = {"input": str(self.dir / "tran.csv"), "traces": ["V(outp)=Positive"]}
        first, second = self.out("a.svg"), self.out("b.svg")
        render_spec({**spec, "output": str(first)})
        render_spec({**spec, "output": str(second)})
        self.assertEqual(first.read_bytes(), second.read_bytes())
        result = render_spec({**spec, "output": str(self.out("ieee.pdf")), "preset": "ieee-single",
                              "panels": "by-unit", "traces": ["V(outp)", "I(load)"]})
        (item,) = result["outputs"]
        self.assertEqual((item["width_in"], item["height_in"], len(item["panels"])), (3.5, 4.3, 2))
        self.assertEqual(Path(item["path"]).read_bytes()[:5], b"%PDF-")

    def test_large_data_is_reduced_to_stay_under_max_bytes(self):
        rng = np.random.default_rng(1)
        x = np.arange(200_000) * 1e-9
        y = np.sin(x * 2e4) + 0.3 * rng.standard_normal(len(x))
        spec = {"output": str(self.out("noise.svg")), "rules": {"max_bytes": 200_000},
                "data": {"x": x.tolist(), "xname": "Time", "xunit": "s",
                         "signals": {"v": {"y": y.tolist(), "unit": "V", "label": "Noise"}}}}
        result = render_spec(spec)
        (item,) = result["outputs"]
        self.assertTrue(item["decimated"])
        self.assertLessEqual(item["bytes"], 200_000)
        self.assertIn("min/max envelope", result["warnings"][0])
        self.assertAlmostEqual(item["panels"][0]["ylim"][1] - item["panels"][0]["ylim"][0],
                               (y.max() - y.min()) * 1.1, delta=0.02)        # extremes kept
        kept_x, kept_y = _envelope(x, y, 500)
        self.assertLessEqual(len(kept_y), 1002)
        self.assertEqual((kept_y.min(), kept_y.max(), kept_x[0], kept_x[-1]),
                         (y.min(), y.max(), x[0], x[-1]))
        with self.assertRaises(RuleError):
            render_spec({**spec, "output": str(self.out("noise.png")), "dpi": 600,
                         "rules": {"svg": False, "max_bytes": 20_000}})
        self.assertFalse(self.out("noise.png").exists())

    # ── failures ──
    def test_exit_codes_and_json_errors(self):
        csv, out = self.dir / "tran.csv", self.out("x.svg")
        cases = [
            (2, "usage_error", ["render", csv]),                                  # no -o
            (2, "usage_error", ["render", csv, "-o", out, "--style", "colour=red"]),
            (2, "usage_error", ["render", csv, "-o", self.out("x.bmp")]),
            (2, "usage_error", ["render", csv, "-o", out, "--xlim", "5", "1"]),
            (2, "usage_error", ["render", csv, "-o", out, "--bogus"]),            # argparse
            (2, "usage_error", ["render", "-", "-o", out]),
            (2, "usage_error", ["render", csv, "-o", out, "--yname", "Output", "--yname", "A=I"]),
            (3, "input_error", ["render", self.dir / "absent.csv", "-o", out]),
            (3, "input_error", ["render", csv, "-o", out, "-s", "V(out)"]),
            (3, "input_error", ["render", self.dir / "dcop.dc", "-o", out]),
            (3, "input_error", ["render", self.dir, "-o", out]),
            (3, "input_error", ["inspect", self.dir / "absent.csv"]),
            (4, "rule_violation", ["render", DEMO, "-o", out]),                   # CJK legend
            (4, "rule_violation", ["render", csv, "-o", self.out("x.png")]),      # SVG only
            (4, "rule_violation", ["render", csv, "-o", out, "--panels", "by-unit"]),
            (4, "rule_violation", ["render", csv, "-o", out, "--max-bytes", "2000",
                                   "-s", "V(outp)"]),
            (5, "output_error", ["render", csv, "-o", csv / "sub/x.svg", "-s", "V(outp)"]),
        ]
        for expected, name, argv in cases:
            with self.subTest(argv=[str(arg) for arg in argv[:5]]):
                code, out_text, err_text = cli(*argv, "--json")
                payload = json.loads(out_text)
                self.assertEqual((code, payload["ok"], payload["error"]["code"]),
                                 (expected, False, name), payload)
                self.assertEqual(payload["error"]["exit_code"], expected)
                self.assertTrue(payload["error"]["message"])
                self.assertNotIn("Traceback", err_text)
        self.assertFalse(self.out("x.svg").parent.exists()
                         and any(self.out("x.svg").parent.iterdir()))        # nothing written
        code, result = cli_json("render", csv, "-o", out, "-s", "V(out)")
        self.assertIn("V(outp)", result["error"]["hint"])                     # close match
        code, out_text, err_text = cli("render", csv, "-o", out, "-s", "V(out)")
        self.assertEqual((code, out_text), (3, ""))
        self.assertIn("vplot: error:", err_text)

        bad = {"input": str(csv), "output": str(out), "trace": ["V(outp)"]}
        with self.assertRaises(UsageError) as caught:
            render_spec(bad)
        self.assertIn("'traces'", caught.exception.hint)                      # did you mean
        with self.assertRaisesRegex(UsageError, "one value per unit"):
            render_spec({"input": str(csv), "output": str(out), "yname": "Output"})
        with self.assertRaisesRegex(InputError, "nothing to draw") as caught:
            render_spec({"output": str(out), "data": {"x": [1e6], "signals": {"v": [0.5]}}})
        self.assertIn("vplot inspect", caught.exception.hint)
        result = render_spec({"input": str(csv), "output": str(self.out("far.svg")),
                              "traces": ["V(outp)"], "xlim": [1, 2]})
        self.assertIn("no sample lies inside xlim", result["warnings"][0])
        with self.assertRaisesRegex(InputError, "Log Y requires positive data"):
            render_spec({"output": str(out), "logy": True,
                         "data": {"x": [1, 2, 3], "signals": {"v": [-1, -2, -3]}}})
        with patch("vplot.cli.render_spec", side_effect=RuntimeError("boom")):
            code, result = cli_json("render", csv, "-o", out)                 # a bug, not a figure
        self.assertEqual((code, result["error"]["code"], result["error"]["message"]),
                         (1, "internal_error", "RuntimeError: boom"))
        # relaxing the rules lets the same figures through
        code, result = cli_json("render", DEMO, "-o", self.out("cjk.png"), "--no-rules",
                                "--panels", "by-unit", "--dpi", "80")
        self.assertEqual((code, len(result["outputs"][0]["panels"])), (0, 2))

    def test_viewer_without_display_fails_cleanly(self):
        env = {key: value for key, value in os.environ.items()
               if key not in ("DISPLAY", "WAYLAND_DISPLAY")}
        env["PYTHONPATH"] = str(ROOT)
        for argv in (["view"], []):
            with self.subTest(argv=argv):
                result = subprocess.run([sys.executable, "-m", "vplot", *argv], env=env,
                                        capture_output=True, text=True, cwd=self.dir)
                self.assertEqual(result.returncode, 6, result.stderr)
                self.assertIn("vplot: error: The viewer", result.stderr)
                self.assertIn("vplot render --help", result.stderr)
                self.assertNotIn("Traceback", result.stderr)

    # ── process-level behaviour ──
    def test_commands_run_without_tk_or_display(self):
        env = {key: value for key, value in os.environ.items()
               if key not in ("DISPLAY", "WAYLAND_DISPLAY")}
        env["PYTHONPATH"] = str(ROOT)
        entry = ("import sys; from vplot.cli import main; code = main(); "
                 "assert 'tkinter' not in sys.modules, 'GUI imported'; "
                 "assert 'matplotlib.pyplot' not in sys.modules; sys.exit(code)")
        target = self.out("headless.svg")
        for argv in (["inspect", str(self.dir / "ac1.ac"), "--json"],
                     ["render", str(self.dir / "tran.csv"), "-o", str(target), "-s", "V(outp)",
                      "--json"],
                     ["schema"]):
            result = subprocess.run([sys.executable, "-c", entry, *argv], env=env,
                                    capture_output=True, text=True, cwd=self.dir)
            self.assertEqual(result.returncode, 0, result.stderr)
            json.loads(result.stdout)                      # stdout is exactly one JSON document
        self.assertTrue(target.exists())
        result = subprocess.run([sys.executable, "-m", "vplot", "render", "nope.csv", "-o",
                                 "x.svg"], env=env, capture_output=True, text=True, cwd=self.dir)
        self.assertEqual((result.returncode, result.stdout), (3, ""))

    def test_mcp_server_lists_and_calls_tools(self):
        target = self.out("mcp.svg")
        messages = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize",
             "params": {"protocolVersion": "2025-03-26", "capabilities": {},
                        "clientInfo": {"name": "test", "version": "0"}}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {
                "name": "vplot_inspect", "arguments": {"path": str(self.dir / "ac1.ac")}}},
            {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {
                "name": "vplot_render", "arguments": {"spec": {
                    "input": str(self.dir / "ac1.ac"), "output": str(target),
                    "traces": ["db20(out)=Gain"]}}}},
            {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {
                "name": "vplot_render", "arguments": {"spec": {"input": "absent.csv",
                                                               "output": "x.svg"}}}},
            {"jsonrpc": "2.0", "id": 6, "method": "resources/list"},
            {"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {
                "name": "vplot_inspect", "arguments": {}}},
        ]
        env = {**os.environ, "PYTHONPATH": str(ROOT)}
        env.pop("DISPLAY", None)
        result = subprocess.run(
            [sys.executable, "-m", "vplot", "mcp"], env=env, cwd=self.dir, text=True,
            input="".join(json.dumps(message) + "\n" for message in messages) + "not json\n",
            capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        replies = [json.loads(line) for line in result.stdout.splitlines()]
        self.assertEqual([reply["id"] for reply in replies], [1, 2, 3, 4, 5, 6, 7, None])
        self.assertEqual(replies[0]["result"]["protocolVersion"], "2025-03-26")
        self.assertEqual(replies[0]["result"]["serverInfo"]["name"], "vplot")
        self.assertEqual([tool["name"] for tool in replies[1]["result"]["tools"]],
                         ["vplot_inspect", "vplot_render"])
        inspected = json.loads(replies[2]["result"]["content"][0]["text"])
        self.assertEqual(inspected["signals"][1]["name"], "out")
        rendered = json.loads(replies[3]["result"]["content"][0]["text"])
        self.assertEqual((replies[3]["result"]["isError"], rendered["outputs"][0]["path"]),
                         (False, str(target.resolve())))
        self.assertTrue(target.exists())
        failed = json.loads(replies[4]["result"]["content"][0]["text"])
        self.assertEqual((replies[4]["result"]["isError"], failed["error"]["code"]),
                         (True, "input_error"))
        self.assertEqual((replies[5]["error"]["code"], replies[7]["error"]["code"]),
                         (-32601, -32700))
        missing = json.loads(replies[6]["result"]["content"][0]["text"])
        self.assertEqual((missing["error"]["code"], missing["error"]["message"]),
                         ("usage_error", "vplot_inspect: missing argument 'path'"))

    # ── the Python API that lab scripts already use ──
    def test_existing_python_api_still_works(self):
        data = WaveformData(np.array([0, 1e-9, 2e-9]), signals={"V(a)": np.array([0, 1e-3, 2e-3])},
                            signal_units={"V(a)": "V"})
        view = PlotView({0: ["V(a)"]}, {"V(a)": 0}, {"V(a)": "A"}, "Time [ns]", {0: "Out [mV]"},
                        (0, 2e-9), {})                    # the seven positional fields of 1.2.0
        style = PlotStyle(box=True, minor=True, font="serif", font_size=12, bold=True,
                          line_width=2.5)
        buffer = io.BytesIO()
        figure = export_waveforms(buffer, data, view, style, width=6.4, height=4.0, fmt="svg",
                                  svg_text=False)
        self.assertEqual((figure.axes[0].get_xlabel(), figure.axes[0].get_ylabel()),
                         ("Time [ns]", "Out [mV]"))
        self.assertIn(b"<svg", buffer.getvalue())
        named = PlotView({0: ["V(a)"]}, {"V(a)": 0}, ynames={0: "Output"})
        data.signal_x["V(a)"] = np.array([0, 5e-9, 1e-8])
        figure = export_waveforms(io.BytesIO(), data, named, style, width=6.4, height=4.0,
                                  fmt="png", metadata={"Software": None})
        self.assertEqual(figure.axes[0].get_ylabel(), "Output [mV]")
        self.assertAlmostEqual(figure.axes[0].lines[0].get_xdata()[-1], 1e-8)
        code, _, err = cli(DEMO, "--export", self.out("legacy.svg"), "--signals", "absent")
        self.assertEqual(code, 2)                          # the 1.2.0 command line is unchanged
        self.assertIn("unknown signals", err)
        comma = self.dir / "comma.csv"
        comma.write_text('time,"V(a,b)",V(c)\n0,1,2\n1e-9,2,3\n')
        self.out("legacy.svg").parent.mkdir(exist_ok=True)
        code, _, err = cli(comma, "--export", self.out("legacy.svg"), "--signals", "V(a,b)")
        self.assertEqual(code, 0, err)


if __name__ == "__main__":
    unittest.main()
