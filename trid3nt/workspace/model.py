"""A Model: one simulation over one template, edited by attribute, checked on set, filled to its deck and run.

Every name resolves through the workflow's one lookup, and a value is held as the run states it, so the fill
takes it as it takes a call's. The model is held unattended: nothing asks a person, the person's AUTO setting
is never read, and no source is picked for an input the model leaves unstated. It fills in this process and its run
solves under a runner of its own, both in its case directory, and what it read, wrote and ran is written to the
case's lock. ``strict`` controls whether an unresolved coverage shortfall refuses.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import pickle
import sys
import tempfile
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, Iterator, Mapping

from trid3nt.errors import DeclarationError, DeclarativeError
from trid3nt.inputs.coverage import Coverage, Shortfall, strictness
from trid3nt.inputs.review import unattended
from trid3nt.inputs.slots import BED
from trid3nt.render.emission import bind_turn_case, current_turn_case
from trid3nt.runtime.data import refuse_wrong_shape
from trid3nt.runtime.errors import said
from trid3nt.runtime.fill import Fill, SourceRequest, Verdict
from trid3nt.runtime.sheet import Keyword
from trid3nt.runtime.workflow import Deck

from . import runs
from .checklist import Row, build, lines as checklist_lines
from .template import Template, TemplateDrift

if TYPE_CHECKING:
    from .case import Case
    from .study import StudyStale

__all__ = ["Form", "Model", "Result", "Staged"]

#: The origin a keyword nobody states carries: the module dictionary's own value.
_ENGINE = "engine default"


@dataclass(frozen=True)
class Staged:
    """The deck a fill wrote: the run it is tagged with, the sha256 of every file the engine receives by its name in
    the run directory, one sha256 over them all (the lock's deck hash), and the content key of the mesh under it."""

    run_id: str
    files: Mapping[str, str]
    sha256: str
    mesh: str | None = None


@dataclass(frozen=True)
class Form:
    """What the fill answered: every input's verdict by name, whether the run is ready, the ``(code, sentence)``
    that keeps it from ready, the deck it wrote, and whether that staged deck passed the engine's own check
    (a deck is staged only once it has; where the check refused, the refusal's code is ``<ENGINE>_STAGED_*``).
    The form carries each input's coverage, unresolved shortfalls allowed under non-strict mode, and template drift.
    A plan's form also carries the checklist of every open slot, and ``refusal`` is its first open row's code."""

    verdicts: Mapping[str, Verdict]
    ready: bool
    refusal: tuple[str, str] | None = None
    notes: tuple[str, ...] = ()
    deck: Staged | None = None
    checked: bool = False
    coverage: Mapping[str, Coverage] = field(default_factory=dict)
    warnings: tuple[Shortfall | TemplateDrift | StudyStale, ...] = ()
    choices: Mapping[str, tuple[SourceRequest, ...]] = field(default_factory=dict)
    #: A plan's one row per data slot, case-scope link, ``...`` and refused input, each resolved, open or blocked.
    checklist: tuple[Row, ...] = ()

    def __getitem__(self, name: str) -> Verdict:
        return self.verdicts[name]

    def __repr__(self) -> str:
        lines = [f"Form ready={self.ready}" + ("" if self.refusal is None else f" refused {self.refusal[0]}")]
        for name, verdict in self.verdicts.items():
            origin = verdict.origin.value if verdict.origin is not None else ""
            lines.append(f"  {name}: {verdict.state} {_short(verdict.value)}"
                         + (f" [{origin}{', ' + verdict.source if verdict.source else ''}]" if origin else "")
                         + (f" {verdict.code}: {verdict.reason}" if verdict.code else "")
                         + (f" candidates: {', '.join(verdict.remedies)}" if verdict.remedies else ""))
        lines.extend(checklist_lines(self.checklist))
        for name, covered in self.coverage.items():
            lines.append(f"  {name} coverage: " + ", ".join(f"{source} {share:.4g}" for source, share in covered.shares)
                         + f", unmeasured {covered.unmeasured:.4g}")
        for warning in self.warnings:
            from trid3nt.inputs.review import Caution

            if isinstance(warning, Caution):
                lines.append(f"  warning {warning.text}" + (f" {warning.hint}" if warning.hint else ""))
            elif isinstance(warning, TemplateDrift):
                lines.append(f"  warning {warning.code} {warning.template}: "
                             f"{warning.pinned_sha256} -> {warning.current_sha256}")
            elif getattr(warning, "code", "") == "STUDY_STALE":
                lines.append(f"  warning {warning}")
            else:
                lines.append(f"  warning {warning.code} {warning.input}: {warning.cells} cells, share {warning.share:.4g}; "
                             f"remedies: {', '.join(map(repr, warning.remedies))}")
        if self.deck is not None:
            lines.append(f"  deck {self.deck.sha256[:12]} ({len(self.deck.files)} files, run {self.deck.run_id}"
                         + (f", mesh {self.deck.mesh}" if self.deck.mesh else "") + "), checked")
        return "\n".join(lines)


@dataclass(frozen=True)
class Result:
    """The outcome of a planned, stopped or solved run.

    The form holds input verdicts and deck evidence. A stop carries its code and
    sentence, and a solve carries its run id, published value and journal record.
    """

    run_id: str | None = None
    value: Any = None
    record: Mapping[str, Any] = field(default_factory=dict)

    root: Path | None = field(default=None, repr=False, compare=False)
    form: Form | None = None
    code: str | None = None
    sentence: str | None = None

    def show(self, *, mesh: bool = False, frame: int = -1) -> list[Any]:
        """Draw the recorded outputs and return their matplotlib figures."""
        from trid3nt.render.display import show

        return show(self, mesh=mesh, frame=frame)

    @property
    def outputs(self) -> list[Mapping[str, Any]]:
        """The layers the run published, off its own record."""
        return list(self.record.get("outputs") or [])

    @property
    def charts(self) -> Mapping[str, Any]:
        """The named chart payloads persisted with this run."""
        from trid3nt.runtime.run_output import CHART_SPEC_KEY

        if not self.run_id:
            return {}
        path = (self.root or Path(".")) / "runs" / self.run_id / CHART_SPEC_KEY
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}


class _Body:
    """One coupled body of a model, by its module word: ``m.waqtel.X`` is ``m["waqtel: X"]``."""

    __slots__ = ("_model", "_word")

    def __init__(self, model: "Model", word: str) -> None:
        object.__setattr__(self, "_model", model)
        object.__setattr__(self, "_word", word)

    def __getattr__(self, name: str) -> Any:
        if name.startswith("_"):
            raise AttributeError(name)
        return self._model[f"{self._word}: {name}"]

    def __setattr__(self, name: str, value: Any) -> None:
        self._model[f"{self._word}: {name}"] = value


class _Declarations:
    def __init__(self, model: "Model") -> None:
        self.model = model

    def __getattr__(self, name: str) -> Any:
        from trid3nt.inputs.chain import DeclarationRegion

        _, row = self.model._held(name)
        if not getattr(row, 'is_row', False):
            raise AttributeError(name)
        return DeclarationRegion(row.name, self.model)


