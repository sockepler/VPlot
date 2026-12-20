"""Waveform drawing shared by the desktop viewer and headless export."""

from collections import defaultdict
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
import re
from typing import Optional

import matplotlib
import numpy as np
from matplotlib import font_manager
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure
from matplotlib.ticker import (
    AutoMinorLocator, Formatter, LogFormatterMathtext, LogLocator,
    NullFormatter, NullLocator,
)

from .parsers import WaveformData, get_label


SIGNAL_COLORS = (
    "#0072BD", "#D95319", "#EDB120", "#7E2F8E",
    "#77AC30", "#4DBEEE", "#A2142F", "#005C1A",
    "#8B4513", "#4B0082", "#E64A19", "#00695C",
)
OKABE_ITO = (
    "#0072B2", "#D55E00", "#009E73", "#CC79A7",
    "#E69F00", "#56B4E9", "#000000", "#F0E442",
)
PALETTE_CHOICES = {"Default": "default", "Okabe–Ito": "okabe-ito"}
LINE_STYLES = ("-", "--", "-.", ":", (0, (3, 1, 1, 1)), (0, (5, 2)))
LEGEND_LOCATIONS = ("upper right", "upper left", "lower right", "lower left", "best")
COLUMN_WIDTHS = {"IEEE single column": 3.5, "IEEE double column": 7.16}
COLUMN_FONT_SIZE = 8
COLUMN_LINE_WIDTH = 1.0
FONT_SIZES = range(7, 21)
LINE_WIDTH_LIMITS = (0.5, 6.0)
EXPORT_FORMATS = ("png", "pdf", "svg", "eps")

SI_PREFIXES = (
    (1e-15, "f"), (1e-12, "p"), (1e-9, "n"), (1e-6, "u"),
    (1e-3, "m"), (1, ""), (1e3, "k"), (1e6, "M"), (1e9, "G"),
)
# Units that are never written with an SI prefix, and units that already carry one.
_PLAIN_UNITS = frozenset(("deg", "degree", "degrees", "°", "%", "ppm", "bit", "bits"))
_PREFIXED_UNIT = re.compile(r"[fpnuµμmkMGT](?:s|V|A|Hz|W|F|H|Ohm|Ω|J|C|S|m)")

_CJK_PRIORITY = (
    "Microsoft YaHei", "Noto Sans CJK SC", "SimHei", "Yu Gothic",
    "Meiryo", "BIZ UDGothic", "MS Gothic", "Droid Sans Fallback", "Noto Sans CJK JP",
)
# Prefer TrueType families for selectable and portable PDF text.
_SERIF_PRIORITY = (
    "Times New Roman", "Liberation Serif", "Nimbus Roman", "STIXGeneral", "DejaVu Serif",
)
_SANS_PRIORITY = (
    "Arial", "Helvetica", "Liberation Sans", "Nimbus Sans", "DejaVu Sans",
)


@dataclass(frozen=True)
class PlotStyle:
    box: bool = True
    minor: bool = False
    font: str = "sans"
    font_size: int = 10
    bold: bool = False
    line_width: float = 1.5
    line_styles: bool = False
    palette: str = "default"
    grid: bool = True
    legend: bool = True
    legend_frame: bool = True
    legend_location: str = "upper right"
    logx: bool = False
    logy: bool = False


@dataclass
class PlotView:
    groups: dict[int, list[str]]
    signal_indices: dict[str, int]
    labels: dict[str, str] = field(default_factory=dict)
    xlabel: Optional[str] = None
    ylabels: dict[int, str] = field(default_factory=dict)
    xlim: Optional[tuple[float, float]] = None
    ylims: dict[int, tuple[float, float]] = field(default_factory=dict)
    # Quantity per subplot, drawn as "Gain [dB]" with the SI prefix of the visible range.
    ynames: dict[int, str] = field(default_factory=dict)
    # Axes ("x" or a subplot ID) whose tick values are drawn as they are, without the SI
    # scale; for a complete label such as "Time [s]" that must hold for any range.
    plain_ticks: set = field(default_factory=set)


