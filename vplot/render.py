"""Headless figure rendering from a declarative spec, for the command line and for agents.

Nothing in this module imports tkinter or needs a display.  The drawing itself is done by
vplot.plotting, so a figure looks the same as one exported from the viewer.

    from vplot.render import render_spec, inspect_path
    render_spec({"input": "ac1.ac", "output": "gain.svg", "traces": ["db20(out)"]})
"""

import difflib
import math
import os
import re
import unicodedata
from dataclasses import fields, replace
from pathlib import Path

import matplotlib
import numpy as np

from .parsers import (
    WaveformData, db20, detect_format, load_file, parse_csv, parse_psf_ascii, parse_vcsv,
    phase_deg, psf_waveforms, read_psf_ascii,
)
from .plotting import (
    EXPORT_FORMATS, FONT_SIZES, LEGEND_LOCATIONS, LINE_WIDTH_LIMITS, PALETTE_CHOICES,
    LogDataError, PlotStyle, PlotView, _font, export_waveforms, publication_height,
)

SPEC_VERSION = 1


class VPlotError(Exception):
    """A failure with a stable code and exit status for scripts and agents."""
    code, exit_code = "internal_error", 1

    def __init__(self, message, hint=None):
        super().__init__(message)
        self.hint = hint


class UsageError(VPlotError):       # wrong option, or a spec that does not follow the schema
    code, exit_code = "usage_error", 2


class InputError(VPlotError):       # input missing or unreadable, unknown signal, unusable data
    code, exit_code = "input_error", 3


class RuleError(VPlotError):        # the figure breaks an enabled figure rule
    code, exit_code = "rule_violation", 4


class OutputError(VPlotError):      # the output file cannot be written
    code, exit_code = "output_error", 5


class DisplayError(VPlotError):     # the viewer needs tkinter and a display
    code, exit_code = "no_display", 6


EXIT_CODES = {
    0: "success",
    1: "internal error (a bug; set VPLOT_DEBUG=1 for the traceback)",
    **{cls.exit_code: f"{cls.code}: {text}" for cls, text in (
        (UsageError, "bad option or spec"),
        (InputError, "input missing, unreadable or without the requested signal"),
        (RuleError, "the figure breaks an enabled figure rule; nothing is written"),
        (OutputError, "the output cannot be written"),
        (DisplayError, "the viewer needs tkinter and a display"),
    )},
}

# "lab" is the report/paper figure style: one thick-curve plot per SVG file with a legend,
# Times New Roman (Liberation Serif on Linux), English text, at most 1 MB.
PRESETS = {
    "lab": {
        "width_in": 6.4, "height_in": 4.0,
        "style": {"minor": True, "font": "serif", "font_size": 12, "bold": True,
                  "line_width": 2.5, "legend_location": "best"},
        "rules": {"english": True, "single_panel": True, "svg": True, "max_bytes": 1_000_000},
    },
    "ieee-single": {"width_in": 3.5, "style": {"font_size": 8, "line_width": 1.0}},
    "ieee-double": {"width_in": 7.16, "style": {"font_size": 8, "line_width": 1.0}},
}
RULES_OFF = {"english": False, "single_panel": False, "svg": False, "max_bytes": 0}
LAB_FONTS = ("Times New Roman", "Liberation Serif")


def _db10(values):
    with np.errstate(divide="ignore"):
        level = 10 * np.log10(np.abs(values))
    return np.where(np.isfinite(level), level, np.nan)


# name -> (function, unit of the result; None keeps the unit of the signal)
TRANSFORMS = {
    "db20": (db20, "dB"), "db10": (_db10, "dB"), "mag": (np.abs, None),
    "phase": (phase_deg, "deg"), "real": (np.real, None), "imag": (np.imag, None),
}
QUANTITIES = {"V": "Voltage", "A": "Current", "W": "Power", "dB": "Magnitude",
              "deg": "Phase", "Hz": "Frequency", "s": "Time"}
