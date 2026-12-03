"""One place that decides which Microsoft Entra identity PulseBoard uses,
for both Blob Storage and Azure SQL. No keys, no passwords.

- In Azure (or whenever AZURE_CLIENT_ID is set): the Function App's
  user-assigned managed identity `pulseboard-func-yh-uami`, selected by client ID.
- Locally: the developer's own `az login` session (Azure CLI). It fails
  immediately with a clear error if you are not signed in.
"""

from . import config

_credential = None


def credential():
    global _credential
    if _credential is None:
        if config.RUNNING_IN_AZURE or config.AZURE_CLIENT_ID:
            from azure.identity import ManagedIdentityCredential

            _credential = ManagedIdentityCredential(client_id=config.AZURE_CLIENT_ID or None)
        else:
            from azure.identity import AzureCliCredential

            _credential = AzureCliCredential(process_timeout=20)
    return _credential


def describe() -> str:
    if config.RUNNING_IN_AZURE or config.AZURE_CLIENT_ID:
        return "user-assigned managed identity"
    return "developer az login"
