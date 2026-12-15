"""Build OpenAPI 3.0.3 from conservative scanner results."""
import ast
import json
import re
from pathlib import Path
from urllib.parse import urlparse

from .scanner import literal, scan

DEFAULT_METHODS = ("GET", "POST", "PUT", "DELETE")


def _default_tags(endpoint):
    """Recognize common authentication names without importing endpoint code."""
    name = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", endpoint.function.name).lower()
    name = "_" + name.strip("_") + "_"
    phrases = (
        "auth", "authenticate", "authentication", "login", "logout", "signin", "signout", "signup",
        "sign_in", "sign_out", "sign_up", "register", "registration", "logged_in", "logged_user",
        "logged_in_user", "create_user", "create_new_user", "user_create", "user_creation",
        "register_user", "forget_password", "forgot_password", "reset_password", "recover_password",
        "change_password", "update_password", "password_reset", "password_recovery", "password_change",
    )
    if any(part.lower() in {"auth", "authentication", "oauth", "oauth2"} for part in endpoint.module.split(".")[1:]):
        return ["Authentication"]
    if any("_" + phrase + "_" in name for phrase in phrases):
        return ["Authentication"]
    return [" ".join(endpoint.module.split(".")).replace("_", " ").title()]


def _default_apps(project):
    packages = [path.name for path in project.iterdir() if path.is_dir() and (path / "__init__.py").is_file()]
    return packages if len(packages) == 1 else []


def configuration(docs, project, supplied=None):
    path = docs / "config.json" if docs else None
    data = supplied if supplied is not None else json.loads(path.read_text(encoding="utf-8")) if path and path.is_file() else {}
    if not isinstance(data, dict):
        raise ValueError("invalid documentation configuration")
    allowed = {"title", "version", "introduction", "server_url", "frappe_version", "source_roots", "apps", "tags", "operations"}
    if set(data) - allowed:
        raise ValueError("unknown documentation configuration key")
    if any(not isinstance(data.get(key, ""), str) for key in ("title", "version", "introduction")):
        raise ValueError("title, version and introduction must be text")
    version = str(data.get("frappe_version", "15")).split(".")[0]
    if version not in ("15", "16"):
        raise ValueError("unsupported Frappe version; verify its default whitelist methods before configuring it")
    roots = data.get("source_roots", [str(project)])
    apps = data.get("apps", _default_apps(project) if docs else [])
    if not isinstance(roots, list) or not roots or not all(isinstance(v, str) for v in roots):
        raise ValueError("source_roots must be a nonempty list")
    if not isinstance(apps, list) or not all(isinstance(v, str) and v.isidentifier() for v in apps):
        raise ValueError("apps must be a list of package names")
    resolved = []
    for item in roots:
        root = (project / item).resolve() if not Path(item).is_absolute() else Path(item).resolve()
        if not root.is_dir() or (docs and apps and not any((root / app / "__init__.py").is_file() for app in apps)):
            raise ValueError("source root does not contain an allowed application package")
        resolved.append(root)
    server = data.get("server_url", "http://localhost:8000")
    parsed = urlparse(server) if isinstance(server, str) else None
    if server != "/" and (not parsed or parsed.scheme not in ("http", "https") or not parsed.netloc or parsed.username or parsed.password or parsed.path not in ("", "/") or parsed.query or parsed.fragment):
        raise ValueError("server_url must be an HTTP(S) origin without credentials or path")
    if not isinstance(data.get("operations", {}), dict) or not isinstance(data.get("tags", []), list):
        raise ValueError("invalid documentation metadata")
    if any(not isinstance(tag, dict) or not isinstance(tag.get("name"), str) for tag in data.get("tags", [])):
        raise ValueError("invalid tag metadata")
    return data, resolved, apps, server if server == "/" else server.rstrip("/")


