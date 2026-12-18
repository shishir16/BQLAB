"""Connection, preference, and shortcut dialogs."""

from __future__ import annotations

import uuid
from pathlib import Path

from PyQt6.QtCore import QUrl, Qt
from PyQt6.QtGui import QDesktopServices, QKeyEvent
from PyQt6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QAbstractItemView,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from bqlab.bq import BigQueryError, BigQueryService, format_exception, inspect_key_file
from bqlab.constants import (
    DEFAULT_PARQUET_EXPIRE_DAYS,
    MAX_FETCH_ROWS,
    MAX_PARQUET_EXPIRE_DAYS,
    MIN_FETCH_ROWS,
    MIN_PARQUET_EXPIRE_DAYS,
)
from bqlab.models import AppSettings, Connection
from bqlab.parquet import StagingTable, clean_dataset, clean_project, validate_staging
from bqlab.ui.theme import color, theme_choices
from bqlab.workers import CallThread

_LOCATIONS = (
    ("Default", ""),
    ("US (multi-region)", "US"),
    ("EU (multi-region)", "EU"),
    ("us-central1", "us-central1"),
    ("us-east1", "us-east1"),
    ("us-east4", "us-east4"),
    ("us-east5", "us-east5"),
    ("us-west1", "us-west1"),
    ("us-west2", "us-west2"),
    ("us-west3", "us-west3"),
    ("us-west4", "us-west4"),
    ("northamerica-northeast1", "northamerica-northeast1"),
    ("europe-west1", "europe-west1"),
    ("europe-west2", "europe-west2"),
    ("europe-west3", "europe-west3"),
    ("europe-west4", "europe-west4"),
    ("europe-north1", "europe-north1"),
    ("asia-east1", "asia-east1"),
    ("asia-northeast1", "asia-northeast1"),
    ("asia-southeast1", "asia-southeast1"),
    ("australia-southeast1", "australia-southeast1"),
    ("southamerica-east1", "southamerica-east1"),
)

_LINGERING: list[CallThread] = []


