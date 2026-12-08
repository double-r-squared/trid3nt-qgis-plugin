"""The CASE door: the cold case list, a case's export and its files, over plain HTTP.

The list is the same rows the WebSocket session emits, so a client can populate its dialog BEFORE a connection
exists; every route reads the case folders under the case root. A file is served with byte ranges, the read
GDAL's ``/vsicurl`` makes of a COG."""

from __future__ import annotations

import asyncio
import tempfile
from pathlib import Path
from typing import Any

from aiohttp import web

from trid3nt.store.objects import FileStore, StorageError
from trid3nt.workspace.cases import export_case, find_case, list_cases
from trid3nt_server.server.protocol.http.transport import (
    HttpError, failure, json_reply,
)

#: The case-list row the client reads: the envelope serializes every Case field,
#: and these four are what a left-rail row renders. A case with no bbox carries
#: an honest None.
_ROW_FIELDS = ("case_id", "title", "updated_at", "bbox")


async def build_case_list_payload() -> dict[str, Any]:
    """Assemble the case-list payload newest-first from the case folders."""
    from trid3nt_contracts.case import CaseListEnvelopePayload

    cases = await asyncio.to_thread(list_cases)
    serialized = CaseListEnvelopePayload(cases=cases).model_dump(mode="json")
    rows = [{k: row.get(k) for k in _ROW_FIELDS} for row in serialized["cases"]]
    rows.sort(key=lambda r: r.get("updated_at") or "", reverse=True)
    return {"cases": rows}


@failure("case list failed")
async def _case_list(_request: web.Request) -> web.Response:
    """``GET /api/case-list``: the cold case list, for a client with no
    WebSocket session yet."""
    return json_reply(await build_case_list_payload())


@failure("case export failed")
async def _case_export(request: web.Request) -> web.StreamResponse:
    """``GET /api/case-export?case_id=<id>``: the case folder as one zip, its kept files and never its cache."""
    case_id = request.query.get("case_id", "").strip()
    root = await asyncio.to_thread(find_case, case_id) if case_id else None
    if root is None:
        raise HttpError(404, f"no case folder holds the id {case_id!r}")
    with tempfile.TemporaryDirectory(prefix="trid3nt-export-") as scratch:
        packed = await asyncio.to_thread(export_case, case_id, Path(scratch) / f"{root.name}.zip")
        body = await asyncio.to_thread(packed.read_bytes)
    return web.Response(body=body, content_type="application/zip", headers={
        "Content-Disposition": f'attachment; filename="{root.name.encode("ascii", "replace").decode()}.zip"'})


@failure("case file failed")
async def _case_file(request: web.Request) -> web.StreamResponse:
    """``GET /api/case-file?case_id=<id>&path=<bucket>/<key>``: one file of the case's ``data``, ``runs`` or ``cache``
    directory, the object a layer's ``s3://<bucket>/<key>`` names."""
    case_id = request.query.get("case_id", "").strip()
    root = await asyncio.to_thread(find_case, case_id) if case_id else None
    if root is None:
        raise HttpError(404, f"no case folder holds the id {case_id!r}")
    bucket, _, key = request.query.get("path", "").partition("/")
    try:
        target = FileStore(root).path(bucket, key)
    except StorageError as refused:
        raise HttpError(400, str(refused)) from refused
    if not key or not target.is_file():
        raise HttpError(404, f"the case holds no file {bucket}/{key}")
    return web.FileResponse(target)


def add_routes(app: web.Application) -> None:
    """Register the case door's routes on the door's one app."""
    app.router.add_get("/api/case-file", _case_file)
    app.router.add_get("/api/case-list", _case_list, allow_head=False)
    app.router.add_get("/api/case-export", _case_export, allow_head=False)
