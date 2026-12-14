"""Evaluate the declared data links once per fill and verify their replay."""

from __future__ import annotations

import inspect
import json
import sys
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import asdict, replace
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Any, Iterable, Iterator, Mapping

from trid3nt.assist.selection import Choice
from trid3nt.errors import DeclarationError
from trid3nt.inputs.chain import DeclarationRegion, Link
from trid3nt.inputs.coverage import CoverageScope, acknowledge_coverage
from trid3nt.inputs.link_values import pipe_value
from trid3nt.settings import setting
from trid3nt.workspace.link_lock import Values, digest, graphs
from trid3nt.workspace.lock import canonical, request_key

_ACTIVE: ContextVar[Chains | None] = ContextVar("trid3nt_data_chains", default=None)


def current() -> Chains | None:
    return _ACTIVE.get()


@contextmanager
def bound(chains: Chains) -> Iterator[None]:
    token = _ACTIVE.set(chains)
    try:
        yield
    finally:
        _ACTIVE.reset(token)


def _function(fn: Any) -> tuple[dict[str, Any], bool]:
    module = getattr(fn, "__module__", type(fn).__module__)
    if module in {"__main__", "<run_path>"} and Path(getattr(getattr(fn, "__code__", None),
                                                          "co_filename", "")).name == "case.py":
        module = "case.py"
    identity = f"{module}:{getattr(fn, '__qualname__', type(fn).__qualname__)}"
    if module.startswith("trid3nt.routines."):
        path = inspect.getsourcefile(fn)
        if path is not None:
            return {"identity": identity, "name": module.rsplit(".", 1)[-1],
                    "version": digest(Path(path).read_bytes())}, True
    try:
        source = inspect.getsource(fn)
        variables = inspect.getclosurevars(fn)
    except (OSError, TypeError):
        return {"identity": identity}, False
    return {"identity": identity, "source": digest(source)}, not (variables.nonlocals or variables.globals)


def _versions(libraries: tuple[str, ...]) -> dict[str, str]:
    held = {"python": sys.version.split()[0]}
    for library in sorted(set(libraries)):
        try:
            held[library] = version(library)
        except PackageNotFoundError as exc:
            raise DeclarationError("A declared pipe library is unavailable.", error_code="CHAIN_LIBRARY_MISSING") from exc
    return held


def _map_arguments(value: Any, map_link: Any) -> Any:
    if isinstance(value, Link):
        return map_link(value)
    if isinstance(value, Mapping):
        return {key: _map_arguments(item, map_link) for key, item in value.items()}
    if isinstance(value, tuple):
        return tuple(_map_arguments(item, map_link) for item in value)
    if isinstance(value, list):
        return [_map_arguments(item, map_link) for item in value]
    return value


