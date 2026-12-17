"""SQL editor with line numbers, highlighting, and basic editing keys."""

from __future__ import annotations

import re

from PyQt6.QtCore import QRect, QRegularExpression, QSize, Qt, pyqtSignal
from PyQt6.QtGui import (
    QColor,
    QFont,
    QKeyEvent,
    QKeySequence,
    QPainter,
    QPaintEvent,
    QSyntaxHighlighter,
    QTextCharFormat,
    QTextCursor,
    QTextFormat,
)
from PyQt6.QtWidgets import QPlainTextEdit, QTextEdit, QWidget

from bqlab.ui.theme import mono_font, qcolor

_KEYWORDS = (
    "ALL", "AND", "ANY", "ARRAY", "AS", "ASC", "ASSERT", "BEGIN", "BETWEEN", "BY",
    "CASE", "CAST", "CLUSTER", "COLLATE", "CREATE", "CROSS", "CUBE", "CURRENT",
    "DECLARE", "DEFAULT", "DELETE", "DESC", "DISTINCT", "DROP", "ELSE", "END",
    "EXCEPT", "EXECUTE", "EXISTS", "FALSE", "FOLLOWING", "FOR", "FROM", "FULL",
    "GROUP", "GROUPING", "HAVING", "IF", "IGNORE", "IMMEDIATE", "IN", "INNER",
    "INSERT", "INTERSECT", "INTERVAL", "INTO", "IS", "JOIN", "LATERAL", "LEFT",
    "LIKE", "LIMIT", "LOOP", "MATCHED", "MATERIALIZED", "MERGE", "NOT", "NULL",
    "NULLS", "OFFSET", "ON", "OPTIONS", "OR", "ORDER", "OUTER", "OVER",
    "PARTITION", "PIVOT", "PRECEDING", "QUALIFY", "RANGE", "RECURSIVE", "REPLACE",
    "RESPECT", "RIGHT", "ROLLUP", "ROW", "ROWS", "SELECT", "SET", "STRUCT",
    "TABLE", "TEMP", "TEMPORARY", "THEN", "TRUE", "UNBOUNDED", "UNION", "UNNEST",
    "UNPIVOT", "UPDATE", "USING", "VALUES", "VIEW", "WHEN", "WHERE", "WHILE",
    "WINDOW", "WITH",
)
_FUNCTIONS = (
    "ABS", "ANY_VALUE", "APPROX_COUNT_DISTINCT", "ARRAY_AGG", "AVG", "COALESCE",
    "CONCAT", "COUNT", "CURRENT_DATE", "CURRENT_DATETIME", "CURRENT_TIMESTAMP",
    "DATE", "DATE_DIFF", "DATE_TRUNC", "DATETIME", "DATETIME_DIFF", "DENSE_RANK",
    "EXTRACT", "FARM_FINGERPRINT", "FIRST_VALUE", "FORMAT", "FORMAT_DATE",
    "GENERATE_ARRAY", "GENERATE_DATE_ARRAY", "GREATEST", "IF", "IFNULL",
    "JSON_EXTRACT", "JSON_QUERY", "JSON_VALUE", "LAG", "LAST_VALUE", "LEAD",
    "LEAST", "LENGTH", "LOWER", "MAX", "MIN", "NULLIF", "PARSE_DATE", "RANK",
    "REGEXP_CONTAINS", "REGEXP_EXTRACT", "REGEXP_REPLACE", "REPLACE", "ROUND",
    "ROW_NUMBER", "SAFE_CAST", "SAFE_DIVIDE", "SPLIT", "STRING_AGG", "SUBSTR",
    "SUM", "TIMESTAMP", "TIMESTAMP_DIFF", "TIMESTAMP_TRUNC", "TRIM", "UPPER",
)


def _format(color: str, bold: bool = False) -> QTextCharFormat:
    fmt = QTextCharFormat()
    fmt.setForeground(QColor(color))
    if bold:
        fmt.setFontWeight(QFont.Weight.Bold)
    return fmt


