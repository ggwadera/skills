---
name: coding-sessions
description: Inspect and continue from past Claude Code, Codex, opencode, and DeepSeek harness (dsh) session transcripts stored in ~/.claude/, ~/.codex/, ~/.local/share/opencode/opencode.db, and ~/.dsh/. Use when the user asks to read, list, inspect, summarize, extract context from, or continue past sessions. Also use when the user mentions "claude code history", "codex history", "opencode history", "deepseek history", "dsh history", "past sessions", "session transcript", or references a session ID.
license: MIT
compatibility: Requires Python 3.9 or newer and local session data from Claude Code, Codex, opencode, or the DeepSeek harness. Decoding zstd-compressed sessions (DeepSeek harness transcripts, Codex .jsonl.zst rollouts) requires Python 3.14+ (compression.zstd), the zstandard package, or the zstd CLI.
metadata:
  author: ggwadera
  version: "1.4.0"
---

# Coding Sessions

Inspect and continue from past session transcripts from four sources:

- **Claude Code** stores one JSONL file per session under
  `~/.claude/projects/<encoded-cwd>/<sessionId>.jsonl`. Each line is a typed
  event (user prompt, assistant response, tool call, tool result, compact
  boundary, etc.).
- **Codex** stores one JSONL file per session under
  `~/.codex/sessions/YYYY/MM/DD/rollout-<timestamp>-<session-id>.jsonl` (active)
  and `~/.codex/archived_sessions/rollout-<timestamp>-<session-id>.jsonl`
  (archived). The session index lives in `~/.codex/session_index.jsonl`.
- **opencode** stores sessions in a SQLite database at
  `~/.local/share/opencode/opencode.db` (overridable via the `OPENCODE_DB`
  environment variable). It supports both storage schemas:
  - **V1** (opencode 1.x): tables `session`, `message`, `part`, `todo`.
  - **V2** (opencode 2.x): tables `session_v2`, `session_message`, and
    optionally `session_part`. Assistant content is stored inline in
    `session_message.data.content` by default, in `session_part` rows when
    `experimental.part_rows` is enabled, or a mix of both.
- **DeepSeek harness (dsh)** stores one JSONL transcript per session under
  `~/.dsh/sessions/<projectKey>/<sessionId>/session.vN.jsonl[.zstd]`
  (overridable via the `DSH_HOME` environment variable), zstd-compressed by
  default. Line 1 is the session header; every following line is a typed
  event envelope with `seq`, `time`, and `data`. The current format
  generation is v4.

When a database contains both schemas (a V1 database that was migrated by an
opencode 2.x run), the script reads both and de-duplicates sessions by ID,
keeping the row with the newest `time_updated`.

Detail commands search all directories unless `--dir` is given; `list`
defaults to `$PWD` unless `--all` or `--grep` is used.

The script auto-detects which source a session ID belongs to. You can also
filter explicitly with `--source claude`, `--source codex`, `--source
opencode`, or `--source dsh`.

## When to use

- User asks to list or browse past sessions (Claude Code, Codex, opencode,
  or the DeepSeek harness)
- User wants a summary of what happened in a specific session
- User wants to continue work from a previous session
- User references a session ID
- User asks "what did I work on?" or similar

## Architecture

The script uses a plug-in interface: each source implements the
`SessionSource` ABC defined in `sources/base.py`.

- `sources/claude.py` — Claude Code JSONL adapter.
- `sources/codex.py` — Codex rollout JSONL adapter.
- `sources/codex_prices.py` — model price table for Codex cost estimates.
- `sources/opencode.py` — union adapter that reads both opencode schemas.
- `sources/opencode_v1.py` — opencode V1 table adapter.
- `sources/opencode_v2.py` — opencode V2 table adapter.
- `sources/opencode_base.py` — shared opencode database helpers and schema
  detection.
- `sources/dsh.py` — DeepSeek harness JSONL adapter (plain or zstd).

A registry in `sources/__init__.py` maps source names to adapter instances and
handles auto-detection. Adapters extract structured data (dataclasses); the
CLI's shared formatters render output identically regardless of source. To add
a new source, create a new module in `sources/`, implement the `SessionSource`
interface, and register it in `sources/__init__.py`.

## Helper script

All session extraction is handled by `session_extract.py`, next to this
`SKILL.md`. Always use the script instead of parsing JSONL or the SQLite DB
manually — all formats have many event types and the script handles them all.

Run it from this skill's directory:

```bash
cd <skill-directory>
python3 session_extract.py <command> [args]
```

Or pass its absolute path from any directory:

```bash
python3 <skill-directory>/session_extract.py <command> [args]
```

The script requires Python 3.9 or newer and has no third-party dependencies.

### Commands

**List sessions from all sources (auto-detected):**
```bash
python3 session_extract.py list
```

**List sessions from one source only:**
```bash
python3 session_extract.py list --source claude --dir /Users/me/myproject
python3 session_extract.py list --source codex
python3 session_extract.py list --source opencode --dir /Users/me/myproject
python3 session_extract.py list --source dsh --all
```

