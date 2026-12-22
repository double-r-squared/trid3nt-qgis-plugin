"""HTTP-route wiring for ``/api/ingest-layer`` and ``/api/ingest-layer-file``.

Dispatch only - the ingestion logic is covered where it lives. Both routes are
served UNCONDITIONALLY; a missing or invalid field is a typed 400 with the core never invoked."""

from __future__ import annotations

import json

import pytest

from door_client import drive

from trid3nt_server.server.protocol.http import layers
from trid3nt.inputs.user_layer import (
    CaseNotFoundError,
    ImportLayerInputError,
    ObjectNotFoundError,
)


def _post(path: str, body: bytes) -> tuple:
    return ("POST", path, body)


def _get(path: str) -> tuple:
    return ("GET", path, None)


def _drive(spec: tuple):
    return drive(*spec)


def _status(out) -> int:
    return out.status


def _body_json(out) -> dict:
    return out.json()


@pytest.fixture
def case_id():
    from trid3nt.workspace.cases import create_case

    return create_case("Door case").case_id


@pytest.fixture(autouse=True)
def _local_mode(monkeypatch):
    monkeypatch.setenv("TRID3NT_SOLVER_BACKEND", "local-docker")


# The routes are unconditional: no env arms them and no posture withholds them.


def test_ingest_layer_route_served_without_env_arming(monkeypatch):
    """Served with no env arming at all.

    ``b"{}"`` reaching the handler's field validation proves dispatch serves the
    route - an absent route would have 404ed before any body parsing."""
    monkeypatch.delenv("TRID3NT_SOLVER_BACKEND", raising=False)
    out = _drive(_post("/api/ingest-layer", b"{}"))
    assert _status(out) == 400
    assert "case_id" in _body_json(out)["error"]


def test_ingest_layer_file_route_served_without_env_arming(monkeypatch, case_id):
    """The upload route is served (200 + {"s3_uri": ...}) without env arming."""

    def _fake_upload(filename: str, data: bytes) -> str:
        return f"s3://cache/user-uploads/01ULID/{filename}"

    monkeypatch.setattr(
        layers, "_upload_layer_file_fn", lambda: _fake_upload
    )
    monkeypatch.delenv("TRID3NT_SOLVER_BACKEND", raising=False)
    out = _drive(_post(f"/api/ingest-layer-file?case_id={case_id}&filename=x.tif", b"data"))
    assert _status(out) == 200
    assert _body_json(out) == {"s3_uri": "s3://cache/user-uploads/01ULID/x.tif"}




def test_ingest_layer_post_happy_path(monkeypatch, case_id):
    calls: list[dict] = []
    result = {
        "status": "ok",
        "layer_id": "user-01ABC",
        "name": "AOI",
        "layer_type": "vector",
        "uri": "s3://runs/case-data/01CASE/user-01ABC.fgb",
        "bbox": [-1.0, -2.0, 3.0, 4.0],
        "aoi_pinned": True,
        "feature_count": 1,
    }

    async def _fake_ingest(**kwargs):
        calls.append(kwargs)
        return dict(result)

    monkeypatch.setattr(layers, "_ingest_layer_fn", lambda: _fake_ingest)

    body = json.dumps(
        {
            "case_id": case_id,
            "name": "AOI",
            "kind": "vector",
            "s3_uri": "s3://cache/user-uploads/x/aoi.geojson",
            "make_aoi": True,
        }
    ).encode()
    out = _drive(_post("/api/ingest-layer", body))
    assert _status(out) == 200
    assert _body_json(out) == result
    assert calls == [
        {
            "case_id": case_id,
            "name": "AOI",
            "kind": "vector",
            "s3_uri": "s3://cache/user-uploads/x/aoi.geojson",
            "crs_authid": None,
            "make_aoi": True,
        }
    ]


def test_ingest_layer_post_missing_case_id_400(monkeypatch):
    def _never():  # pragma: no cover
        raise AssertionError("ingest fn must not be resolved on a bad request")

    monkeypatch.setattr(layers, "_ingest_layer_fn", _never)
    body = json.dumps({"name": "x", "kind": "vector", "s3_uri": "s3://b/k"}).encode()
    out = _drive(_post("/api/ingest-layer", body))
    assert _status(out) == 400
    assert "case_id" in _body_json(out)["error"]


def test_ingest_layer_post_bad_kind_400(monkeypatch, case_id):
    def _never():  # pragma: no cover
        raise AssertionError("ingest fn must not be resolved on a bad request")

    monkeypatch.setattr(layers, "_ingest_layer_fn", _never)
    body = json.dumps(
        {"case_id": case_id, "name": "x", "kind": "mesh", "s3_uri": "s3://b/k"}
    ).encode()
    out = _drive(_post("/api/ingest-layer", body))
    assert _status(out) == 400
    assert "kind" in _body_json(out)["error"]


