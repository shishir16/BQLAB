"""Connection and object browser."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from urllib.parse import quote

from PyQt6.QtCore import QEvent, QObject, QSize, Qt, QUrl, pyqtSignal
from PyQt6.QtGui import QBrush, QDesktopServices, QKeyEvent
from PyQt6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from bqlab.bq import format_exception
from bqlab.models import Connection, DatasetInfo, ObjectSchema, TableInfo
from bqlab.sqltext import qualified_name, quote_if_needed, select_star
from bqlab.ui.icons import icon, icon_for_table_type
from bqlab.ui.theme import qcolor

ROLE_KIND = Qt.ItemDataRole.UserRole
ROLE_CONN = Qt.ItemDataRole.UserRole + 1
ROLE_PROJECT = Qt.ItemDataRole.UserRole + 2
ROLE_DATASET = Qt.ItemDataRole.UserRole + 3
ROLE_NAME = Qt.ItemDataRole.UserRole + 4
ROLE_TYPE = Qt.ItemDataRole.UserRole + 5
ROLE_LOADED = Qt.ItemDataRole.UserRole + 6
ROLE_LOADING = Qt.ItemDataRole.UserRole + 7
ROLE_TOKEN = Qt.ItemDataRole.UserRole + 8

_GROUP_ORDER = (
    ("Tables", {"TABLE", "CLONE"}),
    ("Views", {"VIEW"}),
    ("Materialized views", {"MATERIALIZED_VIEW"}),
    ("External tables", {"EXTERNAL"}),
    ("Snapshots", {"SNAPSHOT"}),
)


def connection_tooltip(conn: Connection) -> str:
    location = conn.location or "default"
    return f"Project: {conn.project_id}\nLocation: {location}\nKey file: {conn.key_file}"


def _kind(item: QTreeWidgetItem | None) -> str:
    if item is None:
        return ""
    return str(item.data(0, ROLE_KIND) or "")


class ObjectBrowser(QWidget):
    schema_requested = pyqtSignal(object, bool)
    query_requested = pyqtSignal(str, str)
    insert_text_requested = pyqtSignal(str)
    edit_connection_requested = pyqtSignal(str)
    remove_connection_requested = pyqtSignal(str)
    disconnect_requested = pyqtSignal(str)
    connect_requested = pyqtSignal(str)
    new_connection_requested = pyqtSignal()

    def __init__(
        self,
        *,
        get_service: Callable[[str], object | None],
        start_call: Callable,
        fetch_limit: Callable[[], int],
        log: Callable[..., None],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.get_service = get_service
        self.start_call = start_call
        self.fetch_limit = fetch_limit
        self.log = log
        self._schemas: dict[tuple[str, str, str, str], ObjectSchema] = {}
        self._schema_switch: dict[str, bool] = {}
        self._build()

    def _build(self) -> None:
        header = QLabel("Connections")
        header.setObjectName("panelHeader")
        self.filter = QLineEdit()
        self.filter.setPlaceholderText("Filter loaded objects")
        self.filter.setClearButtonEnabled(True)
        self.filter.textChanged.connect(self.apply_filter)
        self.tree = QTreeWidget()
        self.tree.setObjectName("objectBrowser")
        self.tree.setHeaderHidden(True)
        self.tree.setAnimated(True)
        self.tree.setIndentation(18)
        self.tree.setIconSize(QSize(16, 16))
        self.tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._context_menu)
        self.tree.itemExpanded.connect(self._on_expanded)
        self.tree.itemDoubleClicked.connect(self._on_double_clicked)
        self.tree.installEventFilter(self)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(header)
        filter_host = QWidget()
        filter_row = QHBoxLayout(filter_host)
        filter_row.setContentsMargins(6, 6, 6, 6)
        filter_row.addWidget(self.filter)
        layout.addWidget(filter_host)
        layout.addWidget(self.tree, 1)
        self._ensure_empty_hint()

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802 - Qt API
        if watched is self.tree and event.type() == QEvent.Type.KeyPress and isinstance(event, QKeyEvent):
            if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                item = self.tree.currentItem()
                if item is not None:
                    self._activate_keyboard(item)
                    return True
        return super().eventFilter(watched, event)

    def add_connection(self, conn: Connection, connected: bool = False) -> None:
        self._remove_empty_hint()
        item = QTreeWidgetItem([conn.name])
        item.setData(0, ROLE_KIND, "connection")
        item.setData(0, ROLE_CONN, conn.id)
        item.setData(0, ROLE_PROJECT, conn.project_id)
        item.setData(0, ROLE_NAME, conn.name)
        item.setIcon(0, icon("connection"))
        item.setToolTip(0, connection_tooltip(conn))
        self._set_placeholder(item, "…")
        item.setData(0, ROLE_LOADED, False)
        item.setData(0, ROLE_LOADING, False)
        self.tree.addTopLevelItem(item)
        if connected:
            self.mark_connected(conn.id, True)

    def update_connection(self, conn: Connection) -> None:
        item = self._connection_item(conn.id)
        if item is None:
            self.add_connection(conn)
            return
        item.setText(0, conn.name)
        item.setData(0, ROLE_PROJECT, conn.project_id)
        item.setData(0, ROLE_NAME, conn.name)
        item.setToolTip(0, connection_tooltip(conn))
        self.mark_connected(conn.id, False)

    def remove_connection(self, connection_id: str) -> None:
        item = self._connection_item(connection_id)
        if item is not None:
            index = self.tree.indexOfTopLevelItem(item)
            if index >= 0:
                self.tree.takeTopLevelItem(index)
        self._drop_schemas_for(connection_id)
        self._ensure_empty_hint()

    def mark_connected(self, connection_id: str, connected: bool) -> None:
        item = self._connection_item(connection_id)
        if item is None:
            return
        font = item.font(0)
        font.setBold(bool(connected))
        item.setFont(0, font)
        if not connected:
            self._drop_schemas_for(connection_id)
            self.tree.blockSignals(True)
            item.setExpanded(False)
            item.takeChildren()
            self._set_placeholder(item, "…")
            item.setData(0, ROLE_LOADED, False)
            item.setData(0, ROLE_LOADING, False)
            item.setData(0, ROLE_TOKEN, "")
            self.tree.blockSignals(False)

    def expand_and_load(self, connection_id: str) -> None:
        item = self._connection_item(connection_id)
        if item is None:
            return
        self.tree.blockSignals(True)
        item.setExpanded(True)
        self.tree.blockSignals(False)
        if not item.data(0, ROLE_LOADED) and not item.data(0, ROLE_LOADING):
            self._begin_load(item)

    def selected_connection_id(self) -> str:
        item = self.tree.currentItem()
        while item is not None:
            connection_id = item.data(0, ROLE_CONN)
            if connection_id:
                return str(connection_id)
            item = item.parent()
        return ""

    def refresh_current(self) -> None:
        item = self.tree.currentItem()
        if item is None:
            return
        self._refresh_item(item)

    def refresh_connection(self, connection_id: str) -> None:
        item = self._connection_item(connection_id)
        if item is not None:
            self._refresh_item(item)

    def apply_filter(self, text: str | None = None) -> None:
        needle = (self.filter.text() if text is None else text).casefold().strip()

        def show_all(item: QTreeWidgetItem) -> None:
            item.setHidden(False)
            for index in range(item.childCount()):
                show_all(item.child(index))

        def visit(item: QTreeWidgetItem) -> bool:
            if not needle:
                show_all(item)
                return True
            kind = _kind(item)
            if kind == "placeholder":
                item.setHidden(True)
                return False
            self_match = needle in item.text(0).casefold()
            if self_match and kind != "error":
                show_all(item)
                return True
            child_match = False
            for index in range(item.childCount()):
                if visit(item.child(index)):
                    child_match = True
            item.setHidden(not child_match)
            if child_match and item.data(0, ROLE_LOADED):
                self.tree.blockSignals(True)
                item.setExpanded(True)
                self.tree.blockSignals(False)
            return child_match

        for index in range(self.tree.topLevelItemCount()):
            visit(self.tree.topLevelItem(index))

    def _on_expanded(self, item: QTreeWidgetItem) -> None:
        if _kind(item) in {"placeholder", "info", "error", "folder", "column"}:
            return
        if item.data(0, ROLE_LOADED) or item.data(0, ROLE_LOADING):
            return
        self._begin_load(item)

    def _on_double_clicked(self, item: QTreeWidgetItem, _column: int) -> None:
        kind = _kind(item)
        if kind == "table":
            self._request_schema(item, switch=True)
        elif kind == "column" and item.childCount() == 0:
            self.insert_text_requested.emit(quote_if_needed(str(item.data(0, ROLE_NAME) or "")))
        elif kind == "info" and item.parent() is None:
            self.new_connection_requested.emit()
        elif kind == "error" and item.parent() is not None:
            self._refresh_item(item.parent())

    def _activate_keyboard(self, item: QTreeWidgetItem) -> None:
        kind = _kind(item)
        if kind == "table":
            self._request_schema(item, switch=True)
            if not item.isExpanded():
                item.setExpanded(True)
            return
        if kind == "column" and item.childCount() == 0:
            self.insert_text_requested.emit(quote_if_needed(str(item.data(0, ROLE_NAME) or "")))
            return
        if kind == "error" and item.parent() is not None:
            self._refresh_item(item.parent())
            return
        if kind == "info" and item.parent() is None:
            self.new_connection_requested.emit()
            return
        item.setExpanded(not item.isExpanded())

    def _begin_load(self, item: QTreeWidgetItem, want_schema: bool = False) -> None:
        kind = _kind(item)
        if kind not in {"connection", "dataset", "table"}:
            return
        if item.data(0, ROLE_LOADING):
            token = item.data(0, ROLE_TOKEN)
            if want_schema and token:
                self._schema_switch[str(token)] = True
            return
        connection_id = str(item.data(0, ROLE_CONN) or "")
        service = self.get_service(connection_id)
        if service is None:
            self._set_placeholder(item, "Connecting…")
            self.connect_requested.emit(connection_id)
            return
        token = uuid.uuid4().hex
        item.setData(0, ROLE_TOKEN, token)
        item.setData(0, ROLE_LOADING, True)
        item.setData(0, ROLE_LOADED, False)
        if want_schema:
            self._schema_switch[token] = True
        if kind == "table":
            self._schemas.pop(self._schema_key(item), None)
        item.takeChildren()
        self._set_placeholder(item, "Loading…")
        if kind == "connection":
            work = lambda service=service: service.list_datasets()
            expected = "connection"
        elif kind == "dataset":
            dataset_id = str(item.data(0, ROLE_DATASET) or item.data(0, ROLE_NAME) or "")
            work = lambda service=service, dataset_id=dataset_id: service.list_tables(dataset_id)
            expected = "dataset"
        else:
            dataset_id = str(item.data(0, ROLE_DATASET) or "")
            table_id = str(item.data(0, ROLE_NAME) or "")
            work = lambda service=service, dataset_id=dataset_id, table_id=table_id: service.get_object(
                dataset_id, table_id
            )
            expected = "table"
        thread = self.start_call(
            work,
            lambda result, token=token, expected=expected: self._loaded(token, expected, result),
            lambda exc, token=token: self._failed(token, exc),
        )
        if thread is None:
            item.setData(0, ROLE_LOADING, False)

    def _loaded(self, token: str, expected: str, result: object) -> None:
        item = self._find_token(token)
        if item is None or item.data(0, ROLE_TOKEN) != token or _kind(item) != expected:
            return
        try:
            if expected == "connection":
                self._fill_datasets(item, result)  # type: ignore[arg-type]
            elif expected == "dataset":
                self._fill_tables(item, result)  # type: ignore[arg-type]
            else:
                self._fill_columns(item, result)  # type: ignore[arg-type]
        except Exception as exc:
            self._failed(token, exc)

    def _failed(self, token: str, exc: object) -> None:
        self._schema_switch.pop(token, None)
        message = format_exception(exc) if isinstance(exc, BaseException) else str(exc)
        item = self._find_token(token)
        if item is not None and item.data(0, ROLE_TOKEN) == token:
            item.takeChildren()
            error = QTreeWidgetItem([message.splitlines()[0][:180]])
            error.setData(0, ROLE_KIND, "error")
            error.setToolTip(0, message)
            error.setForeground(0, QBrush(qcolor("error")))
            item.addChild(error)
            item.setData(0, ROLE_LOADING, False)
            item.setData(0, ROLE_LOADED, False)
        self.log(message, True)

    def _fill_datasets(self, item: QTreeWidgetItem, datasets: list[DatasetInfo]) -> None:
        item.takeChildren()
        if not datasets:
            empty = QTreeWidgetItem(["(no datasets)"])
            empty.setData(0, ROLE_KIND, "info")
            item.addChild(empty)
        else:
            connection_id = item.data(0, ROLE_CONN)
            for dataset in datasets:
                child = QTreeWidgetItem([dataset.dataset_id])
                child.setData(0, ROLE_KIND, "dataset")
                child.setData(0, ROLE_CONN, connection_id)
                child.setData(0, ROLE_PROJECT, dataset.project)
                child.setData(0, ROLE_DATASET, dataset.dataset_id)
                child.setData(0, ROLE_NAME, dataset.dataset_id)
                child.setIcon(0, icon("dataset"))
                child.setToolTip(0, qualified_name(dataset.project, dataset.dataset_id))
                self._set_placeholder(child, "…")
                child.setData(0, ROLE_LOADED, False)
                child.setData(0, ROLE_LOADING, False)
                item.addChild(child)
        item.setData(0, ROLE_LOADED, True)
        item.setData(0, ROLE_LOADING, False)
        self.apply_filter()

    def _fill_tables(self, item: QTreeWidgetItem, tables: list[TableInfo]) -> None:
        item.takeChildren()
        connection_id = item.data(0, ROLE_CONN)
        project = str(item.data(0, ROLE_PROJECT) or "")
        dataset = str(item.data(0, ROLE_DATASET) or item.data(0, ROLE_NAME) or "")
        buckets: dict[str, list[TableInfo]] = {title: [] for title, _kinds in _GROUP_ORDER}
        other: list[TableInfo] = []
        for table in tables:
            placed = False
            for title, kinds in _GROUP_ORDER:
                if table.table_type in kinds:
                    buckets[title].append(table)
                    placed = True
                    break
            if not placed:
                other.append(table)
        if not tables:
            empty = QTreeWidgetItem(["(empty dataset)"])
            empty.setData(0, ROLE_KIND, "info")
            item.addChild(empty)
        else:
            for title, _kinds in _GROUP_ORDER:
                self._add_group(item, title, buckets[title], connection_id, project, dataset)
            self._add_group(item, "Other", other, connection_id, project, dataset)
        item.setData(0, ROLE_LOADED, True)
        item.setData(0, ROLE_LOADING, False)
        self.apply_filter()

    def _add_group(
        self,
        parent: QTreeWidgetItem,
        title: str,
        members: list[TableInfo],
        connection_id: object,
        project: str,
        dataset: str,
    ) -> None:
        if not members:
            return
        folder = QTreeWidgetItem([f"{title} ({len(members)})"])
        folder.setData(0, ROLE_KIND, "folder")
        folder.setData(0, ROLE_CONN, connection_id)
        folder.setData(0, ROLE_PROJECT, project)
        folder.setData(0, ROLE_DATASET, dataset)
        folder.setData(0, ROLE_LOADED, True)
        folder.setIcon(0, icon("folder"))
        for table in sorted(members, key=lambda entry: entry.table_id.casefold()):
            folder.addChild(self._make_table_item(table, connection_id, project, dataset))
        parent.addChild(folder)
        folder.setExpanded(True)

    def _make_table_item(
        self,
        table: TableInfo,
        connection_id: object,
        project: str,
        dataset: str,
    ) -> QTreeWidgetItem:
        child = QTreeWidgetItem([table.table_id])
        child.setData(0, ROLE_KIND, "table")
        child.setData(0, ROLE_CONN, connection_id)
        child.setData(0, ROLE_PROJECT, project)
        child.setData(0, ROLE_DATASET, dataset)
        child.setData(0, ROLE_NAME, table.table_id)
        child.setData(0, ROLE_TYPE, table.table_type)
        child.setIcon(0, icon_for_table_type(table.table_type))
        child.setToolTip(0, f"{table.table_type}\n{qualified_name(project, dataset, table.table_id)}")
        self._set_placeholder(child, "…")
        child.setData(0, ROLE_LOADED, False)
        child.setData(0, ROLE_LOADING, False)
        return child

    def _fill_columns(self, item: QTreeWidgetItem, schema: ObjectSchema) -> None:
        item.takeChildren()
        self._add_fields(item, schema.fields, item.data(0, ROLE_CONN))
        if item.childCount() == 0:
            empty = QTreeWidgetItem(["(no columns)"])
            empty.setData(0, ROLE_KIND, "info")
            item.addChild(empty)
        item.setData(0, ROLE_LOADED, True)
        item.setData(0, ROLE_LOADING, False)
        item.setToolTip(
            0,
            f"{schema.table_type}\n{qualified_name(schema.project, schema.dataset, schema.table)}\n"
            f"{len(schema.fields)} fields",
        )
        self._schemas[self._schema_key(item)] = schema
        token = str(item.data(0, ROLE_TOKEN) or "")
        switch = self._schema_switch.pop(token, False)
        self.schema_requested.emit(schema, switch)
        self.apply_filter()

    def _add_fields(self, parent: QTreeWidgetItem, fields: list, connection_id: object) -> None:
        for field in fields:
            label = field.name
            child = QTreeWidgetItem([label])
            child.setData(0, ROLE_KIND, "column")
            child.setData(0, ROLE_CONN, connection_id)
            child.setData(0, ROLE_NAME, field.name)
            child.setData(0, ROLE_TYPE, field.field_type)
            child.setIcon(0, icon("column"))
            mode = f" {field.mode}" if field.mode and field.mode != "NULLABLE" else ""
            child.setToolTip(0, f"{field.name}  {field.field_type}{mode}")
            if field.fields:
                self._add_fields(child, field.fields, connection_id)
            parent.addChild(child)

    def _request_schema(self, item: QTreeWidgetItem, switch: bool) -> None:
        cached = self._schemas.get(self._schema_key(item))
        if cached is not None:
            self.schema_requested.emit(cached, switch)
            return
        token = item.data(0, ROLE_TOKEN)
        if item.data(0, ROLE_LOADING) and token:
            self._schema_switch[str(token)] = self._schema_switch.get(str(token), False) or switch
            return
        self._begin_load(item, want_schema=switch)

    def _refresh_item(self, item: QTreeWidgetItem) -> None:
        kind = _kind(item)
        if kind == "column":
            while item is not None and _kind(item) == "column":
                parent = item.parent()
                if parent is None:
                    break
                item = parent
            kind = _kind(item)
        if kind == "folder" and item is not None and item.parent() is not None:
            item = item.parent()
            kind = _kind(item)
        if kind == "error" and item is not None and item.parent() is not None:
            item = item.parent()
            kind = _kind(item)
        if item is not None and kind in {"connection", "dataset", "table"}:
            self._begin_load(item, want_schema=kind == "table")

    def _context_menu(self, pos) -> None:
        item = self.tree.itemAt(pos)
        if item is None:
            return
        kind = _kind(item)
        menu = QMenu(self)
        if kind == "connection":
            connection_id = str(item.data(0, ROLE_CONN) or "")
            project = str(item.data(0, ROLE_PROJECT) or "")
            menu.addAction("Connect", lambda connection_id=connection_id: self.connect_requested.emit(connection_id))
            menu.addAction(
                "Disconnect",
                lambda connection_id=connection_id: self.disconnect_requested.emit(connection_id),
            )
            menu.addAction(
                "Edit…",
                lambda connection_id=connection_id: self.edit_connection_requested.emit(connection_id),
            )
            menu.addAction("Refresh", lambda item=item: self._refresh_item(item))
            if project:
                menu.addAction("Open in console", lambda project=project: _open_console(project))
            menu.addSeparator()
            menu.addAction(
                "Remove",
                lambda connection_id=connection_id: self.remove_connection_requested.emit(connection_id),
            )
        elif kind == "dataset":
            menu.addAction("Copy name", lambda item=item: self._copy(self._qualified(item)))
            menu.addAction("Insert name at cursor", lambda item=item: self._insert(item))
            menu.addAction("Refresh", lambda item=item: self._refresh_item(item))
        elif kind == "table":
            menu.addAction("Query first rows", lambda item=item: self._emit_preview(item))
            menu.addAction("View schema", lambda item=item: self._request_schema(item, True))
            menu.addSeparator()
            menu.addAction("Copy name", lambda item=item: self._copy(self._qualified(item)))
            menu.addAction("Copy SELECT", lambda item=item: self._copy(self._preview_sql(item)))
            menu.addAction("Insert name at cursor", lambda item=item: self._insert(item))
            menu.addAction("Refresh", lambda item=item: self._refresh_item(item))
        elif kind == "column":
            name = quote_if_needed(str(item.data(0, ROLE_NAME) or ""))
            menu.addAction("Insert name at cursor", lambda name=name: self.insert_text_requested.emit(name))
            menu.addAction("Copy name", lambda name=name: self._copy(name))
        elif kind == "folder":
            menu.addAction("Refresh", lambda item=item: self._refresh_item(item))
        elif kind == "error" and item.parent() is not None:
            parent = item.parent()
            menu.addAction("Retry", lambda parent=parent: self._refresh_item(parent))
        else:
            return
        menu.exec(self.tree.viewport().mapToGlobal(pos))

    def _emit_preview(self, item: QTreeWidgetItem) -> None:
        self.query_requested.emit(str(item.data(0, ROLE_CONN) or ""), self._preview_sql(item))

    def _preview_sql(self, item: QTreeWidgetItem) -> str:
        return select_star(
            str(item.data(0, ROLE_PROJECT) or ""),
            str(item.data(0, ROLE_DATASET) or ""),
            str(item.data(0, ROLE_NAME) or ""),
            self.fetch_limit(),
        )

    def _insert(self, item: QTreeWidgetItem) -> None:
        self.insert_text_requested.emit(self._qualified(item))

    def _qualified(self, item: QTreeWidgetItem) -> str:
        kind = _kind(item)
        project = str(item.data(0, ROLE_PROJECT) or "")
        dataset = str(item.data(0, ROLE_DATASET) or "")
        name = str(item.data(0, ROLE_NAME) or "")
        if kind == "dataset":
            return qualified_name(project, dataset or name)
        if kind == "table":
            return qualified_name(project, dataset, name)
        return quote_if_needed(name)

    def _copy(self, text: str) -> None:
        QApplication.clipboard().setText(text)
        self.log("Copied to the clipboard.")

    def _schema_key(self, item: QTreeWidgetItem) -> tuple[str, str, str, str]:
        return (
            str(item.data(0, ROLE_CONN) or ""),
            str(item.data(0, ROLE_PROJECT) or ""),
            str(item.data(0, ROLE_DATASET) or ""),
            str(item.data(0, ROLE_NAME) or ""),
        )

    def _drop_schemas_for(self, connection_id: str) -> None:
        for key in [key for key in self._schemas if key[0] == connection_id]:
            self._schemas.pop(key, None)

    def _connection_item(self, connection_id: str) -> QTreeWidgetItem | None:
        for index in range(self.tree.topLevelItemCount()):
            item = self.tree.topLevelItem(index)
            if _kind(item) == "connection" and item.data(0, ROLE_CONN) == connection_id:
                return item
        return None

    def _find_token(self, token: str) -> QTreeWidgetItem | None:
        def walk(item: QTreeWidgetItem) -> QTreeWidgetItem | None:
            if item.data(0, ROLE_TOKEN) == token:
                return item
            for index in range(item.childCount()):
                found = walk(item.child(index))
                if found is not None:
                    return found
            return None

        for index in range(self.tree.topLevelItemCount()):
            found = walk(self.tree.topLevelItem(index))
            if found is not None:
                return found
        return None

    def _set_placeholder(self, item: QTreeWidgetItem, text: str) -> None:
        if item.childCount() == 1 and _kind(item.child(0)) == "placeholder":
            item.child(0).setText(0, text)
            return
        if item.childCount() == 0:
            placeholder = QTreeWidgetItem([text])
            placeholder.setData(0, ROLE_KIND, "placeholder")
            item.addChild(placeholder)

    def _ensure_empty_hint(self) -> None:
        if self.tree.topLevelItemCount() == 0:
            hint = QTreeWidgetItem(["No connections yet. Use File → New Connection."])
            hint.setData(0, ROLE_KIND, "info")
            self.tree.addTopLevelItem(hint)

    def _remove_empty_hint(self) -> None:
        for index in range(self.tree.topLevelItemCount() - 1, -1, -1):
            item = self.tree.topLevelItem(index)
            if _kind(item) == "info":
                self.tree.takeTopLevelItem(index)


def _open_console(project: str) -> None:
    url = f"https://console.cloud.google.com/bigquery?project={quote(project, safe='')}"
    QDesktopServices.openUrl(QUrl(url))
