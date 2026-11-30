"""The local-docker solver backend: staging, launch, supervisor, completion.

The envelope is engine-AGNOSTIC; what varies is the ``LocalSolverSpec`` a
workflow module registers, so the TELEMAC river-dye registration drives it here
rather than a fixture invention. NO real docker: every ``docker`` call resolves
to a PATH shim that records argv, and all S3 goes through a dict-backed fake."""

from __future__ import annotations

import asyncio
import io
import json
import os
import stat
import time
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from botocore.exceptions import ClientError

import trid3nt.solver.solver as solver_mod
from trid3nt.solver.cores import container_default
from trid3nt.store import objects as storage
from trid3nt.solver.solver import (
    LOCAL_DOCKER_WORKFLOW_NAME,
    SolverDispatchError,
)
from trid3nt.solver.tool import run_solver, wait_for_completion
from trid3nt_contracts import new_ulid
from trid3nt_contracts.execution import ExecutionHandle, RunResult

#: The one registered local-docker solver, which is its engine's own name; the
#: envelope under test is its spec's host.
_SOLVER = "telemac"



def _no_such_key(key: str) -> ClientError:
    return ClientError(
        {"Error": {"Code": "NoSuchKey", "Message": f"missing {key}"}}, "GetObject"
    )


class FakeS3Client:
    """Dict-backed boto3-shaped fake (kickoff-sanctioned tmpdir/dict seam)."""

    def __init__(self) -> None:
        self.objects: dict[tuple[str, str], bytes] = {}
        self.put_calls: list[tuple[str, str]] = []
        self.get_calls: list[tuple[str, str]] = []

    def get_object(self, Bucket: str, Key: str) -> dict[str, Any]:  # noqa: N803
        self.get_calls.append((Bucket, Key))
        if (Bucket, Key) not in self.objects:
            raise _no_such_key(Key)
        return {"Body": io.BytesIO(self.objects[(Bucket, Key)])}

    def put_object(self, Bucket: str, Key: str, Body: Any, **_kw: Any) -> dict:  # noqa: N803
        data = Body.read() if hasattr(Body, "read") else bytes(Body)
        self.objects[(Bucket, Key)] = data
        self.put_calls.append((Bucket, Key))
        return {}

    def head_object(self, Bucket: str, Key: str) -> dict[str, Any]:  # noqa: N803
        if (Bucket, Key) not in self.objects:
            raise _no_such_key(Key)
        return {"ContentLength": len(self.objects[(Bucket, Key)])}


class _FakeGCSBlob:
    def __init__(self, payload: bytes | None) -> None:
        self._payload = payload

    def download_as_bytes(self) -> bytes:
        if self._payload is None:
            raise FileNotFoundError("no such blob")
        return self._payload

    def download_to_filename(self, filename: str) -> None:
        if self._payload is None:
            raise FileNotFoundError("no such blob")
        Path(filename).write_bytes(self._payload)


class _FakeGCSBucket:
    def __init__(self, blobs: dict[str, bytes]) -> None:
        self._blobs = blobs

    def blob(self, path: str) -> _FakeGCSBlob:
        return _FakeGCSBlob(self._blobs.get(path))


class FakeGCSClient:
    def __init__(self, buckets: dict[str, dict[str, bytes]]) -> None:
        self._buckets = buckets

    def bucket(self, name: str) -> _FakeGCSBucket:
        return _FakeGCSBucket(self._buckets.get(name, {}))


