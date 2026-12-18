"""Query results, schema, messages, and history."""

from __future__ import annotations

import html
from datetime import datetime
from decimal import Decimal
from pathlib import Path

from PyQt6.QtCore import QModelIndex, Qt, QThread, pyqtSignal
from PyQt6.QtGui import QBrush, QFont, QKeySequence
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMenu,
    QMessageBox,
    QPushButton,
    QSplitter,
    QTabWidget,
    QTableView,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)
from PyQt6.QtGui import QTextCursor
from PyQt6.QtCore import QAbstractTableModel, QSortFilterProxyModel

from bqlab.bq import display_value
from bqlab.exporting import export_table
from bqlab.formatting import format_bytes, format_duration, type_label
from bqlab.models import ObjectSchema, QueryOutcome
from bqlab.sqltext import qualified_name
from bqlab.ui.export_dialog import ExportDialog
from bqlab.ui.terminal import TerminalPane
from bqlab.ui.theme import color, mono_font, qcolor


class ResultModel(QAbstractTableModel):
    def __init__(
        self,
        columns: list[str],
        types: list[str],
        rows: list[list[object]],
        row_offset: int = 0,
    ) -> None:
        super().__init__()
        self._columns = columns
        self._types = types
        self._rows = rows
        self._row_offset = max(0, int(row_offset))

    def rowCount(self, parent: QModelIndex | None = None) -> int:  # noqa: N802 - Qt API
        if parent is not None and parent.isValid():
            return 0
        return len(self._rows)

    def columnCount(self, parent: QModelIndex | None = None) -> int:  # noqa: N802 - Qt API
        if parent is not None and parent.isValid():
            return 0
        return len(self._columns)

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole):  # noqa: N802 - Qt API
        if not index.isValid():
            return None
        value = self._rows[index.row()][index.column()]
        if role == Qt.ItemDataRole.DisplayRole:
            return display_value(value)
        if role == Qt.ItemDataRole.UserRole:
            return value
        if role == Qt.ItemDataRole.ForegroundRole and value is None:
            return QBrush(qcolor("muted"))
        if role == Qt.ItemDataRole.FontRole and value is None:
            font = QFont()
            font.setItalic(True)
            return font
        if role == Qt.ItemDataRole.TextAlignmentRole and isinstance(value, (int, float, Decimal)) and not isinstance(value, bool):
            return Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        if role == Qt.ItemDataRole.ToolTipRole:
            text = display_value(value)
            if len(text) > 60:
                return text
        return None

    def headerData(self, section: int, orientation: Qt.Orientation, role: int = Qt.ItemDataRole.DisplayRole):  # noqa: N802
        if orientation == Qt.Orientation.Vertical and role == Qt.ItemDataRole.DisplayRole:
            return self._row_offset + section + 1
        if orientation == Qt.Orientation.Horizontal:
            if role == Qt.ItemDataRole.DisplayRole:
                return self._columns[section]
            if role == Qt.ItemDataRole.ToolTipRole:
                kind = self._types[section] if section < len(self._types) else ""
                name = self._columns[section]
                return f"{name}\n{kind}" if kind else name
        return super().headerData(section, orientation, role)


class ResultSortProxy(QSortFilterProxyModel):
    def lessThan(self, left: QModelIndex, right: QModelIndex) -> bool:  # noqa: N802 - Qt API
        model = self.sourceModel()
        left_value = model.data(left, Qt.ItemDataRole.UserRole)
        right_value = model.data(right, Qt.ItemDataRole.UserRole)
        if left_value is None and right_value is None:
            return False
        if left_value is None:
            return True
        if right_value is None:
            return False
        try:
            return left_value < right_value
        except TypeError:
            return str(left_value) < str(right_value)