**List sessions with token, cost, and active-time columns:**
```bash
python3 session_extract.py list --stats --all --limit 20
python3 session_extract.py list --stats --source opencode --dir /Users/me/myproject
```

`--stats` adds six columns: `Tok in` (all prompt tokens, including cache
reads), `Tok out`, `Cost`, `Active`, `Aborts`, and `P/Task`. `Active` is the
time the agent spent replying: per-turn model and tool time summed across
turns, with idle gaps between user turns excluded. A dash means the value
is not present in that source's store.

Cost is recorded for opencode sessions. For Codex it is estimated (`~`
prefix) at API list prices from the per-response `token_usage_record`
token counts and the model price table in `references/model-prices.json`
(override its path with the `CODEX_PRICE_TABLE` environment variable).
Bundled rates come from the models.dev catalog — the same source opencode
prices its sessions from — and slugs without a published price stay null.
The table maps a model slug to USD per 1M tokens
(`input`, `cached_input`, `output`, optional `cache_write`; `input` and
`output` are required, an explicit 0 prices a model as free, and a null
entry means deliberately unpriced). A `*` suffix marks sessions with
usage on models that cannot be priced — never treat such a cost as
complete. The estimate is what the session would cost at API prices; it
is not what a ChatGPT plan consumes in credits.

`Aborts` and `P/Task` (user prompts per completed task) are Codex-only
quality guards computed from `task_complete` and `turn_aborted` events.

**List Codex threads with subagent usage rolled into the parent row:**
```bash
python3 session_extract.py list --tree --stats --source codex --all
```

`--tree` folds each Codex thread's direct spawned subagent children into
the parent row's `Tok` and `Cost` columns and marks it `(+N)`, matching
how Codex's backend thread estimates aggregate; the child rows are
hidden and guardian-review threads are never rolled up. Compare the
result against Codex's `/status` estimate for a thread by pricing the
same tree: list prices exceed the credits-derived backend figure by the
model's plan factor.

**Find sessions by text (case-insensitive; searches titles and user prompts):**
```bash
python3 session_extract.py list --grep ABC-1234
python3 session_extract.py list --source codex --all --grep "merge conflict"
```

Add `--deep` to also search assistant messages, tool call inputs and outputs,
reasoning summaries, and compaction summaries. Use it when the text may have
been introduced by the agent rather than the user — for example a ticket ID
the agent created or fetched mid-session, which never appears in a prompt:
```bash
python3 session_extract.py list --grep PCCV-17781 --deep
```
Deep grep reads every session fully, so it is slower than the default
title-and-prompt search; start without it and add `--deep` when the plain
grep misses a session you know exists.

**One-page summary of a session (metadata, user prompts, files edited):**
```bash
python3 session_extract.py summary <session-id>
python3 session_extract.py summary <session-id> --source codex
python3 session_extract.py summary <session-id> --source opencode
python3 session_extract.py summary <session-id> --source dsh
python3 session_extract.py summary <session-id> --max-prompts 5
```

**Full conversation timeline (all user prompts, assistant text, tool calls):**
```bash
python3 session_extract.py timeline <session-id>
python3 session_extract.py timeline <session-id> --source codex
python3 session_extract.py timeline <session-id> --tail 100
python3 session_extract.py timeline <session-id> --since 2026-10-14 --until 2026-10-15
```

**Extract compaction boundaries with token counts:**
```bash
python3 session_extract.py compact <session-id>
python3 session_extract.py compact <session-id> --source opencode
```

**Build a continuation prompt from the latest session state:**
```bash
python3 session_extract.py context <session-id>
python3 session_extract.py context <session-id> --source codex
python3 session_extract.py context <session-id> --source opencode
python3 session_extract.py context <session-id> --source dsh
```

### Options

| Flag                | Description                                                             |
| ------------------- | ----------------------------------------------------------------------- |
| `--source <s>`      | Filter by source: `claude`, `codex`, `opencode`, `dsh`, or `auto` (default: `auto`) |
| `--dir <path>`      | Filter by project directory (default: `$PWD` unless `--all` is used; Codex matches the session's recorded working directory) |
| `--all`             | List sessions from all directories (list mode only)                     |
| `--limit <n>`       | Max sessions to list (default: 50, list mode only)                      |
| `--grep <text>`     | Only show sessions whose title or user prompts contain the text; scans all sessions (list mode only) |
| `--deep`            | With `--grep`, also search assistant messages, tool calls/results, reasoning, and compaction summaries (list mode only) |
| `--stats`           | Add `Tok in`, `Tok out`, `Cost`, `Active`, `Aborts`, and `P/Task` columns (list mode only) |
| `--tree`            | Codex: fold direct subagent children into parent rows' tokens and cost (list mode only) |
| `--max-prompts <n>` | Show only the last N user prompts (summary mode only)                   |
| `--since <iso>`     | Only show events at or after this timestamp (timeline mode only)        |
| `--until <iso>`     | Only show events at or before this timestamp (timeline mode only)       |
| `--tail <n>`        | Show only the last N events (timeline mode only)                        |

### Auto-detection

When `--source` is `auto` (the default), the script searches for the session
ID in opencode's SQLite database first (indexed exact-match on `ses_` prefixed
IDs), then in Claude Code's `~/.claude/projects/`, then in Codex's
`~/.codex/sessions/` and `~/.codex/archived_sessions/`, and finally in the
DeepSeek harness's `~/.dsh/sessions/`. The first match wins.
Sources that cannot be read (for example a missing database) are skipped. For
the `list` command, `auto` lists sessions from all four sources with a
`Source` column indicating `claude`, `codex`, `opencode`, or `dsh`.

