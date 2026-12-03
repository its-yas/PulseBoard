"""Database-layer tests without a real database:
1. every table/column used in shared/db.py exists in sql/schema.sql;
2. save_run() + get_latest() round-trip through a fake mssql_python driver
   (checks parameter counts, types and that the KPIs come back identical).
"""

import datetime as dt
import decimal
import importlib
import pathlib
import re
import sys
import types
import unittest
from unittest import mock

BACKEND = pathlib.Path(__file__).resolve().parents[1]
ROOT = BACKEND.parent
sys.path.insert(0, str(ROOT))

config = importlib.import_module("backend.shared.config")
db = importlib.import_module("backend.shared.db")
identity = importlib.import_module("backend.shared.identity")
kpi = importlib.import_module("backend.shared.kpi")


def schema_columns() -> dict:
    text = (ROOT / "sql" / "schema.sql").read_text(encoding="utf-8")
    tables = {}
    for name, body in re.findall(r"CREATE TABLE dbo\.(\w+) \((.*?)\n\);", text, re.S):
        cols = set()
        for line in body.splitlines():
            m = re.match(r"\s+(\w+)\s+(INT|NVARCHAR|VARCHAR|DECIMAL|DATE|DATETIME2)", line)
            if m:
                cols.add(m.group(1))
        tables[name] = cols
    return tables


class SchemaMatchesCode(unittest.TestCase):
    def test_columns_exist(self):
        tables = schema_columns()
        self.assertEqual(set(tables), {"Datasets", "KpiSummary", "KpiBreakdown"})
        source = (BACKEND / "shared" / "db.py").read_text(encoding="utf-8")
        for table, cols in re.findall(r"INSERT INTO dbo\.(\w+) \(([^)]*)\)", source):
            for col in [re.sub(r"[\s\"]", "", c) for c in cols.split(",")]:
                self.assertIn(col, tables[table], f"{table}.{col} missing in schema.sql")
        for alias_col in re.findall(r"\b[ds]\.(\w+)", source):
            self.assertTrue(any(alias_col in c for c in tables.values()), alias_col)

    def test_breakdown_dimensions_match_check_constraint(self):
        text = (ROOT / "sql" / "schema.sql").read_text(encoding="utf-8")
        allowed = set(re.search(r"Dimension IN \(([^)]*)\)", text).group(1).replace("'", "").replace(" ", "").split(","))
        self.assertEqual(set(db.BREAKDOWN_KEYS.values()), allowed)


class FakeDriver:
    """Minimal in-memory stand-in for mssql_python with SQL Server-like return types."""

    def __init__(self):
        self.datasets, self.summary, self.breakdown = [], [], []
        self.connection_args = None

    def connect(self, conn_str, **kwargs):
        self.connection_args = (conn_str, kwargs)
        return FakeConn(self)


class FakeConn:
    def __init__(self, drv):
        self.drv = drv

    def cursor(self):
        return FakeCursor(self.drv)

    def commit(self):
        pass

    def rollback(self):
        pass

    def close(self):
        pass


class FakeCursor:
    def __init__(self, drv):
        self.drv, self.result = drv, []

    def execute(self, sql, params=()):
        assert sql.count("?") == len(params), (sql, params)
        if sql.startswith("INSERT INTO dbo.Datasets"):
            self.drv.datasets.append(params)
            self.result = [(len(self.drv.datasets),)]
        elif sql.startswith("INSERT INTO dbo.KpiSummary"):
            assert isinstance(params[5], dt.date) and isinstance(params[6], dt.date)
            self.drv.summary.append(params)
        elif "TOP 1" in sql:
            d, s = self.drv.datasets[-1], self.drv.summary[-1]
            D = lambda x: decimal.Decimal(str(x)).quantize(decimal.Decimal("0.01"))
            self.result = [(len(self.drv.datasets), d[0], d[1], dt.datetime(2026, 12, 1, 18, 0),
                            d[2], d[3], d[4], D(s[1]), s[2], s[3], D(s[4]), s[5], s[6])]
        elif "FROM dbo.KpiBreakdown" in sql:
            self.result = [(b[1], b[2], decimal.Decimal(str(b[3])), b[4])
                           for b in self.drv.breakdown if b[0] == params[0]]

    def executemany(self, sql, rows):
        keys = set()
        for r in rows:
            assert sql.count("?") == len(r)
            key = (r[0], r[1], r[2].casefold())  # case-insensitive PK, like the real DB
            assert key not in keys, f"duplicate primary key {key}"
            assert len(r[2]) <= 100
            keys.add(key)
        self.drv.breakdown.extend(rows)

    def fetchone(self):
        return self.result[0] if self.result else None

    def fetchall(self):
        return self.result


class RoundTrip(unittest.TestCase):
    def setUp(self):
        self.driver = FakeDriver()
        self.patches = [
            mock.patch.dict(sys.modules, {"mssql_python": self.driver}),
            mock.patch.object(config, "SQL_SERVER", "pulseboard-sql-server.database.windows.net"),
            mock.patch.object(identity, "_credential", object()),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()

    def test_sample_round_trip(self):
        k, report = kpi.process_csv((ROOT / "data" / "sample_sales.csv").read_text(encoding="utf-8"))
        dataset_id = db.save_run("sample_sales.csv", "azure:datasets/raw/x.csv", report, k)
        self.assertEqual(dataset_id, 1)
        conn_str, kwargs = self.driver.connection_args
        self.assertIn("token_provider", kwargs)
        self.assertNotIn("pwd", conn_str.lower())
        back = db.get_latest()
        self.assertEqual(back["kpis"], k)
        self.assertEqual(back["report"]["rows_valid"], 511)

    def test_case_variants_do_not_break_primary_key(self):
        head = ",".join(kpi.REQUIRED_COLUMNS) + "\n"
        text = head + "A,2026-01-01,Rabat,Home,Coffee Mug,1,10\nB,2026-01-02,rabat,home,coffee mug,2,10\n"
        k, report = kpi.process_csv(text)
        self.assertEqual(len(k["top_products"]), 1)
        self.assertEqual(k["top_products"][0], {"label": "Coffee Mug", "revenue": 30.0, "units": 3})
        db.save_run("x.csv", "azure:datasets/raw/x.csv", report, k)  # fake asserts PK uniqueness


if __name__ == "__main__":
    unittest.main()
