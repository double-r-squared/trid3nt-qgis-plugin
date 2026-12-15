"""A model declaration whose template will be resolved when planned."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Mapping

from trid3nt.assist.selection import candidates
from trid3nt.assist.source import Source, _bytes, _model_conflict
from trid3nt.errors import DeclarationError

from .model import Form, Result, _Body

if TYPE_CHECKING:
    from .case import Case


class PendingModel:
    """Accept declaration assignments pending the selected template's input types."""

    def __init__(self, case: Case, query: str, values: dict[str, Any]) -> None:
        self._case = case
        self._selection = None
        self._intent = query
        self._path = case.root / "case.py"
        self._original = _bytes(self._path)
        self._values = values

    def pick(self, rank: int | str) -> "PendingModel":
        from sys import _getframe
        from trid3nt.assist.selection import at_site
        from trid3nt.inputs.chain import call_site

        self._selection = at_site(rank, call_site(_getframe(1)))
        return self

    def __setitem__(self, name: str, value: Any) -> None:
        self._values[name] = value

    def __getitem__(self, name: str) -> Any:
        return self._values[name]

    def __setattr__(self, name: str, value: Any) -> None:
        if name.startswith("_"):
            object.__setattr__(self, name, value)
        else:
            self[name] = value

    def __getattr__(self, name: str) -> Any:
        if name.startswith("_"):
            raise AttributeError(name)
        if name in self._values:
            return self._values[name]
        return _Body(self, name)

    def run(self, *, plan: bool = False, settings: Mapping[str, Any] | None = None) -> Result:
        from .runner import blocking

        return blocking(lambda: self._run(plan, settings))

    async def _run(self, plan, settings) -> Result:
        try:
            if self._original is None:
                raise DeclarationError("State the template choice in case.py.", error_code="CASE_CHOICE_SPAN")
            if _bytes(self._path) != self._original:
                raise DeclarationError("case.py changed before template selection.", error_code="CASE_SCRIPT_CHANGED")
            source = Source(self._path, self._original, self._original)
            model = self.expanded_model(source)
        except DeclarationError as error:
            refusal = (error.error_code, str(error))
            return Result(form=Form({}, False, refusal=refusal), code=refusal[0], sentence=refusal[1])
        return await model._run(plan=plan, settings=settings, source=source)

    def expanded_model(self, source: Source, *, expected: str | None = None, offered=None):
        if not isinstance(self._intent, str):
            raise DeclarationError("State the template intent as text.", error_code="CASE_CHOICE_INTENT")
        found = offered if offered is not None else candidates("template", self._intent)
        from trid3nt.entry_rows import MESH_TEMPLATES

        found = [entry for entry in found if entry.name not in MESH_TEMPLATES]
        if self._selection is None:
            raise DeclarationError("Choose a template with pick(k).", error_code="CASE_CHOICE_RANK")
        picked = self._selection.choose(found)
        if expected is not None and expected != picked.name:
            _model_conflict()
        source.expand_template(self._selection, picked, self._selection.position(found, picked), len(found), self._intent)
        model = source.model(picked.name)
        absent = [row.name for row in model._workflow.inputs
                  if row.required and row.name not in model._stated and row.name not in model._keywords]
        if absent:
            already_written = source.assignments()
            source.insert([f"m.{name} = ..." for name in absent if name not in already_written])
            model = source.model(picked.name)
        return model
