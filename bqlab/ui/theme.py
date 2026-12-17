"""Window themes. Dark is the default; Light, Dim, and High contrast are selectable."""

from __future__ import annotations

from string import Template

from PyQt6.QtGui import QColor, QFont, QFontDatabase, QPalette
from PyQt6.QtWidgets import QApplication

_MONO_FAMILY = ""
DEFAULT_THEME = "dark"

_DARK = {
    "window": "#252526",
    "menu": "#2d2d30",
    "menu_border": "#454545",
    "text": "#d4d4d4",
    "muted": "#9a9a9a",
    "disabled": "#777777",
    "border": "#3c3c3c",
    "base": "#1e1e1e",
    "alt": "#242426",
    "input": "#3c3c3c",
    "input_border": "#555555",
    "highlight": "#094771",
    "highlight_text": "#ffffff",
    "button": "#0e639c",
    "button_text": "#ffffff",
    "button_border": "#0e639c",
    "button_hover": "#1177bb",
    "button_pressed": "#0d5689",
    "button_disabled": "#3a3a3a",
    "secondary": "#3c3c3c",
    "secondary_text": "#e0e0e0",
    "secondary_border": "#555555",
    "secondary_hover": "#4a4a4a",
    "secondary_hover_text": "#e0e0e0",
    "secondary_disabled": "#2a2a2a",
    "focus": "#4C8BF5",
    "hint": "#9a9a9a",
    "header": "#2d2d30",
    "header_text": "#cccccc",
    "status_bg": "#1a1a1a",
    "status_text": "#cccccc",
    "tab": "#2d2d30",
    "tab_text": "#bbbbbb",
    "tab_selected": "#1e1e1e",
    "tab_selected_text": "#ffffff",
    "banner_idle_bg": "#2a2a2a",
    "banner_idle_fg": "#bbbbbb",
    "banner_ok_bg": "#1b3a2a",
    "banner_ok_fg": "#b7e1c1",
    "banner_warn_bg": "#3a2f14",
    "banner_warn_fg": "#ffd58a",
    "banner_error_bg": "#3a1d1d",
    "banner_error_fg": "#ffb4b4",
    "splitter": "#3c3c3c",
    "scrollbar": "#1e1e1e",
    "scrollbar_handle": "#4a4a4a",
    "progress_bg": "#333333",
    "progress": "#4C8BF5",
    "link": "#4C8BF5",
    "tooltip_bg": "#2d2d30",
    "tooltip_text": "#d4d4d4",
    "placeholder": "#888888",
    "gutter": "#252526",
    "gutter_text": "#858585",
    "gutter_current": "#dddddd",
    "error": "#f14c4c",
    "warn": "#ffd58a",
    "ok": "#8fd4a8",
    "line": "#2a2d2e",
    "error_line": "#5a1d1d",
    "keyword": "#569CD6",
    "function": "#DCDCAA",
    "string": "#CE9178",
    "number": "#B5CEA8",
    "comment": "#6A9955",
    "ident": "#4EC9B0",
    "terminal_fg": "#d4d4d4",
    "terminal_bg": "#1e1e1e",
    "terminal_selection": "#094771",
}

