"""Codex session source adapter.

Codex stores one JSONL file per session under
~/.codex/sessions/YYYY/MM/DD/rollout-<timestamp>-<session-id>.jsonl (active)
and ~/.codex/archived_sessions/rollout-<timestamp>-<session-id>.jsonl
(archived). Either location may hold a zstd-compressed
rollout-...-<session-id>.jsonl.zst instead; compressed files decode through
sources/zstd_util.py and are skipped when no backend can decode them.

Real user prompts are recovered from event_msg/item_completed UserMessage
items, which both legacy and paginated rollouts persist. A response_item
message with user provenance metadata is the next fallback; event_msg
user_message is the legacy-only last resort. Injected context fragments
(environment, AGENTS.md instructions, skill prompts, notifications,
heartbeats) are classified primarily by the authoritative provenance
field Codex writes on every user-role response item
(internal_chat_message_metadata_passthrough.content_item_metadata with
provenance type "user"), with content_item_kinds as a secondary gate
(any "user.*" kind except "user.heartbeat") and marker prefixes as a
final fallback.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

from .base import (
    AssistantText,
    AwaySummary,
    CompactBoundary,
    EventKind,
    Prompt,
    ReasoningEntry,
    SessionMeta,
    SessionRow,
    SessionSource,
    SubagentInfo,
    TimelineEvent,
    ToolCall,
    content_matches,
)
from .codex_prices import load_price_table, num, price_usage
from .zstd_util import ZstdDecodeError, decompress_zstd

CODEX_DIR = Path(os.environ.get("CODEX_DIR", Path.home() / ".codex"))
CODEX_SESSIONS_DIR = CODEX_DIR / "sessions"
CODEX_ARCHIVED_DIR = CODEX_DIR / "archived_sessions"
CODEX_INDEX_FILE = CODEX_DIR / "session_index.jsonl"

# Rollout filename suffixes; .jsonl.zst is the zstd-compressed variant
# (codex-rs/rollout/src/compression.rs) and *.tmp partials are ignored.
_ROLLOUT_GLOBS = ("*.jsonl", "*.jsonl.zst")

_INJECTED_MARKERS = (
    "# AGENTS.md instructions",
    "## Referenced chats with Codex",
    "<environment_context>",
    "<heartbeat>",
    "<recommended_plugins>",
    "<subagent_notification>",
    "<skill>",
    "<skills_instructions>",
    "<permissions instructions>",
    "<app-context>",
    "<user_shell_command>",
    "<turn_aborted>",
    "<goal_context>",
    "<external_",
    "<codex_internal_context",
    "The following is the Codex agent history",
)

# Scheduled heartbeat inputs carry the "user.heartbeat" content-item kind
# (codex-rs/history/src/heartbeat.rs) and must not count as user prompts.
_USER_KIND_EXCLUDED = ("user.heartbeat",)

_TOOL_CALL_TYPES = (
    "custom_tool_call",
    "function_call",
    "image_generation_call",
    "local_shell_call",
    "web_search_call",
    "tool_search_call",
)

_TOOL_OUTPUT_TYPES = (
    "custom_tool_call_output",
    "function_call_output",
    "tool_search_output",
)

_AGENT_TAG = re.compile(r'<agent\b[^>]*\bname="([^"]+)"')
_UUID_RE = re.compile(r"([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})")


def _thread_id_from_name(path: Path) -> str:
    match = _UUID_RE.search(path.name)
    return match.group(1) if match else ""


def _session_cwd(path: Path) -> str:
    for obj in _read_jsonl(path):
        if obj.get("type") == "session_meta":
            return (obj.get("payload") or {}).get("cwd", "")
    return ""


def _read_jsonl(path: Path) -> list[dict]:
    try:
        if path.name.endswith(".zst"):
            text = decompress_zstd(path.read_bytes()).decode(
                "utf-8", errors="replace")
        else:
            text = path.read_text(encoding="utf-8", errors="replace")
    except (OSError, ZstdDecodeError):
        # Unreadable or undecodable files (including .jsonl.zst with no
        # available zstd backend) are skipped, mirroring Codex's tolerant
        # rollout reader.
        return []
    lines: list[dict] = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict):
            lines.append(obj)
    return lines


_LINE_CACHE: dict[str, tuple[int, int, list[dict]]] = {}
_CACHE_LIMIT = 4


def _read_jsonl_cached(path: Path) -> list[dict]:
    key = str(path)
    try:
        stat = path.stat()
    except OSError:
        return []
    cached = _LINE_CACHE.get(key)
    if cached and cached[0] == stat.st_size and cached[1] == int(stat.st_mtime):
        return cached[2]
    lines = _read_jsonl(path)
    _LINE_CACHE[key] = (stat.st_size, int(stat.st_mtime), lines)
    while len(_LINE_CACHE) > _CACHE_LIMIT:
        _LINE_CACHE.pop(next(iter(_LINE_CACHE)))
    return lines


def _read_session_index() -> dict[str, dict]:
    index: dict[str, dict] = {}
    if not CODEX_INDEX_FILE.is_file():
        return index
    with open(CODEX_INDEX_FILE, "r", encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                entry = json.loads(line)
                sid = entry.get("id", "")
                if sid:
                    index[sid] = entry
            except json.JSONDecodeError:
                pass
    return index


def _all_session_files() -> list[Path]:
    files: list[Path] = []
    if CODEX_SESSIONS_DIR.is_dir():
        for pattern in _ROLLOUT_GLOBS:
            files.extend(
                f for f in CODEX_SESSIONS_DIR.rglob(pattern) if f.is_file())
    if CODEX_ARCHIVED_DIR.is_dir():
        for pattern in _ROLLOUT_GLOBS:
            files.extend(
                f for f in CODEX_ARCHIVED_DIR.glob(pattern) if f.is_file())
    return files


def _find_session_file(session_id: str) -> Path | None:
    candidates: list[Path] = []
    targets = (
        (CODEX_SESSIONS_DIR, True),
        (CODEX_ARCHIVED_DIR, False),
    )
    for directory, recursive in targets:
        if not directory.is_dir():
            continue
        for pattern in (f"rollout-*-{session_id}.jsonl",
                        f"rollout-*-{session_id}.jsonl.zst",
                        f"*{session_id}*.jsonl",
                        f"*{session_id}*.jsonl.zst"):
            matches = directory.rglob(pattern) if recursive else directory.glob(pattern)
            for candidate in matches:
                if candidate.is_file() and candidate not in candidates:
                    candidates.append(candidate)
    if not candidates:
        return None

    def _mtime_key(path: Path) -> tuple[float, str]:
        try:
            return (path.stat().st_mtime, path.name)
        except OSError:
            return (0.0, path.name)

    return max(candidates, key=_mtime_key)


def _content_text(content) -> str:
    if isinstance(content, str):
        return content
    parts: list[str] = []
    if isinstance(content, list):
        for block in content:
            if not isinstance(block, dict):
                continue
            if block.get("type") in ("input_text", "output_text", "text"):
                parts.append(block.get("text", ""))
    return "\n".join(parts)


def _is_injected(text: str) -> bool:
    stripped = text.lstrip()
    return any(stripped.startswith(marker) for marker in _INJECTED_MARKERS)


def _passthrough_is_user(passthrough: dict) -> bool:
    """Classify a user-role response item via Codex's own provenance data.

    ``content_item_metadata`` provenance (codex-rs/protocol/src/models/
    item_metadata.rs: user | harness | agents_md | skills | tool |
    developer_instructions | model | custom) is authoritative when present;
    ``content_item_kinds`` gates rollouts written before that field existed.
    """
    kinds = passthrough.get("content_item_kinds") or []
    if not any(
        isinstance(kind, str)
        and kind.startswith("user.")
        and kind not in _USER_KIND_EXCLUDED
        for kind in kinds
    ):
        return False
    metadata = passthrough.get("content_item_metadata")
    if not isinstance(metadata, list) or not metadata:
        return True
    for entry in metadata:
        if not isinstance(entry, dict):
            continue
        provenance = entry.get("provenance")
        if isinstance(provenance, dict):
            if provenance.get("type") == "user":
                return True
        elif provenance == "user":
            return True
    return False


def _raw_prompt_text(source: str, obj_type: str, payload: dict) -> str | None:
    if source == "item_completed":
        if obj_type != "event_msg" or payload.get("type") != "item_completed":
            return None
        item = payload.get("item", {})
        if item.get("type") != "UserMessage":
            return None
        return _content_text(item.get("content"))
    if source == "provenance":
        if obj_type != "response_item":
            return None
        if payload.get("type") != "message" or payload.get("role") != "user":
            return None
        passthrough = payload.get("internal_chat_message_metadata_passthrough") or {}
        if not _passthrough_is_user(passthrough):
            return None
        return _content_text(payload.get("content"))
    if source == "user_message":
        if obj_type != "event_msg" or payload.get("type") != "user_message":
            return None
        return payload.get("message", "")
    return None


def _is_approval_transcript(lines: list[dict]) -> bool:
    source = _prompt_source(lines)
    for obj in lines:
        text = _raw_prompt_text(source, obj.get("type", ""), obj.get("payload", {}))
        if text is None:
            continue
        return text.lstrip().startswith("The following is the Codex agent history")
    return False


def _clean_prompt(text: str) -> str | None:
    if not text:
        return None
    if text.startswith("## My request for Codex:"):
        text = text.split("## My request for Codex:", 1)[1].strip()
    if not text or _is_injected(text):
        return None
    return text


def _prompt_source(lines: list[dict]) -> str:
    for obj in lines:
        if obj.get("type") != "event_msg":
            continue
        payload = obj.get("payload", {})
        if payload.get("type") == "item_completed":
            item = payload.get("item", {})
            if item.get("type") == "UserMessage":
                return "item_completed"
    for obj in lines:
        if obj.get("type") != "response_item":
            continue
        payload = obj.get("payload", {})
        if payload.get("type") != "message" or payload.get("role") != "user":
            continue
        passthrough = payload.get("internal_chat_message_metadata_passthrough") or {}
        if _passthrough_is_user(passthrough):
            return "provenance"
    for obj in lines:
        if obj.get("type") != "event_msg":
            continue
        if (obj.get("payload") or {}).get("type") == "user_message":
            return "user_message"
    return "none"


def _user_prompt_text(source: str, obj_type: str, payload: dict) -> str | None:
    if source == "item_completed":
        if obj_type != "event_msg" or payload.get("type") != "item_completed":
            return None
        item = payload.get("item", {})
        if item.get("type") != "UserMessage":
            return None
        return _clean_prompt(_content_text(item.get("content")))
    if source == "provenance":
        if obj_type != "response_item":
            return None
        if payload.get("type") != "message" or payload.get("role") != "user":
            return None
        passthrough = payload.get("internal_chat_message_metadata_passthrough") or {}
        if not _passthrough_is_user(passthrough):
            return None
        return _clean_prompt(_content_text(payload.get("content")))
    if source == "user_message":
        if obj_type != "event_msg" or payload.get("type") != "user_message":
            return None
        return _clean_prompt(payload.get("message", ""))
    return None


def _tool_call_payload(payload: dict) -> dict | None:
    ptype = payload.get("type")
    if ptype == "custom_tool_call":
        raw_input = payload.get("input", "")
        return {
            "name": payload.get("name", ""),
            "input": raw_input if isinstance(raw_input, str) else json.dumps(raw_input),
            "status": payload.get("status", ""),
            "call_id": payload.get("call_id", "") or payload.get("id", ""),
        }
    if ptype == "function_call":
        raw_args = payload.get("arguments", "")
        name = payload.get("name", "")
        namespace = payload.get("namespace", "")
        if namespace:
            name = f"{namespace}.{name}"
        return {
            "name": name,
            "input": raw_args if isinstance(raw_args, str) else json.dumps(raw_args),
            "status": payload.get("status", ""),
            "call_id": payload.get("call_id", "") or payload.get("id", ""),
        }
    if ptype == "local_shell_call":
        action = payload.get("action", {})
        return {
            "name": "local_shell",
            "input": json.dumps(action) if action else "",
            "status": payload.get("status", ""),
            "call_id": payload.get("call_id", "") or payload.get("id", ""),
        }
    if ptype == "tool_search_call":
        arguments = payload.get("arguments", "")
        return {
            "name": "tool_search",
            "input": arguments if isinstance(arguments, str) else json.dumps(arguments),
            "status": payload.get("status", ""),
            "call_id": payload.get("call_id", "") or payload.get("id", ""),
        }
    if ptype == "web_search_call":
        action = payload.get("action", payload.get("query", ""))
        return {
            "name": "web_search",
            "input": json.dumps(action) if isinstance(action, (dict, list)) else str(action),
            "status": payload.get("status", ""),
            "call_id": payload.get("call_id", "") or payload.get("id", ""),
        }
    if ptype == "image_generation_call":
        # codex-rs/protocol/src/models.rs:1386-1398 — the persisted item is the
        # completed call: status, revised_prompt, and the inline result.
        return {
            "name": "image_generation",
            "input": payload.get("revised_prompt", ""),
            "status": payload.get("status", ""),
            "call_id": payload.get("call_id", "") or payload.get("id", ""),
        }
    return None


def _usage_from_lines(lines: list[dict]) -> tuple[int, int, int]:
    """Return (input_tokens, output_tokens, active_ms) for a rollout.

    Tokens prefer the newest ``thread_token_usage`` record (exact provider
    accounting); ``event_msg/token_count`` totals are the fallback because a
    post-compaction count can be a context-window estimate. Active time is the
    sum of completed and aborted turn durations, which excludes idle gaps
    between user turns.
    """
    tokens_input = 0
    tokens_output = 0
    active_ms = 0
    total_usage: dict | None = None
    for obj in lines:
        obj_type = obj.get("type", "")
        payload = obj.get("payload")
        if not isinstance(payload, dict):
            continue
        if obj_type == "token_usage_record":
            thread = payload.get("thread_token_usage")
            if isinstance(thread, dict):
                total_usage = thread
        elif obj_type == "event_msg":
            ev_type = payload.get("type", "")
            if ev_type == "token_count":
                info = payload.get("info")
                total = info.get("total_token_usage") if isinstance(info, dict) else None
                if isinstance(total, dict):
                    total_usage = total
            elif ev_type in ("task_complete", "turn_aborted"):
                duration = payload.get("duration_ms") or 0
                if isinstance(duration, (int, float)) and duration > 0:
                    active_ms += int(duration)
    if total_usage:
        tokens_input = total_usage.get("input_tokens") or 0
        tokens_output = total_usage.get("output_tokens") or 0
    return tokens_input, tokens_output, active_ms


_USAGE_FIELDS = (
    "input_tokens",
    "cached_input_tokens",
    "cache_write_input_tokens",
    "output_tokens",
)


def _estimate_cost_from_lines(lines: list[dict]) -> tuple[float, bool, str]:
    """Estimate session cost in USD from rollout token accounting.

    Per-response ``token_usage_record`` usage is priced with the model that
    produced it: the record's own ``model`` when present, otherwise the
    nearest preceding ``turn_context`` model. The difference between the
    newest ``thread_token_usage`` and the summed per-response usage is
    carry-in from a resumed thread segment; it is priced with the first
    record's model. Rollouts without usage records fall back to the newest
    ``token_count`` total priced with the session model. Usage that cannot
    be priced (missing model or no price entry) is never treated as free:
    the session is flagged partial and the models are reported. Returns
    (cost_usd, partial, unpriced_models_csv).
    """
    table = load_price_table()
    session_model = ""
    last_turn_model = ""
    records: list[tuple[str, dict]] = []
    final_thread: dict | None = None
    token_count_total: dict | None = None
    unpriced: set[str] = set()
    unattributed = False
    for obj in lines:
        obj_type = obj.get("type", "")
        payload = obj.get("payload")
        if not isinstance(payload, dict):
            continue
        if obj_type == "turn_context":
            turn_model = payload.get("model")
            if isinstance(turn_model, str) and turn_model:
                if not session_model:
                    session_model = turn_model
                last_turn_model = turn_model
        elif obj_type == "token_usage_record":
            usage = payload.get("usage")
            if isinstance(usage, dict):
                model = payload.get("model")
                if not isinstance(model, str) or not model:
                    model = last_turn_model
                records.append((model, usage))
            thread = payload.get("thread_token_usage")
            if isinstance(thread, dict):
                final_thread = thread
        elif obj_type == "event_msg" and payload.get("type") == "token_count":
            info = payload.get("info")
            total = info.get("total_token_usage") if isinstance(info, dict) else None
            if isinstance(total, dict):
                token_count_total = total
    if records:
        cost = 0.0
        for model, usage in records:
            cost += price_usage(usage, model, table, unpriced)
            if not model and any(num(usage.get(field)) for field in _USAGE_FIELDS):
                unattributed = True
        if final_thread:
            sums = {field: 0.0 for field in _USAGE_FIELDS}
            for _, usage in records:
                for field in _USAGE_FIELDS:
                    sums[field] += num(usage.get(field))
            residual = {
                field: num(final_thread.get(field)) - sums[field]
                for field in _USAGE_FIELDS
            }
            if any(value > 0 for value in residual.values()):
                cost += price_usage(residual, records[0][0], table, unpriced)
        return cost, bool(unpriced) or unattributed, ",".join(sorted(unpriced))
    if token_count_total:
        if not session_model:
            return 0.0, True, ""
        cost = price_usage(token_count_total, session_model, table, unpriced)
        return cost, bool(unpriced), ",".join(sorted(unpriced))
    return 0.0, False, ""


def _task_stats_from_lines(lines: list[dict]) -> tuple[int, int]:
    """Return (completed tasks, aborted turns) from event_msg items."""
    tasks = 0
    aborts = 0
    for obj in lines:
        if obj.get("type") != "event_msg":
            continue
        payload = obj.get("payload")
        if not isinstance(payload, dict):
            continue
        ev_type = payload.get("type", "")
        if ev_type == "task_complete":
            tasks += 1
        elif ev_type == "turn_aborted":
            aborts += 1
    return tasks, aborts


class CodexSource(SessionSource):
    name = "codex"

    def list_sessions(self, dir_path: str | None, all_dirs: bool,
                      limit: int = 200, *, tree: bool = False,
                      needle: str | None = None,
                      deep: bool = False) -> list[SessionRow]:
        index = _read_session_index()
        # (meta, row, matched) per segment; matched is per-segment, but a
        # group (thread) is kept when any of its segments matched.
        groups: dict[str, list[tuple[SessionMeta, SessionRow, bool]]] = {}
        for f in _all_session_files():
            try:
                lines = _read_jsonl(f)
            except Exception:
                continue
            if not lines:
                continue
            meta = self._meta_from_lines(lines, f, index)
            if not all_dirs and dir_path and (meta.cwd or "") != dir_path:
                continue
            prompts = self._prompts_from_lines(lines)
            tools = self._tool_calls_from_lines(lines)
            texts = self._assistant_texts_from_lines(lines)
            compacted = self._compacted_from_lines(lines)
            matched = True
            if needle:
                matched = content_matches(
                    needle, meta.title, prompts, deep=deep,
                    assistant_texts=texts,
                    tool_calls=tools,
                    reasoning=self._reasoning_from_lines(lines) if deep else (),
                    away_summaries=[
                        AwaySummary(timestamp=item["timestamp"],
                                    content=item["message"])
                        for item in compacted if item["message"]
                    ],
                )
            thread_id = _thread_id_from_name(f) or meta.session_id or f.stem
            try:
                size = f.stat().st_size
            except OSError:
                size = 0
            row = SessionRow(
                source="codex",
                session_id=thread_id,
                project=meta.cwd or "",
                title=meta.title,
                lines=meta.line_count,
                user_prompts=len(prompts),
                tool_calls=len(tools),
                assistant_texts=len(texts),
                compacts=len(compacted),
                last_ts=meta.last_ts,
                file_size=size,
                cost=meta.cost,
                cost_estimated=meta.cost_estimated,
                cost_partial=meta.cost_partial,
                tokens_input=meta.tokens_input,
                tokens_output=meta.tokens_output,
                duration_s=meta.duration_s,
                aborts=meta.aborts,
                tasks=meta.tasks,
            )
            if meta.is_subagent:
                key = f"{meta.session_id}|{meta.nickname or thread_id}"
            else:
                key = meta.session_id or thread_id
            groups.setdefault(key, []).append((meta, row, matched))
        pairs: list[tuple[SessionMeta, SessionRow]] = []
        for group in groups.values():
            if needle and not any(item[2] for item in group):
                continue
            representative = max(
                group, key=lambda item: (item[1].lines, item[1].last_ts))
            pairs.append((representative[0], representative[1]))
            rep_title = representative[0].title
            for meta, row, matched in group:
                if row is representative[1]:
                    continue
                if matched and meta.title and meta.title != rep_title:
                    pairs.append((meta, row))
        if tree:
            return self._rollup_children(pairs)
        return [row for _, row in pairs]

    @staticmethod
    def _rollup_children(pairs: list[tuple[SessionMeta, SessionRow]]) -> list[SessionRow]:
        """Fold direct ``thread_spawn`` subagent rows into their parent row.

        Mirrors the aggregation Codex's backend thread estimates use: a
        thread's estimate covers the thread plus its direct spawned
        children; guardian-review threads and deeper descendants are
        excluded, and children whose parent row is absent stay visible.
        Token and cost figures absorb each child while interaction
        counters (prompts, tools, aborts, tasks) remain the parent's own.
        """
        parents: dict[str, SessionRow] = {}
        for meta, row in pairs:
            if not meta.is_subagent and row.session_id and row.session_id not in parents:
                parents[row.session_id] = row
        rows: list[SessionRow] = []
        for meta, row in pairs:
            parent = parents.get(meta.parent_session_id) if meta.parent_session_id else None
            if (meta.thread_source == "subagent" and parent is not None
                    and parent is not row):
                parent.cost += row.cost
                parent.cost_partial = parent.cost_partial or row.cost_partial
                parent.tokens_input += row.tokens_input
                parent.tokens_output += row.tokens_output
                parent.rolled_agents += 1
                continue
            rows.append(row)
        return rows

    def find(self, session_id: str, dir_path: str | None) -> Path | None:
        path = _find_session_file(session_id)
        if path is None:
            return None
        if dir_path and _session_cwd(path) != dir_path:
            return None
        return path

    def _meta_from_lines(self, lines: list[dict], f: Path,
                         index: dict[str, dict] | None = None) -> SessionMeta:
        session_id = ""
        cwd = ""
        model = ""
        provider = ""
        version = ""
        source = ""
        git_branch = ""
        first_ts = ""
        last_ts = ""
        is_subagent = False
        nickname = ""
        parent_thread_id = ""
        thread_source = ""
        for obj in lines:
            obj_type = obj.get("type", "")
            ts = obj.get("timestamp", "")
            if ts:
                if not first_ts:
                    first_ts = ts
                last_ts = ts
            payload = obj.get("payload", {})
            if obj_type == "session_meta":
                if not session_id:
                    session_id = payload.get("session_id", "") or payload.get("id", "")
                if not cwd:
                    cwd = payload.get("cwd", "")
                if not version:
                    version = payload.get("cli_version", "")
                if not parent_thread_id:
                    parent_thread_id = payload.get("parent_thread_id", "") or ""
                if not thread_source:
                    thread_source = payload.get("thread_source", "") or ""
                raw_source = payload.get("source", "")
                # Subagent threads: source carries a "subagent" dict (older
                # builds) or a "subagent_thread_spawn" string, and newer
                # builds also stamp thread_source: "subagent".
                if not is_subagent and (
                    (isinstance(raw_source, dict) and "subagent" in raw_source)
                    or (isinstance(raw_source, str) and raw_source.startswith("subagent"))
                    or payload.get("thread_source") == "subagent"
                ):
                    is_subagent = True
                if not source:
                    source = raw_source if isinstance(raw_source, str) else json.dumps(raw_source)
                subagent_source = raw_source.get("subagent") if isinstance(raw_source, dict) else None
                if isinstance(subagent_source, dict):
                    spawn = subagent_source.get("thread_spawn")
                    if isinstance(spawn, dict):
                        if not parent_thread_id:
                            parent_thread_id = spawn.get("parent_thread_id", "") or ""
                        if not thread_source:
                            thread_source = "subagent"
                    elif "other" in subagent_source and not thread_source:
                        thread_source = "guardian_review"
                elif (isinstance(raw_source, str)
                      and raw_source.startswith("subagent") and not thread_source):
                    thread_source = "subagent"
                if not nickname:
                    nickname = payload.get("agent_nickname", "") or payload.get("agent_role", "")
                if not provider:
                    provider = payload.get("model_provider", "")
                git = payload.get("git") or {}
                if not git_branch and isinstance(git, dict):
                    git_branch = git.get("branch", "")
            elif obj_type == "turn_context":
                if payload.get("model"):
                    model = payload.get("model", "")
        title = ""
        thread_id = _thread_id_from_name(f)
        keys = (thread_id,) if is_subagent else (thread_id, session_id)
        if index is not None:
            for key in keys:
                if key and key in index:
                    candidate = index[key].get("thread_name", "")
                    if candidate:
                        title = candidate
                        break
        if not title and is_subagent:
            title = f"subagent {nickname}".strip()
        tokens_input, tokens_output, active_ms = _usage_from_lines(lines)
        cost, cost_partial, unpriced_models = _estimate_cost_from_lines(lines)
        tasks, aborts = _task_stats_from_lines(lines)
        return SessionMeta(
            source="codex",
            session_id=session_id or f.stem,
            title=title,
            cwd=cwd,
            model=model or provider,
            version=version,
            git_branch=git_branch,
            line_count=len(lines),
            first_ts=first_ts,
            last_ts=last_ts,
            compact_count=len(self._compacted_from_lines(lines)),
            file_size=f.stat().st_size if f.is_file() else 0,
            cost=cost,
            cost_estimated=True,
            cost_partial=cost_partial,
            unpriced_models=unpriced_models,
            tokens_input=tokens_input,
            tokens_output=tokens_output,
            duration_s=active_ms // 1000,
            aborts=aborts,
            tasks=tasks,
            source_label=source,
            is_subagent=is_subagent,
            nickname=nickname,
            parent_session_id=parent_thread_id,
            thread_source=thread_source,
        )

    def _prompts_from_lines(self, lines: list[dict]) -> list[Prompt]:
        if _is_approval_transcript(lines):
            return []
        source = _prompt_source(lines)
        prompts: list[Prompt] = []
        for obj in lines:
            text = _user_prompt_text(source, obj.get("type", ""), obj.get("payload", {}))
            if text:
                prompts.append(Prompt(text=text, timestamp=obj.get("timestamp", "")))
        return prompts

    def _assistant_texts_from_lines(self, lines: list[dict]) -> list[AssistantText]:
        texts: list[AssistantText] = []
        for obj in lines:
            if obj.get("type") != "response_item":
                continue
            payload = obj.get("payload", {})
            if payload.get("type") != "message":
                continue
            if payload.get("role", "") != "assistant":
                continue
            content = payload.get("content", [])
            if not isinstance(content, list):
                continue
            for block in content:
                if isinstance(block, dict) and block.get("type") == "output_text":
                    texts.append(AssistantText(
                        text=block.get("text", ""),
                        timestamp=obj.get("timestamp", ""),
                    ))
        return texts

    def _reasoning_from_lines(self, lines: list[dict]) -> list[ReasoningEntry]:
        reasoning: list[ReasoningEntry] = []
        for obj in lines:
            if obj.get("type") != "response_item":
                continue
            payload = obj.get("payload", {})
            if payload.get("type") != "reasoning":
                continue
            summaries = payload.get("summary", [])
            if not isinstance(summaries, list):
                continue
            parts: list[str] = []
            for s in summaries:
                if isinstance(s, dict) and s.get("type") == "summary_text":
                    parts.append(s.get("text", ""))
            if parts:
                reasoning.append(ReasoningEntry(
                    text=" | ".join(parts),
                    timestamp=obj.get("timestamp", ""),
                ))
        return reasoning

    def _tool_calls_from_lines(self, lines: list[dict]) -> list[ToolCall]:
        outputs: dict[str, str] = {}
        for obj in lines:
            if obj.get("type") != "response_item":
                continue
            payload = obj.get("payload", {})
            if payload.get("type") not in _TOOL_OUTPUT_TYPES:
                continue
            call_id = payload.get("call_id", "")
            if not call_id or "output" not in payload:
                continue
            raw = payload.get("output", "")
            outputs[call_id] = raw if isinstance(raw, str) else _content_text(raw)
        calls: list[ToolCall] = []
        for obj in lines:
            if obj.get("type") != "response_item":
                continue
            parsed = _tool_call_payload(obj.get("payload", {}))
            if parsed is None:
                continue
            calls.append(ToolCall(
                name=parsed["name"],
                input=parsed["input"],
                timestamp=obj.get("timestamp", ""),
                status=parsed["status"],
                tool_id=parsed["call_id"],
                output=outputs.get(parsed["call_id"], ""),
            ))
        return calls

    def _compacted_from_lines(self, lines: list[dict]) -> list[dict]:
        items: list[dict] = []
        for obj in lines:
            if obj.get("type") == "compacted":
                items.append({
                    "timestamp": obj.get("timestamp", ""),
                    "message": (obj.get("payload") or {}).get("message", ""),
                })
        return items

    def _subagents_from_lines(self, lines: list[dict]) -> list[SubagentInfo]:
        subagents: list[SubagentInfo] = []
        seen_ids: set[str] = set()
        for obj in lines:
            if obj.get("type") != "world_state":
                continue
            payload = obj.get("payload", {})
            state = payload.get("state", {})
            envs = state.get("environments", {})
            sa_str = envs.get("subagents", "") if isinstance(envs, dict) else ""
            if not sa_str:
                continue
            for raw_line in sa_str.split("\n"):
                line = raw_line.strip()
                if not line:
                    continue
                tag = _AGENT_TAG.search(line)
                if tag:
                    name = tag.group(1)
                    if name and name not in seen_ids:
                        seen_ids.add(name)
                        subagents.append(SubagentInfo(agent_id=name, nickname=name))
                    continue
                line = line.lstrip("- ").strip()
                if ":" not in line:
                    continue
                agent_id, nickname = line.split(":", 1)
                agent_id = agent_id.strip()
                nickname = nickname.strip()
                if agent_id and agent_id not in seen_ids:
                    seen_ids.add(agent_id)
                    subagents.append(SubagentInfo(
                        agent_id=agent_id,
                        nickname=nickname,
                    ))
        return subagents

    def metadata(self, handle: Any, session_id: str) -> SessionMeta:
        lines = _read_jsonl_cached(handle)
        return self._meta_from_lines(lines, handle, _read_session_index())

    def user_prompts(self, handle: Any) -> list[Prompt]:
        return self._prompts_from_lines(_read_jsonl_cached(handle))

    def assistant_texts(self, handle: Any) -> list[AssistantText]:
        return self._assistant_texts_from_lines(_read_jsonl_cached(handle))

    def tool_calls(self, handle: Any) -> list[ToolCall]:
        return self._tool_calls_from_lines(_read_jsonl_cached(handle))

    def compact_boundaries(self, handle: Any) -> list[CompactBoundary]:
        return [
            CompactBoundary(
                timestamp=item["timestamp"],
                trigger="compacted",
                pre_tokens=0,
                post_tokens=0,
                dropped_tokens=0,
                duration_ms=0,
            )
            for item in self._compacted_from_lines(_read_jsonl_cached(handle))
        ]

    def away_summaries(self, handle: Any) -> list[AwaySummary]:
        return [
            AwaySummary(timestamp=item["timestamp"], content=item["message"])
            for item in self._compacted_from_lines(_read_jsonl_cached(handle))
            if item["message"]
        ]

    def reasoning(self, handle: Any) -> list[ReasoningEntry]:
        return self._reasoning_from_lines(_read_jsonl_cached(handle))

    def subagents(self, handle: Any) -> list[SubagentInfo]:
        return self._subagents_from_lines(_read_jsonl_cached(handle))

    def timeline_events(self, handle: Any) -> list[TimelineEvent]:
        lines = _read_jsonl_cached(handle)
        prompt_source = "none" if _is_approval_transcript(lines) else _prompt_source(lines)
        has_compacted = any(obj.get("type") == "compacted" for obj in lines)
        events: list[TimelineEvent] = []
        for obj in lines:
            obj_type = obj.get("type", "")
            ts = obj.get("timestamp", "")
            payload = obj.get("payload", {})

            # Legacy ghost_snapshot response items are skipped on read by
            # Codex itself (codex-rs/rollout/src/recorder.rs:1292-1353).
            if obj_type == "ghost_snapshot":
                continue

            text = _user_prompt_text(prompt_source, obj_type, payload)
            if text:
                events.append(TimelineEvent(
                    timestamp=ts, kind=EventKind.USER_MESSAGE, text=text,
                ))
                continue

            if obj_type == "session_meta":
                events.append(TimelineEvent(
                    timestamp=ts, kind=EventKind.SESSION_META,
                    metadata={
                        "session_id": payload.get("session_id", "") or payload.get("id", ""),
                        "cwd": payload.get("cwd", ""),
                        "version": payload.get("cli_version", ""),
                    },
                ))
            elif obj_type == "turn_context":
                events.append(TimelineEvent(
                    timestamp=ts, kind=EventKind.TURN_CONTEXT,
                    text=payload.get("cwd", ""),
                ))
            elif obj_type == "compacted":
                message = payload.get("message", "")
                events.append(TimelineEvent(
                    timestamp=ts, kind=EventKind.COMPACT_BOUNDARY,
                    metadata={"summary_chars": len(message)},
                ))
            elif obj_type == "world_state":
                state = payload.get("state", {})
                envs = state.get("environments", {})
                sa = envs.get("subagents") if isinstance(envs, dict) else None
                if sa:
                    events.append(TimelineEvent(
                        timestamp=ts, kind=EventKind.WORLD_STATE,
                        text=sa[:200],
                    ))
            elif obj_type == "event_msg":
                ev_type = payload.get("type", "")
                if ev_type == "task_started":
                    events.append(TimelineEvent(
                        timestamp=ts, kind=EventKind.TASK_STARTED,
                        metadata={
                            "turn_id": payload.get("turn_id", ""),
                            "model_ctx": payload.get("model_context_window", 0),
                        },
                    ))
                elif ev_type == "agent_message":
                    events.append(TimelineEvent(
                        timestamp=ts, kind=EventKind.ASSISTANT_TEXT,
                        text=payload.get("message", ""),
                    ))
                elif ev_type == "agent_reasoning":
                    events.append(TimelineEvent(
                        timestamp=ts, kind=EventKind.REASONING,
                        text=payload.get("text", ""),
                    ))
                elif ev_type == "token_count":
                    info = payload.get("info", {})
                    total = info.get("total_token_usage", {}) if isinstance(info, dict) else {}
                    events.append(TimelineEvent(
                        timestamp=ts, kind=EventKind.TOKEN_COUNT,
                        metadata={
                            "total_tokens": total.get("total_tokens", 0),
                            "input_tokens": total.get("input_tokens", 0),
                            "output_tokens": total.get("output_tokens", 0),
                        },
                    ))
                elif ev_type == "thread_rolled_back":
                    # Codex replay drops the newest N user turns after this
                    # marker; the extractor surfaces the marker only.
                    events.append(TimelineEvent(
                        timestamp=ts, kind=EventKind.THREAD_ROLLED_BACK,
                        metadata={"num_turns": payload.get("num_turns", 0)},
                    ))
            elif obj_type == "response_item":
                ri_type = payload.get("type", "")
                if ri_type == "message":
                    role = payload.get("role", "")
                    content = payload.get("content", [])
                    if isinstance(content, list):
                        for block in content:
                            if not isinstance(block, dict):
                                continue
                            btype = block.get("type", "")
                            if btype == "output_text":
                                events.append(TimelineEvent(
                                    timestamp=ts, kind=EventKind.ASSISTANT_TEXT,
                                    text=block.get("text", ""),
                                    metadata={"role": role},
                                ))
                elif ri_type == "agent_message":
                    # Inter-agent communication in multi-agent threads
                    # (codex-rs/protocol/src/models.rs:1181-1192); carries
                    # author/recipient routing, never assistant output.
                    content = payload.get("content", [])
                    if isinstance(content, list):
                        parts = [
                            block.get("text", "")
                            for block in content
                            if isinstance(block, dict)
                            and block.get("type") == "input_text"
                        ]
                        if parts:
                            events.append(TimelineEvent(
                                timestamp=ts,
                                kind=EventKind.INTER_AGENT_MESSAGE,
                                text="\n".join(parts),
                                metadata={
                                    "author": payload.get("author", ""),
                                    "recipient": payload.get("recipient", ""),
                                },
                            ))
                elif ri_type == "reasoning":
                    summaries = payload.get("summary", [])
                    parts: list[str] = []
                    for s in summaries if isinstance(summaries, list) else []:
                        if isinstance(s, dict) and s.get("type") == "summary_text":
                            parts.append(s.get("text", ""))
                    if parts:
                        events.append(TimelineEvent(
                            timestamp=ts, kind=EventKind.REASONING,
                            text=" | ".join(parts),
                        ))
                elif ri_type in _TOOL_CALL_TYPES:
                    parsed = _tool_call_payload(payload)
                    if parsed:
                        events.append(TimelineEvent(
                            timestamp=ts, kind=EventKind.TOOL_CALL,
                            tool_name=parsed["name"],
                            tool_input=parsed["input"],
                            tool_status=parsed["status"],
                            tool_id=parsed["call_id"],
                        ))
                elif ri_type == "compaction":
                    if not has_compacted:
                        events.append(TimelineEvent(
                            timestamp=ts, kind=EventKind.COMPACTION,
                            metadata={"auto": False, "encrypted": True},
                        ))
                elif ri_type in _TOOL_OUTPUT_TYPES:
                    raw = payload.get("output", "")
                    text = raw if isinstance(raw, str) else _content_text(raw)
                    events.append(TimelineEvent(
                        timestamp=ts, kind=EventKind.TOOL_RESULT,
                        text=text,
                        tool_id=payload.get("call_id", ""),
                    ))
        return events
