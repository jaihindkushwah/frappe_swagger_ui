import frappe


def get_context(context):
    if frappe.session.user == "Guest":
        raise frappe.PermissionError
    context.no_cache = 1
    context.sitemap = 0
