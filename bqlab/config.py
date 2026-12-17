"""Load and save connections, worksheets, and preferences on this computer."""

from __future__ import annotations

import json
import os
import sys
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from bqlab.constants import HISTORY_LIMIT
from bqlab.models import AppSettings, Connection


def config_dir() -> Path:
    """Directory that holds config.json. Override with BQLAB_CONFIG_DIR."""
    override = os.environ.get("BQLAB_CONFIG_DIR", "").strip()
    if override:
        return Path(override).expanduser()
    if sys.platform == "win32":
        root = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        return Path(root) / "BQLab"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "BQLab"
    xdg = os.environ.get("XDG_CONFIG_HOME", "").strip()
    base = Path(xdg) if xdg else Path.home() / ".config"
    return base / "bqlab"


@dataclass
class Session:
    settings: AppSettings = field(default_factory=AppSettings)
    connections: list[Connection] = field(default_factory=list)
    worksheets: list[dict] = field(default_factory=list)
    history: list[dict] = field(default_factory=list)
    window: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "version": 1,
            "settings": self.settings.to_dict(),
            "connections": [conn.to_dict() for conn in self.connections],
            "worksheets": self.worksheets,
            "history": self.history[:HISTORY_LIMIT],
            "window": self.window,
        }


class ConfigStore:
    def __init__(self, directory: Path | None = None) -> None:
        self.directory = directory or config_dir()
        self.path = self.directory / "config.json"
        self.load_warning = ""
        self.can_save = True

    def load(self) -> Session:
        if not self.path.is_file():
            return Session()
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            backup = self.path.with_name("config.json.bak")
            try:
                self.path.replace(backup)
            except OSError as exc:
                self.can_save = False
                self.load_warning = f"The configuration file could not be read ({exc})."
                return Session()
            self.load_warning = (
                "The configuration file was not valid JSON, so it was moved to "
                f"{backup.name}. Enter your connections again."
            )
            return Session()
        except OSError as exc:
            self.can_save = False
            self.load_warning = f"The configuration file could not be read ({exc})."
            return Session()
        if not isinstance(raw, dict):
            self.load_warning = "The configuration file had an unexpected layout and was ignored."
            return Session()
        return _session_from_dict(raw)

    def save(self, session: Session) -> None:
        if not self.can_save:
            return
        self.directory.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(session.to_dict(), indent=2, ensure_ascii=False) + "\n"
        temporary = self.path.with_suffix(".json.tmp")
        temporary.write_text(payload, encoding="utf-8")
        temporary.replace(self.path)


def _session_from_dict(raw: dict) -> Session:
    settings = AppSettings.from_dict(raw.get("settings") if isinstance(raw.get("settings"), dict) else {})
    connections: list[Connection] = []
    seen: set[str] = set()
    entries = raw.get("connections")
    if isinstance(entries, list):
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            conn = Connection.from_dict(entry)
            if not conn.name or not conn.key_file or not conn.project_id:
                continue
            if not conn.id or conn.id in seen:
                conn.id = uuid.uuid4().hex
            seen.add(conn.id)
            connections.append(conn)
    window = raw.get("window") if isinstance(raw.get("window"), dict) else {}
    return Session(
        settings=settings,
        connections=connections,
        worksheets=_worksheets(raw.get("worksheets")),
        history=_history(raw.get("history")),
        window=window,
    )


def _worksheets(raw: object) -> list[dict]:
    if not isinstance(raw, list):
        return []
    items: list[dict] = []
    for entry in raw[:30]:
        if not isinstance(entry, dict):
            continue
        sql = entry.get("sql")
        items.append(
            {
                "title": str(entry.get("title") or "Query"),
                "sql": sql if isinstance(sql, str) else "",
                "connection_id": str(entry.get("connection_id") or ""),
                "path": str(entry.get("path") or ""),
            }
        )
    return items


def _history(raw: object) -> list[dict]:
    if not isinstance(raw, list):
        return []
    items: list[dict] = []
    for entry in raw[:HISTORY_LIMIT]:
        if isinstance(entry, dict) and isinstance(entry.get("sql", ""), str):
            items.append(dict(entry))
    return items
