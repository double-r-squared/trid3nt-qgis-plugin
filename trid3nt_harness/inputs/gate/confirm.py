"""The gate wait window: how long a parked user-decision gate waits for its answer."""

from __future__ import annotations

# User-decision gates must NOT expire: the user owns the machine, so a gate waits
# indefinitely; 24h is the finite stand-in, so an abandoned process still unwinds its futures.
_LOCAL_GATE_TIMEOUT_SECONDS: int = 24 * 3600

# Test seam: a headless suite exercises the gate-park machinery with no client to answer
# the card, so the local-lane 24h wait would hang the run. A suite sets this, read live, and
# every gate then waits ``min(24h, cap)`` and reaches the honest timeout path. None in the product.
GATE_WAIT_CAP_S: "float | None" = None


def _gate_wait_timeout() -> float:
    """Effective ``asyncio.wait_for`` timeout for a user-decision gate future.

    What the CARD advertises is its own and is not read here."""
    effective = float(_LOCAL_GATE_TIMEOUT_SECONDS)
    if GATE_WAIT_CAP_S is not None:
        return min(effective, GATE_WAIT_CAP_S)
    return effective
