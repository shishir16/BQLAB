"""Write a result grid to CSV, Excel, JSON, delimited text, or Parquet."""

from __future__ import annotations

import csv
import json
import math
import re
from decimal import Decimal
from pathlib import Path

from bqlab.bq import display_value

_ILLEGAL_EXCEL = re.compile(r"[\000-\010]|[\013-\014]|[\016-\037]")
_EXCEL_LIMIT = 32767


def export_table(path: str | Path, kind: str, columns: list[str], rows: list[list[object]]) -> None:
    """Write columns and rows to path. kind is csv, xlsx, json, tab, pipe, or parquet."""
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    names = unique_names(columns)
    writers = {
        "csv": _write_csv,
        "xlsx": _write_xlsx,
        "json": _write_json,
        "tab": lambda dest, cols, data: _write_delimited(dest, cols, data, "\t"),
        "pipe": lambda dest, cols, data: _write_delimited(dest, cols, data, "|"),
        "parquet": _write_parquet,
    }
    writer = writers.get(kind)
    if writer is None:
        raise ValueError(f"Unknown export format: {kind}")
    writer(destination, names, rows)


def unique_names(columns: list[str]) -> list[str]:
    seen: dict[str, int] = {}
    names: list[str] = []
    for column in columns:
        base = column.strip() or "column"
        count = seen.get(base, 0) + 1
        seen[base] = count
        names.append(base if count == 1 else f"{base}_{count}")
    return names


def _cell_text(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, Decimal):
        return format(value, "f")
    return display_value(value)


def _write_csv(path: Path, columns: list[str], rows: list[list[object]]) -> None:
    _write_delimited(path, columns, rows, ",")


def _write_delimited(path: Path, columns: list[str], rows: list[list[object]], delimiter: str) -> None:
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.writer(handle, delimiter=delimiter)
        writer.writerow(columns)
        for row in rows:
            writer.writerow([_cell_text(value) for value in row])


def _write_json(path: Path, columns: list[str], rows: list[list[object]]) -> None:
    records = []
    for row in rows:
        records.append({name: _json_value(value) for name, value in zip(columns, row)})
    indent = 2 if len(rows) <= 20000 else None
    with path.open("w", encoding="utf-8") as handle:
        json.dump(records, handle, ensure_ascii=False, indent=indent)
        handle.write("\n")


def _json_value(value: object) -> object:
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value):
            return None
        return value
    if isinstance(value, Decimal):
        return format(value, "f")
    return display_value(value)


def _excel_value(value: object) -> object:
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value):
            return None
        return value
    if isinstance(value, Decimal):
        text = format(value, "f")
    else:
        text = display_value(value)
    text = _ILLEGAL_EXCEL.sub("", text)
    if len(text) > _EXCEL_LIMIT:
        text = text[: _EXCEL_LIMIT - 1] + "…"
    return text


def _write_xlsx(path: Path, columns: list[str], rows: list[list[object]]) -> None:
    try:
        from openpyxl import Workbook
    except ImportError as exc:
        raise RuntimeError("Excel export needs openpyxl. Install the packages in requirements.txt.") from exc
    book = Workbook(write_only=True)
    sheet = book.create_sheet("Results")
    sheet.append(columns)
    width = len(columns)
    for row in rows:
        values = [_excel_value(value) for value in row]
        if len(values) < width:
            values.extend([None] * (width - len(values)))
        sheet.append(values[:width])
    book.save(path)


def _column_kind(values: list[object]) -> str:
    kinds: set[str] = set()
    for value in values:
        if value is None:
            continue
        if isinstance(value, bool):
            kinds.add("bool")
        elif isinstance(value, int):
            kinds.add("int")
        elif isinstance(value, float):
            kinds.add("float")
        else:
            kinds.add("str")
    if not kinds or kinds == {"str"}:
        return "str"
    if kinds == {"bool"}:
        return "bool"
    if kinds <= {"int"}:
        return "int"
    if kinds <= {"int", "float"}:
        return "float"
    return "str"


def _write_parquet(path: Path, columns: list[str], rows: list[list[object]]) -> None:
    try:
        import pyarrow as pa
        import pyarrow.parquet as pq
    except ImportError as exc:
        raise RuntimeError("Parquet export needs pyarrow. Install the packages in requirements.txt.") from exc
    arrays = []
    for index, _name in enumerate(columns):
        values = [row[index] if index < len(row) else None for row in rows]
        arrays.append(_arrow_array(pa, values))
    table = pa.table(dict(zip(columns, arrays)))
    pq.write_table(table, path)


def _arrow_array(pa: object, values: list[object]) -> object:
    kind = _column_kind(values)
    if kind == "bool":
        return pa.array([None if value is None else bool(value) for value in values], type=pa.bool_())
    if kind == "int":
        return pa.array([None if value is None else int(value) for value in values], type=pa.int64())
    if kind == "float":
        cleaned = []
        for value in values:
            if value is None or (isinstance(value, float) and (math.isnan(value) or math.isinf(value))):
                cleaned.append(None)
            else:
                cleaned.append(float(value))
        return pa.array(cleaned, type=pa.float64())
    return pa.array([None if value is None else _cell_text(value) for value in values], type=pa.string())
