"""Folder workspace whose SQL files can be committed from the terminal."""

from __future__ import annotations

from pathlib import Path

from PyQt6.QtCore import QDir, QModelIndex, QSortFilterProxyModel, Qt, QThread, pyqtSignal
from PyQt6.QtGui import QFileSystemModel
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QFileDialog,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QMenu,
    QMessageBox,
    QPushButton,
    QStackedWidget,
    QTreeView,
    QVBoxLayout,
    QWidget,
)

from bqlab.gitinfo import GitInfo, inspect_git

_HIDDEN = {
    ".git",
    ".hg",
    ".svn",
    ".venv",
    "venv",
    "__pycache__",
    "node_modules",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
}
_TEXT_SUFFIXES = {
    ".sql",
    ".txt",
    ".json",
    ".md",
    ".py",
    ".csv",
    ".yml",
    ".yaml",
    ".xml",
    ".sh",
    ".ps1",
    ".bat",
    ".cfg",
    ".ini",
    ".toml",
    ".ddl",
}


class _HideNoise(QSortFilterProxyModel):
    def filterAcceptsRow(self, source_row: int, source_parent: QModelIndex) -> bool:  # noqa: N802
        model = self.sourceModel()
        index = model.index(source_row, 0, source_parent)
        name = model.fileName(index) if isinstance(model, QFileSystemModel) else ""
        return name not in _HIDDEN


class _GitThread(QThread):
    done = pyqtSignal(object)

    def __init__(self, path: str) -> None:
        super().__init__()
        self.path = path

    def run(self) -> None:
        self.done.emit(inspect_git(self.path))


