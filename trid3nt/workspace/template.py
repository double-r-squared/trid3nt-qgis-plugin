"""Load a case's pinned workflow declarations in isolation from the tool registry."""

from __future__ import annotations

import hashlib
import sys
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from uuid import uuid4

from trid3nt_contracts.tool_registry import AtomicToolMetadata

from trid3nt.errors import DeclarationError
from trid3nt.inputs.input import find
from trid3nt.runtime.bare import Declared
from trid3nt.runtime.workflow import Workflow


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


def load(source: bytes, path: Path, *, name: str | None = None) -> Workflow:
    """Build one workflow from the bare-model statements of a case script."""
    module_name = f"_trid3nt_case_template_{uuid4().hex}"
    module = ModuleType(module_name)
    module.__file__ = str(path)
    module.__dict__.update(c=_ScriptCase(), find=find)
    sys.modules[module_name] = module
    try:
        exec(compile(source, str(path), "exec"), vars(module))  # noqa: S102 - explicitly selected Python template
        model = getattr(module, "m", None)
        if not isinstance(model, _Assignments) or name is None:
            raise ValueError("one model statement and its identity required")
        if not model.values:
            return model.row.build()
        from trid3nt.entry_rows import FILE_TEMPLATES

        module.__name__ = f"trid3nt.templates.{model.bare.engine}.{name}" if name in FILE_TEMPLATES else module.__name__
        metadata = AtomicToolMetadata(name=name, engine=model.bare.engine, ttl_class="live-no-cache",
                                      source_class="workflow_dispatch", tier="template")
        workflow = model.bare.interface.build(metadata, module, model.values)
        for key, value in vars(module).items():
            if key not in ("c", "m"):
                vars(workflow.template).setdefault(key, value)
        return workflow
    except Exception:  # noqa: BLE001 - a case module that cannot load refuses without exposing source text
        raise DeclarationError("The template must state one model.", error_code="TEMPLATE_INVALID") from None
    finally:
        del sys.modules[module_name]


class _Assignments:
    def __init__(self, bare: Workflow, row: Declared, values: dict):
        object.__setattr__(self, "bare", bare)
        object.__setattr__(self, "row", row)
        object.__setattr__(self, "values", values)

    def __setitem__(self, name: str, value):
        from trid3nt.mesh.recipe import MeshChain

        if name == "mesh" and isinstance(value, MeshChain):
            value = value.recipe
        self.values[name] = value

    __setattr__ = __setitem__

    def __getitem__(self, name: str):
        return self.values[name]

    @property
    def inputs(self):
        return _Declarations(self.bare)

    def __getattr__(self, name: str):
        from .model import _Body

        if name in self.values:
            return self.values[name]
        if name in self.bare.bodies():
            return _Body(self, name)
        raise AttributeError(name)


class _Declarations:
    """``m.inputs.<name>``: the declaration a find is cut to. A template's default belongs to no model, so the region has no owner."""

    def __init__(self, bare: Workflow):
        self.bare = bare

    def __getattr__(self, name: str):
        from trid3nt.inputs.chain import DeclarationRegion

        if self.bare.interface.row(name) is None:
            raise AttributeError(name)
        return DeclarationRegion(name, None)


class _ScriptCase:
    @staticmethod
    def mesh(name: str, *, values: dict | None = None):
        from trid3nt.templates import mesh
        from trid3nt.mesh.recipe import MeshChain

        return MeshChain(name, mesh(name, values=values))

    def model(self, name: str, **values):
        from trid3nt.entry_rows import DECLARED
        from trid3nt.templates import declared, get

        if name not in DECLARED:
            raise AttributeError(name)
        return _Assignments(get(name).fn.workflow, declared(name), values)