_LIGHT = {
    **_DARK,
    "window": "#f3f3f3",
    "menu": "#ffffff",
    "menu_border": "#d0d0d0",
    "text": "#1e1e1e",
    "muted": "#5f6368",
    "disabled": "#8a8a8a",
    "border": "#d0d0d0",
    "base": "#ffffff",
    "alt": "#f6f8fa",
    "input": "#ffffff",
    "input_border": "#c8c8c8",
    "highlight": "#0e639c",
    "highlight_text": "#ffffff",
    "button": "#0e639c",
    "button_text": "#ffffff",
    "button_border": "#0e639c",
    "button_hover": "#1177bb",
    "button_pressed": "#0d5689",
    "button_disabled": "#e6e6e6",
    "secondary": "#f3f3f3",
    "secondary_text": "#1e1e1e",
    "secondary_border": "#c8c8c8",
    "secondary_hover": "#e6e6e6",
    "secondary_hover_text": "#1e1e1e",
    "secondary_disabled": "#f7f7f7",
    "focus": "#0e639c",
    "hint": "#5f6368",
    "header": "#f3f3f3",
    "header_text": "#1e1e1e",
    "status_bg": "#ececec",
    "status_text": "#333333",
    "tab": "#e8e8e8",
    "tab_text": "#444444",
    "tab_selected": "#ffffff",
    "tab_selected_text": "#1e1e1e",
    "banner_idle_bg": "#ececec",
    "banner_idle_fg": "#333333",
    "banner_ok_bg": "#e6f4ea",
    "banner_ok_fg": "#137333",
    "banner_warn_bg": "#fff4e5",
    "banner_warn_fg": "#8a6116",
    "banner_error_bg": "#fde7e9",
    "banner_error_fg": "#a4262c",
    "splitter": "#d0d0d0",
    "scrollbar": "#f3f3f3",
    "scrollbar_handle": "#c1c1c1",
    "progress_bg": "#e0e0e0",
    "progress": "#0e639c",
    "link": "#0e639c",
    "tooltip_bg": "#ffffff",
    "tooltip_text": "#1e1e1e",
    "placeholder": "#8a8a8a",
    "gutter": "#f3f3f3",
    "gutter_text": "#6e6e6e",
    "gutter_current": "#1e1e1e",
    "error": "#c42b1c",
    "warn": "#8a6116",
    "ok": "#137333",
    "line": "#e8f2fc",
    "error_line": "#fde7e9",
    "keyword": "#0000ff",
    "function": "#795e26",
    "string": "#a31515",
    "number": "#098658",
    "comment": "#008000",
    "ident": "#267f99",
    "terminal_fg": "#1e1e1e",
    "terminal_bg": "#ffffff",
    "terminal_selection": "#cce4f7",
}

_DIM = {
    **_DARK,
    "window": "#2e3440",
    "menu": "#3b4252",
    "menu_border": "#4c566a",
    "text": "#eceff4",
    "muted": "#aeb6c4",
    "disabled": "#7b88a1",
    "border": "#4c566a",
    "base": "#2e3440",
    "alt": "#343b49",
    "input": "#3b4252",
    "input_border": "#4c566a",
    "highlight": "#5e81ac",
    "highlight_text": "#eceff4",
    "button": "#5e81ac",
    "button_text": "#eceff4",
    "button_border": "#5e81ac",
    "button_hover": "#81a1c1",
    "button_pressed": "#4c6a8a",
    "button_disabled": "#3b4252",
    "secondary": "#3b4252",
    "secondary_text": "#e5e9f0",
    "secondary_border": "#4c566a",
    "secondary_hover": "#434c5e",
    "secondary_hover_text": "#eceff4",
    "secondary_disabled": "#2e3440",
    "focus": "#88c0d0",
    "hint": "#aeb6c4",
    "header": "#3b4252",
    "header_text": "#e5e9f0",
    "status_bg": "#242933",
    "status_text": "#d8dee9",
    "tab": "#3b4252",
    "tab_text": "#d8dee9",
    "tab_selected": "#2e3440",
    "tab_selected_text": "#eceff4",
    "banner_idle_bg": "#3b4252",
    "banner_idle_fg": "#d8dee9",
    "banner_ok_bg": "#2e4036",
    "banner_ok_fg": "#a3be8c",
    "banner_warn_bg": "#43392a",
    "banner_warn_fg": "#ebcb8b",
    "banner_error_bg": "#4a3034",
    "banner_error_fg": "#ffb4b4",
    "splitter": "#4c566a",
    "scrollbar": "#2e3440",
    "scrollbar_handle": "#4c566a",
    "progress_bg": "#3b4252",
    "progress": "#88c0d0",
    "link": "#88c0d0",
    "tooltip_bg": "#3b4252",
    "tooltip_text": "#eceff4",
    "placeholder": "#7b88a1",
    "gutter": "#2e3440",
    "gutter_text": "#7b88a1",
    "gutter_current": "#eceff4",
    "error": "#bf616a",
    "warn": "#ebcb8b",
    "ok": "#a3be8c",
    "line": "#3b4252",
    "error_line": "#4a3034",
    "keyword": "#81a1c1",
    "function": "#88c0d0",
    "string": "#a3be8c",
    "number": "#b48ead",
    "comment": "#9aa7bd",
    "ident": "#8fbcbb",
    "terminal_fg": "#eceff4",
    "terminal_bg": "#2e3440",
    "terminal_selection": "#5e81ac",
}

