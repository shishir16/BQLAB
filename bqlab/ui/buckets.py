"""Cloud Storage browser for buckets, folders, and parquet files."""

from __future__ import annotations

from collections.abc import Callable

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QBrush
from PyQt6.QtWidgets import (
    QApplication,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from bqlab.bq import format_exception
from bqlab.formatting import format_bytes
from bqlab.gcs import StorageService, gcs_uri
from bqlab.models import Connection
from bqlab.parquet import is_parquet_name
from bqlab.ui.icons import icon
from bqlab.ui.theme import qcolor

ROLE_KIND = Qt.ItemDataRole.UserRole
ROLE_BUCKET = Qt.ItemDataRole.UserRole + 1
ROLE_PATH = Qt.ItemDataRole.UserRole + 2
ROLE_CONN = Qt.ItemDataRole.UserRole + 3
ROLE_LOADED = Qt.ItemDataRole.UserRole + 4
ROLE_TOKEN = Qt.ItemDataRole.UserRole + 5


def _kind(item: QTreeWidgetItem | None) -> str:
    if item is None:
        return ""
    return str(item.data(0, ROLE_KIND) or "")


class BucketBrowser(QWidget):
    parquet_requested = pyqtSignal(str, str)
    staging_requested = pyqtSignal()
    connection_changed = pyqtSignal(str)

    def __init__(
        self,
        *,
        connections: Callable[[], list[Connection]],
        start_call: Callable,
        log: Callable[..., None],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._connections = connections
        self.start_call = start_call
        self.log = log
        self._generation = 0
        self._build()

    def _build(self) -> None:
        header = QLabel("Cloud Storage")
        header.setObjectName("panelHeader")
        self.connection_combo = QComboBox()
        self.connection_combo.setToolTip("The JSON key on this connection is also used to list buckets.")
        self.connection_combo.currentIndexChanged.connect(self._on_connection_changed)
        self.refresh_button = QPushButton("Refresh")
        self.refresh_button.setObjectName("secondary")
        self.refresh_button.clicked.connect(self.refresh_buckets)
        self.bucket_edit = QLineEdit()
        self.bucket_edit.setPlaceholderText("Bucket name")
        self.bucket_edit.returnPressed.connect(self.open_bucket)
        self.open_button = QPushButton("Open")
        self.open_button.setObjectName("secondary")
        self.open_button.clicked.connect(self.open_bucket)
        self.target = QLabel("Set a staging dataset before loading a parquet file.")
        self.target.setWordWrap(True)
        self.target.setObjectName("hint")
        self.staging_button = QPushButton("Staging dataset…")
        self.staging_button.setObjectName("secondary")
        self.staging_button.clicked.connect(self.staging_requested.emit)
        self.tree = QTreeWidget()
        self.tree.setObjectName("objectBrowser")
        self.tree.setHeaderHidden(True)
        self.tree.setAnimated(True)
        self.tree.setIndentation(16)
        self.tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._context_menu)
        self.tree.itemExpanded.connect(self._on_expanded)
        self.tree.itemDoubleClicked.connect(self._on_double_clicked)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(header)
        tools = QWidget()
        tools_layout = QVBoxLayout(tools)
        tools_layout.setContentsMargins(6, 6, 6, 6)
        tools_layout.setSpacing(6)
        tools_layout.addWidget(self.connection_combo)
        row = QHBoxLayout()
        row.addWidget(self.refresh_button)
        row.addWidget(self.bucket_edit, 1)
        row.addWidget(self.open_button)
        tools_layout.addLayout(row)
        tools_layout.addWidget(self.target)
        tools_layout.addWidget(self.staging_button)
        layout.addWidget(tools)
        layout.addWidget(self.tree, 1)
        self._show_hint("Choose a connection, then refresh, or open a bucket by name.")

    def selected_connection_id(self) -> str:
        return str(self.connection_combo.currentData() or "")

    def reload_connections(self) -> None:
        previous = self.selected_connection_id()
        self.connection_combo.blockSignals(True)
        self.connection_combo.clear()
        self.connection_combo.addItem("Select a connection", "")
        for conn in self._connections():
            self.connection_combo.addItem(f"{conn.name}  ·  {conn.project_id}", conn.id)
        index = self.connection_combo.findData(previous)
        self.connection_combo.setCurrentIndex(index if index >= 0 else 0)
        self.connection_combo.blockSignals(False)
        if self.selected_connection_id() != previous:
            self._generation += 1
            self._show_hint("Choose a connection, then refresh, or open a bucket by name.")

    def set_target(self, project: str, dataset: str, days: int, fallback_project: str) -> None:
        shown = project.strip() or fallback_project.strip() or "the connection project"
        if dataset.strip():
            self.target.setText(
                f"Loads into {shown}.{dataset.strip()} as bq_lab_YYYYMMDD_xxxxxx. "
                f"BigQuery deletes each table after {int(days)} days."
            )
        else:
            self.target.setText(
                "Set a staging dataset before loading a parquet file. "
                "BigQuery can delete those tables automatically."
            )

    def refresh_buckets(self) -> None:
        conn = self._selected_connection()
        if conn is None:
            self.log("Choose a connection before listing Cloud Storage buckets.", is_error=True)
            self._show_hint("Choose a connection, then refresh.")
            return
        generation = self._generation

        def work(conn: Connection = conn) -> tuple[list[str], bool]:
            return StorageService(conn).list_buckets()

        def ok(result: object) -> None:
            if generation != self._generation or not isinstance(result, tuple):
                return
            names, truncated = result
            self.tree.clear()
            if not names:
                self._show_hint("No buckets in this project. Type a bucket name and choose Open.")
            else:
                for name in names:
                    self._add_bucket(name, conn.id)
            if truncated:
                self.log("Showing the first 2,000 buckets.", is_error=True)
            else:
                count = len(names)
                noun = "bucket" if count == 1 else "buckets"
                self.log(f"Listed {count} {noun} in {conn.project_id}.")

        self.start_call(work, ok, lambda exc: self._show_error(generation, exc, listing=True))

    def open_bucket(self) -> None:
        conn = self._selected_connection()
        name = self.bucket_edit.text().strip().lower()
        if conn is None:
            self.log("Choose a connection before opening a bucket.", is_error=True)
            return
        if not name or any(char in name for char in " /\\"):
            self.log("Enter a bucket name without spaces or slashes.", is_error=True)
            return
        existing = self._find_bucket(name)
        if existing is not None:
            existing.setExpanded(True)
            self.tree.setCurrentItem(existing)
            return
        item = self._add_bucket(name, conn.id)
        self._remove_hints()
        item.setExpanded(True)
        self.tree.setCurrentItem(item)
        self.tree.scrollToItem(item)

    def _on_connection_changed(self, _index: int) -> None:
        self._generation += 1
        self._show_hint("Refresh to list buckets, or open a bucket by name.")
        self.connection_changed.emit(self.selected_connection_id())

    def _on_expanded(self, item: QTreeWidgetItem) -> None:
        if _kind(item) not in {"bucket", "folder"}:
            return
        if item.data(0, ROLE_LOADED):
            return
        self._load_item(item)

    def _on_double_clicked(self, item: QTreeWidgetItem, _column: int) -> None:
        kind = _kind(item)
        if kind == "file":
            if is_parquet_name(str(item.data(0, ROLE_PATH) or "")):
                self._emit_parquet(item)
            else:
                self.log("Only .parquet files can be loaded into BigQuery.", is_error=True)
            return
        if kind in {"bucket", "folder"}:
            item.setExpanded(True)

    def _context_menu(self, pos) -> None:
        item = self.tree.itemAt(pos)
        kind = _kind(item)
        if item is None or kind in {"", "hint", "error"}:
            return
        menu = QMenu(self)
        path = str(item.data(0, ROLE_PATH) or "")
        if kind == "file" and is_parquet_name(path):
            menu.addAction("Load into BigQuery and query", lambda item=item: self._emit_parquet(item))
        if kind in {"file", "folder", "bucket"}:
            menu.addAction("Copy gs:// path", lambda item=item: self._copy_uri(item))
        if kind in {"folder", "bucket"}:
            menu.addAction("Refresh", lambda item=item: self._reload_item(item))
        menu.exec(self.tree.viewport().mapToGlobal(pos))

    def _emit_parquet(self, item: QTreeWidgetItem) -> None:
        connection_id = str(item.data(0, ROLE_CONN) or "")
        bucket = str(item.data(0, ROLE_BUCKET) or "")
        path = str(item.data(0, ROLE_PATH) or "")
        if connection_id and bucket and path:
            self.parquet_requested.emit(connection_id, gcs_uri(bucket, path))

    def _copy_uri(self, item: QTreeWidgetItem) -> None:
        bucket = str(item.data(0, ROLE_BUCKET) or "")
        path = str(item.data(0, ROLE_PATH) or "")
        QApplication.clipboard().setText(gcs_uri(bucket, path))
        self.log(f"Copied {gcs_uri(bucket, path)}")

    def _reload_item(self, item: QTreeWidgetItem) -> None:
        item.setData(0, ROLE_LOADED, False)
        self._clear_children(item)
        self._load_item(item)

    def _load_item(self, item: QTreeWidgetItem) -> None:
        connection_id = str(item.data(0, ROLE_CONN) or "")
        conn = self._connection(connection_id)
        bucket = str(item.data(0, ROLE_BUCKET) or "")
        prefix = str(item.data(0, ROLE_PATH) or "")
        if conn is None or not bucket:
            return
        token = int(item.data(0, ROLE_TOKEN) or 0) + 1
        item.setData(0, ROLE_TOKEN, token)
        generation = self._generation

        def work(conn: Connection = conn, bucket: str = bucket, prefix: str = prefix):
            return StorageService(conn).list_folder(bucket, prefix)

        def ok(result: object, item: QTreeWidgetItem = item, token: int = token, generation: int = generation) -> None:
            if generation != self._generation or not _item_alive(item):
                return
            if item.data(0, ROLE_TOKEN) != token or not isinstance(result, tuple):
                return
            entries, truncated = result
            self._fill(item, entries, connection_id)
            if truncated:
                self.log("Showing the first 5,000 files in this folder.", is_error=True)

        def err(exc: object, item: QTreeWidgetItem = item, token: int = token, generation: int = generation) -> None:
            if generation != self._generation or not _item_alive(item) or item.data(0, ROLE_TOKEN) != token:
                return
            text = format_exception(exc) if isinstance(exc, BaseException) else str(exc)
            self._clear_children(item)
            error = QTreeWidgetItem(["Could not open this folder"])
            error.setData(0, ROLE_KIND, "error")
            error.setForeground(0, QBrush(qcolor("error")))
            error.setToolTip(0, text)
            item.addChild(error)
            item.setData(0, ROLE_LOADED, True)
            item.setExpanded(True)
            self.log(text, is_error=True)

        self.start_call(work, ok, err)

    def _fill(self, item: QTreeWidgetItem, entries, connection_id: str) -> None:
        self._clear_children(item)
        bucket = str(item.data(0, ROLE_BUCKET) or "")
        for entry in entries:
            child = QTreeWidgetItem([entry.display_name])
            parquet = entry.kind == "file" and is_parquet_name(entry.path)
            if entry.kind == "folder":
                child.setIcon(0, icon("folder"))
                child.setChildIndicatorPolicy(QTreeWidgetItem.ChildIndicatorPolicy.ShowIndicator)
            elif parquet:
                child.setIcon(0, icon("table"))
            else:
                child.setIcon(0, icon("other"))
            child.setData(0, ROLE_KIND, entry.kind)
            child.setData(0, ROLE_BUCKET, bucket)
            child.setData(0, ROLE_PATH, entry.path)
            child.setData(0, ROLE_CONN, connection_id)
            child.setData(0, ROLE_LOADED, False)
            child.setData(0, ROLE_TOKEN, 0)
            details = [gcs_uri(bucket, entry.path)]
            if entry.size is not None:
                details.append(format_bytes(entry.size))
            if entry.updated:
                details.append(entry.updated)
            if parquet:
                details.append("Double-click, or right-click, to load this file into BigQuery.")
            child.setToolTip(0, "\n".join(details))
            item.addChild(child)
        item.setData(0, ROLE_LOADED, True)
        if item.childCount() == 0:
            item.setChildIndicatorPolicy(QTreeWidgetItem.ChildIndicatorPolicy.DontShowIndicator)
        else:
            item.setExpanded(True)

    def _add_bucket(self, name: str, connection_id: str) -> QTreeWidgetItem:
        item = QTreeWidgetItem([name])
        item.setIcon(0, icon("dataset"))
        item.setData(0, ROLE_KIND, "bucket")
        item.setData(0, ROLE_BUCKET, name)
        item.setData(0, ROLE_PATH, "")
        item.setData(0, ROLE_CONN, connection_id)
        item.setData(0, ROLE_LOADED, False)
        item.setData(0, ROLE_TOKEN, 0)
        item.setToolTip(0, gcs_uri(name))
        item.setChildIndicatorPolicy(QTreeWidgetItem.ChildIndicatorPolicy.ShowIndicator)
        self.tree.addTopLevelItem(item)
        return item

    def _find_bucket(self, name: str) -> QTreeWidgetItem | None:
        for index in range(self.tree.topLevelItemCount()):
            item = self.tree.topLevelItem(index)
            if item is not None and _kind(item) == "bucket" and item.text(0) == name:
                return item
        return None

    def _show_hint(self, text: str) -> None:
        self.tree.clear()
        item = QTreeWidgetItem([text])
        item.setData(0, ROLE_KIND, "hint")
        item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsSelectable)
        item.setToolTip(0, text)
        self.tree.addTopLevelItem(item)

    def _show_error(self, generation: int, exc: object, *, listing: bool) -> None:
        if generation != self._generation:
            return
        text = format_exception(exc) if isinstance(exc, BaseException) else str(exc)
        if listing:
            self._show_hint("Buckets could not be listed. You can still open one by name.")
        self.log(text, is_error=True)

    def _remove_hints(self) -> None:
        for index in range(self.tree.topLevelItemCount() - 1, -1, -1):
            item = self.tree.topLevelItem(index)
            if item is not None and _kind(item) == "hint":
                self.tree.takeTopLevelItem(index)

    def _selected_connection(self) -> Connection | None:
        return self._connection(self.selected_connection_id())

    def _connection(self, connection_id: str) -> Connection | None:
        for conn in self._connections():
            if conn.id == connection_id:
                return conn
        return None

    @staticmethod
    def _clear_children(item: QTreeWidgetItem) -> None:
        while item.childCount():
            item.removeChild(item.child(0))


def _item_alive(item: QTreeWidgetItem) -> bool:
    try:
        item.text(0)
    except RuntimeError:
        return False
    return True