def annotation(node):
    if node is None:
        return None
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        try:
            return annotation(ast.parse(node.value, mode="eval").body)
        except SyntaxError:
            return None
    if isinstance(node, ast.Name):
        return {"str": {"type": "string"}, "int": {"type": "integer"}, "float": {"type": "number"}, "bool": {"type": "boolean"}, "dict": {"type": "object"}, "list": {"type": "array", "items": {}}, "None": {"nullable": True}, "Any": {}}.get(node.id)
    if isinstance(node, ast.Constant) and node.value is None:
        return {"nullable": True}
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
        return union([node.left, node.right])
    if isinstance(node, ast.Subscript):
        base = node.value.id if isinstance(node.value, ast.Name) else node.value.attr if isinstance(node.value, ast.Attribute) else ""
        elements = node.slice.elts if isinstance(node.slice, ast.Tuple) else [node.slice]
        if base in ("Optional", "Union"):
            return union(elements + ([ast.Constant(None)] if base == "Optional" else []))
        if base in ("list", "List", "set", "Set", "tuple", "Tuple"):
            return {"type": "array", "items": annotation(elements[0]) or {}}
        if base in ("dict", "Dict", "Mapping"):
            return {"type": "object", "additionalProperties": annotation(elements[-1]) or {}}
        if base == "Literal":
            values = [literal(e) for e in elements]
            if all(isinstance(v, (str, int, float, bool)) for v in values):
                return {"enum": values}
    return None


def union(nodes):
    schemas = [annotation(n) for n in nodes]
    if any(s is None for s in schemas):
        return None
    nullable = any(s == {"nullable": True} for s in schemas)
    schemas = [s for s in schemas if s != {"nullable": True}]
    result = schemas[0] if len(schemas) == 1 else {"oneOf": schemas} if schemas else {}
    if nullable and len(schemas) == 1:
        result = {**result, "nullable": True}
    elif nullable and schemas:
        result = {"anyOf": [{**schemas[0], "nullable": True}, *schemas[1:]]}
    return result


def arguments(fn, uncertainty):
    args = fn.args.posonlyargs + fn.args.args + fn.args.kwonlyargs
    defaults = [None] * (len(fn.args.posonlyargs + fn.args.args) - len(fn.args.defaults)) + fn.args.defaults + fn.args.kw_defaults
    properties, required = {}, []
    if fn.args.posonlyargs:
        uncertainty.append("positional-only arguments may not be callable by Frappe RPC")
    for arg, default in zip(args, defaults):
        if arg.arg in ("self", "cls"):
            continue
        schema = annotation(arg.annotation) or {}
        if default is None:
            required.append(arg.arg)
        else:
            value = literal(default)
            if isinstance(default, (ast.Constant, ast.List, ast.Tuple, ast.Dict, ast.Set)) and isinstance(value, (str, int, float, bool, list, dict, type(None))):
                if not any(token in arg.arg.lower() for token in ("password", "secret", "token", "key")):
                    schema["default"] = value
            else:
                uncertainty.append("dynamic argument default")
        properties[arg.arg] = schema
    if fn.args.kwarg:
        uncertainty.append("**kwargs request fields are unknown")
    if fn.args.vararg:
        uncertainty.append("*args are not represented")
    for node in _function_nodes(fn):
        field = None
        if isinstance(node, ast.Subscript):
            field = node.value
            key = literal(node.slice)
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "get" and node.args:
            field = node.func.value
            key = literal(node.args[0])
        else:
            continue
        if isinstance(field, ast.Attribute) and field.attr == "form_dict" and isinstance(field.value, ast.Name) and field.value.id == "frappe":
            if isinstance(key, str) and key not in properties:
                properties[key] = {}
                uncertainty.append("form_dict field requirements and types are unknown")
    return properties, required


def _function_nodes(fn):
    """Walk this function only; nested scopes describe different APIs."""
    pending = list(reversed(fn.body))
    while pending:
        node = pending.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            continue
        yield node
        pending.extend(reversed(list(ast.iter_child_nodes(node))))


