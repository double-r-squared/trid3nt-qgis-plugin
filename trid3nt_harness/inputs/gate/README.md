# `gate/` - where a turn waits on a person

Every place the turn parks on a gate a person answers: the question the SDK asks (yes/no or one of a list) and the
code approval before session code runs. Nothing here
decides physics: a gate presents what was resolved and carries back what the
user said.

## Files

| file | what it is |
| --- | --- |
| `__init__.py` | The gate surface the turn engine imports. |
| `ask.py` | The host the daemon registers on the SDK's gate: sends a `gate-request` on the turn's emitter and parks until the matching `gate-answer`. |
| `confirm.py` | The code approval that parks a turn on a card, and the decision window every gate waits under. |
| `errors.py` | The typed gate refusals - a declined code approval, an expired gate - each with an `error_code` and a `retryable` flag. |
| `pending.py` | The gate's owner-checked pending-reply registries: one per kind of reply (gate answer, tool choice), each refusing a reply from another session. |
