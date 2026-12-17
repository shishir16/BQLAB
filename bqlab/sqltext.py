"""SQL text helpers for statement selection and BigQuery names."""

from __future__ import annotations

import re

_SIMPLE_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def quote_ident(name: str) -> str:
    escaped = name.replace("\\", "\\\\").replace("`", "\\`")
    return f"`{escaped}`"


def qualified_name(*parts: str) -> str:
    return ".".join(quote_ident(part) for part in parts if part)


def quote_if_needed(name: str) -> str:
    if _SIMPLE_NAME.fullmatch(name or ""):
        return name
    return quote_ident(name)


def select_star(project: str, dataset: str, table: str, limit: int) -> str:
    safe_limit = max(1, int(limit))
    return (
        f"SELECT *\n"
        f"FROM {qualified_name(project, dataset, table)}\n"
        f"LIMIT {safe_limit}\n"
    )


def trim_for_execution(raw: str, origin_line: int) -> tuple[str, int]:
    """Drop surrounding whitespace and keep the 1-based line number of the SQL."""
    extra_lines = 0
    index = 0
    while index < len(raw) and raw[index] in " \t\r\n":
        if raw[index] == "\n":
            extra_lines += 1
        elif raw[index] == "\r" and (index + 1 >= len(raw) or raw[index + 1] != "\n"):
            extra_lines += 1
        index += 1
    return raw.strip(), origin_line + extra_lines


def split_statements(sql: str) -> list[tuple[int, int]]:
    """Return half-open spans of executable statements, excluding semicolons."""
    ranges: list[tuple[int, int]] = []
    start = 0
    index = 0
    length = len(sql)
    while index < length:
        char = sql[index]
        nxt = sql[index + 1] if index + 1 < length else ""
        if char == "-" and nxt == "-":
            index += 2
            while index < length and sql[index] != "\n":
                index += 1
            continue
        if char == "/" and nxt == "*":
            index += 2
            while index + 1 < length and not (sql[index] == "*" and sql[index + 1] == "/"):
                index += 1
            index = min(length, index + 2)
            continue
        if char in {"'", '"', "`"}:
            index = _skip_quoted(sql, index)
            continue
        if char == ";":
            ranges.append((start, index))
            index += 1
            start = index
            continue
        index += 1
    ranges.append((start, length))
    return [(begin, end) for begin, end in ranges if _has_code(sql[begin:end])]


def statement_span(sql: str, pos: int) -> tuple[int, int] | None:
    spans = split_statements(sql)
    if not spans:
        return None
    pos = max(0, min(pos, len(sql)))
    for start, end in spans:
        if start <= pos <= end:
            return start, end
    previous: tuple[int, int] | None = None
    for start, end in spans:
        if pos > end:
            previous = (start, end)
            continue
        if pos < start:
            return previous if previous is not None else (start, end)
    return previous


def statement_for_cursor(sql: str, pos: int) -> tuple[str, int] | None:
    span = statement_span(sql, pos)
    if span is None:
        return None
    start, end = span
    origin = sql.count("\n", 0, start) + 1
    text, origin = trim_for_execution(sql[start:end], origin)
    if not text:
        return None
    return text, origin


def _skip_quoted(sql: str, index: int) -> int:
    quote = sql[index]
    length = len(sql)
    if quote in {"'", '"'} and index + 2 < length and sql[index : index + 3] == quote * 3:
        token = quote * 3
        index += 3
        while index + 2 < length and sql[index : index + 3] != token:
            index += 1
        return min(length, index + 3)
    if quote == "`":
        index += 1
        while index < length:
            if sql[index] == "\\" and index + 1 < length:
                index += 2
                continue
            if sql[index] == "`":
                return index + 1
            index += 1
        return length
    index += 1
    while index < length:
        if sql[index] == quote:
            if index + 1 < length and sql[index + 1] == quote:
                index += 2
                continue
            return index + 1
        index += 1
    return length


def _has_code(fragment: str) -> bool:
    index = 0
    length = len(fragment)
    while index < length:
        char = fragment[index]
        nxt = fragment[index + 1] if index + 1 < length else ""
        if char == "-" and nxt == "-":
            index += 2
            while index < length and fragment[index] != "\n":
                index += 1
            continue
        if char == "/" and nxt == "*":
            index += 2
            while index + 1 < length and not (fragment[index] == "*" and fragment[index + 1] == "/"):
                index += 1
            index = min(length, index + 2)
            continue
        if char in {"'", '"', "`"}:
            index = _skip_quoted(fragment, index)
            continue
        if not char.isspace():
            return True
        index += 1
    return False


def self_check() -> None:
    sql = "select 1;\nselect 2;"
    parts = [sql[begin:end].strip() for begin, end in split_statements(sql)]
    assert parts == ["select 1", "select 2"], parts

    sql = "select 1; -- comment\nselect 2"
    parts = [sql[begin:end].strip() for begin, end in split_statements(sql)]
    assert parts[0] == "select 1", parts
    assert "select 2" in parts[1], parts

    sql = "select /* ; */ 1; select 2"
    parts = [sql[begin:end].strip() for begin, end in split_statements(sql)]
    assert parts == ["select /* ; */ 1", "select 2"], parts

    sql = "select '''a;b'''; select 2"
    parts = [sql[begin:end].strip() for begin, end in split_statements(sql)]
    assert parts == ["select '''a;b'''", "select 2"], parts

    sql = "select 'it''s'; select 2"
    parts = [sql[begin:end].strip() for begin, end in split_statements(sql)]
    assert parts == ["select 'it''s'", "select 2"], parts

    sql = "select ';'; select 2"
    parts = [sql[begin:end].strip() for begin, end in split_statements(sql)]
    assert parts == ["select ';'", "select 2"], parts

    sql = "select 1;\nselect 2"
    found = statement_for_cursor(sql, 0)
    assert found is not None and found[0].startswith("select 1"), found
    position = sql.index("select 2")
    found = statement_for_cursor(sql, position + 1)
    assert found is not None and found[0].startswith("select 2"), found

    assert qualified_name("a", "b", "c") == "`a`.`b`.`c`"
    assert quote_if_needed("id") == "id"
    assert quote_if_needed("a-b") == "`a-b`"
    text, line = trim_for_execution("\n\n select 1", 3)
    assert text == "select 1" and line == 5, (text, line)