PANEL_MODES = ("split", "by-unit", "single")
_AUTO_BUCKETS = (4000, 2000, 1000, 500)
_PAIR = {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2}
_STYLE_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "description": "vplot.plotting.PlotStyle fields that override the preset.",
    "properties": {
        "box": {"type": "boolean", "description": "closed frame with ticks on four sides"},
        "minor": {"type": "boolean"}, "bold": {"type": "boolean"},
        "font": {"enum": ["sans", "serif"]},
        "font_size": {"type": "integer", "minimum": FONT_SIZES[0], "maximum": FONT_SIZES[-1]},
        "line_width": {"type": "number", "minimum": LINE_WIDTH_LIMITS[0],
                       "maximum": LINE_WIDTH_LIMITS[1]},
        "line_styles": {"type": "boolean", "description": "vary dashes between curves"},
        "palette": {"enum": list(PALETTE_CHOICES.values())},
        "grid": {"type": "boolean"}, "legend": {"type": "boolean"},
        "legend_frame": {"type": "boolean"}, "legend_location": {"enum": list(LEGEND_LOCATIONS)},
    },
}
_BY_UNIT = "A single value, or an object keyed by unit when the figure has several panels."
_FIGURE_PROPERTIES = {
    "output": {"type": "string", "description":
               "File to write (.svg, .pdf, .png, .eps). Relative paths start at the base "
               "directory: the spec file's directory, or the working directory."},
    "input": {"type": "string", "description":
              "Waveform file: CSV/TSV/DAT, VCSV, or Spectre PSF ASCII (ac1.ac, tran.tran)."},
    "input_format": {"enum": ["auto", "csv", "vcsv", "psf"]},
    "data": {"type": "object", "description":
             "Inline data instead of input: {\"x\": [...], \"xname\": \"Time\", \"xunit\": \"s\", "
             "\"signals\": {\"name\": [...] or {\"y\": [...], \"x\": [...], \"unit\": \"V\", "
             "\"label\": \"...\"}}}."},
    "traces": {"type": "array", "description":
               "Curves in drawing order: \"name\", \"db20(name)\", \"name=Legend label\", or "
               "{\"signal\", \"transform\", \"label\", \"unit\", \"input\"}; input draws a "
               "signal of another file. Default: every signal; complex signals as db20 and "
               "phase. Transforms: " + ", ".join(TRANSFORMS) + ".",
               "items": {"type": ["string", "object"]}},
    "preset": {"enum": list(PRESETS), "description":
               "lab (default): 6.4 x 4.0 in, serif bold 12 pt, 2.5 pt curves, and the rules "
               "english, single_panel, svg, max_bytes = 1000000. ieee-*: column width, "
               "sans 8 pt, 1 pt curves, no rules."},
    "style": _STYLE_SCHEMA,
    "width_in": {"type": "number", "exclusiveMinimum": 0},
    "height_in": {"type": "number", "exclusiveMinimum": 0},
    "dpi": {"type": "number", "exclusiveMinimum": 0, "description": "PNG resolution"},
    "svg_text": {"type": "boolean", "description":
                 "Keep SVG text as text. Default false: text becomes outlines, so the file "
                 "looks the same on a host without the font."},
    "xlabel": {"type": "string", "description":
               "Complete X label such as \"Time [s]\"; the tick values are then the data "
               "values, without an SI prefix. Prefer xname."},
    "ylabel": {"type": ["string", "object"], "description":
               "Complete Y label; the tick values are then the data values, without an SI "
               "prefix. Prefer yname. " + _BY_UNIT},
    "xname": {"type": "string", "description":
              "X quantity, drawn as \"Time [ns]\": the unit gets the SI prefix of the "
              "visible range and the tick values are scaled to match. Units that take no "
              "prefix (none, dB, deg, LSB, %) keep their values."},
    "yname": {"type": ["string", "object"], "description":
              "Y quantity, drawn as \"Gain [dB]\" or \"Output [mV]\". " + _BY_UNIT},
    "xunit": {"type": "string"},
    "yunit": {"type": "string", "description": "Unit for traces without one of their own."},
    "xlim": _PAIR,
    "ylim": {"type": ["array", "object"], "description": "[low, high]. " + _BY_UNIT},
    "logx": {"type": ["boolean", "null"], "description":
             "null (default): logarithmic when X is log-spaced over two decades or more."},
    "logy": {"type": "boolean"},
    "panels": {"enum": list(PANEL_MODES), "description":
               "split: one file per unit, named out_p1.svg, out_p2.svg (default under the "
               "single_panel rule). by-unit: one file with stacked subplots. single: every "
               "trace on one axis."},
    "max_points": {"type": "integer", "minimum": 0, "description":
                   "Reduce each curve to about this many points, keeping the min/max "
                   "envelope. 0 (default): only when a vector file exceeds max_bytes."},
    "preview": {"type": ["boolean", "string"], "description":
                "Also write a 100 dpi PNG of the figure (true: next to the output) so that "
                "an agent can look at it."},
    "rules": {"type": "object", "additionalProperties": False, "properties": {
        "english": {"type": "boolean", "description": "reject labels with non-Latin letters"},
        "single_panel": {"type": "boolean", "description": "one plot per file"},
        "svg": {"type": "boolean", "description": "the output must be SVG"},
        "max_bytes": {"type": "integer", "minimum": 0, "description": "0 switches it off"},
    }},
}
SPEC_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "title": "VPlot figure spec",
    "description":
        "Either one figure object, or {\"version\": 1, \"defaults\": {...}, \"figures\": [...]} "
        "where defaults holds figure keys shared by all figures.",
    "type": "object", "additionalProperties": False,
    "properties": {
        "version": {"const": SPEC_VERSION},
        "defaults": {"type": "object", "description": "Figure keys applied to every figure."},
        "figures": {"type": "array", "items": {"type": "object"}},
        **_FIGURE_PROPERTIES,
    },
    "examples": [
        {"input": "ac1.ac", "output": "bode.svg", "traces": ["db20(out)", "phase(out)"],
         "yname": {"dB": "Gain", "deg": "Phase"}, "preview": True},
        {"version": 1, "defaults": {"input": "tran.csv", "xlim": [0, 2e-8]}, "figures": [
            {"output": "vout.svg", "yname": "Output",
             "traces": [{"signal": "V(outp)", "label": "Positive"},
                        {"signal": "V(outn)", "label": "Negative"}]},
            {"output": "compare.svg", "traces": [
                {"signal": "V(out)", "label": "Schematic"},
                {"signal": "V(out)", "label": "Post-layout", "input": "tran_pex.csv"}]},
        ]},
    ],
}
_JSON_TYPES = {"string": str, "boolean": bool, "array": (list, tuple), "object": dict,
               "null": type(None)}


