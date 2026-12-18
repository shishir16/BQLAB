"""Main window: browser, SQL worksheets, and results."""

from __future__ import annotations

import logging
import time
from datetime import datetime
from pathlib import Path

from PyQt6.QtCore import QByteArray, QSize, Qt, QTimer, QUrl
from PyQt6.QtGui import QAction, QActionGroup, QDesktopServices, QKeySequence
from PyQt6.QtWidgets import (
    QApplication,
    QDialog,
    QStyle,
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QSpinBox,
    QSplitter,
    QTabWidget,
    QToolBar,
    QVBoxLayout,
    QWidget,
)

from bqlab import __version__
from bqlab.bq import (
    BigQueryService,
    ParquetLoad,
    QueryCancelled,
    QueryHandle,
    QueryPage,
    error_line_from_exception,
    format_exception,
)
from bqlab.config import ConfigStore, Session
from bqlab.constants import HISTORY_SQL_LIMIT, MAX_FETCH_ROWS, MIN_FETCH_ROWS, PARQUET_PAGE_ROWS
from bqlab.files import read_text
from bqlab.models import Connection, QueryOutcome
from bqlab.parquet import parquet_file_name, staging_table_name, validate_staging
from bqlab.sqltext import statement_for_cursor, trim_for_execution
from bqlab.ui.browser import ObjectBrowser
from bqlab.ui.buckets import BucketBrowser
from bqlab.ui.dialogs import (
    ConnectionDialog,
    ParquetTargetDialog,
    PreferencesDialog,
    ShortcutsDialog,
    StagingCleanupDialog,
)
from bqlab.ui.editor import SqlEditor
from bqlab.ui.parquet_view import ParquetView
from bqlab.ui.icons import app_icon
from bqlab.ui.theme import apply_theme, normalize_theme, theme_choices
from bqlab.ui.results import BottomPane
from bqlab.ui.workspace_panel import WorkspacePanel
from bqlab.workers import CallThread

LOGGER = logging.getLogger("bqlab.ui")
APP_NAME = "BQ Lab"
_PREVIEW_HINT = (
    "This preview still bills for the bytes BigQuery reads. "
    "LIMIT only caps the rows in the result. Add a partition or cluster filter on large tables."
)