_CONTRAST = {
    **_DARK,
    "window": "#000000",
    "menu": "#000000",
    "menu_border": "#ffffff",
    "text": "#ffffff",
    "muted": "#ffffff",
    "disabled": "#c0c0c0",
    "border": "#ffffff",
    "base": "#000000",
    "alt": "#1a1a1a",
    "input": "#000000",
    "input_border": "#ffffff",
    "highlight": "#ffff00",
    "highlight_text": "#000000",
    "button": "#ffff00",
    "button_text": "#000000",
    "button_border": "#ffff00",
    "button_hover": "#fff6a8",
    "button_pressed": "#e6d200",
    "button_disabled": "#333333",
    "secondary": "#000000",
    "secondary_text": "#ffffff",
    "secondary_border": "#ffffff",
    "secondary_hover": "#1aebff",
    "secondary_hover_text": "#000000",
    "secondary_disabled": "#000000",
    "focus": "#ffff00",
    "hint": "#ffffff",
    "header": "#000000",
    "header_text": "#ffffff",
    "status_bg": "#000000",
    "status_text": "#ffffff",
    "tab": "#000000",
    "tab_text": "#ffffff",
    "tab_selected": "#ffff00",
    "tab_selected_text": "#000000",
    "banner_idle_bg": "#000000",
    "banner_idle_fg": "#ffffff",
    "banner_ok_bg": "#003300",
    "banner_ok_fg": "#7dff7d",
    "banner_warn_bg": "#332b00",
    "banner_warn_fg": "#ffff00",
    "banner_error_bg": "#330000",
    "banner_error_fg": "#ff8080",
    "splitter": "#ffffff",
    "scrollbar": "#000000",
    "scrollbar_handle": "#ffffff",
    "progress_bg": "#000000",
    "progress": "#ffff00",
    "link": "#1aebff",
    "tooltip_bg": "#000000",
    "tooltip_text": "#ffffff",
    "placeholder": "#ffffff",
    "gutter": "#000000",
    "gutter_text": "#ffffff",
    "gutter_current": "#ffff00",
    "error": "#ff6666",
    "warn": "#ffff00",
    "ok": "#7dff7d",
    "line": "#1a1a1a",
    "error_line": "#660000",
    "keyword": "#ffff00",
    "function": "#1aebff",
    "string": "#ff9a7a",
    "number": "#7dff7d",
    "comment": "#b4b4b4",
    "ident": "#5fffff",
    "terminal_fg": "#ffffff",
    "terminal_bg": "#000000",
    "terminal_selection": "#ffff00",
}

_THEMES = {
    "dark": _DARK,
    "light": _LIGHT,
    "dim": _DIM,
    "contrast": _CONTRAST,
}
_LABELS = (
    ("dark", "Dark"),
    ("light", "Light"),
    ("dim", "Dim"),
    ("contrast", "High contrast"),
)
_ALIASES = {
    "dark": "dark",
    "light": "light",
    "dim": "dim",
    "contrast": "contrast",
    "high-contrast": "contrast",
    "high contrast": "contrast",
    "hc": "contrast",
}
_CURRENT = "dark"

