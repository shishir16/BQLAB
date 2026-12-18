"""SQL box and paged grid for a parquet file loaded into BigQuery."""

from __future__ import annotations

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from bqlab.bq import QueryPage
from bqlab.constants import PARQUET_PAGE_ROWS
from bqlab.parquet import can_go_forward, page_label, staging_query
from bqlab.ui.results import ResultView
from bqlab.ui.theme import mono_font


class ParquetView(QWidget):
    run_requested = pyqtSignal()
    previous_requested = pyqtSignal()
    next_requested = pyqtSignal()

    def __init__(
        self,
        *,
        connection_id: str,
        uri: str,
        project: str,
        dataset: str,
        table: str,
        location: str,
        notice: str,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.connection_id = connection_id
        self.uri = uri
        self.table_project = project
        self.table_dataset = dataset
        self.table_id = table
        self.location = location
        self.job_id = ""
        self.job_location = location
        self.page = 0
        self.total_rows: int | None = None
        self.page_rows = 0
        self.loaded_sql = ""
        self._busy = False

        self.header = QLabel(f"{uri}\n{project}.{dataset}.{table}")
        self.header.setWordWrap(True)
        self.header.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.notice = QLabel(notice)
        self.notice.setWordWrap(True)
        self.notice.setObjectName("hint")
        self.sql = QPlainTextEdit()
        self.sql.setFont(mono_font(11))
        self.sql.setPlainText(staging_query(project, dataset, table))
        self.sql.setFixedHeight(88)
        self.sql.setToolTip("Edit the statement and run it against the BigQuery connection. Ctrl+Enter runs it.")
        self.sql.textChanged.connect(self._sync_buttons)
        self.run_button = QPushButton("Run")
        self.run_button.clicked.connect(self.run_requested.emit)
        self.prev_button = QPushButton("Previous")
        self.prev_button.setObjectName("secondary")
        self.prev_button.clicked.connect(self.previous_requested.emit)
        self.next_button = QPushButton("Next")
        self.next_button.setObjectName("secondary")
        self.next_button.clicked.connect(self.next_requested.emit)
        self.page_label = QLabel("500 rows per page")
        self.status = QLabel("Run the statement to read the first 500 rows.")
        self.status.setWordWrap(True)
        self.status.setObjectName("hint")
        self.grid = ResultView()

        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)
        layout.addWidget(self.header)
        layout.addWidget(self.notice)
        layout.addWidget(self.sql)
        buttons = QHBoxLayout()
        buttons.addWidget(self.run_button)
        buttons.addWidget(self.prev_button)
        buttons.addWidget(self.next_button)
        buttons.addWidget(self.page_label, 1)
        layout.addLayout(buttons)
        layout.addWidget(self.status)
        layout.addWidget(self.grid, 1)
        self._sync_buttons()

    def sql_text(self) -> str:
        return self.sql.toPlainText()

    def sql_dirty(self) -> bool:
        if not self.loaded_sql:
            return False
        return self.sql_text().strip() != self.loaded_sql.strip()

    def set_busy(self, busy: bool) -> None:
        self._busy = busy
        self.sql.setReadOnly(busy)
        self._sync_buttons()

    def show_page(self, outcome: QueryPage, sql: str) -> None:
        self.loaded_sql = sql.strip()
        self.job_id = outcome.job_id
        self.job_location = outcome.job_location or self.location
        self.page = outcome.page
        self.total_rows = outcome.total_rows
        self.page_rows = len(outcome.rows)
        self.grid.show_rows(
            outcome.columns,
            outcome.column_types,
            outcome.rows,
            row_offset=outcome.page * outcome.page_size,
        )
        self.page_label.setText(page_label(outcome.page, outcome.page_size, len(outcome.rows), outcome.total_rows))
        self.status.setText(outcome.summary)
        self._sync_buttons()

    def refresh_theme(self) -> None:
        self.grid.viewport().update()

    def _sync_buttons(self) -> None:
        idle = not self._busy
        self.run_button.setEnabled(idle)
        paging = idle and bool(self.job_id) and not self.sql_dirty()
        self.prev_button.setEnabled(paging and self.page > 0)
        self.next_button.setEnabled(
            paging and can_go_forward(self.page, PARQUET_PAGE_ROWS, self.page_rows, self.total_rows)
        )
