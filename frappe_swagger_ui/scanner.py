"""Conservative, request-local AST discovery of Frappe RPC methods."""
import ast
from dataclasses import dataclass
from pathlib import Path

SKIP = {"tests", "test", "__pycache__", ".venv", "venv", "env", "build", "dist", "node_modules", ".git", "patches"}


class ScanFailure(Exception):
    def __init__(self, diagnostics):
        self.diagnostics = diagnostics

@dataclass
class Endpoint:
    name: str
    app: str
    module: str
    function: ast.FunctionDef | ast.AsyncFunctionDef
    methods: list[str] | None
    guest: bool | None
    uncertainty: list[str]


def literal(node):
    try:
        return ast.literal_eval(node)
    except (ValueError, TypeError, SyntaxError, MemoryError, RecursionError):
        return None


def _decorator(node, modules, aliases):
    target = node.func if isinstance(node, ast.Call) else node
    if isinstance(target, ast.Name) and target.id in aliases:
        return node
    if isinstance(target, ast.Attribute) and target.attr == "whitelist" and isinstance(target.value, ast.Name) and target.value.id in modules:
        return node
    return None


def _imports(tree, before_line):
    modules, aliases = set(), set()
    for node in tree.body:
        if node.lineno >= before_line:
            break
        if isinstance(node, ast.Import):
            modules.update(alias.asname or "frappe" for alias in node.names if alias.name == "frappe")
        elif isinstance(node, ast.ImportFrom) and node.module == "frappe":
            aliases.update(alias.asname or "whitelist" for alias in node.names if alias.name == "whitelist")
        elif isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for target in targets:
                if isinstance(target, ast.Name):
                    modules.discard(target.id)
                    aliases.discard(target.id)
    return modules, aliases


def _metadata(decorator, default_methods):
    methods, guest, uncertainty = list(default_methods), False, []
    args = decorator.args
    options = {"allow_guest": args[0]} if args else {}
    if len(args) > 2:
        options["methods"] = args[2]
    if len(args) > 3 or any(k.arg is None for k in decorator.keywords):
        uncertainty.append("unresolved decorator arguments")
        methods, guest = None, None
    options.update({k.arg: k.value for k in decorator.keywords if k.arg})
    if "allow_guest" in options:
        value = literal(options["allow_guest"])
        if type(value) is bool:
            guest = value
        else:
            guest = None
            uncertainty.append("unresolved guest access")
    if "methods" in options:
        value = literal(options["methods"])
        if isinstance(options["methods"], ast.Constant) and options["methods"].value is None or value in ("", [], ()):
            methods = list(default_methods)
        elif isinstance(value, str):
            methods = [value.upper()]
        elif isinstance(value, (tuple, list)) and all(isinstance(v, str) for v in value):
            methods = [v.upper() for v in value]
        else:
            methods = None
        if methods is None or any(v not in {"GET", "POST", "PUT", "DELETE", "PATCH"} for v in methods):
            methods = None
            uncertainty.append("unresolved or unsupported HTTP methods")
    return methods, guest, uncertainty


def scan(roots, apps, default_methods):
    endpoints, diagnostics = [], []
    for root in roots:
        root = Path(root).resolve()
        if not root.is_dir():
            raise ValueError("configured source root is unavailable")
        for app in sorted(apps):
            package = root / app
            if not (package / "__init__.py").is_file():
                continue
            package_root = package.resolve()
            for path in sorted(package.rglob("*.py")):
                if any(part in SKIP or part.startswith("test_") for part in path.relative_to(package).parts):
                    continue
                if not path.resolve().is_relative_to(package_root):
                    continue
                module = ".".join((app, *path.relative_to(package).with_suffix("").parts))
                if module.endswith(".__init__"):
                    module = module[:-9]
                try:
                    tree = ast.parse(path.read_text(encoding="utf-8-sig"), filename="source")
                except (OSError, UnicodeError, SyntaxError, ValueError):
                    diagnostics.append({"code": "source_parse_failed", "module": module})
                    continue
                for node in tree.body:
                    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        modules, aliases = _imports(tree, node.lineno)
                        decorated = [d for d in node.decorator_list if _decorator(d, modules, aliases)]
                        if decorated:
                            if not isinstance(decorated[-1], ast.Call):
                                diagnostics.append({"code": "unsupported_decorator_form", "module": module, "symbol": node.name})
                            else:
                                methods, guest, uncertain = _metadata(decorated[-1], default_methods)
                                endpoints.append(Endpoint(f"{module}.{node.name}", app, module, node, methods, guest, uncertain))
                        for child in ast.walk(node):
                            if child is not node and isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) and any(_decorator(d, modules, aliases) for d in child.decorator_list):
                                diagnostics.append({"code": "unsupported_nested_function", "module": module, "symbol": child.name})
                    elif isinstance(node, ast.ClassDef):
                        modules, aliases = _imports(tree, node.lineno)
                        for child in node.body:
                            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) and any(_decorator(d, modules, aliases) for d in child.decorator_list):
                                diagnostics.append({"code": "unsupported_class_method", "module": module, "symbol": child.name})
                if module == f"{app}.hooks":
                    for node in tree.body:
                        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "override_whitelisted_methods" for t in node.targets):
                            mapping = literal(node.value)
                            if isinstance(mapping, dict):
                                for source, target in mapping.items():
                                    targets = [target] if isinstance(target, str) else target
                                    if isinstance(source, str) and isinstance(targets, (list, tuple)) and all(isinstance(v, str) for v in targets):
                                        for resolved in targets:
                                            diagnostics.append({"code": "static_hook_override", "source": source, "target": resolved})
                                    else:
                                        diagnostics.append({"code": "unresolved_hook_override", "module": module})
                            else:
                                diagnostics.append({"code": "unresolved_hook_override", "module": module})
    failures = [item for item in diagnostics if item["code"] == "source_parse_failed"]
    if failures:
        raise ScanFailure(failures)
    return sorted(endpoints, key=lambda e: e.name), diagnostics