def _field_path(node):
    if isinstance(node, ast.Name):
        return [node.id]
    if (isinstance(node, ast.Attribute) and node.attr == "form_dict"
            and isinstance(node.value, ast.Name) and node.value.id == "frappe"):
        return []
    if isinstance(node, ast.Subscript):
        parent, key = node.value, literal(node.slice)
    elif (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
          and node.func.attr == "get" and node.args):
        parent, key = node.func.value, literal(node.args[0])
    else:
        return None
    path = _field_path(parent)
    return path + [key] if path is not None and (isinstance(key, str) or type(key) is int) else None


def _nested_arguments(fn, properties, uncertainty):
    # Reassigned arguments cannot safely be treated as the original input.
    reassigned = {node.id for node in _function_nodes(fn)
                  if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del))}
    for node in _function_nodes(fn):
        if not isinstance(node, (ast.Subscript, ast.Call)):
            continue
        if isinstance(node, ast.Subscript) and not isinstance(node.ctx, ast.Load):
            continue
        path = _field_path(node)
        if not path or path[0] not in properties or path[0] in reassigned:
            continue
        schema = properties[path[0]]
        for key in path[1:]:
            if type(key) is int:
                if schema.get("type") == "array":
                    schema = schema.setdefault("items", {})
                    continue
                uncertainty.append("numeric request access has an unknown container type; clarify using request_schema")
                break
            if schema.get("type") not in (None, "object") or any(k in schema for k in ("oneOf", "anyOf", "enum")):
                uncertainty.append("conflicting nested request shape; clarify exact keys using request_schema")
                break
            schema.setdefault("type", "object")
            schema = schema.setdefault("properties", {}).setdefault(key, {})
    uncertainty.append("nested request discovery covers literal direct accesses only; clarify unresolved keys using request_schema")
    uncertainty.append("nested field types and required/optional status are not inferred from accesses")
    for node in _function_nodes(fn):
        if isinstance(node, ast.Subscript) and _field_path(node.value) is not None and _field_path(node) is None:
            uncertainty.append("dynamic request key or array index cannot be resolved; clarify using request_schema")
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr == "get" and node.args
                and _field_path(node.func.value) is not None and _field_path(node) is None):
            uncertainty.append("dynamic request key or array index cannot be resolved; clarify using request_schema")
        if isinstance(node, ast.Call) and not _field_path(node):
            if any(isinstance(arg, ast.Name) and arg.id in properties for arg in node.args):
                uncertainty.append("request passed to a helper; helper fields cannot be resolved using direct accesses")
    if reassigned & properties.keys():
        uncertainty.append("reassigned request inputs are not inspected for nested keys")


def _value_schema(node):
    """Keep source-proven response keys, with placeholders instead of source values."""
    if isinstance(node, ast.Dict):
        properties = {}
        for key, value in zip(node.keys, node.values):
            name = literal(key)
            if key is None or not isinstance(name, str):
                return None
            properties[name] = _value_schema(value) or {}
        return {"type": "object", "properties": properties}
    if isinstance(node, (ast.List, ast.Tuple)):
        items = []
        for value in node.elts:
            schema = _value_schema(value) or {}
            if schema not in items:
                items.append(schema)
        return {"type": "array", "items": items[0] if len(items) == 1 else {"oneOf": items} if items else {}}
    if isinstance(node, ast.Constant):
        if node.value is None:
            return {"nullable": True}
        return annotation(ast.Name(id=type(node.value).__name__))
    return None


def _response_schema(fn):
    schemas = []
    for node in _function_nodes(fn):
        if isinstance(node, ast.Return):
            schema = _value_schema(node.value)
            # An unresolved return must not be presented as a known response.
            if schema is None:
                return None
            if schema not in schemas:
                schemas.append(schema)
    return schemas[0] if len(schemas) == 1 else {"oneOf": schemas} if schemas else None


