"""
Waveform file parsers for CSV, VCSV, and PSF ASCII formats.
Returns unified WaveformData for plotting.
"""

from array import array
import csv
import io
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

import numpy as np
import pandas as pd


@dataclass
class WaveformData:
    x_data: np.ndarray
    x_label: str = "time"
    x_unit: str = "s"
    signals: dict = field(default_factory=dict)
    signal_units: dict = field(default_factory=dict)
    # display name for legend (falls back to signal key if absent)
    signal_labels: dict = field(default_factory=dict)
    metadata: dict = field(default_factory=dict)
    # X vector of a signal whose samples do not share x_data (same length as the signal)
    signal_x: dict = field(default_factory=dict)


def get_label(data: "WaveformData", name: str) -> str:
    return data.signal_labels.get(name, name)


def infer_unit(name: str) -> str:
    n = name.strip().lower()
    if re.match(r"v\s*\(", n) or n.startswith("voltage") or n == "v":
        return "V"
    if re.match(r"i\s*\(", n) or n.startswith("current") or n == "i":
        return "A"
    if re.match(r"p\s*\(", n) or n.startswith("power"):
        return "W"
    if "freq" in n:
        return "Hz"
    if "phase" in n:
        return "deg"
    if "db" in n:
        return "dB"
    return ""


def _detect_delimiter(lines: list[str]) -> str:
    data_lines = [l for l in lines if l.strip() and not l.strip().startswith(("#", "*", ";", "!"))]
    if not data_lines:
        return ","
    try:
        dialect = csv.Sniffer().sniff("".join(data_lines[:5]), delimiters=",\t; ")
        return dialect.delimiter
    except csv.Error:
        for delim in ["\t", ",", " ", ";"]:
            if delim in data_lines[0]:
                return delim
        return ","


def _skip_comment_lines(lines: list[str]) -> int:
    count = 0
    for line in lines:
        s = line.strip()
        if not s or s.startswith(("#", "*", "!", ";")):
            count += 1
        else:
            break
    return count


_DECIMAL_COMMA = re.compile(r"[-+]?\d*,\d+(?:[eE][-+]?\d+)?")


def _decimal_comma(data_lines, delim) -> bool:
    """True when the numbers of a file delimited by ';' or tabs use a decimal comma."""
    if delim not in (";", "\t"):
        return False
    cells = [cell for line in data_lines for cell in _split_cells(line.strip(), delim) if cell]
    return any(_DECIMAL_COMMA.fullmatch(cell) for cell in cells) \
        and not any(_is_number(cell) and "." in cell for cell in cells)


def _numeric_columns(df):
    """Turn text cells into NaN and drop the columns that hold no number at all."""
    for col in df.columns:
        if not pd.api.types.is_numeric_dtype(df[col]):
            df[col] = pd.to_numeric(df[col], errors="coerce")
    return df.dropna(how="all", axis=1)


_HEADER_UNIT = (re.compile(r"(.+?)\s*\[\s*([^\[\]]*?)\s*\]"),     # "vin [V]"
                re.compile(r"(.+?)\s+\(\s*([^()]*?)\s*\)"))       # "vin (V)", not "V(in)"


def x_axis_from_header(column: str) -> tuple[str, str]:
    """Return (label, unit) of the X axis for the header of the X column.

    "vin (V)" and "vin [V]" name their unit.  Without one, "time" or "t" is in seconds and
    a name with "freq" in hertz; any other name gets the unit infer_unit() finds, or none.
    """
    text = str(column).strip()
    if not text or text.startswith("Unnamed:"):     # an empty header cell, as pandas names it
        return "x", ""
    for pattern in _HEADER_UNIT:
        match = pattern.fullmatch(text)
        if match:
            return match.group(1).strip(), match.group(2)
    lowered = text.lower()
    if lowered in ("time", "t"):
        return text, "s"
    if "freq" in lowered or lowered == "f":
        return text, "Hz"
    return text, infer_unit(text)


def _is_number(text: str) -> bool:
    try:
        float(text)
    except ValueError:
        return False
    return True


def _split_cells(line: str, delim: str) -> list[str]:
    cells = line.split() if delim == " " else line.split(delim)
    return [cell.strip().strip('"') for cell in cells]


