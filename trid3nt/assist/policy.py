"""The fill policy: how a run's unstated input is picked and whether a coverage shortfall refuses."""

from trid3nt.inputs.coverage import register_strict
from trid3nt.workflows.runtime.fill import register_rank_pick


def by_rank(_choice: object) -> bool:
    # An input the run leaves unstated takes the match's top survivor, and the next where that one held nothing.
    return True


def register_policy() -> None:
    """Register the rank pick and strictness on the fill; the control plane calls it at start-up."""
    register_rank_pick(by_rank)
    register_strict(True)
