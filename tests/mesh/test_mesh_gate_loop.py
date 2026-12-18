"""The mesh under construction: put on the map, its probes warned forward to the run gate, then accepted.

No object store, no live session, no container: a fake emitter stands in for the map. Pinned: a build asks nothing,
a stated edge over the mesh or solve limit refuses before anything is built (AUTO or not), and no tool edits a mesh."""

from __future__ import annotations

import mesh_builds
import pytest

from trid3nt.inputs import review
from trid3nt.mesh import gate as mesh_gate
from trid3nt.mesh.artifact import MeshArtifact
from trid3nt.mesh.meshers import MeshToolError
from trid3nt.mesh.session import MeshSession
from trid3nt.mesh.tool import mesh_op, tool
from trid3nt.render import emission as pe
from trid3nt.tools import TOOL_REGISTRY

_AOI = (-83.50, 35.00, -83.40, 35.09)


class _FakeEmitter:
    """Minimal emitter: records envelopes, layers and map commands."""

    def __init__(self, session_id: str = "sess-mesh-gate") -> None:
        self.session_id = session_id
        self.sent: list[tuple[str, object]] = []
        self.layers: list[object] = []
        self.commands: list[tuple[str, object]] = []

    async def send_envelope(self, message_type: str, payload: object) -> None:
        self.sent.append((message_type, payload))

    async def add_loaded_layer(self, layer: object) -> None:
        self.layers.append(layer)

    async def emit_map_command(self, name: str, payload: object) -> None:
        self.commands.append((name, payload))


def _recipe(**over):
    ask = {"mesher": "reg_grid", "kind": "structured_grid", "extent": _AOI, "build": {"resolution_m": 400.0}}
    ask.update(over)
    return tool.build_mesh(**ask)


def _session(tmp_path, **over) -> MeshSession:
    return MeshSession(_recipe(**over), workdir=tmp_path)


@pytest.fixture(autouse=True)
def _warnings():
    token = review.bind_warnings()
    yield
    review.unbind_warnings(token)


def test_no_tool_edits_a_mesh_at_a_gate():
    assert "mesh_op" not in TOOL_REGISTRY
    assert not hasattr(mesh_gate, "active_mesh_session")


@pytest.mark.asyncio
async def test_a_build_asks_nothing_puts_the_mesh_on_the_map_and_warns_its_probes(tmp_path, monkeypatch):
    """With AUTO off a person answers the run gate next, so the mesh is shown and its probes ride with that gate."""
    fake = _FakeEmitter()
    monkeypatch.setattr(pe, "current_emitter", lambda: fake)

    art = await mesh_gate.gate_mesh_build(_session(tmp_path), tool_name="telemac_dye_release")

    assert isinstance(art, MeshArtifact)
    assert fake.layers and fake.sent == []
    warned = [caution.text for caution in review.take_warnings()]
    assert any("telemac_dye_release mesh:" in text and "nodes" in text for text in warned)


@pytest.mark.asyncio
async def test_auto_builds_inline_showing_nothing(tmp_path, monkeypatch, user_settings):
    user_settings(AUTO=True)
    fake = _FakeEmitter()
    monkeypatch.setattr(pe, "current_emitter", lambda: fake)

    assert isinstance(await mesh_gate.gate_mesh_build(_session(tmp_path), tool_name="x"), MeshArtifact)
    assert not fake.layers and review.take_warnings() == ()


@pytest.mark.asyncio
async def test_a_build_with_no_session_still_builds(tmp_path, monkeypatch):
    monkeypatch.setattr(pe, "current_emitter", lambda: None)
    assert isinstance(await mesh_gate.gate_mesh_build(_session(tmp_path), tool_name="x"), MeshArtifact)


def _over(tmp_path, resolution_m=40.0) -> MeshSession:
    return _session(tmp_path, build={"resolution_m": resolution_m})


@pytest.mark.asyncio
@pytest.mark.parametrize("auto", [False, True])
async def test_over_the_limit_refuses_before_any_build_naming_the_limit(tmp_path, monkeypatch, user_settings, auto):
    user_settings(AUTO=auto, MESH_MAX_NODES=1000)
    fake = _FakeEmitter()
    monkeypatch.setattr(pe, "current_emitter", lambda: fake)
    session = _over(tmp_path)

    with pytest.raises(MeshToolError) as excinfo:
        await mesh_gate.gate_mesh_build(session, tool_name="telemac_dye_release")

    assert excinfo.value.error_code == "MESH_TOO_LARGE"
    assert "MESH_MAX_NODES" in str(excinfo.value) and "resolution_m" in str(excinfo.value)
    assert session._mesh is None and fake.sent == [] and not fake.layers


@pytest.mark.asyncio
async def test_under_the_limit_builds(tmp_path, monkeypatch, user_settings):
    user_settings(MESH_MAX_NODES=1_000_000)
    monkeypatch.setattr(pe, "current_emitter", lambda: _FakeEmitter())
    assert isinstance(await mesh_gate.gate_mesh_build(_over(tmp_path), tool_name="x"), MeshArtifact)


@pytest.mark.asyncio
async def test_over_the_solve_budget_refuses_naming_the_budget(tmp_path, monkeypatch, user_settings):
    user_settings(SOLVE_BUDGET_S=1000)
    monkeypatch.setattr(pe, "current_emitter", lambda: _FakeEmitter())
    session = _over(tmp_path)
    session.solve_estimate = mesh_builds.a_second_per_node

    with pytest.raises(MeshToolError) as excinfo:
        await mesh_gate.gate_mesh_build(session, tool_name="telemac_dye_release")

    assert excinfo.value.error_code == "SOLVE_OVER_BUDGET"
    assert "SOLVE_BUDGET_S" in str(excinfo.value) and session._mesh is None


def test_every_mesher_builds_through_one_path(tmp_path):
    lattice = MeshSession(_recipe(), workdir=tmp_path / "grid")
    triangulated = MeshSession(
        tool.build_mesh(mesher="om2d", kind="unstructured_tri", extent=_AOI, build={"h0": 60.0},
                        ops=[mesh_op("laplacian2")]),
        workdir=tmp_path / "tri")
    assert lattice.recipe.numbered() == []
    assert triangulated.recipe.numbered() == ["0: mesh_op('laplacian2')"]