def _headerless_names(head_lines, skip, delim):
    """Column names for a file whose first row is data, or None when it has a header row.

    The names come from the last comment line when it has one name per column, as written
    by numpy.savetxt(header=...); otherwise they are x, y1, y2, ...
    """
    if skip >= len(head_lines):
        return None
    first = _split_cells(head_lines[skip].strip(), delim)
    if not first or not all(_is_number(cell) for cell in first):
        return None
    for line in reversed(head_lines[:skip]):
        text = line.strip().lstrip("#*!;").strip()
        if not text:
            continue
        for names in (_split_cells(text, delim), text.split(), _split_cells(text, ",")):
            if len(names) == len(first) and len(set(names)) == len(names) \
                    and not all(_is_number(name) for name in names):
                return names
        break
    return ["x", *(f"y{index}" for index in range(1, len(first)))]


def parse_csv(filepath: str) -> WaveformData:
    path = Path(filepath)
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        head_lines = []
        for _ in range(50):
            line = f.readline()
            if not line:
                break
            head_lines.append(line)

    skip = _skip_comment_lines(head_lines)
    delim = _detect_delimiter(head_lines[skip:])

    comment_char = None
    for prefix in ("#", "*", "!", ";"):
        if any(l.strip().startswith(prefix) for l in head_lines[:skip]):
            comment_char = prefix
            break

    names = _headerless_names(head_lines, skip, delim)
    try:
        df = pd.read_csv(
            path,
            sep=delim,
            decimal="," if _decimal_comma(head_lines[skip + 1:], delim) else ".",
            skiprows=skip,
            header="infer" if names is None else None,
            names=names,
            comment=comment_char,
            engine="python" if delim == " " else "c",
            skipinitialspace=True,
            encoding_errors="replace",
        )
    except pd.errors.EmptyDataError:
        raise ValueError(f"'{path.name}' is empty: no header row and no data.") from None
    except (pd.errors.ParserError, UnicodeDecodeError) as exc:
        raise ValueError(f"Cannot read '{path.name}' as delimited text: {exc}") from exc
    df.columns = [str(c).strip() for c in df.columns]
    df = _numeric_columns(df)
    if not len(df.columns) or not len(df):
        raise ValueError(
            f"'{path.name}' has no numeric data rows. Expected a header row "
            "followed by rows of numbers, with X in the first column."
        )
    df = df.dropna(subset=[df.columns[0]])

    x_col = df.columns[0]
    x_data = df[x_col].to_numpy(dtype=float)

    x_label, x_unit = x_axis_from_header(x_col)

    signals = {}
    signal_units = {}
    for col in df.columns[1:]:
        vals = df[col].to_numpy(dtype=float)
        if not np.all(np.isnan(vals)):
            signals[col] = vals
            signal_units[col] = infer_unit(col)

    return WaveformData(
        x_data=x_data,
        x_label=x_label,
        x_unit=x_unit,
        signals=signals,
        signal_units=signal_units,
        metadata={"source": str(path), "format": "CSV", "points": str(len(x_data)),
                  "x_column": x_col, "header": "file" if names is None else "generated"},
    )


def _parse_quoted_list(text: str) -> list[str]:
    """Extract items from space/comma separated string, respecting quoted strings."""
    items = re.findall(r'"([^"]*)"', text)
    if items:
        return items
    return [s.strip() for s in re.split(r"[,;]+", text) if s.strip()]