class ConnectionDialog(QDialog):
    def __init__(
        self,
        connections: list[Connection],
        connection: Connection | None = None,
        parent: QWidget | None = None,
        start_dir: str = "",
    ) -> None:
        super().__init__(parent)
        self._connections = connections
        self._original = connection
        self._start_dir = start_dir
        self._id = connection.id if connection is not None else uuid.uuid4().hex
        self._closed = False
        self._test_thread: CallThread | None = None
        self.setWindowTitle("Edit connection" if connection else "New connection")
        self.setMinimumWidth(640)
        self._build()
        if connection is not None:
            self.name_edit.setText(connection.name)
            self.key_edit.setText(connection.key_file)
            self.project_edit.setText(connection.project_id)
            self._set_location(connection.location)
            self._apply_key_file(overwrite_project=False)

    def connection(self) -> Connection:
        return Connection(
            id=self._id,
            name=self.name_edit.text().strip(),
            key_file=self._resolved_key_path(),
            project_id=self.project_edit.text().strip(),
            location=self._location_value(),
        )

    def done(self, code: int) -> None:  # noqa: N802 - Qt API
        self._closed = True
        thread = self._test_thread
        if thread is not None and thread.isRunning():
            try:
                thread.succeeded.disconnect()
                thread.failed.disconnect()
            except (TypeError, RuntimeError):
                pass
            thread.setParent(None)
            _LINGERING.append(thread)
            thread.finished.connect(lambda thread=thread: _drop_thread(thread))
        super().done(code)

    def _build(self) -> None:
        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("Production")
        self.key_edit = QLineEdit()
        self.key_edit.setPlaceholderText(r"C:\keys\service-account.json")
        self.key_edit.setClearButtonEnabled(True)
        self.key_edit.editingFinished.connect(lambda: self._apply_key_file(overwrite_project=False))
        browse = QPushButton("Browse…")
        browse.setObjectName("secondary")
        browse.clicked.connect(self._browse)
        key_row = QWidget()
        key_layout = QHBoxLayout(key_row)
        key_layout.setContentsMargins(0, 0, 0, 0)
        key_layout.addWidget(self.key_edit, 1)
        key_layout.addWidget(browse)

        self.account_label = QLabel("No key file selected.")
        self.account_label.setWordWrap(True)
        self.account_label.setObjectName("hint")
        self.project_edit = QLineEdit()
        self.project_edit.setPlaceholderText("my-gcp-project")
        self.location = QComboBox()
        self.location.setEditable(True)
        for label, value in _LOCATIONS:
            self.location.addItem(label, value)

        form = QFormLayout()
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        form.addRow("Connection name", self.name_edit)
        form.addRow("Authentication JSON", key_row)
        form.addRow("", self.account_label)
        form.addRow("Job project", self.project_edit)
        form.addRow("Location", self.location)

        security = QLabel(
            "The key file stays on this computer. BQ Lab stores only the file path in the local configuration."
        )
        security.setWordWrap(True)
        security.setObjectName("hint")
        location_hint = QLabel(
            "Location is where the query job runs, and it must match the tables you query. "
            "Use US or EU for multi-region datasets, or a region such as us-central1. "
            "Leave Default when your datasets are in the US multi-region. "
            "The job project can differ from the project that owns the service account."
        )
        location_hint.setWordWrap(True)
        location_hint.setObjectName("hint")

        self.status_label = QLabel("Save the connection, or test it first.")
        self.status_label.setWordWrap(True)
        self.test_btn = QPushButton("Test connection")
        self.test_btn.setObjectName("secondary")
        self.test_btn.clicked.connect(self._test)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        save_button = self.buttons.button(QDialogButtonBox.StandardButton.Ok)
        save_button.setText("Save")
        save_button.setDefault(True)
        cancel_button = self.buttons.button(QDialogButtonBox.StandardButton.Cancel)
        cancel_button.setObjectName("secondary")
        self.buttons.accepted.connect(self._save)
        self.buttons.rejected.connect(self.reject)

        button_row = QHBoxLayout()
        button_row.addWidget(self.test_btn)
        button_row.addStretch(1)
        button_row.addWidget(self.buttons)

        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(security)
        layout.addWidget(location_hint)
        layout.addWidget(self.status_label)
        layout.addLayout(button_row)

    def _browse(self) -> None:
        start = self.key_edit.text().strip()
        directory = str(Path(start).parent) if start else self._start_dir
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Authentication JSON file",
            directory,
            "JSON files (*.json);;All files (*.*)",
        )
        if not path:
            return
        self.key_edit.setText(path)
        self._apply_key_file(overwrite_project=True)

    def _apply_key_file(self, overwrite_project: bool) -> None:
        path = self.key_edit.text().strip()
        if not path:
            self.account_label.setText("No key file selected.")
            self.account_label.setStyleSheet("")
            return
        try:
            info = inspect_key_file(path)
        except BigQueryError as exc:
            self.account_label.setText(str(exc))
            self.account_label.setStyleSheet(f"color: {color('error')};")
            return
        self.account_label.setStyleSheet(f"color: {color('ok')};")
        if info.key_type == "service_account":
            who = info.client_email or "service account"
            self.account_label.setText(f"Service account · {who}")
        else:
            self.account_label.setText("Authorized user credentials. Enter the job project yourself.")
        if info.project_id and (overwrite_project or not self.project_edit.text().strip()):
            self.project_edit.setText(info.project_id)

    def _set_location(self, location: str) -> None:
        index = self.location.findData(location)
        if index >= 0:
            self.location.setCurrentIndex(index)
        else:
            self.location.setEditText(location)

    def _location_value(self) -> str:
        text = self.location.currentText().strip()
        index = self.location.findText(text)
        if index >= 0:
            data = self.location.itemData(index)
            if isinstance(data, str):
                return data
        if text.lower() == "default":
            return ""
        if text.upper() in {"US", "EU"}:
            return text.upper()
        return text

    def _resolved_key_path(self) -> str:
        path = Path(self.key_edit.text().strip()).expanduser()
        try:
            return str(path.resolve())
        except OSError:
            return str(path.absolute())

    def _validation_error(self) -> str | None:
        name = self.name_edit.text().strip()
        if not name:
            return "Enter a connection name."
        if len(name) > 80:
            return "Use a connection name of 80 characters or fewer."
        for conn in self._connections:
            if conn.id != self._id and conn.name.casefold() == name.casefold():
                return "A connection with this name already exists."
        path = self.key_edit.text().strip()
        if not path:
            return "Choose an authentication JSON file."
        try:
            inspect_key_file(path)
        except BigQueryError as exc:
            return str(exc)
        if not self.project_edit.text().strip():
            return "Enter the BigQuery project id. A service account key usually fills this in."
        return None

    def _save(self) -> None:
        error = self._validation_error()
        if error:
            self._set_status(error, ok=False)
            return
        self.accept()

    def _test(self) -> None:
        error = self._validation_error()
        if error:
            self._set_status(error, ok=False)
            return
        if self._test_thread is not None and self._test_thread.isRunning():
            return
        conn = self.connection()
        self.test_btn.setEnabled(False)
        self._set_status("Testing connection…", ok=None)
        thread = CallThread(lambda: BigQueryService(conn).ping(), self)
        thread.succeeded.connect(self._test_ok)
        thread.failed.connect(self._test_fail)
        self._test_thread = thread
        thread.start()

    def _test_ok(self, message: object) -> None:
        if self._closed:
            return
        self.test_btn.setEnabled(True)
        self._set_status(str(message), ok=True)

    def _test_fail(self, exc: object) -> None:
        if self._closed:
            return
        self.test_btn.setEnabled(True)
        text = format_exception(exc) if isinstance(exc, BaseException) else str(exc)
        self._set_status(text, ok=False)

    def _set_status(self, text: str, ok: bool | None) -> None:
        shown = text if len(text) < 800 else text[:800] + "…"
        self.status_label.setText(shown)
        self.status_label.setToolTip(text)
        if ok is True:
            ink = color("ok")
        elif ok is False:
            ink = color("error")
        else:
            ink = color("text")
        self.status_label.setStyleSheet(f"color: {ink};")


