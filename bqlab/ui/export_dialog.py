"""Choose a file and a format for the current result grid."""

from __future__ import annotations

from pathlib import Path

from PyQt6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
)

FORMATS = (
    ("csv", "CSV (.csv)", ".csv"),
    ("xlsx", "Excel workbook (.xlsx)", ".xlsx"),
    ("json", "JSON (.json)", ".json"),
    ("tab", "Tab-delimited text (.txt)", ".txt"),
    ("pipe", "Pipe-delimited text (.txt)", ".txt"),
    ("parquet", "Parquet (.parquet)", ".parquet"),
)


class ExportDialog(QDialog):
    def __init__(self, directory: str, row_count: int, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Export results")
        self.setMinimumWidth(520)
        self._directory = directory or str(Path.home())
        self.format_combo = QComboBox()
        for kind, label, _suffix in FORMATS:
            self.format_combo.addItem(label, kind)
        self.path_edit = QLineEdit(str(Path(self._directory) / "results.csv"))
        browse = QPushButton("Browse…")
        browse.setObjectName("secondary")
        browse.clicked.connect(self._browse)
        path_row = QHBoxLayout()
        path_row.addWidget(self.path_edit, 1)
        path_row.addWidget(browse)
        rows = "1 row" if row_count == 1 else f"{row_count:,} rows"
        note = QLabel(
            f"{rows} will be written, using the current sort order. "
            "Empty cells are null. NUMERIC values are kept as text in Excel, JSON, and Parquet."
        )
        note.setWordWrap(True)
        note.setObjectName("hint")
        form = QFormLayout()
        form.addRow("Format", self.format_combo)
        form.addRow("File", path_row)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addWidget(note)
        layout.addLayout(form)
        layout.addWidget(buttons)
        self.format_combo.currentIndexChanged.connect(self._sync_suffix)
        self._kind = "csv"
        self._path = ""

    def choice(self) -> tuple[str, str]:
        return self._path, self._kind

    def _sync_suffix(self) -> None:
        suffix = _suffix_for(str(self.format_combo.currentData() or "csv"))
        path = Path(self.path_edit.text().strip() or "results")
        self.path_edit.setText(str(path.with_suffix(suffix)))

    def _browse(self) -> None:
        kind = str(self.format_combo.currentData() or "csv")
        suffix = _suffix_for(kind)
        label = self.format_combo.currentText()
        suggested = self.path_edit.text().strip() or str(Path(self._directory) / f"results{suffix}")
        path, _selected = QFileDialog.getSaveFileName(
            self,
            "Export results",
            suggested,
            f"{label} (*{suffix});;All files (*.*)",
        )
        if path:
            if Path(path).suffix == "":
                path += suffix
            self.path_edit.setText(path)

    def _accept(self) -> None:
        kind = str(self.format_combo.currentData() or "")
        path = self.path_edit.text().strip()
        if not kind or not path:
            return
        suffix = _suffix_for(kind)
        if Path(path).suffix == "":
            path += suffix
        self._kind = kind
        self._path = path
        self.accept()


def _suffix_for(kind: str) -> str:
    for key, _label, suffix in FORMATS:
        if key == kind:
            return suffix
    return ".csv"
