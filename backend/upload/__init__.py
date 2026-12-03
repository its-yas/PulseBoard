"""POST /api/upload?name=<file.csv>  (requires the function key)

Body: the raw CSV text.
Pipeline: validate config -> clean + compute KPIs -> save raw CSV to Blob
          -> save KPIs to Azure SQL -> save latest.json copy to Blob.

Status codes (the response never claims success for a step that failed):
  200  every required step succeeded
  400  the file is invalid (nothing stored)
  500  configuration error, or the raw file could not be stored in Blob
  502  raw file stored in Blob, but saving the KPIs to Azure SQL failed
"""

import datetime as dt
import logging

import azure.functions as func

from ..shared import config, db, kpi, storage
from ..shared.responses import describe_error, json_response


def main(req: func.HttpRequest) -> func.HttpResponse:
    issues = config.problems()
    if issues:
        logging.error("PulseBoard misconfigured: %s", issues)
        return json_response({"error": "Server configuration error.", "details": issues}, 500)

    file_name = storage.safe_file_name(req.params.get("name") or "dataset.csv")
    body = req.get_body() or b""
    logging.info("PulseBoard upload received: %s (%d bytes)", file_name, len(body))
    if not body:
        return json_response({"error": "No file received (empty request body)."}, 400)

    try:
        text = body.decode("utf-8-sig")
    except UnicodeDecodeError:
        return json_response({"error": "The file must be UTF-8 encoded CSV."}, 400)

    try:
        kpis, report = kpi.process_csv(text)
    except kpi.DatasetError as exc:
        logging.warning("PulseBoard upload rejected: %s", exc)
        return json_response({"error": str(exc)}, 400)

    steps = {
        "blob_raw": {"saved": False, "target": config.storage_mode()},
        "sql": {"enabled": config.sql_enabled(), "saved": False, "dataset_id": None},
        "blob_latest_copy": {"saved": False},
    }

    # 1) Raw file to Blob Storage (required)
    try:
        blob_path = storage.save_raw_csv(file_name, body)
        steps["blob_raw"].update(saved=True, path=blob_path)
    except Exception as exc:
        logging.exception("PulseBoard: saving the raw CSV to Blob failed")
        steps["blob_raw"]["error"] = describe_error(exc)
        return json_response(
            {"error": "Could not save the file to Blob Storage. Nothing was stored.", "steps": steps}, 500
        )

    # 2) KPIs to Azure SQL (required whenever SQL is configured)
    if config.sql_enabled():
        try:
            steps["sql"]["dataset_id"] = db.save_run(file_name, blob_path, report, kpis)
            steps["sql"]["saved"] = True
        except Exception as exc:
            logging.exception("PulseBoard: saving KPIs to Azure SQL failed")
            steps["sql"]["error"] = describe_error(exc)

    result = {
        "dataset": {
            "dataset_id": steps["sql"]["dataset_id"],
            "file_name": file_name,
            "blob_path": blob_path,
            "uploaded_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        },
        "report": report,
        "kpis": kpis,
    }

    # 3) Fallback copy in Blob (best effort, reported but not fatal)
    try:
        storage.save_latest_result(result)
        steps["blob_latest_copy"]["saved"] = True
    except Exception as exc:
        logging.exception("PulseBoard: saving latest.json failed")
        steps["blob_latest_copy"]["error"] = describe_error(exc)

    sql_failed = config.sql_enabled() and not steps["sql"]["saved"]
    logging.info(
        "PulseBoard processed %s: %d valid / %d read, revenue=%.2f, blob=%s, sql_saved=%s",
        file_name, report["rows_valid"], report["rows_read"],
        kpis["summary"]["total_revenue"], blob_path, steps["sql"]["saved"],
    )
    payload = {**result, "config": config.describe(), "steps": steps}
    if sql_failed:
        payload["error"] = "The raw file was stored in Blob Storage, but the KPIs were NOT saved to Azure SQL."
        return json_response(payload, 502)
    return json_response(payload, 200)
