# Codex notes

Adapter: `sources/codex.py`. Format notes for Codex rollout JSONL
(`~/.codex/sessions/`, `~/.codex/archived_sessions/`, index in
`~/.codex/session_index.jsonl`). Ground truth is the Codex CLI source
(`codex-rs/`): the line schema lives in `codex-rs/history/src/
rollout_payload.rs`, payload types in `codex-rs/protocol/src/`, and the
tolerant line-by-line reader in `codex-rs/rollout/src/recorder.rs`.

- Rollout files use one JSON line per item. Real user prompts are recovered
  from `event_msg` items whose payload is `item_completed` with an item type
  of `UserMessage`; this works for both legacy and current (paginated)
  histories. Response items carrying user provenance metadata are the
  fallback, and legacy `event_msg/user_message` payloads are the last
  fallback.
- Injected context is classified primarily by the provenance metadata Codex
  stamps on every user-role `response_item`
  (`internal_chat_message_metadata_passthrough.content_item_metadata[]`,
  enum `user | harness | agents_md | skills | tool |
  developer_instructions | model | custom` in `codex-rs/protocol/src/
  models/item_metadata.rs`): only provenance `user` counts as a prompt.
  `content_item_kinds` gates older rollouts (any `user.*` kind except
  `user.heartbeat`, the scheduled-heartbeat marker from
  `codex-rs/history/src/heartbeat.rs`), and marker prefixes
  (`<environment_context>`, `# AGENTS.md instructions`,
  `<skills_instructions>`, `<heartbeat>`, notifications, the
  `## Referenced chats with Codex` header injected by task mentions) remain
  the final fallback so injected fragments never appear as user prompts.
  The `## My request for Codex:` heading split is kept because task
  mentions insert their reference header into the user's own message
  before that heading (`codex-rs/tui/src/task_mentions.rs`).
- Tool calls cover `custom_tool_call`, `function_call`,
  `image_generation_call` (persisted post-completion: `revised_prompt`
  becomes the input), `local_shell_call`, `web_search_call`, and
  `tool_search_call`, with outputs joined from their result items.
  Namespaced function calls are rendered as `<namespace>.<name>`. There are
  no `local_shell_call_output` or `web_search_call_output` item types;
  MCP calls persist as ordinary `function_call` items.
- `response_item` payloads of type `agent_message` are inter-agent
  communication in multi-agent threads (`author`/`recipient` routing,
  `codex-rs/protocol/src/models.rs`), not assistant output; they surface as
  `INTER_AGENT_MESSAGE` timeline events and are excluded from assistant
  texts and prompt counts.
- Compaction is read from `compacted` items. The preserved summary text, when
  present, is surfaced as an away summary and used by `context`. Encrypted
  `response_item/compaction` mirrors are shown only when no `compacted` item
  exists.
- `event_msg/thread_rolled_back` markers surface as `THREAD_ROLLED_BACK`
  timeline events. Caveat: Codex replay drops the newest N user turns after
  the marker, but the extractor deliberately shows every persisted prompt;
  do not treat prompts after a rollback marker as live conversation state.
- Legacy `ghost_snapshot` top-level items (older versions) are skipped
  explicitly, matching Codex's own reader.
- The model comes from the latest `turn_context`; `session_meta` contributes
  CWD, CLI version, source, and git branch. Subagent rollouts are detected
  via `source` (a `subagent` object, or the string
  `subagent_thread_spawn`) and `thread_source: "subagent"`; parentage is
  read from `parent_thread_id` (with the legacy
  `source.subagent.thread_spawn.parent_thread_id` dict as fallback) and
  `thread_source` distinguishes spawned children (`subagent`) from
  guardian reviews (`guardian_review`).
- Subagents are also read from `world_state`; both the legacy `- <id>:
  <nickname>` format and the current `<agent name="..."/>` format are
  supported.
- Subagent rollouts can also exist as separate rollout files; these are
  listed as their own sessions titled `subagent <nickname>`, inspectable
  with `timeline` or `summary` like any other session.
- Reverted sessions leave several rollout files that share a thread ID. The
  newest file is used and duplicate rows are collapsed by session ID.
- Rollouts may be zstd-compressed as `rollout-...jsonl.zst`
  (`codex-rs/rollout/src/compression.rs`); the adapter discovers and decodes
  them through `sources/zstd_util.py` and skips files no backend can decode.
  `*.tmp` partial files are never treated as rollouts.
- `session_index.jsonl` supplies titles only (last entry wins); archived
  rollouts are found by scanning `archived_sessions/` directly.
- Sessions are identified by the thread UUID in the rollout filename. When
  several files share a thread (reverted rollouts), the newest file by
  modification time is used. Checkpoint files of one conversation (shared
  payload session ID) collapse to the most complete rollout; side transcripts
  with their own indexed title (for example review tasks) stay separate.