class LogDataError(ValueError):
    def __init__(self, axis: str, message: str):
        super().__init__(message)
        self.axis = axis


def default_groups(data: WaveformData) -> dict[str, int]:
    """Assign subplot IDs by unit in input order."""
    units = {}
    return {name: units.setdefault(data.signal_units.get(name, ""), len(units))
            for name in data.signals}


def group_signals(groups: dict[str, int], names) -> dict[int, list[str]]:
    grouped = defaultdict(list)
    for name in names:
        grouped[groups[name]].append(name)
    return dict(sorted(grouped.items()))


def signal_indices(groups: dict[int, list[str]]) -> dict[str, int]:
    ordered = (name for names in groups.values() for name in names)
    return {name: index for index, name in enumerate(ordered)}


def signal_color(style: PlotStyle, index: int) -> str:
    palette = OKABE_ITO if style.palette == "okabe-ito" else SIGNAL_COLORS
    return palette[index % len(palette)]


def si_format(value: float, unit: str = "") -> str:
    if value == 0:
        return f"0 {unit}"
    scale, prefix = _best_si(value, value)
    return f"{value / scale:.4g} {prefix}{unit}"


def takes_si_prefix(unit) -> bool:
    """False for a missing unit, for dB, degrees, LSB, % and for units such as "ns"."""
    text = str(unit or "").strip()
    lowered = text.lower()
    return bool(text) and not lowered.startswith(("db", "lsb")) \
        and lowered not in _PLAIN_UNITS and not _PREFIXED_UNIT.fullmatch(text)


def plain_tick_axes(data, groups) -> set:
    """Return the axes ("x" or a subplot ID) of a view whose unit takes no SI prefix."""
    axes = set() if takes_si_prefix(data.x_unit) else {"x"}
    return axes | {gid for gid, names in groups.items()
                   if names and not takes_si_prefix(data.signal_units.get(names[0], ""))}


def _best_si(vmin, vmax):
    """Return the shared scale and prefix for a linear view."""
    max_abs = max(abs(vmin), abs(vmax))
    if max_abs:
        for scale, prefix in SI_PREFIXES:
            if max_abs < scale * 1000:
                return scale, prefix
    return 1.0, ""


class SIAxisFormatter(Formatter):
    def __init__(self, scale=1.0, minus="-"):
        self.scale = scale
        self.minus = minus

    def __call__(self, value, pos=None):
        num = value / self.scale
        if num == 0:
            return "0"
        integer = round(num)
        if 0 < abs(integer) < 1e7 and abs(num - integer) < abs(num) * 1e-9:
            label = str(integer)
        else:
            label = f"{num:.4g}"
        return label.replace("-", self.minus)


def _font(style: PlotStyle, size: int):
    available = {font.name for font in font_manager.fontManager.ttflist}
    cjk = [family for family in _CJK_PRIORITY if family in available]
    serif = style.font == "serif"
    priority = _SERIF_PRIORITY if serif else _SANS_PRIORITY
    fallback = priority[-1]
    latin = next((family for family in priority if family in available), fallback)
    families = [latin, *cjk]
    if latin != fallback:
        families.append(fallback)
    return font_manager.FontProperties(
        family=families,
        weight="bold" if style.bold else "normal",
        size=size, math_fontfamily="stix" if serif else "dejavusans",
    )


def figure_minus(font):
    return _minus_for_families(tuple(font.get_family()), font.get_weight())


@lru_cache(maxsize=32)
def _minus_for_families(families, weight):
    for family in families:
        properties = font_manager.FontProperties(family=[family], weight=weight)
        try:
            path = font_manager.findfont(properties, fallback_to_default=False)
        except ValueError:
            continue
        if font_manager.get_font(path).get_char_index(0x2212):
            return "−"
    return "-"


def valid_limits(limits, logarithmic=False):
    low, high = limits
    return (np.isfinite(limits).all() and low < high
            and (not logarithmic or low > 0))