_QSS = Template(
    """
QMainWindow, QDialog {
    background: $window;
}
QMenuBar {
    background: $menu;
    color: $text;
}
QMenuBar::item:selected {
    background: $highlight;
    color: $highlight_text;
}
QMenu {
    background: $menu;
    color: $text;
    border: 1px solid $menu_border;
}
QMenu::item:selected {
    background: $highlight;
    color: $highlight_text;
}
QToolBar {
    background: $menu;
    border: none;
    spacing: 4px;
    padding: 4px;
}
QToolBar::separator {
    background: $splitter;
    width: 1px;
    margin: 6px 4px;
}
QToolButton {
    background: transparent;
    color: $text;
    padding: 4px 8px;
    border-radius: 2px;
}
QToolButton:hover {
    background: $secondary_hover;
}
QToolButton:pressed, QToolButton:checked {
    background: $highlight;
    color: $highlight_text;
}
QToolButton:disabled {
    color: $disabled;
}
QStatusBar {
    background: $status_bg;
    color: $status_text;
}
QTabWidget::pane {
    border: 1px solid $border;
    background: $base;
}
QTabBar::tab {
    background: $tab;
    color: $tab_text;
    padding: 6px 12px;
    border: 1px solid $border;
    border-bottom: none;
    margin-right: 2px;
}
QTabBar::tab:selected {
    background: $tab_selected;
    color: $tab_selected_text;
}
QTreeWidget, QTreeView, QTableView, QTableWidget, QPlainTextEdit, QTextEdit, QListView {
    background: $base;
    color: $text;
    border: 1px solid $border;
    selection-background-color: $highlight;
    selection-color: $highlight_text;
    alternate-background-color: $alt;
}
QHeaderView::section {
    background: $header;
    color: $header_text;
    padding: 4px 8px;
    border: none;
    border-right: 1px solid $border;
    border-bottom: 1px solid $border;
}
QLineEdit, QComboBox, QSpinBox {
    background: $input;
    color: $text;
    border: 1px solid $input_border;
    padding: 4px 6px;
    border-radius: 2px;
    min-height: 20px;
}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QPlainTextEdit:focus {
    border: 1px solid $focus;
}
QComboBox QAbstractItemView {
    background: $menu;
    color: $text;
    selection-background-color: $highlight;
    selection-color: $highlight_text;
}
QPushButton {
    background: $button;
    color: $button_text;
    border: 1px solid $button_border;
    padding: 6px 14px;
    border-radius: 2px;
}
QPushButton:hover {
    background: $button_hover;
}
QPushButton:pressed {
    background: $button_pressed;
}
QPushButton:disabled {
    background: $button_disabled;
    color: $disabled;
    border-color: $button_disabled;
}
QPushButton#secondary {
    background: $secondary;
    color: $secondary_text;
    border: 1px solid $secondary_border;
}
QPushButton#secondary:hover {
    background: $secondary_hover;
    color: $secondary_hover_text;
}
QPushButton#secondary:disabled {
    background: $secondary_disabled;
    color: $disabled;
    border-color: $border;
}
QLabel#hint {
    color: $hint;
}
QLabel#panelHeader {
    background: $header;
    color: $header_text;
    padding: 6px 8px;
    font-weight: 600;
}
QLabel#bannerIdle {
    background: $banner_idle_bg;
    color: $banner_idle_fg;
    padding: 6px 8px;
}
QLabel#bannerOk {
    background: $banner_ok_bg;
    color: $banner_ok_fg;
    padding: 6px 8px;
}
QLabel#bannerWarn {
    background: $banner_warn_bg;
    color: $banner_warn_fg;
    padding: 6px 8px;
}
QLabel#bannerError {
    background: $banner_error_bg;
    color: $banner_error_fg;
    padding: 6px 8px;
}
QSplitter::handle {
    background: $splitter;
}
QScrollBar:vertical {
    background: $scrollbar;
    width: 12px;
    margin: 0;
}
QScrollBar::handle:vertical {
    background: $scrollbar_handle;
    min-height: 24px;
    border-radius: 4px;
}
QScrollBar:horizontal {
    background: $scrollbar;
    height: 12px;
    margin: 0;
}
QScrollBar::handle:horizontal {
    background: $scrollbar_handle;
    min-width: 24px;
    border-radius: 4px;
}
QScrollBar::add-line, QScrollBar::sub-line {
    height: 0;
    width: 0;
}
QProgressBar {
    border: none;
    background: $progress_bg;
    max-height: 8px;
    min-width: 120px;
}
QProgressBar::chunk {
    background: $progress;
}
"""
)


