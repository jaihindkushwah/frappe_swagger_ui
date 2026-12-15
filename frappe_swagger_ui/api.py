"""Frappe adapter for the source-only OpenAPI generator."""
import json
from pathlib import Path

import frappe
from werkzeug.wrappers import Response

from .openapi_generator import generate
from .scanner import ScanFailure


def _config():
    installed = set(frappe.get_installed_apps())
    configured = frappe.conf.get("frappe_swagger_ui_apps")
    if configured is None:
        configured = frappe.conf.get("openapi_docs_apps")
    apps = configured if configured is not None else sorted(installed - {"frappe", "frappe_swagger_ui"})
    if not isinstance(apps, list) or any(not isinstance(app, str) or not app.isidentifier() for app in apps):
        raise ValueError("frappe_swagger_ui_apps must be a list of application names")
    app_roots = {}
    for app in apps:
        if app not in installed:
            continue
        try:
            package = Path(frappe.get_app_path(app)).resolve()
        except (ImportError, OSError):
            continue
        if (package / "__init__.py").is_file():
            app_roots[app] = str(package.parent)
    fallback_root = str(Path(__file__).resolve().parent.parent)
    return {
        "apps": apps,
        "source_roots": sorted(set(app_roots.values())) or [fallback_root],
        "_app_roots": app_roots,
        "frappe_version": frappe.__version__,
        "server_url": "/",
        "title": frappe.conf.get("openapi_docs_title") or "Frappe RPC API",
        "version": frappe.conf.get("openapi_docs_version") or "1.0.0",
        "introduction": frappe.conf.get("openapi_docs_introduction") or "Generated from installed application source. Runtime availability and permissions may differ.",
        "tags": frappe.conf.get("openapi_docs_tags") or [],
        "operations": frappe.conf.get("openapi_docs_operations") or {},
    }


def _json_response(body, status=200):
    return Response(
        json.dumps(body, ensure_ascii=False),
        status=status,
        mimetype="application/json",
        headers={"Cache-Control": "no-store"},
    )


@frappe.whitelist(methods=["GET"])
def openapi(app=None, nested_objects=False):
    """Return the current source-derived OpenAPI document without an RPC envelope."""
    try:
        config = _config()
        app_roots = config.pop("_app_roots")
        if app is not None:
            if not isinstance(app, str) or app not in config["apps"]:
                return _json_response({"error": "application is not configured"}, 404)
            config["apps"] = [app]
            config["source_roots"] = [app_roots.get(app, config["source_roots"][0])]
            config["title"] = app[:1].upper() + app[1:] + " - " + config["title"]
        project = Path(config["source_roots"][0])
        schema = generate(None, project, config, nested_objects=nested_objects in (True, 1, "1", "true"))
        schema["x-discovery-diagnostics"].extend(
            {"code": "app_not_installed_or_source_missing", "app": name}
            for name in config["apps"] if name not in app_roots
        )
        return _json_response(schema)
    except ScanFailure as error:
        return _json_response({"error": "source scan incomplete", "diagnostics": error.diagnostics}, 503)
    except (ValueError, OSError, UnicodeError, TypeError) as error:
        return _json_response({"error": "documentation generation failed", "code": type(error).__name__}, 503)