class PreferencesDialog(QDialog):
    def __init__(self, settings: AppSettings, config_path: Path, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._config_path = config_path
        self.setWindowTitle("Preferences")
        self.setMinimumWidth(560)
        self.rows = QSpinBox()
        self.rows.setRange(MIN_FETCH_ROWS, MAX_FETCH_ROWS)
        self.rows.setValue(settings.max_fetch_rows)
        self.rows.setSingleStep(100)
        self.rows.setGroupSeparatorShown(True)
        self.rows.setAccelerated(True)
        self.theme_combo = QComboBox()
        for theme_id, label in theme_choices():
            self.theme_combo.addItem(label, theme_id)
        selected = self.theme_combo.findData(settings.theme)
        if selected >= 0:
            self.theme_combo.setCurrentIndex(selected)
        self.parquet_project = QLineEdit(settings.parquet_project)
        self.parquet_project.setPlaceholderText("Blank uses the connection project")
        self.parquet_dataset = QLineEdit(settings.parquet_dataset)
        self.parquet_dataset.setPlaceholderText("Dataset for bq_lab tables")
        self.parquet_days = QSpinBox()
        self.parquet_days.setRange(MIN_PARQUET_EXPIRE_DAYS, MAX_PARQUET_EXPIRE_DAYS)
        self.parquet_days.setValue(settings.parquet_expire_days or DEFAULT_PARQUET_EXPIRE_DAYS)
        self.parquet_days.setSuffix(" days")
        hint = QLabel(
            "Rows downloaded into the grid. The default is 2,000. "
            "BigQuery still executes the whole statement, so this limit does not reliably reduce bytes billed. "
            "Filter in the SQL to limit cost. Very high values use more memory on this computer."
        )
        hint.setWordWrap(True)
        hint.setObjectName("hint")
        staging_hint = QLabel(
            "Parquet files are loaded into project.dataset.bq_lab_YYYYMMDD_xxxxxx. "
            "BigQuery deletes each table after the number of days above. "
            "Leave the project blank to use the connection project."
        )
        staging_hint.setWordWrap(True)
        staging_hint.setObjectName("hint")
        path = QLabel(str(config_path))
        path.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        path.setWordWrap(True)
        open_button = QPushButton("Open configuration folder")
        open_button.setObjectName("secondary")
        open_button.clicked.connect(self._open_folder)
        form = QFormLayout()
        form.addRow("Theme", self.theme_combo)
        form.addRow("Fetch limit", self.rows)
        staging_title = QLabel("Parquet staging")
        staging_title.setObjectName("panelHeader")
        form.addRow(staging_title)
        form.addRow("Staging project", self.parquet_project)
        form.addRow("Staging dataset", self.parquet_dataset)
        form.addRow("Delete staging tables after", self.parquet_days)
        form.addRow("Configuration file", path)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Save")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setObjectName("secondary")
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(hint)
        layout.addWidget(staging_hint)
        layout.addWidget(open_button)
        layout.addWidget(buttons)

    def fetch_rows(self) -> int:
        return int(self.rows.value())

    def theme_id(self) -> str:
        return str(self.theme_combo.currentData() or "dark")

    def staging_project(self) -> str:
        return clean_project(self.parquet_project.text())

    def staging_dataset(self) -> str:
        return clean_dataset(self.parquet_dataset.text())

    def expire_days(self) -> int:
        return int(self.parquet_days.value())

    def _save(self) -> None:
        project = self.staging_project()
        dataset = self.staging_dataset()
        error = validate_staging(project, dataset, require_dataset=False)
        if error:
            QMessageBox.warning(self, "Parquet staging", error)
            return
        self.parquet_project.setText(project)
        self.parquet_dataset.setText(dataset)
        self.accept()

    def _open_folder(self) -> None:
        folder = self._config_path.parent
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            QMessageBox.warning(self, "Configuration folder", str(exc))
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))


