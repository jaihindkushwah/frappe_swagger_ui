# Frappe Swagger UI

This directory is an independent Frappe app. It can be copied into its own Git repository as the repository root. It contains the scanner, generator, Frappe route, Swagger UI assets, and packaging metadata; no host application files are required.

The Git repository may be named `frappe-swagger-ui`; the Python package and Frappe app are named `frappe_swagger_ui` because Python imports cannot contain hyphens.

## Install

From a Frappe v15 or v16 bench, install this app from its separate Git URL. Use `bench get-app` rather than cloning directly into `apps/`; Bench installs the Python package and registers the app:

```sh
bench get-app https://github.com/YOUR_ORG/frappe-swagger-ui.git
bench --site YOUR_SITE install-app frappe_swagger_ui
bench build --app frappe_swagger_ui
```

If you previously cloned the repository manually into `apps/frappe-swagger-ui`, move that clone out of the bench first (keep it as a backup), then run `bench get-app`. Copying a folder into `apps/` alone does not install the Python package or register it with Bench.

Sign in to the site and open `/docs`. The page uses local Swagger UI assets and fetches a fresh schema from `/api/method/frappe_swagger_ui.api.openapi`. That method returns raw OpenAPI JSON with `Cache-Control: no-store`. `/docs` and its schema method require an authenticated session. **Try it out** uses the Frappe site's own origin, so cross-origin credentialed CORS is not needed for this integration. Existing API permissions and CSRF checks still apply.

By default, the schema scans all installed non-framework apps except this documentation app. To restrict it, set a site config value:

```sh
bench --site YOUR_SITE set-config frappe_swagger_ui_apps '["your_app"]' --parse
```

With two or more configured apps, `/docs` shows an app tab for each one. `/docs?app=your_app` opens a specific tab. Each tab requests `/api/method/frappe_swagger_ui.api.openapi?app=your_app`, which includes only that app; an app outside the configured list gets HTTP 404. Calling the schema method without `app` retains the combined schema for API clients.

Within each app tab, endpoints are grouped by their Python module. Headings split dots and underscores into spaces and capitalize each word. Each endpoint has one module tag by default, so it does not also appear in a duplicate app-wide group. Functions defined in the app's root `__init__.py` use the app name as their module group. Explicit per-operation `tags` override this default and may place an endpoint in multiple groups.

Authentication-related function names (such as `login`, `get_logged_user`, `create_user`, `sign_up`, `forget_password`, and `reset_password`) and endpoints in `auth`, `authentication`, `oauth`, or `oauth2` modules are grouped under **Authentication**, displayed as the first accordion when present. Detection uses function names and module names; use per-operation `tags` to correct custom names or override the grouping. This grouping does not change endpoint permissions or guest access.

A configured app that is not installed or whose source package is missing returns a valid schema with empty `paths` and an `app_not_installed_or_source_missing` diagnostic. An empty configured list also returns empty `paths`. Apps outside the configured list still return HTTP 404. The previous `openapi_docs_apps` key remains supported when `frappe_swagger_ui_apps` is unset.

Optional site config keys are `openapi_docs_title`, `openapi_docs_version`, `openapi_docs_introduction`, `openapi_docs_tags` (a JSON list), and `openapi_docs_operations` (a JSON object keyed by dotted function name). Per-operation metadata accepts `description`, `tags`, `examples` (`request` and `response`), `request_schema`, and `response_schema`. It enriches only discovered endpoints and cannot change methods or guest access. Keep credentials and sensitive examples out of metadata.

The generator scans installed app package roots on each schema request using Python AST. It never imports scanned modules or calls the discovered APIs. It documents module-level whitelisted functions and reports unresolved methods, nested/class methods, and hook overrides as diagnostics. It cannot prove runtime availability, user permissions, dynamic decorator values, or arbitrary request and response shapes. Malformed Python source returns a sanitized HTTP 503 response until repaired.

## Development

The Python scanner and generator can be exercised without Frappe. Running the website integration itself requires a Frappe v15/v16 bench; Frappe and Werkzeug are supplied by that environment. No additional web framework or service is installed by this package.

"# frappe-swagger-ui"
"# frappe_swagger_ui" 
