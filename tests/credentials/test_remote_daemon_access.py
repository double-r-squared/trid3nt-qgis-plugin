"""Remote-daemon access: endpoint advertisement over the always-on token gate.

The ``auth-ack`` carries an optional ``endpoints`` object, so a client holding
only the WS URL learns ``http_base`` - from the advertised env
values, else derived from the connection's own address. Every handshake here
presents the token first: a wrong or absent one closes AUTH_FAILED. Offline."""

from __future__ import annotations

import json

import pytest

from trid3nt_contracts.auth import AdvertisedEndpoints, AuthAckEnvelope
from trid3nt_contracts.common import new_ulid

from trid3nt.credentials.auth_handshake import (
    ADVERTISED_HTTP_PORT_DEFAULT,
    LOCAL_SINGLE_USER_ID,
    build_auth_ack,
    configured_access_token,
    derive_advertised_endpoints,
    verify_access_token,
)

#: The token every handshake case here presents, set on the env override so no
#: case reads the dev box's own minted config file.
GATE_TOKEN = "s3cr3t"

# Env keys the tests toggle -- cleared before each test so a stray export on
# the dev box can never leak into (or out of) a case.
_REMOTE_ENV_KEYS = (
    "TRID3NT_ADVERTISED_HTTP_BASE",
    "TRID3NT_ACCESS_TOKEN",
    "TRID3NT_AGENT_HTTP_PORT",
    "TRID3NT_HOME",
)