def _schema_example(schema):
    if "example" in schema:
        return schema["example"]
    if schema.get("properties") is not None:
        return {key: _schema_example(value) for key, value in schema["properties"].items()}
    if schema.get("type") == "array":
        return [_schema_example(schema.get("items", {}))]
    for key in ("oneOf", "anyOf"):
        if schema.get(key):
            return _schema_example(schema[key][0])
    if schema.get("enum"):
        return schema["enum"][0]
    if schema.get("nullable") and not schema.get("type"):
        return None
    return {"string": "", "integer": 0, "number": 0, "boolean": False, "object": {}}.get(schema.get("type"), "")


def _error_responses(guest, method, overrides):
    """Frappe v15/v16 API V1 JSON errors, without optional traceback/log data."""
    errors = {
        "401": ("AuthenticationError", "Invalid supplied authentication credentials."),
        "500": ("Exception", "Unhandled server exception."),
    }
    if guest is not True:
        errors["403"] = ("PermissionError", "Guest access to an authenticated whitelisted method is denied.")
    if method in ("POST", "PUT", "DELETE", "PATCH"):
        errors["400"] = ("CSRFTokenError", "Session request fails CSRF validation when CSRF protection applies.")
    responses = {}
    for status, (exception, description) in errors.items():
        responses[status] = {
            "description": "Frappe framework: " + description + " Minimal API V1 JSON example; optional logs and traceback depend on site settings. Custom handlers may differ.",
            "content": {"application/json": {
                "schema": {"type": "object", "properties": {
                    "exc_type": {"type": "string"},
                    "exception": {"type": "string"},
                    "exc": {"type": "string", "description": "JSON-encoded traceback list, when enabled."},
                    "_server_messages": {"type": "string", "description": "JSON-encoded list of JSON-encoded message objects, when present."},
                }},
                "example": {"exc_type": exception},
            }},
        }
    if not isinstance(overrides, dict):
        raise ValueError("error_responses must be an object keyed by HTTP error status")
    for status, response in overrides.items():
        if (not isinstance(status, str) or not re.fullmatch(r"[45][0-9]{2}", status)
                or not isinstance(response, dict) or not isinstance(response.get("description"), str)):
            raise ValueError("error_responses requires HTTP error codes and response descriptions")
        content = response.get("content", {})
        if not isinstance(content, dict):
            raise ValueError("error response content must be an object")
        media = content.get("application/json", {})
        if not isinstance(media, dict) or not ("example" in media or media.get("examples")):
            raise ValueError("confirmed error responses require JSON examples")
        responses[status] = response
    return responses


