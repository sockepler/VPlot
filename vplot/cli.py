"""Command-line entry point: headless commands for scripts and agents, and the viewer.

    vplot render  FILE|SPEC   write figures without a display
    vplot inspect FILE|DIR    list signals, units and ranges
    vplot schema              print the figure spec as JSON Schema
    vplot view    [FILE]      open the viewer (same as plain "vplot [FILE]")
    vplot mcp                 serve render and inspect as MCP tools on stdio

"vplot [FILE] --export OUT ..." keeps working as in VPlot 1.2.0.
"""

import argparse
import json
import os
from pathlib import Path
import re
import sys
import traceback

from . import __version__
from .parsers import load_file
from .plotting import (
    COLUMN_FONT_SIZE, COLUMN_LINE_WIDTH, COLUMN_WIDTHS, EXPORT_FORMATS, FONT_SIZES,
    LEGEND_LOCATIONS, LINE_WIDTH_LIMITS, PALETTE_CHOICES, PlotStyle, PlotView,
    default_groups, export_waveforms, group_signals, publication_height, signal_indices,
)
from .render import (
    EXIT_CODES, PANEL_MODES, PRESETS, SPEC_SCHEMA, TRANSFORMS, DisplayError, InputError,
    UsageError, VPlotError, inspect_path, render_spec,
)

COMMANDS = ("render", "inspect", "schema", "view", "mcp")
_COMMAND_HELP = """\
commands for scripts and agents (each has --help):
  vplot render  FILE|SPEC   write figures without a display
  vplot inspect FILE|DIR    list signals, units and ranges
  vplot schema              print the figure spec as JSON Schema
  vplot view    [FILE]      open the viewer
  vplot mcp                 serve render and inspect as MCP tools on stdio
"""
_EXIT_HELP = "exit codes:\n" + "\n".join(f"  {code}  {text}" for code, text in EXIT_CODES.items())
_RENDER_HELP = f"""\
SOURCE is a waveform file (CSV/TSV/DAT, VCSV, Spectre PSF ASCII such as ac1.ac) or a figure
spec (.json, .yaml, .yml, or "-" for a spec on stdin; see "vplot schema").

The default preset "lab" writes one plot per SVG file: 6.4 x 4.0 in, serif bold 12 pt
(Times New Roman, Liberation Serif on Linux), 2.5 pt curves, legend, text as outlines.
It enforces the figure rules: english (no CJK text), single_panel, svg, max_bytes 1000000.
Signals with different units go to OUT_p1.svg, OUT_p2.svg, ...

examples:
  vplot inspect ac1.ac --json
  vplot render ac1.ac -o bode.svg -s 'db20(out)=Gain' -s 'phase(out)=Phase' --preview
  vplot render tran.csv -o vout.svg -s 'V(out)=Output' --yname Output --xlim 0 2e-8 --json
  vplot render figures.json --json
  vplot render - --json < spec.json

transforms for -s: {", ".join(TRANSFORMS)}
style keys for --style: {", ".join(SPEC_SCHEMA["properties"]["style"]["properties"])}

{_EXIT_HELP}
"""


class _Parser(argparse.ArgumentParser):
    json_errors = False

    def error(self, message):
        if not _Parser.json_errors:
            super().error(message)
        print(json.dumps({"ok": False, "error": {
            "code": UsageError.code, "exit_code": UsageError.exit_code, "message": message,
            "hint": f"Run: {self.prog} --help"}}))
        raise SystemExit(UsageError.exit_code)


