"""Painted toolbar icons, plus the red application icon shipped in assets."""

from __future__ import annotations

import sys
from pathlib import Path

from PyQt6.QtCore import QRect, Qt
from PyQt6.QtGui import QColor, QFont, QIcon, QPainter, QPen, QPixmap

_CACHE: dict[str, QIcon] = {}


def icon(name: str) -> QIcon:
    cached = _CACHE.get(name)
    if cached is not None:
        return cached
    painters = {
        "connection": _draw_connection,
        "dataset": _draw_dataset,
        "folder": _draw_folder,
        "table": _draw_table,
        "view": _draw_view,
        "materialized": _draw_materialized,
        "external": _draw_external,
        "snapshot": _draw_snapshot,
        "column": _draw_column,
        "other": _draw_other,
    }
    built = _make_icon(painters.get(name, _draw_other))
    _CACHE[name] = built
    return built


def icon_for_table_type(table_type: str) -> QIcon:
    mapping = {
        "VIEW": "view",
        "MATERIALIZED_VIEW": "materialized",
        "EXTERNAL": "external",
        "SNAPSHOT": "snapshot",
        "CLONE": "table",
        "TABLE": "table",
    }
    return icon(mapping.get(table_type or "", "other"))


def app_icon() -> QIcon:
    """Red BQ mark. The same artwork is embedded in BQLab.exe by pkg.bat."""
    path = _icon_file()
    if path.is_file():
        loaded = QIcon(str(path))
        if not loaded.isNull():
            return loaded
    return QIcon(_paint_app_pixmap(64))


def _icon_file() -> Path:
    if getattr(sys, "frozen", False):
        root = Path(getattr(sys, "_MEIPASS", ""))
        return root / "bqlab" / "assets" / "bqlab.ico"
    return Path(__file__).resolve().parents[1] / "assets" / "bqlab.ico"


def _paint_app_pixmap(size: int) -> QPixmap:
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    _paint_app(painter, size)
    painter.end()
    return pixmap


def _paint_app(painter: QPainter, size: int) -> None:
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    margin = max(1, size // 16)
    radius = max(2, size // 5)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor("#E53935"))
    painter.drawRoundedRect(margin, margin, size - 2 * margin, size - 2 * margin, radius, radius)
    painter.setPen(QColor("#FFFFFF"))
    font = QFont("Segoe UI")
    font.setBold(True)
    font.setPixelSize(max(8, int(size * (0.46 if size < 24 else 0.36))))
    painter.setFont(font)
    label = "B" if size < 24 else "BQ"
    text_height = int(size * (0.62 if size >= 48 else 0.84))
    painter.drawText(QRect(0, int(size * 0.04), size, text_height), int(Qt.AlignmentFlag.AlignCenter), label)
    if size < 32:
        return
    pen = QPen(QColor("#FFFFFF"))
    pen.setWidth(max(1, size // 32))
    painter.setPen(pen)
    left = int(size * 0.26)
    right = int(size * 0.74)
    top = int(size * 0.68)
    gap = max(2, size // 14)
    for step in range(3):
        y = top + step * gap
        painter.drawLine(left, y, right, y)


def _make_icon(draw) -> QIcon:
    pixmap = QPixmap(32, 32)
    pixmap.setDevicePixelRatio(2)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    draw(painter)
    painter.end()
    return QIcon(pixmap)


def _draw_connection(painter: QPainter) -> None:
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor("#4C8BF5"))
    painter.drawEllipse(4, 4, 24, 10)
    painter.drawRect(4, 9, 24, 12)
    painter.drawEllipse(4, 16, 24, 10)
    painter.setBrush(QColor("#1e1e1e"))
    painter.drawEllipse(8, 7, 16, 5)


def _draw_dataset(painter: QPainter) -> None:
    _folder(painter, QColor("#E0A84A"))


def _draw_folder(painter: QPainter) -> None:
    _folder(painter, QColor("#C5C8CE"))


def _folder(painter: QPainter, color: QColor) -> None:
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(color)
    painter.drawRoundedRect(3, 8, 26, 16, 2, 2)
    painter.drawRoundedRect(3, 5, 12, 6, 2, 2)


def _draw_table(painter: QPainter) -> None:
    _grid(painter, QColor("#3DDC97"))


def _draw_materialized(painter: QPainter) -> None:
    _grid(painter, QColor("#89A6FB"))


def _draw_external(painter: QPainter) -> None:
    _grid(painter, QColor("#4ECDC4"))


def _draw_snapshot(painter: QPainter) -> None:
    _grid(painter, QColor("#F0C674"))


def _grid(painter: QPainter, color: QColor) -> None:
    pen = QPen(color)
    pen.setWidth(2)
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawRoundedRect(4, 4, 24, 24, 3, 3)
    painter.drawLine(4, 12, 28, 12)
    painter.drawLine(4, 20, 28, 20)
    painter.drawLine(12, 4, 12, 28)


def _draw_view(painter: QPainter) -> None:
    pen = QPen(QColor("#C792EA"))
    pen.setWidth(2)
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawEllipse(4, 8, 24, 16)
    painter.setBrush(QColor("#C792EA"))
    painter.drawEllipse(13, 12, 6, 8)


def _draw_column(painter: QPainter) -> None:
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor("#9AA0A6"))
    painter.drawEllipse(11, 11, 10, 10)


def _draw_other(painter: QPainter) -> None:
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor("#9AA0A6"))
    painter.drawRoundedRect(QRect(6, 6, 20, 20), 3, 3)