class Model:
    """One simulation over one template: its inputs, the engine's keywords and each coupled body by attribute.
    A set is checked by the input's own accept and raises its typed refusal; ``None`` unstates a value.
    ``run()`` resolves the declarations and returns a ``Result``."""

    def __init__(self, case: "Case", workflow: Any, values: Mapping[str, Any], *, template: Template) -> None:
        object.__setattr__(self, "_case", case)
        object.__setattr__(self, "_workflow", workflow)
        object.__setattr__(self, "_base_workflow", workflow)
        object.__setattr__(self, "_interface", getattr(getattr(workflow, "template", None), "INTERFACE", None)
                         or getattr(workflow, "interface", None))
        object.__setattr__(self, "_plan", {})
        object.__setattr__(self, "_template", template)
        object.__setattr__(self, "_stated", {})
        object.__setattr__(self, "_keywords", {})
        #: Each input stated as outside data, by name: its lock entry, the copy in the case's data.
        object.__setattr__(self, "_taken", {})
        object.__setattr__(self, "_file_values", {})
        object.__setattr__(self, "_native_pending", bool(getattr(workflow, "bare", False)))
        object.__setattr__(self, "_base_run", None)
        object.__setattr__(self, "_applied", [])
        object.__setattr__(self, "_study_origins", {})
        object.__setattr__(self, "_study_deck", None)
        object.__setattr__(self, "_native_study", {})
        #: The deck the last fill wrote, held for the run until a set or another fill supersedes it.
        object.__setattr__(self, "_written", None)
        object.__setattr__(self, "_strict", None)
        object.__setattr__(self, "_initial_state", None)
        object.__setattr__(self, "_segment", {})
        object.__setattr__(self, "_time_limit", None)
        from trid3nt.inputs.chain import Link

        object.__setattr__(self, "_chains", {row.name: row.default for row in workflow.inputs
                                             if isinstance(row.default, Link)})
        object.__setattr__(self, "_statements", {})
        #: The chains the model's case.py holds under plain variable names, by name; a script run or read states them.
        object.__setattr__(self, "_scratch", {})
        object.__setattr__(self, "_missing", {})
        for name, value in getattr(workflow.template, "ASSIGNMENTS", {}).items():
            if value is Ellipsis:
                key, row = self._held(name)
                self._missing[key] = (name, row, (workflow.template.__file__, 1))
        for name, value in values.items():
            setattr(self, name, value)

    def _held(self, name: str) -> tuple[str, Any]:
        """The key a name is stated under and what it names: an input by its own name, a keyword by its identifier,
        qualified by its body's module word for a coupled body or an explicitly qualified carrier."""
        workflow = self._workflow
        try:
            held = workflow.input(name)
        except Exception as refused:  # noqa: BLE001 - the lowercase alias, else the lookup's own refusal
            if self._interface is not None and (row := self._interface.row(name)) is not None:
                return row.name, row
            if getattr(refused, "retryable", False) or name == name.upper():
                raise
            try:
                held = workflow.input(name.upper())
            except Exception:  # noqa: BLE001
                raise refused from None
        if isinstance(held, Keyword):
            return (held.name if held.carried and ":" not in name else f"{held.body.MODULE}: {held.name}"), held
        return held.name, held

    def __getattr__(self, name: str) -> Any:
        if name.startswith("_"):
            raise AttributeError(name)
        try:
            return self[name]
        except Exception as refused:  # noqa: BLE001 - an attribute nothing names is an AttributeError
            if name in self._workflow.bodies() or name in self._base_workflow.bodies():
                return _Body(self, name)
            raise AttributeError(str(refused)) from refused

    def __setattr__(self, name: str, value: Any) -> None:
        if name == "initial_state":
            from .runs import State

            if value is not None and not isinstance(value, State):
                raise DeclarationError("initial_state needs a state from a case run.", error_code="RUN_STATE_INVALID")
            object.__setattr__(self, "_initial_state", value)
            return
        if name == "strict":
            if value is not None and not isinstance(value, bool):
                raise DeclarationError(f"strict is True or False, not {value!r}.")
            object.__setattr__(self, "_strict", value)
            return
        self[name] = value

    @property
    def strict(self) -> bool:
        """Whether template drift or an unresolved shortfall refuses, inherited from the case unless set here."""
        return self._case.strict if self._strict is None else self._strict

    @property
    def inputs(self) -> _Declarations:
        return _Declarations(self)

    @property
    def initial_state(self) -> Any:
        return self._initial_state

    def __getitem__(self, name: str) -> Any:
        if name == "mesh" and (chain := self.__dict__.get("_mesh_chain")) is not None:
            return chain
        if name.upper() in self._native_study:
            return self._native_study[name.upper()]
        from trid3nt.runtime.interface import FIELDS

        if self._interface is not None and name in FIELDS and (name != "mesh" or name not in self._stated):
            value = self._plan.get(name, getattr(self._base_workflow.template, FIELDS[name], None))
            if name == "mesh" and value is not None:
                from trid3nt.entry_rows import FILE_TEMPLATES
                from trid3nt.mesh.recipe import MeshChain, MeshRecipe
                from trid3nt.templates import document

                if isinstance(value, MeshRecipe) and self._template.upstream in FILE_TEMPLATES:
                    selection = document(self._template.upstream).values.get("mesh", {})
                    if isinstance(selection, Mapping) and "template" in selection:
                        return MeshChain(selection["template"], value)
            return value
        key, held = self._held(name)
        return self._value(key, held)[0]

    def __setitem__(self, name: str, value: Any) -> None:
        from trid3nt.inputs.chain import Link
        from trid3nt.inputs.input import Find
        from trid3nt.runtime.interface import FIELDS

        frame = sys._getframe(1)
        while frame.f_globals.get("__name__") in {__name__, "trid3nt.workspace.case"} and frame.f_back is not None:
            frame = frame.f_back
        location = (frame.f_code.co_filename, frame.f_lineno)
        if value is Ellipsis:
            key, held = self._held(name)
            self._missing[key] = (name, held, location)
            return
        self._missing.pop(name, None)
        site = Path(frame.f_code.co_filename)
        if site.is_absolute() and site.is_relative_to(self._case.root):
            site = site.relative_to(self._case.root)
        else:
            site = Path(site.name)
        from trid3nt.mesh.recipe import MeshChain, MeshRecipe

        if name == "mesh" and isinstance(value, MeshChain):
            if value.name is None:
                value = replace(value, recipe=replace(value.recipe, extent="domain",
                                                       resolution_m="mesh_resolution_m"))
            object.__setattr__(self, "_mesh_chain", value)
            value = value.recipe
        elif name == "mesh":
            object.__setattr__(self, "_mesh_chain", None)

        if self._interface is not None and name in FIELDS and (name != "mesh" or isinstance(value, MeshRecipe)):
            self._plan[name] = value
            if name == "mesh":
                self._stated.pop(name, None)
            return
        from trid3nt.inputs.aquifer import _Measure, typed
        from trid3nt.inputs.slots import CONDUCTIVITY, THICKNESS, WATER_TABLE
        if isinstance(value, Mapping) and len(value) == 1 and next(iter(value)) in {
                "transmissivity", "depth_below_surface", "thickness_below_surface"}:
            candidate = self._interface.row(name) if self._interface is not None else None
            candidate = candidate or self._workflow.input(name)
            if getattr(candidate, "slot", None) in (CONDUCTIVITY, THICKNESS, WATER_TABLE):
                value = typed(value)
        if isinstance(value, _Measure) and isinstance(value.value, (Find, Link)):
            parent = value.value
            if isinstance(parent, Find):
                raise DeclarationError("Choose a source with find(...).fetch(k).", error_code="CASE_CHOICE_RANK")
            elif parent.kind == "find":
                raise DeclarationError("Choose a source with find(...).fetch(k).", error_code="CASE_CHOICE_RANK")
            value = replace(parent, form=type(value))
        if isinstance(value, Link):
            from trid3nt.assist.codegen import chain_gaps
            from trid3nt.inputs.chain import DeclarationRegion

            region = value.head.options.get('region')
            if isinstance(region, DeclarationRegion) and region.owner is not self:
                raise DeclarationError('A link region belongs to another model.', error_code='CHAIN_REGION_INVALID')

            row = self._interface.row(name) if self._interface is not None else None
            if row is None:
                name, row = self._held(name)
            if not chain_gaps(value):
                value.terminal(row).bind(row)
            if value.kind == "find":
                raise DeclarationError("Choose a source with find(...).fetch(k).", error_code="CASE_CHOICE_RANK")
            self._chains[name] = value
            self._plan.pop(name, None)
            self._stated.pop(name, None)
            self._forget_taken(name)
            self._statements.pop(name, None)
            return
        if isinstance(value, Find):
            from trid3nt.assist.codegen import chain_gaps

            row = self._interface.row(name) if self._interface is not None else None
            if row is None:
                raise DeclarationError(f"{name!r} is not a data input of {self._workflow.name}.")
            if not chain_gaps(value):
                value.bind(row)
            self._plan[name] = value
            self._chains.pop(name, None)
            self._stated.pop(name, None)
            self._forget_taken(name)
            self._statements.pop(name, None)
            return
        if name.upper() in self._native_study:
            from math import isfinite

            if value is not None and (type(value) not in (int, float) or not isfinite(value)):
                raise DeclarationError("A native study field takes a finite number.", error_code="STUDY_VALUE_INVALID")
            if value is None:
                self._native_study.pop(name.upper())
            else:
                self._native_study[name.upper()] = value
            self._study_origins.pop(name.upper(), None)
            return
        key, held = self._held(name)
        self._missing.pop(key, None)
        held_in = self._keywords if isinstance(held, Keyword) else self._stated
        if value is None and getattr(held, "empty_allowed", False):
            held_in[key] = None
            self._chains.pop(key, None)
            self._plan.pop(key, None)
            self._statements[key] = {"file": site.as_posix(), "line": frame.f_lineno}
            self._forget_taken(key)
            return
        if value is None:
            held_in.pop(key, None)
            if isinstance(held, Keyword) and held.carried:
                alternate = held.name if key != held.name else f"{held.body.MODULE}: {held.name}"
                held_in.pop(alternate, None)
                self._statements.pop(alternate, None)
                self._study_origins.pop(alternate, None)
            self._chains.pop(key, None)
            if getattr(held, "is_row", False) and isinstance(held.default, Link):
                self._chains[key] = held.default
            self._statements.pop(key, None)
            if self._interface is not None and key in self._interface.attachments:
                if key in getattr(self._base_workflow.template, "ASSIGNMENTS", {}):
                    self._plan[key] = None
            self._forget_taken(key)
            self._study_origins.pop(key, None)
            return
        from trid3nt.mesh.recipe import _PositiveEdge

        if isinstance(held, Keyword) or not held.is_row:
            if not (isinstance(held, _PositiveEdge) and site == Path("case.py")):
                held.accept(value)
        elif not (isinstance(value, str) and _outside(value)):
            value = _checked_row(held, value)
        if isinstance(held, Keyword) and held.carried:
            alternate = held.name if key != held.name else f"{held.body.MODULE}: {held.name}"
            held_in.pop(alternate, None)
            self._statements.pop(alternate, None)
            self._study_origins.pop(alternate, None)
        held_in[key] = value
        self._chains.pop(key, None)
        self._plan.pop(key, None)
        self._statements[key] = {"file": site.as_posix(), "line": frame.f_lineno}
        self._study_origins.pop(key, None)
        self._forget_taken(key)
        if getattr(self._base_workflow, "bare", False) and key in {"files", "inp", "simulation", "steering"}:
            object.__setattr__(self, "_native_pending", True)

    def _adopt(self, replay: "Model") -> None:
        """Take the chains a script run again declared, with the case-scope links of that same run."""
        object.__setattr__(self, "_chains", replay._chains)
        object.__setattr__(self, "_scratch", replay._scratch)

    def _forget_taken(self, name: str) -> None:
        for key in tuple(self._taken):
            if key == name or key.startswith(name + "."):
                self._taken.pop(key)

    def _pin_inputs(self) -> None:
        if self._native_pending:
            values, taken, file_values = self._base_workflow.open_inputs(self._case, self._stated)
            self._stated.update(values)
            self._taken.update(taken)
            object.__setattr__(self, "_file_values", file_values)
            object.__setattr__(self, "_native_pending", False)
        from trid3nt.inputs.aquifer import _Measure
        from trid3nt.inputs.link_values import scientific_snapshot

        def take_nested(value, path):
            if (held := scientific_snapshot(value, self._case.take)) is not None:
                self._taken[path] = held[1]
                return value
            if isinstance(value, _Measure):
                return value.model_copy(update={"value": take_nested(value.value, path)})
            if hasattr(value, "model_copy") and isinstance(getattr(value, "uri", None), str):
                return value.model_copy(update={"uri": take_nested(value.uri, f"{path}.uri")})
            if isinstance(value, Mapping):
                return {key: take_nested(item, f"{path}.{key}") for key, item in value.items()}
            if isinstance(value, (list, tuple)):
                items = [take_nested(item, f"{path}.{index}") for index, item in enumerate(value)]
                return tuple(items) if isinstance(value, tuple) else items
            if isinstance(value, str) and _outside(value):
                if path in self._taken:
                    return value
                pinned, self._taken[path] = self._case.take(value)
                return pinned
            return value

        for name, value in self._stated.items():
            _, row = self._held(name)
            if row.is_row and (held := scientific_snapshot(value, self._case.take)) is not None:
                self._taken[name] = held[1]
                continue
            if row.is_row and (isinstance(value, (Mapping, list, tuple, _Measure))
                               or hasattr(value, 'model_copy') and isinstance(getattr(value, 'uri', None), str)) \
                    and name not in self._taken:
                self._stated[name] = take_nested(value, name)
                continue
            item = value.value if isinstance(value, _Measure) else value
            if name not in self._taken and isinstance(item, str) and _outside(item):
                if row.is_row:
                    pinned, self._taken[name] = self._case.take(item)
                    self._stated[name] = value.model_copy(update={"value": pinned}) if isinstance(value, _Measure) else pinned

    def _value(self, key: str, held: Any) -> tuple[Any, str]:
        """The value in force for one name and its origin: the model's, else the template's, else the engine's."""
        if isinstance(held, Keyword):
            if key not in self._keywords and held.carried:
                alternate = held.name if key != held.name else f"{held.body.MODULE}: {held.name}"
                if alternate in self._keywords:
                    key = alternate
            if key in self._keywords:
                return self._keywords[key], "study" if key in self._study_origins else "user"
            if key not in self._file_values and held.carried:
                alternate = held.name if key != held.name else f"{held.body.MODULE}: {held.name}"
                if alternate in self._file_values:
                    key = alternate
            if key in self._file_values:
                return self._file_values[key], "file"
            if key in (coupled := getattr(self._workflow.template, "COUPLED_KEYWORDS", {})):
                return coupled[key], "template"
            asserted = getattr(held.body, "ASSERTED", {})
            if held.name in asserted:
                return asserted[held.name], "template"
            slot = held.body.MODULE_INPUT.get(held.name)
            return (None, "") if slot is None else (slot.engine_default, _ENGINE)
        if key in self._stated:
            return self._stated[key], "study" if key in self._study_origins else "user"
        if key in self._chains:
            return self._chains[key], "user"
        if key in self._plan:
            return self._plan[key], "user"
        default = getattr(held, "default", None)
        return (default, "template") if default is not None else (None, "")

    def apply(self, study: Any) -> Model:
        """Apply a study's physical values in assignment order."""
        from .study import AppliedStudy, NamedStudy, StudyStale

        applied = study.applied if isinstance(study, NamedStudy) else study
        if not isinstance(applied, AppliedStudy):
            raise DeclarationError("Apply requires a completed study.", error_code="STUDY_MISSING")
        if applied.case != self._case.root or applied.template != self._template.key:
            raise DeclarationError("The study belongs to another model.", error_code="STUDY_MODEL_MISMATCH")
        current = self.version
        warnings = list(self._applied)
        if current != applied.base_version:
            warnings.append(StudyStale(applied.name, applied.base_version, current))
        stated, keywords, taken, origins, native = (dict(self._stated), dict(self._keywords), dict(self._taken),
                                                     dict(self._study_origins), dict(self._native_study))
        try:
            for name, value in applied.values.items():
                if self._workflow.engine == "modflow" and name in {"SFR_RLEN", "SFR_RGRD", "SFR_RTP"}:
                    key = name
                    self._native_study.setdefault(key, None)
                else:
                    key, _ = self._held(self._study_name(name))
                self[key] = value
                self._study_origins[key] = applied.name
        except Exception:
            for name, old in (("_stated", stated), ("_keywords", keywords), ("_taken", taken),
                              ("_study_origins", origins), ("_native_study", native)):
                object.__setattr__(self, name, old)
            raise
        object.__setattr__(self, "_applied", warnings)
        object.__setattr__(self, "_study_deck", (applied, self.version))
        return self

    def _study_name(self, name: str) -> str:
        """Translate physical SFR fields already exposed by the engine template."""
        if self._workflow.engine == "modflow":
            return {"SFR_RHK": "stream_bed_k", "SFR_RWID": "stream_width",
                    "SFR_RBTH": "stream_bed_thickness", "SFR_MAN": "stream_manning"}.get(name, name)
        return name

    def _study_warnings(self) -> tuple[StudyStale, ...]:
        return tuple(self._applied)

    def _study_verdicts(self, values: Mapping[str, Verdict]) -> Mapping[str, Verdict]:
        from trid3nt_contracts.common import Origin
        from trid3nt.runtime.fill import ACCEPTED

        return {**values, **{name: Verdict(ACCEPTED, value, origin=Origin.STUDY if name in self._study_origins
                                            else Origin.USER) for name, value in self._native_study.items()}}

    def _configuration(self) -> dict[str, Any]:
        from trid3nt.runtime.chains import declaration

        composites = self._assembly_keywords()
        keywords = {key: value for key, value in self._keywords.items() if key not in composites}
        from trid3nt.inputs.aquifer import wire
        from trid3nt.inputs.link_values import scientific_snapshot

        def encode(value: Any) -> Any:
            snapshot = scientific_snapshot(value, self._case.take)
            return snapshot[0] if snapshot is not None else wire(value)

        initial = (vars(self._initial_state) if self._initial_state is not None else None)
        return json.loads(json.dumps({"inputs": self._stated, "keywords": keywords, "strict": self.strict,
                                      **({"initial_state": initial} if initial else {}),
                                      "native_study": self._native_study,
                                      **({"plan": self._plan_state()} if self._plan or composites else {}),
                                      **({"chains": declaration(self._chains)} if self._chains else {})}, default=encode))

    def _wire(self, skip: frozenset[str] = frozenset()) -> dict[str, Any]:
        return {**self._stated, **{name: link for name, link in self._chains.items() if name not in skip}, **self._segment,
                **({"time_limit": self._time_limit} if self._time_limit is not None else {}),
                **({"initial_state": self._initial_state} if self._initial_state is not None else {}),
                **({"keywords": dict(self._keywords)} if self._keywords else {})}

    def _plan_state(self, *, for_handoff: bool = False) -> dict[str, Any]:
        from .deck_state import encode

        heads = self._chain_heads() if for_handoff else {}
        return encode({"assignments": {**self._plan, **heads}, "composites": self._assembly_keywords()}, None, str)

    def _chain_heads(self) -> dict[str, Any]:
        if self._interface is None:
            return {}
        return {name: link.terminal(self._interface.row(name)) for name, link in self._chains.items()}

    def _restore_plan(self, configuration: Mapping[str, Any]) -> None:
        from .deck_state import decode

        if configuration.get("plan"):
            plan = decode(configuration["plan"], None, Path)
            object.__setattr__(self, "_plan", plan["assignments"])
            self._keywords.update(plan["composites"])
        self._refresh_interface()

    def _restore_configuration(self, configuration: Mapping[str, Any]) -> None:
        if held := configuration.get("initial_state"):
            from .runs import State

            self.initial_state = State(**held)
        if configuration.get("chains"):
            from trid3nt.runtime.chains import declaration

            defaults = json.loads(json.dumps(declaration(self._chains)))
            if configuration["chains"] != defaults:
                raise DeclarationError("Open case.py to replay the model's data links.", error_code="CHAIN_SCRIPT_REQUIRED")
        for name, value in configuration.get("keywords", {}).items():
            self[name] = value
        object.__setattr__(self, "_native_study", configuration.get("native_study") or {})
        self._restore_plan(configuration)
        self.strict = configuration.get("strict", False)

    def _refresh_interface(self) -> None:
        interface = self._interface
        if interface is None:
            return
        base = self._base_workflow
        defaults = getattr(base.template, "ASSIGNMENTS", None)
        active = {row.name for row in interface.rows} & self._stated.keys()
        if defaults is None and not active and not self._plan and not self._chains:
            object.__setattr__(self, "_workflow", base)
            return
        composites = self._assembly_keywords()
        if defaults is not None and not self._plan and not composites and not self._chains:
            object.__setattr__(self, "_workflow", base)
            return
        values = defaults if defaults is not None else {
            name: value for name, value in self._keywords.items() if name in interface.body.MODULE_INPUT}
        left = self._open_names()
        heads = {name: head for name, head in self._chain_heads().items() if name not in left}
        planned = {name: value for name, value in self._plan.items() if name not in left}
        workflow = interface.build(base.metadata, base.template,
                                   {**values, **planned, **heads, **composites}, stated=active)
        object.__setattr__(self, "_workflow", workflow)

    def _assembly_keywords(self) -> dict[str, Any]:
        if self._interface is None:
            return {}
        return {name: value for name, value in self._keywords.items()
                if name in self._interface.body.COMPOSITES and name not in self._interface.attachments}

    @property
    def version(self) -> str:
        """The content hash of what this model states: its template, its inputs, its keywords, and its strictness."""
        from trid3nt.runtime.chains import declaration

        stated = {"template": self._template.key, "template_sha256": self._template.sha256,
                  "upstream_sha256": self._template.upstream_sha256, "inputs": self._stated, "keywords": self._keywords,
                  **({"native_study": self._native_study} if self._native_study else {}),
                  **({"plan": self._plan_state()} if self._plan else {}),
                  **({"chains": declaration(self._chains)} if self._chains else {}),
                  **({"strict": True} if self.strict else {})}
        if self._initial_state is not None:
            stated["initial_state"] = vars(self._initial_state)
        from trid3nt.inputs.link_values import scientific_identity

        def encode(value: Any) -> Any:
            identity = scientific_identity(value)
            return identity if identity is not None else str(value)

        return hashlib.sha256(json.dumps(stated, sort_keys=True, default=encode).encode("utf-8")).hexdigest()

    def _named(self) -> dict[str, str]:
        return {"name": self._template.key, "version": self.version, "template_path": self._template.path,
                "template_sha256": self._template.sha256,
                "template_upstream_sha256": self._template.upstream_sha256}

    def _template_warning(self) -> TemplateDrift | None:
        return self._template.warning(self._case._upstream_source(self._template.upstream))

    def _open_names(self) -> frozenset[str]:
        """The inputs a ``...`` leaves open: the fill leaves them unanswered, and the plan's checklist names them."""
        from trid3nt.assist.codegen import chain_gaps
        from trid3nt.inputs.chain import Link
        from trid3nt.inputs.input import Find

        return frozenset(self._missing) | {name for name, link in {**self._chains, **self._plan}.items()
                                           if isinstance(link, (Link, Find)) and chain_gaps(link)}

    async def _filling(self, warning: TemplateDrift | None, rows: list[Row] | None = None
                       ) -> tuple[Fill, Staged | None, tuple[str, str] | None]:
        """The fill, then the launch up to its written, checked deck where the fill is ready -> the fill, the deck,
        and the typed refusal the launch stopped on; the deck is held for the run, and the lock names what was read
        and written. A plan passes ``rows``: the inputs a ``...`` leaves open are left out of the fill, and the
        links the others resolved are pinned even where another refuses. Runs inside the case's binding."""
        from trid3nt.assist.selection import ExpandLink, Choice
        from trid3nt.assist.source import Source, _bytes
        from trid3nt.runtime.chains import Chains, _addresses, bound
        from .link_lock import digest, graphs
        from trid3nt.assist.codegen import DatumFix, LinkFix, replace_links, resolve_gaps

        lock = self._case.lock
        evidence = {name: {**site, "value": (self._taken.get(name) or {}).get("sha256")
                                            or digest(self._stated.get(name, self._keywords.get(name)))}
                    for name, site in self._statements.items()
                    if name in self._stated or name in self._keywords}
        if not (self._chains or evidence or self._template.key in graphs(lock.data)):
            return await self._prepare_fill(warning, skip=self._open_names() if rows is not None else frozenset())
        scratch = self._case.root / "cache" / "chain-values"
        scratch.mkdir(parents=True, exist_ok=True)
        source = None
        selected = [node.action for node in _addresses(self._chains)[0] if isinstance(node.action, Choice)]
        if selected:
            path = self._case.root / "case.py"
            external = {name: node for name, node in self._chains.items()
                        if any(isinstance(part.action, Choice) and Path(part.action.site[0]).resolve() != path
                               for part in _addresses({name: node})[0])}
            original = _bytes(path)
            if external:
                from trid3nt.assist.codegen import _link_lines, _statements, draft
                from trid3nt.assist.source import _insertion, _model_run

                if original is None:
                    source = draft(self, _statements(self), Form({}, False))
                else:
                    source = Source(path, original, original)
                    if set(external) & source.assignments().keys():
                        return Fill(self._workflow), None, ("CASE_SCRIPT_CHANGED", "The case already states this input.")
                    lines = _link_lines(self, lock, slots=external)
                    run = next((stmt for stmt in source.statements() if _model_run(stmt)), None)
                    if run is None:
                        source.insert(lines)
                    else:
                        source.replace([(_insertion(run.lineno, 0), "\n".join(lines) + "\n")])
                try:
                    replay = source.model(self._template.key)
                    source.write()
                except DeclarationError as error:
                    return Fill(self._workflow), None, (error.error_code, said(error))
                original = _bytes(path)
                self._adopt(replay)
                selected = [node.action for node in _addresses(self._chains)[0] if isinstance(node.action, Choice)]
            if original is None:
                return Fill(self._workflow), None, ("CASE_CHOICE_SPAN", "State link choices in case.py.")
            revision = hashlib.sha256(original).hexdigest()
            if any(choice.revision != revision for choice in selected):
                return Fill(self._workflow), None, ("CASE_SCRIPT_CHANGED", "case.py changed before link selection.")
            source = Source(path, original, original)
        fixed = False
        datum_fixes = 0
        choices: dict[str, tuple[int, int]] = {}
        while True:
            skip = self._open_names() if rows is not None else frozenset()
            with tempfile.TemporaryDirectory(dir=scratch) as pending:
                chains = Chains(lock, self._template.key,
                                {name: link for name, link in self._chains.items() if name not in skip},
                                evidence, Path(pending), choices=choices, workflow=self._workflow)
                with bound(chains):
                    try:
                        state, staged, refusal = await self._prepare_fill(warning, chains=chains, skip=skip)
                    except ExpandLink as edit:
                        try:
                            source.expand_link(edit)
                            replay = source.model(self._template.key)
                            source.write()
                            if edit.node.kind == "fetch":
                                choices[chains.addresses[edit.node]] = (edit.rank, edit.count)
                            self._adopt(replay)
                            if rows is None:
                                await resolve_gaps(self)
                            else:
                                fresh: list[Row] = []
                                await resolve_gaps(self, fresh)
                                rows[:] = [row for row in rows if row.name not in skip] + fresh
                            current_bytes = _bytes(source.path)
                            source = Source(source.path, current_bytes, source.recipe)
                        except DeclarativeError as error:
                            return Fill(self._workflow), None, (error.error_code, said(error))
                        continue
                    except DatumFix as edit:
                        from trid3nt.settings import setting

                        datum_fixes += 1
                        if datum_fixes > int(setting('MAX_ROUNDS')):
                            return Fill(self._workflow), None, ('CASE_FIXIT_RETRY', 'Datum moves did not resolve the merge.')
                        path = self._case.root / 'case.py'
                        original = _bytes(path)
                        if original is None and edit.branch.startswith('slot:'):
                            from trid3nt.assist.codegen import _link_lines, _statements, draft

                            source = draft(self, _statements(self), Form({}, ready=False))
                            source.insert(_link_lines(self, lock))
                        elif original is None:
                            return Fill(self._workflow), None, ('CASE_CHOICE_SPAN', 'State the merge link in case.py.')
                        else:
                            source = Source(path, original, original)
                        try:
                            source.apply_datum(edit.node, edit.branch, edit.target, edit.at)
                            replay = source.model(self._template.key)
                            source.write()
                            self._adopt(replay)
                        except DeclarativeError as error:
                            return Fill(self._workflow), None, (error.error_code, said(error))
                        continue
                    except LinkFix as edit:
                        if fixed:
                            return Fill(self._workflow), None, ("CASE_FIXIT_RETRY", "The corrected point still refuses.")
                        replace_links(self, {(id(edit.node), "at"): edit.value})
                        fixed = True
                        continue
            if fixed:
                state.notes.append("CASE_FIXIT_APPLIED: AUTO applied the watershed fix-it to at.")
            return state, staged, refusal

    async def _prepare_fill(self, warning: TemplateDrift | None, *, chains: Any = None,
                            skip: frozenset[str] = frozenset()) -> tuple[Fill, Staged | None, tuple[str, str] | None]:
        self._drop()
        self._refresh_interface()
        stale = self._study_warnings()
        if self.strict and stale:
            return Fill(self._workflow), None, (stale[-1].code, str(stale[-1]))
        if warning is not None and self.strict:
            return Fill(self._workflow), None, (warning.code, "The upstream template differs from its pin.")
        wire = self._wire(skip)
        state = await self._workflow.filled(wire, model=self._named(), **({"left_open": skip} if skip else {}))
        from trid3nt_contracts.common import Origin

        for key in self._study_origins:
            if key in state.inputs:
                state.inputs[key] = replace(state.inputs[key], origin=Origin.STUDY)
        deck, refusal = None, None
        if state.ready and not skip:
            try:
                overlay = self._study_deck
                if overlay and not stale and overlay[1] == self.version and overlay[0].resolved:
                    from .study import stage_applied

                    deck = await stage_applied(self, state, overlay[0])
                else:
                    deck = await self._workflow.prepared(state)
                    if self._native_study:
                        from .study import restage_native

                        deck = await restage_native(deck, self._native_study)
            except Exception as failed:  # noqa: BLE001 - a typed refusal is the form's, anything else is a fault
                if chains is not None and state.env is not None:
                    await chains.repair_datum(state.env, failed)
                if getattr(failed, "error_code", None) is None:
                    raise
                refusal = (str(failed.error_code), said(failed))
        staged = _staged(self._case.root, deck)
        if chains is not None and self._chains and (not state.ready or refusal is not None) \
                and not chains.coverage_pending(state):
            from trid3nt.runtime.scratch import publish
            from .lock import Lock

            try:
                publish(self._case.root, chains, self._template.key, carry=True)
            except DeclarativeError as failed:
                return state, None, (failed.error_code, said(failed))
            self._case.lock.data = Lock(self._case.root).data
            return state, None, refusal
        try:
            self._locked(state, staged, chains=chains)
        except DeclarativeError as failed:
            return state, None, (failed.error_code, said(failed))
        if deck is not None:
            object.__setattr__(self, "_written", _Written(self.version, self._row(), state, deck, staged,
                                                         self._study_deck))
        return state, staged, refusal

    async def _reviewed_deck(self) -> _Written:
        from .script_run import current, load_deck

        child = current()
        handoff = child.handoff
        child.verify_inputs(self._case.root)
        await asyncio.to_thread(self._pin_inputs)
        self._refresh_interface()
        deck = load_deck(handoff["deck"], self._workflow)
        deck.state.settings = handoff.get("settings", deck.state.settings)
        row = handoff["row"]
        if handoff["receipt"].get("model_version", row["model"]) != row["model"]:
            self._refuse_reviewed()
        staged = Staged(deck.run_id, row["deck"]["files"], row["deck"]["sha256"], row.get("mesh"))
        object.__setattr__(self, "_written", _Written(row["model"], row, deck.state, deck, staged))
        written = await asyncio.to_thread(self._current)
        if written is None:
            self._refuse_reviewed()
        child.verify()
        return written

    async def _plan_run(self, warning: TemplateDrift | None, settings_id: str | None = None,
                        rows: list[Row] | None = None) -> Result:
        """Fill and expand the model without a solve -> its form. ``rows`` makes it a plan that collects: the rows
        found before the fill go in, the form carries the checklist of every slot, and one refused slot does not
        stop the rest; with none the first refusal is the form's."""
        from trid3nt.assist.codegen import materialize, pin_empty, pin_missing_aquifer
        from trid3nt.runtime.scratch import resolve_case_links

        try:
            await resolve_case_links(self, rows)
        except DeclarativeError as refused:
            self._drop()
            code, sentence = refused.error_code, said(refused)
            runs.record("refused", code, sentence)
            return Result(form=replace(_form(Fill(self._workflow), refusal=(code, sentence)),
                                       checklist=tuple(rows or ())), code=code, sentence=sentence)
        state, staged, refusal = await self._filling(warning, rows)
        form = _form(state, staged, refusal, strict=self.strict, warning=warning)
        try:
            pin_missing_aquifer(self, state)
            if pin_empty(self, state):
                state, staged, refusal = await self._filling(warning, rows)
                form = _form(state, staged, refusal, strict=self.strict, warning=warning)
            if not any(row.open for row in rows or ()):
                await materialize(self, form)
        except DeclarativeError as refused:
            self._drop()
            form = replace(form, ready=False, checked=False, deck=None,
                           refusal=(refused.error_code, said(refused)))
        if rows is not None:
            form = self._listed(form, rows)
        form = replace(form, warnings=(*form.warnings, *self._study_warnings()),
                       verdicts=self._study_verdicts(form.verdicts))
        if self._written is not None:
            object.__setattr__(self, "_written", replace(self._written, form=form, settings_id=settings_id))
        code, sentence = form.refusal or (None, None)
        if code is not None:
            runs.record("refused", code, sentence)
        return Result(form=form, code=code, sentence=sentence)

    def _listed(self, form: Form, rows: list[Row]) -> Form:
        """The plan's form with its checklist. A row found before the fill that is open keeps the plan from ready, and
        its code leads the refusal beside the fill's own."""
        from .link_lock import graphs

        graph = graphs(self._case.lock.data).get(self._template.key, {})
        form = replace(form, checklist=build(rows, self._chains, form.verdicts, graph))
        if held := [row for row in rows if row.open]:
            self._drop()
            said_so = dict.fromkeys([*(row.detail for row in held), *([form.refusal[1]] if form.refusal else [])])
            form = replace(form, ready=False, checked=False, deck=None, refusal=(held[0].code, "\n".join(said_so)))
        return form

    @staticmethod
    def _refuse_reviewed() -> None:
        raise DeclarationError("The reviewed deck changed before launch.", error_code="SCRIPT_DECK_STALE")

    def _locked(self, state: Fill, staged: Staged | None, *, chains: Any = None) -> None:
        """The model's row of the case's lock after a fill: its template and version, what each input read, and
        the mesh and deck it wrote."""
        from contextlib import nullcontext
        from .lock import Lock, _held
        from .link_lock import SCHEMA_VERSION, digest, graphs, sweep

        bound = self._case.lock
        inputs = _read(bound, state, self._taken)
        with _held(self._case.root):
            lock = Lock(self._case.root)
            graph = chains.record() if chains is not None else None
            if graph is not None:
                if graphs(lock.data).get(self._template.key, {}) != chains.old:
                    bound.data = lock.data
                    raise DeclarationError("This case's data links changed during the fill.",
                                           error_code="CHAIN_FILL_CONFLICT")
                table = lock.data.setdefault("chains", {"version": SCHEMA_VERSION, "models": {}})
                table["models"][self._template.key] = graph
                for name, address in graph["slots"].items():
                    inputs[name] = {"link": address}
            publish = chains.values.publish(graph["links"], chains.old) if graph is not None else nullcontext()
            with publish:
                row = lock.data["models"].get(self._template.key) or {}
                if row.get("model") != self.version:
                    row = {}
                row.update(template={"name": self._workflow.name, "version": self._template.sha256,
                                     "path": self._template.path, "upstream": self._template.upstream,
                                     "upstream_version": self._template.upstream_sha256},
                           model=self.version, configuration=self._configuration(), inputs=inputs,
                           mesh=None if staged is None else staged.mesh,
                           deck=None if staged is None else {"sha256": staged.sha256, "files": dict(staged.files)})
                if graph is not None and graph["links"]:
                    row["chain_digest"] = digest(graph["links"])
                else:
                    row.pop("chain_digest", None)
                lock.data["models"][self._template.key] = row
                lock.save()
            if graph is not None:
                sweep(lock, chains.old)
        bound.data = lock.data

    def _row(self) -> dict[str, Any]:
        """The model's row of the case's lock as the file holds it, without the images a run adds."""
        from .lock import Lock

        row = dict(Lock(self._case.root).data["models"].get(self._template.key) or {})
        row.pop("images", None)
        return row

    def _current(self) -> "_Written | None":
        """The deck the last fill wrote, where it is still this model's: the version the model states and its row of
        the case's lock are the ones the fill left, and every staged file still holds the bytes the deck hash names."""
        written = self._written
        if written is None or written.version != self.version or written.study is not self._study_deck \
                or written.row != self._row():
            return None
        if written.staged is not None and _deck(
                self._case.root, written.deck.staged.get("inputs") or ()) != {
                "sha256": written.staged.sha256, "files": dict(written.staged.files)}:
            return None
        return written

    def _drop(self) -> None:
        """The deck the last fill wrote, superseded: its staged copy removed, as a launch that does not reach the box
        leaves none. Runs inside the case's binding."""
        from trid3nt.solver.staging import discard_run

        written = self._written
        object.__setattr__(self, "_written", None)
        if written is not None and written.deck.run_id:
            discard_run(written.deck.run_id, written.deck.prefix, stem=self._workflow.engine)

    async def _run(self, *, plan: bool = False, settings: Mapping[str, Any] | None = None,
                   source: Any = None) -> Result:
        from .script_run import current

        # A host that bound its own case id for the turn (the daemon tags its envelopes with it) keeps it; a bare SDK
        # run is tagged with the case's name for this run only.
        if current() is not None or current_turn_case() is not None:
            return await self._run_bound(plan=plan, settings=settings, source=source)
        bind_turn_case(self._case.name)
        try:
            return await self._run_bound(plan=plan, settings=settings, source=source)
        finally:
            bind_turn_case(None)

    async def _run_bound(self, *, plan: bool = False, settings: Mapping[str, Any] | None = None,
                         source: Any = None) -> Result:
        from trid3nt.assist.codegen import check_owner, resolve_gaps
        from trid3nt.settings import entry, refuse_person_only, typed
        from trid3nt.store.objects import StorageError
        from .script_run import current, interruptible

        chain = self.__dict__.get("_mesh_chain")
        if chain is not None and chain.name is None and chain.recipe.mesher == "om2d":
            from trid3nt.mesh.meshers.om2d import _OCEANMESH_SIZING

            sources = set(_OCEANMESH_SIZING) - {"compute_minimum", "enforce_mesh_size_bounds_elevation"}
            if not any(op.fn in sources or op.fn == "set_region_size" for op in chain.recipe.ops):
                code = "MESH_SIZING_REQUIRED"
                sentence = "The bare om2d mesh needs a sizing operation. Pipe a sizing function before building."
                return Result(form=_form(Fill(self._workflow), refusal=(code, sentence)), code=code, sentence=sentence)

        if (child := current()) is not None:
            bind_turn_case(child.handoff["case"])
            with interruptible(), unattended(), strictness(self.strict):
                written = await self._reviewed_deck()
                form = _form(written.state, written.staged, strict=self.strict)
                if plan:
                    return Result(form=form)
                object.__setattr__(self, "_written", None)
                published = await self._workflow.execute(written.state, written.deck)
            if isinstance(published, Mapping) and published.get("status") == "error":
                child.failure = (str(published["error_code"]), str(published["error_message"]))
                return Result(form=form, code=child.failure[0], sentence=child.failure[1])
            return Result(written.deck.run_id, published, child.record or {}, self._case.root, form)
        warning = self._template_warning()
        from . import runner
        from .lock import canonical

        overrides = {}
        try:
            for name, value in (settings or {}).items():
                slot = entry(name)
                refuse_person_only(slot.identifier)
                overrides[slot.identifier] = typed(slot, value)
            check_owner(self)
            if plan and (chain := self.__dict__.get("_mesh_chain")) is not None:
                from trid3nt.assist.source import Source, _bytes

                path = self._case.root / "case.py"
                if source is None and (original := _bytes(path)) is not None:
                    source = Source(path, original, original)
                if source is not None:
                    source.fold_mesh(chain)
            if source is not None:
                source.write()
            rows: list[Row] | None = [] if plan else None
            await resolve_gaps(self, rows)
            await asyncio.to_thread(self._pin_inputs)
        except (DeclarativeError, StorageError) as refused:
            code, sentence = refused.error_code, said(refused)
            return Result(form=_form(Fill(self._workflow), refusal=(code, sentence)), code=code, sentence=sentence)

        controls = {**self._segment, **({"time_limit": self._time_limit} if self._time_limit is not None else {})}
        settings_id = hashlib.sha256(canonical({"settings": overrides, "controls": controls})).hexdigest() if overrides or controls else None
        with _person(overrides):
            with self._case.bound(), unattended(), strictness(self.strict), \
                    runs.logging_run(printer=True) as log:
                refused = self.strict and (warning is not None or self._study_warnings())
                if warning is not None:
                    runs.record("warning", warning.code)
                written = None if plan or refused else self._current()
                if written is not None and (written.form is None or written.settings_id != settings_id):
                    written = None
                if written is None and self._written is None and not (plan or refused or self._chains):
                    row = self._row()
                    sha256 = (row.get("deck") or {}).get("sha256") if row.get("model") == self.version else None
                    held = runner.ran_before(self._case.root, self.version, sha256, settings_id)
                    if held is not None:
                        runs.close()
                        return await self._attached(held)
                if written is None:
                    result = await self._plan_run(warning, settings_id, rows)
                    if plan or not result.form.ready:
                        return result
                    written = self._written
                    form = result.form
                else:
                    form = written.form
                held = runner.ran_before(self._case.root, self.version,
                                         None if written.staged is None else written.staged.sha256, settings_id)
                if held is not None:
                    self._drop()
                    runs.close()
                    return replace(await self._attached(held), form=form)
                runs.name(written.deck.run_id)
                # A deck is solved once: the next run fills again, under a new run id.
                object.__setattr__(self, "_written", None)
                try:
                    handoff = self._handoff(self._named(), written, log)
                except (AttributeError, OSError, TypeError, ValueError, pickle.PickleError) as failed:
                    runs.record("refused", "SCRIPT_HANDOFF_FAILED", type(failed).__name__)
                    return Result(form=form, code="SCRIPT_HANDOFF_FAILED",
                                  sentence="The checked deck could not be handed to its runner.")
                runs.close()
                process = runner.start(handoff)
            return replace(await self._waited(handoff["run_id"], process), form=form)

    def _handoff(self, named: Mapping[str, str], written: "_Written", log: Any) -> dict[str, Any]:
        """What this run's runner is handed: the case, the template, the deck pickled against it, the settings the
        run states with the person's over them, and the cores, budget and lease the run is held to."""
        from trid3nt_contracts import new_ulid
        from trid3nt.settings import bind_run, reset_run, resolve, run_stated

        from .script_run import save_deck

        token = bind_run(written.deck.state.settings)
        try:
            settings, cores = run_stated(), int(resolve("LOCAL_CORES")[0])
            budget = self._time_limit
            ephemeral, beats = bool(resolve("EPHEMERAL")[0]), int(resolve("EPHEMERAL_BEATS")[0])
        finally:
            reset_run(token)
        configuration = {}
        if self._workflow is not self._base_workflow:
            configuration = self._configuration()
            if self._chains:
                configuration.pop("chains")
                configuration["plan"] = self._plan_state(for_handoff=True)
        return {"root": str(self._case.root), "run_id": written.deck.run_id or new_ulid(),
                "staged": bool(written.deck.run_id), "template": self._template, "named": dict(named),
                **({"configuration": configuration} if configuration else {}),
                "strict": self.strict, "model": self.version,
                "deck_sha256": None if written.staged is None else written.staged.sha256,
                "settings_id": written.settings_id,
                "deck": save_deck(written.deck), "settings": settings, "cores": cores, "budget": budget,
                "ephemeral": ephemeral, "beats": beats, "log": log.held()}

    async def _attached(self, held: Any) -> Result:
        """The run of this model unchanged: returned where it finished, saying so, else waited on."""
        lease = held.read() or {}
        if lease.get("status") == "complete":
            runs.say(f"nothing changed since run {held.run_id}; change an input to re-solve")
            return self._outcome(held.run_id, lease)
        runs.say(f"run {held.run_id} is solving this model unchanged; waiting on it")
        return await self._waited(held.run_id, None)

    async def _waited(self, run_id: str, process: Any) -> Result:
        from . import runner

        shown = len(runner._lines(self._case.root / "runs" / run_id / "log.jsonl"))
        lease = await runner.wait(self._case.root, run_id, process=process, shown=shown)
        return self._outcome(run_id, lease)

    def _outcome(self, run_id: str, lease: Mapping[str, Any]) -> Result:
        """A run's ending as its lease states it -> the result its log ends on, or the failure it ended on."""
        from . import runner

        if lease.get("status") != "complete":
            return Result(code=str(lease.get("code") or "RUNNER_DIED"), sentence=str(lease.get("sentence") or ""))
        # A run staged under its id logs there; one that named its run only as it solved logs under the record's id.
        value, record = runner.finished(self._case.root, run_id)
        if not record and lease.get("run"):
            value, record = runner.finished(self._case.root, str(lease["run"]))
        row = self._row()
        if row.get("model") == self.version and row.get("finished"):
            object.__setattr__(self, "_base_run", row["finished"])
        return Result(run_id=record.get("run_id"), value=value, record=record, root=self._case.root)

    def pick(self, rank: int | str):
        """Choose a ranked template by its rank or its name when the query also names a template exactly."""
        from trid3nt.assist.selection import at_site
        from trid3nt.inputs.chain import call_site
        from .pending import PendingModel

        pending = PendingModel(self._case, self._template.key, {**self._stated, **self._keywords, **self._plan})
        pending._selection = at_site(rank, call_site(sys._getframe(1)))
        return pending

    def run(self, *, plan: bool = False, settings: Mapping[str, Any] | None = None,
            until_step: int | None = None, until_time: Any = None, time_limit: Any = None) -> Result:
        """Resolve the model, write its case script and check its deck.

        Return open inputs or a checked plan when requested. Otherwise solve
        under the case's runner, which can continue after this call is interrupted.
        """
        from .runner import blocking

        from trid3nt.runtime.segment import seconds

        controls = {"until_step": until_step, "until_time": seconds(until_time, "until_time") if until_time is not None else None}
        object.__setattr__(self, "_segment", {name: value for name, value in controls.items() if value is not None})
        object.__setattr__(self, "_time_limit", seconds(time_limit, "time_limit") if time_limit is not None else None)
        caller = sys._getframe(1)
        if Path(caller.f_code.co_filename).resolve() == self._case.root / "case.py":
            from trid3nt.runtime.scratch import case_links

            object.__setattr__(self, "_scratch", case_links(caller.f_globals))
        try:
            return blocking(lambda: self._run(plan=plan, settings=settings))
        finally:
            object.__setattr__(self, "_segment", {})
            object.__setattr__(self, "_time_limit", None)

    def tidy(self, mode: str) -> str:
        """Present this model's declarations in the case script -> the diff of what changed. ``"format"`` makes them
        contiguous in the template's input order, keeping their comments and every other line; ``"fold"`` replaces each
        chain whose result the case holds by that file's case path, after copying the script to ``case.source.py``
        (refused while that file exists, and when no result is held). Nothing is deleted."""
        from trid3nt.assist.tidy import tidy

        return tidy(self, mode)

    def help(self, name: str | None = None) -> str:
        """Every input and stated keyword with its value in force, origin and one-line description; a name returns
        that input's or engine keyword's full description. An unknown name refuses with the nearest names."""
        return self._help_listing() if name is None else self._help_named(str(name))

    def _help_listing(self) -> str:
        workflow = self._workflow
        lines = [f"Model {workflow.name} in case {self._case.name} (version {self.version[:12]})"]
        for row in workflow.inputs:
            value, origin = self._value(row.name, row)
            lines.append(f"  {row.name} = {_short(value)}  [{origin or 'unstated'}]  {row.schema_description}")
        for key in self._keywords:
            _, held = self._held(key)
            value, origin = self._value(key, held)
            lines.append(f"  {key} = {_short(value)}  [{origin}]  {_keyword_line(held)}")
        return "\n".join(lines)

    def _help_named(self, name: str) -> str:
        from trid3nt.inputs.user_input import WireArgsError
        from trid3nt.tools.meta.describe_keywords.describe_keywords import (
            DescribeKeywordsError, describe_keywords)

        try:
            _, held = self._held(name)
        except DeclarativeError:
            raise WireArgsError(
                f"{self._workflow.name} has no input or keyword {name!r} ({self._nearest(name)}).") from None
        if isinstance(held, Keyword):
            return describe_keywords(module=held.body.MODULE, keyword=held.name)["entry"]["help"]
        try:
            return describe_keywords(template=self._workflow.name, keyword=held.name)["entry"]["help"]
        except DescribeKeywordsError:
            return held.doc_line

    def _nearest(self, name: str) -> str:
        from trid3nt.inputs.user_input import nearest

        known = {row.name for row in self._workflow.inputs} | set(self._keywords)
        steering = (getattr(self._workflow, "steering", None)
                    or getattr(getattr(self._workflow, "template", None), "STEERING", None))
        if steering is not None:
            known.update(getattr(steering, "ASSERTED", {}) or {})
            for identifier, slot in (getattr(steering, "MODULE_INPUT", {}) or {}).items():
                known.add(identifier)
                known.add(getattr(slot, "keyword", identifier))
        return nearest(name.upper(), sorted({item.upper() for item in known if item}))

    def __repr__(self) -> str:
        workflow = self._workflow
        lines = [f"Model {workflow.name} in case {self._case.name} (version {self.version[:12]})"]
        for row in workflow.inputs:
            value, origin = self._value(row.name, row)
            lines.append(f"  {row.name} = {_short(value)}" + (f"  [{origin}]" if origin else "  [unstated]"))
        steering = getattr(workflow, "steering", None)
        asserted = dict(getattr(steering, "ASSERTED", {}) or {})
        for name in [*asserted, *(k for k in self._keywords if k not in asserted)]:
            stated = name in self._keywords
            value = self._keywords[name] if stated else asserted[name]
            origin = "study" if name in self._study_origins else ("user" if stated else "template")
            lines.append(f"  {name} = {_short(value)}  [{origin}]")
        for name, value in self._native_study.items():
            origin = "study" if name in self._study_origins else "user"
            lines.append(f"  {name} = {_short(value)}  [{origin}]")
        lines.append(f"  every other keyword = the module dictionary's own value  [{_ENGINE}]")
        lines.append(f"  strict = {self.strict}  [{'user' if self._strict is not None else 'case'}]")
        return "\n".join(lines)


