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
  `subagent_thread_spawn`) and `thread_source: "subagent"`.
- Subagents are also read from `world_state`; both the legacy `- <id>:
  <nickname>` format and the current `<agent name="..."/>` format are
  supported.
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