class ShortcutsDialog(QDialog):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Keyboard shortcuts")
        self.setMinimumWidth(560)
        text = QLabel(
            "<table cellspacing='6'>"
            "<tr><td><b>Ctrl+Enter</b></td><td>Run the current statement, or the selection</td></tr>"
            "<tr><td><b>F5</b></td><td>Run the whole worksheet as one script</td></tr>"
            "<tr><td><b>Esc</b></td><td>Cancel the running query</td></tr>"
            "<tr><td><b>Ctrl+N</b></td><td>New worksheet</td></tr>"
            "<tr><td><b>Ctrl+W</b></td><td>Close worksheet</td></tr>"
            "<tr><td><b>Ctrl+O</b></td><td>Open a SQL file</td></tr>"
            "<tr><td><b>Ctrl+Shift+O</b></td><td>Open a workspace folder</td></tr>"
            "<tr><td><b>Ctrl+S</b></td><td>Save the SQL file</td></tr>"
            "<tr><td><b>Ctrl+Shift+S</b></td><td>Save the SQL file as</td></tr>"
            "<tr><td><b>Ctrl+E</b></td><td>Export the result grid</td></tr>"
            "<tr><td><b>Ctrl+`</b></td><td>Open a terminal in the workspace</td></tr>"
            "<tr><td><b>Ctrl+/</b></td><td>Comment or uncomment the selected lines</td></tr>"
            "<tr><td><b>Ctrl+Shift+N</b></td><td>New connection</td></tr>"
            "<tr><td><b>Ctrl+R</b></td><td>Refresh the selected browser node</td></tr>"
            "<tr><td><b>Ctrl+,</b></td><td>Preferences, including the theme</td></tr>"
            "</table>"
            "<p>Tab indents the selected lines. Shift+Tab removes one indent.</p>"
        )
        text.setTextFormat(Qt.TextFormat.RichText)
        text.setWordWrap(True)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        buttons.accepted.connect(self.accept)
        layout = QVBoxLayout(self)
        layout.addWidget(text)
        layout.addWidget(buttons)

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802 - Qt API
        if event.key() == Qt.Key.Key_Escape:
            self.reject()
            return
        super().keyPressEvent(event)


