"""BigQuery access through a service-account JSON key stored on disk."""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

from google.cloud import bigquery
from google.oauth2 import service_account
from google.oauth2.credentials import Credentials as UserCredentials

from bqlab.constants import clamp_expire_days
from bqlab.formatting import format_bytes, format_duration
from bqlab.models import Connection, DatasetInfo, FieldInfo, ObjectSchema, QueryOutcome, TableInfo
from bqlab.parquet import (
    StagingTable,
    is_parquet_name,
    is_staging_table_name,
    staging_cleanup_sql,
    validate_staging,
)

LOGGER = logging.getLogger("bqlab.bq")
BIGQUERY_SCOPES = ["https://www.googleapis.com/auth/bigquery"]


class BigQueryError(Exception):
    """A connection or credential problem the user can act on."""


class QueryCancelled(Exception):
    """The user cancelled a query before any rows were returned."""


@dataclass(frozen=True)
class KeyInfo:
    key_type: str
    project_id: str
    client_email: str


@dataclass
class ParquetLoad:
    project: str
    dataset: str
    table: str
    uri: str
    location: str
    output_rows: int | None
    notice: str


@dataclass
class QueryPage:
    columns: list[str]
    column_types: list[str]
    rows: list[list[object]]
    page: int
    page_size: int
    total_rows: int | None
    job_id: str
    job_location: str
    elapsed_ms: int
    bytes_processed: int | None
    summary: str


class QueryHandle:
    """Cancel token shared by the UI thread and the query thread."""

    def __init__(self) -> None:
        self._job = None
        self.cancelled = False

    def attach(self, job: object) -> None:
        self._job = job
        if self.cancelled:
            self._cancel_job()

    def cancel(self) -> None:
        self.cancelled = True
        self._cancel_job()

    def _cancel_job(self) -> None:
        job = self._job
        if job is None:
            return
        try:
            job.cancel()
        except Exception:
            LOGGER.exception("Could not cancel the BigQuery job")


