"""Azure SQL access for PulseBoard (driver: mssql-python, Microsoft's Python driver).

Authentication is passwordless (the server is Entra-only): an Entra access token
from identity.credential() — the user-assigned managed identity in Azure, your
`az login` locally.

The database is serverless and may be paused. The first connection wakes it up
(about one minute), so connect() retries a few times before giving up.
"""

from __future__ import annotations

import datetime as dt
import logging
import time

from . import config, identity

BREAKDOWN_KEYS = {
    "by_category": "category",
    "by_region": "region",
    "by_month": "month",
    "top_products": "product",
}
LOGIN_TIMEOUT_SECONDS = 20
RETRY_DELAYS_SECONDS = (10, 20, 30)  # waits up to 60 s in total while a paused database resumes


def _connection_string() -> str:
    # No Authentication= keyword: the Entra token comes from identity.credential()
    # (managed identity in Azure, az login locally) via token_provider.
    return ";".join([
        f"Server=tcp:{config.SQL_SERVER},1433",
        f"Database={config.SQL_DATABASE}",
        "Encrypt=yes",
        "TrustServerCertificate=no",
    ]) + ";"  # mssql-python has no "Connection Timeout" keyword: see timeout= in connect()


def _is_permanent(exc: Exception) -> bool:
    text = str(exc).lower()
    return any(marker in text for marker in ("login failed", "18456", "cannot open database", "4060", "credential"))


def connect():
    import mssql_python

    last_error = None
    for attempt, delay in enumerate((0,) + RETRY_DELAYS_SECONDS, start=1):
        if delay:
            logging.warning("SQL not reachable yet (attempt %d), retrying in %ss", attempt - 1, delay)
            time.sleep(delay)
        try:
            return mssql_python.connect(
                _connection_string(), token_provider=identity.credential(), timeout=LOGIN_TIMEOUT_SECONDS
            )
        except Exception as exc:  # driver raises its own DB-API error classes
            last_error = exc
            if _is_permanent(exc):  # e.g. login failed: retrying will not help
                break
    raise RuntimeError(f"Could not connect to Azure SQL: {last_error}") from last_error


def ping() -> str:
    conn = connect()
    try:
        cur = conn.cursor()
        cur.execute("SELECT DB_NAME()")
        return cur.fetchone()[0]
    finally:
        conn.close()


def save_run(file_name: str, blob_path: str, report: dict, kpis: dict) -> int:
    """Insert one processed dataset and its KPIs in a single transaction."""
    s = kpis["summary"]
    conn = connect()
    try:
        cur = conn.cursor()
        cur.execute(
            "INSERT INTO dbo.Datasets (FileName, BlobPath, RowsRead, RowsValid, RowsRejected) "
            "OUTPUT INSERTED.DatasetId VALUES (?, ?, ?, ?, ?)",
            (file_name, blob_path, report["rows_read"], report["rows_valid"], report["rows_rejected"]),
        )
        dataset_id = int(cur.fetchone()[0])
        cur.execute(
            "INSERT INTO dbo.KpiSummary (DatasetId, TotalRevenue, TotalOrders, TotalUnits, "
            "AvgOrderValue, PeriodStart, PeriodEnd) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (dataset_id, s["total_revenue"], s["total_orders"], s["total_units"],
             s["avg_order_value"], dt.date.fromisoformat(s["period_start"]),
             dt.date.fromisoformat(s["period_end"])),
        )
        rows = [
            (dataset_id, dimension, item["label"], item["revenue"], item["units"])
            for key, dimension in BREAKDOWN_KEYS.items()
            for item in kpis[key]
        ]
        cur.executemany(
            "INSERT INTO dbo.KpiBreakdown (DatasetId, Dimension, Label, Revenue, Units) "
            "VALUES (?, ?, ?, ?, ?)",
            rows,
        )
        conn.commit()
        return dataset_id
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def get_latest() -> dict | None:
    """Return the most recent dataset's KPIs in the same shape as kpi.compute_kpis()."""
    conn = connect()
    try:
        cur = conn.cursor()
        cur.execute(
            "SELECT TOP 1 d.DatasetId, d.FileName, d.BlobPath, d.UploadedAt, d.RowsRead, "
            "d.RowsValid, d.RowsRejected, s.TotalRevenue, s.TotalOrders, s.TotalUnits, "
            "s.AvgOrderValue, s.PeriodStart, s.PeriodEnd "
            "FROM dbo.Datasets d JOIN dbo.KpiSummary s ON s.DatasetId = d.DatasetId "
            "ORDER BY d.DatasetId DESC"
        )
        row = cur.fetchone()
        if row is None:
            return None
        dataset_id = int(row[0])
        result = {
            "dataset": {
                "dataset_id": dataset_id,
                "file_name": row[1],
                "blob_path": row[2],
                "uploaded_at": row[3].isoformat() if row[3] else None,
            },
            "report": {"rows_read": row[4], "rows_valid": row[5], "rows_rejected": row[6]},
            "kpis": {
                "summary": {
                    "total_revenue": float(row[7]),
                    "total_orders": int(row[8]),
                    "total_units": int(row[9]),
                    "avg_order_value": float(row[10]),
                    "period_start": row[11].isoformat(),
                    "period_end": row[12].isoformat(),
                }
            },
        }
        cur.execute(
            "SELECT Dimension, Label, Revenue, Units FROM dbo.KpiBreakdown WHERE DatasetId = ?",
            (dataset_id,),
        )
        grouped = {key: [] for key in BREAKDOWN_KEYS}
        lookup = {dimension: key for key, dimension in BREAKDOWN_KEYS.items()}
        for dimension, label, revenue, units in cur.fetchall():
            grouped[lookup[dimension]].append(
                {"label": label, "revenue": float(revenue), "units": int(units)}
            )
        for key, items in grouped.items():
            if key == "by_month":
                items.sort(key=lambda x: x["label"])
            else:
                items.sort(key=lambda x: (-x["revenue"], x["label"]))
        result["kpis"].update(grouped)
        return result
    finally:
        conn.close()
