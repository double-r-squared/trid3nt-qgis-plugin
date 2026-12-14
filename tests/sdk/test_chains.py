"""SYNTHETIC OFFLINE VERIFICATION of the SDK chain and its lock."""

import asyncio
import runpy
from pathlib import Path

import pytest

from trid3nt import case, find
from trid3nt.runtime import fill
from trid3nt.runtime.workflow import Workflow
from trid3nt.settings import bind_run, reset_run
from trid3nt.workspace.lock import Lock

_TEMPLATE = "telemac_dye_release"
_VALUES = dict(
    release=[-122.669784, 45.518485], spill_duration_s=300, event_time="2025-04-01T00:00:00Z",
    mesh_resolution_m=40, DURATION=1800, discharge=56.6, level=0,
    domain=[[-122.6769, 45.5153], [-122.6615, 45.5153], [-122.6615, 45.5198], [-122.6769, 45.5198]],
)


def _depth(value, *, offset=0):
    return value["depth"] + offset


def _replace_depth(value, *, offset=0):
    value["depth"] += offset
    return value["depth"]


def _linked_offset(value, *, other):
    return value["depth"] + other


def _graph(c):
    return Lock(c.root).data["chains"]["models"][_TEMPLATE]


def _row(c, kind):
    return next(row for row in _graph(c)["links"].values() if row["kind"] == kind)


@pytest.fixture
def model(monkeypatch, tmp_path):
    from trid3nt.engines.telemac.workflow import TelemacWorkflow

    monkeypatch.setattr(TelemacWorkflow, "prepare", Workflow.prepare)
    return case(tmp_path / "chain").model('telemac_dye_release', **_VALUES)


@pytest.fixture
def fetched(monkeypatch):
    calls = []

    async def fetch(_env, _decl, source, request):
        calls.append((source, dict(request)))
        return {"depth": 4}

    monkeypatch.setattr(fill, "_chain_fetch", fetch)
    return calls


def _find(source="usgs.three_dep.one_3_arcsec", **request):
    return find("terrain").fetch(source, **request)


@pytest.mark.parametrize("unchanged", [False, True])
def test_an_unavailable_named_source_refuses_before_discovery(model, fetched, monkeypatch, unchanged):
    def discover():
        pytest.fail("A named unavailable source must refuse before ranking candidates.")

    monkeypatch.setattr(fill, "sources_with_coverage", discover)
    old = {"source": "fetch_removed_source"} if unchanged else {}
    with pytest.raises(fill.StepFailedError) as refused:
        asyncio.run(fill._chain_request(None, None, "fetch_removed_source", {}, old, unchanged=unchanged))
    assert refused.value.error_code == "CHAIN_SOURCE_UNAVAILABLE"
    assert "fetch_removed_source" in str(refused.value)
    assert not fetched


def test_a_named_source_outside_its_coverage_keeps_its_refusal(monkeypatch):
    from trid3nt.errors import DeclarationError
    from trid3nt.runtime.match import Need

    async def need(*args, **kwargs):
        return Need("bed", "terrain", lon=-63.0, lat=-79.0)

    def discover():
        pytest.fail("The explicit name must not be replaced by another source.")

    monkeypatch.setattr(fill, "_need", need)
    monkeypatch.setattr(fill, "sources_with_coverage", discover)
    row = type("Row", (), {"data_class": "terrain", "name": "bed"})()
    with pytest.raises(DeclarationError) as refused:
        asyncio.run(fill._chain_request(None, row, "usgs.three_dep.one_3_arcsec", {}, {}, unchanged=False))
    assert refused.value.error_code == "DATA_NEED_UNMATCHED"
    assert "usgs.three_dep.one_3_arcsec" in str(refused.value)