def _read_inputs(value: Any, run: Mapping[str, Any]) -> Any:
    """``value`` with every named model input read off the run, as the point or number it states."""
    from trid3nt.inputs.chain import ModelInput
    from trid3nt.inputs.point import lonlat_of

    if isinstance(value, ModelInput):
        stated = run.get(value.name)
        if stated is None:
            raise DeclarationError(f"A link argument names the input {value.name!r}, which the run does not state.",
                                   error_code="CHAIN_INPUT_UNSTATED")
        found = lonlat_of(stated)
        return list(found) if found is not None else stated
    if isinstance(value, Mapping):
        return {key: _read_inputs(item, run) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return type(value)(_read_inputs(item, run) for item in value)
    return value


def _dependencies(value: Any) -> list[Link]:
    nodes: list[Link] = []
    _map_arguments(value, nodes.append)
    return nodes


def _canonical_args(value: Any) -> Any:
    from trid3nt.inputs.chain import ModelInput

    if isinstance(value, ModelInput):
        return {"$input": value.name}
    if isinstance(value, tuple):
        return {"$tuple": [_canonical_args(item) for item in value]}
    if isinstance(value, list):
        return [_canonical_args(item) for item in value]
    if isinstance(value, Mapping):
        return {key: _canonical_args(item) for key, item in value.items()}
    return value


def declaration(slots: Mapping[str, Link]) -> dict[str, Any]:
    from trid3nt.inputs.input import Input

    def declared(value: Any) -> Any:
        if isinstance(value, (Input, DeclarationRegion)):
            return {"declaration": value.name}
        if isinstance(value, Mapping):
            return {key: declared(item) for key, item in value.items()}
        return value

    addresses, aliases = _addresses(slots)
    return {address: {"kind": link.kind,
                      "parent": addresses[link.parent] if isinstance(link.parent, Link) else declared(link.head.options),
                      "call": ({"rank": link.action.argument, "query": link.choice_query}
                               if isinstance(link.action, Choice)
                               else _function(link.action)[0] if callable(link.action) else link.action),
                      "args": _canonical_args(_map_arguments(link.args, lambda node: {"link": addresses[node]})),
                      "form": f"{link.form.__module__}:{link.form.__name__}" if link.form else None,
                      "to": str(link.to) if link.to is not None else None, "libraries": link.libraries,
                      "addresses": aliases[link]}
            for link, address in addresses.items()}


def _addresses(slots: Mapping[str, Link]) -> tuple[dict[Link, str], dict[Link, list[str]]]:
    addresses: dict[Link, str] = {}
    aliases: dict[Link, list[str]] = {}
    local: dict[Link, str] = {}
    visiting: set[Link] = set()

    def visit(node: Link, address: str) -> None:
        if node in visiting:
            raise DeclarationError(f"{address}: CHAIN_CYCLE.", error_code="CHAIN_CYCLE")
        if node in local:
            return
        visiting.add(node)
        if isinstance(node.parent, Link):
            visit(node.parent, address)
        for name, value in sorted(node.args.items()):
            for index, link in enumerate(_dependencies(value)):
                visit(link, f"{address}.{node.kind}.args.{name}[{index}]")
        depth = 1 + sum(key.startswith(f"{address}.{node.kind}.") for key in local.values())
        local[node] = scoped = f"{address}.{node.kind}.{depth}"
        addresses.setdefault(node, scoped)
        aliases.setdefault(node, []).append(scoped)
        visiting.remove(node)

    for name, link in sorted(slots.items()):
        local.clear()
        visit(link, name)
    return addresses, aliases


#: The run key a find's own window is held under, read as the run's moment.
_OWN_WINDOW = "@window"


async def _scope(env: Any, options: Mapping[str, Any]) -> tuple[Any, list[float] | None, tuple[float, float] | None]:
    """The run a find is asked in and the place it states: its own window over the run's moment, its own place (else
    the case's area where the run states none) as a box and the point it is ranked against. A point is no box."""
    from trid3nt.assist.place import _is_pair, _place, window_of
    from trid3nt.inputs.instant import instant_or_none

    stated = options.get("place")
    place = stated if stated is not None else getattr(env, "area", None)
    box = point = None
    if place is not None:
        found, lon, lat = await _place(place)
        point = None if lon is None else (lon, lat)
        box = None if _is_pair(place) else found
    if env is not None and options.get("window") is not None:
        opens, until = window_of(options["window"])
        opened, closed = instant_or_none(opens), instant_or_none(until)
        env = replace(env, run={**env.run, _OWN_WINDOW: opens or None}, moment=_OWN_WINDOW,
                      window_s=None if opened is None or closed is None else (closed - opened).total_seconds())
    return env, box, point


def _asked(head: Any, options: Mapping[str, Any], point: tuple[float, float] | None) -> Any:
    """``head`` ranked and asked at the point and the moment the find states itself."""
    from types import MappingProxyType

    if point is None and options.get("window") is None:
        return head
    told = dict(head.coercion)
    if point is not None:
        told["near"] = point
    if options.get("window") is not None:
        told.pop("when", None)
    return replace(head, coercion=MappingProxyType(told))


def _destination(decl: Any):
    from trid3nt.assist.ports import Port

    geometry = decl.geometry or getattr(decl.slot, "geometry", None)
    vector = geometry in {"point", "polyline", "polygon"}
    form = "vector" if vector else "raster" if geometry == "raster" else "unknown"
    return Port(form, geometry if vector else None, frozenset(getattr(decl.slot, "classes", ()) or ()))


def _is_qgis(node: Link) -> bool:
    """A pipe whose step is named by a QGIS Processing id."""
    return node.kind == "pipe" and isinstance(node.action, str)


def _upstream_port(node: Link, source: str):
    from trid3nt.assist.connections import link_port
    from trid3nt.assist.inventory import source_port

    return source_port(source, node.head.options.get("data_class", "")) if source else link_port(node.parent)


def _operations(decl: Any, node: Link, source: str, *, terminal: bool) -> list[Any]:
    """The routine and QGIS nodes that take the link's upstream and, at a slot, give what it declares."""
    from trid3nt.assist.connections import Need, candidates, rank

    need = Need(_destination(decl) if terminal and not node.choice_query else None, _upstream_port(node, source))
    found = [chain for chain in candidates(need)
             if len(chain) == 1 and chain[0].library in ("routine", "qgis")]
    if node.choice_query:
        from trid3nt.assist.search import search
        from trid3nt.entries import CATALOGS

        by_name = {chain[0].id: chain[0] for chain in found}
        rows = search("algorithms", node.choice_query, context={"on": need.have}, limit=sum(len(CATALOGS[kind]) for kind in ("routine", "qgis")))
        return [by_name[row["name"]] for row in rows if row["name"] in by_name]
    return [chain[0] for chain in rank(need, found)]


def operation_gaps(step: Any, stated: Iterable[str]) -> tuple[str, ...]:
    """The arguments ``step`` requires beyond the value it is piped that ``stated`` does not hold."""
    stated = set(stated)
    return (tuple(port.name for port in step.inputs[1:] if port.name not in stated)
            + tuple(name for name in step.facts.get("required", ()) if name not in stated))


def _select_operation(decl: Any, node: Link, source: str, *, terminal: bool) -> None:
    from trid3nt.assist.selection import Candidate, ExpandLink, operation_settings
    from trid3nt.entries import CATALOGS

    entries = [Candidate(step.id, (CATALOGS[step.library][step.id].fn.__doc__ or step.id).strip().partition("\n")[0])
               for step in _operations(decl, node, source, terminal=terminal)]
    winner = node.action.choose(entries)
    chosen = next(step for step in _operations(decl, node, source, terminal=terminal) if step.id == winner.name)
    missing = operation_gaps(chosen, node.args)
    settings = operation_settings(winner.name, node.args.keys())
    raise ExpandLink(node, winner, node.action.position(entries, winner), len(entries), missing, settings)


class Chains:
    """A fill's pending graph, addressed by input and keyed by semantic digest."""

    def __init__(self, lock: Any, model: str, slots: Mapping[str, Link],
                 evidence: Mapping[str, Any], scratch: Path, *,
                 choices: Mapping[str, tuple[int, int]] | None = None, workflow: Any = None) -> None:
        self.model = model
        self.workflow = workflow
        self.slots = dict(slots)
        self.addresses, self.aliases = _addresses(slots)
        self.old = graphs(lock.data).get(model, {})
        self.rows: dict[str, Any] = {}
        self.values = Values(lock, scratch)
        self.evidence = evidence
        self.choices = choices if choices is not None else {}
        self.coverage: dict[str, Any] = {}
        self._retention: int | None = None
        self.prior = {row["semantic"]: row for row in self.old.get("links", {}).values() if row["cacheable"]}
        self.previous = {alias: row for row in self.old.get("links", {}).values() for alias in row["addresses"]}

    def record(self, carry: bool = False) -> dict[str, Any]:
        """The graph the fill built; with ``carry`` it keeps the pinned rows of the addresses this fill did not reach,
        which a fill that refused part-way leaves for the replay."""
        held = {address: row for address, row in self.old.get("links", {}).items()
                if address in set(self.addresses.values())} if carry else {}
        return json.loads(canonical({"slots": {name: self.addresses[node] for name, node in self.slots.items()},
                                     "links": {**held, **self.rows}, "stated": self.evidence,
                                     "coverage": self.coverage}))

    def covered(self, name: str, coverage: Any) -> None:
        if coverage is not None:
            self.coverage[name] = {"observation": asdict(coverage), "terminal": self.addresses[self.slots[name]]}

    def coverage_pending(self, state: Any) -> bool:
        return (not state.ready and set(self.addresses.values()) <= self.rows.keys()
                and any(report.shortfall is not None and report.shortfall.repairs
                        and state.inputs[name].code == report.shortfall.code
                        for name, report in state.coverage.items() if name in self.slots))

    async def repair_datum(self, env: Any, refused: Exception) -> None:
        from . import fill
        from trid3nt.assist.codegen import DatumFix
        from trid3nt.inputs.review import gate_input_review
        from trid3nt.inputs.vertical_datum import datum_of
        from trid3nt_contracts.payload_warning import ParamOption, ParamSheet, ParamSheetRow

        if getattr(refused, 'remedies', ()) != ('to_datum',):
            return
        source = getattr(refused, 'datum_source', None)
        target = getattr(refused, 'datum_frame', None)
        if source is None or not target:
            return
        for name, node in self.slots.items():
            if env.run.get(name) is not source:
                continue
            datum = datum_of(source)
            sheet = ParamSheet(workflow=self.model, title='Choose a datum move', rows=[
                ParamSheetRow(name='datum_move', value='1',
                              options=[ParamOption(value='1', label=f'1. Move {datum} to {target}')],
                              desc='Align this surface to the run frame.')])
            decision = await gate_input_review(tool_name=self.model, entries=[],
                                               params={'datum_move': '1'}, param_sheet=sheet)
            if decision.proceed and decision.params.get('datum_move') == '1':
                raise DatumFix(node, f'slot:{name}', target, await fill._question_seed(env)) from refused
            return

    def coverage_scope(self, slot: str, region: Mapping[str, Any], frame: str | None) -> tuple[CoverageScope, Mapping[str, Any]]:
        link = self.slots[slot]
        acknowledgement = link.args if link.action is acknowledge_coverage else {}
        if acknowledgement:
            link = link.parent
        address = self.addresses[link]
        row = self.rows[address]
        revision = digest([slot, address, row["output"], region, frame])
        return CoverageScope(slot, address, row["output"], revision, region, frame), acknowledgement

    async def resolve(self, env: Any, row: Any, node: Link) -> Any:
        from . import fill

        stored = await self._evaluate(env, row, node)
        link = node
        while link.kind != "fetch" and isinstance(link.parent, Link):
            link = link.parent
        if link.kind == "fetch":
            fill._chain_feedback(env, row, self.rows[self.addresses[link]])
        value = self.values.decode(stored, slot=True)
        return node.form(value) if node.form is not None else value

    async def _evaluate(self, env: Any, decl: Any, node: Link) -> dict[str, Any]:
        from . import fill
        from trid3nt.inputs.run_notes import journal_note

        address = self.addresses[node]
        if address in self.rows:
            return self.rows[address]
        if self._retention is None:
            self._retention = int(setting("RETENTION"))
        parents = ([node.parent] if isinstance(node.parent, Link) else []) + _dependencies(node.args)
        if node.kind == "pipe" and isinstance(node.action, (Choice, str)):
            source = ""
            if isinstance(node.parent, Link) and isinstance(node.parent.action, Choice):
                parent = await self._evaluate(env, decl, node.parent)
                source = parent.get("source", "")
            if isinstance(node.action, Choice):
                _select_operation(decl, node, source, terminal=self.slots.get(decl.name) is node)
        step = self._qgis_step(decl, node, source) if _is_qgis(node) else None
        upstream = {link: await self._evaluate(env, decl, link) for link in dict.fromkeys(parents)}
        from trid3nt.inputs.aquifer import _pair, _pair_surfaces
        pairing = node.kind == "pipe" and node.action in (_pair, _pair_surfaces)
        stated = _read_inputs(node.args, env.run if env is not None else {})
        args = _map_arguments(stated, lambda link: {"digest": upstream[link]["output"]})
        options = _map_arguments(stated, lambda link: self.values.decode(upstream[link], slot=pairing))
        from trid3nt.routines.to_datum import to_datum

        if node.kind == "pipe" and node.action is to_datum and options.get("target") == "run":
            args["target"] = options["target"] = fill._frame(env)
        old = next((self.previous[key] for key in self.aliases[node] if key in self.previous), {})
        if node.kind == "pipe" and node.action is to_datum and options.get("offset") is None:
            source = self.values.decode(upstream[node.parent], slot=True)
            offset = await fill._measured_offset(env, address.replace('.', '_'), source, options.get('target'),
                                                 at=options.get('at'), recorded=(old.get("args") or {}).get("offset"))
            if offset is not None:
                # The measured offset is an argument of the link, so the lock holds it and a replay measures nothing.
                args['offset'] = options['offset'] = offset
        external: dict[str, Any] = {}
        cacheable = True
        call: Any = node.kind
        libraries = node.libraries
        if node.kind == "find":
            head = node.search(decl)
            placed = node.head.options.get("at")
            if isinstance(placed, str) and (placed in env.run or placed in env.data) \
                    and await fill.read(env, placed) is None:
                raise fill._waiting(f"{decl.name} is found at {placed!r}, which the run does not state yet.", (placed,))
            env, placed_box, point = await _scope(env, node.head.options)
            head = _asked(head, node.head.options, point)
            region = node.head.options.get('region')
            if region is not None and node.head.options.get("place") is not None:
                raise DeclarationError("A link states a region or a place, not both.", error_code="CHAIN_REGION_INVALID")
            if region is not None:
                from trid3nt.inputs.input import Input
                from trid3nt.inputs.extent import as_bbox

                if (not isinstance(region, (Input, DeclarationRegion)) or not region.name
                        or region.name not in env.data or region.name == decl.name):
                    raise DeclarationError('A link region must name a model declaration.', error_code='CHAIN_REGION_INVALID')
                bounds = as_bbox(await fill.read(env, region.name))
                if bounds is None:
                    raise DeclarationError(f'{region.name} does not state a region.', error_code='CHAIN_REGION_INVALID')
                if self.workflow is not None:
                    bounds = self.workflow.source_region(decl.name, bounds, env.run)
            else:
                bounds = placed_box
            question = {k: ({'declaration': v.name} if k == 'region' else v)
                        for k, v in node.head.options.items()}
            args = {"question": question, "context": await fill._chain_context(env, head)}
            if bounds is not None:
                args['context']['bbox'] = list(bounds)
        elif node.kind == "fetch":
            head = node.search(decl)
            env, placed_box, point = await _scope(env, node.head.options)
            head = _asked(head, node.head.options, point)
            if isinstance(node.action, Choice):
                await fill._select_source(env, head, node, options)
                raise AssertionError("source selection must expand")
            else:
                if not node.action:
                    missing = Choice(0, node.site or ("case.py", 1))
                    await fill._select_source(env, head, replace(node, action=missing), options)
                    raise AssertionError("missing source choice must refuse")
                pinned = str(node.action)
            question = upstream[node.parent]["semantic"]
            unchanged = old.get("question") == question and old.get("args") == json.loads(canonical(args))
            region = (upstream[node.parent]['args']['context'].get('bbox') if node.head.options.get('region') is not None
                      else placed_box)
            external = await fill._chain_request(env, head, pinned, options, old, unchanged=unchanged, region=region)
            if address in self.choices:
                external["rank"], external["count"] = self.choices[address]
            external["question"] = question
            call = external["source"]
        elif step is not None:
            pin = step.facts["provider_version"]
            call = {"name": node.action, "provider_version": pin, "output": step.output.name}
            if old.get("call", {}).get("provider_version") not in {None, pin}:
                raise DeclarationError(f"{node.action} needs its pinned Processing provider version.",
                                       error_code="QGIS_PROVIDER_CHANGED")
        else:
            call, cacheable = _function(node.action)
            libraries += ("geopandas", "pandas", "pyarrow", "rioxarray", "rasterio", "xarray")
            try:
                signature = inspect.signature(node.action)
                effective = signature.bind(object(), **args)
                effective.apply_defaults()
                args = dict(list(effective.arguments.items())[1:])
            except ValueError:
                pass
            except TypeError as exc:
                raise DeclarationError(f"{address}: CHAIN_ARGUMENTS.", error_code="CHAIN_ARGUMENTS") from exc
        versions = _versions(libraries)
        if node.kind == "pipe":
            args = _canonical_args(args)
        semantic = digest({"kind": node.kind, "call": call, "args": args, "versions": versions,
                           "upstream": [[row["semantic"], row["output"]] for row in upstream.values()],
                           **{key: external[key] for key in ("request", "source_version") if key in external}})
        prior = self.prior.get(semantic) if cacheable else None
        if node.kind == "fetch" and not old:
            prior = None
        if not cacheable:
            journal_note(f"CHAIN_VOLATILE: {self.model}.{address} runs on every fill.")
        if node.action is acknowledge_coverage:
            parent = upstream[node.parent]
            stored = {key: parent[key] for key in ("format", "envelope", "objects", "primary", "output")}
        elif prior is not None and self.values.restored(prior, f"{self.model}.{address}"):
            stored = {key: prior[key] for key in ("format", "envelope", "objects", "primary", "output")}
        else:
            if node.kind == "find":
                value = args
            elif node.kind == "fetch":
                source, request = external["source"], external["request"]
                lock = self.values.lock
                pin = lock.data["fetched"].get(request_key(source, request)) if not old else None
                if pin is not None and all(lock.local(path).is_file() for path in (pin["uri"], *pin["files"])):
                    value = lock._replayed(pin, lambda: None)
                else:
                    value = await fill._chain_fetch(env, head, source, request)
                    if pin is not None:
                        value = lock._replayed(pin, lambda: value)
            elif step is not None:
                from trid3nt.qgis import piped

                value = await piped(node.action, self.values.decode(upstream[node.parent]), options)
            else:
                parent = upstream[node.parent]
                value = self.values.decode(parent, slot=pairing)
                if "name" not in call and not pairing:
                    kind = parent["format"]
                    value = pipe_value(value, kind, self.values.scratch, parent.get("members"))
                fn = node.action
                try:
                    value = await fill.call(lambda **kw: fn(value, **kw), options, f"{self.model}.{address}")
                except Exception as refused:
                    from trid3nt.inputs.vertical_datum import datum_of, one_frame
                    from trid3nt.routines.merge_surfaces import merge_surfaces

                    cause = getattr(refused, 'cause', refused)
                    if ((getattr(refused, 'error_code', '') == 'MERGE_DATUMS_DIFFER'
                         or getattr(cause, 'remedies', ()) == ('to_datum',))
                            and fn is merge_surfaces
                            and (self.values.root / 'case.py').is_file()):
                        from trid3nt.assist.codegen import DatumFix

                        target = fill._frame(env)
                        candidates = [('parent', node.parent, value), ('other', node.args.get('other'), options.get('other'))]
                        for branch, link, layer in candidates:
                            datum = datum_of(layer)
                            if isinstance(link, Link) and datum and not one_frame([datum, target]):
                                from trid3nt.inputs.review import gate_input_review
                                from trid3nt_contracts.payload_warning import ParamOption, ParamSheet, ParamSheetRow

                                sheet = ParamSheet(workflow=self.model, title='Choose a datum move', rows=[
                                    ParamSheetRow(name='datum_move', value='1',
                                                  options=[ParamOption(value='1', label=f'1. Move {datum} to {target}')],
                                                  desc='Align this surface before merging.')])
                                decision = await gate_input_review(tool_name=self.model, entries=[],
                                                                   params={'datum_move': '1'}, param_sheet=sheet)
                                if not decision.proceed or decision.params.get('datum_move') != '1':
                                    raise refused
                                raise DatumFix(node, branch, target, await fill._question_seed(env)) from refused
                    if getattr(refused, "retryable", False):
                        from trid3nt.assist.codegen import fix_link

                        fixed = fix_link(self.values.lock.root, node, refused)
                        if fixed is not None:
                            raise fixed from refused
                    raise
            stored = self.values.encode(value, derived=node.kind == "pipe")
            if external.get("members") and isinstance(value, Mapping):
                stored["format"] = "series"
            if prior is not None and stored["output"] != prior["output"]:
                raise DeclarationError(f"{self.model}.{address}: DIGEST_MISMATCH.", error_code="DIGEST_MISMATCH")
        self.values.materialize(stored, keep=self._retention == 2 or node.kind == "fetch" and self._retention == 1,
                                to=node.to, address=address)
        stored.update(kind=node.kind, call=call, args=args, semantic=semantic, versions=versions,
                      upstream=[self.addresses[link] for link in upstream], cacheable=cacheable,
                      addresses=self.aliases[node], status="applied", **external)
        self.rows[address] = stored
        return stored

    def _qgis_step(self, decl: Any, node: Link, source: str) -> Any:
        """The inventory node a pipe names by its Processing id, once its upstream, its slot and its arguments fit it."""
        from trid3nt.assist.connections import link_port
        from trid3nt.assist.inventory import node as inventory_node
        from trid3nt.assist.ports import satisfies

        step = inventory_node(node.action, "qgis")
        if step is None:
            raise DeclarationError(f"{node.action} is no algorithm of this machine's QGIS registry.",
                                   error_code="QGIS_LINK_UNVERIFIED")
        if not step.available:
            raise DeclarationError(f"{node.action} cannot run here: {step.why_not}.",
                                   error_code="QGIS_ALGORITHM_UNAVAILABLE")
        terminal = self.slots.get(decl.name) is node
        if step.primary is None or step not in _operations(decl, node, source, terminal=terminal):
            raise DeclarationError(f"{node.action} cannot bind the declared input or output kind.",
                                   error_code="QGIS_LINK_KIND")
        wanted = {port.name for port in step.inputs[1:]} | set(step.facts["required"])
        if not wanted <= node.args.keys() or not all(
                isinstance(node.args[port.name], Link) and satisfies(link_port(node.args[port.name]), port)
                for port in step.inputs[1:]):
            raise DeclarationError(f"{node.action} needs its declared Processing arguments.",
                                   error_code="QGIS_LINK_ARGUMENTS")
        return step