def _trace_data(data, view, style):
    traces = {}
    empty_groups = []
    own_x = getattr(data, "signal_x", None) or {}
    for gid, names in view.groups.items():
        has_log_data = False
        for name in names:
            x, y = own_x.get(name, data.x_data), data.signals[name]
            length = min(len(x), len(y))
            x, y = x[:length], y[:length]
            if style.logx or style.logy:
                valid = np.isfinite(x) & np.isfinite(y)
                if style.logx:
                    valid &= x > 0
                if style.logy:
                    valid &= y > 0
                has_log_data |= bool(valid.any())
                x, y = np.where(valid, x, np.nan), np.where(valid, y, np.nan)
            traces[name] = x, y
        if not has_log_data:
            empty_groups.append(gid)
    if style.logx and traces and len(empty_groups) == len(view.groups):
        raise LogDataError("x", "Log X requires positive X values with finite signal data.")
    if style.logy and empty_groups:
        raise LogDataError("y", f"Log Y requires positive data in subplot {empty_groups[0] + 1}.")
    return traces


def _format_axis(axis, limits, minus, plain=False):
    if axis.get_scale() == "log":
        axis.set_major_formatter(LogFormatterMathtext(base=10, labelOnlyBase=True))
        prefix = ""
    else:
        scale, prefix = (1.0, "") if plain else _best_si(*limits)
        axis.set_major_formatter(SIAxisFormatter(scale, minus))
    return prefix


def refresh_axis_labels(axes, data, view, style):
    """Update SI formatting and labels from the actual displayed limits.

    Tick values are divided by the SI scale of the visible range and the prefix goes into
    the automatic label ("time [ns]").  An axis keeps its plain values when it is listed in
    view.plain_ticks, or when its label is automatic and its unit takes no prefix (none,
    dB, deg, LSB, %), because nothing would show the scale.  A label given in view.xlabel
    or view.ylabels does not switch the scale off: the caller writes the prefix.
    """
    if not axes:
        return
    font = _font(style, style.font_size)
    minus = figure_minus(font)
    shared_x, bottom = axes[0], axes[-1]
    plain = getattr(view, "plain_ticks", ())
    prefix = _format_axis(shared_x.xaxis, shared_x.get_xlim(), minus, "x" in plain or (
        view.xlabel is None and not takes_si_prefix(data.x_unit)))
    xlabel = data.x_label
    if data.x_unit:
        xlabel += f" [{prefix}{data.x_unit}]"
    bottom.set_xlabel(xlabel if view.xlabel is None else view.xlabel,
                      fontproperties=font, color="#222222", labelpad=6)
    for ax, (gid, names) in zip(axes, view.groups.items()):
        unit = data.signal_units.get(names[0], "")
        prefix = _format_axis(ax.yaxis, ax.get_ylim(), minus, gid in plain or (
            gid not in view.ylabels and not takes_si_prefix(unit)))
        ylabel = f"[{prefix}{unit}]" if unit else "Value"
        quantity = getattr(view, "ynames", {}).get(gid)
        if quantity:
            ylabel = f"{quantity} [{prefix}{unit}]" if prefix or unit else quantity
        ax.set_ylabel(view.ylabels.get(gid, ylabel),
                      fontproperties=font, color="#222222", labelpad=6)


def _style_axis_ticks(ax, style):
    for axis in (ax.xaxis, ax.yaxis):
        if axis.get_scale() == "log":
            axis.set_major_locator(LogLocator(base=10, subs=(1,)))
            minor = LogLocator(base=10, subs=tuple(range(2, 10)), numticks=100)
        else:
            minor = AutoMinorLocator()
        axis.set_minor_locator(minor if style.minor else NullLocator())
        axis.set_minor_formatter(NullFormatter())
    for which, length, width in (("major", 4.5, 0.8), ("minor", 2.25, 0.6)):
        ax.tick_params(axis="both", which=which, colors="#222222",
                       direction="in", length=length, width=width,
                       bottom=True, left=True, top=style.box, right=style.box,
                       labelbottom=True, labelleft=True, labeltop=False, labelright=False)
    tick_font = _font(style, style.font_size - 1)
    for axis in (ax.xaxis, ax.yaxis):
        for tick in axis.get_major_ticks():
            tick.label1.set_fontproperties(tick_font)
            tick.label2.set_fontproperties(tick_font)