## Source-specific notes

Format details, provenance rules, and edge cases for each harness live in
`references/` — read the file for the source you are working with:

- `references/claude-code.md` — project encoding, files edited, away
  summaries, compaction boundaries.
- `references/codex.md` — rollout items, prompt provenance, tool calls,
  compaction, reverted sessions.
- `references/opencode.md` — V1/V2 schemas, synthetic parts, compaction
  summaries, todos, subagents.
- `references/deepseek-harness.md` — generation files, zstd decoding, surface
  edits, compaction, todos, subagents, seeded forks.

## Workflow

### Step 1: List sessions

Start with `list` to see what is available. Key columns:

- **Source**: `claude`, `codex`, `opencode`, or `dsh`
- **Lines**: total JSONL events (Claude Code, Codex) or message count (opencode) — a rough complexity indicator
- **Prompts**: number of real user prompts
- **Tools**: number of tool calls made by the assistant
- **Cmp**: number of compaction boundaries
- **Tok in / Tok out**: prompt and completion tokens summed for the session (`--stats` only)
- **Cost**: recorded for opencode; estimated (`~`) at API list prices for Codex, `*` marks unpriced model usage (`--stats` only)
- **Active**: agent reply time with idle gaps excluded (`--stats` only)
- **Aborts**: aborted Codex turns (`--stats` only)
- **P/Task**: user prompts per completed Codex task (`--stats` only)

Use `--grep` to find sessions by ticket ID, feature name, or any text that
appeared in a user prompt. If the plain grep misses a session you know
exists, retry with `--deep`, which also scans agent-generated content
(assistant messages, tool traffic, reasoning).

### Step 2: Summarize

For a quick overview, use `summary <session-id>`. This shows:
- Session metadata (title, model, timestamps, cost, tokens, agent)
- All user prompts in order (truncated to 500 chars; use `--max-prompts` to tail)
- Claude Code: compaction boundaries, away summaries, files edited
- Codex: reasoning summaries, compaction summaries, subagents, estimated cost, tasks and aborts
- opencode: reasoning summaries, todos, subagent sessions, compaction summaries, cost/tokens
- DeepSeek harness: reasoning summaries, todos, subagents, compaction summaries, tokens

### Step 3: Full timeline (if needed)

Use `timeline <session-id>` for the complete conversation including:
- User prompts (full text, truncated to 1000 chars)
- Assistant text responses (truncated to 2000 chars)
- Tool calls with names and input arguments (truncated to 300 chars)
- Tool results (truncated to 200 chars)
- Claude Code: compact boundaries, away summaries, slash commands
- Codex: reasoning summaries (encrypted content is skipped), token counts
- opencode: reasoning summaries, file edits, compaction events
- DeepSeek harness: reasoning, tool results, compaction/prune events, turn durations, working-directory changes

This is verbose — prefer `summary` first and only use `timeline` when you
need to see the actual assistant reasoning or tool call details. Use
`--tail`, `--since`, and `--until` to page through long sessions.

Detail commands exit 1 when a session ID is not found or its store cannot be
read. `list` prints a warning to stderr for unavailable sources and exits 0.

### Step 4: Continue from a session

Use `context <session-id>` to build a continuation prompt. This extracts:
1. The latest compaction summary (away summary) when one exists
2. Recent reasoning summaries (when no summary exists)
3. All user prompts in order (the conversation arc)
4. The last 5 assistant responses (recent context)

Present the output to the user so they can formulate a continuation prompt
for a new opencode session. Do NOT automatically start a new session or
assume the user wants to continue — ask first.

### Step 5: Subagent transcripts

- **Claude Code**: subagent transcripts are stored in
  `~/.claude/projects/<encoded-cwd>/<session-id>/subagents/`. The `summary`
  command lists subagent metadata. To inspect subagent transcripts in detail,
  read the `agent-*.jsonl` files directly — they use the same JSONL format as
  the main session.
- **Codex**: subagents are listed inline from `world_state` events (agent ID
  and nickname). Subagent rollouts can also exist as separate rollout files;
  these are listed as their own sessions titled `subagent <nickname>`.
- **opencode**: subagent sessions are stored as child rows in the session
  table (linked via `parent_id`). The `summary` command lists them; use
  `timeline` or `summary` with the child session ID to inspect them.
- **DeepSeek harness**: subagent children are separate session directories
  whose header carries `parentSession` with `origin: "subagent"` (or a
  positive `delegationDepth`); the parent's `subagent/catalog` events give
  each child's name, mode, and label. The `summary` command lists them;
  use `timeline` or `summary` with the child session ID to inspect them.