#: PATH-shim fake docker. Behaviors via $TRID3NT_FAKE_DOCKER_STATE/behavior:
#: ok (write outputs, exit 0) | fail (stderr, exit 2) | hang (exec sleep 300).
#: ``docker kill <name>`` kills the run-mode shim via its pidfile.
_DOCKER_SHIM = r"""#!/usr/bin/env bash
set -u
state_dir="${TRID3NT_FAKE_DOCKER_STATE:?TRID3NT_FAKE_DOCKER_STATE not set}"
printf '%s\n' "$*" >> "$state_dir/calls.log"
mode="$1"; shift
if [ "$mode" = "image" ]; then
  case "$*" in
    *RepoDigests*) echo "fake/telemac@sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";;
    *) echo "sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";;
  esac
  exit 0
fi
if [ "$mode" = "kill" ]; then
  name="$1"
  if [ -f "$state_dir/$name.pid" ]; then
    kill -9 -- "-$(cat "$state_dir/$name.pid")" 2>/dev/null || true
  fi
  exit 0
fi
if [ "$mode" = "stop" ]; then
  # docker stop --time N <name>: SIGTERM to the container's PID 1, then docker's own SIGKILL after the grace.
  name="${@: -1}"
  pid="$(cat "$state_dir/$name.pid" 2>/dev/null || true)"
  [ -n "$pid" ] || exit 0
  if [ -f "$state_dir/stubborn" ]; then
    kill -9 -- "-$pid" 2>/dev/null || true
  else
    kill -TERM "$pid" 2>/dev/null || true
    for _ in $(seq 100); do kill -0 "$pid" 2>/dev/null || exit 0; sleep 0.05; done
    kill -9 -- "-$pid" 2>/dev/null || true
  fi
  exit 0
fi
# mode == run: parse --name <name> and -v <src>:/data; ignore --rm/-w/--network/--cpus.
name=""; vol=""
while [ $# -gt 0 ]; do
  case "$1" in
    --name) name="$2"; shift 2;;
    -v) vol="${2%%:*}"; shift 2;;
    --network|--cpus) shift 2;;
    --rm) shift;;
    -w) shift 2;;
    *) break;;
  esac
done
echo "$$" > "$state_dir/$name.pid"
behavior="ok"
[ -f "$state_dir/behavior" ] && behavior="$(cat "$state_dir/behavior")"
case "$behavior" in
  ok)
    echo "fake telemac stdout evidence"
    printf 'SLF_RESULT_BYTES' > "$vol/r2d_river.slf"
    printf 'SLF_GEOMETRY_BYTES' > "$vol/river.slf"
    printf '{"correct_end": true}' > "$vol/telemac_metrics.json"
    exit 0
    ;;
  fail)
    echo "fake telemac stderr boom" >&2
    exit 2
    ;;
  hang)
    # The worker's own stop: ask the engine, record the stop in the metrics, exit by itself.
    trap 'kill "$!" 2>/dev/null; printf "{\"stopped\": \"SIGUSR1\", \"correct_end\": false}" > "$vol/telemac_metrics.json"; exit 0' TERM
    sleep 300 &
    wait
    ;;
  steps)
    echo " ITERATION      500    TIME:  6 MN   7.5000 S   (      367.5000 S)"
    printf 'SLF_PARTIAL_BYTES' > "$vol/r2d_river.slf"
    trap 'kill "$!" 2>/dev/null; printf "{\"stopped\": \"SIGUSR1\", \"correct_end\": false}" > "$vol/telemac_metrics.json"; exit 0' TERM
    sleep 300 &
    wait
    ;;
esac
"""




@pytest.fixture()
def reset_seams():
    """Reset every solver DI seam + the local-run registry around each test."""
    storage.set_client(None)
    storage.set_runs_bucket(None)
    solver_mod._LOCAL_RUNS.clear()
    try:
        yield
    finally:
        storage.set_client(None)
        storage.set_runs_bucket(None)
        solver_mod._LOCAL_RUNS.clear()


