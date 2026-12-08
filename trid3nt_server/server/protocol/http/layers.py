"""The LAYER door: the map's own round trips - push a layer in, probe a point. Two routes carry ONE
upload flow. The QGIS Python runtime is stdlib-only, so the plugin streams the file's bytes as a
raw body (no multipart parser here) to the file route; the second route registers that object on
the case. The probe samples every raster layer on the case at one point."""

from __future__ import annotations

import asyncio
import json
import logging

from aiohttp import web

from trid3nt_server.server.protocol.http.transport import (
    HttpError, failure, json_reply, raw_reply,
)

logger = logging.getLogger("trid3nt_server.server.protocol.http.layers")


class _BadRequest(Exception):
    """Malformed request to one of this door's routes."""


def _ingest_layer_fn():
    """Lazy-import seam for the ingest core (heavy geo deps load on first
    call, not at listener start; monkeypatchable in tests)."""
    from trid3nt.inputs.user_layer import ingest_user_layer

    return ingest_user_layer


def _upload_layer_file_fn():
    """Lazy-import seam for the staging-upload helper (monkeypatchable)."""
    from trid3nt.inputs.user_layer import upload_layer_file

    return upload_layer_file


def _probe_point_fn():
    """Lazy-import seam for the probe tool (heavy geo deps load on first
    call, not at listener start; monkeypatchable in tests)."""
    from trid3nt.probe import probe_point

    return probe_point


def _max_ingest_bytes() -> int:
    from trid3nt.inputs.user_layer import MAX_INGEST_BYTES

    return MAX_INGEST_BYTES


def _bind_case(case_id: str) -> None:
    """Make the case folder of ``case_id`` this request's object store; a case no folder holds is a 404."""
    from trid3nt_server.server.dispatch.case_script import bind_case_store

    if bind_case_store(case_id) is None:
        raise HttpError(404, f"case {case_id!r} not found")


def _json_object(raw_body: bytes, shape: str) -> dict:
    """The request's JSON object, or a 400 naming the shape the route takes;
    a body that is not an object never reaches a handler as one."""
    try:
        payload = json.loads(raw_body.decode("utf-8")) if raw_body.strip() else None
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise _BadRequest(f"body must be JSON: {exc}") from exc
    if not isinstance(payload, dict):
        raise _BadRequest(f"body must be a JSON object like {shape}")
    return payload


async def _handle_ingest_layer_post(raw_body: bytes) -> bytes:
    """Resolve the JSON body for the ingest-layer route: malformed input raises
    a 400, and the ingest's own typed errors propagate for the door to map to
    honest 4xx bodies."""
    payload = _json_object(
        raw_body,
        '{"case_id": "...", "name": "...", "kind": "vector"|"raster", '
        '"s3_uri": "s3://..."}',
    )
    case_id = payload.get("case_id")
    name = payload.get("name")
    kind = payload.get("kind")
    s3_uri = payload.get("s3_uri")
    if not isinstance(case_id, str) or not case_id.strip():
        raise _BadRequest("missing or empty `case_id`")
    if not isinstance(kind, str) or kind not in ("vector", "raster"):
        raise _BadRequest(f'`kind` must be "vector" or "raster", got {kind!r}')
    if not isinstance(s3_uri, str) or not s3_uri.strip():
        raise _BadRequest("missing or empty `s3_uri`")
    crs_authid = payload.get("crs_authid")
    if crs_authid is not None and not isinstance(crs_authid, str):
        raise _BadRequest("`crs_authid` must be a string when given")
    _bind_case(case_id.strip())

    result = await _ingest_layer_fn()(
        case_id=case_id.strip(),
        name=name.strip() if isinstance(name, str) else "",
        kind=kind,
        s3_uri=s3_uri.strip(),
        crs_authid=crs_authid,
        make_aoi=bool(payload.get("make_aoi", False)),
    )
    await _notify_live_sessions(case_id.strip())
    return json.dumps(result, separators=(",", ":")).encode("utf-8")


async def _notify_live_sessions(case_id: str) -> None:
    """Best-effort nudge to any LIVE session with ``case_id`` open; NEVER raises.

    Persistence is the contract; this only repaints sooner than a reopen would."""
    try:
        from trid3nt_server.server.protocol import connections as _connections
        from trid3nt_server.server.session import state as _session_state
        from trid3nt_server.server.turn import wire as _wire
        from trid3nt.workspace.cases import list_cases
        from trid3nt_contracts.case import CaseListEnvelopePayload

        session_ids = [
            sid
            for sid, cid in _session_state._SESSION_ACTIVE_CASE.items()
            if cid == case_id
        ]
        if not session_ids:
            return
        cases = await asyncio.to_thread(list_cases)
        # The existing ``case-list`` envelope, never a fabricated ``session-state``: this cold entry
        # point has no live emitter to source a truthful chat history from, and a
        # fabricated one blanks the chat on the next reopen.
        payload = CaseListEnvelopePayload(cases=cases)
        for sid in session_ids:
            sockets = list(_connections._SESSION_WS_CONNECTIONS.get(sid, ()) or ())
            for ws in sockets:
                try:
                    await ws.send(_wire._new_envelope("case-list", sid, payload))
                except Exception:  # noqa: BLE001 -- one dead socket must not
                    continue  # block notifying the rest
    except Exception:  # noqa: BLE001 -- best-effort, never break the ingest
        logger.debug("layers: live-session nudge skipped", exc_info=True)