@pytest.mark.parametrize(("ordinal", "required"), [("1", False), ("1", True)])
def test_fetch_selection_expands_before_calling_the_selected_source(model, monkeypatch, ordinal, required):
    from trid3nt_contracts.source_spec import ParamSpec
    from trid3nt.sources._router.registration import _SPEC_REGISTRY, get_spec

    path = model._case.root / "case.py"
    script = (
        "from pathlib import Path\n"
        "from trid3nt import case, find\n"
        "c = case(Path(__file__).parent)\n"
        f"m = c.model({_TEMPLATE!r}, **{_VALUES!r})\n"
        f"m.bed = find('terrain').fetch({ordinal})  # keep this note\n"
    )
    spec = get_spec("usgs.three_dep.one_3_arcsec")
    if required:
        spec = spec.model_copy(update={"params": {**spec.params, "sample": ParamSpec(type="int", required=True)}})
        monkeypatch.setitem(_SPEC_REGISTRY, "usgs.three_dep.one_3_arcsec", spec)
    rows = [("usgs.three_dep.one_3_arcsec", row) for row in spec.coverage]
    monkeypatch.setattr(fill, "sources_with_coverage", lambda: rows)
    fetched = []

    async def fetch(_env, _decl, source, request):
        assert "fetch('usgs.three_dep.one_3_arcsec')" in path.read_text()
        fetched.append(source)
        return 4.0

    monkeypatch.setattr(fill, "_chain_fetch", fetch)
    path.write_text(script)
    namespace = {"__file__": str(path)}
    exec(compile(script, str(path), "exec"), namespace)
    planned = namespace["m"].run(plan=True)
    if required:
        assert planned.code == "CASE_VALUE_REQUIRED", planned
        assert "fetch('usgs.three_dep.one_3_arcsec', sample=...)" in path.read_text()
        assert fetched == []
    else:
        assert planned.form.ready, planned
        assert fetched == ["usgs.three_dep.one_3_arcsec"]
    assert "# keep this note" in path.read_text()
    assert "# rank 1 of 1:" in path.read_text()


def test_two_choices_expand_before_fetch_and_freeze_operation_settings(model, monkeypatch):
    from trid3nt.sources._router.registration import get_spec

    from trid3nt.assist.connections import Need, candidates
    from trid3nt.assist.inventory import source_port
    from trid3nt.assist.ports import Port

    bed = Port("unknown", None, frozenset({"bathymetry", "terrain", "channel survey"}))
    from trid3nt import search

    port = source_port("usgs.three_dep.one_3_arcsec", "terrain")
    allowed = {chain[0].id for chain in candidates(Need(None, port)) if len(chain) == 1}
    offered = [row["name"] for row in search("algorithms", "interpolate", context={"on": port}, limit=10000)
               if row["name"] in allowed]
    rank = offered.index("interpolate_surface") + 1
    path = model._case.root / "case.py"
    script = (
        "from pathlib import Path\n"
        "from trid3nt import case, find\n"
        "c = case(Path(__file__).parent)\n"
        f"m = c.model({_TEMPLATE!r}, **{_VALUES!r})\n"
        f"m.bed = find('terrain').fetch(1).find('interpolate').pipe({rank})  # keep this note\n"
    )
    rows = [("usgs.three_dep.one_3_arcsec", row) for row in get_spec("usgs.three_dep.one_3_arcsec").coverage]
    monkeypatch.setattr(fill, "sources_with_coverage", lambda: rows)
    fetched, applied = [], []
    call = fill.call

    async def fetch(_env, _decl, source, request):
        assert "fetch('usgs.three_dep.one_3_arcsec').pipe(_trid3nt_interpolate_surface" in path.read_text()
        fetched.append(source)
        return 4.0

    async def apply(fn, kwargs, label):
        if ".pipe." in label:
            applied.append(kwargs)
            return 5.0
        return await call(fn, kwargs, label)

    monkeypatch.setattr(fill, "_chain_fetch", fetch)
    monkeypatch.setattr(fill, "call", apply)
    path.write_text(script)
    namespace = {"__file__": str(path)}
    exec(compile(script, str(path), "exec"), namespace)
    planned = namespace["m"].run(plan=True, settings={"FILL_MAX_DISTANCE": 17})
    assert planned.form.ready, planned
    assert fetched == ["usgs.three_dep.one_3_arcsec"]
    assert applied[0]["max_distance"] == 17
    assert "max_distance=17  # from settings: FILL_MAX_DISTANCE" in path.read_text()
    assert "# keep this note" in path.read_text()
    assert f"# rank {rank} of {len(offered)}:" in path.read_text()
    explicit = path.read_bytes()
    replay = {"__file__": str(path)}
    exec(compile(explicit, str(path), "exec"), replay)
    assert replay["m"].run(plan=True, settings={"FILL_MAX_DISTANCE": 99}).form.ready
    assert path.read_bytes() == explicit


