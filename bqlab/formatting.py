"""Display helpers that do not depend on Qt."""

from __future__ import annotations

_TYPE_LABELS = {
    "TABLE": "Table",
    "VIEW": "View",
    "MATERIALIZED_VIEW": "Materialized view",
    "EXTERNAL": "External table",
    "SNAPSHOT": "Snapshot",
    "CLONE": "Clone",
}


def type_label(table_type: str) -> str:
    if not table_type:
        return "Object"
    return _TYPE_LABELS.get(table_type, table_type.replace("_", " ").title())


def format_bytes(num: int | None) -> str:
    if num is None:
        return "n/a"
    value = float(num)
    units = ("B", "KB", "MB", "GB", "TB", "PB")
    for unit in units:
        if value < 1024 or unit == units[-1]:
            if unit == "B":
                return f"{int(value)} B"
            return f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} PB"


def format_duration(milliseconds: int | None) -> str:
    if milliseconds is None:
        return "n/a"
    if milliseconds < 1000:
        return f"{milliseconds} ms"
    seconds = milliseconds / 1000
    if seconds < 60:
        return f"{seconds:.2f} s"
    minutes = int(seconds // 60)
    remain = seconds - minutes * 60
    return f"{minutes} min {remain:.0f} s"


def format_count(num: int | None) -> str:
    if num is None:
        return "n/a"
    return f"{num:,}"
