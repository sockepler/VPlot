# VPlot: notes for coding agents

VPlot is a tkinter waveform viewer plus a headless figure renderer for analog-circuit
simulation results (CSV, VCSV, Spectre PSF ASCII).

## Making figures with VPlot

Follow `skills/vplot/SKILL.md`: inspect, render, look at the preview.
`vplot render --help` and `vplot schema` are the reference.

## Changing VPlot

- **Layout.** `vplot/parsers.py` reads files into `WaveformData`. `vplot/plotting.py` does
  all drawing, for the viewer and for export. `vplot/render.py` turns a figure spec into
  files, applies the figure rules and holds `inspect_path`. `vplot/cli.py` holds the
  commands and the older `vplot FILE --export OUT` form. `vplot/mcp_server.py` serves the
  same two functions over MCP. `vplot/viewer.py` and `vplot/export_dialog.py` are the GUI.
- **Headless boundary.** Only `viewer.py` and `export_dialog.py` import tkinter. Every
  other module imports and runs with no display;
  `tests/test_agent_cli.py::test_commands_run_without_tk_or_display` guards this.
- **Drawing is a contract.** Existing scripts call `PlotStyle`, `PlotView` (with positional
  arguments), `export_waveforms`, `render_waveforms`, `apply_plot_style`, `_font`,
  `_best_si`, `_style_axis_ticks` and `signal_color` directly, sometimes with a plain
  object in place of `WaveformData`. Keep their signatures, add dataclass fields at the
  end with a default, and keep figures from existing calls pixel-identical unless the
  owner asks for a visual change.
- **Tick scale.** On a linear axis the tick values are divided by the SI scale of the
  visible range (`_best_si`). A label passed in `PlotView.xlabel` or `ylabels` keeps that
  scale, because callers write the prefix into the label themselves. Only an automatic
  label on a unit without SI prefix, or an axis listed in `PlotView.plain_ticks`, draws
  the plain values. `takes_si_prefix` in `plotting.py` holds the unit rule.
- **One table for figure options.** A new option goes into `SPEC_SCHEMA` in `render.py`.
  The validator, `vplot schema` and the MCP tool all read that table; a flag in `cli.py`
  is optional.
- **Errors.** A failure a user can fix is a `VPlotError` subclass with a `hint`; each
  subclass has one exit code, listed in `EXIT_CODES`.
- **Tests.** `python -m pytest tests` runs offline with no display. The viewer tests need
  one: `xvfb-run -a python -m pytest tests`. Use Xvfb, not a person's `DISPLAY`.
- **Artefacts.** `*.svg` and `*.png` are git-ignored; tests write to temporary directories.