class SqlHighlighter(QSyntaxHighlighter):
    def __init__(self, document) -> None:
        super().__init__(document)
        self._load_colors()

    def refresh_theme(self) -> None:
        self._load_colors()
        self.rehighlight()

    def _load_colors(self) -> None:
        self._keyword = _format(qcolor("keyword").name(), bold=True)
        self._function = _format(qcolor("function").name())
        self._string = _format(qcolor("string").name())
        self._number = _format(qcolor("number").name())
        self._comment = _format(qcolor("comment").name())
        self._ident = _format(qcolor("ident").name())
        flags = QRegularExpression.PatternOption.CaseInsensitiveOption
        words = "|".join(_KEYWORDS)
        calls = "|".join(_FUNCTIONS)
        self._keyword_re = QRegularExpression(rf"\b(?:{words})\b", flags)
        self._function_re = QRegularExpression(rf"\b(?:{calls})\b(?=\s*\()", flags)
        self._number_re = QRegularExpression(r"\b\d+(?:\.\d+)?(?:[eE][+-]?\d+)?\b")

    def highlightBlock(self, text: str) -> None:  # noqa: N802 - Qt API
        state = self.previousBlockState()
        if state < 0:
            state = 0
        if not text:
            self.setCurrentBlockState(state if state in (1, 4, 5) else 0)
            return
        index = 0
        length = len(text)
        normal_start: int | None = 0 if state == 0 else None

        def flush(end: int) -> None:
            nonlocal normal_start
            if normal_start is not None and end > normal_start:
                self._format_code(text, normal_start, end)
            normal_start = None

        while index < length:
            if state == 1:
                end = text.find("*/", index)
                if end == -1:
                    self.setFormat(index, length - index, self._comment)
                    self.setCurrentBlockState(1)
                    return
                self.setFormat(index, end + 2 - index, self._comment)
                index = end + 2
                state = 0
                normal_start = index
                continue
            if state in (4, 5):
                token = "'''" if state == 4 else '"""'
                end = text.find(token, index)
                if end == -1:
                    self.setFormat(index, length - index, self._string)
                    self.setCurrentBlockState(state)
                    return
                self.setFormat(index, end + 3 - index, self._string)
                index = end + 3
                state = 0
                normal_start = index
                continue
            if text.startswith("--", index):
                flush(index)
                self.setFormat(index, length - index, self._comment)
                self.setCurrentBlockState(0)
                return
            if text.startswith("/*", index):
                flush(index)
                end = text.find("*/", index + 2)
                if end == -1:
                    self.setFormat(index, length - index, self._comment)
                    self.setCurrentBlockState(1)
                    return
                self.setFormat(index, end + 2 - index, self._comment)
                index = end + 2
                normal_start = index
                continue
            if text.startswith("'''", index) or text.startswith('"""', index):
                flush(index)
                token = text[index : index + 3]
                state = 4 if token[0] == "'" else 5
                end = text.find(token, index + 3)
                if end == -1:
                    self.setFormat(index, length - index, self._string)
                    self.setCurrentBlockState(state)
                    return
                self.setFormat(index, end + 3 - index, self._string)
                index = end + 3
                state = 0
                normal_start = index
                continue
            if text[index] in "'\"`":
                flush(index)
                quote = text[index]
                color = self._ident if quote == "`" else self._string
                end = _end_of_simple_string(text, index, quote)
                if end is None:
                    self.setFormat(index, length - index, color)
                    self.setCurrentBlockState(0)
                    return
                self.setFormat(index, end - index, color)
                index = end
                normal_start = index
                continue
            index += 1
        flush(length)
        self.setCurrentBlockState(0)

    def _format_code(self, text: str, start: int, end: int) -> None:
        segment = text[start:end]
        for regex, fmt in (
            (self._number_re, self._number),
            (self._keyword_re, self._keyword),
            (self._function_re, self._function),
        ):
            match = regex.globalMatch(segment)
            while match.hasNext():
                found = match.next()
                self.setFormat(start + found.capturedStart(), found.capturedLength(), fmt)


