"""List Cloud Storage buckets and folders with the same JSON key as BigQuery."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from urllib.parse import quote

from google.cloud import storage

from bqlab.bq import BigQueryError, credentials_for, inspect_key_file
from bqlab.models import Connection

STORAGE_SCOPES = ["https://www.googleapis.com/auth/devstorage.read_only"]
MAX_BUCKETS = 2000
MAX_FOLDER_ENTRIES = 5000


@dataclass(frozen=True)
class StorageEntry:
    kind: str
    bucket: str
    path: str
    size: int | None = None
    updated: str = ""

    @property
    def display_name(self) -> str:
        text = self.path.rstrip("/")
        if "/" in text:
            text = text.rsplit("/", 1)[-1]
        return text or self.bucket


def gcs_uri(bucket: str, object_name: str = "") -> str:
    bucket_text = quote(bucket, safe="")
    if not object_name:
        return f"gs://{bucket_text}"
    return f"gs://{bucket_text}/{quote(object_name, safe='/')}"


class StorageService:
    """One client built from a saved connection. Create it on the worker thread."""

    def __init__(self, connection: Connection) -> None:
        self.connection = connection
        info = inspect_key_file(connection.key_file)
        credentials = credentials_for(connection, info, STORAGE_SCOPES)
        try:
            self.client = storage.Client(project=connection.project_id, credentials=credentials)
        except Exception as exc:
            raise BigQueryError(f"Could not create the Cloud Storage client: {exc}") from exc

    def list_buckets(self) -> tuple[list[str], bool]:
        try:
            names = [bucket.name for bucket in self.client.list_buckets(max_results=MAX_BUCKETS)]
        except Exception as exc:
            raise _storage_error(exc) from exc
        names.sort(key=str.casefold)
        return names, len(names) >= MAX_BUCKETS

    def list_folder(self, bucket: str, prefix: str) -> tuple[list[StorageEntry], bool]:
        folder = prefix.strip()
        if folder and not folder.endswith("/"):
            folder += "/"
        try:
            iterator = self.client.list_blobs(
                bucket,
                prefix=folder or None,
                delimiter="/",
                max_results=MAX_FOLDER_ENTRIES,
            )
            files: list[StorageEntry] = []
            for blob in iterator:
                name = blob.name or ""
                if not name or name.endswith("/"):
                    continue
                files.append(
                    StorageEntry(
                        kind="file",
                        bucket=bucket,
                        path=name,
                        size=_optional_size(getattr(blob, "size", None)),
                        updated=_updated_text(getattr(blob, "updated", None)),
                    )
                )
            prefixes = list(getattr(iterator, "prefixes", ()) or ())
        except Exception as exc:
            raise _storage_error(exc) from exc
        folders = [
            StorageEntry(kind="folder", bucket=bucket, path=item)
            for item in prefixes
            if item and item != folder
        ]
        folders.sort(key=lambda item: item.display_name.casefold())
        files.sort(key=lambda item: item.display_name.casefold())
        return folders + files, len(files) >= MAX_FOLDER_ENTRIES


def _storage_error(exc: BaseException) -> BigQueryError:
    return BigQueryError(f"Cloud Storage request failed: {exc}")


def _optional_size(value: object) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        return int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None


def _updated_text(value: object) -> str:
    if not isinstance(value, datetime):
        return ""
    try:
        value = value.astimezone()
    except Exception:
        pass
    return value.strftime("%Y-%m-%d %H:%M")