def _parse_virtuoso_vcsv(path: Path) -> WaveformData:
    """Read the VCSV that Virtuoso ViVA writes: six ';' header rows, then X,Y column pairs."""
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        header = [f.readline().strip().lstrip(";") for _ in range(6)]
    names = [name.strip() for name in header[1].split(",;")]
    kinds, quantities, units = ([[cell.strip() for cell in wave.split(",")]
                                 for wave in row.split(",;")] for row in header[3:6])
    if any("complex" in cell.lower() for wave in kinds for cell in wave):
        raise ValueError(
            f"'{path.name}' holds complex waveforms. Export magnitude (dB20) and phase "
            "from Virtuoso as separate real waveforms."
        )
    try:
        df = pd.read_csv(path, header=None, skiprows=6, skipinitialspace=True,
                         encoding_errors="replace")
    except pd.errors.EmptyDataError:
        raise ValueError(f"'{path.name}' has a VCSV header but no data rows.") from None
    if len(df.columns) != 2 * len(names):
        raise ValueError(
            f"'{path.name}' names {len(names)} waveforms but has {len(df.columns)} data "
            "columns; expected one X,Y pair per waveform."
        )

    def cell(table, wave, column):
        try:
            text = table[wave][column]
        except IndexError:
            return ""
        return "" if text in ("xunit", "yunit") else text

    signals, signal_units, signal_x = {}, {}, {}
    for index, name in enumerate(names):
        pair = df.iloc[:, 2 * index:2 * index + 2].apply(pd.to_numeric, errors="coerce").dropna()
        key, copy = name, 2
        while key in signals:
            key, copy = f"{name} ({copy})", copy + 1
        signal_x[key] = pair.iloc[:, 0].to_numpy(dtype=float)
        signals[key] = pair.iloc[:, 1].to_numpy(dtype=float)
        signal_units[key] = cell(units, index, 1)
    x_data = next(iter(signal_x.values()))
    if all(np.array_equal(x_data, x) for x in signal_x.values()):
        signal_x = {}
    return WaveformData(
        x_data=x_data, x_label=cell(quantities, 0, 0) or "x", x_unit=cell(units, 0, 0),
        signals=signals, signal_units=signal_units, signal_x=signal_x,
        metadata={"source": str(path), "format": "VCSV (Virtuoso)",
                  "points": str(len(x_data))},
    )


def parse_vcsv(filepath: str) -> WaveformData:
    path = Path(filepath)
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        all_lines = f.readlines()
    if all_lines and re.match(r";\s*Version\s*,", all_lines[0]):
        return _parse_virtuoso_vcsv(path)

    meta_lines = []
    data_start = 0
    for i, line in enumerate(all_lines):
        stripped = line.strip()
        if stripped.startswith(";;") or stripped.startswith(";"):
            meta_lines.append(stripped.lstrip(";").strip())
            data_start = i + 1
        else:
            break

    metadata = {"source": str(path), "format": "VCSV"}
    x_axis = []
    signals_order: list[str] = []
    labels_list: list[str] = []
    per_signal_labels: dict[str, str] = {}

    for ml in meta_lines:
        if not ml:
            continue
        kl = ml.lower()

        if ":" in ml:
            key, _, val = ml.partition(":")
            key_s = key.strip()
            val_s = val.strip()
            metadata[key_s] = val_s
            kl_key = key_s.lower()

            if kl_key in ("x axis", "xaxis", "sweep", "x_axis"):
                x_axis = val_s.split() or ["time"]

            elif kl_key in ("legend", "legends", "label", "labels",
                            "display", "display names", "signal labels"):
                labels_list = _parse_quoted_list(val_s)

            elif kl_key in ("signals", "signal names", "variables"):
                signals_order = _parse_quoted_list(val_s)

        elif "=" in ml:
            sig, _, lbl = ml.partition("=")
            sig_s = sig.strip().strip('"')
            lbl_s = lbl.strip().strip('"')
            if sig_s:
                per_signal_labels[sig_s] = lbl_s

    data_text = "".join(all_lines[data_start:])
    df = pd.read_csv(io.StringIO(data_text), sep=",", skipinitialspace=True)
    df.columns = [str(c).strip().strip('"') for c in df.columns]
    df = _numeric_columns(df)
    if not len(df.columns):
        raise ValueError(f"'{path.name}' has no numeric data rows after its ';' header.")

    x_col = df.columns[0]
    x_data = df[x_col].to_numpy(dtype=float)
    x_label, x_unit = x_axis_from_header(x_col)
    if len(x_axis) > 1:                 # ";; X Axis: vin V"
        x_label, x_unit = x_axis[0].lower(), x_axis[1]
    elif "freq" in x_col.lower():
        x_label, x_unit = "freq", "Hz"
    elif x_axis:
        x_label = x_axis[0].lower()
        x_unit = x_axis_from_header(x_axis[0])[1] or x_unit

    signals = {}
    signal_units = {}
    signal_labels = {}

    data_signal_cols = list(df.columns[1:])

    for i, col in enumerate(data_signal_cols):
        vals = df[col].to_numpy(dtype=float)
        if not np.all(np.isnan(vals)):
            signals[col] = vals
            signal_units[col] = infer_unit(col)
            if col in per_signal_labels:
                signal_labels[col] = per_signal_labels[col]
            elif i < len(labels_list):
                signal_labels[col] = labels_list[i]

    metadata["points"] = str(len(x_data))

    return WaveformData(
        x_data=x_data,
        x_label=x_label,
        x_unit=x_unit,
        signals=signals,
        signal_units=signal_units,
        signal_labels=signal_labels,
        metadata=metadata,
    )


