"""Handler-level tests: call the HTTP functions the way the Functions host does,
with Blob in local-folder mode and Azure SQL replaced by fakes.
Requires the packages from requirements.txt (run inside backend/.venv):
    python -m unittest discover -s tests -v
"""

import importlib
import json
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

BACKEND = pathlib.Path(__file__).resolve().parents[1]
DATA = BACKEND.parent / "data"
sys.path.insert(0, str(BACKEND.parent))  # so "backend.upload" etc. are importable (relative imports)

import azure.functions as func  # noqa: E402

config = importlib.import_module("backend.shared.config")
storage = importlib.import_module("backend.shared.storage")
db = importlib.import_module("backend.shared.db")
identity = importlib.import_module("backend.shared.identity")
upload = importlib.import_module("backend.upload")
kpis_fn = importlib.import_module("backend.kpis")
health = importlib.import_module("backend.health")


def call(module, method="GET", body=b"", params=None):
    req = func.HttpRequest(method=method, url="/api/x", body=body, params=params or {}, headers={})
    res = module.main(req)
    return res.status_code, json.loads(res.get_body())


class FunctionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        patches = {
            "STORAGE_ACCOUNT_URL": "", "STORAGE_CONNECTION_STRING": "", "SQL_SERVER": "",
            "AZURE_CLIENT_ID": "", "RUNNING_IN_AZURE": False,
        }
        self.patchers = [mock.patch.object(config, k, v) for k, v in patches.items()]
        self.patchers.append(mock.patch.object(storage, "LOCAL_ROOT", pathlib.Path(self.tmp.name)))
        for p in self.patchers:
            p.start()

    def tearDown(self):
        for p in self.patchers:
            p.stop()
        self.tmp.cleanup()

    def upload_file(self, name):
        return call(upload, "POST", (DATA / name).read_bytes(), {"name": name})

    # --- data cleaning through the API ---
    def test_dirty_upload(self):
        status, d = self.upload_file("sample_sales_dirty.csv")
        self.assertEqual(status, 200)
        self.assertEqual(d["report"]["rows_read"], 9)
        self.assertEqual(d["report"]["rows_valid"], 4)
        self.assertEqual(d["kpis"]["summary"]["total_revenue"], 896.0)  # 298 + 189 + 159 + 250
        self.assertEqual(d["kpis"]["summary"]["total_orders"], 4)
        self.assertTrue(d["steps"]["blob_raw"]["path"].startswith("local:datasets/raw/"))

    def test_invalid_inputs_store_nothing(self):
        cases = {
            "empty body": b"",
            "header only": b"order_id,order_date,region,category,product,quantity,unit_price\n",
            "wrong columns": b"name,age\nAli,20\n",
            "not utf-8": b"\xff\xfe\x00\x00bad",
            "all rows invalid": b"order_id,order_date,region,category,product,quantity,unit_price\nA,bad,R,C,P,1,1\n",
        }
        for label, body in cases.items():
            with self.subTest(label):
                status, d = call(upload, "POST", body, {"name": "x.csv"})
                self.assertEqual(status, 400, d)
                self.assertIn("error", d)
        self.assertFalse(any(pathlib.Path(self.tmp.name).rglob("*.csv")))

    def test_same_name_twice_keeps_both_files(self):
        self.upload_file("sample_sales_dirty.csv")
        self.upload_file("sample_sales_dirty.csv")
        self.assertEqual(len(list(pathlib.Path(self.tmp.name).rglob("raw/*.csv"))), 2)

    def test_file_name_cannot_escape_folder(self):
        status, d = call(upload, "POST", (DATA / "sample_sales_dirty.csv").read_bytes(), {"name": "..\\..\\evil.csv"})
        self.assertEqual(status, 200)
        self.assertEqual(d["dataset"]["file_name"], "evil.csv")

    # --- no silent fallbacks ---
    def test_azure_without_settings_is_refused(self):
        with mock.patch.object(config, "RUNNING_IN_AZURE", True):
            status, d = self.upload_file("sample_sales.csv")
            self.assertEqual(status, 500)
            self.assertEqual(len(d["details"]), 3)
            status, d = call(health)
            self.assertEqual((status, d["status"]), (503, "misconfigured"))
        self.assertFalse(any(pathlib.Path(self.tmp.name).rglob("*.csv")))

    def test_real_connection_string_is_refused(self):
        with mock.patch.object(config, "STORAGE_CONNECTION_STRING", "DefaultEndpointsProtocol=https;AccountName=x"):
            status, d = self.upload_file("sample_sales.csv")
        self.assertEqual(status, 500)
        self.assertIn("STORAGE_CONNECTION_STRING", d["details"][0])

    def test_sql_failure_is_reported_as_502(self):
        with mock.patch.object(config, "SQL_SERVER", "fake.database.windows.net"), \
             mock.patch.object(db, "save_run", side_effect=RuntimeError("Login failed for user")):
            status, d = self.upload_file("sample_sales.csv")
        self.assertEqual(status, 502)
        self.assertFalse(d["steps"]["sql"]["saved"])
        self.assertIn("login failed", d["steps"]["sql"]["error"])
        self.assertTrue(d["steps"]["blob_raw"]["saved"])
        self.assertIn("NOT saved to Azure SQL", d["error"])

    def test_sql_success(self):
        with mock.patch.object(config, "SQL_SERVER", "fake.database.windows.net"), \
             mock.patch.object(db, "save_run", return_value=7):
            status, d = self.upload_file("sample_sales.csv")
        self.assertEqual(status, 200)
        self.assertEqual(d["steps"]["sql"], {"enabled": True, "saved": True, "dataset_id": 7})

    def test_kpis_read_is_flagged_when_sql_down(self):
        self.upload_file("sample_sales.csv")
        with mock.patch.object(config, "SQL_SERVER", "fake.database.windows.net"), \
             mock.patch.object(db, "get_latest", side_effect=RuntimeError("timeout")):
            status, d = call(kpis_fn)
        self.assertEqual(status, 200)
        self.assertTrue(d["degraded"])
        self.assertEqual(d["source"], "blob-fallback")
        self.assertIn("unreachable", d["warning"])

    def test_kpis_empty_sql_does_not_fall_back(self):
        self.upload_file("sample_sales.csv")  # leaves a Blob copy
        with mock.patch.object(config, "SQL_SERVER", "fake.database.windows.net"), \
             mock.patch.object(db, "get_latest", return_value=None):
            status, _ = call(kpis_fn)
        self.assertEqual(status, 404)

    def test_identity_choice(self):
        from azure.identity import AzureCliCredential, ManagedIdentityCredential
        for in_azure, client_id, expected in (
            (False, "", AzureCliCredential),
            (True, "", ManagedIdentityCredential),
            (False, "11111111-2222-3333-4444-555555555555", ManagedIdentityCredential),
        ):
            with self.subTest(in_azure=in_azure, client_id=client_id), \
                 mock.patch.object(config, "RUNNING_IN_AZURE", in_azure), \
                 mock.patch.object(config, "AZURE_CLIENT_ID", client_id), \
                 mock.patch.object(identity, "_credential", None):
                self.assertIsInstance(identity.credential(), expected)

    def test_sql_connection_string_has_no_secret(self):
        with mock.patch.object(config, "SQL_SERVER", "pulseboard-sql-server.database.windows.net"):
            cs = db._connection_string().lower()
        for forbidden in ("pwd=", "password", "uid=", "authentication="):
            self.assertNotIn(forbidden, cs)
        self.assertIn("encrypt=yes", cs)

    def test_kpis_from_sql_include_rejection_reasons_from_blob_copy(self):
        with mock.patch.object(config, "SQL_SERVER", "fake.database.windows.net"), \
             mock.patch.object(db, "save_run", return_value=2):
            self.upload_file("sample_sales_dirty.csv")
        sql_row = {"dataset": {"dataset_id": 2}, "report": {"rows_read": 9, "rows_valid": 4, "rows_rejected": 5}, "kpis": {}}
        with mock.patch.object(config, "SQL_SERVER", "fake.database.windows.net"), \
             mock.patch.object(db, "get_latest", return_value=dict(sql_row, report=dict(sql_row["report"]))):
            status, d = call(kpis_fn)
        self.assertEqual(status, 200)
        self.assertEqual(d["source"], "azure-sql")
        self.assertEqual(len(d["report"]["rejected_by_reason"]), 5)
        # a Blob copy from another dataset must not be merged
        with mock.patch.object(config, "SQL_SERVER", "fake.database.windows.net"), \
             mock.patch.object(db, "get_latest", return_value={"dataset": {"dataset_id": 99}, "report": {}, "kpis": {}}):
            _, d = call(kpis_fn)
        self.assertNotIn("rejected_by_reason", d["report"])

    def test_health_local(self):
        status, d = call(health)
        self.assertEqual(status, 200)
        self.assertEqual(d["config"]["storage"], "local-folder")
        self.assertEqual(d["checks"]["sql"], "disabled (SQL_SERVER not set)")


if __name__ == "__main__":
    unittest.main()