def _validate(value, schema, where):
    """Check value against the small JSON Schema subset used by SPEC_SCHEMA."""
    if "const" in schema and value != schema["const"]:
        raise UsageError(f"{where}: must be {schema['const']!r}, got {value!r}")
    if "enum" in schema and value not in schema["enum"]:
        choices = ", ".join(map(str, schema["enum"]))
        raise UsageError(f"{where}: {value!r} is not one of: {choices}")
    types = schema.get("type")
    if types:
        def matches(name):
            if name in ("number", "integer"):
                number = isinstance(value, (int, float)) and not isinstance(value, bool)
                return number and (name == "number" or float(value).is_integer())
            return isinstance(value, _JSON_TYPES[name])
        names = [types] if isinstance(types, str) else types
        if not any(matches(name) for name in names):
            raise UsageError(f"{where}: expected {' or '.join(names)}, "
                             f"got {type(value).__name__} {value!r}")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if not math.isfinite(value):
            raise UsageError(f"{where}: must be finite")
        low, high = schema.get("minimum"), schema.get("maximum")
        if (low is not None and value < low) or (high is not None and value > high) \
                or ("exclusiveMinimum" in schema and value <= schema["exclusiveMinimum"]):
            bound = (f"between {low} and {high}" if high is not None else
                     f"at least {low}" if low is not None else
                     f"greater than {schema.get('exclusiveMinimum')}")
            raise UsageError(f"{where}: {value!r} must be {bound}")
    if isinstance(value, (list, tuple)):
        if not schema.get("minItems", 0) <= len(value) <= schema.get("maxItems", len(value)):
            raise UsageError(f"{where}: expected {schema['minItems']} values, got {len(value)}")
        for index, item in enumerate(value):
            _validate(item, schema.get("items", {}), f"{where}[{index}]")
    if isinstance(value, dict) and "properties" in schema:
        for key, item in value.items():
            if key not in schema["properties"]:
                if schema.get("additionalProperties", True):
                    continue
                close = difflib.get_close_matches(str(key), schema["properties"], 1)
                raise UsageError(f"{where}: unknown key {key!r}",
                                 hint=(f"Did you mean {close[0]!r}? " if close else "")
                                 + "Allowed: " + ", ".join(schema["properties"]))
            _validate(item, schema["properties"][key], f"{where}.{key}")


def _jsonable(value):
    """Convert numpy values to JSON types; NaN and infinity become null."""
    if isinstance(value, dict):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, np.ndarray)):
        return [_jsonable(item) for item in value]
    if isinstance(value, (complex, np.complexfloating)):
        return [_jsonable(value.real), _jsonable(value.imag)]
    if isinstance(value, (bool, np.bool_)):
        return bool(value)
    if isinstance(value, (int, np.integer)):
        return int(value)
    if isinstance(value, (float, np.floating)):
        return float(value) if math.isfinite(value) else None
    return value


# ── Inputs ────────────────────────────────────────────────────────
def _read(path, input_format=None):
    """Load a waveform file, keeping complex signals complex."""
    path = Path(path)
    try:
        if input_format in (None, "auto"):
            return load_file(str(path), complex_mode="raw")
        if input_format == "psf":
            return parse_psf_ascii(str(path), complex_mode="raw")
        return {"csv": parse_csv, "vcsv": parse_vcsv}[input_format](str(path))
    except FileNotFoundError:
        raise InputError(f"Input file not found: {path}") from None
    except IsADirectoryError:
        raise InputError(f"{path} is a directory, not a waveform file.",
                         hint=f"List the results inside with: vplot inspect {path}") from None
    except (OSError, ValueError) as exc:
        message, _, hint = str(exc).partition("\n")     # parsers put the advice on line 2
        if "no sweep" in message:
            hint = f"Read the values with: vplot inspect {path} --json"
        raise InputError(message, hint=" ".join(hint.split()) or None) from exc