def apply_plot_style(axes, data, view, style):
    """Apply visual settings in place so axes retain navigation history."""
    for ax, names in zip(axes, view.groups.values()):
        for side, spine in ax.spines.items():
            spine.set_visible(style.box or side in ("left", "bottom"))
            spine.set_color("#222222" if style.box else "#444444")
            spine.set_linewidth(0.8)
        ax.set_axisbelow(True)
        ax.grid(False, which="both")
        if style.grid:
            ax.grid(True, which="major", color="#D4D4D4" if style.box else "#E0E0E0",
                    linewidth=0.45 if style.box else 0.5,
                    linestyle=":" if style.box else "--")
        _style_axis_ticks(ax, style)

        # Waveform lines are created first. The GUI can append cursor artists.
        lines = list(ax.lines[:len(names)])
        labels = []
        for line, name in zip(lines, names):
            index = view.signal_indices[name]
            label = view.labels.get(name, get_label(data, name))
            labels.append(label)
            line.set(color=signal_color(style, index), label=label,
                     linewidth=style.line_width,
                     linestyle=LINE_STYLES[index % len(LINE_STYLES)]
                     if style.line_styles else "-")
        if ax.get_legend() is not None:
            ax.get_legend().remove()
        if style.legend:
            legend = ax.legend(
                lines, labels, loc=style.legend_location, prop=_font(style, style.font_size),
                frameon=style.legend_frame, fancybox=False, framealpha=1,
                facecolor="white", edgecolor="#333333", labelcolor="#1A1A1A",
                handlelength=2.2, handleheight=1.0, handletextpad=0.5,
                borderpad=0.5, labelspacing=0.35,
            )
            legend.get_frame().set_linewidth(0.6)
    refresh_axis_labels(axes, data, view, style)


def render_waveforms(figure: Figure, data: WaveformData, view: PlotView,
                     style: PlotStyle):
    """Draw the selected groups and return their axes in subplot order."""
    traces = _trace_data(data, view, style)
    figure.clear()
    axes = []
    for index, (gid, names) in enumerate(view.groups.items(), 1):
        ax = figure.add_subplot(len(view.groups), 1, index, sharex=axes[0] if axes else None)
        ax.set_facecolor("white")
        if style.logx and not axes:
            ax.set_xscale("log", nonpositive="mask")
        if style.logy:
            ax.set_yscale("log", nonpositive="mask")
        for name in names:
            ax.plot(*traces[name], antialiased=True, zorder=2)
        if gid in view.ylims and valid_limits(view.ylims[gid], style.logy):
            ax.set_ylim(view.ylims[gid])
        axes.append(ax)
    if axes and view.xlim is not None and valid_limits(view.xlim, style.logx):
        axes[0].set_xlim(view.xlim)
    apply_plot_style(axes, data, view, style)
    return axes


def publication_height(width: float, panels: int) -> float:
    return max(1, panels) * (2.0 if width <= 4 else 2.5) + 0.3


def export_waveforms(path, data, view, style, *, width, height, dpi=300, svg_text=False,
                     fmt=None, metadata=None):
    """Render to a separate canvas with an exact page size and no GUI artists.

    metadata is passed to Figure.savefig, for example {"Date": None} for an SVG
    without a time stamp.
    """
    fmt = fmt or Path(path).suffix.lower().lstrip(".")
    if fmt not in EXPORT_FORMATS:
        raise ValueError(f"Unsupported export format: {fmt or '(missing extension)'}")
    if not np.isfinite([width, height, dpi]).all() or min(width, height, dpi) <= 0:
        raise ValueError("Export width, height and DPI must be finite and positive.")
    with matplotlib.rc_context({"pdf.fonttype": 42, "ps.fonttype": 42,
                                "svg.fonttype": "none" if svg_text else "path",
                                "axes.unicode_minus": False}):
        fig = Figure(figsize=(width, height), facecolor="white", layout="constrained")
        FigureCanvasAgg(fig)
        render_waveforms(fig, data, view, style)
        fig.savefig(path, format=fmt, dpi=dpi, facecolor="white", bbox_inches=fig.bbox_inches,
                    metadata=metadata)
    return fig