def test_ingest_layer_post_missing_s3_uri_400(monkeypatch, case_id):
    def _never():  # pragma: no cover
        raise AssertionError("ingest fn must not be resolved on a bad request")

    monkeypatch.setattr(layers, "_ingest_layer_fn", _never)
    body = json.dumps({"case_id": case_id, "name": "x", "kind": "vector"}).encode()
    out = _drive(_post("/api/ingest-layer", body))
    assert _status(out) == 400
    assert "s3_uri" in _body_json(out)["error"]


def test_ingest_layer_post_non_json_body_400():
    out = _drive(_post("/api/ingest-layer", b"not json"))
    assert _status(out) == 400
    assert "JSON" in _body_json(out)["error"]


def test_ingest_layer_post_case_not_found_404(monkeypatch):
    async def _fake_ingest(**kwargs):
        raise CaseNotFoundError("case '01GONE' not found")

    monkeypatch.setattr(layers, "_ingest_layer_fn", lambda: _fake_ingest)
    body = json.dumps(
        {"case_id": "01GONE", "name": "x", "kind": "vector", "s3_uri": "s3://b/k"}
    ).encode()
    out = _drive(_post("/api/ingest-layer", body))
    assert _status(out) == 404
    assert _body_json(out)["error"] == "case '01GONE' not found"


def test_ingest_layer_post_object_not_found_404(monkeypatch, case_id):
    async def _fake_ingest(**kwargs):
        raise ObjectNotFoundError("no such object: s3://b/k")

    monkeypatch.setattr(layers, "_ingest_layer_fn", lambda: _fake_ingest)
    body = json.dumps(
        {"case_id": case_id, "name": "x", "kind": "vector", "s3_uri": "s3://b/k"}
    ).encode()
    out = _drive(_post("/api/ingest-layer", body))
    assert _status(out) == 404


def test_transport_allows_large_layer_uploads():
    from trid3nt_server.server.protocol.http.app import build_app
    assert build_app()._client_max_size == 0


def test_ingest_layer_post_typed_input_error_400(monkeypatch, case_id):
    async def _fake_ingest(**kwargs):
        raise ImportLayerInputError("bad input")

    monkeypatch.setattr(layers, "_ingest_layer_fn", lambda: _fake_ingest)
    body = json.dumps(
        {"case_id": case_id, "name": "x", "kind": "vector", "s3_uri": "s3://b/k"}
    ).encode()
    out = _drive(_post("/api/ingest-layer", body))
    assert _status(out) == 400




def test_ingest_layer_file_happy_path(monkeypatch, case_id):
    calls: list[tuple[str, bytes]] = []

    def _fake_upload(filename: str, data: bytes) -> str:
        calls.append((filename, data))
        return f"s3://cache/user-uploads/01ULID/{filename}"

    monkeypatch.setattr(
        layers, "_upload_layer_file_fn", lambda: _fake_upload
    )

    body = b"PK\x03\x04fakebytes"
    out = _drive(_post(f"/api/ingest-layer-file?case_id={case_id}&filename=aoi.gpkg", body))
    assert _status(out) == 200
    assert _body_json(out) == {"s3_uri": "s3://cache/user-uploads/01ULID/aoi.gpkg"}
    assert calls == [("aoi.gpkg", body)]


def test_ingest_layer_file_missing_filename_400(monkeypatch, case_id):
    def _never(filename, data):  # pragma: no cover
        raise AssertionError("upload fn must not run without a filename")

    monkeypatch.setattr(layers, "_upload_layer_file_fn", lambda: _never)
    out = _drive(_post(f"/api/ingest-layer-file?case_id={case_id}", b"data"))
    assert _status(out) == 400
    assert "filename" in _body_json(out)["error"]


def test_ingest_layer_file_empty_body_400(monkeypatch, case_id):
    def _never(filename, data):  # pragma: no cover
        raise AssertionError("upload fn must not run on an empty body")

    monkeypatch.setattr(layers, "_upload_layer_file_fn", lambda: _never)
    out = _drive(_post(f"/api/ingest-layer-file?case_id={case_id}&filename=x.tif", b""))
    assert _status(out) == 400


def test_large_declared_length_does_not_preempt_the_read():
    import asyncio

    class Upload:
        content_length = 201 * 1024 * 1024

        async def read(self):
            return b"layer"

    assert asyncio.run(layers._upload_body(Upload())) == b"layer"




def test_ingest_layer_routes_do_not_perturb_catalog():
    out = _drive(_get("/api/library"))
    assert _status(out) == 200


def test_ingest_layer_file_is_staged_in_the_case_folder(case_id):
    """The upload lands in the case's own cache directory, which the door bound as the request's store."""
    from trid3nt.workspace.cases import find_case

    out = _drive(_post(f"/api/ingest-layer-file?case_id={case_id}&filename=aoi.geojson", b"{}"))
    assert _status(out) == 200
    uri = _body_json(out)["s3_uri"]
    assert uri.startswith("s3://cache/user-uploads/")
    assert (find_case(case_id) / uri[len("s3://"):]).read_bytes() == b"{}"


def test_ingest_layer_file_for_a_case_no_folder_holds_404():
    out = _drive(_post("/api/ingest-layer-file?case_id=01GONE&filename=x.tif", b"data"))
    assert _status(out) == 404
