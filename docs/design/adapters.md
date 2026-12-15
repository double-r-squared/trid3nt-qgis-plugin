# adapters/ -- LLM provider adapters

`trid3nt_harness/model/adapters/` is the ONLY place
provider nouns appear. It presents one contents/declarations/system-prompt
surface the turn engine drives regardless of backend.

## What lives here

- `adapter.py` -- the shared surface: `system_prompt()` (a static core sent beside the complete per-request tool declarations),
  `build_contents_from_history`, `build_tool_declarations`,
  `summarize_tool_result`, `UsageMetadataEvent`, error classification. Builds
  turns from the `trid3nt_contracts.message` IR. A tool's result reaches the
  model whole when it fits the TOOL_RESULT_CHARS setting and summarized past
  it; a refusal - raised, or returned as `{"status": "error"}` by a template's
  fill - is an error envelope, its text cut only past that same budget.
- `model_selection.py` -- provider + per-turn model resolution, owned by no
  one provider: `model_provider()`, `provider_base_url()` and `provider_model()` read the `MODEL_PROVIDER`, `MODEL_BASE_URL` and `MODEL`
  settings at call time (settings.md), and
  `resolve_selected_model()` validates a client-supplied model id before it
  can reach a provider API.
- `anthropic_adapter.py` -- the first-party Anthropic Messages API path
  (`stream_anthropic`, `anthropic_model`, `anthropic_api_key`), selected by
  `MODEL_PROVIDER=anthropic`. Claude Sonnet 5 by default
  (`TRID3NT_ANTHROPIC_MODEL`), adaptive thinking, no sampling params, two
  `cache_control` breakpoints on the tool catalog + system block.
- `openai_adapter.py` -- OpenRouter + local-model (Ollama) path
  (`stream_openai`, `FunctionCallEvent`, `openai_api_key`). Its system prompt ends with two baked rules, no closing
  offer of a next step and no invented `publish_layer` handle, after any `TRID3NT_OPENAI_EXTRA_SYSTEM` text.
- `model_discovery.py` -- the provider model-LIST surface behind
  `/api/local-models`: the installed-Ollama and OpenRouter free/tool-capable
  listings + the Ollama API-root/tags URL derivation (`_fetch_local_models`,
  `_filter_openrouter_models`, `_fetch_openrouter_models`, `_ollama_root`,
  `_ollama_tags_url`, `_local_models_route_enabled`). ALSO the per-provider
  CONTEXT-WINDOW resolvers (`openrouter_context_length`,
  `anthropic_max_input_tokens`, and their pure parsers), each returning `None`
  rather than a guess when the provider states nothing. The provider nouns
  (`openrouter.ai`, Ollama, `model_provider() == "openai"`) that used to sit in
  the settings door + `model/guards/context_budget` are quarantined here.
- `scripted_adapter.py` -- deterministic test double. A transcript call argument written `"$last_response:<regex>"` is replaced by the
  regex's first group read off the latest tool response, so a later call names an id the earlier one returned (`run`, then `wait`).

## Composition

The message IR is ours: `Message`, `Part`, `ToolCall`, `ToolResponse` and
`ToolDeclaration` in `trid3nt_contracts.message` carry a turn, and each adapter
converts them to its own wire shape at its own boundary, so no provider SDK
type crosses the seam. A declaration carries JSON Schema, which is the argument
shape both provider APIs take.

`server/turn/stream.py` drives these via the shared `adapter.py` surface. The
pluggable-LLM story (cloud API or local model) is a provider swap behind this
seam. Provider model-discovery folded into `model_discovery.py`: the
`protocol/http/settings` route handlers and `model/guards/context_budget` import it
instead of defining provider logic themselves.

## Context budget

The context window is a PER-MODEL FACT DISCOVERED AT RUNTIME, never hardcoded.
`model/guards/context_budget.discover_context_window` resolves it per
`(provider, model)` through the resolvers above, then an operator pin, then a
conservative default with a warning; `ContextWindow.source` records which.

History management is CLIENT-SIDE and the strategy lives in ONE place --
`context_budget.plan_turn`. Every adapter calls it, then only translates the
planned `contents` into its wire shape and emits the compaction events. An
adapter passes its OWN `max_tokens` as `output_reserve` (the reply shares the
window) and may supply an authoritative total via `wire_tokens` (the OpenAI
path measures the real payload; the Anthropic path consults `count_tokens` once
the estimate nears the window).

## The model's commands

Every turn receives the same session actions and `search`, `pick`, `help`, `run` and `wait`. Search returns ranked
entries from one declared kind; algorithm search carries the input it must accept. A case remembers the resulting
`q<n>` handles. The agent chooses rows and sends one batch of decisions to `pick`, which writes the exact entries
into case.py and returns the SDK plan checklist. Further batches close the open items. The run gate asks yes or no;
AUTO answers that question but never chooses a ranked entry. The plugin Settings dialog changes user settings.

The library route ranks entry catalogs through the SDK index and matches action names and descriptions separately.
Sources, templates, routines and QGIS algorithms remain entries and never become tool declarations.

## Settings and limits

What a person may reasonably change about a turn is the `model` family of
settings (`docs/design/settings.md`): MAX_TURN_STEPS, MAX_TURN_SECONDS,
TEMPERATURE (sent where the model accepts one), TOOL_RESULT_CHARS, and the
small-context wire's TOOL_DESC_CHARS / PARAM_DESC_CHARS, and INPUT_DESC_CHARS for the
description each template input carries. The internal limits are
one constant each where they are used: the provider retry count and backoff
(`adapter.py`), the rate-limit wait cap (`openai_adapter.py`), the circuit
breaker's threshold and cooldown, the loop watchdog's repeat count and the
context budget's reserves and ratios (`model/guards/`). The served model's
window stays an environment fact (`TRID3NT_OPENAI_NUM_CTX`,
`TRID3NT_CONTEXT_WINDOW`).

## Invariants / extension points

- Provider vocabulary is quarantined here -- no provider nouns leak into
  `server/`, `data/`, or `engines/`.
- Prompt-caching carries across any model swap (cost-discipline). Trimming is
  cache-safe by construction: it rewrites only the conversation, and every
  provider's breakpoints sit on tools/system, which render BEFORE messages.
- A new provider drops in as a sibling adapter behind the shared surface: add
  its window resolver to `model_discovery`, wire it into
  `_resolve_window_tokens`, and call `plan_turn` -- never a second trim policy.
