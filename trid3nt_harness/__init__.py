"""The control plane: the LLM adapters and turn guards, tool retrieval and the gate host. It imports trid3nt only.

Importing it wires what it adds into the SDK: how a gate is shown to the person, the fill's walk
down a ranked list for an input a run leaves unstated, strictness (a coverage shortfall no step resolves refuses),
and the tools only the model calls (search, find, fetch) on the one registry."""

from trid3nt.assist.policy import register_policy as _register_policy
from trid3nt.inputs.review import register_gate as _register_gate
from trid3nt_harness.inputs.gate.ask import show_gate as _show_gate

_register_gate(show=_show_gate)

_register_policy()

from trid3nt_harness.tools.search.search_tools import search_tools  # noqa: E402,F401
from trid3nt_harness.tools.search.find_sources import find_sources  # noqa: E402,F401
from trid3nt_harness.tools.search.fetch import fetch  # noqa: E402,F401

from trid3nt.session.processing import register_code_approval  # noqa: E402
from trid3nt_harness.inputs.gate.confirm import approve_session_code  # noqa: E402

register_code_approval(approve_session_code)
