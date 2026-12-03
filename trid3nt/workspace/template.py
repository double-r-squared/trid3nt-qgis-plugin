"""Load a case's pinned workflow declarations in isolation from the tool registry."""

from __future__ import annotations

import builtins
import hashlib
import sys
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from uuid import uuid4

from trid3nt_contracts.tool_registry import AtomicToolMetadata

from trid3nt.errors import DeclarationError
from trid3nt.inputs.input import find
from trid3nt.runtime.workflow import Workflow, unregistered


@dataclass(frozen=True)
class TemplateFix:
    call: str
    args: tuple[str, ...]
    diff: str | None = None


@dataclass(frozen=True)
class TemplateDrift:
    template: str
    pinned_sha256: str
    current_sha256: str
    fix: TemplateFix
    code: str = "TEMPLATE_DRIFT"


@dataclass(frozen=True)
class Template:
    key: str
    path: str
    sha256: str
    upstream: str
    upstream_sha256: str
    copy: str | None = None

    def warning(self, source: bytes | None) -> TemplateDrift | None:
        if source is None:
            return None
        current = digest(source)
        if current == self.upstream_sha256:
            return None
        call = "export_template" if self.copy is not None else "repin_template"
        return TemplateDrift(self.upstream, self.upstream_sha256, current, TemplateFix(call, (self.upstream,), self.copy))


def digest(source: bytes) -> str:
    return hashlib.sha256(source).hexdigest()


def load(source: bytes, path: Path, *, name: str | None = None,
         upstream: tuple[str, ModuleType] | None = None) -> Workflow:
    """Build one workflow from bare-model assignments or a pinned Python declaration."""
    module_name = f"_trid3nt_case_template_{uuid4().hex}"
    module = ModuleType(module_name)
    module.__file__ = str(path)
    reader = _import_from(upstream) if upstream is not None else _legacy_import
    module.__dict__.update(c=_ScriptCase(), find=find,
                           __builtins__={**vars(builtins), "__import__": reader})
    sys.modules[module_name] = module
    try:
        with unregistered(module) as workflows:
            exec(compile(source, str(path), "exec"), vars(module))  # noqa: S102 - explicitly selected Python template
        if not workflows and isinstance(model := getattr(module, "m", None), _Assignments):
            from trid3nt.templates import _MODULES

            if name is None:
                raise ValueError("script identity required")
            module.__name__ = _MODULES.get(name, module.__name__)
            metadata = AtomicToolMetadata(name=name, engine=model.bare.engine, ttl_class="live-no-cache",
                                          source_class="workflow_dispatch", tier="template")
            workflow = model.bare.interface.build(metadata, module, model.values)
            for key, value in vars(module).items():
                if key not in ("c", "m"):
                    vars(workflow.template).setdefault(key, value)
            return workflow
        if len(workflows) != 1 or workflows[0].template is not module:
            raise ValueError("one workflow declaration required")
        return workflows[0]
    except Exception as error:  # noqa: BLE001 - a case module that cannot load refuses without exposing source text
        if getattr(error, "error_code", None) == "COVERAGE_MIGRATION_REQUIRED":
            raise
        raise DeclarationError("The template must state one model or declare one workflow.", error_code="TEMPLATE_INVALID") from None
    finally:
        del sys.modules[module_name]


class _Assignments:
    def __init__(self, bare: Workflow, values: dict):
        object.__setattr__(self, "bare", bare)
        object.__setattr__(self, "values", values)

    def __setitem__(self, name: str, value):
        self.values[name] = value

    __setattr__ = __setitem__

    def __getitem__(self, name: str):
        return self.values[name]

    def __getattr__(self, name: str):
        from .model import _Body

        if name in self.values:
            return self.values[name]
        if name in self.bare.bodies():
            return _Body(self, name)
        raise AttributeError(name)


class _ScriptCase:
    def model(self, name: str, **values):
        return self.__getattr__(name)(**values)

    def __getattr__(self, name: str):
        from trid3nt.templates import get

        entry = get(name)
        bare = entry.fn.workflow if entry is not None else None
        if not getattr(bare, "bare", False) or getattr(bare, "interface", None) is None:
            raise AttributeError(name)
        return lambda **values: _Assignments(bare, values)


def _legacy_import(module, globals=None, locals=None, fromlist=(), level=0):  # noqa: A002 - __import__ signature
    from trid3nt.templates import script_module

    if level == 0 and fromlist:
        if (held := script_module(module)) is not None:
            return held
        members = {name: held for name in fromlist if (held := script_module(f"{module}.{name}")) is not None}
        if members:
            return _package_import(module, globals, locals, fromlist, level, members)
    return builtins.__import__(module, globals, locals, fromlist, level)


def _import_from(upstream: tuple[str, ModuleType]):
    name, pinned = upstream
    parent, _, leaf = name.rpartition(".")

    def read(module, globals=None, locals=None, fromlist=(), level=0):  # noqa: A002 - __import__ signature
        if level == 0 and module == name:
            if fromlist:
                return pinned
            raise ImportError("Use a from import for the pinned template.")
        if level == 0 and module == parent and leaf in fromlist:
            return _package_import(module, globals, locals, fromlist, level, {leaf: pinned})
        return _legacy_import(module, globals, locals, fromlist, level)

    return read


def _package_import(module, module_globals, module_locals, fromlist, level, members):
    siblings = tuple(item for item in fromlist if item not in members)
    real = builtins.__import__(module, module_globals, module_locals, siblings or ("__name__",), level)
    package = ModuleType(module)
    vars(package).update(vars(real), **members)
    return package