class ResultView(QTableView):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAlternatingRowColors(True)
        self.setWordWrap(False)
        self.setSortingEnabled(True)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectItems)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.verticalHeader().setDefaultSectionSize(22)
        header = self.horizontalHeader()
        header.setStretchLastSection(True)
        header.setDefaultSectionSize(140)
        header.setSectionsMovable(True)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self._menu)
        self._proxy = ResultSortProxy(self)
        self.setModel(self._proxy)
        # Enabling sorting marks column 0 as descending before any click.
        # Leave the grid in query order until the user sorts a column.
        self.horizontalHeader().setSortIndicator(-1, Qt.SortOrder.AscendingOrder)

    def show_rows(
        self,
        columns: list[str],
        types: list[str],
        rows: list[list[object]],
        row_offset: int = 0,
    ) -> None:
        self.setSortingEnabled(False)
        self._proxy.setSourceModel(ResultModel(columns, types, rows, row_offset))
        self.setSortingEnabled(True)
        self.resizeColumnsToContents()
        header = self.horizontalHeader()
        for column in range(header.count()):
            width = header.sectionSize(column)
            header.resizeSection(column, max(80, min(width, 360)))
        last_number = max(0, int(row_offset)) + max(len(rows), 1)
        number_width = self.fontMetrics().horizontalAdvance(str(last_number)) + 18
        self.verticalHeader().setMinimumWidth(max(36, number_width))
        self.scrollToTop()

    def clear_rows(self) -> None:
        self.show_rows([], [], [])

    def exported_rows(self) -> tuple[list[str], list[list[object]]]:
        proxy = self._proxy
        source = proxy.sourceModel()
        if not isinstance(source, ResultModel) or source.columnCount() == 0:
            return [], []
        columns = [str(source.headerData(column, Qt.Orientation.Horizontal) or "") for column in range(source.columnCount())]
        rows: list[list[object]] = []
        for row in range(proxy.rowCount()):
            source_index = proxy.mapToSource(proxy.index(row, 0))
            rows.append(list(source._rows[source_index.row()]))
        return columns, rows

    def copy_selection(self, with_headers: bool) -> None:
        selection = self.selectionModel().selectedIndexes()
        if not selection:
            current = self.currentIndex()
            if not current.isValid():
                return
            selection = [current]
        rows = [index.row() for index in selection]
        cols = [index.column() for index in selection]
        selected = {(index.row(), index.column()) for index in selection}
        lines: list[str] = []
        if with_headers:
            headers = []
            for column in range(min(cols), max(cols) + 1):
                headers.append(str(self.model().headerData(column, Qt.Orientation.Horizontal) or ""))
            lines.append("\t".join(headers))
        for row in range(min(rows), max(rows) + 1):
            values = []
            for column in range(min(cols), max(cols) + 1):
                if (row, column) in selected:
                    data = self.model().data(self.model().index(row, column), Qt.ItemDataRole.DisplayRole)
                    values.append("" if data is None else str(data))
                else:
                    values.append("")
            lines.append("\t".join(values))
        from PyQt6.QtWidgets import QApplication

        QApplication.clipboard().setText("\n".join(lines))

    def keyPressEvent(self, event) -> None:  # noqa: N802 - Qt API
        if event.matches(QKeySequence.StandardKey.Copy):
            self.copy_selection(False)
            return
        super().keyPressEvent(event)

    def _menu(self, pos) -> None:
        menu = QMenu(self)
        menu.addAction("Copy", lambda: self.copy_selection(False))
        menu.addAction("Copy with headers", lambda: self.copy_selection(True))
        menu.exec(self.viewport().mapToGlobal(pos))


