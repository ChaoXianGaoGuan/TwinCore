"""扫描源码而不导入被测模块。类型引用也要遵守分层，但不构成运行时环。"""

import ast
import sys
from graphlib import TopologicalSorter
from importlib.util import resolve_name
from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]
ALLOWED = {
    "domain": set(),
    "events": {"domain"},
    "queries": set(),
    "persistence": {"domain", "events"},
    "runtime": {"domain", "events"},
    "application": {"domain", "events", "queries", "persistence"},
    "api": {"domain", "application"},
    "connectors": set(),
    "config": set(),
    "bootstrap": {"application", "domain", "events", "persistence", "runtime"},
    "server": {"api", "application", "bootstrap", "config", "domain", "persistence", "runtime"},
    "twin_app": set(),
}
EXTERNAL = {
    "fastapi": {"api", "server"},
    "pydantic": {"api", "domain"},
    "uvicorn": {"server"},
    "httpx": {"connectors"},
    "sqlite3": {"persistence", "queries", "server"},
    "socket": set(),
    "urllib": {"connectors"},
    "http": {"connectors"},
}


def imports(tree, package):
    typing_names = {"typing"}
    guards = {"TYPE_CHECKING"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            typing_names.update(a.asname for a in node.names if a.name == "typing" and a.asname)
        elif isinstance(node, ast.ImportFrom) and node.module == "typing":
            guards.update(a.asname for a in node.names if a.name == "TYPE_CHECKING" and a.asname)

    def walk(node, types_only=False):
        if isinstance(node, ast.If):
            test = node.test
            if ((isinstance(test, ast.Name) and test.id in guards)
                    or (isinstance(test, ast.Attribute) and test.attr == "TYPE_CHECKING"
                        and isinstance(test.value, ast.Name) and test.value.id in typing_names)):
                for child in node.body:
                    yield from walk(child, True)
                for child in node.orelse:
                    yield from walk(child, types_only)
                return
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield node.lineno, alias.name, types_only
        elif isinstance(node, ast.ImportFrom):
            base = resolve_name("." * node.level + (node.module or ""), package)
            for alias in node.names:
                yield node.lineno, f"{base}.{alias.name}", types_only
        for child in ast.iter_child_nodes(node):
            yield from walk(child, types_only)

    yield from walk(tree)


def layer(name):
    return name.removeprefix("twin_app.").split(".")[0]


def sources():
    for root in ("twin_app", "connectors"):
        for path in (ROOT / root).rglob("*.py"):
            parts = path.relative_to(ROOT).with_suffix("").parts
            name = ".".join(parts[:-1] if parts[-1] == "__init__" else parts)
            yield name, path, ".".join(parts[:-1])


def edges():
    files = list(sources())
    modules = {name for name, _, _ in files}
    for name, path, package in files:
        for line, target, types_only in imports(ast.parse(path.read_text("utf-8-sig")), package):
            # from 包 import 子模块 与 from 模块 import 类 都解析到实际的源码文件。
            module = target
            while module not in modules and "." in module:
                module = module.rsplit(".", 1)[0]
            yield name, module, types_only, f"{path.relative_to(ROOT)}:{line} -> {target}"


def test_allowed_dependencies():
    errors = []
    for source, target, _, location in edges():
        owner, dependency = layer(source), layer(target)
        if owner not in ALLOWED:
            errors.append(f"未声明模块边界 {owner}: {location}")
            continue
        if dependency in EXTERNAL:
            allowed = owner in EXTERNAL[dependency]
        elif dependency in sys.stdlib_module_names:
            allowed = True
        else:
            allowed = owner == dependency or dependency in ALLOWED[owner]
        if owner == "persistence" and dependency == "events":
            allowed = target == "twin_app.events.contracts"
        if source == "twin_app.events.contracts" and target == "twin_app.events.bus":
            allowed = False
        if not allowed:
            errors.append(location)
    assert not errors, "\n".join(errors)


def test_candidate_builders_only_depend_on_domain():
    """业务计算只读入参，服务协调层独占锁、提交和分发。"""
    builders = {"schema", "nodes", "relations", "rules", "ingestion", "changes"}
    errors = []
    for source, target, _, location in edges():
        if source.removeprefix("twin_app.application.") not in builders:
            continue
        if layer(target) not in {"domain", "collections", "hashlib", "typing"}:
            errors.append(location)
    assert not errors, "\n".join(errors)


def test_no_runtime_cycles():
    modules, layers = TopologicalSorter(), TopologicalSorter()
    for source, target, types_only, _ in edges():
        if types_only or layer(target) not in ALLOWED:
            continue
        modules.add(source, target)
        if layer(source) != layer(target):
            layers.add(layer(source), layer(target))
    # prepare 遇环会抛出 CycleError，并显示形成环的路径。
    modules.prepare()
    layers.prepare()


def test_import_scanner():
    code = """import typing as t
from typing import TYPE_CHECKING as check
if t.TYPE_CHECKING:
    from .state import State
else:
    from .. import runtime as rt
if check:
    import twin_app.events.bus as bus
def local():
    from twin_app import persistence
"""
    assert list(imports(ast.parse(code), "twin_app.domain"))[2:] == [
        (4, "twin_app.domain.state.State", True),
        (6, "twin_app.runtime", False),
        (8, "twin_app.events.bus", True),
        (10, "twin_app.persistence", False),
    ]