@pytest.fixture(autouse=True)
def _clean_remote_env(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    """Start every test from a KNOWN-clean remote-access env, with the config
    home pointed at an empty tmp dir so nothing reads the box's own token."""
    for key in _REMOTE_ENV_KEYS:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("TRID3NT_HOME", str(tmp_path))




def test_derive_endpoints_from_connection_host() -> None:
    """No env override: the base derives from the connected-TO host + port.

    A laptop dialing 100.64.0.1:8765 over the tailnet connected TO 100.64.0.1
    on the server side, so the server hands back that exact host.
    """
    ep = derive_advertised_endpoints("100.64.0.1")
    assert ep is not None
    assert ep.http_base == f"http://100.64.0.1:{ADVERTISED_HTTP_PORT_DEFAULT}"


def test_derive_endpoints_default_port_is_8766() -> None:
    """The known port is the agent's 8766 (http)."""
    assert ADVERTISED_HTTP_PORT_DEFAULT == 8766
    ep = derive_advertised_endpoints("10.0.0.5")
    assert ep is not None
    assert ep.http_base.endswith(":8766")


def test_derive_endpoints_ipv6_host_is_bracketed() -> None:
    """A bare IPv6 literal is bracketed so the :port suffix is unambiguous."""
    ep = derive_advertised_endpoints("fd7a:115c:a1e0::1")
    assert ep is not None
    assert ep.http_base == "http://[fd7a:115c:a1e0::1]:8766"


def test_derive_endpoints_http_port_follows_agent_http_port_env(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The advertised http_base tracks the ACTUAL listener port env."""
    monkeypatch.setenv("TRID3NT_AGENT_HTTP_PORT", "9999")
    ep = derive_advertised_endpoints("192.168.1.10")
    assert ep is not None
    assert ep.http_base == "http://192.168.1.10:9999"


def test_derive_endpoints_bad_http_port_env_falls_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An unparseable port env falls back to the 8766 default (never raises)."""
    monkeypatch.setenv("TRID3NT_AGENT_HTTP_PORT", "not-a-port")
    ep = derive_advertised_endpoints("192.168.1.10")
    assert ep is not None
    assert ep.http_base == "http://192.168.1.10:8766"




def test_derive_endpoints_env_override(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The env override wins unconditionally (reverse-proxy / custom hostname)."""
    monkeypatch.setenv("TRID3NT_ADVERTISED_HTTP_BASE", "https://api.example.com")
    ep = derive_advertised_endpoints("100.64.0.1")
    assert ep is not None
    assert ep.http_base == "https://api.example.com"


def test_derive_endpoints_env_override_with_no_host(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Env override applies even without a usable connection host."""
    monkeypatch.setenv("TRID3NT_ADVERTISED_HTTP_BASE", "https://api.example.com")
    ep = derive_advertised_endpoints(None)
    assert ep is not None
    assert ep.http_base == "https://api.example.com"


def test_derive_endpoints_absent_without_host_or_env() -> None:
    """No host AND no env override -> None (old-stub / offline path)."""
    assert derive_advertised_endpoints(None) is None
    assert derive_advertised_endpoints("") is None




def test_build_auth_ack_carries_endpoints() -> None:
    ep = AdvertisedEndpoints(http_base="http://100.64.0.1:8766")
    ack = build_auth_ack(endpoints=ep)
    assert ack.endpoints is not None
    assert ack.endpoints.http_base == "http://100.64.0.1:8766"


def test_build_auth_ack_endpoints_default_none() -> None:
    """The no-arg call still works; endpoints defaults None."""
    ack = build_auth_ack()
    assert ack.endpoints is None
    # Old-client / stub wire shape: the field is present-but-null, never a
    # credential, never breaks extra="forbid" round-trips.
    dumped = ack.model_dump(mode="json")
    assert dumped["endpoints"] is None
    assert "token" not in dumped


def test_auth_ack_round_trip_with_endpoints() -> None:
    """AuthAckEnvelope with endpoints survives a JSON round-trip (extra=forbid)."""
    ep = AdvertisedEndpoints(http_base="http://h:8766")
    ack = build_auth_ack(endpoints=ep)
    raw = ack.model_dump_json()
    back = AuthAckEnvelope.model_validate_json(raw)
    assert back.endpoints == ep


def test_auth_ack_old_wire_without_endpoints_parses() -> None:
    """An ack without the optional endpoints key still validates -> None."""
    old_wire = {"user_id": new_ulid()}
    back = AuthAckEnvelope.model_validate(old_wire)
    assert back.endpoints is None




def test_verify_access_token_fails_closed_without_a_token() -> None:
    """Nothing minted and no env override -> NOTHING matches, the gate refuses.
    The daemon mints at start, so this is only ever a misconfigured box."""
    assert configured_access_token() is None
    assert verify_access_token(None) is False
    assert verify_access_token("") is False
    assert verify_access_token("whatever") is False


def test_verify_access_token_match(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TRID3NT_ACCESS_TOKEN", GATE_TOKEN)
    assert configured_access_token() == GATE_TOKEN
    assert verify_access_token(GATE_TOKEN) is True


def test_verify_access_token_mismatch(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TRID3NT_ACCESS_TOKEN", GATE_TOKEN)
    assert verify_access_token("wrong") is False
    assert verify_access_token("") is False
    assert verify_access_token(None) is False




class _FakeWebSocket:
    """Stand-in for ``ServerConnection`` with send / close / local_address.

    ``local_address`` is the (host, port) the CLIENT connected TO on the server
    side -- the derivation source for the advertised endpoints.
    """

    def __init__(self, local_address: tuple | None = ("100.64.0.1", 8765)) -> None:
        self.sent: list[dict] = []
        self.local_address = local_address
        self.closed_with: tuple[int, str] | None = None

    async def send(self, raw) -> None:
        self.sent.append(json.loads(raw))

    async def close(self, code: int = 1000, reason: str = "") -> None:
        self.closed_with = (code, reason)


def _sent_types(ws: _FakeWebSocket) -> list[str]:
    return [e.get("type") for e in ws.sent]


@pytest.fixture()
def _gate(monkeypatch: pytest.MonkeyPatch):
    """Arm the gate with a known token for the handshake cases."""
    monkeypatch.setenv("TRID3NT_ACCESS_TOKEN", GATE_TOKEN)


@pytest.fixture()
def _no_persistence():
    """Run the server handshake helpers with the M1 in-memory (None) path."""
    from trid3nt_server.server import set_persistence

    set_persistence(None)
    yield
    set_persistence(None)


@pytest.mark.asyncio
async def test_handle_auth_token_advertises_derived_endpoints(
    _no_persistence, _gate
) -> None:
    """auth-ack carries endpoints derived from the connection's local address."""
    from trid3nt_server.server import SessionState, _handle_auth_token

    state = SessionState(session_id=new_ulid())
    ws = _FakeWebSocket(local_address=("100.64.0.1", 8765))
    await _handle_auth_token(ws, state, {"token": GATE_TOKEN})

    assert _sent_types(ws) == ["auth-ack"]
    payload = ws.sent[0]["payload"]
    assert payload["endpoints"] == {"http_base": "http://100.64.0.1:8766"}
    assert ws.closed_with is None


@pytest.mark.asyncio
async def test_handle_auth_token_absent_endpoints_for_socket_without_address(
    _no_persistence, _gate
) -> None:
    """A fake socket with no local_address + no env -> endpoints absent (None).

    This is the old-stub path: nothing changes on the wire for a client that
    connected through a transport we cannot introspect.
    """
    from trid3nt_server.server import SessionState, _handle_auth_token

    state = SessionState(session_id=new_ulid())
    ws = _FakeWebSocket(local_address=None)
    await _handle_auth_token(ws, state, {"token": GATE_TOKEN})

    assert _sent_types(ws) == ["auth-ack"]
    assert ws.sent[0]["payload"]["endpoints"] is None


@pytest.mark.asyncio
async def test_correct_token_binds(_no_persistence, _gate) -> None:
    """Matching token -> auth-ack, no close, the fixed identity bound."""
    from trid3nt_server.server import SessionState, _handle_auth_token

    state = SessionState(session_id=new_ulid())
    ws = _FakeWebSocket()
    await _handle_auth_token(ws, state, {"token": GATE_TOKEN})

    assert _sent_types(ws) == ["auth-ack"]
    assert ws.closed_with is None
    assert state.auth_handshake_complete is True
    assert state.authenticated_user_id == LOCAL_SINGLE_USER_ID


@pytest.mark.asyncio
async def test_wrong_token_typed_close(_no_persistence, _gate) -> None:
    """Wrong token -> AUTH_FAILED error + 1008 close, NO auth-ack, no bind."""
    from trid3nt_server.server import SessionState, _handle_auth_token

    state = SessionState(session_id=new_ulid())
    ws = _FakeWebSocket()
    await _handle_auth_token(ws, state, {"token": "wrong"})

    assert _sent_types(ws) == ["error"]
    assert ws.sent[0]["payload"]["error_code"] == "AUTH_FAILED"
    assert ws.closed_with == (1008, "AUTH_FAILED")
    assert state.auth_handshake_complete is False
    assert state.authenticated_user_id is None


@pytest.mark.asyncio
async def test_token_less_auth_envelope_typed_close(
    _no_persistence, _gate
) -> None:
    """An empty token is not the secret: same typed refusal, no bind."""
    from trid3nt_server.server import SessionState, _handle_auth_token

    state = SessionState(session_id=new_ulid())
    ws = _FakeWebSocket()
    await _handle_auth_token(ws, state, {"token": ""})

    assert _sent_types(ws) == ["error"]
    assert ws.sent[0]["payload"]["error_code"] == "AUTH_FAILED"
    assert ws.closed_with == (1008, "AUTH_FAILED")
    assert state.auth_handshake_complete is False


@pytest.mark.asyncio
async def test_pre_handshake_envelope_is_refused(_no_persistence, _gate) -> None:
    """Skipping auth-token is not a bypass: the first other envelope is refused
    with the same typed close and never dispatched."""
    from trid3nt_server.server import SessionState, reject_auth_handshake

    state = SessionState(session_id=new_ulid())
    ws = _FakeWebSocket()
    await reject_auth_handshake(ws, state.session_id)

    assert _sent_types(ws) == ["error"]
    assert ws.sent[0]["payload"]["error_code"] == "AUTH_FAILED"
    assert ws.closed_with == (1008, "AUTH_FAILED")
    assert state.auth_handshake_complete is False
