"""The runtime credential resolver over the credential each row declares.

Resolution order (the session cache over the row's env var, a public tool
resolving to None), the session-cache lifecycle with blank inputs ignored, the
``secret-add`` handler writing the pushed value into that cache without
Persistence and without a file vault, and the rows the keys form offers."""

from __future__ import annotations

import asyncio

import pytest

from trid3nt.credentials import resolver
from trid3nt_contracts.secrets import SecretAddEnvelopePayload


@pytest.fixture(autouse=True)
def _clean_cache():
    resolver._SESSION_CREDENTIALS.clear()
    yield
    resolver._SESSION_CREDENTIALS.clear()




def test_session_cache_resolves_for_keyed_tool():
    resolver.set_session_credential("sess-1", "firms", "cache-key")
    assert resolver.resolve_credential("sess-1", "nasa.firms.active_fire") == "cache-key"


def test_env_fallback_when_no_cache(monkeypatch):
    monkeypatch.setenv("TRID3NT_FIRMS_MAP_KEY", "env-key")
    assert resolver.resolve_credential("sess-1", "nasa.firms.active_fire") == "env-key"


def test_session_cache_beats_env(monkeypatch):
    monkeypatch.setenv("TRID3NT_FIRMS_MAP_KEY", "env-key")
    resolver.set_session_credential("sess-1", "firms", "cache-key")
    assert resolver.resolve_credential("sess-1", "nasa.firms.active_fire") == "cache-key"


def test_shared_cds_credential_resolves_for_both_tools(monkeypatch):
    monkeypatch.setenv("TRID3NT_COPERNICUS_CDS_API_KEY", "cds-env")
    # ERA5 and GTSM state the SAME credential name, so one key serves both.
    assert resolver.resolve_credential("s", "copernicus.reanalysis_era5_single_levels") == "cds-env"
    assert resolver.resolve_credential("s", "copernicus.sis_water_level_change_timeseries_cmip6") == "cds-env"


def test_one_pushed_key_serves_every_row_naming_it():
    resolver.set_session_credential("s", "ecmwf_cds", "pushed")
    assert resolver.resolve_credential("s", "copernicus.reanalysis_era5_single_levels") == "pushed"
    assert resolver.resolve_credential("s", "copernicus.sis_water_level_change_timeseries_cmip6") == "pushed"


def test_keyed_credentials_are_the_rows_that_declare_one():
    creds = resolver.keyed_credentials()
    assert set(creds) == {"firms", "ecmwf_cds", "openaq", "airnow"}
    assert creds["airnow"].env_var == "TRID3NT_AIRNOW_API_KEY"
    assert not hasattr(creds["firms"], "signup_url")


def test_credential_for_public_tool_is_none():
    assert resolver.credential_for_tool("fetch_usgs_water_gauges") is None


def test_a_hook_reads_the_key_of_the_session_it_runs_for(monkeypatch):
    resolver.set_session_credential("sess-1", "firms", "cache-key")
    monkeypatch.delenv("TRID3NT_FIRMS_MAP_KEY", raising=False)
    assert resolver.stored_value("firms") is None
    token = resolver.bind_session("sess-1")
    try:
        assert resolver.stored_value("firms") == "cache-key"
        assert resolver.stored_value("airnow", "TRID3NT_NO_SUCH_VAR") is None
    finally:
        resolver.unbind_session(token)
    assert resolver.stored_value("firms") is None


def test_non_keyed_tool_resolves_none():
    assert resolver.resolve_credential("sess-1", "fetch_usgs_water_gauges") is None


def test_no_source_resolves_none(monkeypatch):
    monkeypatch.delenv("TRID3NT_FIRMS_MAP_KEY", raising=False)
    assert resolver.resolve_credential("sess-1", "nasa.firms.active_fire") is None




def test_clear_session_drops_entries():
    resolver.set_session_credential("sess-1", "firms", "k")
    resolver.clear_session("sess-1")
    assert resolver.session_provider_ids("sess-1") == frozenset()


def test_blank_inputs_are_ignored():
    resolver.set_session_credential("", "firms", "k")
    resolver.set_session_credential("sess-1", "", "k")
    resolver.set_session_credential("sess-1", "firms", "")
    assert resolver.session_provider_ids("sess-1") == frozenset()


def test_sessions_isolated():
    resolver.set_session_credential("sess-1", "firms", "k1")
    assert resolver.resolve_credential("sess-2", "nasa.firms.active_fire") is None




class _NullWebSocket:
    def __init__(self):
        self.sent = []

    async def send(self, raw):  # pragma: no cover - success path sends nothing
        self.sent.append(raw)


def test_handle_secret_add_writes_session_cache():
    from trid3nt_server.server import SessionState, _handle_secret_add
    from trid3nt_contracts.common import new_ulid

    ws = _NullWebSocket()
    state = SessionState(session_id=new_ulid())
    env = SecretAddEnvelopePayload(provider="firms", key_value="pushed-key", case_id=None)

    asyncio.run(_handle_secret_add(ws, state, env))

    assert resolver.resolve_credential(state.session_id, "nasa.firms.active_fire") == "pushed-key"
    # Success path emits no reply (no secrets-list, no vault write).
    assert ws.sent == []


def test_language_model_key_reaches_the_env_and_nothing_else(tmp_path, monkeypatch, caplog):
    """A pushed key lives in process memory only: no file under the daemon's
    home or working directory and no log line ever carries it."""
    import logging

    from trid3nt_server.server import SessionState, _handle_secret_add
    from trid3nt_contracts.common import new_ulid
    from trid3nt_contracts.secrets import LANGUAGE_MODEL_CREDENTIAL

    sentinel_llm = "SENTINEL-llm-7f3a9c"
    sentinel_source = "SENTINEL-source-2b8e1d"
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("TRID3NT_OPENAI_API_KEY", raising=False)
    caplog.set_level(logging.DEBUG)

    ws = _NullWebSocket()
    state = SessionState(session_id=new_ulid())
    for provider, value in ((LANGUAGE_MODEL_CREDENTIAL, sentinel_llm), ("firms", sentinel_source)):
        env = SecretAddEnvelopePayload(provider=provider, key_value=value, case_id=None)
        asyncio.run(_handle_secret_add(ws, state, env))

    import os

    assert os.environ["TRID3NT_OPENAI_API_KEY"] == sentinel_llm
    assert resolver.resolve_credential(state.session_id, "nasa.firms.active_fire") == sentinel_source
    assert LANGUAGE_MODEL_CREDENTIAL not in resolver.session_provider_ids(state.session_id)
    assert ws.sent == []
    for sentinel in (sentinel_llm, sentinel_source):
        assert sentinel not in caplog.text
        for path in tmp_path.rglob("*"):
            if path.is_file():
                assert sentinel.encode() not in path.read_bytes(), path
