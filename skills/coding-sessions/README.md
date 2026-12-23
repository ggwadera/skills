# coding-sessions

[![skills.sh](https://skills.sh/b/ggwadera/skills)](https://skills.sh/ggwadera/skills)

Inspect and continue from past **Claude Code**, **Codex**, **opencode**, and
**DeepSeek harness** (dsh) session transcripts.

The tool reads the native session stores of each coding agent and renders
them in a common format: session lists, one-page summaries, full timelines,
compaction boundaries, and continuation context that can be pasted into a new
session.

## Features

- **One CLI, four sources.** Auto-detects which agent produced a session ID.
- **Session discovery.** List sessions per directory or across all
  directories, with prompt and tool-call counts.
- **Session stats.** `--stats` adds prompt and completion tokens, cost,
  active reply time, and Codex quality guards. Active time sums per-turn
  model and tool work, so idle gaps between user turns do not inflate it.
  Cost is recorded for opencode sessions; for Codex it is estimated (`~`)
  at API list prices from rollout token counts, with `*` marking usage on
  models missing from the price table (`references/model-prices.json`, or
  the `CODEX_PRICE_TABLE` override). `Aborts` and `P/Task` (prompts per
  completed task) are Codex-only quality guards.
- **Text search.** Find sessions by ticket ID, feature name, or any text from
  a user prompt (`--grep` scans all sessions, not only the first page). Add
  `--deep` to also search agent-generated content: assistant messages, tool
  call inputs and outputs, reasoning, and compaction summaries — for example a
  ticket ID the agent created mid-session, which never appears in a prompt.
  Matching runs inside the listing scan, so plain and deep grep cost about
  the same as a full `list --all`.
- **Summaries.** Metadata, model, timestamps, cost, tokens, user prompts,
  edited files, subagents, and reasoning summaries.
- **Timelines.** Ordered user prompts, assistant text, tool calls, tool
  results, and compaction events, with `--tail`, `--since`, and `--until`
  paging.
- **Continuation context.** Builds a recap from the latest compaction summary
  plus the conversation arc, for continuing work in a new session.
- **Both opencode schemas.** Reads opencode V1 (`session`, `message`, `part`)
  and V2 (`session_v2`, `session_message`, plus `session_part` when the table
  exists), including databases migrated from V1 to V2.
- **DeepSeek harness transcripts.** Reads plain and zstd-compressed
  `session.vN.jsonl` files, honors surface edits and compaction checkpoints,
  and keeps pre-compaction history.

## Requirements

- Python 3.9 or newer.
- No third-party packages.
- macOS or Linux. The default paths follow the tools' own conventions.
- Decoding zstd-compressed DeepSeek harness sessions (the default encoding)
  uses Python 3.14+ (`compression.zstd`), the `zstandard` package, or the
  `zstd` CLI, whichever is available first.

## Tests

The suite builds synthetic Claude Code, Codex, opencode, and DeepSeek harness
data in a temporary directory and never reads real session files.

```bash
cd skills/coding-sessions
python3 -m unittest discover -s tests
```

From the repository root:

```bash
python3 -m unittest discover -s skills/coding-sessions/tests
```

Run a single module:

```bash
python3 -m unittest discover -s tests -p test_codex.py
```

## Install

This skill lives in the `skills` repository under `skills/coding-sessions`.

### With the skills CLI

Install through [skills.sh](https://skills.sh):

```bash
npx skills add ggwadera/skills --skill coding-sessions
npx skills add ggwadera/skills -g --skill coding-sessions   # all projects
```

The CLI copies the skill into your agent's skills directory and lets you pick
the agent to install it for.

### As an opencode skill

Clone the repository and copy the skill directory into your opencode skills
folder:

```bash
git clone git@github.com:ggwadera/skills.git
cp -R skills/skills/coding-sessions ~/.config/opencode/skills/coding-sessions
```

opencode loads `SKILL.md` from that directory. Invoke the skill when you ask
about past sessions, session transcripts, or continuation context.

### As a standalone CLI

```bash
git clone git@github.com:ggwadera/skills.git
cd skills/skills/coding-sessions
python3 session_extract.py list
```

No installation step is required. Run the script from its directory; the
`sources` package is imported relative to it.

## Usage

```bash
# List recent sessions from every source
python3 session_extract.py list

# List with token, cost, and active-time columns
python3 session_extract.py list --stats --all --limit 20

# List Codex threads with subagent usage rolled into the parent row
python3 session_extract.py list --tree --stats --source codex --all

# List sessions for one source and directory
python3 session_extract.py list --source opencode --dir /Users/me/myproject
python3 session_extract.py list --source claude --all
python3 session_extract.py list --source dsh --all

# Find sessions by ticket or prompt text
python3 session_extract.py list --grep ABC-1234

# Also search assistant messages, tool traffic, and reasoning,
# e.g. a ticket ID the agent created mid-session
python3 session_extract.py list --grep ABC-1234 --deep

# Summarize a session
python3 session_extract.py summary <session-id>
python3 session_extract.py summary <session-id> --source codex --max-prompts 5

# Full timeline, optionally paged
python3 session_extract.py timeline <session-id>
python3 session_extract.py timeline <session-id> --tail 100
python3 session_extract.py timeline <session-id> --since 2026-10-14

# Compaction boundaries
python3 session_extract.py compact <session-id>

# Continuation context
python3 session_extract.py context <session-id>
```

Run `python3 session_extract.py --help` for all commands and options.

## Supported stores

| Source      | Location | Formats |
| ----------- | -------- | ------- |
| Claude Code | `~/.claude/projects/<encoded-cwd>/<sessionId>.jsonl` | Session JSONL; away summaries; compaction boundaries; subagent metadata |
| Codex       | `~/.codex/sessions/`, `~/.codex/archived_sessions/` | Rollout JSONL, both legacy and paginated histories; `compacted` items; `world_state` subagents; `session_index.jsonl` titles |
| opencode    | `~/.local/share/opencode/opencode.db` | V1 and V2 SQLite schemas; inline and split assistant content |
| DeepSeek harness | `~/.dsh/sessions/<projectKey>/<sessionId>/session.vN.jsonl[.zstd]` | Header + typed event JSONL (v4 current, older generations best-effort); zstd or plain; `session/title`, `compaction/*`, `todo/write`, `subagent/catalog` |

Environment overrides:

- `CLAUDE_DIR` — root of the Claude Code data directory.
- `CODEX_DIR` — root of the Codex data directory.
- `CODEX_PRICE_TABLE` — path to the Codex model price table used for
  estimated cost (default: `references/model-prices.json` in the skill).
- `OPENCODE_DB` — path to the opencode database file.
- `DSH_HOME` — root of the DeepSeek harness home (default `~/.dsh`).

## Notes and limitations

- Codex cost is an estimate: rollout token counts priced at API list rates.
  It is not what a ChatGPT plan consumes in credits, and usage carried in
  from a resumed rollout segment is priced with the first record's model.
  Sessions with usage on models missing from the price table are marked
  with `*` and their cost is incomplete, never silently zero.
- Codex `Aborts` and `P/Task` count `task_complete`/`turn_aborted` events;
  sessions from CLI versions that do not persist these events show a dash.
- Codex `--tree` folds direct spawned subagent children into the parent
  row's tokens and cost, matching how Codex backend thread estimates
  aggregate; guardian-review threads are excluded and children without a
  visible parent row stay separate.
- Codex reverted sessions leave several rollout files that share a thread ID.
  The newest file is used; duplicates are collapsed by session ID.
- Codex conversations can leave checkpoint rollout files that share one
  payload session ID. The most complete file represents the conversation;
  side transcripts with their own indexed title (for example review tasks)
  are listed separately.
- Codex injected context fragments (environment, instruction files, skill
  prompts, notifications, both approval-assessment transcript variants) are
  excluded from user prompts by marker.
- Codex subagent rollouts can be separate files; they are listed as their own
  sessions rather than folded into the parent conversation.
- Codex `--dir` matches the session's recorded working directory.
- opencode `todo` rows exist only in V1. Migrated databases keep them, so
  todos appear for any session that still has V1 todo rows; V2-only sessions
  have none.
- opencode channel builds can use `opencode-<channel>.db`. Point `OPENCODE_DB`
  at the right file when you do not use the default channel.
- Claude Code project directories encode the working directory by replacing
  non-alphanumeric characters with `-`.
- Claude Code files edited are derived from edit tool calls in the transcript,
  not from the file-history directory.
- DeepSeek harness sessions read the newest `session.vN.jsonl[.zstd]`
  generation per directory; `.lock` and `*.tmp` files are skipped, and
  migrated older generations are left alone.
- DeepSeek harness compaction checkpoints replace the compacted range on the
  live surface but do not erase transcript history, so pre-compaction prompts
  and assistant messages still appear in summaries and timelines.
- DeepSeek harness forked/resumed sessions that carry `parentSession` without
  `origin: "subagent"` are listed as regular sessions, not subagents.

## Exit status

Detail commands exit 1 when a session ID is not found or its store cannot be
read. `list` prints a warning to stderr for unavailable sources and exits 0.

## License

MIT. See `LICENSE`.