def is_binary_psf(filepath: str) -> bool:
    with open(filepath, "rb") as f:
        chunk = f.read(256)
    text_chars = set(range(32, 127)) | {9, 10, 13}
    non_text = sum(1 for b in chunk if b not in text_chars)
    return non_text > len(chunk) * 0.1


# ── Spectre PSF ASCII ("spectre -format psfascii") ────────────────
_PSF_KEYWORDS = frozenset(("HEADER", "TYPE", "SWEEP", "TRACE", "VALUE", "END"))
_PSF_TOKEN = re.compile(r'"((?:[^"\\]|\\.)*)"|(PROP\(|STRUCT\(|\(|\))|([^\s()"]+)')
_PSF_VALUE = re.compile(r'"((?:[^"\\]|\\.)*)"\s*(?:"((?:[^"\\]|\\.)*)"\s*)?(.*)$')
_PSF_TYPE_UNITS = {"V": "V", "I": "A"}
_BINARY_HINT = (
    "Binary PSF is not supported. Rerun Spectre with '-format psfascii', "
    "or export CSV/VCSV from Virtuoso."
)
COMPLEX_MODES = ("db-phase", "raw")


@dataclass
class PsfData:
    """One Spectre PSF ASCII result: a swept family of traces or a set of scalars."""
    header: dict = field(default_factory=dict)
    sweep: Optional[str] = None           # sweep variable; None for results without a sweep
    sweep_unit: str = ""
    x: np.ndarray = field(default_factory=lambda: np.empty(0))
    signals: dict = field(default_factory=dict)   # name -> float or complex array
    units: dict = field(default_factory=dict)
    # name -> {"type", "value", "unit"}; "units" by field for a struct value, and
    # "properties" for the notes Spectre attaches to a value (for example why a stability
    # margin does not exist)
    scalars: dict = field(default_factory=dict)
    truncated: bool = False               # the last sweep point was incomplete and dropped


def db20(values) -> np.ndarray:
    """Magnitude in dB; zero magnitude becomes NaN so that it is skipped when drawn."""
    with np.errstate(divide="ignore"):
        level = 20 * np.log10(np.abs(values))
    return np.where(np.isfinite(level), level, np.nan)


def phase_deg(values) -> np.ndarray:
    """Unwrapped phase in degrees."""
    return np.degrees(np.unwrap(np.angle(values)))


def _psf_sections(lines):
    sections, current = {}, None
    for line in lines:
        text = line.strip()
        if text in _PSF_KEYWORDS:
            current = None if text == "END" else sections.setdefault(text, [])
        elif current is not None and text:
            current.append(text)
    return sections


def _psf_tokens(lines):
    tokens = []
    for line in lines:
        for string, punct, word in _PSF_TOKEN.findall(line):
            tokens.append((punct, None) if punct else ("word", word) if word else ("str", string))
    return tokens


def _psf_scalar(text):
    try:
        return float(text)
    except (TypeError, ValueError):
        return text


def _psf_props(tokens, i):
    """Read an optional PROP( ... ) block at tokens[i]. Return (properties, next index)."""
    props = {}
    if i < len(tokens) and tokens[i][0] == "PROP(":
        i += 1
        while i < len(tokens) and tokens[i][0] != ")":
            has_value = i + 1 < len(tokens) and tokens[i + 1][0] != ")"
            props[tokens[i][1]] = tokens[i + 1][1] if has_value else ""
            i += 2 if has_value else 1
        i += 1
    return props, i