@dataclass(frozen=True)
class _Written:
    """A deck a fill wrote, with what it is current against: the model's version and its row of the case's lock."""

    version: str
    row: Mapping[str, Any]
    state: Fill
    deck: Deck
    staged: Staged | None
    study: object | None = None
    form: Form | None = None
    settings_id: str | None = None


@contextmanager
def _person(settings: Mapping[str, Any] | None = None) -> Iterator[None]:
    """What the person bound around this call held as theirs, over every run's own statements inside."""
    from trid3nt.settings import bind_person, bind_run, reset_person, reset_run, run_stated

    run = bind_run({**run_stated(), **settings}) if settings else None
    token = bind_person()
    try:
        yield
    finally:
        reset_person(token)
        if run is not None:
            reset_run(run)


async def _executed(case: "Case", key: str, named: Mapping[str, str], deck: Deck) -> None:
    """Solve, publish and record a deck handed to a runner, inside its case's binding. The run's ending is the last
    event of its log: ``complete`` with the value and record, ``refused`` with the code and sentence, or ``stopped``."""
    from trid3nt.solver.stop import Stopped

    runs.name(deck.run_id)
    try:
        published = await deck.state.workflow.execute(deck.state, deck)
    except Stopped as stop:
        record = await asyncio.to_thread(_record, case.name, named)
        runs.name(record.get("run_id"))
        runs.record("stopped", _carried(stop.value), stop.why, record or None)
        return
    except Exception as failed:  # noqa: BLE001 - a typed failure is the run's ending, anything else is a fault
        if getattr(failed, "error_code", None) is None:
            raise
        runs.record("refused", str(failed.error_code), said(failed))
        return
    if isinstance(published, Mapping) and published.get("status") == "error":
        runs.record("refused", str(published.get("error_code")), str(published.get("error_message")))
        return
    record = await asyncio.to_thread(_record, case.name, named)
    await asyncio.to_thread(_ran, case, key, named["version"], record, deck)
    runs.name(record.get("run_id"))
    runs.record("complete", _carried(published), record)


