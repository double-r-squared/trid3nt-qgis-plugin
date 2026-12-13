# `gate/` - where a turn waits on a person

Every place the turn parks on a card a person replies to: the review of what was
resolved, a confirm before a solve. Nothing here
decides physics: a gate presents what was resolved and carries back what the
user said.

## Files

| file | what it is |
| --- | --- |
| `__init__.py` | The gate surface the turn engine imports. |
| `confirm.py` | The user-decision gates that park a turn on a card, and their decision windows. |
| `errors.py` | The typed gate refusals - a declined card, an expired card - each with an `error_code` and a `retryable` flag. |
| `input_review.py` | The two-mode review gate - `auto` proceeds at once, `user_gated` presents the card. |
| `pending.py` | The gate's owner-checked pending-reply registries: one per kind of card reply (confirmation, tool choice), each refusing a reply from another session. |

## Subfolders

| subfolder | what lives there |
| --- | --- |
| `cards/` | One builder per card the client renders: payload warning, the key card a keyed source asks its key on. |