def _psf_typedef(tokens, i):
    """Read one type at tokens[i]. Return (name, info, next index).

    info["width"] is the number of values one entry of the type holds: 2 for COMPLEX, and
    for a STRUCT the sum over its fields, whose names and units are in "fields" and
    "field_units" (nested structs are flattened to "outer.inner").
    """
    name = tokens[i][1]
    i += 1
    info = {"complex": False, "units": "", "fields": None, "field_units": None, "width": 1}
    if i < len(tokens) and tokens[i][0] == "STRUCT(":
        i += 1
        info["fields"], info["field_units"], width = [], [], 0
        while i < len(tokens) and tokens[i][0] != ")":
            if tokens[i][0] != "str":
                i += 1
                continue
            field_name, field_info, i = _psf_typedef(tokens, i)
            if field_info["fields"] is not None:
                info["fields"] += [f"{field_name}.{inner}" for inner in field_info["fields"]]
                info["field_units"] += field_info["field_units"]
            elif field_info["complex"]:
                info["fields"] += [f"{field_name}.re", f"{field_name}.im"]
                info["field_units"] += [field_info["units"]] * 2
            else:
                info["fields"].append(field_name)
                info["field_units"].append(field_info["units"])
            width += field_info["width"]
        info["width"] = width
        i += 1
    else:
        while i < len(tokens) and tokens[i][0] in ("word", "("):
            if tokens[i][0] == "(":            # ARRAY ( * )
                while i < len(tokens) and tokens[i][0] != ")":
                    i += 1
            elif tokens[i][1].upper() == "COMPLEX":
                info["complex"], info["width"] = True, 2
            i += 1
    props, i = _psf_props(tokens, i)
    info["units"] = str(props.get("units", "") or "")
    return name, info, i


def _psf_types(tokens):
    types, i = {}, 0
    while i < len(tokens):
        if tokens[i][0] != "str":
            i += 1
            continue
        name, info, i = _psf_typedef(tokens, i)
        types[name] = info
    return types


def _psf_traces(tokens):
    """Return ([(name, type name, units or None)], {group name: [member names]})."""
    traces, groups, pending, i = [], {}, None, 0
    while i < len(tokens):
        if tokens[i][0] != "str":
            i += 1
            continue
        name = tokens[i][1]
        i += 1
        if i + 1 < len(tokens) and tokens[i] == ("word", "GROUP"):
            groups[name] = []
            pending = [name, int(float(tokens[i + 1][1]))]
            i += 2
            continue
        type_name = ""
        if i < len(tokens) and tokens[i][0] == "str":
            type_name = tokens[i][1]
            i += 1
        props, i = _psf_props(tokens, i)
        traces.append((name, type_name, props.get("units")))
        if pending:
            groups[pending[0]].append(name)
            pending[1] -= 1
            if pending[1] <= 0:
                pending = None
    return traces, groups


def _psf_value_entries(lines):
    """Yield [name, type name or None, values, properties] for every VALUE entry.

    values is an array of floats.  An entry that holds text (a STRING type, or a struct
    with a text field) has a list of floats and strings instead.
    """
    current, in_props = None, False
    for text in lines:
        if in_props:
            if text.startswith(")"):
                in_props = False
            else:
                pair = _PSF_TOKEN.findall(text)      # "key" "text"  or  "key" number
                if len(pair) >= 2 and not (pair[0][1] or pair[0][2] or pair[1][1]):
                    current[3][pair[0][0]] = _psf_scalar(pair[1][2]) if pair[1][2] \
                        else pair[1][0]
            continue
        rest = text
        if text.startswith('"'):
            if current is not None:
                yield current
            name, type_name, rest = _PSF_VALUE.match(text).groups()
            current = [name, type_name, array("d"), {}]
        if current is None:
            continue
        rest, has_props, tail = rest.partition("PROP(")
        in_props = bool(has_props) and ")" not in tail
        if '"' in rest:
            current[2] = list(current[2])
            for string, punct, word in _PSF_TOKEN.findall(rest):
                if not punct:
                    current[2].append(_psf_scalar(word) if word else string)
            continue
        values = current[2]
        for token in rest.replace("(", " ").replace(")", " ").split():
            try:
                values.append(float(token))
            except ValueError:
                values.append(float("nan"))
    if current is not None:
        yield current


