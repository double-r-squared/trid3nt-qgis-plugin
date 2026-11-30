"""Shared pytest fixtures for the agent-service test suite.

``TOOL_REGISTRY`` is a module-level singleton, so a test that mutates it goes
through the ``clear_registry_for_tests`` helper inside a fixture rather than
relying on import ordering."""

from __future__ import annotations

import os
import sys
from typing import Any

import pytest

# The test-only helpers beside this file (``door_client``) are imported by name
# from every slice; nothing puts their directory on the path but this.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from trid3nt import tools as agent_tools

# The suite runs wired as the daemon is: the harness's gate answers the SDK's review and its tools are registered.
import trid3nt_harness  # noqa: E402,F401


@pytest.fixture(autouse=True)
def user_settings(monkeypatch, tmp_path_factory):
    """The user settings file of every test is its own: ``user_settings(NAME=value)`` writes it whole over the suite's
    scripted provider (``NAME=None`` leaves a name out), so a run on this box never reads the developer's.

    The config home moves by its environment variable, which reaches the mesh child; a patched reader would not cross."""
    import json

    home = tmp_path_factory.mktemp("trid3nt_home")
    monkeypatch.setenv("TRID3NT_HOME", str(home))
    path = home / "settings.json"

    def write(**values):
        held = {"MODEL_PROVIDER": "scripted", **values}
        path.write_text(json.dumps({name: value for name, value in held.items() if value is not None}))

    # The runtime default provider is openai; the suite's is scripted, and a test states another with user_setting.
    write()
    return write


@pytest.fixture(autouse=True)
def docker_on_this_box(monkeypatch):
    """The docker host of every test is this box, so no test asks docker."""
    import os

    from trid3nt.solver import cores

    monkeypatch.setattr(cores, "_HOST", (os.cpu_count() or 1, True))


# Shared in-memory S3 double (GCP decommissioned — cache shim is S3-only).
#
# The cache read-through (``trid3nt.sources.cache``) and every tool
# download-helper build their boto3 S3 client lazily via ``boto3.client``.
# Tests that exercise the cache miss/hit/write paths monkeypatch that factory
# to this in-memory double so no AWS credentials / network are needed and the
# old injected ``google.cloud.storage`` client seam is fully retired.


class _S3Body:
    def __init__(self, data: bytes) -> None:
        self._data = data

    def read(self) -> bytes:
        return self._data


class InMemoryS3Client:
    """Minimal in-memory boto3 S3 client double.

    ``store`` is keyed by the object KEY alone - the bucket name is recorded but is
    never part of the lookup."""

    def __init__(self) -> None:
        self.store: dict[str, bytes] = {}
        self.last_put: dict[str, Any] | None = None

    def get_object(self, *, Bucket: str, Key: str) -> dict[str, Any]:
        from botocore.exceptions import ClientError

        try:
            data = self.store[Key]
        except KeyError:
            raise ClientError(
                {"Error": {"Code": "NoSuchKey", "Message": "not found"}},
                "GetObject",
            )
        return {"Body": _S3Body(data)}

    def put_object(
        self, *, Bucket: str, Key: str, Body: bytes, ContentType: str | None = None
    ) -> dict[str, Any]:
        self.store[Key] = Body
        self.last_put = {"Bucket": Bucket, "Key": Key, "ContentType": ContentType}
        return {}


@pytest.fixture()
def fake_s3(monkeypatch: pytest.MonkeyPatch) -> InMemoryS3Client:
    """Monkeypatch ``boto3.client('s3', ...)`` to a shared in-memory double.

    Every ``boto3.client('s3', ...)`` in the process under test resolves to the same
    instance, which is returned for seeding and inspection."""
    import boto3

    client = InMemoryS3Client()

    def _factory(service_name: str, *args: Any, **kwargs: Any) -> InMemoryS3Client:
        assert service_name == "s3", f"unexpected boto3 service {service_name!r}"
        return client

    monkeypatch.setattr(boto3, "client", _factory)
    return client


@pytest.fixture()
def user_setting():
    """Change this test's settings file in place: ``user_setting(NAME=value)`` states a value, ``NAME=None`` drops it."""
    import json

    from trid3nt.settings import user_file

    def write(**values):
        path = user_file()
        held = json.loads(path.read_text()) if path.is_file() else {}
        for name, value in values.items():
            if value is None:
                held.pop(name, None)
            else:
                held[name] = value
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(held))

    return write


@pytest.fixture(autouse=True)
def _reset_fake_llm_harness():
    """Reset the scripted-adapter test harness around every test.

    Prevents an installed fake-turn source (``fake_llm``) from leaking across
    tests. Cheap no-op when the harness was never installed.
    """
    from trid3nt_harness.model.adapters import scripted_adapter as _sa

    _sa.reset_harness()
    yield
    _sa.reset_harness()


@pytest.fixture()
def fake_llm(monkeypatch: pytest.MonkeyPatch):
    """Fake model provider for the agent-loop tests.

    Pins the MODEL_PROVIDER setting to scripted so the REAL server dispatch routes to the
    scripted adapter, and returns a handle over the fake turns and recorded calls."""
    import json

    from trid3nt.settings import user_file
    from trid3nt_harness.model.adapters import scripted_adapter as sa

    path = user_file()
    held = json.loads(path.read_text()) if path.is_file() else {}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({**held, "MODEL_PROVIDER": "scripted"}))
    sa.reset_harness()

    class _FakeLLM:
        def script(self, turns):
            sa.install_harness(list(turns))
            return self

        def on_call(self, fn):
            sa.install_harness(fn)
            return self

        @property
        def calls(self):
            return sa.harness_calls()

        text = staticmethod(sa.text_turn)
        call = staticmethod(sa.call_turn)
        parallel = staticmethod(sa.calls_turn)
        raise_ = staticmethod(sa.raise_turn)

    return _FakeLLM()


@pytest.fixture()
def empty_registry():
    """Yield a context where ``TOOL_REGISTRY`` is empty; restore on teardown.

    Without it the eager package imports collide with a test's fixture-registered
    tool."""
    saved = dict(agent_tools.TOOL_REGISTRY)
    agent_tools.clear_registry_for_tests()
    try:
        yield agent_tools.TOOL_REGISTRY
    finally:
        agent_tools.clear_registry_for_tests()
        agent_tools.TOOL_REGISTRY.update(saved)