def generate(docs, project, config=None, *, nested_objects=False):
    data, roots, apps, server = configuration(docs, project, config)
    endpoints, diagnostics = scan(roots, apps, DEFAULT_METHODS)
    introduction = data.get("introduction", "")
    intro = docs / "intro.md" if docs else None
    if intro and intro.is_file():
        introduction = intro.read_text(encoding="utf-8")
    spec = {"openapi": "3.0.3", "info": {"title": data.get("title", "Frappe RPC API"), "version": data.get("version", "1.0.0"), "description": introduction}, "servers": [{"url": server}], "paths": {}, "components": {"securitySchemes": {"FrappeToken": {"type": "apiKey", "in": "header", "name": "Authorization", "description": "Use token API_KEY:API_SECRET."}, "FrappeSession": {"type": "apiKey", "in": "cookie", "name": "sid", "description": "Browser session cookie; sign in on the Frappe origin. CSRF protection still applies."}}}, "security": [{"FrappeToken": []}, {"FrappeSession": []}], "tags": data["tags"] if "tags" in data else [], "x-discovery-diagnostics": diagnostics}
    for ep in endpoints:
        if ep.methods is None:
            diagnostics.append({"code": "omitted_unresolved_methods", "operation": ep.name})
            continue
        uncertainty = list(ep.uncertainty)
        props, required = arguments(ep.function, uncertainty)
        if nested_objects:
            _nested_arguments(ep.function, props, uncertainty)
        response = annotation(ep.function.returns)
        inferred_response = _response_schema(ep.function)
        if inferred_response is not None and (response is None or response.get("type") in ("object", "array")):
            response = inferred_response
        if response is None:
            uncertainty.append("response schema unknown or custom response possible")
        override = data.get("operations", {}).get(ep.name, {})
        if not isinstance(override, dict) or set(override) - {"description", "examples", "request_schema", "response_schema", "tags", "error_responses"}:
            raise ValueError("invalid operation metadata")
        if "description" in override and not isinstance(override["description"], str):
            raise ValueError("operation description must be text")
        if any(key in override and not isinstance(override[key], dict) for key in ("request_schema", "response_schema")):
            raise ValueError("operation schemas must be objects")
        if "tags" in override and (not isinstance(override["tags"], list) or not all(isinstance(v, str) for v in override["tags"])):
            raise ValueError("operation tags must be a list of names")
        if "examples" in override and (not isinstance(override["examples"], dict) or set(override["examples"]) - {"request", "response"}):
            raise ValueError("operation examples must contain request or response")
        if "response_schema" in override:
            response = override["response_schema"]
        body_schema = override.get("request_schema", {"type": "object", "properties": props, **({"required": required} if required else {}), **({"additionalProperties": True} if ep.function.args.kwarg else {})})
        path = "/api/method/" + ep.name
        spec["paths"][path] = {}
        tags = override.get("tags", _default_tags(ep))
        for method in ep.methods:
            operation = {"operationId": ep.name.replace(".", "_") + "_" + method.lower(), "tags": tags, "summary": ast.get_docstring(ep.function).splitlines()[0] if ast.get_docstring(ep.function) else ep.function.name, "description": override.get("description", ast.get_docstring(ep.function) or ""), "responses": {"200": {"description": "Frappe RPC response; custom responses may differ.", "content": {"application/json": {"schema": {"type": "object", "properties": {"message": response or {}}}}}}}, "x-discovery-uncertainty": sorted(set(uncertainty))}
            operation["responses"].update(_error_responses(ep.guest, method, override.get("error_responses", {})))
            operation["x-discovery-uncertainty"].append("framework error examples only; custom endpoint errors require confirmed error_responses metadata")
            if nested_objects:
                operation["description"] += "\n\nNested request fields come from literal direct accesses only. For dynamic keys, aliases, or helper-built payloads, clarify the exact keys and supply request_schema metadata. Generated examples use placeholder values."
            if ep.guest is True:
                operation["security"] = []
                operation["description"] += "\n\nGuest callable; business permissions may still restrict access."
            elif ep.guest is None:
                operation["x-discovery-uncertainty"].append("guest access unknown; authentication assumed")
            if method in ("GET", "DELETE"):
                operation["parameters"] = [{"name": name, "in": "query", "required": name in required, "schema": schema} for name, schema in props.items()]
            else:
                operation["requestBody"] = {"description": "JSON body is a documentation convention; Frappe may accept other supported transports.", "required": bool(required), "content": {"application/json": {"schema": body_schema}}}
                operation["requestBody"]["content"]["application/json"]["example"] = _schema_example(body_schema)
            if response is not None:
                operation["responses"]["200"]["content"]["application/json"]["example"] = {"message": _schema_example(response)}
            if "examples" in override:
                if "request" in override["examples"] and "requestBody" in operation:
                    operation["requestBody"]["content"]["application/json"]["example"] = override["examples"]["request"]
                if "response" in override["examples"]:
                    operation["responses"]["200"]["content"]["application/json"]["example"] = override["examples"]["response"]
            spec["paths"][path][method.lower()] = operation
    if any("Authentication" in operation["tags"] for methods in spec["paths"].values() for operation in methods.values()):
        auth_tag = next((tag for tag in spec["tags"] if tag["name"] == "Authentication"), {"name": "Authentication"})
        spec["tags"] = [auth_tag, *(tag for tag in spec["tags"] if tag["name"] != "Authentication")]
    return spec
