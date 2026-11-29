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
    if not isinstance(apps, list) or not apps or any(app not in installed for app in apps):
        raise ValueError("frappe_swagger_ui_apps must list installed applications")
    roots = sorted({str(Path(frappe.get_app_path(app)).resolve().parent) for app in apps})
    return {
        "apps": apps,
        "source_roots": roots,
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
def openapi(app=None):
    """Return the current source-derived OpenAPI document without an RPC envelope."""
    try:
        config = _config()
        if app is not None:
            if not isinstance(app, str) or app not in config["apps"]:
                return _json_response({"error": "application is not configured"}, 404)
            config["apps"] = [app]
            config["source_roots"] = [str(Path(frappe.get_app_path(app)).resolve().parent)]
            config["title"] = app + " - " + config["title"]
        project = Path(config["source_roots"][0])
        return _json_response(generate(None, project, config))
    except ScanFailure as error:
        return _json_response({"error": "source scan incomplete", "diagnostics": error.diagnostics}, 503)
    except (ValueError, OSError, UnicodeError, TypeError) as error:
        return _json_response({"error": "documentation generation failed", "code": type(error).__name__}, 503)

