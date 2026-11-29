import importlib
import json
import sys
import tempfile
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from frappe_swagger_ui.openapi_generator import generate
from frappe_swagger_ui.scanner import ScanFailure


class LibraryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.app = self.root / "demo"
        self.app.mkdir()
        (self.app / "__init__.py").write_text("")
        self.source = self.app / "api.py"
        self.config = {"apps": ["demo"], "source_roots": [str(self.root)], "frappe_version": "16", "server_url": "/"}

    def tearDown(self):
        self.temp.cleanup()

    def schema(self):
        return generate(None, self.root, self.config)

    def test_source_changes_and_unresolved_methods(self):
        self.source.write_text('from frappe import whitelist as api\n@api(methods=["POST"], allow_guest=True)\ndef first(value: int) -> str: pass\n')
        path = "/api/method/demo.api.first"
        self.assertEqual(self.schema()["paths"][path]["post"]["security"], [])
        self.source.write_text('import frappe\n@frappe.whitelist(methods=METHODS)\ndef unknown(): pass\n')
        self.assertEqual(self.schema()["paths"], {})
        self.source.write_text('import frappe\n@frappe.whitelist()\ndef changed(): pass\n')
        self.source.rename(self.app / "renamed.py")
        self.assertIn("/api/method/demo.renamed.changed", self.schema()["paths"])
        (self.app / "renamed.py").unlink()
        self.assertEqual(self.schema()["paths"], {})
        self.source.write_text('def broken(: pass')
        with self.assertRaises(ScanFailure):
            self.schema()

    def test_bench_app_markers(self):
        package = Path(__file__).resolve().parents[1] / "frappe_swagger_ui"
        self.assertTrue(all((package / name).is_file() for name in ("hooks.py", "modules.txt", "patches.txt")))

    def test_frappe_adapter_returns_raw_json(self):
        self.source.write_text('import frappe\n@frappe.whitelist()\ndef live(): pass\n')
        frappe = types.ModuleType("frappe")
        frappe.__version__ = "16.0.0"
        frappe.conf = {}
        frappe.get_installed_apps = lambda: ["frappe", "demo", "frappe_swagger_ui"]
        frappe.get_app_path = lambda app: str(self.root / app)
        frappe.whitelist = lambda **kwargs: lambda function: function
        wrappers = types.ModuleType("werkzeug.wrappers")

        class Response:
            def __init__(self, body, status, mimetype, headers):
                self.body = body
                self.status = status
                self.mimetype = mimetype
                self.headers = headers

        wrappers.Response = Response
        werkzeug = types.ModuleType("werkzeug")
        saved = {name: sys.modules.get(name) for name in ("frappe", "werkzeug", "werkzeug.wrappers", "frappe_swagger_ui.api")}
        sys.modules.update({"frappe": frappe, "werkzeug": werkzeug, "werkzeug.wrappers": wrappers})
        try:
            sys.modules.pop("frappe_swagger_ui.api", None)
            api = importlib.import_module("frappe_swagger_ui.api")
            frappe.conf["openapi_docs_apps"] = ["missing"]
            frappe.conf["frappe_swagger_ui_apps"] = ["demo"]
            response = api.openapi()
            self.assertEqual(response.status, 200)
            self.assertEqual(response.mimetype, "application/json")
            self.assertEqual(response.headers["Cache-Control"], "no-store")
            schema = json.loads(response.body)
            self.assertEqual(schema["servers"], [{"url": "/"}])
            self.assertIn("/api/method/demo.api.live", schema["paths"])
            frappe.conf.pop("frappe_swagger_ui_apps")
            frappe.conf["openapi_docs_apps"] = ["demo"]
            self.assertEqual(api._config()["apps"], ["demo"])
            other = self.root / "other"
            other.mkdir()
            (other / "__init__.py").write_text("")
            (other / "api.py").write_text("import frappe\n@frappe.whitelist()\ndef second(): pass\n")
            frappe.get_installed_apps = lambda: ["frappe", "demo", "other", "frappe_swagger_ui"]
            frappe.conf["frappe_swagger_ui_apps"] = ["demo", "other"]
            demo_schema = json.loads(api.openapi(app="demo").body)
            other_schema = json.loads(api.openapi(app="other").body)
            self.assertEqual(set(demo_schema["paths"]), {"/api/method/demo.api.live"})
            self.assertEqual(set(other_schema["paths"]), {"/api/method/other.api.second"})
            self.assertEqual(api.openapi(app="frappe").status, 404)
            combined = json.loads(api.openapi().body)
            self.assertEqual(set(combined["paths"]), {"/api/method/demo.api.live", "/api/method/other.api.second"})
            frappe.conf["frappe_swagger_ui_apps"] = ["missing"]
            missing_response = api.openapi(app="missing")
            self.assertEqual(missing_response.status, 200)
            missing = json.loads(missing_response.body)
            self.assertEqual(missing["paths"], {})
            self.assertIn({"code": "app_not_installed_or_source_missing", "app": "missing"}, missing["x-discovery-diagnostics"])
            frappe.conf["frappe_swagger_ui_apps"] = []
            empty_response = api.openapi()
            self.assertEqual(empty_response.status, 200)
            self.assertEqual(json.loads(empty_response.body)["paths"], {})
        finally:
            for name, value in saved.items():
                if value is None:
                    sys.modules.pop(name, None)
                else:
                    sys.modules[name] = value


if __name__ == "__main__":
    unittest.main()
