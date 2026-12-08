"""HTTP-route tests for GET /api/case-list, GET /api/case-export and GET /api/case-file.

The list is the case folders under the case root, the same rows the WS case-list
envelope carries, newest first, so a dock can populate its dialog before a WS
connection exists. It is served UNCONDITIONALLY - ``TRID3NT_SOLVER_BACKEND`` does
not gate it. The export is the one zip of a case folder, its cache left out. A case file is one file of its
``data``, ``runs`` or ``cache`` directory, with byte ranges."""

from __future__ import annotations

import io
import zipfile

from door_client import drive

from trid3nt.workspace.cases import create_case, find_case


def _dispatch(path: str = "/api/case-list"):
    return drive("GET", path)


def test_route_served_when_backend_env_unset(monkeypatch):
    monkeypatch.delenv("TRID3NT_SOLVER_BACKEND", raising=False)
    case = create_case("Env-unset case")

    out = _dispatch()
    assert out.status == 200
    assert [c["case_id"] for c in out.json()["cases"]] == [case.case_id]


def test_case_list_happy_path_newest_first(monkeypatch):
    monkeypatch.setenv("TRID3NT_SOLVER_BACKEND", "local-docker")
    older = create_case("Older case")
    newer = create_case("Newer case", bbox=(-1.0, -2.0, 3.0, 4.0))

    out = _dispatch()
    assert out.status == 200
    cases = out.json()["cases"]
    assert [c["case_id"] for c in cases] == [newer.case_id, older.case_id]
    assert cases[0]["title"] == "Newer case"
    assert cases[0]["bbox"] == [-1.0, -2.0, 3.0, 4.0]
    assert cases[1]["bbox"] is None


def test_case_list_empty_is_ok(monkeypatch):
    monkeypatch.setenv("TRID3NT_SOLVER_BACKEND", "local-docker")
    out = _dispatch()
    assert out.status == 200
    assert out.json() == {"cases": []}


def test_case_export_is_the_folder_as_one_zip_without_its_cache():
    case = create_case("Export me")
    root = find_case(case.case_id)
    (root / "case.py").write_text("print('ran')\n", encoding="utf-8")
    (root / "cache").mkdir(exist_ok=True)
    (root / "cache" / "scratch.bin").write_bytes(b"x")

    out = _dispatch(f"/api/case-export?case_id={case.case_id}")

    assert out.status == 200
    assert out.headers["Content-Type"] == "application/zip"
    names = zipfile.ZipFile(io.BytesIO(out.body)).namelist()
    assert "Export me/case.py" in names and "Export me/case.json" in names
    assert not [name for name in names if "/cache/" in name]


def test_case_export_of_an_unknown_case_is_404():
    assert _dispatch("/api/case-export?case_id=01ARZ3NDEKTSV4RRFFQ69G5FAV").status == 404
    assert _dispatch("/api/case-export").status == 404


def test_a_case_file_is_served_with_its_byte_ranges():
    case = create_case("Serve me")
    root = find_case(case.case_id)
    (root / "runs" / "01RUN").mkdir()
    (root / "runs" / "01RUN" / "depth.tif").write_bytes(b"0123456789")
    path = f"/api/case-file?case_id={case.case_id}&path=runs/01RUN/depth.tif"

    whole = _dispatch(path)
    ranged = drive("GET", path, headers={"Range": "bytes=2-5"})

    assert whole.status == 200 and whole.body == b"0123456789"
    assert ranged.status == 206 and ranged.body == b"2345"
    assert ranged.headers["Content-Range"] == "bytes 2-5/10"


def test_a_case_file_outside_the_case_buckets_or_the_case_is_refused():
    case = create_case("Fenced")
    base = f"/api/case-file?case_id={case.case_id}"

    assert _dispatch(f"{base}&path=case.json").status == 400
    assert _dispatch(f"{base}&path=runs/../case.json").status == 400
    assert _dispatch(f"{base}&path=runs/absent.tif").status == 404
    assert _dispatch(f"{base}&path=runs").status == 400
    assert _dispatch("/api/case-file?case_id=01ARZ3NDEKTSV4RRFFQ69G5FAV&path=runs/x").status == 404


def test_case_list_route_does_not_perturb_the_library():
    out = _dispatch("/api/library")
    assert out.status == 200