class WorkspacePanel(QWidget):
    changed = pyqtSignal(str)
    file_open_requested = pyqtSignal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._root = ""
        self._git_token = 0
        self._git_thread: _GitThread | None = None
        self.banner = QLabel(
            "Open a folder to use it as the workspace. "
            "Save SQL files there, then commit and push them from the terminal."
        )
        self.banner.setWordWrap(True)
        self.banner.setObjectName("hint")
        self.banner.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        open_button = QPushButton("Open")
        open_button.setObjectName("secondary")
        open_button.clicked.connect(lambda: self.choose_and_open())
        self._close_button = QPushButton("Close")
        self._close_button.setObjectName("secondary")
        self._close_button.clicked.connect(self.close_workspace)
        new_button = QPushButton("New SQL file")
        new_button.setObjectName("secondary")
        new_button.clicked.connect(self.prompt_new_sql)
        refresh_button = QPushButton("Refresh")
        refresh_button.setObjectName("secondary")
        refresh_button.clicked.connect(self.refresh_git)
        row = QHBoxLayout()
        row.addWidget(open_button)
        row.addWidget(self._close_button)
        row.addWidget(new_button)
        row.addWidget(refresh_button)
        row.addStretch(1)

        self._model = QFileSystemModel(self)
        self._model.setFilter(QDir.Filter.AllEntries | QDir.Filter.NoDotAndDotDot | QDir.Filter.Hidden)
        self._model.setReadOnly(True)
        self._model.directoryLoaded.connect(self._directory_loaded)
        self._proxy = _HideNoise(self)
        self._proxy.setSourceModel(self._model)
        self.tree = QTreeView()
        self.tree.setModel(self._proxy)
        for column in (1, 2, 3):
            self.tree.hideColumn(column)
        self.tree.setHeaderHidden(True)
        self.tree.setAnimated(True)
        self.tree.setUniformRowHeights(True)
        self.tree.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.tree.doubleClicked.connect(self._activate)
        self.tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._menu)

        placeholder = QLabel("No workspace is open.\nChoose a clone of your SQL repository.")
        placeholder.setAlignment(Qt.AlignmentFlag.AlignCenter)
        placeholder.setWordWrap(True)
        self._stack = QStackedWidget()
        self._stack.addWidget(placeholder)
        self._stack.addWidget(self.tree)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.addWidget(self.banner)
        layout.addLayout(row)
        layout.addWidget(self._stack, 1)
        self._sync_buttons()

    def root(self) -> str:
        return self._root

    def choose_and_open(self, start: str = "") -> None:
        if not isinstance(start, str):
            start = self._root
        folder = QFileDialog.getExistingDirectory(self, "Open workspace", start or str(Path.home()))
        if folder:
            self.open_path(folder)

    def open_path(self, path: str) -> bool:
        folder = Path(path).expanduser()
        if not folder.is_dir():
            return False
        self._root = str(folder.resolve())
        self._model.setRootPath(self._root)
        index = self._model.index(self._root)
        if index.isValid():
            self.tree.setRootIndex(self._proxy.mapFromSource(index))
        self._stack.setCurrentWidget(self.tree)
        self.banner.setText("Reading Git status…")
        self._sync_buttons()
        self.refresh_git()
        self.changed.emit(self._root)
        return True

    def close_workspace(self) -> None:
        if not self._root:
            return
        self._root = ""
        self._git_token += 1
        self._model.setRootPath("")
        self._stack.setCurrentIndex(0)
        self.banner.setText(
            "Open a folder to use it as the workspace. "
            "Save SQL files there, then commit and push them from the terminal."
        )
        self._sync_buttons()
        self.changed.emit("")

    def refresh_git(self) -> None:
        if not self._root:
            return
        self._git_token += 1
        token = self._git_token
        thread = _GitThread(self._root)
        thread.setParent(self)
        self._git_thread = thread
        thread.done.connect(lambda info, token=token: self._apply_git(token, info))
        thread.finished.connect(thread.deleteLater)
        thread.start()

    def contains(self, path: str) -> bool:
        if not self._root or not path:
            return False
        try:
            Path(path).resolve().relative_to(Path(self._root).resolve())
        except (OSError, ValueError):
            return False
        return True

    def selected_directory(self) -> str:
        if not self._root:
            return ""
        index = self.tree.currentIndex()
        if not index.isValid():
            return self._root
        source = self._proxy.mapToSource(index)
        file_path = Path(self._model.filePath(source))
        if file_path.is_dir():
            return str(file_path)
        return str(file_path.parent)

    def prompt_new_sql(self) -> str:
        if not self._root:
            QMessageBox.information(self, "New SQL file", "Open a workspace folder first.")
            return ""
        name, accepted = QInputDialog.getText(self, "New SQL file", "File name inside the workspace:")
        if not accepted:
            return ""
        relative = _safe_relative(name)
        if relative is None:
            QMessageBox.warning(self, "New SQL file", "Use a file name inside the workspace, without .. in the path.")
            return ""
        if relative.suffix.lower() != ".sql":
            relative = relative.with_suffix(relative.suffix + ".sql")
        directory = Path(self.selected_directory() or self._root)
        if not self.contains(str(directory)):
            directory = Path(self._root)
        destination = directory / relative
        if not self.contains(str(destination)):
            QMessageBox.warning(self, "New SQL file", "That path is outside the workspace.")
            return ""
        if destination.exists():
            answer = QMessageBox.question(
                self,
                "New SQL file",
                f"{destination.name} already exists. Open it?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.Yes,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return ""
            self.file_open_requested.emit(str(destination))
            return str(destination)
        created = self._write_sql(destination)
        if not created:
            return ""
        self.file_open_requested.emit(created)
        return created

    def create_sql_file(self, relative_name: str) -> str:
        """Create an empty .sql file inside the workspace and return its path."""
        if not self._root:
            return ""
        relative = _safe_relative(relative_name)
        if relative is None:
            return ""
        if relative.suffix.lower() != ".sql":
            suffix = ".sql" if not relative.suffix else relative.suffix + ".sql"
            relative = relative.with_suffix(suffix)
        destination = Path(self._root) / relative
        if not self.contains(str(destination)):
            return ""
        if destination.exists():
            return str(destination)
        return self._write_sql(destination)

    def shutdown(self) -> None:
        self._git_token += 1
        for thread in self.findChildren(_GitThread):
            try:
                running = thread.isRunning()
            except RuntimeError:
                continue
            if running:
                thread.wait(3000)

    def _write_sql(self, destination: Path) -> str:
        try:
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_text("", encoding="utf-8")
        except OSError as exc:
            QMessageBox.critical(self, "New SQL file", str(exc))
            return ""
        self.refresh_git()
        return str(destination)

    def git_summary(self) -> str:
        return self.banner.text()

    def _apply_git(self, token: int, info: object) -> None:
        if token != self._git_token or not self._root or not isinstance(info, GitInfo):
            return
        self.banner.setText(info.summary())

    def _directory_loaded(self, path: str) -> None:
        if not self._root:
            return
        try:
            same = Path(path).resolve() == Path(self._root).resolve()
        except OSError:
            same = False
        if not same:
            return
        index = self._model.index(self._root)
        if index.isValid():
            self.tree.setRootIndex(self._proxy.mapFromSource(index))

    def _activate(self, index) -> None:
        source = self._proxy.mapToSource(index)
        if self._model.isDir(source):
            return
        self.file_open_requested.emit(self._model.filePath(source))

    def _menu(self, pos) -> None:
        menu = QMenu(self)
        menu.addAction("New SQL file", self.prompt_new_sql)
        menu.addAction("Refresh", self.refresh_git)
        index = self.tree.indexAt(pos)
        path = ""
        if index.isValid():
            path = self._model.filePath(self._proxy.mapToSource(index))
            menu.addSeparator()
            menu.addAction("Copy path", lambda path=path: QApplication_clipboard(path))
            if path and not self._model.isDir(self._proxy.mapToSource(index)):
                menu.addAction("Open", lambda path=path: self.file_open_requested.emit(path))
            menu.addAction("Delete", lambda path=path: self._delete(path))
        menu.exec(self.tree.viewport().mapToGlobal(pos))

    def _delete(self, path: str) -> None:
        if not path or not self.contains(path):
            return
        target = Path(path)
        answer = QMessageBox.question(
            self,
            "Delete",
            f"Delete {target.name} from disk?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            if target.is_dir():
                target.rmdir()
            else:
                target.unlink()
        except OSError as exc:
            QMessageBox.warning(self, "Delete", str(exc))
            return
        self.refresh_git()

    def _sync_buttons(self) -> None:
        self._close_button.setEnabled(bool(self._root))


def _safe_relative(name: str) -> Path | None:
    text = name.strip().replace("\\", "/")
    if not text or text.startswith("/"):
        return None
    parts = [part for part in text.split("/") if part not in ("", ".")]
    if not parts or any(part == ".." for part in parts):
        return None
    if any(any(char in part for char in '<>:"|?*') for part in parts):
        return None
    return Path(*parts)


def QApplication_clipboard(text: str) -> None:
    from PyQt6.QtWidgets import QApplication

    QApplication.clipboard().setText(text)
