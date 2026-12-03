"""GET /api/kpis  (public, read-only)

Returns the latest KPIs from Azure SQL. If SQL is configured but unreachable,
it returns the last copy saved in Blob Storage, clearly flagged as degraded
("degraded": true + a warning) so the dashboard never presents it as SQL data.
"""

import logging

import azure.functions as func

from ..shared import config, db, storage
from ..shared.responses import describe_error, json_response


def _blob_copy():
    try:
        return storage.load_latest_result(), None
    except Exception as exc:
        logging.exception("PulseBoard: reading latest.json failed")
        return None, describe_error(exc)


def main(req: func.HttpRequest) -> func.HttpResponse:
    issues = config.problems()
    if issues:
        return json_response({"error": "Server configuration error.", "details": issues}, 500)

    if not config.sql_enabled():  # local development without SQL
        latest, blob_error = _blob_copy()
        if latest:
            return json_response({**latest, "source": config.storage_mode(), "degraded": False})
        if blob_error:
            return json_response({"error": f"Could not read Blob Storage ({blob_error})."}, 503)
        return json_response({"error": "No dataset processed yet. Upload a CSV first."}, 404)

    try:
        latest = db.get_latest()
    except Exception as exc:
        logging.exception("PulseBoard: reading KPIs from Azure SQL failed")
        sql_error = describe_error(exc)
        copy, blob_error = _blob_copy()
        if copy:
            return json_response({
                **copy,
                "source": "blob-fallback",
                "degraded": True,
                "warning": f"Azure SQL is unreachable ({sql_error}); showing the last copy saved in Blob Storage.",
            })
        return json_response(
            {"error": f"Azure SQL is unreachable ({sql_error}) and no Blob copy is available."}, 503
        )

    if latest is None:
        return json_response({"error": "No dataset in Azure SQL yet. Upload a CSV first."}, 404)
    _add_rejection_reasons(latest)
    return json_response({**latest, "source": "azure-sql", "degraded": False})


def _add_rejection_reasons(latest: dict) -> None:
    """SQL stores rejected-row counts, not the per-reason detail. That detail is in the
    Blob copy (results/latest.json) of the same upload: add it when the dataset IDs match.
    Best effort — the KPIs themselves always come from SQL."""
    copy, _ = _blob_copy()
    try:
        same = copy and copy["dataset"]["dataset_id"] == latest["dataset"]["dataset_id"]
    except (KeyError, TypeError):
        same = False
    if same:
        for key in ("rejected_by_reason", "delimiter"):
            if key in copy.get("report", {}):
                latest["report"][key] = copy["report"][key]
