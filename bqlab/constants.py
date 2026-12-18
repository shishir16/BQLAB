"""Shared limits for the BQ Lab desktop app."""

DEFAULT_FETCH_ROWS = 2000
MIN_FETCH_ROWS = 1
MAX_FETCH_ROWS = 200_000
HISTORY_LIMIT = 100
HISTORY_SQL_LIMIT = 200_000
PARQUET_PAGE_ROWS = 500
DEFAULT_PARQUET_EXPIRE_DAYS = 7
MIN_PARQUET_EXPIRE_DAYS = 1
MAX_PARQUET_EXPIRE_DAYS = 365


def clamp_fetch_rows(value: object) -> int:
    """Return a fetch limit inside the supported range."""
    if isinstance(value, bool):
        return DEFAULT_FETCH_ROWS
    try:
        number = int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return DEFAULT_FETCH_ROWS
    return max(MIN_FETCH_ROWS, min(MAX_FETCH_ROWS, number))


def clamp_expire_days(value: object) -> int:
    """Return a staging-table lifetime inside the supported range."""
    if isinstance(value, bool):
        return DEFAULT_PARQUET_EXPIRE_DAYS
    try:
        number = int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return DEFAULT_PARQUET_EXPIRE_DAYS
    return max(MIN_PARQUET_EXPIRE_DAYS, min(MAX_PARQUET_EXPIRE_DAYS, number))
