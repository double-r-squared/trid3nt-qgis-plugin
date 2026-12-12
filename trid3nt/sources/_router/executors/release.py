"""Release executor: a published archive read as published.

A row names a data release - its DOI, the archive's url and sha256, and the member the row reads. The archive
is downloaded ONCE into the machine-wide release store, checked against its sha256, and the member extracted
once; every later read of any case windows the extracted member and touches no network. The release store
holds immutable downloads only: nothing in it expires and nothing in it is a case's data - a case holds what
it cut out, whose sidecar names the DOI, the archive, its sha256 and the member."""

# ``ingest.release`` keys: ``doi`` (absent: the archive's host names the folder), ``archive`` {name, url, sha256 | bytes},
# ``member`` (a file, or a directory of the archive read as one dataset), ``with`` (members a driver needs beside
# it, extracted into the same tree: the ``info`` table of an ESRI grid), ``metadata`` (members shipped beside the
# data whose text rides the sidecar verbatim), or ``by_param`` {param, map} of releases keyed by a request param.
# The window is cut in the member's OWN grid and CRS; moving it to the run's frame is the pipeline's.

from __future__ import annotations

import fcntl
import hashlib
import logging
import math
import os
import re
import shutil
import zipfile
from pathlib import Path
from typing import Any

from trid3nt_contracts.source_spec import SourceSpec

from trid3nt.sources.cache import record_provenance

from ..errors import router_empty_error, router_input_error, router_upstream_error
from ..._tile_mosaic import MAX_GRID_PX

logger = logging.getLogger("trid3nt.sources._router.executors.release")

__all__ = ["read", "releases_root", "member_path"]

_CHUNK = 1 << 20


def releases_root() -> Path:
    """The one machine-wide folder of release downloads: the ``RELEASES_ROOT`` setting, else ``$TRID3NT_HOME/releases``."""
    from trid3nt.settings import startup

    stated = str(startup("RELEASES_ROOT")).strip()
    if stated:
        return Path(stated).expanduser()
    home = os.environ.get("TRID3NT_HOME")
    return (Path(home) if home else Path.home() / ".trid3nt").expanduser() / "releases"


def _release(spec: SourceSpec, params: dict[str, Any]) -> dict[str, Any]:
    cfg = (spec.ingest or {})["release"]
    if "by_param" not in cfg:
        return cfg
    chosen = (cfg["by_param"].get("map") or {}).get(params.get(cfg["by_param"]["param"]))
    if chosen is None:
        raise router_input_error(
            spec.error_code_prefix,
            f"{spec.name} names no release for {cfg['by_param']['param']}={params.get(cfg['by_param']['param'])!r}",
            spec.input_error_suffix)
    return chosen


def _folder(release: dict[str, Any]) -> Path:
    from urllib.parse import urlsplit

    name = release.get("doi") or urlsplit(release["archive"]["url"]).netloc
    return releases_root() / re.sub(r"[^A-Za-z0-9._-]+", "_", str(name))


def _download(spec: SourceSpec, archive: dict[str, Any], dest: Path) -> None:
    """Stream the archive to ``dest``, verified against its pinned sha256 (else its published byte count) before it takes its name; a mismatch deletes it."""
    import requests

    part = dest.with_suffix(dest.suffix + ".part")
    digest = hashlib.sha256()
    try:
        with requests.get(archive["url"], stream=True, timeout=(30, 300), allow_redirects=True,
                          headers={"User-Agent": "trid3nt release reader"}) as response:
            response.raise_for_status()
            with part.open("wb") as out:
                for chunk in response.iter_content(_CHUNK):
                    digest.update(chunk)
                    out.write(chunk)
    except Exception as exc:  # noqa: BLE001 -- a failed download leaves no partial file behind
        part.unlink(missing_ok=True)
        raise router_upstream_error(
            spec.error_code_prefix, f"could not download the release archive {archive['name']} from "
            f"{archive['url']}: {exc}") from exc
    if "sha256" not in archive:
        if part.stat().st_size != int(archive["bytes"]):
            size = part.stat().st_size
            part.unlink(missing_ok=True)
            raise router_upstream_error(
                spec.error_code_prefix, f"the archive {archive['name']} served from {archive['url']} is {size} bytes, "
                f"not the {archive['bytes']} the publisher lists; the download was deleted", retryable=True, suffix="RELEASE_SIZE")
    elif digest.hexdigest() != archive["sha256"]:
        part.unlink(missing_ok=True)
        raise router_upstream_error(
            spec.error_code_prefix, f"the release archive {archive['name']} served from {archive['url']} has sha256 "
            f"{digest.hexdigest()}, not the {archive['sha256']} this row pins; the download was deleted",
            retryable=False, suffix="RELEASE_CHECKSUM")
    part.replace(dest)