def inspect_key_file(path: str) -> KeyInfo:
    file_path = Path(path).expanduser()
    if not file_path.is_file():
        raise BigQueryError(f"Authentication file not found:\n{file_path}")
    try:
        data = json.loads(file_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise BigQueryError(f"The authentication file is not valid JSON: {exc}") from exc
    except OSError as exc:
        raise BigQueryError(f"The authentication file could not be read: {exc}") from exc
    if not isinstance(data, dict):
        raise BigQueryError("The authentication file must contain a JSON object.")
    key_type = str(data.get("type") or "")
    if key_type == "service_account":
        missing = [name for name in ("project_id", "private_key", "client_email") if not data.get(name)]
        if missing:
            raise BigQueryError("Service account key is missing: " + ", ".join(missing))
    elif key_type == "authorized_user":
        missing = [name for name in ("client_id", "client_secret", "refresh_token") if not data.get(name)]
        if missing:
            raise BigQueryError("Authorized user file is missing: " + ", ".join(missing))
    else:
        raise BigQueryError(
            "Unsupported authentication file. Choose a Google service account key "
            '(the file contains "type": "service_account").'
        )
    return KeyInfo(
        key_type=key_type,
        project_id=str(data.get("project_id") or ""),
        client_email=str(data.get("client_email") or ""),
    )


def format_exception(exc: BaseException) -> str:
    if isinstance(exc, QueryCancelled):
        return "Query cancelled."
    message = _best_message(exc)
    hints: list[str] = []
    lower = message.lower()
    if "location" in lower and "dataset" in lower:
        hints.append(
            "Edit the connection and set Location to the dataset region "
            "(for example EU or us-central1), then connect again."
        )
    if "not found" in lower and "dataset" in lower:
        hints.append(
            "Create that dataset in BigQuery, or choose another one under Storage → Staging Dataset."
        )
    storage_denied = any(
        token in lower
        for token in ("cloud storage request failed", "gs://", "storage.objects", "storage.buckets")
    )
    denied = any(token in lower for token in ("access denied", "permission", "forbidden", "not authorized"))
    if denied and storage_denied:
        hints.append(
            "The same JSON key needs Cloud Storage access. Storage Object Viewer can read objects. "
            "Listing every bucket in the project also needs permission to list buckets."
        )
    elif denied:
        hints.append(
            "The account needs BigQuery Job User, BigQuery Data Viewer, and "
            "BigQuery Metadata Viewer on the project."
        )
    if hints:
        message = message.rstrip() + "\n\n" + "\n".join(hints)
    return message


def error_line_from_exception(exc: BaseException) -> int | None:
    import re

    errors = getattr(exc, "errors", None) or []
    if isinstance(errors, list):
        for err in errors:
            if not isinstance(err, dict):
                continue
            location = err.get("location") or {}
            if isinstance(location, dict):
                line = location.get("line")
                if isinstance(line, int) and line > 0:
                    return line
                if isinstance(line, str) and line.isdigit():
                    return int(line)
    match = re.search(r"\[(\d+):(\d+)\]", str(exc))
    if match:
        return int(match.group(1))
    return None


class BigQueryService:
    def __init__(self, connection: Connection) -> None:
        self.connection = connection
        self.info = inspect_key_file(connection.key_file)
        self.client = _build_client(connection, self.info)

    def ping(self) -> str:
        job = self.client.query(
            "SELECT 1 AS ok",
            job_config=bigquery.QueryJobConfig(use_legacy_sql=False, use_query_cache=True),
            location=self.connection.location or None,
        )
        list(job.result(max_results=1))
        who = self.info.client_email or self.info.key_type
        return f"Connected to project {self.client.project} as {who}"

    def list_datasets(self) -> list[DatasetInfo]:
        items = [
            DatasetInfo(project=self.connection.project_id, dataset_id=dataset.dataset_id)
            for dataset in self.client.list_datasets(project=self.connection.project_id)
        ]
        items.sort(key=lambda item: item.dataset_id.casefold())
        return items

    def list_tables(self, dataset_id: str) -> list[TableInfo]:
        items = []
        for table in self.client.list_tables(f"{self.connection.project_id}.{dataset_id}"):
            items.append(
                TableInfo(
                    project=self.connection.project_id,
                    dataset=dataset_id,
                    table_id=table.table_id,
                    table_type=table.table_type or "TABLE",
                )
            )
        items.sort(key=lambda item: (item.table_type, item.table_id.casefold()))
        return items

    def get_object(self, dataset_id: str, table_id: str) -> ObjectSchema:
        table = self.client.get_table(f"{self.connection.project_id}.{dataset_id}.{table_id}")
        view_sql = getattr(table, "view_query", None) or getattr(table, "mview_query", None) or ""
        return ObjectSchema(
            connection_id=self.connection.id,
            project=self.connection.project_id,
            dataset=dataset_id,
            table=table_id,
            table_type=table.table_type or "TABLE",
            num_rows=_optional_int(getattr(table, "num_rows", None)),
            num_bytes=_optional_int(getattr(table, "num_bytes", None)),
            description=getattr(table, "description", None) or "",
            partitioning=_partitioning(table),
            clustering=_clustering(table),
            created=_local_time(getattr(table, "created", None)),
            modified=_local_time(getattr(table, "modified", None)),
            view_sql=view_sql,
            fields=_convert_fields(table.schema),
        )

    def run_query(self, sql: str, max_rows: int, handle: QueryHandle) -> QueryOutcome:
        if handle.cancelled:
            raise QueryCancelled()
        max_rows = max(1, int(max_rows))
        started = time.perf_counter()
        job_config = bigquery.QueryJobConfig(use_legacy_sql=False, use_query_cache=True)
        try:
            job = self.client.query(
                sql,
                job_config=job_config,
                location=self.connection.location or None,
            )
        except Exception:
            if handle.cancelled:
                raise QueryCancelled()
            raise
        handle.attach(job)
        try:
            iterator = job.result(max_results=max_rows)
        except Exception:
            if handle.cancelled:
                raise QueryCancelled()
            raise

        columns: list[str] = []
        column_types: list[str] = []
        for field in getattr(iterator, "schema", None) or []:
            columns.append(field.name)
            column_types.append(field.field_type or "")
        rows: list[list[object]] = []
        if columns:
            for row in iterator:
                if handle.cancelled:
                    break
                rows.append([convert_value(row[index]) for index in range(len(columns))])
                if len(rows) >= max_rows:
                    break
        if handle.cancelled and not rows:
            raise QueryCancelled()

        elapsed_ms = int((time.perf_counter() - started) * 1000)
        total_rows = _optional_int(getattr(iterator, "total_rows", None))
        truncated = bool(columns) and len(rows) >= max_rows and (total_rows is None or total_rows > len(rows))
        affected = _optional_int(_safe_attr(job, "num_dml_affected_rows"))
        statement = str(_safe_attr(job, "statement_type") or "")
        bytes_processed = _optional_int(_safe_attr(job, "total_bytes_processed"))
        bytes_billed = _optional_int(_safe_attr(job, "total_bytes_billed"))
        cache_hit = bool(_safe_attr(job, "cache_hit") or False)
        job_id = str(_safe_attr(job, "job_id") or "")
        summary = _summary(
            columns=columns,
            row_count=len(rows),
            total_rows=total_rows,
            truncated=truncated,
            max_rows=max_rows,
            elapsed_ms=elapsed_ms,
            bytes_processed=bytes_processed,
            cache_hit=cache_hit,
            job_id=job_id,
            statement=statement,
            affected=affected,
            cancelled=handle.cancelled,
        )
        return QueryOutcome(
            columns=columns,
            column_types=column_types,
            rows=rows,
            returned_rows=len(rows),
            total_rows=total_rows,
            truncated=truncated,
            elapsed_ms=elapsed_ms,
            bytes_processed=bytes_processed,
            bytes_billed=bytes_billed,
            cache_hit=cache_hit,
            job_id=job_id,
            statement_type=statement,
            affected_rows=affected,
            cancelled=handle.cancelled,
            summary=summary,
        )

    def dataset_location(self, project: str, dataset: str) -> str:
        found = self.client.get_dataset(f"{project}.{dataset}")
        return str(getattr(found, "location", "") or "")

    def load_parquet(
        self,
        uri: str,
        project: str,
        dataset: str,
        table_id: str,
        expire_days: int,
        handle: QueryHandle,
    ) -> ParquetLoad:
        """Load one gs:// parquet object and set a table expiration."""
        if handle.cancelled:
            raise QueryCancelled()
        project_error = validate_staging(project, dataset, require_dataset=True)
        if project_error:
            raise BigQueryError(project_error)
        if not str(uri).startswith("gs://") or not is_parquet_name(uri):
            raise BigQueryError("Choose a gs:// object whose name ends with .parquet.")
        if not is_staging_table_name(table_id):
            raise BigQueryError("The staging table name is not valid.")
        days = clamp_expire_days(expire_days)
        location = self.dataset_location(project, dataset)
        destination = f"{project}.{dataset}.{table_id}"
        job_config = bigquery.LoadJobConfig(
            source_format=bigquery.SourceFormat.PARQUET,
            write_disposition=bigquery.WriteDisposition.WRITE_EMPTY,
        )
        try:
            job = self.client.load_table_from_uri(
                uri,
                destination,
                job_config=job_config,
                location=location or None,
            )
        except Exception:
            if handle.cancelled:
                raise QueryCancelled()
            raise
        handle.attach(job)
        try:
            job.result()
        except Exception:
            if handle.cancelled:
                raise QueryCancelled()
            raise
        if handle.cancelled:
            self._discard_cancelled_table(destination, days)
            raise QueryCancelled()

        expires = datetime.now(timezone.utc) + timedelta(days=days)
        notice = ""
        try:
            table = self.client.get_table(destination)
            table.expires = expires
            source = uri if len(uri) < 900 else uri[:900] + "…"
            table.description = (
                f"BQ Lab parquet load from {source}. "
                f"BigQuery deletes this table {days} days after the load."
            )
            self.client.update_table(table, ["expires", "description"])
            expires = getattr(table, "expires", None) or expires
        except Exception as exc:
            LOGGER.exception("Could not set the staging table expiration")
            notice = (
                "The file was loaded, but BigQuery did not accept an expiration time. "
                f"{exc} Use Storage → Delete Old Staging Tables after {days} days."
            )
        if not notice and isinstance(expires, datetime):
            shown = _local_time(expires)
            notice = f"BigQuery deletes this table automatically on {shown} ({days} days after the load)."
        return ParquetLoad(
            project=project,
            dataset=dataset,
            table=table_id,
            uri=uri,
            location=location,
            output_rows=_optional_int(getattr(job, "output_rows", None)),
            notice=notice,
        )

    def query_page(
        self,
        sql: str,
        page: int,
        page_size: int,
        handle: QueryHandle,
        *,
        location: str,
        job_id: str = "",
    ) -> QueryPage:
        """Run SQL, or read another page of a finished query job."""
        if handle.cancelled:
            raise QueryCancelled()
        text = sql.strip()
        if not text:
            raise BigQueryError("There is no SQL to run.")
        page = max(0, int(page))
        page_size = max(1, int(page_size))
        started = time.perf_counter()
        if job_id:
            try:
                job = self.client.get_job(job_id, location=location or None)
            except Exception:
                if handle.cancelled:
                    raise QueryCancelled()
                raise
        else:
            job_config = bigquery.QueryJobConfig(use_legacy_sql=False, use_query_cache=True)
            try:
                job = self.client.query(text, job_config=job_config, location=location or None)
            except Exception:
                if handle.cancelled:
                    raise QueryCancelled()
                raise
            handle.attach(job)
        if handle.cancelled:
            raise QueryCancelled()
        try:
            iterator = job.result(page_size=page_size, max_results=page_size, start_index=page * page_size)
        except Exception:
            if handle.cancelled:
                raise QueryCancelled()
            raise
        columns: list[str] = []
        column_types: list[str] = []
        for field in getattr(iterator, "schema", None) or []:
            columns.append(field.name)
            column_types.append(field.field_type or "")
        rows: list[list[object]] = []
        if columns:
            for row in iterator:
                rows.append([convert_value(row[index]) for index in range(len(columns))])
                if len(rows) >= page_size:
                    break
        elapsed_ms = int((time.perf_counter() - started) * 1000)
        total_rows = _optional_int(getattr(iterator, "total_rows", None))
        bytes_processed = _optional_int(_safe_attr(job, "total_bytes_processed"))
        resolved_location = str(_safe_attr(job, "location") or location or "")
        resolved_id = str(_safe_attr(job, "job_id") or job_id)
        start = page * page_size
        if columns and rows:
            end = start + len(rows)
            if total_rows is None:
                span = f"rows {start + 1}–{end}"
            else:
                span = f"rows {start + 1}–{end} of {total_rows}"
            summary = f"Returned {span} in {format_duration(elapsed_ms)}. Job {resolved_id}."
        elif columns:
            summary = f"No rows on this page. Job {resolved_id}."
        else:
            statement = str(_safe_attr(job, "statement_type") or "Statement")
            summary = f"{statement} finished in {format_duration(elapsed_ms)}."
        if bytes_processed is not None:
            summary += f" Processed {format_bytes(bytes_processed)}."
        return QueryPage(
            columns=columns,
            column_types=column_types,
            rows=rows,
            page=page,
            page_size=page_size,
            total_rows=total_rows,
            job_id=resolved_id,
            job_location=resolved_location,
            elapsed_ms=elapsed_ms,
            bytes_processed=bytes_processed,
            summary=summary,
        )

    def old_staging_tables(self, project: str, dataset: str, days: int) -> list[StagingTable]:
        project_error = validate_staging(project, dataset, require_dataset=True)
        if project_error:
            raise BigQueryError(project_error)
        safe_days = clamp_expire_days(days)
        location = self.dataset_location(project, dataset)
        sql = staging_cleanup_sql(project, dataset, safe_days)
        job_config = bigquery.QueryJobConfig(use_legacy_sql=False, use_query_cache=False)
        job = self.client.query(sql, job_config=job_config, location=location or None)
        found: list[StagingTable] = []
        for row in job.result():
            name = str(row[0] or "")
            if not is_staging_table_name(name):
                continue
            found.append(StagingTable(name=name, created=_local_time(row[1])))
        return found

    def delete_staging_tables(self, project: str, dataset: str, names: list[str]) -> tuple[int, list[str]]:
        project_error = validate_staging(project, dataset, require_dataset=True)
        if project_error:
            raise BigQueryError(project_error)
        deleted = 0
        errors: list[str] = []
        for name in names:
            if not is_staging_table_name(name):
                errors.append(f"Skipped {name} because it is not a bq_lab staging table.")
                continue
            try:
                self.client.delete_table(f"{project}.{dataset}.{name}", not_found_ok=True)
                deleted += 1
            except Exception as exc:
                errors.append(f"{name}: {exc}")
        return deleted, errors

    def _discard_cancelled_table(self, destination: str, days: int) -> None:
        try:
            self.client.delete_table(destination, not_found_ok=True)
            return
        except Exception:
            LOGGER.exception("Could not delete the cancelled staging table")
        try:
            table = self.client.get_table(destination)
            table.expires = datetime.now(timezone.utc) + timedelta(days=clamp_expire_days(days))
            self.client.update_table(table, ["expires"])
        except Exception:
            LOGGER.exception("Could not expire the cancelled staging table")


def convert_value(value: object) -> object:
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, Decimal):
        return value
    if isinstance(value, datetime):
        return value.isoformat(sep=" ")
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, bytes):
        return "0x" + value.hex()
    if isinstance(value, (list, tuple)):
        return json.dumps([convert_value(item) for item in value], default=str, ensure_ascii=False)
    if isinstance(value, dict):
        return json.dumps(
            {str(key): convert_value(item) for key, item in value.items()},
            default=str,
            ensure_ascii=False,
        )
    if hasattr(value, "keys"):
        try:
            return json.dumps(
                {str(key): convert_value(value[key]) for key in value.keys()},
                default=str,
                ensure_ascii=False,
            )
        except Exception:
            return str(value)
    return str(value)