def _carried(value: Any) -> Any:
    """A run's value as its log can carry it; ``None`` for a kind the log has no form for."""
    from .run_messages import RunEvent

    try:
        RunEvent.event("complete", value)
    except Exception:  # noqa: BLE001 - the record still carries what the run published
        return None
    return value


def _ran(case: "Case", key: str, version: str, record: Mapping[str, Any], deck: Deck) -> None:
    """What the run ran, onto the model's row of the lock - the images of its engine, and the mesh and deck of a
    launch that wrote its deck inside its solve - and the lock as it then stands kept under ``versions/`` by the
    model's version."""
    from .lock import Lock

    with Lock.edited(case.root) as lock:
        row = lock.data["models"][key]
        run_id, engine = str(record.get("run_id") or ""), str(record.get("engine") or "")
        if row.get("deck") is None:
            row["mesh"] = (record.get("mesh") or {}).get("key")
            row["deck"] = _deck(case.root, _manifest_rows(case.root, engine, run_id))
        row["images"] = _images(case.root, engine, run_id)
        mesh = (deck.state.env.run.get("mesh") or {}) if deck.state.env else {}
        artifact = mesh.get("artifact") if isinstance(mesh, Mapping) else None
        from trid3nt.inputs.run import _finished

        if _finished(record) and deck.staged.get("inputs") and hasattr(artifact, "to_json") and engine in {"modflow", "telemac"}:
            from trid3nt.inputs.run import FinishedRun
            from trid3nt.mesh.step import mesh_record
            from .version import hold_finished

            held = FinishedRun(run_id, engine, record.get("module"), record, deck.staged.get("case") or {},
                               tuple(deck.staged["inputs"]), tuple(deck.staged.get("outputs") or ()),
                               mesh_record(artifact), artifact.bbox, tuple(record.get("outputs") or ()))
            row["finished"] = hold_finished(lock, held)
        relative = f"versions/{version}.lock"
        versions = lock.data.setdefault("versions", {})
        if relative not in versions:
            from .lock import canonical
            from trid3nt.store.objects import sha256_of

            snapshot = case.root / relative
            snapshot.write_bytes(canonical({key: value for key, value in lock.data.items() if key != "versions"}))
            versions[relative] = sha256_of(snapshot)
    case.lock.data = lock.data


