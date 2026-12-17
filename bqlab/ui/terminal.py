"""Embedded command prompt, PowerShell, and Linux shell."""

from __future__ import annotations

import sys
from pathlib import Path

from PyQt6.QtCore import QEvent, Qt, QThread, pyqtSignal
from PyQt6.QtGui import QColor, QFontMetrics, QKeyEvent, QKeySequence, QMouseEvent, QPainter, QWheelEvent
from PyQt6.QtWidgets import (
    QApplication,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QScrollBar,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from bqlab.ptyproc import PtySession, ShellProfile, argv_for, shell_profiles
from bqlab.term_screen import Cell, TerminalScreen
from bqlab.ui.theme import mono_font, qcolor


class _Reader(QThread):
    text_ready = pyqtSignal(str)

    def __init__(self, session: PtySession) -> None:
        super().__init__()
        self.session = session

    def run(self) -> None:
        while not self.isInterruptionRequested():
            chunk = self.session.read()
            if chunk is None:
                continue
            if chunk == "":
                break
            self.text_ready.emit(chunk)


class TerminalView(QWidget):
    """Paints the shell screen and sends keystrokes to it."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.screen = TerminalScreen()
        self.on_input = None
        self.on_resize = None
        self.setFont(mono_font(11))
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, True)
        self._bar = QScrollBar(Qt.Orientation.Vertical, self)
        self._bar.valueChanged.connect(self.update)
        self._cell_w = 8
        self._cell_h = 16
        self._ascent = 12
        self._anchor: tuple[int, int] | None = None
        self._mark: tuple[int, int] | None = None
        self._measure()

    def apply_theme(self) -> None:
        self.update()

    def grid_size(self) -> tuple[int, int]:
        self._measure()
        if self.height() < self._cell_h * 4 or self._content_width() < self._cell_w * 20:
            return max(self.screen.rows, 24), max(self.screen.cols, 80)
        cols = max(20, self._content_width() // self._cell_w)
        rows = max(4, self.height() // self._cell_h)
        return rows, cols

    def feed(self, text: str) -> None:
        stick = self._at_bottom()
        self.screen.feed(text)
        self._sync_scroll(stick)
        self.update()

    def copy_selection(self) -> None:
        text = self.selected_text()
        if text:
            QApplication.clipboard().setText(text)

    def selected_text(self) -> str:
        span = self._span()
        if span is None:
            return ""
        start, end = span
        lines = self.screen.lines()
        parts: list[str] = []
        for row in range(start[0], end[0] + 1):
            if row < 0 or row >= len(lines):
                continue
            line = lines[row]
            left = start[1] if row == start[0] else 0
            right = end[1] if row == end[0] else len(line) - 1
            snippet = "".join(cell.ch for cell in line[left : right + 1])
            parts.append(snippet.rstrip() if row != end[0] else snippet.rstrip())
        return "\n".join(parts).strip("\n")

    def event(self, event) -> bool:  # noqa: N802 - Qt API
        if event.type() == QEvent.Type.ShortcutOverride:
            event.accept()
            return True
        return super().event(event)

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().resizeEvent(event)
        width = max(14, self._bar.sizeHint().width())
        self._bar.setGeometry(max(0, self.width() - width), 0, width, self.height())
        if self.height() >= self._cell_h * 4 and self._content_width() >= self._cell_w * 20:
            rows, cols = self.grid_size()
            if (rows, cols) != (self.screen.rows, self.screen.cols):
                self.screen.resize(rows, cols)
                if self.on_resize is not None:
                    self.on_resize(rows, cols)
        self._sync_scroll(self._at_bottom())

    def paintEvent(self, _event) -> None:  # noqa: N802 - Qt API
        painter = QPainter(self)
        painter.setFont(self.font())
        painter.fillRect(self.rect(), qcolor("terminal_bg"))
        lines = self.screen.lines()
        first = self._bar.value()
        visible = max(1, self.height() // self._cell_h)
        span = self._span()
        for offset in range(visible):
            index = first + offset
            if index >= len(lines):
                break
            self._paint_line(painter, offset, index, lines[index], span)
        if self.hasFocus() and self.screen.cursor_visible:
            absolute, column = self.screen.cursor_position()
            shown = absolute - first
            if 0 <= shown < visible:
                cursor = qcolor("terminal_fg")
                cursor.setAlpha(110)
                painter.fillRect(
                    column * self._cell_w,
                    shown * self._cell_h,
                    self._cell_w,
                    self._cell_h,
                    cursor,
                )
        painter.end()

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802 - Qt API
        if event.matches(QKeySequence.StandardKey.Paste):
            self._paste()
            event.accept()
            return
        if event.matches(QKeySequence.StandardKey.Copy):
            if self._span() is not None:
                self.copy_selection()
            else:
                self._emit("\x03")
            event.accept()
            return
        encoded = _key_text(event)
        if encoded:
            self._anchor = None
            self._mark = None
            self._emit(encoded)
            event.accept()
            return
        super().keyPressEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802 - Qt API
        if event.button() == Qt.MouseButton.LeftButton:
            self._anchor = self._cell_at(event.position().toPoint())
            self._mark = self._anchor
            self.setFocus()
            self.update()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802 - Qt API
        if event.buttons() & Qt.MouseButton.LeftButton and self._anchor is not None:
            self._mark = self._cell_at(event.position().toPoint())
            self.update()
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802 - Qt API
        if event.button() == Qt.MouseButton.RightButton:
            self._menu(event.globalPosition().toPoint())
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def wheelEvent(self, event: QWheelEvent) -> None:  # noqa: N802 - Qt API
        steps = -event.angleDelta().y() // 40
        self._bar.setValue(self._bar.value() + steps)
        event.accept()

    def _menu(self, global_pos) -> None:
        menu = QMenu(self)
        copy = menu.addAction("Copy")
        copy.setEnabled(self._span() is not None)
        paste = menu.addAction("Paste")
        chosen = menu.exec(global_pos)
        if chosen == copy:
            self.copy_selection()
        elif chosen == paste:
            self._paste()

    def _paste(self) -> None:
        text = QApplication.clipboard().text()
        if not text:
            return
        text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\n", "\r")
        text = text.replace("\x00", "")
        if len(text) > 200_000:
            text = text[:200_000]
        self._emit(text)

    def _emit(self, text: str) -> None:
        if text and self.on_input is not None:
            self.on_input(text)

    def _paint_line(
        self,
        painter: QPainter,
        visual: int,
        absolute: int,
        line: list[Cell],
        span: tuple[tuple[int, int], tuple[int, int]] | None,
    ) -> None:
        column = 0
        while column < len(line):
            cell = line[column]
            selected = _in_span(absolute, column, span)
            end = column + 1
            while end < len(line):
                nxt = line[end]
                if nxt.fg != cell.fg or nxt.bg != cell.bg or nxt.bold != cell.bold:
                    break
                if _in_span(absolute, end, span) != selected:
                    break
                end += 1
            text = "".join(item.ch for item in line[column:end])
            x = column * self._cell_w
            y = visual * self._cell_h
            width = (end - column) * self._cell_w
            if selected:
                painter.fillRect(x, y, width, self._cell_h, qcolor("terminal_selection"))
            elif cell.bg is not None:
                painter.fillRect(x, y, width, self._cell_h, QColor(*cell.bg))
            if cell.fg is None:
                color = qcolor("highlight_text") if selected else qcolor("terminal_fg")
            else:
                color = QColor(*cell.fg)
            painter.setPen(color)
            font = self.font()
            font.setBold(cell.bold)
            painter.setFont(font)
            painter.drawText(x, y + self._ascent, text)
            column = end

    def _cell_at(self, pos) -> tuple[int, int]:
        column = 0 if self._cell_w <= 0 else max(0, min(self.screen.cols - 1, pos.x() // self._cell_w))
        row = self._bar.value() + (0 if self._cell_h <= 0 else max(0, pos.y() // self._cell_h))
        last = max(0, len(self.screen.lines()) - 1)
        return max(0, min(last, row)), column

    def _span(self) -> tuple[tuple[int, int], tuple[int, int]] | None:
        if self._anchor is None or self._mark is None or self._anchor == self._mark:
            return None
        start, end = sorted((self._anchor, self._mark))
        return start, end

    def _at_bottom(self) -> bool:
        return self._bar.maximum() == 0 or self._bar.value() >= self._bar.maximum() - 1

    def _sync_scroll(self, stick: bool) -> None:
        visible = max(1, self.height() // self._cell_h) if self._cell_h else 1
        maximum = max(0, len(self.screen.lines()) - visible)
        self._bar.setRange(0, maximum)
        self._bar.setPageStep(visible)
        if stick:
            self._bar.setValue(maximum)

    def _content_width(self) -> int:
        return max(1, self.width() - self._bar.width())

    def _measure(self) -> None:
        metrics = QFontMetrics(self.font())
        self._cell_w = max(1, metrics.horizontalAdvance("M"))
        self._cell_h = max(1, metrics.height())
        self._ascent = metrics.ascent()


class TerminalWidget(QWidget):
    """One shell process and its screen."""

    def __init__(self, profile: ShellProfile, cwd: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.profile = profile
        self.cwd = cwd
        self.session: PtySession | None = None
        self._reader: _Reader | None = None
        self._started = False
        self.view = TerminalView()
        self.view.on_input = self._write
        self.view.on_resize = self._resize
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.view)
        if not profile.available:
            message = profile.hint or f"{profile.label} is not available on this computer."
            self.view.feed(message + "\r\n")
            self._started = True

    def showEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().showEvent(event)
        if not self._started:
            self._started = True
            self._start()

    def focus_shell(self) -> None:
        self.view.setFocus()

    def apply_theme(self) -> None:
        self.view.apply_theme()

    def screen_text(self) -> str:
        return self.view.screen.plain()

    def send(self, text: str) -> None:
        self._write(text)

    def close_session(self) -> None:
        session = self.session
        reader = self._reader
        self.session = None
        self._reader = None
        if session is not None:
            session.close()
        if reader is not None:
            try:
                reader.text_ready.disconnect(self.view.feed)
            except TypeError:
                pass
            reader.wait(2000)
            if reader.isFinished():
                reader.deleteLater()

    def _start(self) -> None:
        rows, cols = self.view.grid_size()
        if (rows, cols) != (self.view.screen.rows, self.view.screen.cols):
            self.view.screen.resize(rows, cols)
        try:
            self.session = PtySession(argv_for(self.profile, self.cwd), self.cwd, rows, cols)
        except Exception as exc:
            self.view.feed(f"Could not start {self.profile.label}.\r\n{exc}\r\n")
            return
        self._reader = _Reader(self.session)
        self._reader.text_ready.connect(self.view.feed)
        self._reader.start()
        self.view.setFocus()

    def _write(self, text: str) -> None:
        if self.session is not None:
            self.session.write(text)

    def _resize(self, rows: int, cols: int) -> None:
        if self.session is not None:
            self.session.resize(rows, cols)


class TerminalPane(QWidget):
    """Terminal tabs, like the panel in Visual Studio Code."""

    shell_changed = pyqtSignal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._cwd = str(Path.home())
        self._profiles = shell_profiles()
        self._user_closed = False
        self.shell_combo = QComboBox()
        self.shell_combo.setMinimumWidth(160)
        for profile in self._profiles:
            self.shell_combo.addItem(profile.label, profile.id)
            index = self.shell_combo.count() - 1
            tip = profile.hint or profile.label
            self.shell_combo.setItemData(index, tip, Qt.ItemDataRole.ToolTipRole)
        self.cwd_label = QLabel()
        self.cwd_label.setObjectName("hint")
        self.cwd_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        new_button = QPushButton("New")
        new_button.setObjectName("secondary")
        new_button.setToolTip("Open another terminal in the workspace folder")
        new_button.clicked.connect(self.new_terminal)
        kill_button = QPushButton("Kill")
        kill_button.setObjectName("secondary")
        kill_button.setToolTip("Stop the shell in this tab")
        kill_button.clicked.connect(self.kill_current)
        self.tabs = QTabWidget()
        self.tabs.setTabsClosable(True)
        self.tabs.setDocumentMode(True)
        self.tabs.tabCloseRequested.connect(self._close_tab)
        toolbar = QHBoxLayout()
        toolbar.setContentsMargins(6, 6, 6, 0)
        toolbar.addWidget(QLabel("Shell"))
        toolbar.addWidget(self.shell_combo)
        toolbar.addWidget(new_button)
        toolbar.addWidget(kill_button)
        toolbar.addWidget(self.cwd_label, 1)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        layout.addLayout(toolbar)
        layout.addWidget(self.tabs, 1)
        self.shell_combo.currentIndexChanged.connect(self._emit_shell)
        self._refresh_cwd_label()

    def set_cwd(self, path: str) -> None:
        self._cwd = path or str(Path.home())
        self._refresh_cwd_label()

    def cwd(self) -> str:
        return self._cwd

    def set_shell_id(self, shell_id: str) -> None:
        if not shell_id:
            return
        index = self.shell_combo.findData(shell_id)
        if index >= 0:
            self.shell_combo.setCurrentIndex(index)

    def shell_id(self) -> str:
        return str(self.shell_combo.currentData() or "")

    def new_terminal(self) -> TerminalWidget | None:
        profile = self._selected_profile()
        if profile is None:
            return None
        self._user_closed = False
        widget = TerminalWidget(profile, self._cwd)
        title = self._unique_title(profile.label)
        self.tabs.addTab(widget, title)
        self.tabs.setTabToolTip(self.tabs.indexOf(widget), self._cwd)
        self.tabs.setCurrentWidget(widget)
        widget.focus_shell()
        return widget

    def ensure_terminal(self, *, automatic: bool = False) -> None:
        if automatic and self._user_closed:
            return
        if self.tabs.count() == 0:
            self.new_terminal()
        current = self.tabs.currentWidget()
        if isinstance(current, TerminalWidget):
            current.focus_shell()

    def kill_current(self) -> None:
        index = self.tabs.currentIndex()
        if index >= 0:
            self._close_tab(index)

    def has_focus(self) -> bool:
        focus = QApplication.focusWidget()
        return focus is not None and (focus is self or self.isAncestorOf(focus))

    def current_screen_text(self) -> str:
        widget = self.tabs.currentWidget()
        if isinstance(widget, TerminalWidget):
            return widget.screen_text()
        return ""

    def send_current(self, text: str) -> None:
        widget = self.tabs.currentWidget()
        if isinstance(widget, TerminalWidget):
            widget.send(text)

    def apply_theme(self) -> None:
        for index in range(self.tabs.count()):
            widget = self.tabs.widget(index)
            if isinstance(widget, TerminalWidget):
                widget.apply_theme()

    def shutdown(self) -> None:
        for index in range(self.tabs.count()):
            widget = self.tabs.widget(index)
            if isinstance(widget, TerminalWidget):
                widget.close_session()

    def _close_tab(self, index: int) -> None:
        widget = self.tabs.widget(index)
        last = self.tabs.count() == 1
        self.tabs.removeTab(index)
        if isinstance(widget, TerminalWidget):
            widget.close_session()
            widget.deleteLater()
        if last:
            self._user_closed = True

    def _selected_profile(self) -> ShellProfile | None:
        shell_id = self.shell_id()
        for profile in self._profiles:
            if profile.id == shell_id:
                return profile
        return self._profiles[0] if self._profiles else None

    def _unique_title(self, label: str) -> str:
        existing = {self.tabs.tabText(index) for index in range(self.tabs.count())}
        if label not in existing:
            return label
        number = 2
        while f"{label} ({number})" in existing:
            number += 1
        return f"{label} ({number})"

    def _refresh_cwd_label(self) -> None:
        self.cwd_label.setText(f"New terminals start in {self._cwd}")
        self.cwd_label.setToolTip(self._cwd)

    def _emit_shell(self) -> None:
        self.shell_changed.emit(self.shell_id())


def _key_text(event: QKeyEvent) -> str:
    key = event.key()
    mods = event.modifiers()
    ctrl = bool(mods & Qt.KeyboardModifier.ControlModifier)
    alt = bool(mods & Qt.KeyboardModifier.AltModifier)
    if key in (
        Qt.Key.Key_Shift,
        Qt.Key.Key_Control,
        Qt.Key.Key_Alt,
        Qt.Key.Key_Meta,
        Qt.Key.Key_CapsLock,
    ):
        return ""
    if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
        return "\r"
    if key == Qt.Key.Key_Backspace:
        return "\x08" if sys_windows() else "\x7f"
    if key == Qt.Key.Key_Tab:
        return "\t"
    if key == Qt.Key.Key_Escape:
        return "\x1b"
    if key == Qt.Key.Key_Up:
        return "\x1b[A"
    if key == Qt.Key.Key_Down:
        return "\x1b[B"
    if key == Qt.Key.Key_Right:
        return "\x1b[C"
    if key == Qt.Key.Key_Left:
        return "\x1b[D"
    if key == Qt.Key.Key_Home:
        return "\x1b[H"
    if key == Qt.Key.Key_End:
        return "\x1b[F"
    if key == Qt.Key.Key_Delete:
        return "\x1b[3~"
    if key == Qt.Key.Key_PageUp and not ctrl:
        return "\x1b[5~"
    if key == Qt.Key.Key_PageDown and not ctrl:
        return "\x1b[6~"
    text = event.text()
    if ctrl and not alt and text:
        char = text[-1]
        if "a" <= char.lower() <= "z":
            return chr(ord(char.lower()) & 0x1F)
    if text and not ctrl and not alt and text.isprintable():
        return text
    return ""


def _in_span(row: int, column: int, span: tuple[tuple[int, int], tuple[int, int]] | None) -> bool:
    if span is None:
        return False
    start, end = span
    if row < start[0] or row > end[0]:
        return False
    if start[0] == end[0]:
        return start[1] <= column <= end[1]
    if row == start[0]:
        return column >= start[1]
    if row == end[0]:
        return column <= end[1]
    return True


def sys_windows() -> bool:
    return sys.platform == "win32"