def display_value(value: object) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        return format(value, ".12g")
    if isinstance(value, Decimal):
        text = format(value, "f")
        if "." in text:
            text = text.rstrip("0").rstrip(".")
        return text or "0"
    return str(value)


def credentials_for(connection: Connection, info: KeyInfo, scopes: list[str]):
    """Build Google credentials from the JSON file stored on the connection."""
    try:
        if info.key_type == "service_account":
            return service_account.Credentials.from_service_account_file(connection.key_file, scopes=scopes)
        return UserCredentials.from_authorized_user_file(connection.key_file)
    except Exception as exc:
        raise BigQueryError(f"Could not read the authentication file: {exc}") from exc


def _build_client(connection: Connection, info: KeyInfo) -> bigquery.Client:
    credentials = credentials_for(connection, info, BIGQUERY_SCOPES)
    try:
        return bigquery.Client(
            project=connection.project_id,
            credentials=credentials,
            location=connection.location or None,
        )
    except Exception as exc:
        raise BigQueryError(f"Could not create the BigQuery client: {exc}") from exc


def _convert_fields(schema: object) -> list[FieldInfo]:
    converted: list[FieldInfo] = []
    for field in schema or []:
        converted.append(
            FieldInfo(
                name=field.name,
                field_type=field.field_type,
                mode=field.mode or "NULLABLE",
                description=field.description or "",
                fields=_convert_fields(field.fields),
            )
        )
    return converted