def _inline(spec, where):
    """Build WaveformData from the "data" object of a figure."""
    try:
        x = np.asarray(spec.get("x", ()), dtype=float)
        data = WaveformData(x, str(spec.get("xname", "x")), str(spec.get("xunit", "")))
        for name, item in dict(spec["signals"]).items():
            item = item if isinstance(item, dict) else {"y": item}
            data.signals[name] = np.asarray(item["y"], dtype=float)
            data.signal_units[name] = str(item.get("unit", ""))
            if "label" in item:
                data.signal_labels[name] = str(item["label"])
            own_x = np.asarray(item["x"], dtype=float) if "x" in item else x
            if len(own_x) != len(data.signals[name]):
                raise ValueError(f"signal {name!r} has {len(data.signals[name])} y values "
                                 f"for {len(own_x)} x values")
            if "x" in item:
                data.signal_x[name] = own_x
    except (KeyError, TypeError, ValueError) as exc:
        detail = f"missing key {exc}" if isinstance(exc, KeyError) else str(exc)
        raise UsageError(f"{where}.data: {detail}",
                         hint=_FIGURE_PROPERTIES["data"]["description"]) from exc
    if not data.signals:
        raise UsageError(f"{where}.data: signals is empty")
    return data


def _x_axis(data):
    """Return the default (quantity, unit) of the X axis."""
    return {"time": "Time", "freq": "Frequency"}.get(data.x_label, data.x_label), data.x_unit


def _log_spaced(x):
    x = np.asarray(x, dtype=float)
    if len(x) < 8 or not np.isfinite(x).all() or x[0] <= 0 or x[-1] < 100 * x[0]:
        return False
    steps = np.diff(np.log(x))
    return bool(np.all(steps > 0) and np.allclose(steps, steps.mean(), rtol=1e-3, atol=0))


def _envelope(x, y, buckets):
    """Keep the first and last sample and the extremes of each of `buckets` index ranges."""
    count = len(y)
    if count <= 2 * buckets + 2:
        return x, y
    keep = {0, count - 1}
    edges = np.linspace(0, count, buckets + 1).astype(int)
    finite = np.isfinite(y)
    for start, stop in zip(edges[:-1], edges[1:]):
        if finite[start:stop].any():
            keep.add(start + int(np.nanargmin(y[start:stop])))
            keep.add(start + int(np.nanargmax(y[start:stop])))
    index = np.fromiter(sorted(keep), dtype=int)
    return x[index], y[index]


# ── Traces ────────────────────────────────────────────────────────
def _unknown_signal(name, data, where):
    names = list(data.signals)
    close = difflib.get_close_matches(str(name), names, 3, 0.4)
    listed = ", ".join(names[:30]) + (f", ... ({len(names)} in total)" if len(names) > 30 else "")
    return InputError(f"{where}: no signal named {name!r}",
                      hint=(f"Close matches: {', '.join(close)}. " if close else "")
                      + f"Available: {listed}")


def _split_expression(text, data):
    """Split "db20(out)" into ("out", "db20"); an existing signal name always wins."""
    if text in data.signals:
        return text, None
    call = re.fullmatch(r"\s*([A-Za-z0-9]+)\((.+)\)\s*", text)
    if call and call.group(1).lower() in TRANSFORMS and call.group(2) in data.signals:
        return call.group(2), call.group(1).lower()
    return text, None