def _form(state: Fill, staged: Staged | None = None, refusal: tuple[str, str] | None = None, *,
          strict: bool = False, warning: TemplateDrift | None = None) -> Form:
    ready = state.ready and refusal is None
    coverage = dict(state.coverage)
    warnings = () if strict else tuple(c.shortfall for c in coverage.values()
                                       if c.shortfall is not None and not c.shortfall.accepted)
    from trid3nt.mesh.step import dropped_caution

    mesh = (state.env.run.get("mesh") or {}) if state.env is not None else {}
    caution = (dropped_caution(mesh.get("artifact"), mesh.get("resolution_name", "mesh_resolution_m"))
               if isinstance(mesh, Mapping) else None)
    if caution is not None:
        warnings = (*warnings, caution)
    return Form(verdicts=dict(state.inputs), ready=ready,
                refusal=None if ready else (refusal or state.refusal()),
                notes=(*state.notes, *state.said[0], *state.moved),
                deck=staged, checked=staged is not None, coverage=coverage,
                warnings=warnings + ((warning,) if warning is not None else ()),
                choices={name: tuple(choices) for name, choices in
                         (state.env.choices or {}).items()} if state.env is not None else {})


def _staged(root: Path, deck: Deck | None) -> Staged | None:
    """The deck a launch wrote, by what the engine receives; ``None`` where it staged none."""
    if deck is None or not deck.run_id or not deck.staged:
        return None
    hashed = _deck(root, deck.staged.get("inputs") or ())
    mesh = (deck.state.env.run.get("mesh") or {}) if deck.state.env is not None else {}
    return Staged(run_id=deck.run_id, files=hashed["files"], sha256=hashed["sha256"],
                  mesh=mesh.get("key") if isinstance(mesh, Mapping) else None)