class MainWindow(QMainWindow):
    def __init__(self, store: ConfigStore, session: Session) -> None:
        super().__init__()
        self.store = store
        self.session = session
        self._services: dict[str, BigQueryService] = {}
        self._threads: list[CallThread] = []
        self._connecting: set[str] = set()
        self._connect_waiters: dict[str, list] = {}
        self._connect_gen: dict[str, int] = {}
        self._busy = 0
        self._ready = False
        self._closing = False
        self._dirty = False
        self._query_active = False
        self._query_queued = False
        self._cancel_before_start = False
        self._query_handle: QueryHandle | None = None
        self._query_editor: SqlEditor | None = None
        self._query_view: ParquetView | None = None
        self._parquet_page: tuple | None = None
        self._load_connection_id = ""
        self._load_uri = ""
        self._load_project = ""
        self._load_dataset = ""
        self._load_days = 7
        self._error_origin = 1
        self._active_connection_id = ""
        self._pending_sql = ""
        self._pending_hint: str | None = None
        self._pending_editor: SqlEditor | None = None
        self._pending_connection_id = ""
        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(1500)
        self._save_timer.timeout.connect(self.save_session)
        self.setWindowTitle(APP_NAME)
        self.setWindowIcon(app_icon())
        self.setMinimumSize(960, 600)
        self._build()
        self._ready = True

    def _build(self) -> None:
        self._create_actions()
        self.fetch_spin = QSpinBox()
        self.fetch_spin.setObjectName("fetchLimit")
        self.fetch_spin.setRange(MIN_FETCH_ROWS, MAX_FETCH_ROWS)
        self.fetch_spin.setSingleStep(100)
        self.fetch_spin.setGroupSeparatorShown(True)
        self.fetch_spin.setAccelerated(True)
        self.fetch_spin.setValue(self.session.settings.max_fetch_rows)
        self.fetch_spin.setToolTip(
            "Maximum rows to download into the grid. The default is 2,000.\n"
            "This does not change the SQL sent to BigQuery, so it does not reliably\n"
            "reduce bytes billed. Filter in the SQL to limit cost.\n"
            "You can also change this in File → Preferences."
        )
        self.fetch_spin.valueChanged.connect(self._on_fetch_changed)

        self.bottom = BottomPane()
        self.browser = ObjectBrowser(
            get_service=self.service_for,
            start_call=self.start_call,
            fetch_limit=self.fetch_spin.value,
            log=self.bottom.log,
        )
        self.connection_combo = QComboBox()
        self.connection_combo.setMinimumWidth(280)
        self.tabs = QTabWidget()
        self.tabs.setObjectName("sqlTabs")
        self.tabs.setTabsClosable(True)
        self.tabs.setMovable(True)
        self.tabs.setDocumentMode(True)
        self.tabs.tabCloseRequested.connect(self._close_tab)
        self.tabs.currentChanged.connect(self._on_tab_changed)

        connection_bar = QWidget()
        connection_row = QHBoxLayout(connection_bar)
        connection_row.setContentsMargins(8, 6, 8, 6)
        connection_row.addWidget(QLabel("Connection"))
        connection_row.addWidget(self.connection_combo, 1)
        editor_panel = QWidget()
        editor_layout = QVBoxLayout(editor_panel)
        editor_layout.setContentsMargins(0, 0, 0, 0)
        editor_layout.setSpacing(0)
        editor_layout.addWidget(connection_bar)
        editor_layout.addWidget(self.tabs, 1)

        self.editor_split = QSplitter(Qt.Orientation.Vertical)
        self.editor_split.addWidget(editor_panel)
        self.editor_split.addWidget(self.bottom)
        self.editor_split.setStretchFactor(0, 3)
        self.editor_split.setStretchFactor(1, 2)
        self.editor_split.setChildrenCollapsible(False)
        self.browser.setMinimumWidth(220)
        self.bottom.setMinimumHeight(160)
        self.workspace = WorkspacePanel()
        self.buckets = BucketBrowser(
            connections=lambda: list(self.session.connections),
            start_call=self.start_call,
            log=self.bottom.log,
        )
        self.side_tabs = QTabWidget()
        self.side_tabs.addTab(self.browser, "BigQuery")
        self.side_tabs.addTab(self.buckets, "Storage")
        self.side_tabs.addTab(self.workspace, "Workspace")
        self.side_tabs.setMinimumWidth(260)

        self.main_split = QSplitter(Qt.Orientation.Horizontal)
        self.main_split.addWidget(self.side_tabs)
        self.main_split.addWidget(self.editor_split)
        self.main_split.setStretchFactor(0, 0)
        self.main_split.setStretchFactor(1, 1)
        self.main_split.setChildrenCollapsible(False)
        self.setCentralWidget(self.main_split)

        self._build_menus()
        self._build_toolbar()
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setTextVisible(False)
        self.progress.setFixedWidth(120)
        self.progress.hide()
        self.statusBar().addPermanentWidget(self.progress)

        self._load_worksheets()
        export_dir = self.session.settings.last_export_dir or self.session.settings.workspace_path
        if export_dir:
            self.bottom.set_export_directory(export_dir)
        self.bottom.terminal.set_shell_id(self.session.settings.terminal_shell)
        saved_workspace = self.session.settings.workspace_path
        if saved_workspace:
            if self.workspace.open_path(saved_workspace):
                self.bottom.terminal.set_cwd(self.workspace.root())
            else:
                self.session.settings.workspace_path = ""
                self.bottom.log(f"The saved workspace is not available: {saved_workspace}", is_error=True)
        self._update_window_title()
        for conn in self.session.connections:
            self.browser.add_connection(conn)
        self.bottom.set_history(self.session.history)
        self._reload_connection_combo()
        self._restore_window()
        self._wire()
        self._set_running(False)
        count = len(self.session.connections)
        if count == 0:
            ready = "No connections yet. Use File → New Connection and select a service account JSON key file."
        elif count == 1:
            ready = "Loaded 1 saved connection."
        else:
            ready = f"Loaded {count} saved connections."
        self.bottom.log(ready)
        self.bottom.log(f"Configuration: {self.store.path}")
        self.statusBar().showMessage("Ready")

    def _create_actions(self) -> None:
        self.act_new_conn = QAction("New Connection…", self)
        self.act_new_conn.setShortcut(QKeySequence("Ctrl+Shift+N"))
        self.act_edit_conn = QAction("Edit Connection…", self)
        self.act_remove_conn = QAction("Remove Connection", self)
        self.act_disconnect = QAction("Disconnect", self)
        self.act_connect = QAction("Connect", self)
        self.act_new_sheet = QAction("New Worksheet", self)
        self.act_new_sheet.setShortcut(QKeySequence.StandardKey.New)
        self.act_open = QAction("Open SQL…", self)
        self.act_open.setShortcut(QKeySequence.StandardKey.Open)
        self.act_save = QAction("Save SQL", self)
        self.act_save.setShortcut(QKeySequence.StandardKey.Save)
        self.act_save_as = QAction("Save SQL As…", self)
        self.act_save_as.setShortcut(QKeySequence("Ctrl+Shift+S"))
        self.act_workspace = QAction("Open Workspace…", self)
        self.act_workspace.setShortcut(QKeySequence("Ctrl+Shift+O"))
        self.act_close_workspace = QAction("Close Workspace", self)
        self.act_new_sql = QAction("New SQL File in Workspace…", self)
        self.act_export = QAction("Export Results…", self)
        self.act_export.setShortcut(QKeySequence("Ctrl+E"))
        self.act_terminal = QAction("New Terminal", self)
        self.act_terminal.setShortcut(QKeySequence("Ctrl+`"))
        self.act_prefs = QAction("Preferences…", self)
        self.act_prefs.setShortcut(QKeySequence("Ctrl+,"))
        self.act_exit = QAction("Exit", self)
        self.act_exit.setShortcut(QKeySequence.StandardKey.Quit)
        self.act_run = QAction("Run Statement", self)
        self.act_run.setShortcuts([QKeySequence("Ctrl+Return"), QKeySequence("Ctrl+Enter")])
        self.act_script = QAction("Run Script", self)
        self.act_script.setShortcut(QKeySequence("F5"))
        self.act_cancel = QAction("Cancel", self)
        self.act_cancel.setShortcut(QKeySequence(Qt.Key.Key_Escape))
        self.act_close_sheet = QAction("Close Worksheet", self)
        self.act_close_sheet.setShortcut(QKeySequence.StandardKey.Close)
        self.act_refresh = QAction("Refresh Browser", self)
        self.act_refresh.setShortcut(QKeySequence("Ctrl+R"))
        self.act_refresh_buckets = QAction("Refresh Buckets", self)
        self.act_staging = QAction("Staging Dataset…", self)
        self.act_cleanup = QAction("Delete Old Staging Tables…", self)
        style = self.style()
        self.act_run.setIcon(style.standardIcon(QStyle.StandardPixmap.SP_MediaPlay))
        self.act_cancel.setIcon(style.standardIcon(QStyle.StandardPixmap.SP_MediaStop))
        self.act_refresh.setIcon(style.standardIcon(QStyle.StandardPixmap.SP_BrowserReload))
        self.act_connect.setIcon(style.standardIcon(QStyle.StandardPixmap.SP_DialogApplyButton))
        self.act_new_conn.setIcon(style.standardIcon(QStyle.StandardPixmap.SP_FileDialogNewFolder))

    def _build_menus(self) -> None:
        file_menu = self.menuBar().addMenu("File")
        file_menu.addAction(self.act_new_conn)
        file_menu.addAction(self.act_edit_conn)
        file_menu.addAction(self.act_remove_conn)
        file_menu.addAction(self.act_disconnect)
        file_menu.addSeparator()
        file_menu.addAction(self.act_workspace)
        file_menu.addAction(self.act_close_workspace)
        file_menu.addAction(self.act_new_sql)
        file_menu.addSeparator()
        file_menu.addAction(self.act_new_sheet)
        file_menu.addAction(self.act_open)
        file_menu.addAction(self.act_save)
        file_menu.addAction(self.act_save_as)
        file_menu.addAction(self.act_export)
        file_menu.addSeparator()
        file_menu.addAction(self.act_prefs)
        file_menu.addSeparator()
        file_menu.addAction(self.act_exit)
        query_menu = self.menuBar().addMenu("Query")
        query_menu.addAction(self.act_run)
        query_menu.addAction(self.act_script)
        query_menu.addAction(self.act_cancel)
        query_menu.addAction(self.act_export)
        query_menu.addSeparator()
        query_menu.addAction(self.act_new_sheet)
        query_menu.addAction(self.act_close_sheet)
        storage_menu = self.menuBar().addMenu("Storage")
        storage_menu.addAction(self.act_refresh_buckets)
        storage_menu.addAction(self.act_staging)
        storage_menu.addAction(self.act_cleanup)
        workspace_menu = self.menuBar().addMenu("Workspace")
        workspace_menu.addAction(self.act_workspace)
        workspace_menu.addAction(self.act_close_workspace)
        workspace_menu.addAction(self.act_new_sql)
        workspace_menu.addSeparator()
        workspace_menu.addAction(self.act_terminal)
        view_menu = self.menuBar().addMenu("View")
        view_menu.addAction(self.act_refresh)
        view_menu.addAction("Show Storage", lambda: self.side_tabs.setCurrentWidget(self.buckets))
        view_menu.addAction("Show Workspace", lambda: self.side_tabs.setCurrentWidget(self.workspace))
        view_menu.addAction(self.act_terminal)
        theme_menu = view_menu.addMenu("Theme")
        self._theme_group = QActionGroup(self)
        self._theme_group.setExclusive(True)
        for theme_id, label in theme_choices():
            action = QAction(label, self)
            action.setCheckable(True)
            action.setData(theme_id)
            action.setChecked(theme_id == self.session.settings.theme)
            self._theme_group.addAction(action)
            theme_menu.addAction(action)
        self._theme_group.triggered.connect(self._on_theme_chosen)
        help_menu = self.menuBar().addMenu("Help")
        help_menu.addAction("Keyboard Shortcuts", self._show_shortcuts)
        help_menu.addAction("Open Configuration Folder", self._open_config_folder)
        help_menu.addAction(f"About {APP_NAME}", self._about)

    def _build_toolbar(self) -> None:
        toolbar = QToolBar("Main")
        toolbar.setMovable(False)
        toolbar.setIconSize(QSize(18, 18))
        toolbar.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        toolbar.addAction(self.act_new_conn)
        toolbar.addAction(self.act_connect)
        toolbar.addAction(self.act_disconnect)
        toolbar.addAction(self.act_refresh)
        toolbar.addSeparator()
        toolbar.addAction(self.act_run)
        toolbar.addAction(self.act_cancel)
        toolbar.addSeparator()
        label = QLabel("  Fetch limit")
        label.setToolTip(self.fetch_spin.toolTip())
        toolbar.addWidget(label)
        toolbar.addWidget(self.fetch_spin)
        self.addToolBar(toolbar)

    def _wire(self) -> None:
        self.act_new_conn.triggered.connect(lambda: self.new_connection())
        self.act_edit_conn.triggered.connect(lambda: self.edit_connection())
        self.act_remove_conn.triggered.connect(lambda: self.remove_connection())
        self.act_disconnect.triggered.connect(lambda: self.disconnect_connection())
        self.act_connect.triggered.connect(self.connect_current)
        self.act_new_sheet.triggered.connect(lambda: self.new_worksheet())
        self.act_open.triggered.connect(self.open_sql)
        self.act_save.triggered.connect(lambda: self.save_sql(False))
        self.act_save_as.triggered.connect(lambda: self.save_sql(True))
        self.act_workspace.triggered.connect(self.open_workspace_dialog)
        self.act_close_workspace.triggered.connect(self.workspace.close_workspace)
        self.act_new_sql.triggered.connect(self.new_workspace_sql)
        self.act_export.triggered.connect(self.bottom.export_results)
        self.act_terminal.triggered.connect(self.focus_terminal)
        self.act_prefs.triggered.connect(self._preferences)
        self.act_exit.triggered.connect(self.close)
        self.act_run.triggered.connect(lambda: self._execute("statement"))
        self.act_script.triggered.connect(lambda: self._execute("script"))
        self.act_cancel.triggered.connect(self.cancel_query)
        self.act_close_sheet.triggered.connect(self._close_current_tab)
        self.act_refresh.triggered.connect(self.refresh_browser)
        self.connection_combo.currentIndexChanged.connect(self._on_connection_chosen)
        self.browser.connect_requested.connect(self._connect_from_browser)
        self.browser.disconnect_requested.connect(self.disconnect_connection)
        self.browser.edit_connection_requested.connect(self.edit_connection)
        self.browser.remove_connection_requested.connect(self.remove_connection)
        self.browser.new_connection_requested.connect(self.new_connection)
        self.browser.query_requested.connect(self._query_from_browser)
        self.browser.insert_text_requested.connect(self._insert_text)
        self.browser.schema_requested.connect(self.bottom.show_schema)
        self.bottom.history_open_requested.connect(self._open_history)
        self.bottom.history_changed.connect(self.mark_dirty)
        self.bottom.export_directory_changed.connect(self._on_export_directory)
        self.bottom.terminal.shell_changed.connect(self._on_terminal_shell)
        self.workspace.changed.connect(self._on_workspace_changed)
        self.workspace.file_open_requested.connect(self.open_workspace_file)
        self.act_refresh_buckets.triggered.connect(self.buckets.refresh_buckets)
        self.act_staging.triggered.connect(lambda: self.edit_staging_target())
        self.act_cleanup.triggered.connect(self.cleanup_staging)
        self.buckets.parquet_requested.connect(self.open_parquet)
        self.buckets.staging_requested.connect(lambda: self.edit_staging_target())
        self.buckets.connection_changed.connect(lambda _connection_id: self._refresh_staging_label())

    def service_for(self, connection_id: str) -> BigQueryService | None:
        return self._services.get(connection_id)

    def start_call(self, fn, on_ok, on_err) -> CallThread | None:
        if self._closing:
            return None
        thread = CallThread(fn, self)
        self._threads.append(thread)
        self._busy_inc()

        def ok(result: object) -> None:
            try:
                if not self._closing:
                    on_ok(result)
            except Exception:
                LOGGER.exception("UI callback failed")
            finally:
                self._busy_dec()

        def err(exc: object) -> None:
            try:
                if not self._closing:
                    on_err(exc)
            except Exception:
                LOGGER.exception("UI error callback failed")
            finally:
                self._busy_dec()

        def reap() -> None:
            if thread in self._threads:
                self._threads.remove(thread)
            thread.deleteLater()

        thread.succeeded.connect(ok)
        thread.failed.connect(err)
        thread.finished.connect(reap)
        thread.start()
        return thread

    def new_connection(self) -> None:
        dialog = ConnectionDialog(
            self.session.connections,
            parent=self,
            start_dir=self.session.settings.last_key_dir,
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        conn = dialog.connection()
        self.session.connections.append(conn)
        self.session.settings.last_key_dir = str(Path(conn.key_file).parent)
        self.browser.add_connection(conn)
        editor = self.current_editor()
        if editor is not None and not editor.connection_id:
            editor.connection_id = conn.id
        self._reload_connection_combo()
        self.mark_dirty()
        self.save_session()
        self.connect_connection(conn.id, then=lambda: self.browser.expand_and_load(conn.id))

    def edit_connection(self, connection_id: str | None = None) -> None:
        connection_id = connection_id or self._target_connection_id()
        conn = self._connection(connection_id) if connection_id else None
        if conn is None:
            self.statusBar().showMessage("Select a connection to edit.", 4000)
            return
        if self._query_active and self._active_connection_id == conn.id:
            QMessageBox.information(self, "Query running", "Cancel the running query before editing this connection.")
            return
        dialog = ConnectionDialog(
            self.session.connections,
            connection=conn,
            parent=self,
            start_dir=self.session.settings.last_key_dir,
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        updated = dialog.connection()
        self.session.connections = [updated if item.id == updated.id else item for item in self.session.connections]
        self.session.settings.last_key_dir = str(Path(updated.key_file).parent)
        self._services.pop(updated.id, None)
        self.browser.update_connection(updated)
        self._reload_connection_combo()
        self.mark_dirty()
        self.save_session()
        self.connect_connection(updated.id, then=lambda: self.browser.expand_and_load(updated.id))

    def remove_connection(self, connection_id: str | None = None) -> None:
        connection_id = connection_id or self._target_connection_id()
        conn = self._connection(connection_id) if connection_id else None
        if conn is None:
            self.statusBar().showMessage("Select a connection to remove.", 4000)
            return
        if self._query_active and self._active_connection_id == conn.id:
            QMessageBox.information(self, "Query running", "Cancel the running query before removing this connection.")
            return
        answer = QMessageBox.question(
            self,
            "Remove connection",
            f"Remove the saved connection “{conn.name}”?\n\n"
            "This does not delete data in BigQuery or the key file on disk.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        self._services.pop(conn.id, None)
        self._cancel_connect(conn.id)
        self.session.connections = [item for item in self.session.connections if item.id != conn.id]
        self.browser.remove_connection(conn.id)
        for index in range(self.tabs.count()):
            editor = self.tabs.widget(index)
            if isinstance(editor, (SqlEditor, ParquetView)) and editor.connection_id == conn.id:
                editor.connection_id = ""
        self._reload_connection_combo()
        self.mark_dirty()
        self.save_session()

    def connect_current(self) -> None:
        connection_id = self._target_connection_id()
        if not connection_id:
            if not self.session.connections:
                self.new_connection()
            else:
                self.statusBar().showMessage("Select a connection.", 4000)
            return
        self.connect_connection(connection_id, then=lambda: self.browser.expand_and_load(connection_id))

    def _release_queued_query(self, connection_id: str) -> None:
        if not self._query_active and self._pending_connection_id == connection_id:
            self._query_queued = False
            self._set_running(False)

    def _cancel_connect(self, connection_id: str) -> None:
        self._connect_gen[connection_id] = self._connect_gen.get(connection_id, 0) + 1
        self._connecting.discard(connection_id)
        self._connect_waiters.pop(connection_id, None)
        self._release_queued_query(connection_id)

    def connect_connection(self, connection_id: str, then=None) -> None:
        if not connection_id:
            return
        if connection_id in self._services:
            self.browser.mark_connected(connection_id, True)
            if then:
                then()
            return
        if then:
            self._connect_waiters.setdefault(connection_id, []).append(then)
        if connection_id in self._connecting:
            return
        conn = self._connection(connection_id)
        if conn is None:
            self._connect_waiters.pop(connection_id, None)
            self._release_queued_query(connection_id)
            return
        self._connecting.add(connection_id)
        gen = self._connect_gen.get(connection_id, 0)
        self.statusBar().showMessage(f"Connecting to {conn.name}…")

        def work(conn: Connection = conn) -> tuple[BigQueryService, str]:
            service = BigQueryService(conn)
            return service, service.ping()

        def ok(result: object) -> None:
            if self._connect_gen.get(connection_id, 0) != gen:
                return
            self._connecting.discard(connection_id)
            if (
                self._connection(connection_id) is None
                or not isinstance(result, tuple)
                or len(result) != 2
            ):
                self._connect_waiters.pop(connection_id, None)
                self._release_queued_query(connection_id)
                return
            service, message = result
            self._services[connection_id] = service
            self.browser.mark_connected(connection_id, True)
            self.bottom.log(str(message))
            self.statusBar().showMessage(str(message), 5000)
            for waiter in self._connect_waiters.pop(connection_id, []):
                waiter()

        def err(exc: object) -> None:
            if self._connect_gen.get(connection_id, 0) != gen:
                return
            self._connecting.discard(connection_id)
            self._connect_waiters.pop(connection_id, None)
            self.browser.mark_connected(connection_id, False)
            self._release_queued_query(connection_id)
            text = format_exception(exc) if isinstance(exc, BaseException) else str(exc)
            self.bottom.log(text, is_error=True)
            self.bottom.focus_messages()
            self.statusBar().showMessage("Connection failed.", 8000)
            QMessageBox.critical(self, "Connection failed", text[:4000])

        self.start_call(work, ok, err)

    def disconnect_connection(self, connection_id: str | None = None) -> None:
        connection_id = connection_id or self._target_connection_id()
        if not connection_id:
            self.statusBar().showMessage("Select a connection.", 4000)
            return
        if self._query_active and self._active_connection_id == connection_id:
            QMessageBox.information(self, "Query running", "Cancel the running query before disconnecting.")
            return
        self._services.pop(connection_id, None)
        self._cancel_connect(connection_id)
        self.browser.mark_connected(connection_id, False)
        self.statusBar().showMessage("Disconnected.", 3000)

    def _connect_from_browser(self, connection_id: str) -> None:
        self.connect_connection(connection_id, then=lambda: self.browser.expand_and_load(connection_id))

    def refresh_browser(self) -> None:
        if self.browser.tree.currentItem() is not None:
            self.browser.refresh_current()
            return
        connection_id = self._target_connection_id()
        if connection_id:
            self.browser.refresh_connection(connection_id)

    def new_worksheet(
        self,
        *,
        title: str = "",
        sql: str = "",
        connection_id: str = "",
        path: str = "",
        saved_text: str | None = None,
    ) -> SqlEditor:
        editor = SqlEditor()
        editor.sheet_title = title or self._next_query_title()
        editor.connection_id = connection_id or ""
        editor.file_path = path or ""
        editor.setPlainText(sql or "")
        editor.saved_text = editor.toPlainText() if saved_text is None else saved_text
        self._attach_editor(editor)
        return editor

    def open_sql(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Open SQL",
            self._sql_start_dir(),
            "SQL files (*.sql);;All files (*.*)",
        )
        if not path:
            return
        try:
            text = read_text(path)
        except (OSError, UnicodeDecodeError) as exc:
            QMessageBox.critical(self, "Open SQL", f"Could not read the file.\n\n{exc}")
            return
        editor = self.current_editor()
        if editor is not None and not editor.toPlainText().strip() and not editor.file_path:
            editor.file_path = path
            editor.sheet_title = Path(path).name
            editor.setPlainText(text)
            editor.saved_text = text
            self._refresh_title(editor)
        else:
            editor = self.new_worksheet(
                title=Path(path).name,
                sql=text,
                connection_id=self.current_connection_id(),
                path=path,
                saved_text=text,
            )
        self.tabs.setCurrentWidget(editor)
        self.session.settings.last_sql_dir = str(Path(path).parent)
        self.mark_dirty()

    def open_workspace_dialog(self) -> None:
        start = self.workspace.root() or self.session.settings.workspace_path or str(Path.home())
        self.workspace.choose_and_open(start)
        if self.workspace.root():
            self.side_tabs.setCurrentWidget(self.workspace)

    def new_workspace_sql(self) -> None:
        if not self.workspace.root():
            self.open_workspace_dialog()
        if self.workspace.root():
            self.workspace.prompt_new_sql()
            self.side_tabs.setCurrentWidget(self.workspace)

    def open_workspace_file(self, path: str) -> None:
        target = Path(path)
        if not target.is_file():
            QMessageBox.warning(self, "Open file", f"That file is not available:\n{path}")
            return
        try:
            resolved = target.resolve()
        except OSError:
            resolved = target
        for index in range(self.tabs.count()):
            editor = self.tabs.widget(index)
            if not isinstance(editor, SqlEditor) or not editor.file_path:
                continue
            try:
                same = Path(editor.file_path).resolve() == resolved
            except OSError:
                same = False
            if same:
                self.tabs.setCurrentIndex(index)
                return
        if target.stat().st_size > 2_000_000:
            QMessageBox.information(self, "Open file", "That file is larger than 2 MB, so it was left closed.")
            return
        try:
            text = read_text(target)
        except (OSError, UnicodeDecodeError) as exc:
            QMessageBox.critical(self, "Open file", f"Could not read the file as text.\n\n{exc}")
            return
        editor = self.current_editor()
        if editor is not None and not editor.toPlainText().strip() and not editor.file_path:
            editor.file_path = str(target)
            editor.sheet_title = target.name
            editor.setPlainText(text)
            editor.saved_text = text
            self._refresh_title(editor)
        else:
            editor = self.new_worksheet(
                title=target.name,
                sql=text,
                connection_id=self.current_connection_id(),
                path=str(target),
                saved_text=text,
            )
        self.tabs.setCurrentWidget(editor)
        self.session.settings.last_sql_dir = str(target.parent)
        self.mark_dirty()

    def focus_terminal(self) -> None:
        self.bottom.focus_terminal()

    def save_sql(self, save_as: bool) -> None:
        editor = self.current_editor()
        if editor is None:
            return
        self._save_editor(editor, save_as=save_as)

    def _execute(self, scope: str, hint: str | None = None) -> None:
        current = self.tabs.currentWidget()
        if isinstance(current, ParquetView):
            self._run_parquet_sql(current)
            return
        if self._query_active or self._query_queued:
            self.statusBar().showMessage("A query is already running.", 3000)
            return
        editor = self.current_editor()
        if editor is None:
            return
        found = self._sql_to_run(editor, scope)
        if found is None:
            self.statusBar().showMessage("There is no SQL to run.", 4000)
            return
        sql, origin = found
        conn = self._connection_for_run()
        if conn is None:
            if not self.session.connections:
                answer = QMessageBox.question(
                    self,
                    "No connection",
                    "Create a BigQuery connection first?",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                )
                if answer == QMessageBox.StandardButton.Yes:
                    self.new_connection()
            else:
                self.statusBar().showMessage("Choose a connection for this worksheet.", 5000)
                self.bottom.log("Choose a connection for this worksheet before running SQL.", is_error=True)
                self.bottom.focus_messages()
                self.connection_combo.setFocus()
            return
        self._query_queued = True
        self._cancel_before_start = False
        self._pending_sql = sql
        self._pending_hint = hint
        self._pending_editor = editor
        self._pending_connection_id = conn.id
        self._error_origin = origin
        self._set_running(True)
        self.connect_connection(conn.id, then=self._start_pending_query)

    def _start_pending_query(self) -> None:
        if self._closing or self._cancel_before_start:
            self._cancel_before_start = False
            self._query_queued = False
            self._set_running(False)
            if not self._closing:
                self.bottom.log("Query cancelled before it started.")
                self.statusBar().showMessage("Query cancelled.", 4000)
            return
        if self._query_active:
            return
        editor = self._pending_editor
        sql = self._pending_sql
        hint = self._pending_hint
        origin = self._error_origin
        conn = self._connection(getattr(self, "_pending_connection_id", ""))
        service = self._services.get(conn.id) if conn is not None else None
        if service is None or conn is None:
            self._query_queued = False
            self._set_running(False)
            return
        handle = QueryHandle()
        self._query_handle = handle
        self._query_active = True
        self._active_connection_id = conn.id
        self._query_editor = editor
        max_rows = self.fetch_spin.value()
        if editor is not None and self._editor_alive(editor):
            editor.mark_error_line(None)
        self.statusBar().showMessage("Running query…")
        self.bottom.log(
            f"Running on {conn.name} · project {conn.project_id} · fetch limit {max_rows:,}."
        )
        preview = " ".join(sql.split())
        if len(preview) > 400:
            preview = preview[:400] + "…"
        self.bottom.log("SQL: " + preview)
        if hint:
            self.bottom.log(hint)

        def work() -> object:
            return service.run_query(sql, max_rows, handle)

        def ok(outcome: object) -> None:
            self._end_query_state()
            if not isinstance(outcome, QueryOutcome):
                return
            self.bottom.show_result(outcome)
            self._remember_history(conn, sql, outcome=outcome)
            self.statusBar().showMessage(outcome.summary, 12000)
            self.save_session()

        def err(exc: object) -> None:
            self._end_query_state()
            if isinstance(exc, QueryCancelled):
                self.bottom.show_cancelled()
                self.statusBar().showMessage("Query cancelled.", 5000)
                self._remember_history(conn, sql, cancelled=True)
                self.save_session()
                return
            text = format_exception(exc) if isinstance(exc, BaseException) else str(exc)
            line = error_line_from_exception(exc) if isinstance(exc, BaseException) else None
            if line and editor is not None and self._editor_alive(editor):
                editor.mark_error_line(origin + line - 1)
            self.bottom.show_error(text)
            self.statusBar().showMessage("Query failed.", 8000)
            self._remember_history(conn, sql, error=text)
            self.save_session()

        self.start_call(work, ok, err)

    def cancel_query(self) -> None:
        if self._query_handle is not None:
            self._query_handle.cancel()
            self.statusBar().showMessage("Cancelling query…")
            self.bottom.log("Cancelling the running query…")
            return
        if self._query_queued:
            self._cancel_before_start = True
            self.statusBar().showMessage("Cancelling query…")

    def _query_from_browser(self, connection_id: str, sql: str) -> None:
        editor = self.current_editor()
        if editor is None or editor.toPlainText().strip():
            editor = self.new_worksheet(connection_id=connection_id, sql=sql)
        else:
            editor.connection_id = connection_id
            editor.setPlainText(sql)
            self._sync_combo_from_editor()
        self.tabs.setCurrentWidget(editor)
        self._update_window_title()
        self._execute("script", hint=_PREVIEW_HINT)

    def _insert_text(self, text: str) -> None:
        editor = self.current_editor()
        if editor is None:
            editor = self.new_worksheet()
        editor.insert_snippet(text)

    def _open_history(self, connection_id: str, sql: str) -> None:
        if connection_id and self._connection(connection_id) is None:
            connection_id = ""
        editor = self.new_worksheet(sql=sql, connection_id=connection_id)
        self.tabs.setCurrentWidget(editor)
        editor.setFocus()

    def _preferences(self) -> None:
        dialog = PreferencesDialog(self.session.settings, self.store.path, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self.fetch_spin.setValue(dialog.fetch_rows())
        self.session.settings.max_fetch_rows = self.fetch_spin.value()
        self.session.settings.parquet_project = dialog.staging_project()
        self.session.settings.parquet_dataset = dialog.staging_dataset()
        self.session.settings.parquet_expire_days = dialog.expire_days()
        self._refresh_staging_label()
        self.set_theme(dialog.theme_id())

    def _on_theme_chosen(self, action: QAction) -> None:
        self.set_theme(str(action.data() or ""))

    def set_theme(self, theme_id: str) -> None:
        theme_id = normalize_theme(theme_id)
        self.session.settings.theme = theme_id
        app = QApplication.instance()
        if isinstance(app, QApplication):
            apply_theme(app, theme_id)
        for action in self._theme_group.actions():
            action.setChecked(action.data() == theme_id)
        for index in range(self.tabs.count()):
            editor = self.tabs.widget(index)
            if isinstance(editor, SqlEditor):
                editor.refresh_theme()
            elif isinstance(editor, ParquetView):
                editor.refresh_theme()
        self.bottom.refresh_theme()
        self.mark_dirty()
        self.save_session()

    def _show_shortcuts(self) -> None:
        ShortcutsDialog(self).exec()

    def _about(self) -> None:
        QMessageBox.about(
            self,
            f"About {APP_NAME}",
            f"<h3>{APP_NAME}</h3>"
            f"<p>Version {__version__}</p>"
            "<p>Browse Google BigQuery datasets, tables, and views, inspect schemas, and run SQL. "
            "The same JSON key can browse Cloud Storage and load a parquet file into a temporary table. "
            "Connections use a service-account JSON key that stays on this computer. "
            "A workspace folder keeps SQL files for a Git repository, and the terminal runs the shell you choose.</p>"
            "<p>The application code is released under the MIT License. "
            "PyQt6 is provided by Riverbank Computing under the GPLv3, or a commercial Qt license.</p>",
        )

    def _open_config_folder(self) -> None:
        try:
            self.store.directory.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            QMessageBox.warning(self, "Configuration folder", str(exc))
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.store.directory)))

    def mark_dirty(self) -> None:
        if not self._ready or self._closing:
            return
        self._dirty = True
        self._save_timer.start()

    def save_session(self) -> None:
        if not self._ready:
            return
        self._dirty = False
        self.session.settings.max_fetch_rows = self.fetch_spin.value()
        snapshot = Session(
            settings=self.session.settings,
            connections=list(self.session.connections),
            worksheets=self._worksheet_states(),
            history=self.bottom.history_records(),
            window=self._window_state(),
        )
        self.session = snapshot
        try:
            self.store.save(snapshot)
        except OSError as exc:
            LOGGER.exception("Could not save configuration")
            self.statusBar().showMessage(f"Could not save configuration: {exc}", 6000)

    def open_parquet(self, connection_id: str, uri: str) -> None:
        if self._query_active or self._query_queued:
            self.statusBar().showMessage("A query is already running.", 3000)
            return
        conn = self._connection(connection_id)
        if conn is None:
            self.statusBar().showMessage("Choose a connection.", 4000)
            return
        target = self._staging_target(conn, require_dataset=True)
        if target is None:
            return
        project, dataset, days = target
        self._load_connection_id = connection_id
        self._load_uri = uri
        self._load_project = project
        self._load_dataset = dataset
        self._load_days = days
        self._pending_connection_id = connection_id
        self._query_queued = True
        self._cancel_before_start = False
        self._set_running(True)
        self.statusBar().showMessage(f"Loading {parquet_file_name(uri)}…")
        self.connect_connection(connection_id, then=self._start_parquet_load)

    def edit_staging_target(self, require_dataset: bool = False) -> bool:
        dialog = ParquetTargetDialog(self.session.settings, require_dataset=require_dataset, parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return False
        self.session.settings.parquet_project = dialog.project_id()
        self.session.settings.parquet_dataset = dialog.dataset_id()
        self.session.settings.parquet_expire_days = dialog.expire_days()
        self._refresh_staging_label()
        self.mark_dirty()
        self.save_session()
        project = self.session.settings.parquet_project or "(connection project)"
        dataset = self.session.settings.parquet_dataset or "(dataset not set)"
        self.bottom.log(
            f"Parquet files load into {project}.{dataset} "
            f"and expire after {self.session.settings.parquet_expire_days} days."
        )
        return True

    def cleanup_staging(self) -> None:
        conn = self._storage_connection()
        if conn is None:
            self.statusBar().showMessage("Choose a connection before cleaning up staging tables.", 5000)
            return
        target = self._staging_target(conn, require_dataset=True)
        if target is None:
            return
        project, dataset, days = target
        self.statusBar().showMessage(f"Looking for staging tables older than {days} days…")

        def work(conn: Connection = conn, project: str = project, dataset: str = dataset, days: int = days):
            return BigQueryService(conn).old_staging_tables(project, dataset, days)

        def ok(result: object) -> None:
            tables = result if isinstance(result, list) else []
            if not tables:
                self.bottom.log(f"No bq_lab tables in {project}.{dataset} are older than {days} days.")
                QMessageBox.information(
                    self,
                    "Delete old staging tables",
                    f"No bq_lab tables in {project}.{dataset} are older than {days} days.",
                )
                self.statusBar().showMessage("No old staging tables.", 5000)
                return
            dialog = StagingCleanupDialog(project, dataset, days, tables, self)
            if dialog.exec() != QDialog.DialogCode.Accepted:
                return
            self._delete_staging_tables(conn, project, dataset, dialog.selected_names())

        def err(exc: object) -> None:
            text = format_exception(exc) if isinstance(exc, BaseException) else str(exc)
            self.bottom.log(text, is_error=True)
            self.bottom.focus_messages()
            QMessageBox.critical(self, "Delete old staging tables", text[:4000])

        self.start_call(work, ok, err)

    def _staging_target(self, conn: Connection, *, require_dataset: bool) -> tuple[str, str, int] | None:
        settings = self.session.settings
        if require_dataset and not settings.parquet_dataset.strip():
            if not self.edit_staging_target(require_dataset=True):
                return None
            settings = self.session.settings
        project = settings.parquet_project.strip() or conn.project_id
        dataset = settings.parquet_dataset.strip()
        error = validate_staging(project, dataset, require_dataset=require_dataset)
        if error:
            QMessageBox.warning(self, "Parquet staging", error)
            return None
        return project, dataset, settings.parquet_expire_days

    def _storage_connection(self) -> Connection | None:
        selected = self._connection(self.buckets.selected_connection_id())
        if selected is not None:
            return selected
        current = self._connection(self.current_connection_id())
        if current is not None:
            return current
        if len(self.session.connections) == 1:
            return self.session.connections[0]
        return None

    def _refresh_staging_label(self) -> None:
        conn = self._storage_connection()
        fallback = conn.project_id if conn is not None else ""
        settings = self.session.settings
        self.buckets.set_target(
            settings.parquet_project,
            settings.parquet_dataset,
            settings.parquet_expire_days,
            fallback,
        )

    def _start_parquet_load(self) -> None:
        if self._closing or self._cancel_before_start:
            self._cancel_before_start = False
            self._query_queued = False
            self._set_running(False)
            if not self._closing:
                self.bottom.log("Load cancelled before it started.")
                self.statusBar().showMessage("Load cancelled.", 4000)
            return
        connection_id = self._load_connection_id
        conn = self._connection(connection_id)
        service = self._services.get(connection_id) if conn is not None else None
        if service is None or conn is None:
            self._query_queued = False
            self._set_running(False)
            return
        uri = self._load_uri
        project = self._load_project
        dataset = self._load_dataset
        days = self._load_days
        table_id = staging_table_name()
        handle = QueryHandle()
        self._query_handle = handle
        self._query_active = True
        self._query_queued = False
        self._query_view = None
        self._active_connection_id = connection_id
        self.bottom.log(f"Loading {uri} into {project}.{dataset}.{table_id}…")

        def work() -> ParquetLoad:
            return service.load_parquet(uri, project, dataset, table_id, days, handle)

        def ok(result: object) -> None:
            self._end_query_state()
            if self._closing or not isinstance(result, ParquetLoad):
                return
            view = self._open_loaded_parquet(connection_id, result)
            loaded = f"{result.output_rows:,} rows" if result.output_rows is not None else "the file"
            self.bottom.log(
                f"Loaded {result.uri} into {result.project}.{result.dataset}.{result.table} ({loaded}). {result.notice}"
            )
            self._run_parquet_sql(view)

        def err(exc: object) -> None:
            self._end_query_state()
            if self._closing:
                return
            if isinstance(exc, QueryCancelled):
                self.bottom.log("Load cancelled.")
                self.statusBar().showMessage("Load cancelled.", 4000)
                return
            text = format_exception(exc) if isinstance(exc, BaseException) else str(exc)
            self.bottom.log(text, is_error=True)
            self.bottom.focus_messages()
            QMessageBox.critical(self, "Load parquet", text[:4000])

        self.start_call(work, ok, err)

    def _open_loaded_parquet(self, connection_id: str, result: ParquetLoad) -> ParquetView:
        view = ParquetView(
            connection_id=connection_id,
            uri=result.uri,
            project=result.project,
            dataset=result.dataset,
            table=result.table,
            location=result.location,
            notice=result.notice,
        )
        view.run_requested.connect(lambda view=view: self._run_parquet_sql(view))
        view.previous_requested.connect(lambda view=view: self._page_parquet(view, -1))
        view.next_requested.connect(lambda view=view: self._page_parquet(view, 1))
        title = self._unique_tab_title(parquet_file_name(result.uri))
        index = self.tabs.addTab(view, title)
        self.tabs.setTabToolTip(index, result.uri)
        self.tabs.setCurrentWidget(view)
        self._sync_combo_from_editor()
        self._update_window_title()
        view.sql.setFocus()
        return view

    def _run_parquet_sql(self, view: ParquetView, page: int | None = None) -> None:
        if self._query_active or self._query_queued:
            self.statusBar().showMessage("A query is already running.", 3000)
            return
        if not self._widget_alive(view):
            return
        sql = view.sql_text()
        if not sql.strip():
            self.statusBar().showMessage("There is no SQL to run.", 4000)
            return
        reuse = page is not None and bool(view.job_id) and not view.sql_dirty()
        if page is not None and not reuse:
            self.statusBar().showMessage("Run the statement before moving to another page.", 4000)
            return
        page_index = 0 if page is None else page
        conn = self._connection(view.connection_id)
        if conn is None and len(self.session.connections) == 1:
            conn = self.session.connections[0]
            view.connection_id = conn.id
        if conn is None:
            self.statusBar().showMessage("Choose a connection for this parquet file.", 4000)
            return
        self._pending_connection_id = conn.id
        self._query_queued = True
        self._cancel_before_start = False
        self._parquet_page = (view, sql, page_index, reuse)
        self._set_running(True)
        view.set_busy(True)
        self.connect_connection(conn.id, then=self._start_parquet_query)

    def _start_parquet_query(self) -> None:
        view = None
        if self._parquet_page is not None:
            view = self._parquet_page[0]
        if self._closing or self._cancel_before_start:
            self._cancel_before_start = False
            self._query_queued = False
            self._set_running(False)
            if isinstance(view, ParquetView) and self._widget_alive(view):
                view.set_busy(False)
            if not self._closing:
                self.bottom.log("Query cancelled before it started.")
                self.statusBar().showMessage("Query cancelled.", 4000)
            return
        if self._parquet_page is None or not isinstance(view, ParquetView) or not self._widget_alive(view):
            self._query_queued = False
            self._set_running(False)
            return
        _view, sql, page_index, reuse = self._parquet_page
        conn = self._connection(view.connection_id)
        service = self._services.get(conn.id) if conn is not None else None
        if service is None or conn is None:
            self._query_queued = False
            self._set_running(False)
            view.set_busy(False)
            return
        handle = QueryHandle()
        self._query_handle = handle
        self._query_active = True
        self._query_queued = False
        self._query_view = view
        self._active_connection_id = conn.id
        location = view.job_location or view.location
        job_id = view.job_id if reuse else ""

        def work() -> QueryPage:
            return service.query_page(
                sql,
                page_index,
                PARQUET_PAGE_ROWS,
                handle,
                location=location,
                job_id=job_id,
            )

        def ok(result: object) -> None:
            self._end_query_state()
            if not self._widget_alive(view):
                return
            view.set_busy(False)
            if isinstance(result, QueryPage):
                view.show_page(result, sql)
                self.statusBar().showMessage(result.summary, 6000)

        def err(exc: object) -> None:
            self._end_query_state()
            if self._widget_alive(view):
                view.set_busy(False)
            if self._closing:
                return
            if isinstance(exc, QueryCancelled):
                self.bottom.log("Query cancelled.")
                self.statusBar().showMessage("Query cancelled.", 4000)
                return
            text = format_exception(exc) if isinstance(exc, BaseException) else str(exc)
            self.bottom.log(text, is_error=True)
            self.bottom.focus_messages()
            self.statusBar().showMessage("Query failed.", 6000)

        self.start_call(work, ok, err)

    def _page_parquet(self, view: ParquetView, delta: int) -> None:
        if not self._widget_alive(view):
            return
        if view.sql_dirty():
            self.statusBar().showMessage("The SQL changed. Run it before moving to another page.", 5000)
            return
        self._run_parquet_sql(view, page=max(0, view.page + delta))

    def _delete_staging_tables(self, conn: Connection, project: str, dataset: str, names: list[str]) -> None:
        def work() -> tuple[int, list[str]]:
            return BigQueryService(conn).delete_staging_tables(project, dataset, names)

        def ok(result: object) -> None:
            deleted, errors = result if isinstance(result, tuple) else (0, ["Cleanup did not finish."])
            self.bottom.log(f"Deleted {deleted} staging table(s) from {project}.{dataset}.")
            if errors:
                text = "\n".join(str(item) for item in errors[:20])
                self.bottom.log(text, is_error=True)
                QMessageBox.warning(self, "Delete old staging tables", text[:4000])
            else:
                self.statusBar().showMessage(f"Deleted {deleted} staging tables.", 5000)

        def err(exc: object) -> None:
            text = format_exception(exc) if isinstance(exc, BaseException) else str(exc)
            self.bottom.log(text, is_error=True)
            QMessageBox.critical(self, "Delete old staging tables", text[:4000])

        self.start_call(work, ok, err)

    def _unique_tab_title(self, title: str) -> str:
        existing = {self.tabs.tabText(index) for index in range(self.tabs.count())}
        if title not in existing:
            return title
        number = 2
        while f"{title} ({number})" in existing:
            number += 1
        return f"{title} ({number})"

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt API
        self._closing = True
        self._save_timer.stop()
        try:
            self.bottom.shutdown()
        except Exception:
            LOGGER.exception("Could not stop the terminal")
        try:
            self.workspace.shutdown()
        except Exception:
            LOGGER.exception("Could not finish reading Git status")
        if self._query_handle is not None:
            self._query_handle.cancel()
        try:
            self._ready = True
            self.save_session()
        except Exception:
            LOGGER.exception("Could not save the session while closing")
        deadline = time.monotonic() + 2.5
        for thread in list(self._threads):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            thread.wait(int(remaining * 1000))
        event.accept()

    def current_editor(self) -> SqlEditor | None:
        widget = self.tabs.currentWidget()
        return widget if isinstance(widget, SqlEditor) else None

    def current_connection_id(self) -> str:
        widget = self.tabs.currentWidget()
        if isinstance(widget, (SqlEditor, ParquetView)):
            return widget.connection_id
        return ""

    def _load_worksheets(self) -> None:
        entries = self.session.worksheets or [{}]
        for entry in entries:
            connection_id = str(entry.get("connection_id") or "")
            if connection_id and self._connection(connection_id) is None:
                connection_id = ""
            path = str(entry.get("path") or "")
            sql = entry.get("sql") if isinstance(entry.get("sql"), str) else ""
            saved = sql
            if path and Path(path).is_file():
                try:
                    disk = read_text(path)
                except (OSError, UnicodeDecodeError):
                    disk = None
                if disk is not None and disk != sql:
                    saved = disk
            self.new_worksheet(
                title=str(entry.get("title") or ""),
                sql=sql,
                connection_id=connection_id,
                path=path,
                saved_text=saved,
            )
        if self.tabs.count() == 0:
            self.new_worksheet()

    def _attach_editor(self, editor: SqlEditor) -> None:
        editor.run_statement.connect(lambda: self._execute("statement"))
        editor.textChanged.connect(lambda editor=editor: self._on_editor_changed(editor))
        self.tabs.addTab(editor, editor.sheet_title)
        self.tabs.setCurrentWidget(editor)
        self._refresh_title(editor)
        editor.setFocus()

    def _close_current_tab(self) -> None:
        index = self.tabs.currentIndex()
        if index >= 0:
            self._close_tab(index)

    def _close_tab(self, index: int) -> None:
        widget = self.tabs.widget(index)
        if isinstance(widget, ParquetView):
            if self._query_view is widget and self._query_handle is not None:
                self._query_handle.cancel()
            self.tabs.removeTab(index)
            widget.deleteLater()
            if self.tabs.count() == 0:
                self.new_worksheet()
            return
        editor = widget
        if not isinstance(editor, SqlEditor):
            return
        if editor.file_path and editor.toPlainText() != editor.saved_text:
            box = QMessageBox(self)
            box.setIcon(QMessageBox.Icon.Question)
            box.setWindowTitle("Close worksheet")
            box.setText(f"Save changes to {editor.sheet_title}?")
            box.setStandardButtons(
                QMessageBox.StandardButton.Save
                | QMessageBox.StandardButton.Discard
                | QMessageBox.StandardButton.Cancel
            )
            box.setDefaultButton(QMessageBox.StandardButton.Save)
            choice = box.exec()
            if choice == QMessageBox.StandardButton.Cancel:
                return
            if choice == QMessageBox.StandardButton.Save and not self._save_editor(editor, save_as=False):
                return
        elif not editor.file_path and editor.toPlainText().strip():
            answer = QMessageBox.question(
                self,
                "Close worksheet",
                f"Close {editor.sheet_title} and drop its SQL from this session?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
        self.tabs.removeTab(index)
        editor.deleteLater()
        if self.tabs.count() == 0:
            self.new_worksheet()
        self.mark_dirty()

    def _save_editor(self, editor: SqlEditor, save_as: bool) -> bool:
        path = "" if save_as else editor.file_path
        if not path:
            suggested = str(Path(self._sql_start_dir()) / f"{_file_stem(editor.sheet_title)}.sql")
            path, _ = QFileDialog.getSaveFileName(self, "Save SQL", suggested, "SQL files (*.sql);;All files (*.*)")
            if not path:
                return False
            if Path(path).suffix == "":
                path += ".sql"
        try:
            Path(path).write_text(editor.toPlainText(), encoding="utf-8")
        except OSError as exc:
            QMessageBox.critical(self, "Save SQL", f"Could not save the file.\n\n{exc}")
            return False
        editor.file_path = path
        editor.saved_text = editor.toPlainText()
        editor.sheet_title = Path(path).name
        self.session.settings.last_sql_dir = str(Path(path).parent)
        self._refresh_title(editor)
        self.mark_dirty()
        if self.workspace.contains(path):
            self.workspace.refresh_git()
        self.statusBar().showMessage(f"Saved {path}", 4000)
        return True

    def _sql_to_run(self, editor: SqlEditor, scope: str) -> tuple[str, int] | None:
        plain = editor.toPlainText()
        if scope == "script":
            text, origin = trim_for_execution(plain, 1)
            return (text, origin) if text else None
        cursor = editor.textCursor()
        if cursor.hasSelection():
            raw = plain[cursor.selectionStart() : cursor.selectionEnd()]
            origin = plain.count("\n", 0, cursor.selectionStart()) + 1
            text, origin = trim_for_execution(raw, origin)
            return (text, origin) if text else None
        return statement_for_cursor(plain, cursor.position())

    def _connection_for_run(self) -> Connection | None:
        editor = self.current_editor()
        connection_id = editor.connection_id if editor is not None else ""
        conn = self._connection(connection_id) if connection_id else None
        if conn is not None:
            return conn
        if len(self.session.connections) == 1:
            only = self.session.connections[0]
            if editor is not None:
                editor.connection_id = only.id
                self._sync_combo_from_editor()
            return only
        return None

    def _target_connection_id(self) -> str:
        if self.browser.tree.hasFocus():
            selected = self.browser.selected_connection_id()
            if selected:
                return selected
        editor = self.current_editor()
        if editor is not None and editor.connection_id:
            return editor.connection_id
        selected = self.browser.selected_connection_id()
        if selected:
            return selected
        if len(self.session.connections) == 1:
            return self.session.connections[0].id
        return ""

    def _connection(self, connection_id: str) -> Connection | None:
        for conn in self.session.connections:
            if conn.id == connection_id:
                return conn
        return None

    def _reload_connection_combo(self) -> None:
        current = self.current_connection_id()
        self.connection_combo.blockSignals(True)
        self.connection_combo.clear()
        self.connection_combo.addItem("Select a connection", "")
        for conn in self.session.connections:
            self.connection_combo.addItem(f"{conn.name}  ·  {conn.project_id}", conn.id)
        index = self.connection_combo.findData(current)
        self.connection_combo.setCurrentIndex(index if index >= 0 else 0)
        self.connection_combo.blockSignals(False)
        self.buckets.reload_connections()
        self._refresh_staging_label()
        self._update_window_title()

    def _sync_combo_from_editor(self) -> None:
        current = self.current_connection_id()
        self.connection_combo.blockSignals(True)
        index = self.connection_combo.findData(current)
        self.connection_combo.setCurrentIndex(index if index >= 0 else 0)
        self.connection_combo.blockSignals(False)

    def _on_connection_chosen(self, _index: int) -> None:
        widget = self.tabs.currentWidget()
        if isinstance(widget, ParquetView):
            widget.connection_id = str(self.connection_combo.currentData() or "")
            self._update_window_title()
            return
        editor = self.current_editor()
        if editor is None:
            return
        editor.connection_id = str(self.connection_combo.currentData() or "")
        self._update_window_title()
        self.mark_dirty()

    def _on_tab_changed(self, index: int) -> None:
        widget = self.tabs.widget(index)
        if not isinstance(widget, (SqlEditor, ParquetView)):
            return
        self._sync_combo_from_editor()
        self._update_window_title()

    def _on_editor_changed(self, editor: SqlEditor) -> None:
        self._refresh_title(editor)
        self.mark_dirty()

    def _sql_start_dir(self) -> str:
        selected = self.workspace.selected_directory()
        if selected:
            return selected
        return self.session.settings.last_sql_dir or str(Path.home())

    def _on_workspace_changed(self, path: str) -> None:
        self.session.settings.workspace_path = path
        self.bottom.terminal.set_cwd(path or str(Path.home()))
        if path and not self.session.settings.last_export_dir:
            self.bottom.set_export_directory(path)
        self._update_window_title()
        self.mark_dirty()

    def _on_export_directory(self, path: str) -> None:
        self.session.settings.last_export_dir = path
        self.mark_dirty()

    def _on_terminal_shell(self, shell_id: str) -> None:
        self.session.settings.terminal_shell = shell_id
        self.mark_dirty()

    def _on_fetch_changed(self, value: int) -> None:
        self.session.settings.max_fetch_rows = int(value)
        self.mark_dirty()

    def _update_window_title(self) -> None:
        name = ""
        connection_id = self.current_connection_id()
        if connection_id:
            conn = self._connection(connection_id)
            if conn is not None:
                name = conn.name
        parts = [APP_NAME]
        root = self.workspace.root()
        if root:
            parts.append(Path(root).name)
        if name:
            parts.append(name)
        self.setWindowTitle(" — ".join(parts))

    def _refresh_title(self, editor: SqlEditor) -> None:
        index = self.tabs.indexOf(editor)
        if index < 0:
            return
        dirty = bool(editor.file_path) and editor.toPlainText() != editor.saved_text
        self.tabs.setTabText(index, editor.sheet_title + (" *" if dirty else ""))
        tip = editor.file_path or "Not saved to a file. The text is kept in the local session."
        self.tabs.setTabToolTip(index, tip)

    def _next_query_title(self) -> str:
        titles = set()
        for index in range(self.tabs.count()):
            widget = self.tabs.widget(index)
            if isinstance(widget, SqlEditor):
                titles.add(widget.sheet_title)
        number = 1
        while f"Query {number}" in titles:
            number += 1
        return f"Query {number}"

    def _worksheet_states(self) -> list[dict]:
        items = []
        for index in range(self.tabs.count()):
            editor = self.tabs.widget(index)
            if not isinstance(editor, SqlEditor):
                continue
            items.append(
                {
                    "title": editor.sheet_title,
                    "sql": editor.toPlainText(),
                    "connection_id": editor.connection_id,
                    "path": editor.file_path,
                }
            )
        return items

    def _window_state(self) -> dict:
        try:
            geometry = self.saveGeometry().toBase64().data().decode("ascii")
        except Exception:
            geometry = ""
        return {
            "geometry": geometry,
            "main_split": [int(size) for size in self.main_split.sizes()],
            "editor_split": [int(size) for size in self.editor_split.sizes()],
        }

    def _restore_window(self) -> None:
        window = self.session.window or {}
        restored = False
        geometry = window.get("geometry")
        if isinstance(geometry, str) and geometry:
            try:
                restored = bool(self.restoreGeometry(QByteArray.fromBase64(geometry.encode("ascii"))))
            except Exception:
                LOGGER.exception("Could not restore the window geometry")
                restored = False
        if not restored:
            self.resize(1440, 900)
            screen = self.screen()
            if screen is not None:
                frame = self.frameGeometry()
                frame.moveCenter(screen.availableGeometry().center())
                self.move(frame.topLeft())
        main_sizes = _positive_sizes(window.get("main_split"), 2)
        editor_sizes = _positive_sizes(window.get("editor_split"), 2)
        self.main_split.setSizes(main_sizes or [320, 1100])
        self.editor_split.setSizes(editor_sizes or [560, 320])

    def _remember_history(
        self,
        conn: Connection,
        sql: str,
        *,
        outcome=None,
        error: str | None = None,
        cancelled: bool = False,
    ) -> None:
        if outcome is not None:
            status = "Cancelled" if outcome.cancelled else "OK"
            ok = not outcome.cancelled
            row_count = outcome.returned_rows if outcome.columns else outcome.affected_rows
            total_rows = outcome.total_rows
            elapsed = outcome.elapsed_ms
            message = outcome.summary
            processed = outcome.bytes_processed
        elif cancelled:
            status = "Cancelled"
            ok = False
            row_count = None
            total_rows = None
            elapsed = None
            message = "Query cancelled."
            processed = None
        else:
            status = "Failed"
            ok = False
            row_count = None
            total_rows = None
            elapsed = None
            message = error or "Query failed."
            processed = None
        stored_sql = sql if len(sql) <= HISTORY_SQL_LIMIT else sql[:HISTORY_SQL_LIMIT] + "\n-- truncated in history"
        self.bottom.add_history(
            {
                "at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "connection_id": conn.id,
                "connection_name": conn.name,
                "project_id": conn.project_id,
                "sql": stored_sql,
                "ok": ok,
                "status": status,
                "row_count": row_count,
                "total_rows": total_rows,
                "elapsed_ms": elapsed,
                "bytes_processed": processed,
                "message": message,
            }
        )

    def _end_query_state(self) -> None:
        self._query_active = False
        self._query_queued = False
        self._query_handle = None
        self._query_view = None
        self._set_running(False)

    def _set_running(self, running: bool) -> None:
        self.act_run.setEnabled(not running)
        self.act_script.setEnabled(not running)
        self.act_cancel.setEnabled(running)

    def _busy_inc(self) -> None:
        self._busy += 1
        if self._busy == 1:
            self.progress.show()

    def _busy_dec(self) -> None:
        self._busy = max(0, self._busy - 1)
        if self._busy == 0:
            self.progress.hide()

    @staticmethod
    def _widget_alive(widget: QWidget) -> bool:
        try:
            widget.objectName()
        except RuntimeError:
            return False
        return True

    @staticmethod
    def _editor_alive(editor: SqlEditor) -> bool:
        try:
            editor.document()
        except RuntimeError:
            return False
        return True


def _positive_sizes(value: object, count: int) -> list[int] | None:
    if not isinstance(value, list) or len(value) != count:
        return None
    sizes: list[int] = []
    for item in value:
        if isinstance(item, bool) or not isinstance(item, (int, float)):
            return None
        number = int(item)
        if number <= 0:
            return None
        sizes.append(number)
    return sizes


def _file_stem(title: str) -> str:
    stem = Path(title).stem or "query"
    cleaned = "".join(char if char.isalnum() or char in ("-", "_", " ") else "_" for char in stem).strip()
    return cleaned or "query"