def test_case_fill_records_the_link_and_reuses_its_kept_result(model, fetched):
    model.bed = find("terrain").fetch("usgs.three_dep.one_3_arcsec", source="3dep").pipe(_depth, to=Path("bed.json"))
    assert model.run(plan=True).form.ready
    assert model.run(plan=True).form.ready
    assert len(fetched) == 1
    graph = _graph(model._case)
    row = graph["links"][graph["slots"]["bed"]]
    assert row["files"] == {"bed.json": row["output"]}
    assert graph["stated"]["level"]["file"] == Path(__file__).name
    assert {"file", "line", "value"} == graph["stated"]["level"].keys()
    assert "bed" not in graph["coverage"]


def test_shared_fetch_is_once_and_edits_only_recompute_descendants(model, fetched, monkeypatch):
    operations = []
    call = fill.call

    async def count(fn, kwargs, label):
        if ".pipe." in label:
            operations.append(label)
        return await call(fn, kwargs, label)

    monkeypatch.setattr(fill, "call", count)
    model.bed = (shared := _find()).pipe(_replace_depth, offset=1)
    model.level = shared.pipe(_depth)
    token = bind_run({"RETENTION": 2})
    try:
        form = model.run(plan=True).form
        assert form.ready, form
        assert form["bed"].value.depth_m == 5 and form["level"].value.value == 4
        assert len(fetched) == 1 and len(operations) == 2
        graph = _graph(model._case)
        assert graph["links"][graph["slots"]["bed"]]["upstream"] == graph["links"][graph["slots"]["level"]]["upstream"]
        operations.clear()
        assert model.run(plan=True).form.ready and not operations
        model.bed = shared.pipe(_replace_depth, offset=2)
        assert model.run(plan=True).form.ready and operations == [f"{_TEMPLATE}.bed.pipe.1"]
        operations.clear()
        model.bed = shared.pipe(_depth, offset=2)
        assert model.run(plan=True).form.ready and operations == [f"{_TEMPLATE}.bed.pipe.1"]
        assert len(fetched) == 1
    finally:
        reset_run(token)


def test_request_edits_keep_the_named_source_after_its_fetch_record_is_cleared(model, fetched, monkeypatch):
    c = model._case
    discovery = fill.sources_with_coverage
    available = discovery()
    monkeypatch.setattr(fill, "sources_with_coverage", lambda: available)
    model.bed = _find().pipe(_depth)
    assert model.run(plan=True).form.ready
    first = fetched[-1][0]
    available = [row for row in available if row[0] == "copernicus.cop_dem_glo_30"]
    model.bed = _find(bbox=[-122.7, 45.5, -122.6, 45.6]).pipe(_depth)
    assert model.run(plan=True).form.ready
    assert len(fetched) == 2 and fetched[-1][0] == first
    with Lock.edited(c.root) as lock:
        lock.data["chains"]["models"][_TEMPLATE]["links"].pop("bed.fetch.1")
    assert model.run(plan=True).form.ready
    assert len(fetched) == 3 and fetched[-1][0] == first


