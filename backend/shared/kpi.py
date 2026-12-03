"""PulseBoard KPI engine.

Pure Python (standard library only) so it can be unit-tested without Azure.
Input: CSV text with one line per order item.
Output: a cleaning report + a KPI dictionary.

Expected columns (case/space-insensitive):
    order_id, order_date (YYYY-MM-DD), region, category, product,
    quantity (positive integer), unit_price (non-negative number)
"""

from __future__ import annotations

import csv
import datetime as dt
import io
import math
from collections import Counter, defaultdict

REQUIRED_COLUMNS = (
    "order_id",
    "order_date",
    "region",
    "category",
    "product",
    "quantity",
    "unit_price",
)
MAX_CSV_BYTES = 5 * 1024 * 1024  # keep the demo small and cheap
TOP_PRODUCTS = 5
MAX_LABEL_LENGTH = 100  # matches NVARCHAR(100) in dbo.KpiBreakdown


class DatasetError(ValueError):
    """Raised when the uploaded file cannot be processed at all (HTTP 400)."""


def _normalise_header(name: str) -> str:
    return name.strip().lower().replace(" ", "_")


def _detect_delimiter(text: str) -> str:
    """Comma by default; semicolon or tab if the header uses them
    (French-locale Excel exports CSV with ';' and decimal commas)."""
    header = text.splitlines()[0] if text else ""
    counts = {d: header.count(d) for d in (",", ";", "\t")}
    best = max(counts, key=counts.get)
    return best if counts[best] > 0 else ","


def _to_number(value: str, delimiter: str) -> float:
    if delimiter != ",":
        value = value.replace(",", ".")  # "149,50" -> "149.50"
    return float(value)


def _clean_label(value: str) -> str:
    # " casablanca " -> "Casablanca"
    return " ".join(value.split()).title()[:MAX_LABEL_LENGTH]


def clean_rows(csv_text: str) -> tuple[list[dict], dict]:
    """Validate and clean the CSV. Returns (valid_rows, report)."""
    if not csv_text or not csv_text.strip():
        raise DatasetError("The file is empty.")
    if len(csv_text.encode("utf-8")) > MAX_CSV_BYTES:
        raise DatasetError("The file is larger than 5 MB.")

    text = csv_text.lstrip("﻿")  # remove Excel BOM if present
    delimiter = _detect_delimiter(text)
    reader = csv.DictReader(io.StringIO(text), delimiter=delimiter)
    if not reader.fieldnames:
        raise DatasetError("The file has no header row.")

    header_map = {_normalise_header(h): h for h in reader.fieldnames if h}
    missing = [c for c in REQUIRED_COLUMNS if c not in header_map]
    if missing:
        raise DatasetError("Missing required column(s): " + ", ".join(missing))

    rejected = Counter()
    seen = set()
    valid: list[dict] = []
    rows_read = 0

    for raw in reader:
        rows_read += 1
        row = {c: (raw.get(header_map[c]) or "").strip() for c in REQUIRED_COLUMNS}

        if any(row[c] == "" for c in REQUIRED_COLUMNS):
            rejected["missing_value"] += 1
            continue
        try:
            order_date = dt.date.fromisoformat(row["order_date"])
        except ValueError:
            rejected["invalid_date"] += 1
            continue
        try:
            quantity = int(row["quantity"])
            unit_price = _to_number(row["unit_price"], delimiter)
        except ValueError:
            rejected["invalid_number"] += 1
            continue
        if not math.isfinite(unit_price):  # float() accepts "nan" and "inf"
            rejected["invalid_number"] += 1
            continue
        if quantity <= 0 or unit_price < 0:
            rejected["negative_or_zero"] += 1
            continue

        key = tuple(row[c] for c in REQUIRED_COLUMNS)
        if key in seen:
            rejected["duplicate"] += 1
            continue
        seen.add(key)

        valid.append(
            {
                "order_id": row["order_id"],
                "order_date": order_date,
                "region": _clean_label(row["region"]),
                "category": _clean_label(row["category"]),
                "product": " ".join(row["product"].split())[:MAX_LABEL_LENGTH],
                "quantity": quantity,
                "unit_price": unit_price,
                "revenue": round(quantity * unit_price, 2),
            }
        )

    if rows_read == 0:
        raise DatasetError("The file has a header but no data rows.")

    report = {
        "delimiter": {"\t": "tab"}.get(delimiter, delimiter),
        "rows_read": rows_read,
        "rows_valid": len(valid),
        "rows_rejected": rows_read - len(valid),
        "rejected_by_reason": dict(sorted(rejected.items())),
    }
    if not valid:
        raise DatasetError("No valid rows after cleaning: " + str(report["rejected_by_reason"]))
    return valid, report


def _breakdown(rows: list[dict], key_fn) -> list[dict]:
    """Group rows case-insensitively ("Coffee Mug" == "coffee mug"), like the
    database's default case-insensitive collation, keeping the first spelling seen.
    Without this, two spellings would collide on the KpiBreakdown primary key."""
    revenue = defaultdict(float)
    units = defaultdict(int)
    display = {}
    for r in rows:
        label = key_fn(r)
        k = label.casefold()
        display.setdefault(k, label)
        revenue[k] += r["revenue"]
        units[k] += r["quantity"]
    return [
        {"label": display[k], "revenue": round(revenue[k], 2), "units": units[k]}
        for k in revenue
    ]


def compute_kpis(rows: list[dict]) -> dict:
    """Aggregate cleaned rows into dashboard KPIs."""
    total_revenue = round(sum(r["revenue"] for r in rows), 2)
    total_units = sum(r["quantity"] for r in rows)
    total_orders = len({r["order_id"] for r in rows})
    dates = [r["order_date"] for r in rows]

    by_revenue = lambda items: sorted(items, key=lambda x: (-x["revenue"], x["label"]))
    return {
        "summary": {
            "total_revenue": total_revenue,
            "total_orders": total_orders,
            "total_units": total_units,
            "avg_order_value": round(total_revenue / total_orders, 2) if total_orders else 0.0,
            "period_start": min(dates).isoformat(),
            "period_end": max(dates).isoformat(),
        },
        "by_category": by_revenue(_breakdown(rows, lambda r: r["category"])),
        "by_region": by_revenue(_breakdown(rows, lambda r: r["region"])),
        "by_month": sorted(
            _breakdown(rows, lambda r: r["order_date"].strftime("%Y-%m")),
            key=lambda x: x["label"],
        ),
        "top_products": by_revenue(_breakdown(rows, lambda r: r["product"]))[:TOP_PRODUCTS],
    }


def process_csv(csv_text: str) -> tuple[dict, dict]:
    """Convenience wrapper: clean + aggregate. Returns (kpis, report)."""
    rows, report = clean_rows(csv_text)
    return compute_kpis(rows), report
