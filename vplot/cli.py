"""Command-line entry point with an optional desktop viewer."""

import argparse
from pathlib import Path

from .parsers import load_file
from .plotting import (
    COLUMN_FONT_SIZE, COLUMN_LINE_WIDTH, COLUMN_WIDTHS, EXPORT_FORMATS, FONT_SIZES,
    LEGEND_LOCATIONS, LINE_WIDTH_LIMITS, PALETTE_CHOICES, PlotStyle, PlotView,
    default_groups, export_waveforms, group_signals, publication_height, signal_indices,
)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="vplot", description="View or export analog waveforms.")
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
        from .viewer import WaveformViewer

        app = WaveformViewer()
        if args.file:
            app.open_path(args.file)
        app.mainloop()
        return 0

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
