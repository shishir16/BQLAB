"""Small file helpers."""

from __future__ import annotations

from pathlib import Path


def read_text(path: str | Path) -> str:
    """Read a SQL file as UTF-8, or UTF-16 when a BOM is present."""
    data = Path(path).read_bytes()
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16")
    return data.decode("utf-8-sig")