def _record(case: str, named: Mapping[str, str]) -> dict[str, Any]:
    """The journal record this model's run appended: the last one of its case, template and version."""
    from trid3nt.store.journal import read_records

    return next((record for record in reversed(read_records())
                 if record.get("case") == case and record.get("model") == named["name"]
                 and record.get("version") == named["version"]), {})


def _checked_row(row: Any, value: Any) -> Any:
    if isinstance(value, Mapping) and "source" in value:
        from trid3nt.sources._router.registration import get_spec
        from trid3nt.sources._router.router import validate_options

        name = value["source"]
        spec = get_spec(name) if isinstance(name, str) else None
        if spec is None:
            raise DeclarationError("The named source is unregistered.", error_code="DATA_NEED_UNMATCHED")
        options = {key: item for key, item in value.items() if key not in {"source", "purpose", "visualize"}}
        if options:
            validate_options(spec, options)
        return deepcopy(dict(value))
    if row.slot is BED and isinstance(value, (list, tuple)):
        return [_checked_row(row, item) for item in value]
    from trid3nt.inputs.slots import DOMAIN

    if row.slot is DOMAIN:
        from trid3nt.inputs.domain import domain_value

        value = domain_value(value, label=row.name)
    refuse_wrong_shape(row, value)
    return value


