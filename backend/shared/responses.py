"""Small helpers for JSON HTTP responses and safe error descriptions."""

import json

import azure.functions as func


def json_response(payload: dict, status: int = 200) -> func.HttpResponse:
    return func.HttpResponse(
        json.dumps(payload, default=str),
        status_code=status,
        mimetype="application/json",
    )


def describe_error(exc: Exception) -> str:
    """Short, non-secret description: exception type + HTTP/Azure error code or SQL hint.
    Full details go to the logs (Application Insights), not to the browser."""
    parts = [type(exc).__name__]
    status = getattr(exc, "status_code", None)
    code = getattr(exc, "error_code", None)
    if status:
        parts.append(str(status))
    if code:
        parts.append(str(code))
    text = str(exc).lower()
    for marker, hint in (
        ("login failed", "login failed for the identity"),
        ("cannot open database", "database user missing or no access"),
        ("not currently available", "database is resuming, retry in a minute"),
        ("firewall", "blocked by SQL firewall"),
        ("timeout", "timeout"),
        ("managedidentitycredential", "managed identity unavailable"),
        ("defaultazurecredential failed", "no Azure credential available"),
    ):
        if marker in text:
            parts.append(hint)
            break
    return " ".join(parts)