def theme_choices() -> list[tuple[str, str]]:
    return list(_LABELS)


def normalize_theme(theme_id: str | None) -> str:
    key = str(theme_id or "").strip().lower()
    return _ALIASES.get(key, DEFAULT_THEME)


def current_theme() -> str:
    return _CURRENT


def color(role: str) -> str:
    return _THEMES[_CURRENT][role]


def qcolor(role: str) -> QColor:
    return QColor(color(role))


def apply_theme(app: QApplication, theme_id: str | None = None) -> str:
    """Apply a named theme to the whole application. Unknown names use Dark."""
    global _CURRENT
    _CURRENT = normalize_theme(theme_id)
    colors = _THEMES[_CURRENT]
    app.setStyle("Fusion")
    palette = QPalette()
    panel = QColor(colors["window"])
    text = QColor(colors["text"])
    disabled = QColor(colors["disabled"])
    palette.setColor(QPalette.ColorRole.Window, panel)
    palette.setColor(QPalette.ColorRole.WindowText, text)
    palette.setColor(QPalette.ColorRole.Base, QColor(colors["base"]))
    palette.setColor(QPalette.ColorRole.AlternateBase, QColor(colors["alt"]))
    palette.setColor(QPalette.ColorRole.ToolTipBase, QColor(colors["tooltip_bg"]))
    palette.setColor(QPalette.ColorRole.ToolTipText, QColor(colors["tooltip_text"]))
    palette.setColor(QPalette.ColorRole.Text, text)
    palette.setColor(QPalette.ColorRole.Button, QColor(colors["secondary"]))
    palette.setColor(QPalette.ColorRole.ButtonText, QColor(colors["secondary_text"]))
    palette.setColor(QPalette.ColorRole.BrightText, QColor(colors["error"]))
    palette.setColor(QPalette.ColorRole.Highlight, QColor(colors["highlight"]))
    palette.setColor(QPalette.ColorRole.HighlightedText, QColor(colors["highlight_text"]))
    palette.setColor(QPalette.ColorRole.Link, QColor(colors["link"]))
    palette.setColor(QPalette.ColorRole.PlaceholderText, QColor(colors["placeholder"]))
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text, disabled)
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.ButtonText, disabled)
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.WindowText, disabled)
    app.setPalette(palette)
    app.setStyleSheet(_QSS.substitute(colors))
    app.setFont(ui_font())
    return _CURRENT


def ui_font() -> QFont:
    font = QFont("Segoe UI")
    font.setPointSize(10)
    return font


def mono_font(point_size: int = 12) -> QFont:
    global _MONO_FAMILY
    if not _MONO_FAMILY:
        families = set(QFontDatabase.families())
        for name in ("Cascadia Code", "Cascadia Mono", "Consolas", "Menlo", "DejaVu Sans Mono", "Courier New"):
            if name in families:
                _MONO_FAMILY = name
                break
        else:
            _MONO_FAMILY = "monospace"
    font = QFont(_MONO_FAMILY)
    font.setStyleHint(QFont.StyleHint.Monospace)
    font.setFixedPitch(True)
    font.setPointSize(point_size)
    return font