- Referencing another chat (`@task` mentions) injects only thread IDs plus a
  `## Referenced chats with Codex` header; the content is fetched through
  Codex's `read_thread` tool, which resolves the same rollout files through
  `RolloutRecorder::load_rollout_items` (`codex-rs/thread-store/src/local/
  read_thread.rs`). Cloud threads bypass local rollouts entirely.

## Estimated cost and quality guards

Codex never persists a dollar cost (the figures in `/status` are fetched
from the backend `thread-estimates` endpoint and discarded), so the
`--stats` cost column is computed locally from the token accounting the
rollout does persist:

- Per-response `token_usage_record` payloads (`TokenUsageRecord` +
  `TokenUsage` in `codex-rs/protocol/src/protocol.rs`) are priced
  individually: `input_tokens` minus `cached_input_tokens` at the
  `input` rate, cached tokens at `cached_input`, cache writes at
  `cache_write`, and `output_tokens` at `output` (reasoning tokens are
  inside `output_tokens`, so they are priced once).
- Model attribution: the record's own `model` field when present
  (older codex versions omit it), otherwise the nearest preceding
  `turn_context` model.
- Carry-in: when the newest `thread_token_usage` exceeds the summed
  per-response usage, the difference is usage from an earlier rollout
  segment of a resumed thread; it is priced with the first record's
  model (an approximation when the earlier segment used another model).
- Rollouts with no usage records (pre-`token_usage_record` CLI
  versions) fall back to the newest `token_count` total priced with the
  session model. Post-compaction `token_count` totals can themselves be
  context-window estimates, so record-based pricing is preferred.
- Usage that cannot be priced — no model attribution, or no usable
  price entry — is flagged, never treated as free: the list column and
  the summary show a `*` suffix and the summary lists the unpriced
  models.

The price table is `references/model-prices.json` (override with the
`CODEX_PRICE_TABLE` environment variable). Entries map a model slug to
USD per 1M tokens: `input` and `output` are required (an explicit 0
prices a model as free), `cached_input` defaults to `input`, and
`cache_write` defaults to `input`. A null entry means the slug is
recognized but deliberately unpriced and blocks fallback matching;
otherwise slugs are matched exactly, then after stripping a trailing
`-YYYY-MM-DD` snapshot date, then by the longest table key they start
with. Keep the table constant across an analysis window so trends
isolate token behavior from price changes.

The bundled rates come from the models.dev catalog (https://models.dev),
the same catalog opencode prices its recorded costs from, so Codex
estimates and opencode costs are comparable. models.dev also lists
context-tier rates — higher prices when a request's total input exceeds
the tier size (272k tokens for these models; opencode applies tiers only
above `tiers[].tier.size`, the `context_over_200k` key is its legacy
fallback). The estimate applies only base-tier rates, which is exact for
Codex because auto-compaction keeps requests below the model context
window; if a future model's window exceeds its tier boundary, large
requests will be underpriced. `codex-auto-review` has no published API
price (plan-internal) and stays null on purpose; set it to 0 explicitly
only if you want its tokens counted as free. When a new slug appears in
rollouts, look it up on models.dev and add it to the table.

Quality guards come from the same rollouts: `Aborts` counts
`event_msg/turn_aborted` items and `P/Task` divides user prompts by
`task_complete` items. Both show a dash for sessions whose CLI version
did not persist these events. Rising aborts or prompts-per-task next to
falling cost indicates a quality regression, not an economics win.

## Backend thread estimates and `--tree`

The dollar figure Codex shows per thread (the `/status` estimated-cost
tooltip) comes from the backend `thread-estimates` endpoint and
aggregates the **thread plus its direct `thread_spawn` children**.
Reconciled against a real thread: summing the parent rollout and its
eight spawned children gives 87,708,062 input / 84,650,496 cached /
217,622 output tokens versus 87,795,699 / 84,736,128 / 217,822 in the
tooltip — 99.9% coverage. The residual is usage billed on requests that
never completed a persisted response (aborted or retried streams),
which no rollout accounting can see.

- `guardian_review` threads (`codex-auto-review`) and descendants of
  spawned children are excluded from the parent's estimate; this is why
  the price table keeps `codex-auto-review` null.
- `list --tree` reproduces the backend aggregation: each parent row
  absorbs its direct spawned children into `Tok in`, `Tok out`, and
  `Cost` and is marked `(+N)` in the title; the child rows are hidden.
  Prompt, tool, abort, and task counters stay the parent's own. Children
  whose parent row is absent (filtered directory, missing rollout) or
  whose rollout predates parentage data stay visible, so no usage is
  lost either way.
- The backend's USD is credits-derived, not list-price-derived: for the
  reconciled thread, 365 credits × $0.040 = $14.61, ≈0.87× the
  list-price total of the same tokens for that model mix. The factor is
  per model, so USD trends across different models do not exactly track
  credit consumption; within one model it cancels in ratios and trends.