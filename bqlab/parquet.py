"""Names, SQL, and paging rules for parquet files loaded into BigQuery."""

from __future__ import annotations

import re
import secrets
from dataclasses import dataclass
from datetime import datetime

from bqlab.constants import PARQUET_PAGE_ROWS, clamp_expire_days
from bqlab.sqltext import quote_if_needed

_PROJECT = re.compile(r"^[a-z][a-z0-9-]{1,61}[a-z0-9]$")
_DATASET = re.compile(r"^[A-Za-z0-9_]{1,1024}$")
_STAGING_TABLE = re.compile(r"^bq_lab_\d{8}_[0-9a-f]{4,16}$")


@dataclass(frozen=True)
class StagingTable:
    name: str
    created: str


def clean_project(value: str) -> str:
    return value.strip().lower()


def clean_dataset(value: str) -> str:
    return value.strip()


def validate_staging(project: str, dataset: str, *, require_dataset: bool) -> str | None:
    """Return an error message, or None when the staging target can be saved."""
    if project and _PROJECT.fullmatch(project) is None:
        return (
            "Project ids use lowercase letters, numbers, and hyphens, "
            "and cannot start or end with a hyphen."
        )
    if not dataset:
        if require_dataset:
            return "Enter the dataset that should hold the parquet tables."
        return None
    if _DATASET.fullmatch(dataset) is None:
        return "Dataset ids use letters, numbers, and underscores."
    return None


def staging_table_name(moment: datetime | None = None, token: str | None = None) -> str:
    """bq_lab_{yyyymmdd}_{random} — the random part keeps same-day loads apart."""
    when = moment or datetime.now()
    suffix = token or secrets.token_hex(3)
    if re.fullmatch(r"[0-9a-f]{4,16}", suffix) is None:
        suffix = secrets.token_hex(3)
    return f"bq_lab_{when:%Y%m%d}_{suffix}"


def is_staging_table_name(name: str) -> bool:
    return _STAGING_TABLE.fullmatch(name or "") is not None


def is_parquet_name(name: str) -> bool:
    from urllib.parse import unquote

    path = unquote(str(name).split("?", 1)[0]).rstrip("/")
    return path.lower().endswith(".parquet")


def staging_query(project: str, dataset: str, table: str) -> str:
    return (
        f"select * from {quote_if_needed(project)}.{quote_if_needed(dataset)}.{quote_if_needed(table)} "
        "where 1 = 1"
    )


def staging_cleanup_sql(project: str, dataset: str, days: int) -> str:
    safe_days = clamp_expire_days(days)
    path = f"{project}.{dataset}.INFORMATION_SCHEMA.TABLES".replace("`", "")
    return (
        "SELECT table_name, creation_time\n"
        f"FROM `{path}`\n"
        "WHERE STARTS_WITH(table_name, 'bq_lab_')\n"
        "  AND table_type = 'BASE TABLE'\n"
        f"  AND creation_time < TIMESTAMP_SUB(CURRENT_TIMESTAMP(), INTERVAL {safe_days} DAY)\n"
        "ORDER BY creation_time"
    )


def page_label(page: int, page_size: int, row_count: int, total: int | None) -> str:
    if row_count <= 0:
        if total == 0:
            return "No rows"
        return "No rows on this page"
    start = page * page_size + 1
    end = start + row_count - 1
    if total is None:
        return f"Rows {start:,}–{end:,}"
    return f"Rows {start:,}–{end:,} of {total:,}"


def can_go_forward(page: int, page_size: int, row_count: int, total: int | None) -> bool:
    if row_count <= 0:
        return False
    if total is None:
        return row_count >= page_size
    return (page + 1) * page_size < total


def parquet_file_name(uri: str) -> str:
    from urllib.parse import unquote

    path = unquote(str(uri).split("?", 1)[0]).rstrip("/")
    name = path.rsplit("/", 1)[-1]
    return name or "parquet"


def self_check() -> None:
    name = staging_table_name(datetime(2026, 12, 17, 9, 0, 0), "ab12cd")
    assert name == "bq_lab_20261217_ab12cd"
    assert is_staging_table_name(name)
    assert not is_staging_table_name("bq_lab_notes")
    assert not is_staging_table_name("customers")
    assert is_parquet_name("gs://bucket/folder/Data.PARQUET")
    assert is_parquet_name("folder/file.parquet")
    assert not is_parquet_name("folder/file.csv")
    assert staging_query("demo", "lab", name) == (
        f"select * from demo.lab.{name} where 1 = 1"
    )
    assert "`my-project`" in staging_query("my-project", "lab", name)
    sql = staging_cleanup_sql("demo", "lab", 7)
    assert "INTERVAL 7 DAY" in sql
    assert "bq_lab_" in sql
    assert validate_staging("", "", require_dataset=False) is None
    assert validate_staging("", "", require_dataset=True) is not None
    assert validate_staging("my-project", "lab_1", require_dataset=True) is None
    assert validate_staging("-bad", "lab", require_dataset=True) is not None
    assert page_label(0, PARQUET_PAGE_ROWS, 500, 1200) == "Rows 1–500 of 1,200"
    assert page_label(1, PARQUET_PAGE_ROWS, 200, 700) == "Rows 501–700 of 700"
    assert can_go_forward(0, 500, 500, 500) is False
    assert can_go_forward(0, 500, 500, 501) is True
    assert can_go_forward(0, 500, 10, None) is False
    assert parquet_file_name("gs://bucket/a/b/events.parquet") == "events.parquet"
