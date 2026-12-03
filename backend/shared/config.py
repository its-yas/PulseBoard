"""Reads PulseBoard settings from environment variables (app settings in Azure,
local.settings.json when running with `func start`).

No secrets are needed: in Azure, Blob and SQL access use the Function App's
managed identity. Locally, Blob can use the Azurite emulator.

Storage modes (first match wins):
  1. STORAGE_ACCOUNT_URL set          -> "azure-blob"  (managed identity / your az login)
  2. STORAGE_CONNECTION_STRING set    -> "azurite"     (only UseDevelopmentStorage=true is accepted)
  3. nothing set and running locally  -> "local-folder" (backend/.local_blobs/)
In Azure, modes 2 and 3 are refused, so a missing setting is reported
as an error instead of silently writing to the instance's temporary disk.
"""

import os

AZURITE_CONNECTION_STRING = "UseDevelopmentStorage=true"


def _get(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


STORAGE_ACCOUNT_URL = _get("STORAGE_ACCOUNT_URL")
STORAGE_CONNECTION_STRING = _get("STORAGE_CONNECTION_STRING")
DATASETS_CONTAINER = _get("DATASETS_CONTAINER", "datasets")

SQL_SERVER = _get("SQL_SERVER")
SQL_DATABASE = _get("SQL_DATABASE", "PulseBoardDB")

# Client ID of the user-assigned managed identity (pulseboard-func-yh-uami). Not a secret.
AZURE_CLIENT_ID = _get("AZURE_CLIENT_ID")

# Detect the cloud: App Service/Functions set WEBSITE_INSTANCE_ID and a real
# WEBSITE_HOSTNAME (Core Tools uses localhost:7071). PULSEBOARD_ENV=azure forces
# cloud rules (useful for testing them locally).
_HOSTNAME = _get("WEBSITE_HOSTNAME").lower()
RUNNING_IN_AZURE = (
    bool(_get("WEBSITE_INSTANCE_ID"))
    or (bool(_HOSTNAME) and not _HOSTNAME.startswith(("localhost", "127.0.0.1")))
    or _get("PULSEBOARD_ENV").lower() == "azure"
)


def storage_mode() -> str:
    if STORAGE_ACCOUNT_URL:
        return "azure-blob"
    if STORAGE_CONNECTION_STRING:
        return "azurite"
    return "local-folder"


def sql_enabled() -> bool:
    return bool(SQL_SERVER)


def problems() -> list[str]:
    """Configuration errors that must stop processing (empty list = OK)."""
    issues = []
    if STORAGE_CONNECTION_STRING and STORAGE_CONNECTION_STRING != AZURITE_CONNECTION_STRING:
        issues.append(
            "STORAGE_CONNECTION_STRING only accepts the Azurite value "
            "'UseDevelopmentStorage=true'; use STORAGE_ACCOUNT_URL + managed identity for Azure."
        )
    if RUNNING_IN_AZURE:
        if storage_mode() != "azure-blob":
            issues.append("STORAGE_ACCOUNT_URL is not set (required in Azure).")
        if not SQL_SERVER:
            issues.append("SQL_SERVER is not set (required in Azure).")
        if not AZURE_CLIENT_ID:
            issues.append("AZURE_CLIENT_ID is not set (required for the user-assigned managed identity).")
    return issues


def describe() -> dict:
    """Non-secret summary of the active configuration (safe to return in /api/health)."""
    return {
        "environment": "azure" if RUNNING_IN_AZURE else "local",
        "storage": storage_mode(),
        "container": DATASETS_CONTAINER,
        "sql": f"{SQL_SERVER}/{SQL_DATABASE}" if SQL_SERVER else "disabled",
        "identity": "user-assigned managed identity" if (AZURE_CLIENT_ID or RUNNING_IN_AZURE) else "developer az login",
        # Client IDs are not secrets; show only a prefix to confirm the right identity is configured.
        "identity_client_id": (AZURE_CLIENT_ID[:8] + "...") if AZURE_CLIENT_ID else None,
        "storage_account_url": STORAGE_ACCOUNT_URL or None,
    }