def _extract(spec: SourceSpec, archive: dict[str, Any], zipped: Path, member: str, into: Path) -> None:
    with zipfile.ZipFile(zipped) as zf:
        names = [n for n in zf.namelist() if n == member or n.startswith(member.rstrip("/") + "/")]
        files = [n for n in names if not n.endswith("/")]
        if not files:
            raise router_upstream_error(
                spec.error_code_prefix, f"the release archive {archive['name']} holds no member {member!r}",
                retryable=False, suffix="RELEASE_MEMBER")
        scratch = into / f".part-{hashlib.sha256(member.encode()).hexdigest()[:12]}"
        shutil.rmtree(scratch, ignore_errors=True)
        zf.extractall(scratch, members=files)
    target = into / member.rstrip("/")
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.rmtree(target, ignore_errors=True) if target.is_dir() else target.unlink(missing_ok=True)
    (scratch / member.rstrip("/")).replace(target)
    shutil.rmtree(scratch, ignore_errors=True)


def member_path(spec: SourceSpec, release: dict[str, Any], member: str) -> Path:
    """The extracted ``member`` of the release in the store; downloaded and extracted on its first use, never again."""
    archive = release["archive"]
    folder = _folder(release)
    folder.mkdir(parents=True, exist_ok=True)
    zipped = folder / archive["name"]
    extracted = folder / Path(archive["name"]).stem
    target = extracted / member.rstrip("/")
    with (folder / ".lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if not target.exists():
            if not zipped.exists():
                stated = f" ({int(archive['bytes']):,} bytes stated)" if "bytes" in archive else ""
                logger.info("release store: downloading %s%s", archive["url"], stated)
                _download(spec, archive, zipped)
            extracted.mkdir(parents=True, exist_ok=True)
            _extract(spec, archive, zipped, member, extracted)
    return target


def _window(spec: SourceSpec, src: Any, bbox: tuple[float, ...]) -> Any:
    from rasterio.errors import WindowError
    from rasterio.warp import transform_bounds
    from rasterio.windows import Window, from_bounds

    west, south, east, north = transform_bounds("EPSG:4326", src.crs, *bbox, densify_pts=21)
    wanted = from_bounds(west, south, east, north, src.transform)
    col0, row0 = math.floor(wanted.col_off), math.floor(wanted.row_off)
    col1, row1 = math.ceil(wanted.col_off + wanted.width), math.ceil(wanted.row_off + wanted.height)
    try:
        window = Window(col0, row0, col1 - col0, row1 - row0).intersection(Window(0, 0, src.width, src.height))
    except WindowError as exc:
        raise router_empty_error(
            spec.error_code_prefix, f"bbox={bbox} lies outside the published grid", spec.empty_error_suffix) from exc
    if max(window.width, window.height) > MAX_GRID_PX:
        raise router_input_error(
            spec.error_code_prefix, f"bbox={bbox} spans {int(window.width)}x{int(window.height)} cells of the "
            f"published grid, past the {MAX_GRID_PX} cells per axis a read serves; narrow the bbox",
            spec.input_error_suffix)
    return window


def read(spec: SourceSpec, params: dict[str, Any]) -> tuple[Any, Any, Any]:
    """AOI -> the release member's window in its own grid as ``(array, transform, crs)``, nodata as NaN."""
    import numpy as np
    import rasterio

    release = _release(spec, params)
    bbox = tuple(float(v) for v in params["bbox"])
    path = member_path(spec, release, release["member"])
    for beside in release.get("with", []):
        member_path(spec, release, beside)
    try:
        with rasterio.open(path) as src:
            window = _window(spec, src, bbox)
            values = src.read(1, window=window, masked=True).astype("float32").filled(np.nan)
            transform, crs = src.window_transform(window), src.crs
            tags = {"dataset": src.tags(), "band": src.tags(1)}
    except rasterio.errors.RasterioError as exc:
        raise router_upstream_error(
            spec.error_code_prefix, f"the release member {release['member']!r} of {release['archive']['name']} "
            f"cannot be read: {exc}", retryable=False) from exc
    if not np.isfinite(values).any():
        raise router_empty_error(
            spec.error_code_prefix, f"bbox={bbox} holds no data in the published grid", spec.empty_error_suffix)
    held = {name: (member_path(spec, release, name).read_text(errors="replace"))
            for name in release.get("metadata", [])}
    record_provenance({"release": {
        "doi": release.get("doi"), "citation": release.get("citation"), "archive": release["archive"], "member": release["member"],
        "tags": tags, "metadata": held}})
    return values, transform, crs
