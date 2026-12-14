"""The mesh under construction, put on the map with the probes it is judged on fed forward as warnings."""

from __future__ import annotations

import logging
from typing import Any, Mapping

from trid3nt.inputs.review import resolve_input_gate_mode, warn
from trid3nt.mesh.artifact import MeshArtifact
from trid3nt.mesh.session import MeshSession, to_build_thread

logger = logging.getLogger("trid3nt.mesh.gate")

__all__ = [
    "gate_mesh_build",
    "present_mesh",
    "render_probe_lines",
]

async def present_mesh(session: MeshSession) -> dict[str, Any]:
    """Put the mesh on the map and read it -> the layer, the probes, the recipe.

    The display face is an MDAL mesh layer, which is what makes it editable."""
    from trid3nt.render.layer_uri_emit import publish_input_layer
    from trid3nt.render.emission import current_emitter

    layer = await to_build_thread(session.snapshot)
    emitter = current_emitter()
    await publish_input_layer(emitter, layer)
    if emitter is not None and layer.bbox:
        try:
            await emitter.emit_map_command("zoom-to", {"bbox": list(layer.bbox)})
        except Exception as exc:  # noqa: BLE001 -- the zoom is a nicety
            logger.warning("mesh gate zoom-to failed: %s", exc)
    return {
        "mesh_id": session.mesh_id,
        "mesher": session.mesher.name,
        "layer_id": layer.layer_id,
        "display_uri": layer.uri,
        "probes": session.probes(),
        "recipe": session.recipe.to_json(),
    }


def render_probe_lines(probes: Mapping[str, Any]) -> list[str]:
    """The probe readout the gate card quotes, one measured fact per line."""
    lines = [f"{probes.get('node_count', 0)} nodes / "
             f"{probes.get('element_count', 0)} elements, "
             f"{probes.get('crs_authid', '?')}",
             ("bed painted" if probes.get("has_bed") else "NO bed painted")]
    edges = probes.get("edge_length_m") or {}
    if edges:
        lines.append(f"edge length {edges.get('min', 0.0):.1f} - "
                     f"{edges.get('max', 0.0):.1f} m (mean "
                     f"{edges.get('mean', 0.0):.1f} m)")
    if probes.get("min_angle_deg") is not None:
        lines.append(f"min angle {float(probes['min_angle_deg']):.1f} deg")
    if probes.get("boundary_edges") is not None:
        lines.append(f"{probes['boundary_edges']} boundary edges in "
                     f"{probes.get('boundary_loops', 0)} loop(s)")
    if probes.get("cells_realized_by_engine"):
        lines.append("cells are realized by the engine from the staged "
                     "authoring inputs, so no edge or angle was measured here")
    return lines


async def gate_mesh_build(session: MeshSession, *, tool_name: str) -> MeshArtifact:
    """Build the demanded mesh -> the accepted :class:`MeshArtifact`.

    Where a person will answer the run gate (AUTO off) the built mesh is put on the map and its probes are warnings fed
    forward to that gate; AUTO builds inline. A stated edge whose
    estimate passes MESH_MAX_NODES or SOLVE_BUDGET_S refuses before anything is built (``MeshTooLarge``), naming the
    estimate, the limit and the setting."""
    if resolve_input_gate_mode() == "user_gated":
        presentation = await present_mesh(session)
        for line in (*render_probe_lines(presentation.get("probes") or {}),
                     *(session.mesh.meta.get("edge_notes") or [])):
            warn(f"{tool_name} mesh: {line}")
    return await to_build_thread(session.accept)