def _end_of_simple_string(text: str, index: int, quote: str) -> int | None:
    cursor = index + 1
    length = len(text)
    while cursor < length:
        if quote == "`" and text[cursor] == "\\" and cursor + 1 < length:
            cursor += 2
            continue
        if text[cursor] == quote:
            if quote != "`" and cursor + 1 < length and text[cursor + 1] == quote:
                cursor += 2
                continue
            return cursor + 1
        if text[cursor] == "\n":
            return None
        cursor += 1
    return None


class LineNumberArea(QWidget):
    def __init__(self, editor: SqlEditor) -> None:
        super().__init__(editor)
        self._editor = editor

    def sizeHint(self) -> QSize:  # noqa: N802 - Qt API
        return QSize(self._editor.line_number_width(), 0)

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802 - Qt API
        self._editor.paint_line_numbers(event)


class SqlEditor(QPlainTextEdit):
    run_statement = pyqtSignal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.sheet_title = "Query 1"
        self.connection_id = ""
        self.file_path = ""
        self.saved_text = ""
        self._error_line: int | None = None
        self._line_area = LineNumberArea(self)
        self._highlighter = SqlHighlighter(self.document())
        self.setFont(mono_font(12))
        self.setTabStopDistance(4 * self.fontMetrics().horizontalAdvance(" "))
        self.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.setPlaceholderText(
            "Write SQL here. Ctrl+Enter runs the current statement. F5 runs the whole script."
        )
        self.blockCountChanged.connect(self._update_margin)
        self.updateRequest.connect(self._update_line_area)
        self.cursorPositionChanged.connect(self._highlight_current_line)
        self.cursorPositionChanged.connect(self._line_area.update)
        self.textChanged.connect(self.clear_error_highlight)
        self._update_margin()
        self._highlight_current_line()

    def refresh_theme(self) -> None:
        self._highlighter.refresh_theme()
        self._highlight_current_line()
        self._line_area.update()
        self.viewport().update()

    def line_number_width(self) -> int:
        digits = max(2, len(str(max(1, self.blockCount()))))
        return 12 + self.fontMetrics().horizontalAdvance("9") * digits

    def paint_line_numbers(self, event: QPaintEvent) -> None:
        painter = QPainter(self._line_area)
        painter.fillRect(event.rect(), qcolor("gutter"))
        block = self.firstVisibleBlock()
        number = block.blockNumber()
        top = round(self.blockBoundingGeometry(block).translated(self.contentOffset()).top())
        bottom = top + round(self.blockBoundingRect(block).height())
        current = self.textCursor().blockNumber()
        while block.isValid() and top <= event.rect().bottom():
            if block.isVisible() and bottom >= event.rect().top():
                if self._error_line == number + 1:
                    painter.setPen(qcolor("error"))
                elif number == current:
                    painter.setPen(qcolor("gutter_current"))
                else:
                    painter.setPen(qcolor("gutter_text"))
                painter.drawText(
                    0,
                    top,
                    self._line_area.width() - 6,
                    self.fontMetrics().height(),
                    Qt.AlignmentFlag.AlignRight,
                    str(number + 1),
                )
            block = block.next()
            number += 1
            top = bottom
            bottom = top + round(self.blockBoundingRect(block).height())
        painter.end()

    def mark_error_line(self, line: int | None) -> None:
        if line is not None and line >= 1:
            block = self.document().findBlockByNumber(line - 1)
            if block.isValid():
                cursor = QTextCursor(block)
                self.setTextCursor(cursor)
                self.centerCursor()
            else:
                line = None
        self._error_line = line
        self._highlight_current_line()
        self._line_area.update()

    def clear_error_highlight(self) -> None:
        if self._error_line is None:
            return
        self._error_line = None
        self._highlight_current_line()
        self._line_area.update()

    def insert_snippet(self, text: str) -> None:
        self.textCursor().insertText(text)
        self.setFocus()

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802 - Qt API
        modifiers = event.modifiers()
        key = event.key()
        ctrl = bool(modifiers & Qt.KeyboardModifier.ControlModifier)
        if ctrl and key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.run_statement.emit()
            return
        if event.matches(QKeySequence("Ctrl+/")):
            self.toggle_comment()
            return
        if key in (Qt.Key.Key_Backtab,) or (
            key == Qt.Key.Key_Tab and modifiers & Qt.KeyboardModifier.ShiftModifier
        ):
            self._indent(outdent=True)
            return
        if key == Qt.Key.Key_Tab and not ctrl:
            self._indent(outdent=False)
            return
        super().keyPressEvent(event)

    def toggle_comment(self) -> None:
        cursor = self.textCursor()
        document = self.document()
        start = cursor.selectionStart()
        end = cursor.selectionEnd()
        first = document.findBlock(start).blockNumber()
        last = document.findBlock(max(start, end - 1)).blockNumber() if end != start else first
        blocks = [document.findBlockByNumber(number) for number in range(first, last + 1)]
        code = [block.text() for block in blocks if block.text().strip()]
        uncomment = bool(code) and all(re.match(r"\s*--", line) for line in code)
        edit = self.textCursor()
        edit.beginEditBlock()
        for block in blocks:
            text = block.text()
            ins = QTextCursor(block)
            ins.movePosition(QTextCursor.MoveOperation.StartOfBlock)
            if uncomment:
                match = re.match(r"^(\s*)--\s?", text)
                if match:
                    ins.movePosition(
                        QTextCursor.MoveOperation.Right,
                        QTextCursor.MoveMode.KeepAnchor,
                        len(match.group(0)),
                    )
                    ins.removeSelectedText()
            elif text.strip():
                ins.insertText("-- ")
        edit.endEditBlock()

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().resizeEvent(event)
        rect = self.contentsRect()
        self._line_area.setGeometry(QRect(rect.left(), rect.top(), self.line_number_width(), rect.height()))

    def _indent(self, outdent: bool) -> None:
        cursor = self.textCursor()
        if not cursor.hasSelection() and not outdent:
            cursor.insertText("    ")
            return
        document = self.document()
        start = cursor.selectionStart()
        end = cursor.selectionEnd()
        first = document.findBlock(start)
        last = document.findBlock(max(start, end - 1)) if end != start else first
        edit = self.textCursor()
        edit.beginEditBlock()
        block = first
        while True:
            text = block.text()
            ins = QTextCursor(block)
            ins.movePosition(QTextCursor.MoveOperation.StartOfBlock)
            if outdent:
                remove = 0
                if text.startswith("    "):
                    remove = 4
                elif text.startswith("\t"):
                    remove = 1
                elif text.startswith(" "):
                    remove = min(4, len(text) - len(text.lstrip(" ")))
                if remove:
                    ins.movePosition(
                        QTextCursor.MoveOperation.Right,
                        QTextCursor.MoveMode.KeepAnchor,
                        remove,
                    )
                    ins.removeSelectedText()
            else:
                ins.insertText("    ")
            if block == last:
                break
            block = block.next()
        edit.endEditBlock()

    def _update_margin(self, _count: int = 0) -> None:
        self.setViewportMargins(self.line_number_width(), 0, 0, 0)

    def _update_line_area(self, rect: QRect, dy: int) -> None:
        if dy:
            self._line_area.scroll(0, dy)
        else:
            self._line_area.update(0, rect.y(), self._line_area.width(), rect.height())
        if rect.contains(self.viewport().rect()):
            self._update_margin()

    def _highlight_current_line(self) -> None:
        selections = []
        extra = QTextEdit.ExtraSelection()
        fmt = QTextCharFormat()
        fmt.setProperty(QTextFormat.Property.FullWidthSelection, True)
        if self._error_line:
            block = self.document().findBlockByNumber(self._error_line - 1)
            if not block.isValid():
                self.setExtraSelections([])
                return
            fmt.setBackground(qcolor("error_line"))
            cursor = QTextCursor(block)
            cursor.clearSelection()
        else:
            fmt.setBackground(qcolor("line"))
            cursor = self.textCursor()
            cursor.clearSelection()
        extra.format = fmt
        extra.cursor = cursor
        selections.append(extra)
        self.setExtraSelections(selections)