@pytest.fixture()
def docker_shim(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Install the fake docker binary at the FRONT of PATH (no real docker —
    the daemon is blocked on this machine per the kickoff hard constraint)."""
    shim_dir = tmp_path / "fake-bin"
    shim_dir.mkdir()
    shim = shim_dir / "docker"
    shim.write_text(_DOCKER_SHIM, encoding="utf-8")
    shim.chmod(shim.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    state_dir = tmp_path / "docker-state"
    state_dir.mkdir()
    monkeypatch.setenv("PATH", f"{shim_dir}:{os.environ.get('PATH', '')}")
    monkeypatch.setenv("TRID3NT_FAKE_DOCKER_STATE", str(state_dir))
    return state_dir


@pytest.fixture()
def local_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The local-docker env matrix the kickoff names."""
    runs_dir = tmp_path / "runs"
    monkeypatch.setenv("TRID3NT_SOLVER_BACKEND", "local-docker")
    monkeypatch.setenv("TRID3NT_RUNS_DIR", str(runs_dir))
    monkeypatch.setenv("TRID3NT_RUNS_BUCKET", "test-runs-bucket")
    monkeypatch.setenv("TRID3NT_TELEMAC_IMAGE", "fake/telemac:test")
    return runs_dir


def _seed_manifest(
    s3: FakeS3Client,
    *,
    bucket: str = "setup-bucket",
    base_key: str = "cache/static-30d/telemac_setup/TESTRUN/",
    scheme: str = "s3",
    outputs: list[str] | None = None,
) -> str:
    """Seed a worker-contract manifest + its authored inputs into the fake store.

    The input entries use the LEGACY field name ``gs_uri`` — the values carry
    ``{scheme}://`` URIs and must be resolved by scheme.
    """
    authored = {
        "t2d_river.cas": b"[fake telemac steering]",
        "gis/bed.tif": b"FAKE_DEM_TIF",
    }
    inputs = []
    for rel, payload in authored.items():
        key = f"{base_key}staged/{rel}"
        s3.objects[(bucket, key)] = payload
        inputs.append({"gs_uri": f"{scheme}://{bucket}/{key}", "dest": rel})
    manifest = {
        "inputs": inputs,
        "outputs": outputs if outputs is not None else ["r2d_river.slf", "*.slf"],
    }
    manifest_key = f"{base_key}manifest.json"
    s3.objects[(bucket, manifest_key)] = json.dumps(manifest).encode()
    return f"s3://{bucket}/{manifest_key}"


def _wait_for_completion_object(
    s3: FakeS3Client, run_id: str, timeout_s: float = 15.0
) -> dict[str, Any]:
    """Block until the supervisor thread writes completion.json (≤ timeout)."""
    deadline = time.monotonic() + timeout_s
    key = (f"test-runs-bucket", f"{run_id}/completion.json")
    while time.monotonic() < deadline:
        if key in s3.objects:
            return json.loads(s3.objects[key])
        time.sleep(0.02)
    raise AssertionError(
        f"supervisor did not write completion.json within {timeout_s}s "
        f"(objects: {sorted(s3.objects)})"
    )




def test_local_run_solver_requires_runs_bucket(
    reset_seams, local_env, docker_shim, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No GCP-named default on AWS: a missing TRID3NT_RUNS_BUCKET fails loudly."""
    monkeypatch.delenv("TRID3NT_RUNS_BUCKET", raising=False)
    s3 = FakeS3Client()
    storage.set_client(s3)
    uri = _seed_manifest(s3)
    with pytest.raises(storage.StorageError) as exc_info:
        run_solver(solver=_SOLVER, model_setup_uri=uri)
    assert "TRID3NT_RUNS_BUCKET" in str(exc_info.value)


def test_local_run_solver_rejects_plain_path(reset_seams, local_env, docker_shim) -> None:
    storage.set_client(FakeS3Client())
    with pytest.raises(SolverDispatchError):
        run_solver(solver=_SOLVER, model_setup_uri="/tmp/manifest.json")


def test_local_run_solver_stages_manifest_and_launches_docker(
    reset_seams, local_env: Path, docker_shim: Path
) -> None:
    """Manifest read from S3 through the boto3 seam, every ``inputs[]`` object staged
    into ``$TRID3NT_RUNS_DIR/<run_id>/`` (the ``gs_uri`` field name carries ``s3://``
    values, resolved by scheme), docker launched detached, handle returned at once."""
    s3 = FakeS3Client()
    storage.set_client(s3)
    uri = _seed_manifest(s3)

    handle = run_solver(solver=_SOLVER, model_setup_uri=uri, cores=2)

    # Typed handle, local-backend pinned, container name == run_id (cancel seam).
    assert isinstance(handle, ExecutionHandle)
    assert handle.solver == _SOLVER
    assert handle.cores == 2
    assert handle.workflow_name == LOCAL_DOCKER_WORKFLOW_NAME
    assert handle.workflow_location == "local"
    assert handle.workflows_execution_id == f"local-docker:{handle.run_id}"

    # Inputs staged into the rundir — including the gis/ subdirectory entry.
    rundir = local_env / handle.run_id
    assert (rundir / "t2d_river.cas").read_bytes() == b"[fake telemac steering]"
    assert (rundir / "gis" / "bed.tif").read_bytes() == b"FAKE_DEM_TIF"

    # Let the detached shim + supervisor finish (also guards thread leak),
    # THEN assert the recorded docker argv — the Popen is asynchronous, so
    # calls.log only exists once the shim has actually executed.
    _wait_for_completion_object(s3, handle.run_id)

    # Docker argv: the spec's declared network, then
    # --rm --name <run_id> -v <rundir>:/data -w /data <image>
    calls = (docker_shim / "calls.log").read_text().strip().splitlines()
    run_calls = [c for c in calls if c.startswith("run ")]
    assert len(run_calls) == 1, calls
    assert run_calls[0] == (
        f"run --cpus {max(container_default(), 2)} --network none --rm --name {handle.run_id} -v {rundir}:/data "
        "-w /data fake/telemac@sha256:" + "a" * 64
    ), run_calls[0]


def test_a_run_staged_under_an_id_launches_under_that_id(
    reset_seams, local_env: Path, docker_shim: Path
) -> None:
    s3 = FakeS3Client()
    storage.set_client(s3)
    uri = _seed_manifest(s3)
    staged = new_ulid()

    handle = solver_mod.submit_solver(_SOLVER, uri, 1, staged)

    assert handle.run_id == staged and (local_env / staged).is_dir()
    _wait_for_completion_object(s3, staged)


def test_the_model_facing_run_solver_takes_no_run_id() -> None:
    import inspect

    params = inspect.signature(run_solver).parameters
    assert "run_id" not in params


def test_local_manifest_gs_uri_field_with_gs_scheme_rejected(
    reset_seams, local_env: Path, docker_shim: Path
) -> None:
    """GCP decommissioned: a legacy ``gs://`` value in the ``gs_uri`` field is
    no longer resolvable (the GCS staging fallback is removed) — staging the
    run fails with a typed ``SolverDispatchError`` (unsupported scheme)."""
    s3 = FakeS3Client()
    storage.set_client(s3)
    manifest = {
        "inputs": [
            {"gs_uri": "gs://legacy-gcs-bucket/staged/t2d.cas", "dest": "t2d.cas"}
        ],
        "outputs": ["*.slf"],
    }
    s3.objects[("setup-bucket", "mixed/manifest.json")] = json.dumps(manifest).encode()

    with pytest.raises(SolverDispatchError):
        run_solver(
            solver=_SOLVER, model_setup_uri="s3://setup-bucket/mixed/manifest.json"
        )


def test_local_manifest_dest_traversal_rejected(
    reset_seams, local_env: Path, docker_shim: Path
) -> None:
    s3 = FakeS3Client()
    storage.set_client(s3)
    s3.objects[("setup-bucket", "evil/x")] = b"x"
    manifest = {
        "inputs": [{"gs_uri": "s3://setup-bucket/evil/x", "dest": "../../escape.txt"}],
        "outputs": [],
    }
    s3.objects[("setup-bucket", "evil/manifest.json")] = json.dumps(manifest).encode()
    with pytest.raises(SolverDispatchError) as exc_info:
        run_solver(solver=_SOLVER, model_setup_uri="s3://setup-bucket/evil/manifest.json")
    assert "escape" in str(exc_info.value)



#: The EXACT key set the local supervisor writes. The worker-entrypoint schema
#: PLUS two agent-side additions: the ``solver``
#: engine-identity field so read_run_diagnostics can recover the
#: engine directly instead of inferring it from the stdout field name, and the
#: ``code_sha`` / ``code_dirty`` stamp so a reader of this artifact
#: can ask whether the engine has changed since it ran, beside the ``image`` the
#: run launched on and the ``image_id`` docker held it under. All are written by the
#: supervisor, never by a worker, so a worker-written completion.json lacks them
#: and the readers of each fall back rather than requiring them.
_ENTRYPOINT_COMPLETION_KEYS = {
    "run_id",
    "status",
    "exit_code",
    "engine",
    "code_sha",
    "code_dirty",
    "image",
    "image_id",
    "image_digest",
    "telemac_stdout_uri",
    "telemac_stderr_uri",
    "output_uris",
    "started_at",
    "finished_at",
    "error",
}

#: What the TELEMAC spec's own ``classify_exit`` folds in on top. Named here
#: rather than absorbed into the set above: the schema a supervisor writes and
#: the extras a SPEC contributes are two different facts.
_SPEC_COMPLETION_EXTRAS = {"correct_end"}


@pytest.mark.asyncio
async def test_local_ok_path_completion_schema_outputs_and_wait(
    reset_seams, local_env: Path, docker_shim: Path
) -> None:
    s3 = FakeS3Client()
    storage.set_client(s3)
    uri = _seed_manifest(s3)

    handle = run_solver(solver=_SOLVER, model_setup_uri=uri)
    result = await wait_for_completion(handle, poll_interval_s=0)

    # RunResult: complete; output_uri is the runs PREFIX (kickoff-pinned).
    assert isinstance(result, RunResult)
    assert result.status == "complete"
    assert result.output_uri == f"s3://test-runs-bucket/{handle.run_id}/"
    assert result.run_id == handle.run_id
    assert result.handle_id == handle.handle_id

    # completion.json — EXACT entrypoint.py schema.
    completion = json.loads(
        s3.objects[("test-runs-bucket", f"{handle.run_id}/completion.json")]
    )
    assert set(completion.keys()) == (
        _ENTRYPOINT_COMPLETION_KEYS | _SPEC_COMPLETION_EXTRAS)
    assert completion["run_id"] == handle.run_id
    assert completion["status"] == "ok"
    assert completion["exit_code"] == 0
    assert completion["error"] is None
    assert completion["started_at"].endswith("Z")
    assert completion["finished_at"].endswith("Z")

    # outputs[] glob expansion uploaded (de-duplicated across the 2 patterns)
    # + stdout/stderr evidence uploaded alongside.
    expected_outputs = {
        f"s3://test-runs-bucket/{handle.run_id}/r2d_river.slf",
        f"s3://test-runs-bucket/{handle.run_id}/river.slf",
    }
    assert set(completion["output_uris"]) == expected_outputs
    assert completion["telemac_stdout_uri"] == (
        f"s3://test-runs-bucket/{handle.run_id}/telemac.stdout"
    )
    assert completion["telemac_stderr_uri"] == (
        f"s3://test-runs-bucket/{handle.run_id}/telemac.stderr"
    )
    assert (
        s3.objects[("test-runs-bucket", f"{handle.run_id}/r2d_river.slf")]
        == b"SLF_RESULT_BYTES"
    )
    assert b"stdout evidence" in s3.objects[
        ("test-runs-bucket", f"{handle.run_id}/telemac.stdout")
    ]


@pytest.mark.asyncio
async def test_local_error_path_always_writes_completion(
    reset_seams, local_env: Path, docker_shim: Path
) -> None:
    """Container crash (exit 2) → completion.json is STILL written
    (status="error", entrypoint parity) and wait surfaces SOLVER_FAILED."""
    (docker_shim / "behavior").write_text("fail")
    s3 = FakeS3Client()
    storage.set_client(s3)
    uri = _seed_manifest(s3)

    handle = run_solver(solver=_SOLVER, model_setup_uri=uri)
    result = await wait_for_completion(handle, poll_interval_s=0)

    assert result.status == "failed"
    assert result.error_code == "SOLVER_FAILED"
    assert result.error_message is not None
    assert "non-zero code 2" in result.error_message

    completion = json.loads(
        s3.objects[("test-runs-bucket", f"{handle.run_id}/completion.json")]
    )
    assert set(completion.keys()) == _ENTRYPOINT_COMPLETION_KEYS
    assert completion["status"] == "error"
    assert completion["exit_code"] == 2
    # stderr evidence still uploaded on the error path.
    assert b"stderr boom" in s3.objects[
        ("test-runs-bucket", f"{handle.run_id}/telemac.stderr")
    ]


@pytest.mark.asyncio
async def test_local_cancel_chain_docker_kill_plus_cancelled_completion(
    reset_seams, local_env: Path, docker_shim: Path
) -> None:
    """Invariant-8: cancelling the wait coroutine issues ``docker kill
    <run_id>`` and the supervisor writes the status="cancelled" completion —
    all well inside the ≤30 s budget — then CancelledError re-raises."""
    (docker_shim / "behavior").write_text("hang")
    s3 = FakeS3Client()
    storage.set_client(s3)
    uri = _seed_manifest(s3)

    handle = run_solver(solver=_SOLVER, model_setup_uri=uri)
    run = solver_mod._LOCAL_RUNS[handle.run_id]  # grab before the pop

    cancel_started = time.monotonic()
    task = asyncio.create_task(wait_for_completion(handle, poll_interval_s=0))
    await asyncio.sleep(0.2)  # let the poll loop start
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    # docker stop was issued against the container name (== run_id), with the grace.
    calls = (docker_shim / "calls.log").read_text()
    assert f"stop --time {solver_mod.GRACEFUL_STOP_S} {handle.run_id}" in calls

    # The supervisor wakes on the killed process and writes the cancelled
    # completion; total cancel-to-terminal well under the 30 s NFR-R-3 budget.
    completion = _wait_for_completion_object(s3, handle.run_id, timeout_s=15.0)
    elapsed = time.monotonic() - cancel_started
    assert elapsed < 30.0, f"cancel chain took {elapsed:.1f}s (NFR-R-3 budget is 30s)"
    assert set(completion.keys()) == (
        _ENTRYPOINT_COMPLETION_KEYS | _SPEC_COMPLETION_EXTRAS | {"stopped", "cancel_reason", "cancel_strength"})
    assert completion["status"] == "cancelled"
    assert (completion["cancel_reason"], completion["cancel_strength"]) == ("USER_STOP", "graceful")
    run.supervisor.join(timeout=5.0)

    # A fresh wait on the same handle maps the cancelled completion to a
    # RunResult{status="cancelled"} (post-cancel observability).
    result = await wait_for_completion(handle, poll_interval_s=0)
    assert result.status == "cancelled"
    assert result.cancellation_reason


@pytest.mark.asyncio
async def test_local_wait_has_no_time_limit_and_only_a_cancel_ends_it(
    reset_seams, local_env: Path, docker_shim: Path
) -> None:
    (docker_shim / "behavior").write_text("hang")
    s3 = FakeS3Client()
    storage.set_client(s3)
    uri = _seed_manifest(s3)

    handle = run_solver(solver=_SOLVER, model_setup_uri=uri)
    run = solver_mod._LOCAL_RUNS[handle.run_id]
    # Nothing but the cancel ends a hanging run: the wait is still going when the caller stops waiting.
    with pytest.raises(asyncio.TimeoutError):
        await asyncio.wait_for(wait_for_completion(handle, poll_interval_s=0), timeout=1.5)

    assert f"stop --time {solver_mod.GRACEFUL_STOP_S} {handle.run_id}" in (docker_shim / "calls.log").read_text()
    completion = _wait_for_completion_object(s3, handle.run_id, timeout_s=15.0)
    assert completion["status"] == "cancelled"
    run.supervisor.join(timeout=5.0)


def test_a_graceful_cancel_reads_graceful_and_a_worker_still_up_at_the_grace_reads_forced(
    reset_seams, local_env: Path, docker_shim: Path
) -> None:
    from trid3nt.solver.stop import Cancelled

    (docker_shim / "behavior").write_text("hang")
    s3 = FakeS3Client()
    storage.set_client(s3)
    uri = _seed_manifest(s3)

    handle = run_solver(solver=_SOLVER, model_setup_uri=uri)
    assert solver_mod.cancel(handle.run_id, reason="TIME_BUDGET") == Cancelled(handle.run_id, "TIME_BUDGET", "graceful")
    done = _wait_for_completion_object(s3, handle.run_id, timeout_s=15.0)
    assert (done["status"], done["cancel_reason"], done["cancel_strength"]) == ("cancelled", "TIME_BUDGET", "graceful")

    (docker_shim / "stubborn").write_text("")
    stubborn = run_solver(solver=_SOLVER, model_setup_uri=uri)
    assert solver_mod.cancel(stubborn.run_id) == Cancelled(stubborn.run_id, "USER_STOP", "forced")
    assert _wait_for_completion_object(s3, stubborn.run_id, timeout_s=15.0)["cancel_strength"] == "forced"


def test_a_forced_cancel_is_docker_kill_and_reads_forced_whatever_the_worker_did(
    reset_seams, local_env: Path, docker_shim: Path
) -> None:
    (docker_shim / "behavior").write_text("hang")
    s3 = FakeS3Client()
    storage.set_client(s3)
    handle = run_solver(solver=_SOLVER, model_setup_uri=_seed_manifest(s3))

    outcome = solver_mod.cancel(handle.run_id, force=True, reason="SCRIPT_CHILD_KILLED")

    assert (outcome.reason, outcome.strength) == ("SCRIPT_CHILD_KILLED", "forced")
    assert f"kill {handle.run_id}" in (docker_shim / "calls.log").read_text()
    assert "stop --time" not in (docker_shim / "calls.log").read_text()


def test_the_launch_runs_the_digest_and_the_bound_lock_pins_it_for_the_next_launch(
    reset_seams, local_env: Path, docker_shim: Path, tmp_path: Path
) -> None:
    from trid3nt.solver import images
    from trid3nt.workspace.lock import Lock

    (tmp_path / "case").mkdir()
    lock = Lock(tmp_path / "case")
    token = images.bind_lock(lock)
    s3 = FakeS3Client()
    storage.set_client(s3)
    uri = _seed_manifest(s3)
    try:
        ids = [run_solver(solver=_SOLVER, model_setup_uri=uri).run_id for _ in range(2)]
    finally:
        images.reset_lock(token)
    for run_id in ids:
        _wait_for_completion_object(s3, run_id)

    pin = "fake/telemac@sha256:" + "a" * 64
    assert lock.data["images"] == {"fake/telemac:test": pin}
    launches = [line for line in (docker_shim / "calls.log").read_text().splitlines() if line.startswith("run ")]
    assert len(launches) == 2 and all(f" {pin}" in line and "fake/telemac:test" not in line for line in launches)


def test_a_pinned_digest_docker_lacks_refuses_by_name_and_never_falls_back_to_the_tag(
    reset_seams, local_env: Path, docker_shim: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from trid3nt.solver import images
    from trid3nt.solver.solver import EngineImageMissing
    from trid3nt.workspace.lock import Lock

    (tmp_path / "case").mkdir()
    lock = Lock(tmp_path / "case")
    lock.data["images"] = {"fake/telemac:test": "fake/telemac@sha256:" + "b" * 64}
    monkeypatch.setattr(images, "_held", lambda reference: False)
    token = images.bind_lock(lock)
    s3 = FakeS3Client()
    storage.set_client(s3)
    try:
        with pytest.raises(EngineImageMissing, match="b" * 64):
            run_solver(solver=_SOLVER, model_setup_uri=_seed_manifest(s3))
    finally:
        images.reset_lock(token)
    calls = docker_shim / "calls.log"
    assert not [line for line in (calls.read_text().splitlines() if calls.exists() else []) if line.startswith("run ")]


@pytest.mark.asyncio
async def test_a_stop_ends_the_wait_as_the_stop_with_the_last_step_and_what_the_run_wrote(
    reset_seams, local_env: Path, docker_shim: Path
) -> None:
    from trid3nt.solver.solver import dispatch_and_wait
    from trid3nt.solver.stop import SolveStopped

    (docker_shim / "behavior").write_text("steps")
    s3 = FakeS3Client()
    storage.set_client(s3)
    uri = _seed_manifest(s3)

    task = asyncio.ensure_future(dispatch_and_wait(
        solver=_SOLVER, manifest_uri=uri, cores=1, module="telemac2d", label="x", sheet={}))
    for _ in range(100):
        await asyncio.sleep(0.05)
        runs = list(solver_mod._LOCAL_RUNS.values())
        if runs and runs[0].stdout_path.exists() and runs[0].stdout_path.stat().st_size:
            break
    run_id = runs[0].run_id
    task.cancel()
    with pytest.raises(SolveStopped) as stop:
        await task

    assert stop.value.run_id == run_id and isinstance(stop.value, asyncio.CancelledError)
    assert stop.value.at == "step 500, t = 367.5 s" and stop.value.started_at
    assert stop.value.sentence() == "stopped by the user at step 500, t = 367.5 s"
    completion = json.loads(s3.objects[("test-runs-bucket", f"{run_id}/completion.json")])
    assert completion["status"] == "cancelled"
    assert s3.objects[("test-runs-bucket", f"{run_id}/r2d_river.slf")] == b"SLF_PARTIAL_BYTES"
