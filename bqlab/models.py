"""Data objects shared by the BigQuery layer and the desktop UI."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field

from bqlab.constants import (
    DEFAULT_FETCH_ROWS,
    DEFAULT_PARQUET_EXPIRE_DAYS,
    clamp_expire_days,
    clamp_fetch_rows,
)


@dataclass
class Connection:
    id: str
    name: str
    key_file: str
    project_id: str
    location: str = ""

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> Connection:
        return cls(
            id=str(data.get("id") or ""),
            name=str(data.get("name") or "").strip(),
            key_file=str(data.get("key_file") or "").strip(),
            project_id=str(data.get("project_id") or "").strip(),
            location=str(data.get("location") or "").strip(),
        )


@dataclass
class AppSettings:
    max_fetch_rows: int = DEFAULT_FETCH_ROWS
    last_key_dir: str = ""
    last_sql_dir: str = ""
    workspace_path: str = ""
    last_export_dir: str = ""
    terminal_shell: str = ""
    theme: str = "dark"
    parquet_project: str = ""
    parquet_dataset: str = ""
    parquet_expire_days: int = DEFAULT_PARQUET_EXPIRE_DAYS

    def to_dict(self) -> dict:
        return {
            "max_fetch_rows": self.max_fetch_rows,
            "last_key_dir": self.last_key_dir,
            "last_sql_dir": self.last_sql_dir,
            "workspace_path": self.workspace_path,
            "last_export_dir": self.last_export_dir,
            "terminal_shell": self.terminal_shell,
            "theme": self.theme,
            "parquet_project": self.parquet_project,
            "parquet_dataset": self.parquet_dataset,
            "parquet_expire_days": self.parquet_expire_days,
        }

    @classmethod
    def from_dict(cls, data: dict | None) -> AppSettings:
        data = data or {}
        return cls(
            max_fetch_rows=clamp_fetch_rows(data.get("max_fetch_rows", DEFAULT_FETCH_ROWS)),
            last_key_dir=str(data.get("last_key_dir") or ""),
            last_sql_dir=str(data.get("last_sql_dir") or ""),
            workspace_path=str(data.get("workspace_path") or ""),
            last_export_dir=str(data.get("last_export_dir") or ""),
            terminal_shell=str(data.get("terminal_shell") or ""),
            theme=_theme_id(data.get("theme")),
            parquet_project=str(data.get("parquet_project") or "").strip().lower(),
            parquet_dataset=str(data.get("parquet_dataset") or "").strip(),
            parquet_expire_days=clamp_expire_days(data.get("parquet_expire_days", DEFAULT_PARQUET_EXPIRE_DAYS)),
        )


def _theme_id(value: object) -> str:
    from bqlab.ui.theme import normalize_theme

    return normalize_theme(str(value or ""))


@dataclass(frozen=True)
class DatasetInfo:
    project: str
    dataset_id: str


@dataclass(frozen=True)
class TableInfo:
    project: str
    dataset: str
    table_id: str
    table_type: str


@dataclass
class FieldInfo:
    name: str
    field_type: str
    mode: str
    description: str
    fields: list[FieldInfo] = field(default_factory=list)


@dataclass
class ObjectSchema:
    connection_id: str
    project: str
    dataset: str
    table: str
    table_type: str
    num_rows: int | None
    num_bytes: int | None
    description: str
    partitioning: str
    clustering: str
    created: str
    modified: str
    view_sql: str
    fields: list[FieldInfo]


@dataclass
class QueryOutcome:
    columns: list[str]
    column_types: list[str]
    rows: list[list[object]]
    returned_rows: int
    total_rows: int | None
    truncated: bool
    elapsed_ms: int
    bytes_processed: int | None
    bytes_billed: int | None
    cache_hit: bool
    job_id: str
    statement_type: str
    affected_rows: int | None
    cancelled: bool
    summary: str
