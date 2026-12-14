"""The gate's owner-checked pending replies: one registry per kind of card a turn parks on.

Each is a ``PendingReplies``, keyed by an unguessable id the card carries, so a reply from
a sibling connection of the owning session resolves it and a reply from any other is refused.
"""
from __future__ import annotations

from trid3nt.session.pending import PendingReplies

__all__ = [
    "_PENDING_CONFIRMATIONS",
    "_PENDING_TOOL_CHOICES",
]


#: gate_id / code_exec_id of a gate or code-approval card.
_PENDING_CONFIRMATIONS = PendingReplies("gate-answer")
#: request_id of a tool-candidates card.
_PENDING_TOOL_CHOICES = PendingReplies("tool-choice")
