"""Application entry point."""

from __future__ import annotations

import logging
import sys
import traceback
from logging.handlers import RotatingFileHandler

from bqlab import __version__
from bqlab.config import config_dir


def main(argv: list[str] | None = None) -> int:
    if sys.version_info < (3, 10):
        print("BQ Lab requires Python 3.10 or newer.", file=sys.stderr)
        return 1
    configure_logging()
    logging.getLogger("bqlab").info("Starting BQ Lab %s", __version__)
    try:
        from PyQt6.QtCore import Qt
        from PyQt6.QtWidgets import QApplication, QMessageBox
    except ImportError:
        print("PyQt6 is not installed. Run run.bat, run.ps1, or run.sh.", file=sys.stderr)
        return 1

    QApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication(sys.argv if argv is None else argv)
    from bqlab.ui.icons import app_icon
    from bqlab.ui.theme import apply_theme

    apply_theme(app)
    app.setApplicationName("BQ Lab")
    app.setOrganizationName("BQLab")
    app.setWindowIcon(app_icon())
    _install_excepthook()
    try:
        from bqlab.config import ConfigStore
        from bqlab.ui.main_window import MainWindow
    except Exception as exc:
        QMessageBox.critical(
            None,
            "BQ Lab",
            "BQ Lab could not load its dependencies.\n\n"
            f"{exc}\n\nInstall them with run.bat, or with:\n"
            "pip install -r requirements.txt",
        )
        logging.getLogger("bqlab").exception("Import failed")
        return 1

    store = ConfigStore()
    session = store.load()
    apply_theme(app, session.settings.theme)
    window = MainWindow(store, session)
    window.show()
    if store.load_warning:
        QMessageBox.warning(window, "Configuration", store.load_warning)
    return app.exec()


def configure_logging() -> None:
    directory = config_dir() / "logs"
    try:
        directory.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(
            directory / "bqlab.log",
            maxBytes=1_000_000,
            backupCount=3,
            encoding="utf-8",
        )
    except OSError:
        logging.basicConfig(level=logging.INFO)
        return
    logging.basicConfig(
        level=logging.INFO,
        handlers=[handler],
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )


def _install_excepthook() -> None:
    from PyQt6.QtWidgets import QMessageBox

    def hook(exc_type, exc, tb) -> None:
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc, tb)
            return
        logging.getLogger("bqlab").critical("Unhandled exception", exc_info=(exc_type, exc, tb))
        text = "".join(traceback.format_exception(exc_type, exc, tb))[-3500:]
        try:
            QMessageBox.critical(None, "BQ Lab", "An unexpected error occurred.\n\n" + text)
        except Exception:
            sys.__excepthook__(exc_type, exc, tb)

    sys.excepthook = hook