def _command_parser():
    parser = _Parser(prog="vplot", description="Headless VPlot commands.",
                     epilog=_COMMAND_HELP + "\n" + _EXIT_HELP,
                     formatter_class=argparse.RawDescriptionHelpFormatter)
    shared = argparse.ArgumentParser(add_help=False)
    shared.add_argument("--json", action="store_true",
                        help="print one JSON object on stdout: {\"ok\": true, ...} or "
                             "{\"ok\": false, \"error\": {code, exit_code, message, hint}}")
    commands = parser.add_subparsers(dest="command", required=True, parser_class=_Parser)

    render = commands.add_parser(
        "render", parents=[shared], help="write figures without a display",
        description="Render figures from a waveform file or from a figure spec.",
        epilog=_RENDER_HELP, formatter_class=argparse.RawDescriptionHelpFormatter)
    render.add_argument("source", metavar="SOURCE", help="waveform file, spec file, or -")
    render.add_argument("--base-dir", metavar="DIR",
                        help="start of relative paths in a spec (default: the spec's directory)")
    figure = render.add_argument_group("figure from a waveform file")
    figure.add_argument("-o", "--output", metavar="OUT", help=".svg, .pdf, .png or .eps")
    figure.add_argument("-s", "--signal", action="append", metavar="EXPR[=LABEL]",
                        help="curve to draw, repeatable: NAME or TRANSFORM(NAME), with an "
                             "optional legend label (default: every signal)")
    figure.add_argument("--input-format", choices=("auto", "csv", "vcsv", "psf"))
    figure.add_argument("--preset", choices=tuple(PRESETS), help="default: lab")
    figure.add_argument("--xname", help="X quantity, drawn as 'Time [ns]'")
    figure.add_argument("--yname", action="append", metavar="NAME | UNIT=NAME",
                        help="Y quantity, drawn as 'Gain [dB]'; with several units repeat "
                             "it per unit: --yname dB=Gain --yname deg=Phase")
    figure.add_argument("--xunit")
    figure.add_argument("--yunit", help="unit for signals without one")
    figure.add_argument("--xlabel", help="complete X label such as 'Time [s]'; the ticks then "
                                         "show the data values, without SI prefix")
    figure.add_argument("--ylabel", action="append", metavar="TEXT | UNIT=TEXT",
                        help="complete Y label, drawn over the data values (per unit as "
                             "for --yname)")
    figure.add_argument("--xlim", nargs=2, type=float, metavar=("LOW", "HIGH"))
    figure.add_argument("--ylim", nargs=2, type=float, metavar=("LOW", "HIGH"))
    scale = figure.add_mutually_exclusive_group()
    scale.add_argument("--logx", dest="logx", action="store_true", default=None,
                       help="default: automatic for log-spaced X")
    scale.add_argument("--linx", dest="logx", action="store_false")
    figure.add_argument("--logy", action="store_true", default=None)
    figure.add_argument("--panels", choices=PANEL_MODES,
                        help="split: one file per unit; by-unit: stacked; single: one axis")
    figure.add_argument("--width-in", type=float)
    figure.add_argument("--height-in", type=float)
    figure.add_argument("--dpi", type=float, help="PNG resolution (default: 300)")
    figure.add_argument("--style", action="append", metavar="KEY=VALUE",
                        help="style override, repeatable, e.g. --style line_width=2 "
                             "--style legend_location='lower left'")
    figure.add_argument("--svg-text", action="store_true", default=None,
                        help="keep SVG text as text instead of outlines")
    figure.add_argument("--max-points", type=int, metavar="N",
                        help="reduce each curve to a min/max envelope of about N points")
    figure.add_argument("--max-bytes", type=int, metavar="N",
                        help="size limit of an output file (lab: 1000000; 0: none)")
    figure.add_argument("--no-rules", action="store_true",
                        help="switch off the figure rules of the preset")
    figure.add_argument("--preview", nargs="?", const=True, metavar="PNG",
                        help="also write a 100 dpi PNG to look at (default: next to OUT)")

    inspect = commands.add_parser(
        "inspect", parents=[shared], help="list signals, units and ranges",
        description="Describe a waveform file: signals, units, ranges and X spacing. A "
                    "result without a sweep (DC operating point) lists its values. A "
                    "directory lists the files in it.", epilog=_EXIT_HELP,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    inspect.add_argument("path", metavar="FILE|DIR")
    inspect.add_argument("--input-format", choices=("auto", "csv", "vcsv", "psf"))

    commands.add_parser("schema", help="print the figure spec as JSON Schema",
                        description="Print the JSON Schema of the figure spec, with examples, "
                                    "presets, transforms and exit codes under x-vplot.")
    view = commands.add_parser("view", help="open the viewer",
                               description="Open the desktop viewer (needs a display).")
    view.add_argument("file", nargs="?")
    commands.add_parser("mcp", help="serve render and inspect as MCP tools on stdio",
                        description="Model Context Protocol server on stdin/stdout with the "
                                    "tools vplot_inspect and vplot_render.")
    return parser


def _style_value(text):
    try:
        return json.loads(text)
    except ValueError:
        return {"true": True, "false": False}.get(text.lower(), text)


def _load_spec(source):
    """Return (spec, base directory) for a spec file or for "-" (stdin)."""
    if source == "-":
        text, name, base, yaml_first = sys.stdin.read(), "<stdin>", Path.cwd(), False
    else:
        path = Path(source)
        try:
            text = path.read_text(encoding="utf-8")
        except OSError as exc:
            raise InputError(f"Cannot read the spec {source}: {exc.strerror or exc}") from exc
        name, base = source, path.resolve().parent
        yaml_first = path.suffix.lower() in (".yaml", ".yml")
    if not yaml_first:
        try:
            return json.loads(text), base
        except ValueError as exc:
            if source != "-" or text.lstrip().startswith(("{", "[")):
                raise UsageError(f"{name}: invalid JSON: {exc}") from exc
    try:
        import yaml
    except ImportError:
        raise UsageError(f"{name}: a YAML spec needs PyYAML",
                         hint="pip install pyyaml, or write the spec as JSON.") from None
    try:
        return yaml.safe_load(text), base
    except yaml.YAMLError as exc:
        raise UsageError(f"{name}: invalid YAML: {exc}") from exc


def _render(args):
    options = {key: getattr(args, key) for key in (
        "output", "input_format", "preset", "xname", "yname", "xunit", "yunit", "xlabel",
        "ylabel", "xlim", "ylim", "logx", "logy", "panels", "width_in", "height_in", "dpi",
        "svg_text", "max_points", "preview") if getattr(args, key) is not None}
    is_spec = args.source == "-" or Path(args.source).suffix.lower() in (".json", ".yaml", ".yml")
    if is_spec:
        used = [*options, *(key for key in ("signal", "style", "max_bytes") if getattr(args, key)
                            is not None), *(["no_rules"] if args.no_rules else [])]
        if used:
            flags = ", ".join("--" + key.replace("_", "-") for key in used)
            raise UsageError(f"{flags} applies to a waveform file, not to a spec",
                             hint="Put these settings into the spec; see: vplot schema")
        spec, base = _load_spec(args.source)
        return render_spec(spec, args.base_dir or base)

    if "output" not in options:
        raise UsageError("render needs -o OUT for a waveform file",
                         hint="Example: vplot render data.csv -o figure.svg")
    figure = {**options, "input": args.source}
    for key in ("yname", "ylabel"):         # one text, or UNIT=TEXT for each unit
        values = options.get(key)
        if values and (len(values) > 1 or re.match(r"[^\s=\[(]*=", values[0])):
            if not all("=" in value for value in values):
                raise UsageError(f"--{key} given more than once needs UNIT=TEXT each time",
                                 hint=f"Example: --{key} V=Output --{key} A=Current")
            figure[key] = dict(value.split("=", 1) for value in values)
        elif values:
            figure[key] = values[0]
    if args.signal:
        figure["traces"] = args.signal
    if args.style:
        figure["style"] = {}
        for text in args.style:
            key, separator, value = text.partition("=")
            if not separator:
                raise UsageError(f"--style expects KEY=VALUE, got {text!r}")
            figure["style"][key.strip().replace("-", "_")] = _style_value(value.strip())
    rules = {}
    if args.no_rules:
        rules.update(english=False, single_panel=False, svg=False, max_bytes=0)
    if args.max_bytes is not None:
        rules["max_bytes"] = args.max_bytes
    if rules:
        figure["rules"] = rules
    return render_spec(figure, args.base_dir or Path.cwd())


def _number(value):
    return "-" if value is None else f"{value:.6g}"


def _scalar(value):
    """Text of a value of a result without a sweep; JSON turned NaN into None."""
    if value is None:
        return "nan"
    if isinstance(value, float):
        return f"{value:.6g}"
    if isinstance(value, list):
        return "[" + ", ".join(_scalar(item) for item in value) + "]"
    return str(value)


def _print_result(command, result):
    if command == "render":
        for item in result["outputs"]:
            curves = [label for panel in item["panels"] for label in panel["labels"]]
            print(f"wrote {item['path']}  ({item['format']}, {item['bytes']} bytes, "
                  f"{item['width_in']:g} x {item['height_in']:g} in, "
                  f"{len(curves)} curve{'s' if len(curves) != 1 else ''}: {', '.join(curves)})")
            if "preview" in item:
                print(f"preview {item['preview']}")
    elif result["kind"] == "directory":
        for item in result["files"]:
            print(f"{item['name']:<28} {item.get('format', '?'):<7} "
                  f"{item.get('analysis') or '':<8} {item['bytes']} bytes")
    elif result["kind"] == "scalars":
        print(f"{result['path']}: {result['format']}, no sweep, "
              f"{len(result['scalars'])} values")
        for item in result["scalars"]:
            value = item["value"]
            if isinstance(value, dict):         # a struct, for example a device
                print(f"  {item['name']}  ({item['type']})")
                for key, part in value.items():
                    print(f"    {key:<26} {_scalar(part)} "
                          f"{item.get('units', {}).get(key, '')}".rstrip())
            else:
                print(f"  {item['name']:<28} {_scalar(value)} {item['unit']}".rstrip())
            for key, note in item.get("properties", {}).items():
                print(f"    {key}: {note}")
    else:
        x = result["x"]
        print(f"{result['path']}: {result['format']}, {x['points']} points")
        print(f"  X: {x['name']} [{x['unit']}]  {_number(x['range'][0])} .. "
              f"{_number(x['range'][1])}  ({x['spacing']})")
        for item in result["signals"]:
            low, high = item.get("range") or item["magnitude_range"]
            print(f"  {item['name']:<28} {item['kind']:<8} [{item['unit']}]  "
                  f"{_number(low)} .. {_number(high)}")
    for warning in result.get("warnings", ()):
        print(f"vplot: warning: {warning}", file=sys.stderr)


def _run_command(argv):
    _Parser.json_errors = "--json" in argv
    args = _command_parser().parse_args(argv)
    as_json = getattr(args, "json", False)
    try:
        if args.command == "mcp":
            from .mcp_server import serve
            return serve()
        if args.command == "view":
            return _view(args.file)
        if args.command == "schema":
            print(json.dumps({**SPEC_SCHEMA, "x-vplot": {
                "version": __version__, "presets": PRESETS, "transforms": list(TRANSFORMS),
                "exit_codes": EXIT_CODES}}, indent=2))
            return 0
        result = _render(args) if args.command == "render" else \
            inspect_path(args.path, args.input_format)
    except VPlotError as exc:
        error = {"code": exc.code, "exit_code": exc.exit_code, "message": str(exc),
                 "hint": exc.hint}
    except Exception as exc:        # a bug: report it in the same shape, never as a figure
        if os.environ.get("VPLOT_DEBUG"):
            traceback.print_exc()
        error = {"code": VPlotError.code, "exit_code": VPlotError.exit_code,
                 "message": f"{type(exc).__name__}: {exc}",
                 "hint": "Set VPLOT_DEBUG=1 for the traceback."}
    else:
        if as_json:
            print(json.dumps({"ok": True, "command": args.command, **result}))
        else:
            _print_result(args.command, result)
        return 0
    if as_json:
        print(json.dumps({"ok": False, "command": args.command, "error": error}))
    print(f"vplot: error: {error['message']}", file=sys.stderr)
    if error["hint"]:
        print(f"hint: {error['hint']}", file=sys.stderr)
    return error["exit_code"]


def _view(path=None):
    """Open the desktop viewer; fail with a readable message when there is no display."""
    headless = "Without a window use: vplot render --help"
    try:
        from .viewer import WaveformViewer
    except ImportError as exc:
        raise DisplayError(f"The viewer needs tkinter ({exc}).",
                           hint=f"Install python3-tkinter. {headless}") from exc
    try:
        app = WaveformViewer()
    except Exception as exc:
        if type(exc).__name__ != "TclError":
            raise
        raise DisplayError(f"The viewer cannot open a window: {exc}",
                           hint=f"Set DISPLAY or connect with ssh -X. {headless}") from exc
    if path:
        app.open_path(path)
    app.mainloop()
    return 0


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):     # a label the console cannot encode is escaped
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="backslashreplace")
    try:
        code = _main(list(sys.argv[1:] if argv is None else argv))
        sys.stdout.flush()
        return code
    except BrokenPipeError:         # for example "vplot schema | head"
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        return 0


