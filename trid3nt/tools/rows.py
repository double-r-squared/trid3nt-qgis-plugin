"""Lazy session tool declarations."""

TOOL_ROWS = (
    ('probe_point', 'trid3nt.probe'),
    ('generate_chart', 'trid3nt.render.charts'),
    ('restyle_layer', 'trid3nt.render.restyle'),
    ('read_run_diagnostics', 'trid3nt.solver.diagnostics'),
    ('run_solver', 'trid3nt.solver.tool'),
    ('wait_for_completion', 'trid3nt.solver.tool'),
    ('set_config', 'trid3nt.tools.meta.set_config.set_config'),
    ('build_mesh', 'trid3nt.mesh.tool'),
    ('mesh_op', 'trid3nt.mesh.op_tool'),
    ('help', 'trid3nt.assist.entry_help'),
)