def test_named_request_never_falls_back_after_its_pin_is_cleared(monkeypatch):
    from trid3nt.inputs.input import Input
    from trid3nt.runtime.match import Need

    async def need(*args, **kwargs):
        return Need("bed", "terrain", lon=-122.66, lat=45.51)

    async def ask(*args, **kwargs):
        return {"bbox": [-122.7, 45.5, -122.6, 45.6]}

    monkeypatch.setattr(fill, "_need", need)
    monkeypatch.setattr(fill, "_ask_for", ask)
    monkeypatch.setattr(fill, "sources_with_coverage", lambda: pytest.fail("a named source is not reselected"))
    row = Input(name="bed", data_class="terrain")
    name = "usgs.three_dep.one_3_arcsec"
    first = asyncio.run(fill._chain_request(None, row, name, {}, {}, unchanged=False))
    changed = asyncio.run(fill._chain_request(None, row, name, {"bbox": [-122.68, 45.5, -122.6, 45.6]},
                                               first, unchanged=False))
    cleared = asyncio.run(fill._chain_request(None, row, name, {}, {}, unchanged=False))
    assert first["source"] == changed["source"] == cleared["source"] == name
    assert changed["request"]["bbox"] == [-122.68, 45.5, -122.6, 45.6]


def test_linked_keyword_uses_its_output_digest_and_shared_parent(model, fetched):
    shared = _find()
    offset = shared.pipe(_depth, offset=1)
    model.bed = shared.pipe(_linked_offset, other=offset)
    result = model.run(plan=True).form
    assert result.ready and result["bed"].value.depth_m == 9
    graph = _graph(model._case)
    terminal = graph["links"][graph["slots"]["bed"]]
    assert len(fetched) == 1 and len(terminal["upstream"]) == 2
    assert terminal["args"]["other"]["digest"] == graph["links"][terminal["upstream"][-1]]["output"]


def test_pipe_source_and_upstream_request_edits_invalidate_kept_results(model, fetched, monkeypatch, tmp_path):
    script = tmp_path / "operator.py"
    script.write_text("def depth(value):\n    return value['depth']\n")
    depth = runpy.run_path(str(script))["depth"]
    calls = []
    call = fill.call

    async def track(fn, kwargs, label):
        if ".pipe." in label:
            calls.append(label)
        return await call(fn, kwargs, label)

    monkeypatch.setattr(fill, "call", track)
    model.bed = _find().pipe(depth)
    token = bind_run({"RETENTION": 2})
    try:
        assert model.run(plan=True).form["bed"].value.depth_m == 4
        assert model.run(plan=True).form.ready and len(calls) == 1
        original = _row(model._case, "pipe")["call"]
        script.write_text("def depth(value):\n    return value['depth'] + 1\n")
        depth = runpy.run_path(str(script))["depth"]
        model.bed = _find().pipe(depth)
        assert model.run(plan=True).form["bed"].value.depth_m == 5 and len(calls) == 2
        edited = _row(model._case, "pipe")["call"]
        assert edited["identity"] == original["identity"] and edited["source"] != original["source"]
        model.bed = _find(bbox=[-122.7, 45.5, -122.6, 45.6]).pipe(depth)
        assert model.run(plan=True).form["bed"].value.depth_m == 5 and len(calls) == 3
        assert len(fetched) == 2
    finally:
        reset_run(token)


def test_pipe_executes_the_registered_tools_routine_body_and_replays_its_raster(model, monkeypatch, tmp_path):
    import numpy as np
    import rasterio
    from rasterio.transform import from_origin
    from trid3nt_contracts.execution import LayerURI

    from trid3nt.routines.interpolate_surface import interpolated_layer

    path = tmp_path / "source.tif"
    measured = np.full((24, 32), -3, dtype="float32")
    measured[7, 12] = -9999
    with rasterio.open(path, "w", driver="GTiff", width=32, height=24, count=1, dtype="float32",
                       crs=4326, transform=from_origin(-122.68, 45.53, 0.001, 0.001), nodata=-9999) as raster:
        raster.write(measured, 1)

    async def fetch(*_args):
        return LayerURI(layer_id="source", name="source", uri=str(path), layer_type="raster",
                        units="m", vertical_datum="NAVD88")

    monkeypatch.setattr(fill, "_chain_fetch", fetch)
    model.bed = _find().pipe(interpolated_layer, algorithm="inverse_distance", max_distance=2)
    token = bind_run({"RETENTION": 0})
    try:
        first = model.run(plan=True).form
        assert first.ready, first
        row = _row(model._case, "pipe")
        assert row["call"]["identity"].endswith(":interpolated_layer")
        assert row["call"]["name"] == "interpolate_surface"
        assert len(row["call"]["version"]) == 64 and row["cacheable"]
        assert row["format"] == "raster" and row["args"]["max_distance"] == 2 and not row["files"]
        replay = model.run(plan=True).form
        assert replay.ready, replay
        assert _row(model._case, "pipe")["output"] == row["output"]
    finally:
        reset_run(token)


