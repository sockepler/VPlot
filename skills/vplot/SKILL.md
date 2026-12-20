---
name: vplot
description: Render waveform figures as SVG from CSV, VCSV or Spectre PSF ASCII with the vplot command, and read signal names, ranges or DC operating-point values from those files. Use when a report or paper needs a waveform, Bode or sweep figure, or when a simulation result must be inspected without a display.
---

# VPlot figures from the command line

`vplot` draws figures without a display. Its default preset `lab` holds the figure rules:
one plot per SVG file, thick curves with a legend, bold serif text (Times New Roman,
Liberation Serif on Linux), English labels, at most 1 MB per file. A figure that breaks a
rule is not written; the error says which rule and how to fix it.

## Steps

1. **Inspect** the input: `vplot inspect FILE --json` (a directory lists its result files).
   Copy signal names from `signals[].name`. A signal with `"kind": "complex"` (AC data)
   needs a transform; `use` lists the two usual ones. Done when every curve you plan to
   draw maps to a listed signal.

2. **Render**. One figure from one file takes flags; several figures, curves from two
   files in one plot, or numbers you computed yourself take a spec.

   ```bash
   vplot render ac1.ac -o figs/bode.svg -s 'db20(out)=Gain' -s 'phase(out)=Phase' --preview --json
   vplot render figures.json --json          # or: vplot render - --json < spec.json
   ```

   Give every curve an English legend label (`NAME=Label`, or `label` in a spec) and every
   axis a quantity (`--xname`, `--yname`); the unit and SI prefix are added for you and
   the tick values are scaled to match ("Gain [dB]", "Time [ns]"). Always pass
   `--preview` (`"preview": true`).

3. **Check** the JSON on stdout: `ok` is true, `outputs[].path` are the files you expect,
   `xlabel`, `panels[].ylabel`, `xlim` and `ylim` read as intended, and `warnings` is
   empty or explained in your report. Then open each `preview` PNG with the Read tool; an
   SVG cannot be looked at this way. Done when you have looked at every figure once.

When `ok` is false, apply `error.hint` and run the command again.

## Reference

- `vplot schema` prints every spec key with the presets and transforms;
  `vplot render --help` lists the flags and exit codes.
- Signals with different units go to separate files `OUT_p1.svg`, `OUT_p2.svg`, listed in
  `outputs`. With several units, key the Y settings by unit:
  `"yname": {"dB": "Gain", "deg": "Phase"}` (flags: `--yname dB=Gain --yname deg=Phase`);
  the same holds for `ylabel` and `ylim`.
- `xlabel` and `ylabel` are complete labels: the ticks then show the data values without
  an SI prefix, so write the unit of the data ("Output [V]"). Use them only when
  `xname`/`yname` cannot say what you need.
- In a CSV the first column is X and its header names the axis: `time`, `freq`,
  `vin (V)`, `code`. Write the unit into the header, or pass `--xname` and `--xunit`.
- Compare two runs in one plot with a trace that names its own file:
  `{"signal": "db20(out)", "label": "Post-layout", "input": "pex/ac1.ac"}`.
- Data that is not in a file goes inline:
  `"data": {"x": [...], "xname": "Code", "signals": {"inl": {"y": [...], "unit": "LSB", "label": "INL"}}}`.
- A result without a sweep (`dcop.dc`, a stability margin, device operating points) has
  no curves; `vplot inspect` returns its values under `scalars`, with `units` per field
  for a struct and `properties` for the notes of the simulator.
- Relative paths in a spec start at the spec file's directory; a spec on stdin starts at
  the working directory or at `--base-dir`.
- Binary PSF cannot be read. Rerun Spectre with `-format psfascii`, or export CSV.
- In Python, `vplot.render.render_spec(spec)` and `inspect_path(path)` return the same
  data as `--json`. Scripts built on `vplot.plotting` keep working unchanged.
