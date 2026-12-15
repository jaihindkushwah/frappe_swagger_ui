from hashlib import sha256
from pathlib import Path

import frappe


def get_context(context):
    if frappe.session.user == "Guest":
        raise frappe.PermissionError
    from frappe_swagger_ui.api import _config

    context.openapi_apps = _config()["apps"]
    curl_script = Path(__file__).resolve().parents[1] / "public" / "docs-curl.js"
    context.openapi_curl_version = sha256(curl_script.read_bytes()).hexdigest()[:12]
    context.no_cache = 1
    context.sitemap = 0