class ParquetTargetDialog(QDialog):
    """Where parquet files are loaded, and how long BigQuery keeps those tables."""

    def __init__(self, settings: AppSettings, *, require_dataset: bool, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._require_dataset = require_dataset
        self.setWindowTitle("Parquet staging")
        self.setMinimumWidth(520)
        self.project = QLineEdit(settings.parquet_project)
        self.project.setPlaceholderText("Blank uses the connection project")
        self.dataset = QLineEdit(settings.parquet_dataset)
        self.dataset.setPlaceholderText("Dataset for bq_lab tables")
        self.days = QSpinBox()
        self.days.setRange(MIN_PARQUET_EXPIRE_DAYS, MAX_PARQUET_EXPIRE_DAYS)
        self.days.setValue(settings.parquet_expire_days or DEFAULT_PARQUET_EXPIRE_DAYS)
        self.days.setSuffix(" days")
        note = QLabel(
            "Each parquet file is loaded into project.dataset.bq_lab_YYYYMMDD_xxxxxx. "
            "BigQuery deletes the table after this many days. "
            "Storage → Delete Old Staging Tables removes any bq_lab tables that are already older than that."
        )
        note.setWordWrap(True)
        note.setObjectName("hint")
        form = QFormLayout()
        form.addRow("Project", self.project)
        form.addRow("Dataset", self.dataset)
        form.addRow("Keep tables for", self.days)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Save")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setObjectName("secondary")
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addWidget(note)
        layout.addLayout(form)
        layout.addWidget(buttons)

    def project_id(self) -> str:
        return clean_project(self.project.text())

    def dataset_id(self) -> str:
        return clean_dataset(self.dataset.text())

    def expire_days(self) -> int:
        return int(self.days.value())

    def _save(self) -> None:
        project = self.project_id()
        dataset = self.dataset_id()
        error = validate_staging(project, dataset, require_dataset=self._require_dataset)
        if error:
            QMessageBox.warning(self, "Parquet staging", error)
            return
        self.project.setText(project)
        self.dataset.setText(dataset)
        self.accept()


class StagingCleanupDialog(QDialog):
    def __init__(
        self,
        project: str,
        dataset: str,
        days: int,
        tables: list[StagingTable],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Delete old staging tables")
        self.setMinimumWidth(640)
        self.setMinimumHeight(360)
        note = QLabel(
            f"These bq_lab tables in {project}.{dataset} were created more than {days} days ago. "
            "Tables with an expiration date are also removed by BigQuery itself. "
            "Checked tables will be deleted."
        )
        note.setWordWrap(True)
        self.table = QTableWidget(len(tables), 2)
        self.table.setHorizontalHeaderLabels(["Table", "Created"])
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        for row, item in enumerate(tables):
            name = QTableWidgetItem(item.name)
            name.setFlags(name.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            name.setCheckState(Qt.CheckState.Checked)
            self.table.setItem(row, 0, name)
            self.table.setItem(row, 1, QTableWidgetItem(item.created))
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Delete selected")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setObjectName("secondary")
        buttons.accepted.connect(self._confirm)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addWidget(note)
        layout.addWidget(self.table, 1)
        layout.addWidget(buttons)

    def selected_names(self) -> list[str]:
        names: list[str] = []
        for row in range(self.table.rowCount()):
            item = self.table.item(row, 0)
            if item is not None and item.checkState() == Qt.CheckState.Checked:
                names.append(item.text())
        return names

    def _confirm(self) -> None:
        names = self.selected_names()
        if not names:
            QMessageBox.information(self, "Delete old staging tables", "Select at least one table.")
            return
        self.accept()


def _drop_thread(thread: CallThread) -> None:
    if thread in _LINGERING:
        _LINGERING.remove(thread)