def _traces(figure, data, where, read):
    """Resolve the traces of a figure into [{key, x, y, unit, label}]."""
    listed = figure.get("traces")
    if not listed:
        listed = []
        for name, values in data.signals.items():
            if np.iscomplexobj(values):
                listed += [{"signal": name, "transform": "db20"},
                           {"signal": name, "transform": "phase"}]
            else:
                listed.append({"signal": name})
    resolved, used = [], set()
    for index, item in enumerate(listed):
        here = f"{where}.traces[{index}]"
        item = dict(item) if isinstance(item, dict) else {"signal": item}
        unknown = set(item) - {"signal", "transform", "label", "unit", "input"}
        if unknown or not isinstance(item.get("signal"), str):
            raise UsageError(f"{here}: expected a signal name or an object with the keys "
                             "signal, transform, label, unit, input", hint=f"Got: {item!r}")
        source = read(item["input"]) if item.get("input") else data
        name, transform = _split_expression(item["signal"], source)
        if name not in source.signals and "label" not in item:      # "db20(out)=Gain"
            for cut in (match.start() for match in re.finditer("=", name)):
                candidate = _split_expression(name[:cut], source)
                if candidate[0] in source.signals:
                    (name, transform), item["label"] = candidate, item["signal"][cut + 1:]
                    break
        transform = str(item.get("transform") or transform or "").lower() or None
        if name not in source.signals:
            raise _unknown_signal(name, source, here)
        if transform is not None and transform not in TRANSFORMS:
            raise UsageError(f"{here}: unknown transform {transform!r}",
                             hint="Transforms: " + ", ".join(TRANSFORMS))
        values = source.signals[name]
        unit = source.signal_units.get(name, "")
        if transform:
            function, new_unit = TRANSFORMS[transform]
            values, unit = function(values), unit if new_unit is None else new_unit
            key = f"{'dB' + transform[2:] if transform.startswith('db') else transform}({name})"
        elif np.iscomplexobj(values):
            raise InputError(
                f"{here}: signal {name!r} is complex (AC data) and needs a transform",
                hint=f"Use db20({name}), phase({name}), mag({name}), real({name}) or imag({name}).")
        else:
            key = name
        label = item.get("label") or (key if transform else source.signal_labels.get(name, name))
        base, copy = key, 2
        while key in used:
            key, copy = f"{base} #{copy}", copy + 1
        used.add(key)
        x = getattr(source, "signal_x", {}).get(name, source.x_data)
        y = np.asarray(values, dtype=float)
        length = min(len(x), len(y))
        resolved.append({"key": key, "x": np.asarray(x[:length], dtype=float), "y": y[:length],
                         "unit": str(item.get("unit") or unit or figure.get("yunit", "")),
                         "label": str(label)})
    return resolved


def _per_unit(figure, key, units, where):
    """Return {unit: value} for a figure key given as one value or as an object by unit."""
    value = figure.get(key)
    if value is None:
        return {}
    if isinstance(value, dict):
        unknown = [unit for unit in value if unit not in units]
        if unknown:
            raise UsageError(f"{where}.{key}: no panel with unit {unknown[0]!r}",
                             hint="Units in this figure: "
                             + ", ".join(repr(unit) for unit in units))
        return dict(value)
    if len(units) > 1:
        raise UsageError(
            f"{where}.{key}: the figure has {len(units)} panels, so give one value per unit",
            hint=f'For example {{"{units[0]}": ..., "{units[1]}": ...}} (on the command '
                 f'line: --{key} {units[0]}=... --{key} {units[1]}=...), or list traces of '
                 'one unit, or set "panels": "single".')
    return {units[0]: value}


def _limits(value, logarithmic, where):
    _validate(value, _PAIR, where)
    low, high = float(value[0]), float(value[1])
    if not low < high or (logarithmic and low <= 0):
        raise UsageError(f"{where}: need low < high" + (" and low > 0 on a log axis"
                                                        if logarithmic else ""))
    return low, high


def _non_english(text):
    """Letters outside Latin and Greek (CJK, kana, hangul, Cyrillic, ...), full-width forms."""
    return [char for char in text
            if (unicodedata.category(char).startswith("L") and ord(char) > 0x24F
                and not 0x370 <= ord(char) <= 0x3FF) or 0x3000 <= ord(char) <= 0x303F
            or 0xFF00 <= ord(char) <= 0xFFEF]


def _figure_settings(figure, where):
    preset = PRESETS[figure.get("preset", "lab")]
    known = {item.name for item in fields(PlotStyle)}
    style = {**preset.get("style", {}), **figure.get("style", {})}
    style.update({key: figure[key] for key in ("logy",) if key in figure})
    try:
        style = PlotStyle(**{key: value for key, value in style.items() if key in known})
    except TypeError as exc:
        raise UsageError(f"{where}.style: {exc}") from exc
    rules = {**RULES_OFF, **preset.get("rules", {}), **figure.get("rules", {})}
    return preset, style, rules


