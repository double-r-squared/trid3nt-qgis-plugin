"""Typed gate refusal: an expired card.

It carries an ``error_code`` and a ``retryable`` flag the result summarizer harvests.
A card nobody answered is not a failure and not the user's decision.
"""

from __future__ import annotations


class GateConfirmationTimeoutError(RuntimeError):
    """Raised when a gate card reached its deadline with nobody answering, which
    is not the user's decision: no ``declined`` marker, so the emitter fails the
    step rather than cancelling it and the summarizer hands the model an error.
    ``retryable=False``: a re-issue parks on another card nobody answers."""

    error_code: str = "CONFIRMATION_TIMEOUT"
    retryable: bool = False

    def __init__(self, card: str, subject: str, timeout_s: float) -> None:
        super().__init__(
            f"the {card} for {subject} went unanswered for {timeout_s:.0f}s, so "
            "the call did not run. Nobody responded before the deadline and the "
            "user made no choice either way. Tell them the card expired with no "
            "answer and ask whether to try again."
        )
        self.card = card
        self.subject = subject
        self.timeout_s = timeout_s