async def _handle_probe_point_post(raw_body: bytes) -> bytes:
    """Resolve the JSON body for the probe-point route: malformed input raises a
    400, and the probe's own typed errors propagate for the door to map to
    honest 4xx bodies."""
    payload = _json_object(
        raw_body, '{"case_id": "...", "lon": -85.4, "lat": 30.1}')
    case_id = payload.get("case_id")
    lon = payload.get("lon")
    lat = payload.get("lat")
    if not isinstance(case_id, str) or not case_id.strip():
        raise _BadRequest("missing or empty `case_id`")
    if lon is None or lat is None:
        raise _BadRequest("`lon` and `lat` are both required")
    _bind_case(case_id.strip())

    result = await _probe_point_fn()(point=(lon, lat), case_id=case_id.strip())
    return json.dumps(result, separators=(",", ":")).encode("utf-8")


async def _upload_body(request: web.Request) -> bytes:
    """The upload's bytes, refused at the cap BEFORE the body is read into
    memory and refused empty, because the route has nothing to stage without
    them."""
    cap = _max_ingest_bytes()
    declared = request.content_length or 0
    if declared > cap:
        raise HttpError(
            413, f"upload is {declared} bytes, exceeds the {cap}-byte cap")
    try:
        body = await request.read()
    except Exception as exc:  # noqa: BLE001 -- a half-sent upload is the client's
        raise HttpError(400, "upload body read failed") from exc
    if not body:
        raise HttpError(400, "missing or empty request body")
    return body


@failure("layer upload failed")
async def _ingest_layer_file(request: web.Request) -> web.Response:
    """``POST /api/ingest-layer-file?case_id=&filename=``: stage the client's raw upload bytes in the case's cache."""
    from trid3nt.inputs.user_layer import ImportLayerError, ObjectTooLargeError

    body = await _upload_body(request)
    filename = request.query.get("filename", "").strip()
    if not filename:
        raise HttpError(400, "missing `filename` query param")
    case_id = request.query.get("case_id", "").strip()
    if not case_id:
        raise HttpError(400, "missing `case_id` query param")
    _bind_case(case_id)
    try:
        s3_uri = await asyncio.to_thread(_upload_layer_file_fn(), filename, body)
    except ObjectTooLargeError as exc:
        raise HttpError(413, str(exc)) from exc
    except ImportLayerError as exc:
        raise HttpError(400, str(exc)) from exc
    return json_reply({"s3_uri": s3_uri})


@failure("layer ingest failed")
async def _ingest_layer(request: web.Request) -> web.Response:
    """``POST /api/ingest-layer``: register an already-uploaded object onto the
    case, through the ingest core, which merges it into the case's durable
    layer summaries and best-effort-pins the AOI."""
    from trid3nt.inputs.user_layer import (
        CaseNotFoundError,
        ImportLayerError,
        ObjectNotFoundError,
    )

    try:
        return raw_reply(await _handle_ingest_layer_post(await request.read()))
    except _BadRequest as exc:
        raise HttpError(400, str(exc)) from exc
    except (CaseNotFoundError, ObjectNotFoundError) as exc:
        raise HttpError(404, str(exc)) from exc
    except ImportLayerError as exc:
        raise HttpError(400, str(exc)) from exc


@failure("probe point failed")
async def _probe_point(request: web.Request) -> web.Response:
    """``POST /api/probe-point``: the deterministic map-click probe, sampling
    every raster layer and any detected frame sequence on the case at one point."""
    from trid3nt.inputs.user_input import UserInputError
    from trid3nt.probe import (
        ProbePointCaseNotFoundError,
        ProbePointInputError,
    )

    try:
        return raw_reply(await _handle_probe_point_post(await request.read()))
    except _BadRequest as exc:
        raise HttpError(400, str(exc)) from exc
    except ProbePointCaseNotFoundError as exc:
        raise HttpError(404, str(exc)) from exc
    except (ProbePointInputError, UserInputError) as exc:
        raise HttpError(400, str(exc)) from exc


def add_routes(app: web.Application) -> None:
    """Register the layer door's routes on the door's one app."""
    app.router.add_post("/api/ingest-layer-file", _ingest_layer_file)
    app.router.add_post("/api/ingest-layer", _ingest_layer)
    app.router.add_post("/api/probe-point", _probe_point)
