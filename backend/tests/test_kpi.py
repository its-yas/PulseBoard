"""Unit tests for the KPI engine. Run from the backend folder:
    python -m unittest discover -s tests -v
"""

import csv
import io
import pathlib
import unittest

from shared import kpi

DATA = pathlib.Path(__file__).resolve().parents[2] / "data"


class CleaningTests(unittest.TestCase):
    def test_dirty_file_report(self):
        text = (DATA / "sample_sales_dirty.csv").read_text(encoding="utf-8")
        rows, report = kpi.clean_rows(text)
        self.assertEqual(report["rows_read"], 9)
        self.assertEqual(report["rows_valid"], 4)
        self.assertEqual(
            report["rejected_by_reason"],
            {"duplicate": 1, "invalid_date": 1, "invalid_number": 1,
             "missing_value": 1, "negative_or_zero": 1},
        )
        # region is trimmed and title-cased
        self.assertIn("Casablanca", {r["region"] for r in rows})

    def test_missing_column(self):
        with self.assertRaises(kpi.DatasetError) as ctx:
            kpi.clean_rows("order_id,order_date\nA,2026-01-01\n")
        self.assertIn("Missing required column", str(ctx.exception))

    def test_empty_and_header_only(self):
        with self.assertRaises(kpi.DatasetError):
            kpi.clean_rows("   ")
        with self.assertRaises(kpi.DatasetError):
            kpi.clean_rows(",".join(kpi.REQUIRED_COLUMNS) + "\n")

    def test_bom_is_ignored(self):
        text = "﻿" + ",".join(kpi.REQUIRED_COLUMNS) + "\nA,2026-01-01,Rabat,Home,Mug,2,10\n"
        rows, _ = kpi.clean_rows(text)
        self.assertEqual(len(rows), 1)


    def test_semicolon_and_decimal_comma(self):
        text = ";".join(kpi.REQUIRED_COLUMNS) + "\nA;2026-01-01;Rabat;Home;Mug;2;10,50\n"
        rows, report = kpi.clean_rows(text)
        self.assertEqual(report["delimiter"], ";")
        self.assertEqual(rows[0]["revenue"], 21.0)

    def test_nan_and_inf_rejected(self):
        head = ",".join(kpi.REQUIRED_COLUMNS) + "\n"
        text = head + "A,2026-01-01,Rabat,Home,Mug,1,nan\nB,2026-01-01,Rabat,Home,Mug,1,inf\nC,2026-01-01,Rabat,Home,Mug,1,5\n"
        _, report = kpi.clean_rows(text)
        self.assertEqual(report["rejected_by_reason"], {"invalid_number": 2})

    def test_short_row_is_missing_value(self):
        text = ",".join(kpi.REQUIRED_COLUMNS) + "\nA,2026-01-01,Rabat\nB,2026-01-01,Rabat,Home,Mug,1,5\n"
        _, report = kpi.clean_rows(text)
        self.assertEqual(report["rejected_by_reason"], {"missing_value": 1})

    def test_not_a_csv(self):
        with self.assertRaises(kpi.DatasetError):
            kpi.clean_rows("hello world\nthis is not a dataset\n")


class KpiTests(unittest.TestCase):
    def setUp(self):
        self.text = (
            ",".join(kpi.REQUIRED_COLUMNS) + "\n"
            "A,2026-01-10,Rabat,Home,Mug,2,10\n"
            "A,2026-01-10,Rabat,Office,Lamp,1,100\n"
            "B,2026-02-01,Fes,Home,Mug,3,10\n"
        )

    def test_summary(self):
        k, _ = kpi.process_csv(self.text)
        s = k["summary"]
        self.assertEqual(s["total_revenue"], 150.0)
        self.assertEqual(s["total_orders"], 2)
        self.assertEqual(s["total_units"], 6)
        self.assertEqual(s["avg_order_value"], 75.0)
        self.assertEqual((s["period_start"], s["period_end"]), ("2026-01-10", "2026-02-01"))

    def test_breakdowns(self):
        k, _ = kpi.process_csv(self.text)
        self.assertEqual(k["by_category"][0], {"label": "Office", "revenue": 100.0, "units": 1})
        self.assertEqual([m["label"] for m in k["by_month"]], ["2026-01", "2026-02"])
        self.assertEqual(k["top_products"][0]["label"], "Lamp")

    def test_sample_dataset_matches_independent_sum(self):
        text = (DATA / "sample_sales.csv").read_text(encoding="utf-8")
        k, report = kpi.process_csv(text)
        expected = round(sum(int(r["quantity"]) * float(r["unit_price"])
                             for r in csv.DictReader(io.StringIO(text))), 2)
        self.assertEqual(report["rows_rejected"], 0)
        self.assertAlmostEqual(k["summary"]["total_revenue"], expected, places=2)
        self.assertAlmostEqual(sum(c["revenue"] for c in k["by_category"]), expected, places=2)


if __name__ == "__main__":
    unittest.main()