def _render_figure(figure, where, base_dir, read, warnings):
    _validate(figure, {"type": "object", "additionalProperties": False,
                       "properties": _FIGURE_PROPERTIES}, where)
    if "output" not in figure:
        raise UsageError(f"{where}: missing key 'output'")
    if ("input" in figure) == ("data" in figure):
        raise UsageError(f"{where}: give exactly one of 'input' and 'data'")
    preset, style, rules = _figure_settings(figure, where)
    output = (base_dir / figure["output"]).resolve()
    fmt = output.suffix.lower().lstrip(".")
    if fmt not in EXPORT_FORMATS:
        raise UsageError(f"{where}.output: {figure['output']!r} needs a suffix out of "
                         + ", ".join("." + item for item in EXPORT_FORMATS))
    if rules["svg"] and fmt != "svg":
        raise RuleError(
            f"{where}: rule 'svg' requires an .svg output, got .{fmt}",
            hint='Write SVG and add "preview": true (--preview) for a PNG copy, or switch '
                 'the rule off with "rules": {"svg": false} (--no-rules).')

    data = _inline(figure["data"], where) if "data" in figure else read(figure["input"])
    traces = _traces(figure, data, where, read)
    if not traces:
        raise InputError(f"{where}: the input contains no plottable signals")
    for trace in traces:
        trace["finite"] = int(np.count_nonzero(np.isfinite(trace["x"]) & np.isfinite(trace["y"])))
        if trace["finite"] < 2:
            warnings.append(f"{where}: {trace['label']!r} has {trace['finite']} finite "
                            "point(s) and draws no line")
    if all(trace["finite"] < 2 for trace in traces):
        del warnings[-len(traces):]
        raise InputError(
            f"{where}: no curve has two or more finite points, so there is nothing to draw",
            hint="Read single values with: vplot inspect FILE --json")
    mode = figure.get("panels") or ("split" if rules["single_panel"] else "by-unit")
    units = list(dict.fromkeys(trace["unit"] for trace in traces))
    if mode == "single":
        if len(units) > 1:
            warnings.append(f"{where}: traces with different units "
                            f"({', '.join(map(repr, units))}) share one axis")
        units = units[:1]
        panels = [traces]
    else:
        panels = [[trace for trace in traces if trace["unit"] == unit] for unit in units]
    if rules["single_panel"] and mode == "by-unit" and len(panels) > 1:
        raise RuleError(
            f"{where}: rule 'single_panel' allows one plot per file, but the traces have "
            f"{len(panels)} units ({', '.join(map(repr, units))})",
            hint='Use "panels": "split" (one file per unit), list traces of one unit, or '
                 'set "rules": {"single_panel": false}.')

    xname, xunit = _x_axis(data)
    xname, xunit = figure.get("xname", xname), figure.get("xunit", xunit)
    logx = figure.get("logx")
    if logx is None:
        logx = all(_log_spaced(trace["x"]) for trace in traces)
    style = replace(style, logx=bool(logx))
    ylabels = _per_unit(figure, "ylabel", units, where)
    ynames = {**{unit: QUANTITIES[unit] for unit in units if unit in QUANTITIES},
              **_per_unit(figure, "yname", units, where)}
    ylims = {unit: _limits(value, style.logy, f"{where}.ylim")
             for unit, value in _per_unit(figure, "ylim", units, where).items()}
    xlim = _limits(figure["xlim"], style.logx, f"{where}.xlim") if "xlim" in figure else None

    files = [panels] if mode != "split" else [[panel] for panel in panels]
    width = float(figure.get("width_in", preset["width_in"]))
    results = []
    for number, file_panels in enumerate(files, 1):
        target = output if len(files) == 1 else \
            output.with_name(f"{output.stem}_p{number}{output.suffix}")
        file_units = units[number - 1:number] if mode == "split" else units
        height = float(figure.get("height_in") or preset.get("height_in")
                       or publication_height(width, len(file_panels)))
        view = PlotView(groups={}, signal_indices={}, xlabel=figure.get("xlabel"), xlim=xlim)
        if view.xlabel is not None:         # a complete label holds for the plain values
            view.plain_ticks.add("x")
        for gid, (unit, panel) in enumerate(zip(file_units, file_panels)):
            view.groups[gid] = [trace["key"] for trace in panel]
            if unit in ylabels:
                view.ylabels[gid] = str(ylabels[unit])
                view.plain_ticks.add(gid)
            if unit in ynames:
                view.ynames[gid] = str(ynames[unit])
            if unit in ylims:
                view.ylims[gid] = ylims[unit]
        drawn = [trace for panel in file_panels for trace in panel]
        if xlim is not None and not any(
                np.any((trace["x"] >= xlim[0]) & (trace["x"] <= xlim[1])) for trace in drawn):
            warnings.append(f"{where}: no sample lies inside xlim [{xlim[0]:g}, {xlim[1]:g}]; "
                            f"the data spans {_span(np.concatenate([t['x'] for t in drawn]))}")
        shot = figure.get("preview") or None
        if shot is True:
            shot = target.with_suffix(".png")
        elif shot:
            shot = (base_dir / shot).resolve()
            if len(files) > 1:
                shot = shot.with_name(f"{shot.stem}_p{number}{shot.suffix}")
        if shot == target:
            raise UsageError(f"{where}.preview: the preview would overwrite the output")
        view.signal_indices = {trace["key"]: index for index, trace in enumerate(drawn)}
        view.labels = {trace["key"]: trace["label"] for trace in drawn}
        results.append(_write_file(
            target, fmt, drawn, view, style, rules, where, warnings,
            xname=str(xname), xunit=str(xunit), width=width, height=height,
            dpi=float(figure.get("dpi", 300)), svg_text=bool(figure.get("svg_text", False)),
            max_points=int(figure.get("max_points", 0)), preview=shot,
        ))
    return results