def _outside(value: str) -> bool:
    """Whether a stated string names outside data the case copies: a file, an http(s) URL or an s3 URI."""
    if value.startswith(("http://", "https://", "s3://")):
        return True
    try:
        return Path(value).expanduser().is_file()
    except (OSError, ValueError):
        return False


def _read(lock: Any, state: Fill, taken: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    """Each input the fill read off a pinned object, by name: its source, the request, the file and its sha256."""
    fetched = [lock.data["fetched"][key] for key in dict.fromkeys(lock.read) if key in lock.data["fetched"]]
    read: dict[str, Any] = {name: dict(entry) for name, entry in taken.items()}
    for name, verdict in state.inputs.items():
        entry = next((entry for entry in fetched if verdict.source and entry["source"] == verdict.source), None)
        if name in read or entry is None:
            continue
        uri, digest = _primary(lock, entry)
        read[name] = {"source": entry["source"], "request": entry["request"], "uri": uri, "sha256": digest}
    return read


def _primary(lock: Any, entry: Mapping[str, Any]) -> tuple[str, str]:
    """The file a pinned fetch answered with: a layer's own file, else the pinned value itself."""
    value = json.loads(lock.local(entry["uri"]).read_bytes())
    uri = (value.get("fields") or {}).get("uri") if isinstance(value, dict) else None
    if isinstance(uri, str) and uri.startswith("s3://data/"):
        relative = uri[len("s3://"):]
        return relative, entry["files"][relative]
    return entry["uri"], entry["sha256"]


def _manifest_rows(root: Path, engine: str, run_id: str) -> list[Mapping[str, Any]]:
    """Every file a run's staged manifest hands the engine; none where the run staged none."""
    manifest = root / "cache" / engine / run_id / "manifest.json"
    if not engine or not run_id or not manifest.is_file():
        return []
    return list(json.loads(manifest.read_text(encoding="utf-8")).get("inputs") or ())


def _deck(root: Path, rows: Any) -> dict[str, Any] | None:
    """A staged deck by what the engine receives: the sha256 of every file by its name in the run directory, and one
    sha256 over them all; ``None`` where nothing is staged."""
    from trid3nt.store.objects import FileStore, bound_store, sha256_of

    if not rows:
        return None
    from .lock import object_digest
    from .script_run import current

    if bound_store() is not None or current() is not None:
        files = {str(row["dest"]): object_digest(row["gs_uri"]) for row in rows}
    else:
        store = FileStore(root)
        files = {}
        for row in rows:
            bucket, _, key = str(row["gs_uri"])[len("s3://"):].partition("/")
            files[str(row["dest"])] = sha256_of(store.path(bucket, key))
    files = dict(sorted(files.items()))
    return {"sha256": hashlib.sha256(json.dumps(files, sort_keys=True).encode("utf-8")).hexdigest(),
            "files": files}


def _images(root: Path, engine: str, run_id: str) -> dict[str, Any]:
    """The image each engine of the run ran in, the id docker held it under and the digest it launched, off the run's completion."""
    completion = root / "runs" / run_id / "completion.json"
    if not run_id or not completion.is_file():
        return {}
    done = json.loads(completion.read_text(encoding="utf-8"))
    return ({engine: {"image": done.get("image"), "id": done.get("image_id"), "digest": done.get("image_digest")}}
            if done.get("image") else {})


def _short(value: Any) -> str:
    text = repr(value)
    return text if len(text) <= 80 else f"{text[:77]}..."


def _keyword_line(held: Keyword) -> str:
    """One keyword's dictionary help as one line; empty where the dictionary carries no entry for it."""
    from trid3nt.tools.meta.describe_keywords.describe_keywords import (
        DescribeKeywordsError, describe_keywords)

    try:
        help_text = describe_keywords(module=held.body.MODULE, keyword=held.name)["entry"]["help"]
    except DescribeKeywordsError:
        return ""
    return " ".join(str(help_text).split())