def _psf_numbers(values):
    """Return values as an array of floats; text becomes NaN."""
    if isinstance(values, array):
        return values
    return array("d", (value if isinstance(value, float) else float("nan") for value in values))


def _psf_lines(path: Path):
    if is_binary_psf(path):
        raise ValueError(f"'{path.name}' is a binary PSF file.\n{_BINARY_HINT}")
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        return f.read().splitlines()


def _spectre_layout(lines) -> bool:
    """Spectre writes '"name" value' entries; the plain layout has bare numbers."""
    in_value = False
    for line in lines:
        text = line.strip()
        if text == "VALUE":
            in_value = True
        elif in_value and text:
            return text.startswith('"')
    return False


def read_psf_ascii(filepath) -> PsfData:
    """Read a PSF ASCII result, keeping complex traces complex."""
    path = Path(filepath)
    lines = _psf_lines(path)
    if _spectre_layout(lines):
        return _read_spectre_psf(path, lines)
    wave = _parse_psf_plain(path, lines)
    return PsfData(sweep=wave.x_label, sweep_unit=wave.x_unit, x=wave.x_data,
                   signals=wave.signals, units=wave.signal_units)


def _read_spectre_psf(path: Path, lines) -> PsfData:
    sections = _psf_sections(lines)
    if "VALUE" not in sections:
        raise ValueError(f"No VALUE section found in PSF file '{path.name}'.")

    result = PsfData()
    for line in sections.get("HEADER", ()):
        tokens = _psf_tokens([line])
        if len(tokens) >= 2 and tokens[0][0] == "str":
            result.header[tokens[0][1]] = _psf_scalar(tokens[1][1])
    types = _psf_types(_psf_tokens(sections.get("TYPE", ())))

    def unit_of(type_name, own=None):
        if own:
            return str(own)
        return types.get(type_name, {}).get("units") or _PSF_TYPE_UNITS.get(type_name, "")

    sweep_tokens = _psf_tokens(sections.get("SWEEP", ()))
    if not sweep_tokens:
        for name, type_name, numbers, props in _psf_value_entries(sections["VALUE"]):
            info = types.get(type_name, {})
            fields = info.get("fields")
            entry = {"type": type_name, "unit": unit_of(type_name, props.pop("units", None))}
            if fields and len(numbers) == len(fields):
                entry["value"] = dict(zip(fields, numbers))
                entry["units"] = dict(zip(fields, info["field_units"]))
            elif info.get("complex") and len(numbers) == 2:
                entry["value"] = complex(*numbers)
            elif len(numbers) == 1:
                entry["value"] = numbers[0]
            elif len(numbers):
                entry["value"] = list(numbers)
            else:                       # '"name" "text"' holds a string value
                entry.update(type=None, value=type_name, unit="")
            if props:
                entry["properties"] = props
            result.scalars[name] = entry
        return result

    result.sweep = sweep_tokens[0][1]
    sweep_type = sweep_tokens[1][1] if len(sweep_tokens) > 1 and sweep_tokens[1][0] == "str" else ""
    sweep_props, _ = _psf_props(sweep_tokens, 2 if sweep_type else 1)
    result.sweep_unit = unit_of(sweep_type, sweep_props.get("units"))
    traces, groups = _psf_traces(_psf_tokens(sections.get("TRACE", ())))
    if not traces:
        raise ValueError(f"No TRACE signals found in PSF file '{path.name}'.")

    columns = {}
    for name, _, numbers, _ in _psf_value_entries(sections["VALUE"]):
        numbers = _psf_numbers(numbers)
        column = columns.get(name)
        if column is None:
            columns[name] = numbers
        else:
            column.extend(numbers)

    widths = {name: types.get(type_name, {}).get("width", 1) for name, type_name, _ in traces}
    for group, members in list(groups.items()):
        if not len(columns.get(group, ())) and any(member in columns for member in members):
            del groups[group]           # the members were written under their own names
    member_of = {member: group for group, members in groups.items() for member in members}
    x = np.frombuffer(columns.get(result.sweep, array("d")), dtype=float)
    tables = {}
    for name in dict.fromkeys(member_of.get(name, name) for name, _, _ in traces):
        width = sum(widths[m] for m in groups[name]) if name in groups else widths[name]
        flat = np.frombuffer(columns.get(name, array("d")), dtype=float)
        if name not in groups and len(x) and len(flat) == 2 * len(x) and width == 1:
            width = widths[name] = 2      # complex values under a type without a COMPLEX flag
        tables[name] = flat[:len(flat) // width * width].reshape(-1, width)
    points = min([len(x), *(len(table) for table in tables.values())])
    result.truncated = points < len(x)
    result.x = x[:points].copy()
    offsets = {}
    for name, type_name, own_unit in traces:
        table = tables[member_of.get(name, name)][:points]
        start = offsets.get(member_of.get(name), 0)
        if name in member_of:
            offsets[member_of[name]] = start + widths[name]
        block = table[:, start:start + widths[name]]
        unit = unit_of(type_name, own_unit)
        info = types.get(type_name, {})
        if info.get("fields"):
            for index, field_name in enumerate(info["fields"]):
                result.signals[f"{name}:{field_name}"] = block[:, index].copy()
                result.units[f"{name}:{field_name}"] = info["field_units"][index]
        elif widths[name] == 2:
            result.signals[name] = block[:, 0] + 1j * block[:, 1]
            result.units[name] = unit
        else:
            result.signals[name] = block[:, 0].copy()
            result.units[name] = unit
    return result


def psf_waveforms(psf: PsfData, source="", complex_mode: str = "db-phase") -> WaveformData:
    """Convert a swept PSF result into WaveformData.

    complex_mode "db-phase" (what the viewer draws) replaces every complex trace by
    "dB20(name)" and "phase(name)"; "raw" keeps the complex arrays.
    """
    if complex_mode not in COMPLEX_MODES:
        raise ValueError(f"complex_mode must be one of {COMPLEX_MODES}")
    name = Path(source).name if source else "PSF result"
    if psf.sweep is None:
        raise ValueError(
            f"'{name}' has no sweep: it holds {len(psf.scalars)} scalar values "
            "(for example a DC operating point), not waveforms.\n"
            "List them with: vplot inspect <file>"
        )
    signals, units = {}, {}
    for key, values in psf.signals.items():
        if np.iscomplexobj(values) and complex_mode == "db-phase":
            signals[f"dB20({key})"], units[f"dB20({key})"] = db20(values), "dB"
            signals[f"phase({key})"], units[f"phase({key})"] = phase_deg(values), "deg"
        else:
            signals[key], units[key] = values, psf.units.get(key, "")
    label = psf.sweep.lower()
    unit = psf.sweep_unit or ("s" if "time" in label else "Hz" if "freq" in label else "")
    metadata = {"source": str(source), "format": "PSF ASCII", "points": str(len(psf.x))}
    metadata.update({key: str(value) for key, value in psf.header.items()})
    if psf.truncated:
        metadata["truncated"] = "true"
    return WaveformData(x_data=psf.x, x_label=psf.sweep, x_unit=unit, signals=signals,
                        signal_units=units, metadata=metadata)


def parse_psf_ascii(filepath: str, complex_mode: str = "db-phase") -> WaveformData:
    path = Path(filepath)
    lines = _psf_lines(path)
    if _spectre_layout(lines):
        return psf_waveforms(_read_spectre_psf(path, lines), path, complex_mode)
    return _parse_psf_plain(path, lines)


def _parse_psf_plain(path, lines) -> WaveformData:
    """The simplified layout VPlot has always read: bare numbers, one per line."""
    state = "IDLE"
    header_info = {}
    type_defs = {}
    sweep_var = None
    sweep_type = None
    trace_names = []
    trace_types = []
    values_raw = []

    i = 0
    while i < len(lines):
        line = lines[i].strip()

        if not line or line.startswith("*"):
            i += 1
            continue

        if line.upper() == "HEADER":
            state = "HEADER"
            i += 1
            continue
        elif line.upper() == "TYPE":
            state = "TYPE"
            i += 1
            continue
        elif line.upper() == "SWEEP":
            state = "SWEEP"
            i += 1
            continue
        elif line.upper() == "TRACE":
            state = "TRACE"
            i += 1
            continue
        elif line.upper() == "VALUE":
            state = "VALUE"
            i += 1
            continue
        elif line.upper() == "END":
            state = "IDLE"
            i += 1
            continue

        if state == "HEADER":
            if '"' in line:
                parts = re.findall(r'"([^"]*)"', line)
                if len(parts) >= 2:
                    header_info[parts[0]] = parts[1]
                elif parts:
                    tokens = line.split()
                    if tokens:
                        header_info[tokens[0].strip('"')] = " ".join(parts)

        elif state == "TYPE":
            tokens = line.split()
            if len(tokens) >= 2:
                type_defs[tokens[0].strip('"')] = tokens[1].strip('"')

        elif state == "SWEEP":
            tokens = line.split()
            if tokens and not sweep_var:
                sweep_var = tokens[0].strip('"')
                if len(tokens) >= 2:
                    sweep_type = tokens[1].strip('"')

        elif state == "TRACE":
            tokens = line.split()
            if len(tokens) >= 2:
                trace_names.append(tokens[0].strip('"'))
                trace_types.append(tokens[1].strip('"'))

        elif state == "VALUE":
            values_raw.append(line)

        i += 1

    if not trace_names:
        raise ValueError(f"No TRACE signals found in PSF file '{path.name}'.")

    x_values = []
    sig_values = {name: [] for name in trace_names}

    vi = 0
    while vi < len(values_raw):
        line = values_raw[vi].strip()
        if not line:
            vi += 1
            continue

        try:
            x_val = float(line)
        except ValueError:
            vi += 1
            continue

        x_values.append(x_val)
        vi += 1

        for tname in trace_names:
            if vi < len(values_raw):
                try:
                    sig_values[tname].append(float(values_raw[vi].strip()))
                except ValueError:
                    sig_values[tname].append(np.nan)
                vi += 1

    x_data = np.array(x_values, dtype=float)
    x_label = sweep_var if sweep_var else "time"
    x_unit = "s" if "time" in x_label.lower() else ("Hz" if "freq" in x_label.lower() else "")

    signals = {}
    signal_units = {}
    for name in trace_names:
        arr = np.array(sig_values[name], dtype=float)
        if len(arr) == len(x_data):
            signals[name] = arr
            signal_units[name] = infer_unit(name)

    metadata = {
        "source": str(path),
        "format": "PSF ASCII",
        "points": str(len(x_data)),
        **header_info,
    }

    return WaveformData(
        x_data=x_data,
        x_label=x_label,
        x_unit=x_unit,
        signals=signals,
        signal_units=signal_units,
        metadata=metadata,
    )


_TEXT_EXTENSIONS = (".csv", ".txt", ".dat", ".tsv")


def detect_format(filepath) -> str:
    """Return "psf", "vcsv", "csv" or "binary" from the suffix and the first bytes."""
    path = Path(filepath)
    ext = path.suffix.lower()
    if ext in (".psf", ".vcsv"):
        return ext[1:]
    with open(path, "rb") as f:
        head = f.read(512)
    text = head.lstrip()
    if text.startswith(b"HEADER"):
        return "psf"
    if re.match(rb";\s*Version\s*,", text):
        return "vcsv"
    if b"\x00" in head:
        return "binary"
    return "csv"


def load_file(filepath: str, complex_mode: str = "db-phase") -> WaveformData:
    """Load a waveform file. The format follows the suffix, then the file content,
    so Spectre results such as 'ac1.ac' or 'tran.tran' are read as PSF ASCII."""
    path = Path(filepath)
    ext = path.suffix.lower()
    kind = detect_format(path)

    if kind == "psf":
        return parse_psf_ascii(filepath, complex_mode)
    elif kind == "vcsv":
        return parse_vcsv(filepath)
    elif kind == "binary":
        raise ValueError(f"'{path.name}' is a binary file.\n{_BINARY_HINT}")
    elif ext in _TEXT_EXTENSIONS:
        return parse_csv(filepath)
    else:
        try:
            return parse_csv(filepath)
        except Exception as exc:
            raise ValueError(
                f"Unsupported file format: '{ext}'\n"
                "Supported formats: .csv, .vcsv, .psf (ASCII), .txt, .dat, .tsv\n"
                f"(reading it as delimited text failed: {exc})"
            ) from exc