def _partitioning(table: object) -> str:
    time_partition = getattr(table, "time_partitioning", None)
    if time_partition is not None:
        kind = getattr(time_partition, "type_", None)
        kind_text = getattr(kind, "name", None) or (str(kind) if kind else "DAY")
        field_name = getattr(time_partition, "field", None) or "_PARTITIONTIME"
        return f"Partitioned by {field_name} ({kind_text})"
    range_partition = getattr(table, "range_partitioning", None)
    if range_partition is None:
        return ""
    field_name = getattr(range_partition, "field", None) or ""
    if not isinstance(field_name, str):
        field_name = getattr(field_name, "name", str(field_name))
    return f"Range partitioned by {field_name}" if field_name else "Range partitioned"


def _clustering(table: object) -> str:
    fields = getattr(table, "clustering_fields", None) or []
    try:
        return ", ".join(str(field) for field in fields)
    except TypeError:
        return ""


def _local_time(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        try:
            value = value.astimezone()
        except Exception:
            pass
        return value.strftime("%Y-%m-%d %H:%M")
    return str(value)


def _optional_int(value: object) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None


def _safe_attr(obj: object, name: str) -> object:
    try:
        return getattr(obj, name)
    except Exception:
        return None


def _best_message(exc: BaseException) -> str:
    errors = getattr(exc, "errors", None)
    if isinstance(errors, list) and errors:
        parts: list[str] = []
        for err in errors:
            if isinstance(err, dict) and err.get("message"):
                location = err.get("location") or {}
                if isinstance(location, dict) and location.get("line"):
                    parts.append(f"Line {location.get('line')}: {err['message']}")
                else:
                    parts.append(str(err["message"]))
            elif err:
                parts.append(str(err))
        if parts:
            return "\n".join(parts)
    message = getattr(exc, "message", None)
    if message:
        return str(message)
    return str(exc)


def _summary(
    *,
    columns: list[str],
    row_count: int,
    total_rows: int | None,
    truncated: bool,
    max_rows: int,
    elapsed_ms: int,
    bytes_processed: int | None,
    cache_hit: bool,
    job_id: str,
    statement: str,
    affected: int | None,
    cancelled: bool,
) -> str:
    parts: list[str] = []
    if cancelled:
        parts.append(f"Cancelled after {row_count:,} rows" if row_count else "Cancelled")
    elif columns:
        if total_rows is not None and total_rows != row_count:
            parts.append(f"Fetched {row_count:,} of {total_rows:,} rows")
        else:
            parts.append(f"Fetched {row_count:,} rows")
        if truncated:
            parts.append(f"fetch limit {max_rows:,}")
    elif affected is not None:
        parts.append(f"{statement or 'Statement'} completed. Rows affected: {affected:,}.")
    else:
        parts.append(f"{statement or 'Statement'} completed.")
    parts.append(format_duration(elapsed_ms))
    if bytes_processed is not None:
        parts.append(f"{format_bytes(bytes_processed)} processed")
    if cache_hit:
        parts.append("cached")
    if job_id:
        parts.append(f"job {job_id}")
    return " · ".join(parts)