@pytest.mark.parametrize("mode, kept", [(0, set()), (1, {"fetch"}), (2, {"find", "fetch", "pipe"})])
def test_retention_modes_and_dropped_link_replay(model, fetched, monkeypatch, mode, kept):
    calls = []
    call = fill.call

    async def depth(fn, kwargs, label):
        if ".pipe." in label:
            calls.append(label)
            if len(calls) == 3:
                return 8
        return await call(fn, kwargs, label)

    monkeypatch.setattr(fill, "call", depth)
    model.bed = _find().pipe(_depth)
    c = model._case
    token = bind_run({"RETENTION": mode})
    try:
        assert model.run(plan=True).form.ready
        graph = _graph(c)
        assert {row["kind"] for row in graph["links"].values() if row["files"]} == kept
        assert model.run(plan=True).form.ready
        assert len(fetched) == (2 if mode == 0 else 1)
        assert len(calls) == (1 if mode == 2 else 2)
        outcome = model.run(plan=True).form
        if mode < 2:
            assert outcome.refusal[0] == "DIGEST_MISMATCH"
            assert _graph(c) == graph
        else:
            assert outcome.ready and len(calls) == 1
    finally:
        reset_run(token)


def test_explicit_checkpoints_survive_mode_changes_and_managed_files_are_swept(model, fetched):
    c = model._case
    model.bed = _find().pipe(_depth, to="outputs/bed.json")
    token = bind_run({"RETENTION": 2})
    try:
        assert model.run(plan=True).form.ready
        originals = list(_row(c, "fetch")["files"])
    finally:
        reset_run(token)
    token = bind_run({"RETENTION": 0})
    try:
        assert model.run(plan=True).form.ready and len(fetched) == 1
    finally:
        reset_run(token)
    assert (c.root / "outputs" / "bed.json").read_text() == "4"
    assert all(not (c.root / path).exists() for path in originals)
    assert c.pack() == c.root


@pytest.mark.parametrize(("path", "code"), [("../bed.json", "CHAIN_PATH_ESCAPE"),
                                           ("collision.json", "CHAIN_PATH_COLLISION")])
def test_invalid_destinations_preserve_the_previous_graph(model, fetched, path, code):
    c = model._case
    model.bed = _find().pipe(_depth)
    assert model.run(plan=True).form.ready
    graph = _graph(c)
    (c.root / "collision.json").write_text("protected")
    model.bed = _find().pipe(_depth, to=path, offset=1)
    assert model.run(plan=True).form.refusal[0] == code
    assert (c.root / "collision.json").read_text() == "protected" and _graph(c) == graph


def test_kept_file_drift_refuses_even_when_the_source_would_reproduce_it(model, fetched):
    c = model._case
    model.bed = _find().pipe(_depth, to="bed.json")
    assert model.run(plan=True).form.ready
    graph = _graph(c)
    (c.root / "bed.json").write_text("9")
    assert model.run(plan=True).form.refusal[0] == "DIGEST_MISMATCH"
    assert len(fetched) == 1 and _graph(c) == graph


def test_closure_runs_even_when_its_checkpoint_is_kept(model, fetched):
    observed = []

    def closure(value):
        observed.append(value)
        return value["depth"]

    model.bed = _find().pipe(closure, to="bed.json")
    for _ in range(2):
        result = model.run(plan=True).form
        assert result.ready and any("CHAIN_VOLATILE" in note for note in result.notes)
    assert len(observed) == 2 and len(fetched) == 1