def _main(argv):
    if argv and argv[0] in COMMANDS:
        return _run_command(argv)

    parser = argparse.ArgumentParser(prog="vplot", description="View or export analog waveforms.",
                                     epilog=_COMMAND_HELP,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--version", action="version", version=f"vplot {__version__}")
    parser.add_argument("file", nargs="?", help="CSV, VCSV, PSF ASCII, TSV or DAT waveform")
    export = parser.add_argument_group("headless export")
    export.add_argument("--export", metavar="OUT", help="write PNG, PDF, SVG or EPS without a display")
    export.add_argument("--signals", help="comma-separated input signal names (default: all)")
    export.add_argument("--width-in", type=float, default=7.16, help="figure width (default: 7.16)")
    export.add_argument("--height-in", type=float, help="figure height (default: based on subplot count)")
    export.add_argument("--dpi", type=int, default=300, help="resolution (default: 300)")
    export.add_argument("--style", choices=("box", "open"), default="box")
    export.add_argument("--font", choices=("sans", "serif"), default="sans")
    export.add_argument("--font-size", type=int, choices=FONT_SIZES, metavar="7–20",
                        help="font size in pt (default: 8 at IEEE column widths, otherwise 10)")
    export.add_argument("--line-width", type=float,
                        help="line width in pt (default: 1 at IEEE column widths, otherwise 1.5)")
    export.add_argument("--bold", action="store_true")
    export.add_argument("--line-styles", action="store_true", help="vary line dashes")
    export.add_argument("--minor", action="store_true", help="show minor ticks")
    export.add_argument("--logx", action="store_true")
    export.add_argument("--logy", action="store_true")
    export.add_argument("--no-grid", action="store_true")
    export.add_argument("--no-legend", action="store_true")
    export.add_argument("--no-legend-frame", action="store_true")
    export.add_argument("--legend-location", choices=LEGEND_LOCATIONS, default="upper right")
    export.add_argument("--palette", choices=tuple(PALETTE_CHOICES.values()), default="default")
    export.add_argument("--svg-text", action="store_true", help="keep SVG labels as text")
    args = parser.parse_args(argv)
    if args.export is None:
        try:
            return _view(args.file)
        except DisplayError as exc:
            print(f"vplot: error: {exc}\nhint: {exc.hint}", file=sys.stderr)
            return exc.exit_code

    if not args.file:
        parser.error("--export requires an input file")
    fmt = Path(args.export).suffix.lower().lstrip(".")
    if fmt not in EXPORT_FORMATS:
        parser.error("--export needs a .png, .pdf, .svg or .eps suffix")
    styled_defaults = PlotStyle()
    column_width = args.width_in in COLUMN_WIDTHS.values()
    font_size = args.font_size
    if font_size is None:
        font_size = COLUMN_FONT_SIZE if column_width else styled_defaults.font_size
    line_width = args.line_width
    if line_width is None:
        line_width = COLUMN_LINE_WIDTH if column_width else styled_defaults.line_width
    minimum, maximum = LINE_WIDTH_LIMITS
    if not minimum <= line_width <= maximum:
        parser.error(f"--line-width must be between {minimum:g} and {maximum:g}")
    try:
        data = load_file(args.file)
        groups = default_groups(data)
        indices = signal_indices(group_signals(groups, data.signals))
        names = list(data.signals)
        if args.signals is not None:
            requested = [name.strip() for name in args.signals.split(",")]
            if args.signals.strip() in groups:      # one name that contains a comma
                requested = [args.signals.strip()]
            unknown = [name for name in requested if name not in groups]
            if unknown:
                parser.error("unknown signals: " + ", ".join(repr(name) for name in unknown))
            names = [name for name in names if name in requested]
        if not names:
            parser.error("input contains no plottable signals")
        view = PlotView(group_signals(groups, names), indices)
        style = PlotStyle(
            box=args.style == "box", minor=args.minor, font=args.font,
            font_size=font_size, bold=args.bold, line_width=line_width,
            line_styles=args.line_styles, palette=args.palette,
            grid=not args.no_grid, legend=not args.no_legend,
            legend_frame=not args.no_legend_frame, legend_location=args.legend_location,
            logx=args.logx, logy=args.logy,
        )
        height = args.height_in
        if height is None:
            height = publication_height(args.width_in, len(view.groups))
        export_waveforms(args.export, data, view, style, width=args.width_in, height=height,
                         dpi=args.dpi, svg_text=args.svg_text, fmt=fmt)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    return 0