def _write_file(target, fmt, drawn, view, style, rules, where, warnings, *, xname, xunit,
                width, height, dpi, svg_text, max_points, preview):
    """Render one file next to its target and move it into place once it passes the rules."""
    def waveform_data(buckets):
        data = WaveformData(drawn[0]["x"], xname, xunit)
        for trace in drawn:
            x, y = trace["x"], trace["y"]
            if buckets:
                x, y = _envelope(x, y, buckets)
            data.signals[trace["key"]] = y
            data.signal_units[trace["key"]] = trace["unit"]
            if x is not data.x_data:
                data.signal_x[trace["key"]] = x
        return data

    def export(path, data, file_format, resolution):
        dated = {"svg": "Date", "pdf": "CreationDate"}.get(file_format)
        with matplotlib.rc_context({"svg.hashsalt": "vplot"}):
            return export_waveforms(
                path, data, view, style, width=width, height=height, dpi=resolution,
                svg_text=svg_text, fmt=file_format, metadata={dated: None} if dated else None)

    try:
        target.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise OutputError(f"Cannot create {target.parent}: {exc}") from exc
    partial = target.with_name(f".{target.name}.{os.getpid()}.part")
    attempts = [max_points // 2] if max_points else [0]
    if rules["max_bytes"] and fmt != "png":
        attempts += [buckets for buckets in _AUTO_BUCKETS
                     if not max_points or buckets < max_points // 2]
    try:
        for buckets in attempts:
            data = waveform_data(buckets)
            try:
                figure = export(partial, data, fmt, dpi)
            except LogDataError as exc:
                raise InputError(f"{where}: {exc}") from exc
            except OSError as exc:
                raise OutputError(f"Cannot write {target}: {exc}") from exc
            except ValueError as exc:
                raise UsageError(f"{where}: {exc}") from exc
            size = partial.stat().st_size
            if not rules["max_bytes"] or size <= rules["max_bytes"]:
                break
        else:
            raise RuleError(
                f"{where}: {target.name} would be {size} bytes, over the max_bytes rule "
                f"({rules['max_bytes']})",
                hint="Lower dpi for PNG, plot fewer signals or a narrower xlim, or raise "
                     '"rules": {"max_bytes": ...}.')
        axes = figure.axes
        texts = [axes[-1].get_xlabel(), *(ax.get_ylabel() for ax in axes)]
        if style.legend:
            texts += view.labels.values()
        foreign = [text for text in texts if _non_english(text)]
        if rules["english"] and foreign:
            raise RuleError(
                f"{where}: rule 'english' rejects the text {foreign[0]!r}"
                + (f" and {len(foreign) - 1} more" if len(foreign) > 1 else ""),
                hint='Give English text with "label" on the trace, xname/yname or '
                     'xlabel/ylabel, or set "rules": {"english": false}.')
        if rules["single_panel"] and len(axes) > 1:
            raise RuleError(f"{where}: rule 'single_panel' allows one plot per file")
        os.replace(partial, target)
    finally:
        if partial.exists():
            partial.unlink()

    family = _font(style, style.font_size).get_family()[0]
    if style.font == "serif" and rules["english"] and family not in LAB_FONTS:
        warnings.append(f"{where}: serif font resolved to {family!r}; install Times New "
                        "Roman or Liberation Serif for the lab figure style")
    if buckets:
        warnings.append(f"{where}: {target.name} drawn from a min/max envelope of "
                        f"{2 * buckets} points per curve"
                        + ("" if max_points else " to stay under max_bytes"))
    result = {
        "path": str(target), "format": fmt, "bytes": size,
        "width_in": width, "height_in": height, "font": family,
        "xlabel": axes[-1].get_xlabel(), "xlim": list(axes[0].get_xlim()),
        "logx": style.logx, "logy": style.logy,
        "points": max(len(values) for values in data.signals.values()),
        "decimated": bool(buckets),
        "panels": [{"ylabel": ax.get_ylabel(), "ylim": list(ax.get_ylim()),
                    "signals": list(names),
                    "labels": [view.labels[name] for name in names]}
                   for ax, names in zip(axes, view.groups.values())],
    }
    if preview:
        try:
            preview.parent.mkdir(parents=True, exist_ok=True)
            export(preview, data, "png", 100)
        except OSError as exc:
            raise OutputError(f"Cannot write {preview}: {exc}") from exc
        result["preview"] = str(preview)
    return result


def render_spec(spec, base_dir=None):
    """Render every figure of a spec. Return {"outputs": [...], "warnings": [...]}.

    spec is one figure object or {"version", "defaults", "figures"}; see SPEC_SCHEMA.
    Relative input and output paths start at base_dir (default: the working directory).
    Raises a VPlotError subclass; files of earlier figures stay in place.
    """
    if not isinstance(spec, dict):
        raise UsageError("spec: expected an object at the top level")
    base_dir = Path(base_dir or ".").resolve()
    if "figures" in spec:
        _validate({key: value for key, value in spec.items() if key in
                   ("version", "defaults", "figures")}, SPEC_SCHEMA, "spec")
        extra = [key for key in spec if key not in ("version", "defaults", "figures")]
        if extra:
            raise UsageError(f"spec: put {extra[0]!r} into 'defaults' or into a figure "
                             "when 'figures' is present")
        if not spec["figures"]:
            raise UsageError("spec.figures: is empty")
        figures = [({**spec.get("defaults", {}), **figure}, f"figures[{index}]")
                   for index, figure in enumerate(spec["figures"])]
    else:
        figure = {key: value for key, value in spec.items() if key != "version"}
        figures = [(figure, "figure")]

    cache = {}

    def reader(input_format):
        def read(path):
            path = (base_dir / path).resolve()
            if (path, input_format) not in cache:
                cache[path, input_format] = _read(path, input_format)
            return cache[path, input_format]
        return read

    outputs, warnings = [], []
    for figure, where in figures:
        outputs += _render_figure(figure, where, base_dir,
                                  reader(figure.get("input_format")), warnings)
    return _jsonable({"outputs": outputs, "warnings": warnings})


# ── Inspection ────────────────────────────────────────────────────
def _span(values):
    values = np.asarray(values, dtype=float)
    finite = values[np.isfinite(values)]
    return [float(finite.min()), float(finite.max())] if len(finite) else [None, None]


def inspect_path(path, input_format=None):
    """Describe a waveform file, or list the result files of a directory, as plain data."""
    path = Path(path)
    if not path.exists():
        raise InputError(f"Input file not found: {path}")
    if path.is_dir():
        files = []
        for item in sorted(path.iterdir())[:500]:
            if not item.is_file():
                continue
            entry = {"name": item.name, "bytes": item.stat().st_size}
            try:
                entry["format"] = detect_format(item)
                if entry["format"] == "psf":
                    with open(item, "r", encoding="utf-8", errors="replace") as f:
                        analysis = re.search(r'"analysis type"\s+"([^"]*)"', f.read(4096))
                    entry["analysis"] = analysis.group(1) if analysis else None
            except OSError as exc:
                entry["error"] = str(exc)
            files.append(entry)
        return {"path": str(path.resolve()), "kind": "directory", "files": files}

    kind = input_format if input_format not in (None, "auto") else None
    try:
        kind = kind or detect_format(path)
    except OSError as exc:
        raise InputError(str(exc)) from exc
    result = {"path": str(path.resolve()), "kind": "waveforms"}
    if kind == "psf":
        try:
            psf = read_psf_ascii(path)
        except (OSError, ValueError) as exc:
            message, _, hint = str(exc).partition("\n")
            raise InputError(message, hint=" ".join(hint.split()) or None) from exc
        if "analysis type" in psf.header:
            result["analysis"] = psf.header["analysis type"]
        if psf.sweep is None:
            result.update(kind="scalars", format="PSF ASCII",
                          scalars=[{"name": name, **item} for name, item in psf.scalars.items()])
            return _jsonable(result)
        data = psf_waveforms(psf, path, complex_mode="raw")
    else:
        data = _read(path, input_format)
    x = np.asarray(data.x_data, dtype=float)
    xname, xunit = _x_axis(data)
    increasing = bool(len(x) > 1 and np.all(np.diff(x) > 0))
    uniform = increasing and np.allclose(np.diff(x), (x[-1] - x[0]) / (len(x) - 1), rtol=1e-3)
    result.update(
        format=data.metadata.get("format"),
        x={"name": xname, "unit": xunit, "points": len(x), "range": _span(x),
           "spacing": "single point" if len(x) < 2 else "log" if _log_spaced(x) else
                      "linear" if uniform else "irregular" if increasing else "not increasing"},
        signals=[],
    )
    if data.metadata.get("truncated"):
        result["truncated"] = True
    for name, values in data.signals.items():
        entry = {"name": name, "unit": data.signal_units.get(name, ""),
                 "points": len(values)}
        if name in data.signal_labels:
            entry["label"] = data.signal_labels[name]
        if np.iscomplexobj(values):
            entry.update(kind="complex", magnitude_range=_span(np.abs(values)),
                         db20_range=_span(db20(values)),
                         use=[f"db20({name})", f"phase({name})"])
        else:
            entry.update(kind="real", range=_span(values))
        if name in data.signal_x:
            entry["x_range"] = _span(data.signal_x[name])
        result["signals"].append(entry)
    if not result["signals"]:
        raise InputError(
            f"{path.name} has an X column ({xname!r}, {len(x)} rows) but no numeric signal column",
            hint="Columns that hold text are skipped. Expected a header row, then rows of "
                 "numbers with X in the first column.")
    return _jsonable(result)