def test_pipe_codec_preserves_crs_raster_and_time_metadata(tmp_path):
    import geopandas as gpd
    import numpy as np
    import pandas as pd
    import rioxarray
    import xarray as xr
    from affine import Affine
    from shapely.geometry import Point

    from trid3nt.inputs.link_values import pipe_value
    from trid3nt.workspace.link_lock import Values

    c = case(tmp_path / "formats")
    store = Values(c.lock, tmp_path)
    vector = gpd.GeoDataFrame({"role": ["outlet"]}, geometry=[Point(200, 300)], crs=32610)
    vector.attrs["vertical_datum"] = "NAVD88"
    row = store.encode(vector)
    restored = store.decode(row)
    assert restored.crs == vector.crs and restored.geometry[0] == vector.geometry[0]
    assert restored.role[0] == "outlet" and restored.attrs == vector.attrs

    raster = xr.DataArray(np.array([[1, -9999], [3, 4]], dtype="int16"),
                          dims=("y", "x"), name="elevation", attrs={"units": "m"})
    raster = (raster.rio.write_crs(32610).rio.write_transform(Affine(3, 0, 200, 0, -3, 300))
              .rio.write_nodata(-9999))
    row = store.encode(raster)
    restored = store.decode(row)
    assert restored.rio.crs == raster.rio.crs and restored.rio.transform() == raster.rio.transform()
    assert restored.rio.nodata == -9999 and restored.name == "elevation" and restored.attrs["units"] == "m"
    np.testing.assert_array_equal(restored, raster)

    bands = raster.expand_dims(layer=["terrain", "probability"]).rename({"y": "northing", "x": "easting"})
    bands.rio.set_spatial_dims(x_dim="easting", y_dim="northing", inplace=True)
    restored = store.decode(store.encode(bands))
    assert restored.dims == bands.dims and restored.rio.x_dim == "easting"
    assert list(restored.layer.values) == ["terrain", "probability"]
    np.testing.assert_array_equal(restored, bands)

    times = pd.date_range("2025-01-01", periods=2, tz="UTC", freq="h")
    series = pd.Series([1.2, 2.3], index=times, name="level")
    series.attrs["vertical_datum"] = "NAVD88"
    series.attrs["units"] = "m"
    restored = store.decode(store.encode(series))
    pd.testing.assert_series_equal(series, restored, check_freq=False)
    assert restored.attrs == series.attrs
    frame = pd.DataFrame({"rain": [1.2, 2.3], "temperature": [4, 5]}, index=times)
    frame.attrs["units"] = {"rain": "mm", "temperature": "degC"}
    decoded = store.decode(store.encode(frame))
    pd.testing.assert_frame_equal(frame, decoded, check_freq=False)
    assert decoded.attrs == frame.attrs

    source = {"stamps": ["2025-01-01T00:00Z", "2025-01-01T01:00Z"], "amounts": [1.2, 2.3]}
    mapped = pipe_value(source, "series", tmp_path,
                        {"time": {"field": "stamps"}, "series": {"field": "amounts", "unit": "mm"}})
    assert list(mapped.index) == list(times) and mapped.attrs == {"units": "mm"}


def test_partial_commit_rolls_back_the_explicit_file_and_graph(model, fetched, monkeypatch):
    c = model._case
    model.bed = _find().pipe(_depth)
    assert model.run(plan=True).form.ready
    graph = _graph(c)
    model.bed = _find().pipe(_depth, offset=1, to="new.json")

    def interrupted(*_args):
        raise OSError("isolated lock write failure")

    with monkeypatch.context() as context:
        context.setattr(Lock, "save", interrupted)
        with pytest.raises(OSError, match="isolated lock write"):
            model.run(plan=True).form
    assert _graph(c) == graph and not (c.root / "new.json").exists()


