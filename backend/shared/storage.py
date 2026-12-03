"""Blob Storage access for PulseBoard.

- raw/<timestamp>_<id>_<file>.csv : the original uploaded dataset (audit trail, never overwritten)
- results/latest.json            : last computed KPIs (fallback copy if SQL is unavailable)

Authentication:
- azure-blob  : Microsoft Entra token. In Azure: the user-assigned managed identity (AZURE_CLIENT_ID),
                which has Storage Blob Data Owner on the account. Locally: your `az login`. No keys.
- azurite     : the public, well-known emulator connection string (UseDevelopmentStorage=true).
- local-folder: plain files in backend/.local_blobs/ (local development only).
"""

from __future__ import annotations

import datetime as dt
import json
import pathlib
import re
import uuid

from . import config, identity

LOCAL_ROOT = pathlib.Path(__file__).resolve().parents[1] / ".local_blobs"
LATEST_RESULT = "results/latest.json"

_container_client = None


def _container():
    global _container_client
    if _container_client is None:
        from azure.storage.blob import BlobServiceClient, LinearRetry

        mode = config.storage_mode()
        if mode == "azure-blob":
            service = BlobServiceClient(
                config.STORAGE_ACCOUNT_URL,
                credential=identity.credential(),
                # The SDK default waits 15 s+ between retries, even for login errors: keep it short.
                retry_policy=LinearRetry(backoff=2, random_jitter_range=1, retry_total=2),
                connection_timeout=10, read_timeout=60,
            )
            client = service.get_container_client(config.DATASETS_CONTAINER)
        elif mode == "azurite":
            service = BlobServiceClient.from_connection_string(config.AZURITE_CONNECTION_STRING)
            client = service.get_container_client(config.DATASETS_CONTAINER)
            if not client.exists():  # emulator only; in Azure the container already exists
                client.create_container()
        else:
            raise RuntimeError("Blob client requested in local-folder mode")
        _container_client = client
    return _container_client


def location(name: str) -> str:
    """Human-readable location of a blob, prefixed with the storage mode."""
    prefix = {"azure-blob": "azure", "azurite": "azurite", "local-folder": "local"}[config.storage_mode()]
    return f"{prefix}:{config.DATASETS_CONTAINER}/{name}"


def _write(name: str, data: bytes, content_type: str, overwrite: bool) -> str:
    if config.storage_mode() == "local-folder":
        path = LOCAL_ROOT / config.DATASETS_CONTAINER / name
        if path.exists() and not overwrite:
            raise FileExistsError(name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    else:
        from azure.storage.blob import ContentSettings

        _container().upload_blob(
            name, data, overwrite=overwrite,
            content_settings=ContentSettings(content_type=content_type),
        )
    return location(name)


def _read(name: str) -> bytes | None:
    if config.storage_mode() == "local-folder":
        path = LOCAL_ROOT / config.DATASETS_CONTAINER / name
        return path.read_bytes() if path.exists() else None

    from azure.core.exceptions import ResourceNotFoundError

    try:
        return _container().download_blob(name).readall()
    except ResourceNotFoundError:
        return None


def safe_file_name(name: str) -> str:
    base = pathlib.PurePath((name or "").replace("\\", "/")).name  # drop any folder part
    stem = re.sub(r"[^A-Za-z0-9._-]+", "_", base.strip()).strip("._")[:80] or "dataset"
    return stem if stem.lower().endswith(".csv") else stem + ".csv"


def save_raw_csv(file_name: str, data: bytes) -> str:
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    unique = uuid.uuid4().hex[:6]
    return _write(f"raw/{stamp}_{unique}_{safe_file_name(file_name)}", data, "text/csv", overwrite=False)


def save_latest_result(payload: dict) -> str:
    return _write(LATEST_RESULT, json.dumps(payload).encode("utf-8"), "application/json", overwrite=True)


def load_latest_result() -> dict | None:
    data = _read(LATEST_RESULT)
    return json.loads(data) if data else None


def check() -> str:
    """Connectivity check for /api/health: lists at most one blob."""
    if config.storage_mode() == "local-folder":
        return f"ok ({LOCAL_ROOT.name} folder)"
    next(iter(_container().list_blobs(results_per_page=1)), None)
    return "ok"
