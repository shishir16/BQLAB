"""Shared limits for the BQ Lab desktop app."""

DEFAULT_FETCH_ROWS = 2000
MIN_FETCH_ROWS = 1
MAX_FETCH_ROWS = 200_000
HISTORY_LIMIT = 100
HISTORY_SQL_LIMIT = 200_000


def clamp_fetch_rows(value: object) -> int:
    """Return a fetch limit inside the supported range."""
    if isinstance(value, bool):
        return DEFAULT_FETCH_ROWS
    try:
        number = int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return DEFAULT_FETCH_ROWS
    return max(MIN_FETCH_ROWS, min(MAX_FETCH_ROWS, number))