class SchemaPanel(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.header = QLabel("Select a table or view to inspect its schema.")
        self.header.setWordWrap(True)
        self.header.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Name", "Type", "Mode", "Description"])
        self.tree.setAlternatingRowColors(True)
        self.tree.setUniformRowHeights(True)
        header = self.tree.header()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self.definition = QTextEdit()
        self.definition.setReadOnly(True)
        self.definition.setFont(mono_font(11))
        self.definition.setPlaceholderText("Tables have no SQL definition. Views show their query here.")
        self.definition.setAcceptRichText(False)
        split = QSplitter(Qt.Orientation.Vertical)
        split.addWidget(self.tree)
        split.addWidget(self.definition)
        split.setSizes([320, 140])
        split.setChildrenCollapsible(False)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.addWidget(self.header)
        layout.addWidget(split, 1)

    def show_schema(self, schema: ObjectSchema) -> None:
        title = f"{type_label(schema.table_type)}  {qualified_name(schema.project, schema.dataset, schema.table)}"
        details: list[str] = []
        if schema.num_rows is not None:
            details.append(f"{schema.num_rows:,} rows")
        if schema.num_bytes is not None:
            details.append(format_bytes(schema.num_bytes))
        if schema.partitioning:
            details.append(schema.partitioning)
        if schema.clustering:
            details.append(f"Clustered by {schema.clustering}")
        if schema.created:
            details.append(f"Created {schema.created}")
        if schema.modified:
            details.append(f"Modified {schema.modified}")
        lines = [title]
        if details:
            lines.append(" · ".join(details))
        if schema.description:
            lines.append(schema.description)
        self.header.setText("\n".join(lines))
        self.tree.clear()
        self._add_fields(None, schema.fields)
        self.definition.setPlainText(schema.view_sql or "")

    def _add_fields(self, parent: QTreeWidgetItem | None, fields: list) -> None:
        for field in fields:
            item = QTreeWidgetItem([field.name, field.field_type, field.mode, field.description])
            if field.description:
                item.setToolTip(3, field.description)
            if parent is None:
                self.tree.addTopLevelItem(item)
            else:
                parent.addChild(item)
            if field.fields:
                self._add_fields(item, field.fields)


class MessageLog(QTextEdit):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setReadOnly(True)
        self.setFont(mono_font(10))
        self.setAcceptRichText(True)
        self._entries: list[tuple[str, str, bool]] = []

    def add(self, text: str, is_error: bool = False) -> None:
        self._entries.append((datetime.now().strftime("%H:%M:%S"), text, is_error))
        del self._entries[:-800]
        self._render()

    def clear(self) -> None:  # noqa: N802 - Qt API
        self._entries.clear()
        super().clear()

    def refresh_theme(self) -> None:
        self._render()

    def _render(self) -> None:
        body = color("text")
        problem = color("error")
        stamp = color("muted")
        chunks = []
        for timestamp, text, is_error in self._entries:
            safe = html.escape(text).replace("\n", "<br>")
            ink = problem if is_error else body
            chunks.append(
                f'<span style="color:{stamp}">[{timestamp}]</span> '
                f'<span style="color:{ink}">{safe}</span>'
            )
        self.setHtml("<br>".join(chunks))
        self.moveCursor(QTextCursor.MoveOperation.End)


class HistoryPanel(QWidget):
    open_requested = pyqtSignal(str, str)
    changed = pyqtSignal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._records: list[dict] = []
        self.table = QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels(["Time", "Connection", "Status", "Rows", "Duration", "Processed", "SQL"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().setVisible(False)
        self.table.setWordWrap(False)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.itemDoubleClicked.connect(lambda _item: self._open_current())
        open_button = QPushButton("Open in worksheet")
        open_button.setObjectName("secondary")
        open_button.clicked.connect(self._open_current)
        clear_button = QPushButton("Clear history")
        clear_button.setObjectName("secondary")
        clear_button.clicked.connect(self._clear)
        row = QHBoxLayout()
        row.addWidget(open_button)
        row.addWidget(clear_button)
        row.addStretch(1)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.addLayout(row)
        layout.addWidget(self.table, 1)

    def set_records(self, records: list[dict]) -> None:
        self._records = [dict(record) for record in records][:100]
        self._rebuild()

    def records(self) -> list[dict]:
        return [dict(record) for record in self._records]

    def add_record(self, record: dict) -> None:
        self._records.insert(0, dict(record))
        del self._records[100:]
        self._rebuild()
        self.changed.emit()

    def _clear(self) -> None:
        if not self._records:
            return
        answer = QMessageBox.question(
            self,
            "Clear history",
            "Remove the saved query history?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        self._records.clear()
        self._rebuild()
        self.changed.emit()

    def _open_current(self) -> None:
        row = self.table.currentRow()
        if row < 0 or row >= len(self._records):
            return
        record = self._records[row]
        self.open_requested.emit(str(record.get("connection_id") or ""), str(record.get("sql") or ""))

    def refresh_theme(self) -> None:
        self._rebuild()

    def _rebuild(self) -> None:
        self.table.setRowCount(len(self._records))
        for row, record in enumerate(self._records):
            status = str(record.get("status") or ("OK" if record.get("ok") else "Failed"))
            rows = _history_rows(record)
            elapsed = record.get("elapsed_ms")
            duration = format_duration(int(elapsed)) if isinstance(elapsed, int) else "—"
            processed = record.get("bytes_processed")
            processed_text = format_bytes(int(processed)) if isinstance(processed, int) else "—"
            sql = str(record.get("sql") or "")
            snippet = " ".join(sql.split())
            if len(snippet) > 180:
                snippet = snippet[:180] + "…"
            values = [
                str(record.get("at") or ""),
                str(record.get("connection_name") or ""),
                status,
                rows,
                duration,
                processed_text,
                snippet,
            ]
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                if column == 0:
                    item.setData(Qt.ItemDataRole.UserRole, str(record.get("connection_id") or ""))
                if column == 6:
                    item.setToolTip(sql)
                    item.setData(Qt.ItemDataRole.UserRole, sql)
                if status != "OK":
                    item.setForeground(qcolor("error" if status == "Failed" else "warn"))
                self.table.setItem(row, column, item)


class _ExportThread(QThread):
    succeeded = pyqtSignal(str, int)
    failed = pyqtSignal(str)

    def __init__(self, path: str, kind: str, columns: list[str], rows: list[list[object]]) -> None:
        super().__init__()
        self._path = path
        self._kind = kind
        self._columns = columns
        self._rows = rows

    def run(self) -> None:
        try:
            export_table(self._path, self._kind, self._columns, self._rows)
        except Exception as exc:
            self.failed.emit(str(exc))
            return
        self.succeeded.emit(self._path, len(self._rows))


class BottomPane(QWidget):
    history_open_requested = pyqtSignal(str, str)
    history_changed = pyqtSignal()
    export_directory_changed = pyqtSignal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.tabs = QTabWidget()
        self.banner = QLabel("Run a statement with Ctrl+Enter. F5 runs the whole script.")
        self.banner.setObjectName("bannerIdle")
        self.banner.setWordWrap(True)
        self.banner.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.results = ResultView()
        export_button = QPushButton("Export…")
        export_button.setObjectName("secondary")
        export_button.setToolTip("Save the grid as CSV, Excel, JSON, tab- or pipe-delimited text, or Parquet")
        export_button.clicked.connect(self.export_results)
        copy_button = QPushButton("Copy")
        copy_button.setObjectName("secondary")
        copy_button.clicked.connect(lambda: self.results.copy_selection(False))
        self._export_button = export_button
        self._copy_button = copy_button
        self._export_dir = str(Path.home())
        button_row = QHBoxLayout()
        button_row.addWidget(export_button)
        button_row.addWidget(copy_button)
        button_row.addStretch(1)
        results_page = QWidget()
        results_layout = QVBoxLayout(results_page)
        results_layout.setContentsMargins(6, 6, 6, 6)
        results_layout.addLayout(button_row)
        results_layout.addWidget(self.banner)
        results_layout.addWidget(self.results, 1)

        self.schema = SchemaPanel()
        self.messages = MessageLog()
        clear_messages = QPushButton("Clear")
        clear_messages.setObjectName("secondary")
        clear_messages.clicked.connect(self.messages.clear)
        messages_page = QWidget()
        messages_layout = QVBoxLayout(messages_page)
        messages_layout.setContentsMargins(6, 6, 6, 6)
        messages_layout.addWidget(clear_messages, 0, Qt.AlignmentFlag.AlignLeft)
        messages_layout.addWidget(self.messages, 1)

        self.history = HistoryPanel()
        self.history.open_requested.connect(self.history_open_requested)
        self.history.changed.connect(self.history_changed)
        self.terminal = TerminalPane()
        self._export_thread: _ExportThread | None = None

        self.tabs.addTab(results_page, "Results")
        self.tabs.addTab(self.schema, "Schema")
        self.tabs.addTab(messages_page, "Messages")
        self.tabs.addTab(self.history, "History")
        self.tabs.addTab(self.terminal, "Terminal")
        self.tabs.currentChanged.connect(self._on_tab_changed)
        self._results_page = results_page
        self._messages_page = messages_page
        self._schema_page = self.schema
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.tabs)
        self._set_export_enabled(False)

    def log(self, message: str, is_error: bool = False) -> None:
        self.messages.add(message, is_error)

    def focus_messages(self) -> None:
        self.tabs.setCurrentWidget(self._messages_page)

    def show_result(self, outcome: QueryOutcome) -> None:
        if outcome.columns:
            self.results.show_rows(outcome.columns, outcome.column_types, outcome.rows)
            self._set_export_enabled(True)
        else:
            self.results.clear_rows()
            self._set_export_enabled(False)
        tone = "Warn" if outcome.truncated or outcome.cancelled else "Ok"
        self._set_banner(outcome.summary, tone)
        self.log(outcome.summary)
        self.tabs.setCurrentWidget(self._results_page)

    def show_error(self, message: str) -> None:
        self._set_banner("Query failed. The message is in the Messages tab.", "Error")
        self.log(message, is_error=True)
        self.tabs.setCurrentWidget(self._messages_page)

    def show_cancelled(self) -> None:
        self._set_banner("Query cancelled.", "Warn")
        self.log("Query cancelled.")
        self.tabs.setCurrentWidget(self._results_page)

    def show_schema(self, schema: ObjectSchema, switch: bool) -> None:
        self.schema.show_schema(schema)
        if switch:
            self.tabs.setCurrentWidget(self._schema_page)

    def set_history(self, records: list[dict]) -> None:
        self.history.set_records(records)

    def history_records(self) -> list[dict]:
        return self.history.records()

    def add_history(self, record: dict) -> None:
        self.history.add_record(record)

    def _set_banner(self, text: str, tone: str) -> None:
        self.banner.setText(text)
        self.banner.setObjectName(f"banner{tone}")
        self.banner.style().unpolish(self.banner)
        self.banner.style().polish(self.banner)

    def _set_export_enabled(self, enabled: bool) -> None:
        self._export_button.setEnabled(enabled)
        self._copy_button.setEnabled(enabled)

    def set_export_directory(self, path: str) -> None:
        if path:
            self._export_dir = path

    def focus_terminal(self) -> None:
        self.tabs.setCurrentWidget(self.terminal)
        self.terminal.ensure_terminal()

    def shutdown(self) -> None:
        self.terminal.shutdown()
        thread = self._export_thread
        if thread is not None and thread.isRunning():
            thread.wait(15000)

    def export_results(self) -> None:
        columns, rows = self.results.exported_rows()
        if not columns:
            QMessageBox.information(self, "Export results", "Run a query that returns columns before exporting.")
            return
        if self._export_thread is not None and self._export_thread.isRunning():
            self.log("An export is already running.")
            return
        dialog = ExportDialog(self._export_dir, len(rows), self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        path, kind = dialog.choice()
        if not path:
            return
        self._export_button.setEnabled(False)
        self.log(f"Exporting {len(rows):,} rows to {path}")
        thread = _ExportThread(path, kind, columns, rows)
        self._export_thread = thread
        thread.succeeded.connect(self._export_finished)
        thread.failed.connect(self._export_failed)
        thread.finished.connect(thread.deleteLater)
        thread.start()

    def _export_finished(self, path: str, count: int) -> None:
        self._export_dir = str(Path(path).parent)
        self.export_directory_changed.emit(self._export_dir)
        self._set_export_enabled(True)
        self.log(f"Exported {count:,} rows to {path}")

    def _export_failed(self, message: str) -> None:
        self._set_export_enabled(True)
        self.log(f"Export failed. {message}", is_error=True)
        QMessageBox.critical(self, "Export results", message)

    def refresh_theme(self) -> None:
        self.messages.refresh_theme()
        self.history.refresh_theme()
        self.results.viewport().update()
        self.terminal.apply_theme()
        style = self.banner.style()
        style.unpolish(self.banner)
        style.polish(self.banner)
        self.banner.update()

    def _on_tab_changed(self, index: int) -> None:
        if self.tabs.widget(index) is self.terminal:
            self.terminal.ensure_terminal(automatic=True)


def _history_rows(record: dict) -> str:
    count = record.get("row_count")
    if not isinstance(count, int):
        return "—"
    total = record.get("total_rows")
    if isinstance(total, int) and total != count:
        return f"{count:,} / {total:,}"
    return f"{count:,}"
