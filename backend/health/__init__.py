"""GET /api/health  (public)

Reports the active configuration (no secrets), checks Blob access and opens
a SQL connection. Call it a few minutes before the demo: it also wakes up the
serverless database if it is paused. Returns 503 if any check fails.
"""

import azure.functions as func

from ..shared import config, db, storage
from ..shared.responses import describe_error, json_response


def main(req: func.HttpRequest) -> func.HttpResponse:
    result = {"status": "ok", "config": config.describe(), "checks": {}}
    issues = config.problems()
    if issues:
        result["status"] = "misconfigured"
        result["problems"] = issues
        return json_response(result, 503)

    try:
        result["checks"]["blob"] = storage.check()
    except Exception as exc:
        result["status"] = "degraded"
        result["checks"]["blob"] = f"error: {describe_error(exc)}"

    if config.sql_enabled():
        try:
            result["checks"]["sql"] = f"ok (connected to {db.ping()})"
        except Exception as exc:
            result["status"] = "degraded"
            result["checks"]["sql"] = f"error: {describe_error(exc)}"
    else:
        result["checks"]["sql"] = "disabled (SQL_SERVER not set)"

    return json_response(result, 200 if result["status"] == "ok" else 503)