@pytest.mark.asyncio
async def test_concurrent_fills_conflict_and_cancelled_fill_leaves_the_committed_graph(model, fetched, monkeypatch):
    c = model._case
    model.bed = _find().pipe(_depth)
    assert (await model._run(plan=True)).form.ready
    other = c.model('telemac_dye_release', **_VALUES)
    arrived, go = asyncio.Event(), asyncio.Event()
    count = 0

    async def fetch(*_args):
        nonlocal count
        count += 1
        if count == 2:
            arrived.set()
        await go.wait()
        return {"depth": 4}

    monkeypatch.setattr(fill, "_chain_fetch", fetch)
    model.bed = _find(bbox=[-122.7, 45.5, -122.6, 45.6]).pipe(_depth, to="one.json")
    other.bed = _find(bbox=[-122.8, 45.5, -122.6, 45.6]).pipe(_depth, to="two.json")
    tasks = [asyncio.create_task(item._run(plan=True)) for item in (model, other)]
    await asyncio.wait_for(arrived.wait(), 5)
    go.set()
    forms = [result.form for result in await asyncio.gather(*tasks)]
    assert sum(form.ready for form in forms) == 1
    assert next(form.refusal[0] for form in forms if not form.ready) == "CHAIN_FILL_CONFLICT"
    assert sum((c.root / file).is_file() for file in ("one.json", "two.json")) == 1
    graph = _graph(c)
    go.clear()
    model.bed = _find(bbox=[-122.9, 45.5, -122.6, 45.6]).pipe(_depth)
    task = asyncio.create_task(model._run(plan=True))
    await asyncio.sleep(0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert _graph(c) == graph


def test_missing_link_argument_names_the_shared_branch_consumers(model, fetched, monkeypatch):
    monkeypatch.setattr("trid3nt.inputs.review._HOST", {})
    path = model._case.root / "case.py"
    text = (
        "from pathlib import Path\n"
        "from trid3nt import case, find\n"
        "c = case(Path(__file__).parent)\n"
        f"m = c.model('telemac_dye_release', **{_VALUES!r})\n"
        "def depth(record, *, offset):\n"
        "    unused = {'payload': ...}\n"
        "    return record['depth'] + offset\n"
        "original = find('terrain').fetch('usgs.three_dep.one_3_arcsec')\n"
        "branch = original.pipe(depth, offset=...)\n"
        "m.bed = branch\n"
        "m.level = branch\n"
    )
    path.write_text(text)
    script_model = runpy.run_path(str(path))["m"]
    form = script_model.run(plan=True).form
    assert form.refusal == ("CASE_VALUE_REQUIRED", "case.py:9:38: state pipe.offset. Blocks bed, level.")
    assert path.read_text() == text
    assert not fetched


def test_auto_writes_the_watershed_fixit_and_retries_the_link(model, fetched):
    path = model._case.root / "case.py"
    text = (
        "from pathlib import Path\n"
        "from trid3nt import case, find\n"
        "from trid3nt.routines.delineate_watershed import WatershedPointNotViableError\n"
        "c = case(Path(__file__).parent)\n"
        f"m = c.model('telemac_dye_release', **{_VALUES!r})\n"
        "def delineate(record, *, at):\n"
        "    if at == [0, 0]:\n"
        "        raise WatershedPointNotViableError((-122.6, 45.5, 10))\n"
        "    return record['depth']\n"
        "branch = find('terrain').fetch('usgs.three_dep.one_3_arcsec')\n"
        "m.bed = branch.pipe(delineate, at=[0, 0])\n"
    )
    path.write_text(text)
    script_model = runpy.run_path(str(path))["m"]
    form = script_model.run(plan=True).form
    assert form.ready, form
    assert "CASE_FIXIT_APPLIED: AUTO applied the watershed fix-it to at." in form.notes
    assert path.read_text() == text.replace("at=[0, 0]", "at=[-122.6, 45.5]")
    lock = _graph(script_model._case)
    assert lock["links"][lock["slots"]["bed"]]["args"]["at"] == [-122.6, 45.5]


def _depth_after_slope(_raster):
    return 4.0


def test_processing_link_expands_and_replays_only_with_the_pinned_provider(model, monkeypatch, tmp_path):
    import numpy as np
    import rasterio
    from rasterio.transform import from_origin
    from trid3nt import qgis_headless
    from trid3nt.assist import inventory
    from trid3nt.assist.connections import Need, candidates, rank
    from trid3nt.assist.inventory import source_port
    from trid3nt.assist.source import Source
    from trid3nt.qgis import QgisLayerURI
    from trid3nt_contracts.execution import LayerURI

    raster = tmp_path / "terrain.tif"
    with rasterio.open(raster, "w", driver="GTiff", width=4, height=4, count=1, dtype="float32",
                       crs=4326, transform=from_origin(-122.68, 45.53, 0.01, 0.01)) as out:
        out.write(np.full((4, 4), -4, dtype="float32"), 1)
    acquired, calls = [], []
    here, held = [True], ["v1"]
    monkeypatch.setattr(qgis_headless, "available", lambda: here[0])
    monkeypatch.setattr(qgis_headless, "provider_version", lambda row: f"{row['provider']}:{held[0]}")
    inventory.refresh()

    async def source(*_args):
        acquired.append("fetch")
        return LayerURI(layer_id="terrain", name="terrain", layer_type="raster", uri=str(raster))

    async def piped(name, value, options):
        assert value.uri != "terrain" and options == {"Z_FACTOR": 1.0}
        calls.append(name)
        return QgisLayerURI(layer_id="slope", name="slope", layer_type="raster", uri=str(raster), algorithm=name)

    monkeypatch.setattr(fill, "_chain_fetch", source)
    monkeypatch.setattr("trid3nt.qgis.piped", piped)
    need = Need(None, source_port("usgs.three_dep.one_3_arcsec", "terrain"))
    from trid3nt import search
    offered = [row["name"] for row in search("algorithms", "slope", context={"on": need.have}, limit=10000)]
    path = model._case.root / "case.py"
    recipe = ("from pathlib import Path\nfrom trid3nt import case, find\n"
              "from tests.sdk.test_chains import _depth_after_slope\n"
              "c = case(Path(__file__).parent)\n"
              f"m = c.model({_TEMPLATE!r}, **{_VALUES!r})\n"
              "terrain = find('terrain').fetch('usgs.three_dep.one_3_arcsec')\n"
              f"measured = terrain.find('slope').pipe({offered.index('native:slope') + 1}, Z_FACTOR=1.0)  # keep me\n"
              "m.bed = measured.pipe(_depth_after_slope)\n").encode()
    path.write_bytes(recipe)
    selected = Source(path, recipe, recipe).model(_TEMPLATE)
    assert selected.run(plan=True, settings={"RETENTION": 2}).form.ready
    assert ".pipe('native:slope', Z_FACTOR=1.0)" in path.read_text() and "# keep me" in path.read_text()
    row = _row(model._case, "pipe")
    assert row["call"] == {"name": "native:slope", "output": "OUTPUT", "provider_version": "native:v1"}
    assert selected.run(plan=True, settings={"RETENTION": 2}).form.ready
    assert acquired == ["fetch"] and calls == ["native:slope"]
    held[0] = "v2"
    inventory.refresh()
    assert selected.run(plan=True, settings={"RETENTION": 2}).code == "QGIS_PROVIDER_CHANGED"
    here[0] = False
    inventory.refresh()
    assert selected.run(plan=True, settings={"RETENTION": 2}).code == "QGIS_ALGORITHM_UNAVAILABLE"
    inventory.refresh()


def _where(value, *, at):
    return value["depth"] + 0 * at[0]


def test_a_pipe_argument_names_a_model_input_and_reads_its_value_where_the_link_runs(model, fetched):
    from trid3nt import ref

    model.bed = _find().pipe(_where, at=ref("release"))
    assert model.run(plan=True).form.ready
    assert _row(model._case, "pipe")["args"]["at"] == [-122.669784, 45.518485]
    model.release = [-122.67, 45.52]
    assert model.run(plan=True).form.ready
    assert _row(model._case, "pipe")["args"]["at"] == [-122.67, 45.52]


def test_a_pipe_argument_naming_an_input_the_run_does_not_state_refuses_by_name(model, fetched):
    from trid3nt import ref

    model.bed = _find().pipe(_where, at=ref("pour_point"))
    form = model.run(plan=True).form
    assert not form.ready and "pour_point" in str(form)
