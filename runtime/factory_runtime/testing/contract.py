"""The module contract, checked (docs/designs/modules.md §3, decisions-module.md §4). Standard library only.

A runtime module is a package under `factory_runtime/` with a `core/` folder. Its layers:

    core/, ports.py, events.py   the rules and what they need: the standard library, pydantic and the module's own core
    bindings/<framework>/        a port served by one framework: may import the core and the ports, and its framework
    testing/                     fakes and conformance cases: may import anything of the module

and across modules: a module never imports another, except `factory_runtime.temporal` and the process module's step-type
API (a module adds its own step types, modules.md §3). The older packages (`process`, `temporal`, `testing`) predate the
contract: they are not modules, and they are listed in EXEMPT so the exemption is visible.

`check(root)` returns one sentence per violation; an empty list is a pass. The check reads source with `ast` and never
imports the code, so a violation cannot hide behind an optional dependency.
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

PACKAGE = "factory_runtime"
EXEMPT = ("process", "temporal", "testing")  # not modules: they predate the contract (F-43 step 3 brings them in)
SHARED = ("temporal",)  # any module's binding may import these
STEP_API = "process"  # a binding may import the process module's public step-type API
PURE_ALLOWED = {"pydantic"}  # beside the standard library
ENV_READS = {"environ", "getenv", "getenvb"}


def _imports(path: Path) -> list[tuple[int, str]]:
    """(line, dotted module) of every import in a file; a relative import is resolved against the file's own package."""
    tree = ast.parse(path.read_text(), filename=str(path))
    package = path.parent
    out: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            out += [(node.lineno, alias.name) for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            if node.level:  # relative: leave it as "." + name; it stays inside the module by construction
                out.append((node.lineno, "." * node.level + (node.module or "")))
            elif node.module:
                out.append((node.lineno, node.module))
    return out


def _env_reads(path: Path) -> list[int]:
    tree = ast.parse(path.read_text(), filename=str(path))
    lines = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and node.attr in ENV_READS and isinstance(node.value, ast.Name) \
                and node.value.id == "os":
            lines.append(node.lineno)
        elif isinstance(node, ast.ImportFrom) and node.module == "os" and any(a.name in ENV_READS for a in node.names):
            lines.append(node.lineno)
    return lines


def modules(root: Path) -> list[Path]:
    """The module packages under `root` (the `factory_runtime` folder): those with a `core/` folder."""
    return sorted(p for p in root.iterdir() if p.is_dir() and (p / "core").is_dir() and p.name not in EXEMPT)


def _top(name: str) -> str:
    return name.split(".")[0]


def _pure_files(module: Path) -> list[Path]:
    files = sorted((module / "core").rglob("*.py"))
    files += [p for p in (module / "ports.py", module / "events.py") if p.is_file()]
    return files


def _check_pure(module: Path, root: Path) -> list[str]:
    """core, ports and events: the standard library, pydantic, and the module's own pure layers; no config reads."""
    found = []
    own = f"{PACKAGE}.{module.name}"
    for path in _pure_files(module):
        where = path.relative_to(root.parent)
        for line, name in _imports(path):
            if name.startswith("."):
                if "bindings" in name or "testing" in name:
                    found.append(f"{where}:{line}: a pure layer imports `{name}`: bindings and testing sit above it")
                continue
            top = _top(name)
            if top in sys.stdlib_module_names or top in PURE_ALLOWED:
                continue
            if name == own or name.startswith(own + ".core") or name.startswith(own + ".ports") \
                    or name.startswith(own + ".events"):
                continue
            found.append(f"{where}:{line}: `{name}` in a pure layer (only the standard library, pydantic and the "
                         f"module's own core, ports and events)")
        found += [f"{where}:{line}: reads the environment: a module takes its settings as arguments, never from a "
                  f"product's config" for line in _env_reads(path)]
    return found


def _check_across(module: Path, root: Path, names: set[str]) -> list[str]:
    """No module imports another, except the shared framework package and (in bindings) the process module's step API."""
    found = []
    for path in sorted(module.rglob("*.py")):
        where = path.relative_to(root.parent)
        in_bindings = "bindings" in path.relative_to(module).parts
        for line, name in _imports(path):
            if not name.startswith(PACKAGE + "."):
                continue
            other = name.split(".")[1]
            if other == module.name or other in SHARED:
                continue
            if other == STEP_API and in_bindings:
                continue
            if other in names or other in EXEMPT:
                found.append(f"{where}:{line}: imports `{name}`: a module never imports another "
                             f"(it emits an event; only `{', '.join(SHARED)}` and, in bindings, `{STEP_API}` are allowed)")
    return found


def check(root: Path) -> list[str]:
    """Every contract violation under `root`, the `factory_runtime` folder (or a copy shaped like it)."""
    found: list[str] = []
    mods = modules(root)
    names = {m.name for m in mods}
    for module in mods:
        found += _check_pure(module, root)
        found += _check_across(module, root, names)
    return found
