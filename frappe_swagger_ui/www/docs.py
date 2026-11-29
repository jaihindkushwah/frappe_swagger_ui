import frappe


def get_context(context):
    if frappe.session.user == "Guest":
        raise frappe.PermissionError
    from frappe_swagger_ui.api import _config

    context.openapi_apps = _config()["apps"]
    context.no_cache = 1
    context.sitemap = 0
