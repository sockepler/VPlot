# VPlot

Analog circuit waveform viewer with IEEE-style publication-quality output.

Built for circuit designers who need to quickly inspect simulation results from Cadence Virtuoso, HSPICE, LTspice, or any tool that exports CSV/VCSV/PSF.

## Features

- **IEEE-style SI-prefix axes** — tick labels show plain numbers (0, 5, 10...); unit prefix (n, u, m...) goes into the axis label (e.g. `time [ns]`, `[mV]`). Auto-updates on zoom.
- **Multi-format input** — CSV, VCSV (Virtuoso), Spectre PSF ASCII, TSV, DAT
- **Headless commands** — `vplot render`, `inspect` and `schema` write and check figures without a display, for scripts and AI agents
- **CJK support** — Chinese / Japanese signal names render correctly in legends and labels
- **Split / Merge subplots** — right-click any signal to split it into its own subplot (Virtuoso-style), or merge it back
- **Delete signals** — right-click to remove individual signals from the view (Virtuoso-style)
- **Editable labels** — double-click legend labels to rename; edit axis labels from the toolbar
- **Zoom back / forward** — navigate through your zoom history with Back/Fwd buttons
- **Cursor measurements** — click two points to see Δx and Δy, plus reciprocal frequency for time-domain data
- **Publication export** — PNG, PDF, SVG and EPS with IEEE column widths, custom sizes and 300/600 dpi options
- **Style control** — closed frame by default, optional minor ticks, sans/serif fonts, legend location and frame, Okabe–Ito colors, font size, line width, bold, B&W line styles and grid (zoom preserved on appearance changes)
- **Logarithmic axes** — enable Log X or Log Y for positive data, including Bode plots on a frequency axis

## Install

### Linux

```bash
git clone https://github.com/sockepler/VPlot.git
cd VPlot
chmod +x install.sh
./install.sh
```

After install, launch with:

```bash
vp
```

> If `vp` is not found, add `~/.local/bin` to your PATH:
> ```bash
> echo 'export PATH="$HOME/.local/bin:$PATH"' >> ~/.bashrc
> source ~/.bashrc
> ```

**Prerequisite**: tkinter must be installed:
| Distro | Command |
|---|---|
| Ubuntu / Debian | `sudo apt install python3-tk` |
| Fedora / RHEL | `sudo dnf install python3-tkinter` |
| Arch | `sudo pacman -S tk` |

### Windows

Double-click `install.bat`, or run:

```cmd
pip install .
```

Launch with:

```cmd
vp
```

Or double-click `VPlot.bat` in the source folder. `vp` and `vplot` are console commands;
`vplotw` opens the viewer without a console window.

### From source (no install)

```bash
pip install numpy pandas matplotlib
python -m vplot
```

## Usage

### Open a file

```bash
vp                          # launch GUI, then File > Open
vplot examples/demo_waveform.vcsv
```

### Supported formats

| Format | Extension | Source |
|---|---|---|
| CSV | `.csv` | LTspice, HSPICE, generic |
| VCSV | `.vcsv` | Cadence Virtuoso ViVA export, or the annotated CSV described below |
| PSF ASCII | `.psf`, `.ac`, `.tran`, `.dc` | Spectre results written with `-format psfascii`, recognised by content |
| Text | `.txt .dat .tsv` | Tab/space/comma delimited |

The first column is X. Its header names the X axis: `time` and `freq` are in seconds and
hertz, `vin (V)` or `vin [V]` carries its unit, and any other name such as `code` is drawn
as it is. A file without a header row is read as `x, y1, y2, ...`, or with the names of its
last comment line (`# time vout`). Files delimited by `;` or tabs may use decimal commas.
An axis whose unit takes no SI prefix (none, dB, deg, LSB, %) keeps its plain tick values.

### Toolbar

| Button | Action |
|---|---|
| **Select** | Default mode — hover to see coordinates |
| **Pan** | Drag to pan the view |
| **Zoom** | Drag a rectangle to zoom in |
| **Cursor** | Click to place measurement markers (2 max) |
| **Home** | Reset to full auto-scale |
| **Back / Fwd** | Navigate zoom history |
| **PNG/PDF/SVG/EPS** | Export the current view with publication sizing options |

### Range toolbar

- **X label / Y label**: edit axis label text (press Enter to apply)
- **X range / Y range**: type values with SI suffixes (`5n`, `2.5u`, `100m`) and click Apply. Logarithmic limits must be positive.
- **Auto**: reset that axis to auto-scale
- **◄ ►**: switch between subplots (for Y range editing)

### Signal panel

- **Checkbox**: show/hide signals
- **Click label**: select signal for measurements
- **Double-click label**: rename the signal
- **Right-click**: split signal to own subplot, merge into another, or delete from view

### Style and logarithmic axes

Use **Box frame** for four inward-ticked spines with labels on the left and bottom.
Turn on **Minor ticks** for subdivisions on linear axes and ticks at 2–9 per decade
on log axes. Log labels show powers of ten in the base unit. Nonpositive samples
are omitted along a log axis. For signed dB or phase values, enable **Log X**
and keep Y linear.

Use **Font** for Sans or Serif with CJK fallback, **Legend** for automatic or
corner placement and **Legend frame** to control its border. **Palette** offers
the original colors and Okabe–Ito. Grid and whole-legend visibility are in **View**.

### Publication export and command line

Select **Current window**, **IEEE single column** (3.5 in), **IEEE double column**
(7.16 in), or **Custom**. Column presets set height based on subplot count and start at 8 pt text and
1 pt lines. Both sizes are editable for column and custom exports. Current
window uses the sizes shown in the viewer.
Export preserves signal choices, labels and visible ranges, and omits cursor
markers and crosshairs. PDF embeds selectable text. SVG can retain text for
editing or convert it to paths for consistent rendering across hosts.

Save a figure without opening a window:

```bash
vplot examples/demo_waveform.vcsv --export waveform.pdf --width-in 3.5 --font serif --minor
vplot ac.csv --export bode.png --logx --minor --width-in 7.16 --dpi 600
```

Use `--signals 'V(out+),V(diff)'` to select signals by their input names.
The CLI uses 8 pt text and 1 pt lines at either IEEE column width. Override
them with `--font-size` and `--line-width`. Adjust height with `--height-in`
and appearance with options such as
`--style open`, `--no-grid`, `--palette okabe-ito` and `--svg-text`.
Run `vplot --help` for all options. The `vp` and `python -m vplot` entry points
accept the same arguments.

### Commands for scripts and agents

These commands need no display and never import the GUI:

```bash
vplot inspect ac1.ac --json        # signals, units, ranges; DC operating-point values
vplot render ac1.ac -o bode.svg -s 'db20(out)=Gain' -s 'phase(out)=Phase' --preview --json
vplot render figures.json --json   # several figures from a JSON or YAML spec
vplot schema                       # every spec key, as JSON Schema
vplot mcp                          # the same two tools as an MCP stdio server
```

Name the axes with `--xname Time --yname Output` (drawn as `Time [ns]`, `Output [mV]`; with
several units `--yname dB=Gain --yname deg=Phase`). `--xlabel` and `--ylabel` take a complete
label such as `Output [V]` and draw the plain values under it. `inspect` also prints the
values of results without a sweep: operating points, device structs with units, and
stability margins with their notes.

`render` uses the preset `lab` unless told otherwise: one plot per SVG file, 6.4 x 4.0 in,
bold serif 12 pt (Times New Roman, Liberation Serif on Linux), 2.5 pt curves, a legend,
English labels and at most 1 MB per file. A figure that breaks one of these rules is not
written. `--preset ieee-single` or `ieee-double` gives the column styles without rules.
With `--json`, stdout holds one JSON object: the written files with their labels and
limits, or an error with a code and a hint. Exit codes: 0 success, 2 usage or spec,
3 input, 4 figure rule, 5 output, 6 viewer without a display. YAML specs need PyYAML
(`pip install "vplot[yaml]"`).

Agent entry points: `skills/vplot/SKILL.md` (Claude Code skill; copy or link the
`skills/vplot` directory into `~/.claude/skills/`) and `AGENTS.md`. Register the MCP
server with `claude mcp add vplot -- vplot mcp`.

From Python:

```python
from vplot.render import render_spec, inspect_path
render_spec({"input": "ac1.ac", "output": "gain.svg", "traces": ["db20(out)=Gain"]})
```

### Keyboard shortcuts

| Key | Action |
|---|---|
| `Ctrl+O` | Open file |
| `Home` | Auto-scale all axes |

## VCSV format

VPlot supports an extended CSV format with metadata headers:

```
;; Title: My Simulation
;; X axis: time
;; V(out+) = Output+ Voltage
;; V(out-) = Output- Voltage
;; I(bias) = Bias Current
time, V(out+), V(out-), I(bias)
0, 0.5, 0.3, -1e-3
1e-9, 0.6, 0.4, -1e-3
...
```

## Changes in 1.3.0

- New headless commands `vplot render`, `inspect`, `schema` and `mcp`, with `--json` output
  and one exit code per failure class. `vplot FILE --export OUT` is unchanged.
- Spectre PSF ASCII (`ac1.ac`, `tran.tran`, `dcop.dc`, ...) and Virtuoso ViVA VCSV are read.
  AC results open in the viewer as `dB20(name)` and `phase(name)`.
- The X axis of a CSV is labelled with the header of its first column. Before, every
  column that was not a frequency was labelled `time [s]`; `Frequency` was drawn as `freq`.
- An axis without an SI unit, or in dB, deg, LSB or %, keeps its plain tick values under an
  automatic label. Before, the ticks were divided by an SI scale that the label did not
  show (`Value`) or showed as `[mdB]`, `[kdeg]`.
- A CSV without a header row keeps its first row; text cells no longer stop a load.
- `vplot` is a console command on Windows; `vplotw` is the windowless launcher.
- Python: `PlotStyle`, `PlotView`, `export_waveforms`, `render_waveforms` and
  `apply_plot_style` keep their signatures. A label passed in `PlotView.xlabel` or
  `ylabels` keeps the SI-scaled ticks as before; `PlotView.plain_ticks` switches them off.

## License

MIT
