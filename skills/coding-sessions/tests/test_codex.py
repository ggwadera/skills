import json
import os
import sys
import unittest
from pathlib import Path

SKILL_ROOT = Path(__file__).resolve().parents[1]
if str(SKILL_ROOT) not in sys.path:
    sys.path.insert(0, str(SKILL_ROOT))

import sources.codex as codex_module
from session_fixtures import TempDirTestCase, write_jsonl, zstd_available
from sources.base import EventKind
from sources.codex import CodexSource

UUID = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
ARCHIVED_UUID = "99999999-8888-7777-6666-555555555555"
DUP_UUID = "12345678-abcd-ef01-2345-6789abcdef01"
SUBAGENT_UUID = "22222222-3333-4444-5555-666666666666"
PROV_UUID = "aaaa1111-bbbb-cccc-dddd-eeee11112222"
HEARTBEAT_UUID = "aaaa2222-bbbb-cccc-dddd-eeee22223333"
AGENT_MSG_UUID = "aaaa3333-bbbb-cccc-dddd-eeee33334444"
IMAGEGEN_UUID = "aaaa4444-bbbb-cccc-dddd-eeee44445555"
ROLLBACK_UUID = "aaaa5555-bbbb-cccc-dddd-eeee55556666"
THREAD_SOURCE_UUID = "aaaa6666-bbbb-cccc-dddd-eeee66667777"
ZST_UUID = "aaaa7777-bbbb-cccc-dddd-eeee77778888"
ZST_GARBAGE_UUID = "aaaa8888-bbbb-cccc-dddd-eeee88889999"
COST_UUID = "aaaa9999-bbbb-cccc-dddd-eeee99990000"
TREE_PARENT_UUID = "aaaaaaa1-bbbb-cccc-dddd-eeeeeee10001"
TREE_CHILD_A_UUID = "aaaaaaa1-bbbb-cccc-dddd-eeeeeee10002"
TREE_CHILD_B_UUID = "aaaaaaa1-bbbb-cccc-dddd-eeeeeee10003"
TREE_GUARDIAN_UUID = "aaaaaaa1-bbbb-cccc-dddd-eeeeeee10004"
TREE_ORPHAN_UUID = "aaaaaaa1-bbbb-cccc-dddd-eeeeeee10005"
TREE_PARTIAL_CHILD_UUID = "aaaaaaa1-bbbb-cccc-dddd-eeeeeee10006"


def main_lines():
    return [
        {"type": "session_meta", "timestamp": "2026-11-12T10:00:00.000Z",
         "payload": {"id": "s-codex-1", "cwd": "/work/project",
                     "cli_version": "0.45.0", "source": "vscode",
                     "model_provider": "openai",
                     "git": {"branch": "feature/fix"}}},
        {"type": "event_msg", "timestamp": "2026-11-12T10:00:05.000Z",
         "payload": {"type": "item_completed",
                     "item": {"type": "UserMessage",
                              "content": [{"type": "input_text",
                                           "text": "Fix the flaky test"}]}}},
        {"type": "event_msg", "timestamp": "2026-11-12T10:00:06.000Z",
         "payload": {"type": "item_completed",
                     "item": {"type": "UserMessage",
                              "content": [{"type": "input_text",
                                           "text": "<environment_context># env"
                                                   "</environment_context>"}]}}},
        {"type": "event_msg", "timestamp": "2026-11-12T10:00:06.500Z",
         "payload": {"type": "task_started", "turn_id": "turn_abc",
                     "model_context_window": 272000}},
        {"type": "turn_context", "timestamp": "2026-11-12T10:00:07.000Z",
         "payload": {"model": "gpt-5.2-codex", "cwd": "/work/project"}},
        {"type": "response_item", "timestamp": "2026-11-12T10:00:10.000Z",
         "payload": {"type": "message", "role": "assistant",
                     "content": [{"type": "output_text",
                                  "text": "Running the tests."}]}},
        {"type": "response_item", "timestamp": "2026-11-12T10:00:11.000Z",
         "payload": {"type": "reasoning",
                     "summary": [{"type": "summary_text",
                                  "text": "checking logs"}]}},
        {"type": "response_item", "timestamp": "2026-11-12T10:00:12.000Z",
         "payload": {"type": "function_call", "namespace": "shell",
                     "name": "bash",
                     "arguments": "{\"command\": \"pytest\"}",
                     "call_id": "fc1", "status": "completed"}},
        {"type": "response_item", "timestamp": "2026-11-12T10:00:13.000Z",
         "payload": {"type": "function_call_output", "call_id": "fc1",
                     "output": "3 passed"}},
        {"type": "response_item", "timestamp": "2026-11-12T10:00:14.000Z",
         "payload": {"type": "custom_tool_call", "name": "apply_patch",
                     "input": "*** Begin Patch", "call_id": "ct1",
                     "status": "completed"}},
        {"type": "response_item", "timestamp": "2026-11-12T10:00:15.000Z",
         "payload": {"type": "custom_tool_call_output", "call_id": "ct1",
                     "output": "patched"}},
        {"type": "response_item", "timestamp": "2026-11-12T10:00:16.000Z",
         "payload": {"type": "local_shell_call",
                     "action": {"command": ["ls"]}, "call_id": "ls1",
                     "status": "completed"}},
        {"type": "compacted", "timestamp": "2026-11-12T10:00:20.000Z",
         "payload": {"message": "Summary of earlier work"}},
        {"type": "world_state", "timestamp": "2026-11-12T10:00:21.000Z",
         "payload": {"state": {"environments": {
             "subagents": "- agent_1: reviewer\n<agent name=\"explorer\"/>"}}}},
        {"type": "event_msg", "timestamp": "2026-11-12T10:00:22.000Z",
         "payload": {"type": "token_count",
                     "info": {"total_token_usage": {
                         "total_tokens": 120, "input_tokens": 80,
                         "output_tokens": 40}}}},
    ]


class CodexSourceTestCase(TempDirTestCase):
    def setUp(self):
        super().setUp()
        self.sessions_dir = self.root / "sessions"
        self.archived_dir = self.root / "archived_sessions"
        self.index_file = self.root / "session_index.jsonl"
        self.sessions_dir.mkdir()
        self.archived_dir.mkdir()
        for attr, value in (("CODEX_SESSIONS_DIR", self.sessions_dir),
                            ("CODEX_ARCHIVED_DIR", self.archived_dir),
                            ("CODEX_INDEX_FILE", self.index_file)):
            old = getattr(codex_module, attr)
            setattr(codex_module, attr, value)
            self.addCleanup(setattr, codex_module, attr, old)
        codex_module._LINE_CACHE.clear()
        self.source = CodexSource()

    def add_rollout(self, path, lines):
        return write_jsonl(path, lines)

    def add_main_session(self):
        self.add_rollout(
            self.sessions_dir / "2026" / "11" / "12" / f"rollout-2026-11-12T10-00-00-{UUID}.jsonl",
            main_lines())
        write_jsonl(self.index_file,
                    [{"id": UUID, "thread_name": "Fix flaky tests"}])

    def test_list_sessions_row(self):
        self.add_main_session()
        rows = self.source.list_sessions(None, True)
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row.source, "codex")
        self.assertEqual(row.session_id, UUID)
        self.assertEqual(row.project, "/work/project")
        self.assertEqual(row.title, "Fix flaky tests")
        self.assertEqual(row.lines, 15)
        self.assertEqual(row.user_prompts, 1)
        self.assertEqual(row.tool_calls, 3)
        self.assertEqual(row.compacts, 1)

    def test_list_sessions_dir_filter(self):
        self.add_main_session()
        self.assertEqual(len(self.source.list_sessions("/work/project", False)), 1)
        self.assertEqual(len(self.source.list_sessions("/work/other", False)), 0)

    def test_find_by_thread_id(self):
        self.add_main_session()
        handle = self.source.find(UUID, None)
        self.assertIsNotNone(handle)
        self.assertIn(UUID, handle.name)
        self.assertIsNotNone(self.source.find(UUID, "/work/project"))
        self.assertIsNone(self.source.find(UUID, "/work/other"))
        self.assertIsNone(self.source.find("missing-id", None))

    def test_metadata_fields(self):
        self.add_main_session()
        handle = self.source.find(UUID, None)
        meta = self.source.metadata(handle, UUID)
        self.assertEqual(meta.source, "codex")
        self.assertEqual(meta.session_id, "s-codex-1")
        self.assertEqual(meta.title, "Fix flaky tests")
        self.assertEqual(meta.cwd, "/work/project")
        self.assertEqual(meta.model, "gpt-5.2-codex")
        self.assertEqual(meta.version, "0.45.0")
        self.assertEqual(meta.git_branch, "feature/fix")
        self.assertEqual(meta.source_label, "vscode")
        self.assertEqual(meta.compact_count, 1)
        self.assertEqual(meta.first_ts, "2026-11-12T10:00:00.000Z")
        self.assertEqual(meta.last_ts, "2026-11-12T10:00:22.000Z")
        self.assertFalse(meta.is_subagent)

    def test_user_prompts_exclude_injected_fragments(self):
        self.add_main_session()
        handle = self.source.find(UUID, None)
        prompts = self.source.user_prompts(handle)
        self.assertEqual(len(prompts), 1)
        self.assertEqual(prompts[0].text, "Fix the flaky test")
        self.assertEqual(prompts[0].timestamp, "2026-11-12T10:00:05.000Z")

    def test_legacy_user_message_fallback_and_marker_strip(self):
        self.add_rollout(
            self.sessions_dir / f"rollout-2026-11-12T11-00-00-{DUP_UUID}.jsonl",
            [
                {"type": "session_meta", "timestamp": "2026-11-12T11:00:00.000Z",
                 "payload": {"id": "s-legacy", "cwd": "/work/legacy"}},
                {"type": "event_msg", "timestamp": "2026-11-12T11:00:01.000Z",
                 "payload": {"type": "user_message",
                             "message": "## My request for Codex: please review"
                                        " the diff"}},
            ])
        handle = self.source.find(DUP_UUID, None)
        prompts = self.source.user_prompts(handle)
        self.assertEqual(len(prompts), 1)
        self.assertEqual(prompts[0].text, "please review the diff")

    def test_provenance_fallback_prompts(self):
        self.add_rollout(
            self.sessions_dir / f"rollout-2026-11-12T12-00-00-{SUBAGENT_UUID}.jsonl",
            [
                {"type": "session_meta", "timestamp": "2026-11-12T12:00:00.000Z",
                 "payload": {"id": "s-prov", "cwd": "/work/prov"}},
                {"type": "response_item",
                 "timestamp": "2026-11-12T12:00:01.000Z",
                 "payload": {"type": "message", "role": "user",
                             "content": [{"type": "input_text",
                                          "text": "Provenance prompt"}],
                             "internal_chat_message_metadata_passthrough": {
                                 "content_item_kinds": ["user.text"]}}},
                {"type": "response_item",
                 "timestamp": "2026-11-12T12:00:02.000Z",
                 "payload": {"type": "message", "role": "user",
                             "content": [{"type": "input_text",
                                          "text": "<environment_context>"
                                                  "injected</environment_context>"}],
                             "internal_chat_message_metadata_passthrough": {
                                 "content_item_kinds": ["user.text"]}}},
            ])
        handle = self.source.find(SUBAGENT_UUID, None)
        prompts = self.source.user_prompts(handle)
        self.assertEqual([p.text for p in prompts], ["Provenance prompt"])

    def test_approval_transcript_prompts_excluded(self):
        self.add_rollout(
            self.sessions_dir / f"rollout-2026-11-12T13-00-00-{ARCHIVED_UUID}.jsonl",
            [
                {"type": "session_meta", "timestamp": "2026-11-12T13:00:00.000Z",
                 "payload": {"id": "s-approval", "cwd": "/work/approval"}},
                {"type": "event_msg", "timestamp": "2026-11-12T13:00:01.000Z",
                 "payload": {"type": "user_message",
                             "message": "The following is the Codex agent history"
                                        " for review"}},
            ])
        handle = self.source.find(ARCHIVED_UUID, None)
        self.assertEqual(self.source.user_prompts(handle), [])

    def test_assistant_texts_and_reasoning(self):
        self.add_main_session()
        handle = self.source.find(UUID, None)
        texts = self.source.assistant_texts(handle)
        self.assertEqual(len(texts), 1)
        self.assertEqual(texts[0].text, "Running the tests.")
        reasoning = self.source.reasoning(handle)
        self.assertEqual(len(reasoning), 1)
        self.assertEqual(reasoning[0].text, "checking logs")

    def test_tool_calls_names_outputs_and_ids(self):
        self.add_main_session()
        handle = self.source.find(UUID, None)
        calls = self.source.tool_calls(handle)
        self.assertEqual(len(calls), 3)
        self.assertEqual(calls[0].name, "shell.bash")
        self.assertEqual(calls[0].input, "{\"command\": \"pytest\"}")
        self.assertEqual(calls[0].output, "3 passed")
        self.assertEqual(calls[0].tool_id, "fc1")
        self.assertEqual(calls[1].name, "apply_patch")
        self.assertEqual(calls[1].input, "*** Begin Patch")
        self.assertEqual(calls[1].output, "patched")
        self.assertEqual(calls[1].tool_id, "ct1")
        self.assertEqual(calls[2].name, "local_shell")
        self.assertEqual(calls[2].input, "{\"command\": [\"ls\"]}")
        self.assertEqual(calls[2].output, "")
        self.assertEqual(calls[2].tool_id, "ls1")

    def test_compaction_boundaries_and_away_summaries(self):
        self.add_main_session()
        handle = self.source.find(UUID, None)
        boundaries = self.source.compact_boundaries(handle)
        self.assertEqual(len(boundaries), 1)
        self.assertEqual(boundaries[0].timestamp, "2026-11-12T10:00:20.000Z")
        self.assertEqual(boundaries[0].trigger, "compacted")
        away = self.source.away_summaries(handle)
        self.assertEqual(len(away), 1)
        self.assertEqual(away[0].content, "Summary of earlier work")

    def test_subagents_legacy_and_tag_formats(self):
        self.add_main_session()
        handle = self.source.find(UUID, None)
        subagents = self.source.subagents(handle)
        self.assertEqual(len(subagents), 2)
        self.assertEqual(subagents[0].agent_id, "agent_1")
        self.assertEqual(subagents[0].nickname, "reviewer")
        self.assertEqual(subagents[1].agent_id, "explorer")
        self.assertEqual(subagents[1].nickname, "explorer")

    def test_timeline_event_kinds_in_order(self):
        self.add_main_session()
        handle = self.source.find(UUID, None)
        events = self.source.timeline_events(handle)
        kinds = [e.kind for e in events]
        self.assertEqual(kinds, [
            EventKind.SESSION_META,
            EventKind.USER_MESSAGE,
            EventKind.TASK_STARTED,
            EventKind.TURN_CONTEXT,
            EventKind.ASSISTANT_TEXT,
            EventKind.REASONING,
            EventKind.TOOL_CALL,
            EventKind.TOOL_RESULT,
            EventKind.TOOL_CALL,
            EventKind.TOOL_RESULT,
            EventKind.TOOL_CALL,
            EventKind.COMPACT_BOUNDARY,
            EventKind.WORLD_STATE,
            EventKind.TOKEN_COUNT,
        ])
        task = events[2]
        self.assertEqual(task.metadata["turn_id"], "turn_abc")
        self.assertEqual(task.metadata["model_ctx"], 272000)
        turn_context = events[3]
        self.assertEqual(turn_context.text, "/work/project")
        session_meta = events[0]
        self.assertEqual(session_meta.metadata["session_id"], "s-codex-1")
        self.assertEqual(session_meta.metadata["cwd"], "/work/project")
        self.assertEqual(session_meta.metadata["version"], "0.45.0")
        boundary = events[11]
        self.assertEqual(boundary.metadata["summary_chars"],
                         len("Summary of earlier work"))
        token_count = events[13]
        self.assertEqual(token_count.metadata["total_tokens"], 120)
        self.assertEqual(token_count.metadata["input_tokens"], 80)
        self.assertEqual(token_count.metadata["output_tokens"], 40)

    def test_archived_sessions_listed_and_found(self):
        self.add_rollout(
            self.archived_dir / f"rollout-2026-10-01T09-00-00-{ARCHIVED_UUID}.jsonl",
            [
                {"type": "session_meta", "timestamp": "2026-10-01T09:00:00.000Z",
                 "payload": {"id": "s-archived", "cwd": "/work/archived"}},
                {"type": "event_msg", "timestamp": "2026-10-01T09:00:01.000Z",
                 "payload": {"type": "user_message",
                             "message": "Archived prompt"}},
            ])
        write_jsonl(self.index_file,
                    [{"id": ARCHIVED_UUID, "thread_name": "Archived work"}])
        rows = self.source.list_sessions(None, True)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].session_id, ARCHIVED_UUID)
        self.assertEqual(rows[0].title, "Archived work")
        handle = self.source.find(ARCHIVED_UUID, None)
        self.assertIsNotNone(handle)
        self.assertEqual(handle.parent, self.archived_dir)

    def test_reverted_rollouts_collapse_in_list(self):
        def dup_lines(extra):
            lines = [{"type": "session_meta",
                      "timestamp": "2026-11-12T09:00:00.000Z",
                      "payload": {"id": "s-dup", "cwd": "/work/dup"}}]
            for i in range(extra):
                lines.append({"type": "event_msg",
                              "timestamp": "2026-11-12T09:00:01.000Z",
                              "payload": {"type": "token_count",
                                          "info": {"total_token_usage": {
                                              "total_tokens": i}}}})
            return lines

        short = self.add_rollout(
            self.sessions_dir / "2026" / "11" / "12" / f"rollout-2026-11-12T09-00-00-{DUP_UUID}.jsonl",
            dup_lines(2))
        long = self.add_rollout(
            self.sessions_dir / "2026" / "11" / "12" / f"rollout-2026-11-12T11-00-00-{DUP_UUID}.jsonl",
            dup_lines(5))
        rows = self.source.list_sessions(None, True)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].session_id, DUP_UUID)
        self.assertEqual(rows[0].lines, 6)
        self.assertEqual(rows[0].user_prompts, 0)

        now = 1_000_000_000
        os.utime(short, (now - 2000, now - 2000))
        os.utime(long, (now - 1000, now - 1000))
        self.assertEqual(self.source.find(DUP_UUID, None), long)
        os.utime(short, (now, now))
        self.assertEqual(self.source.find(DUP_UUID, None), short)

    def test_subagent_rollout_flag_and_title(self):
        self.add_rollout(
            self.sessions_dir / "2026" / "11" / "12" / f"rollout-2026-11-12T14-00-00-{SUBAGENT_UUID}.jsonl",
            [
                {"type": "session_meta", "timestamp": "2026-11-12T14:00:00.000Z",
                 "payload": {"id": "s-sub", "cwd": "/work",
                             "source": {"subagent": {"agent_id": "x"}},
                             "agent_nickname": "reviewer"}},
            ])
        handle = self.source.find(SUBAGENT_UUID, None)
        meta = self.source.metadata(handle, SUBAGENT_UUID)
        self.assertTrue(meta.is_subagent)
        self.assertEqual(meta.nickname, "reviewer")
        self.assertEqual(meta.title, "subagent reviewer")
        rows = self.source.list_sessions(None, True)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].title, "subagent reviewer")

    def _write_rollout(self, uuid, name_ts, lines):
        return self.add_rollout(
            self.sessions_dir / "2026" / "11" / "12" /
            f"rollout-{name_ts}-{uuid}.jsonl", lines)

    @staticmethod
    def _meta_line(session_id, cwd="/work"):
        return {"type": "session_meta", "timestamp": "2026-11-12T15:00:00.000Z",
                "payload": {"id": session_id, "cwd": cwd}}

    @staticmethod
    def _user_response_item(text, kinds=None, provenance=None, ts="2026-11-12T15:00:01.000Z"):
        passthrough = {}
        if kinds is not None:
            passthrough["content_item_kinds"] = kinds
        if provenance is not None:
            passthrough["content_item_metadata"] = [
                {"provenance": provenance} if isinstance(provenance, dict)
                else {"provenance": {"type": provenance}}
            ]
        payload = {"type": "message", "role": "user",
                   "content": [{"type": "input_text", "text": text}]}
        if passthrough:
            payload["internal_chat_message_metadata_passthrough"] = passthrough
        return {"type": "response_item", "timestamp": ts, "payload": payload}

    def test_provenance_metadata_filters_injected_messages(self):
        self._write_rollout(PROV_UUID, "2026-11-12T15-00-00", [
            self._meta_line("s-prov-meta"),
            self._user_response_item(
                "Keep me", kinds=["user.text"], provenance={"type": "user"}),
            self._user_response_item(
                "harness echo", kinds=["user.text"],
                provenance={"type": "harness", "hook": False}),
            self._user_response_item(
                "agents md", kinds=["agents_md.instructions"],
                provenance={"type": "agents_md"}),
            self._user_response_item(
                "skill prompt", kinds=["user.text"],
                provenance={"type": "skills"}),
            self._user_response_item(
                "Legacy kinds only", kinds=["user.text"]),
        ])
        handle = self.source.find(PROV_UUID, None)
        prompts = self.source.user_prompts(handle)
        self.assertEqual([p.text for p in prompts], ["Keep me", "Legacy kinds only"])

    def test_heartbeat_kind_excluded_in_provenance_path(self):
        self._write_rollout(HEARTBEAT_UUID, "2026-11-12T15-10-00", [
            self._meta_line("s-heartbeat"),
            self._user_response_item(
                "beat", kinds=["user.heartbeat"], provenance={"type": "user"}),
            self._user_response_item(
                "real prompt", kinds=["user.text"], provenance={"type": "user"}),
        ])
        handle = self.source.find(HEARTBEAT_UUID, None)
        prompts = self.source.user_prompts(handle)
        self.assertEqual([p.text for p in prompts], ["real prompt"])

    def test_heartbeat_marker_excluded_in_item_completed_path(self):
        self._write_rollout(HEARTBEAT_UUID, "2026-11-12T15-20-00", [
            self._meta_line("s-heartbeat-item"),
            {"type": "event_msg", "timestamp": "2026-11-12T15:20:01.000Z",
             "payload": {"type": "item_completed",
                         "item": {"type": "UserMessage",
                                  "content": [{"type": "input_text",
                                               "text": "<heartbeat>\n"
                                                       "  <automation_id>x"
                                                       "</automation_id>"
                                                       "</heartbeat>"}]}}},
            {"type": "event_msg", "timestamp": "2026-11-12T15:20:02.000Z",
             "payload": {"type": "item_completed",
                         "item": {"type": "UserMessage",
                                  "content": [{"type": "input_text",
                                               "text": "normal prompt"}]}}},
        ])
        handle = self.source.find(HEARTBEAT_UUID, None)
        prompts = self.source.user_prompts(handle)
        self.assertEqual([p.text for p in prompts], ["normal prompt"])

    def test_agent_message_timeline_event(self):
        self._write_rollout(AGENT_MSG_UUID, "2026-11-12T15-30-00", [
            self._meta_line("s-agent-msg"),
            {"type": "response_item", "timestamp": "2026-11-12T15:30:01.000Z",
             "payload": {"type": "agent_message", "author": "/root",
                         "recipient": "/root/reviews",
                         "content": [{"type": "input_text",
                                      "text": "NEW_TASK for reviews"},
                                     {"type": "encrypted_content",
                                      "encrypted_content": "opaque"}]}},
            {"type": "response_item", "timestamp": "2026-11-12T15:30:02.000Z",
             "payload": {"type": "agent_message", "author": "/root",
                         "recipient": "/root/other",
                         "content": [{"type": "encrypted_content",
                                      "encrypted_content": "opaque"}]}},
        ])
        handle = self.source.find(AGENT_MSG_UUID, None)
        events = self.source.timeline_events(handle)
        agent_msgs = [e for e in events
                      if e.kind == EventKind.INTER_AGENT_MESSAGE]
        self.assertEqual(len(agent_msgs), 1)
        self.assertEqual(agent_msgs[0].text, "NEW_TASK for reviews")
        self.assertEqual(agent_msgs[0].metadata["author"], "/root")
        self.assertEqual(agent_msgs[0].metadata["recipient"], "/root/reviews")
        self.assertEqual(self.source.assistant_texts(handle), [])
        self.assertEqual(self.source.user_prompts(handle), [])

    def test_image_generation_call_tool_call(self):
        self._write_rollout(IMAGEGEN_UUID, "2026-11-12T15-40-00", [
            self._meta_line("s-imagegen"),
            {"type": "response_item", "timestamp": "2026-11-12T15:40:01.000Z",
             "payload": {"type": "image_generation_call", "id": "igc_1",
                         "status": "completed",
                         "revised_prompt": "a diagram of the rollout format",
                         "result": "file://rendered.png"}},
        ])
        handle = self.source.find(IMAGEGEN_UUID, None)
        calls = self.source.tool_calls(handle)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0].name, "image_generation")
        self.assertEqual(calls[0].input, "a diagram of the rollout format")
        self.assertEqual(calls[0].tool_id, "igc_1")
        self.assertEqual(calls[0].status, "completed")

    def test_thread_rolled_back_event_keeps_prompts(self):
        self._write_rollout(ROLLBACK_UUID, "2026-11-12T15-50-00", [
            self._meta_line("s-rollback"),
            {"type": "event_msg", "timestamp": "2026-11-12T15:50:01.000Z",
             "payload": {"type": "item_completed",
                         "item": {"type": "UserMessage",
                                  "content": [{"type": "input_text",
                                               "text": "before rollback"}]}}},
            {"type": "event_msg", "timestamp": "2026-11-12T15:50:02.000Z",
             "payload": {"type": "thread_rolled_back", "num_turns": 1}},
            {"type": "event_msg", "timestamp": "2026-11-12T15:50:03.000Z",
             "payload": {"type": "item_completed",
                         "item": {"type": "UserMessage",
                                  "content": [{"type": "input_text",
                                               "text": "after rollback"}]}}},
            {"type": "ghost_snapshot", "timestamp": "2026-11-12T15:50:04.000Z",
             "payload": {"type": "ghost_snapshot", "data": "legacy"}},
        ])
        handle = self.source.find(ROLLBACK_UUID, None)
        prompts = self.source.user_prompts(handle)
        self.assertEqual([p.text for p in prompts],
                         ["before rollback", "after rollback"])
        events = self.source.timeline_events(handle)
        rollbacks = [e for e in events
                     if e.kind == EventKind.THREAD_ROLLED_BACK]
        self.assertEqual(len(rollbacks), 1)
        self.assertEqual(rollbacks[0].metadata["num_turns"], 1)
        self.assertFalse(any(
            "ghost" in str(e.metadata).lower() for e in events))

    def test_subagent_detection_via_thread_source(self):
        self._write_rollout(THREAD_SOURCE_UUID, "2026-11-12T16-00-00", [
            {"type": "session_meta", "timestamp": "2026-11-12T16:00:00.000Z",
             "payload": {"id": "s-thread-source", "cwd": "/work",
                         "source": "subagent_thread_spawn",
                         "thread_source": "subagent",
                         "agent_nickname": "scout"}},
        ])
        handle = self.source.find(THREAD_SOURCE_UUID, None)
        meta = self.source.metadata(handle, THREAD_SOURCE_UUID)
        self.assertTrue(meta.is_subagent)
        self.assertEqual(meta.nickname, "scout")
        self.assertEqual(meta.title, "subagent scout")
        self.assertEqual(meta.source_label, "subagent_thread_spawn")

    def test_zst_rollout_discovered_and_read(self):
        if not zstd_available():
            self.skipTest("no zstd backend available")
        from session_fixtures import compress_zstd
        lines = [
            self._meta_line("s-zst", cwd="/work/zst"),
            {"type": "event_msg", "timestamp": "2026-11-12T16:10:01.000Z",
             "payload": {"type": "item_completed",
                         "item": {"type": "UserMessage",
                                  "content": [{"type": "input_text",
                                               "text": "compressed prompt"}]}}},
        ]
        data = "\n".join(json.dumps(line) for line in lines).encode("utf-8")
        compressed = compress_zstd(data)
        self.assertIsNotNone(compressed)
        rollout = (self.sessions_dir / "2026" / "11" / "12" /
                   f"rollout-2026-11-12T16-10-00-{ZST_UUID}.jsonl.zst")
        rollout.parent.mkdir(parents=True)
        rollout.write_bytes(compressed)
        garbage = (self.sessions_dir / "2026" / "11" / "12" /
                   f"rollout-2026-11-12T16-11-00-{ZST_GARBAGE_UUID}.jsonl.zst")
        garbage.write_bytes(b"not-a-zstd-frame")

        rows = self.source.list_sessions(None, True)
        self.assertEqual([r.session_id for r in rows], [ZST_UUID])
        self.assertEqual(rows[0].user_prompts, 1)
        handle = self.source.find(ZST_UUID, None)
        self.assertIsNotNone(handle)
        prompts = self.source.user_prompts(handle)
        self.assertEqual([p.text for p in prompts], ["compressed prompt"])

    def test_metadata_estimated_cost_and_quality_guards(self):
        prices = {"version": 1, "usd_per_mtok": {
            "gpt-5.2-codex": {"input": 1.25, "cached_input": 0.125,
                              "output": 10.0}}}
        price_file = self.root / "prices.json"
        price_file.write_text(json.dumps(prices), encoding="utf-8")
        previous = os.environ.get("CODEX_PRICE_TABLE")
        os.environ["CODEX_PRICE_TABLE"] = str(price_file)
        from sources import codex_prices
        codex_prices._TABLE_CACHE.clear()
        self.addCleanup(codex_prices._TABLE_CACHE.clear)

        def restore_prices():
            if previous is None:
                os.environ.pop("CODEX_PRICE_TABLE", None)
            else:
                os.environ["CODEX_PRICE_TABLE"] = previous
        self.addCleanup(restore_prices)

        self._write_rollout(COST_UUID, "2026-11-12T17-00-00", [
            self._meta_line("s-cost", cwd="/work/cost"),
            {"type": "turn_context", "timestamp": "2026-11-12T17:00:01.000Z",
             "payload": {"model": "gpt-5.2-codex", "cwd": "/work/cost"}},
            {"type": "token_usage_record",
             "timestamp": "2026-11-12T17:00:02.000Z",
             "payload": {"model": "gpt-5.2-codex",
                         "usage": {"input_tokens": 1_000_000,
                                   "cached_input_tokens": 800_000,
                                   "output_tokens": 200_000},
                         "thread_token_usage": {"input_tokens": 1_000_000,
                                                "cached_input_tokens": 800_000,
                                                "output_tokens": 200_000}}},
            {"type": "event_msg", "timestamp": "2026-11-12T17:00:03.000Z",
             "payload": {"type": "task_complete", "duration_ms": 4000}},
            {"type": "event_msg", "timestamp": "2026-11-12T17:00:04.000Z",
             "payload": {"type": "turn_aborted", "duration_ms": 1000}},
        ])
        handle = self.source.find(COST_UUID, None)
        meta = self.source.metadata(handle, COST_UUID)
        self.assertTrue(meta.cost_estimated)
        self.assertFalse(meta.cost_partial)
        self.assertAlmostEqual(meta.cost, 2.35)
        self.assertEqual((meta.tasks, meta.aborts), (1, 1))
        rows = self.source.list_sessions(None, True)
        row = [r for r in rows if r.session_id == COST_UUID][0]
        self.assertAlmostEqual(row.cost, 2.35)
        self.assertTrue(row.cost_estimated)
        self.assertFalse(row.cost_partial)
        self.assertEqual(row.aborts, 1)
        self.assertEqual(row.tasks, 1)


class CodexUsageTests(unittest.TestCase):
    def test_usage_prefers_thread_record_and_sums_turn_durations(self):
        from sources.codex import _usage_from_lines
        lines = [
            {"type": "event_msg", "payload": {"type": "token_count",
             "info": {"total_token_usage": {"input_tokens": 10,
                                            "output_tokens": 1}}}},
            {"type": "token_usage_record", "payload": {
                "thread_token_usage": {"input_tokens": 900, "output_tokens": 90}}},
            {"type": "event_msg", "payload": {"type": "task_complete",
                                              "duration_ms": 4000}},
            {"type": "event_msg", "payload": {"type": "turn_aborted",
                                              "duration_ms": 1000}},
        ]
        tokens_input, tokens_output, active_ms = _usage_from_lines(lines)
        self.assertEqual(tokens_input, 900)
        self.assertEqual(tokens_output, 90)
        self.assertEqual(active_ms, 5000)

    def test_usage_falls_back_to_token_count(self):
        from sources.codex import _usage_from_lines
        lines = [
            {"type": "event_msg", "payload": {"type": "token_count",
             "info": {"total_token_usage": {"input_tokens": 10,
                                            "output_tokens": 2}}}},
        ]
        tokens_input, tokens_output, active_ms = _usage_from_lines(lines)
        self.assertEqual((tokens_input, tokens_output, active_ms), (10, 2, 0))

    def test_task_stats_counts_complete_and_aborted(self):
        from sources.codex import _task_stats_from_lines
        lines = [
            {"type": "event_msg", "payload": {"type": "task_complete",
                                              "duration_ms": 4000}},
            {"type": "event_msg", "payload": {"type": "task_started"}},
            {"type": "event_msg", "payload": {"type": "turn_aborted",
                                              "duration_ms": 1000}},
            {"type": "response_item", "payload": {"type": "message"}},
        ]
        self.assertEqual(_task_stats_from_lines(lines), (1, 1))
        self.assertEqual(_task_stats_from_lines([]), (0, 0))


class TempPriceTableTestCase(TempDirTestCase):
    """Points CODEX_PRICE_TABLE at a temp file built from self.PRICES."""

    PRICES: dict = {"version": 1, "usd_per_mtok": {}}

    def setUp(self):
        super().setUp()
        price_file = self.root / "model-prices.json"
        price_file.write_text(json.dumps(self.PRICES), encoding="utf-8")
        self._previous_prices = os.environ.get("CODEX_PRICE_TABLE")
        os.environ["CODEX_PRICE_TABLE"] = str(price_file)
        self.addCleanup(self._restore_prices)

    @staticmethod
    def _clear_price_cache():
        from sources import codex_prices
        codex_prices._TABLE_CACHE.clear()

    def _restore_prices(self):
        self._clear_price_cache()
        if self._previous_prices is None:
            os.environ.pop("CODEX_PRICE_TABLE", None)
        else:
            os.environ["CODEX_PRICE_TABLE"] = self._previous_prices


class CodexPriceLookupTests(TempPriceTableTestCase):
    PRICES = {
        "version": 1,
        "usd_per_mtok": {
            "gpt": {"input": 0.5, "output": 5.0},
            "gpt-test": {"input": 1.25, "cached_input": 0.125, "output": 10.0},
            "gpt-test-free": {"input": 0, "output": 0},
            "gpt-test-unpriced": None,
        },
    }

    def test_lookup_exact_date_suffix_and_prefix(self):
        from sources.codex_prices import lookup_price
        self.assertEqual(lookup_price("gpt-test")["input"], 1.25)
        self.assertEqual(lookup_price("gpt-test-2026-11-12")["input"], 1.25)
        self.assertEqual(lookup_price("gpt-other")["input"], 0.5)
        self.assertEqual(lookup_price("gpt-test-free")["input"], 0)
        self.assertIsNone(lookup_price("gpt-test-unpriced"))
        self.assertIsNone(lookup_price("claude-x"))
        self.assertIsNone(lookup_price(""))

    def test_price_usage_split_cache_write_and_free(self):
        from sources.codex_prices import price_usage
        usage = {"input_tokens": 1_000_000, "cached_input_tokens": 800_000,
                 "cache_write_input_tokens": 100_000, "output_tokens": 200_000}
        # (200k * 1.25 + 800k * 0.125 + 100k * 1.25 + 200k * 10) / 1e6
        self.assertAlmostEqual(price_usage(usage, "gpt-test"),
                               0.25 + 0.1 + 0.125 + 2.0)
        self.assertEqual(price_usage(usage, "gpt-test-free"), 0.0)
        unpriced = set()
        self.assertEqual(price_usage(usage, "mystery", unpriced=unpriced), 0.0)
        self.assertEqual(unpriced, {"mystery"})


class CodexEstimateCostTests(TempPriceTableTestCase):
    PRICES = {
        "version": 1,
        "usd_per_mtok": {
            "gpt-a": {"input": 1.25, "cached_input": 0.125, "output": 10.0},
            "gpt-b": {"input": 2.0, "output": 20.0},
        },
    }

    @staticmethod
    def _record(model, usage, thread):
        return {"type": "token_usage_record",
                "payload": {"model": model, "usage": usage,
                            "thread_token_usage": thread}}

    def test_prices_each_record_with_its_model(self):
        from sources.codex import _estimate_cost_from_lines
        lines = [
            {"type": "turn_context", "payload": {"model": "gpt-a"}},
            self._record("gpt-a",
                         {"input_tokens": 1_000_000,
                          "cached_input_tokens": 800_000,
                          "output_tokens": 100_000},
                         {"input_tokens": 1_000_000,
                          "cached_input_tokens": 800_000,
                          "output_tokens": 100_000}),
            {"type": "turn_context", "payload": {"model": "gpt-b"}},
            self._record("gpt-b",
                         {"input_tokens": 500_000,
                          "cached_input_tokens": 0,
                          "output_tokens": 50_000},
                         {"input_tokens": 1_500_000,
                          "cached_input_tokens": 800_000,
                          "output_tokens": 150_000}),
        ]
        cost, partial, unpriced = _estimate_cost_from_lines(lines)
        # gpt-a: 200k*1.25 + 800k*0.125 + 100k*10 = 1.35
        # gpt-b: 500k*2.0 + 50k*20 = 2.0
        self.assertAlmostEqual(cost, 3.35)
        self.assertFalse(partial)
        self.assertEqual(unpriced, "")

    def test_record_without_model_uses_turn_context_model(self):
        from sources.codex import _estimate_cost_from_lines
        lines = [
            {"type": "turn_context", "payload": {"model": "gpt-a"}},
            {"type": "token_usage_record",
             "payload": {"usage": {"input_tokens": 200_000,
                                   "cached_input_tokens": 0,
                                   "output_tokens": 0},
                         "thread_token_usage": {"input_tokens": 200_000,
                                                "output_tokens": 0}}},
        ]
        cost, partial, unpriced = _estimate_cost_from_lines(lines)
        self.assertAlmostEqual(cost, 0.25)
        self.assertFalse(partial)
        self.assertEqual(unpriced, "")

    def test_residual_carry_in_priced_with_first_model(self):
        from sources.codex import _estimate_cost_from_lines
        lines = [
            {"type": "turn_context", "payload": {"model": "gpt-a"}},
            self._record("gpt-a",
                         {"input_tokens": 100_000,
                          "cached_input_tokens": 0,
                          "output_tokens": 0},
                         {"input_tokens": 300_000,
                          "cached_input_tokens": 0,
                          "output_tokens": 0}),
        ]
        cost, partial, unpriced = _estimate_cost_from_lines(lines)
        # 100k at 1.25 plus a 200k carry-in at 1.25, per 1M
        self.assertAlmostEqual(cost, 0.125 + 0.25)
        self.assertFalse(partial)

    def test_unknown_model_marks_partial_not_free(self):
        from sources.codex import _estimate_cost_from_lines
        lines = [
            {"type": "turn_context", "payload": {"model": "gpt-a"}},
            self._record("mystery",
                         {"input_tokens": 1_000_000,
                          "cached_input_tokens": 0,
                          "output_tokens": 0},
                         {"input_tokens": 1_000_000,
                          "cached_input_tokens": 0,
                          "output_tokens": 0}),
        ]
        cost, partial, unpriced = _estimate_cost_from_lines(lines)
        self.assertEqual(cost, 0.0)
        self.assertTrue(partial)
        self.assertEqual(unpriced, "mystery")

    def test_usage_without_model_marks_partial(self):
        from sources.codex import _estimate_cost_from_lines
        lines = [
            {"type": "token_usage_record",
             "payload": {"usage": {"input_tokens": 1_000,
                                   "output_tokens": 10},
                         "thread_token_usage": {"input_tokens": 1_000,
                                                "output_tokens": 10}}},
        ]
        cost, partial, unpriced = _estimate_cost_from_lines(lines)
        self.assertEqual(cost, 0.0)
        self.assertTrue(partial)
        self.assertEqual(unpriced, "")

    def test_token_count_fallback_uses_session_model(self):
        from sources.codex import _estimate_cost_from_lines
        lines = [
            {"type": "turn_context", "payload": {"model": "gpt-b"}},
            {"type": "event_msg", "payload": {"type": "token_count",
             "info": {"total_token_usage": {"input_tokens": 1_000_000,
                                            "output_tokens": 100_000}}}},
        ]
        cost, partial, unpriced = _estimate_cost_from_lines(lines)
        # 1M * 2.0 + 100k * 20, per 1M
        self.assertAlmostEqual(cost, 4.0)
        self.assertFalse(partial)
        self.assertEqual(unpriced, "")

    def test_token_count_without_model_is_partial(self):
        from sources.codex import _estimate_cost_from_lines
        lines = [
            {"type": "event_msg", "payload": {"type": "token_count",
             "info": {"total_token_usage": {"input_tokens": 1_000,
                                            "output_tokens": 10}}}},
        ]
        cost, partial, unpriced = _estimate_cost_from_lines(lines)
        self.assertEqual(cost, 0.0)
        self.assertTrue(partial)
        self.assertEqual(unpriced, "")

    def test_no_usage_data_yields_zero(self):
        from sources.codex import _estimate_cost_from_lines
        self.assertEqual(_estimate_cost_from_lines([]), (0.0, False, ""))
        lines = [{"type": "session_meta", "payload": {"id": "s"}}]
        self.assertEqual(_estimate_cost_from_lines(lines), (0.0, False, ""))


class CodexTreeRollupTests(CodexSourceTestCase, TempPriceTableTestCase):
    PRICES = {
        "version": 1,
        "usd_per_mtok": {
            "gpt-a": {"input": 1.0, "output": 10.0},
            "gpt-b": {"input": 2.0, "output": 20.0},
        },
    }

    @staticmethod
    def _tree_meta(session_id, source="vscode", **extra):
        payload = {"id": session_id, "cwd": "/work", "cli_version": "0.50.0",
                   "source": source}
        payload.update(extra)
        return {"type": "session_meta", "timestamp": "2026-11-12T16:00:00.000Z",
                "payload": payload}

    @staticmethod
    def _usage_lines(model, input_tokens, output_tokens):
        usage = {"input_tokens": input_tokens, "cached_input_tokens": 0,
                 "cache_write_input_tokens": 0, "output_tokens": output_tokens}
        return [
            {"type": "turn_context", "timestamp": "2026-11-12T16:00:05.000Z",
             "payload": {"model": model}},
            {"type": "token_usage_record", "timestamp": "2026-11-12T16:00:06.000Z",
             "payload": {"model": model, "usage": usage,
                         "thread_token_usage": usage}},
        ]

    def _write_tree_session(self, uuid, lines):
        return self.add_rollout(
            self.sessions_dir / "2026" / "11" / "12" /
            f"rollout-2026-11-12T16-00-00-{uuid}.jsonl", lines)

    def _write_parent(self):
        self._write_tree_session(TREE_PARENT_UUID, [
            self._tree_meta("s-parent"),
            *self._usage_lines("gpt-a", 1_000_000, 100_000),
        ])

    def _write_child_a(self):
        self._write_tree_session(TREE_CHILD_A_UUID, [
            self._tree_meta(
                "s-child-a",
                source={"subagent": {"thread_spawn": {
                    "parent_thread_id": TREE_PARENT_UUID}}},
                parent_thread_id=TREE_PARENT_UUID,
                thread_source="subagent",
                agent_nickname="alpha"),
            *self._usage_lines("gpt-b", 500_000, 50_000),
        ])

    def _write_child_b_legacy_source(self):
        self._write_tree_session(TREE_CHILD_B_UUID, [
            self._tree_meta(
                "s-child-b",
                source={"subagent": {"thread_spawn": {
                    "parent_thread_id": TREE_PARENT_UUID}}},
                agent_nickname="beta"),
            *self._usage_lines("gpt-a", 200_000, 10_000),
        ])

    def _write_guardian(self):
        self._write_tree_session(TREE_GUARDIAN_UUID, [
            self._tree_meta(
                "s-guardian",
                source={"subagent": {"other": "guardian"}},
                parent_thread_id=TREE_PARENT_UUID,
                thread_source="guardian_review"),
            *self._usage_lines("codex-auto-review", 10_000, 1_000),
        ])

    def _write_orphan(self):
        self._write_tree_session(TREE_ORPHAN_UUID, [
            self._tree_meta(
                "s-orphan",
                parent_thread_id="77777777-8888-9999-0000-111111111111",
                thread_source="subagent",
                agent_nickname="orphan"),
            *self._usage_lines("gpt-a", 10_000, 0),
        ])

    def _write_unpriced_child(self):
        self._write_tree_session(TREE_PARTIAL_CHILD_UUID, [
            self._tree_meta(
                "s-partial",
                parent_thread_id=TREE_PARENT_UUID,
                thread_source="subagent",
                agent_nickname="gamma"),
            *self._usage_lines("mystery", 10_000, 0),
        ])

    def test_meta_extracts_parent_and_thread_source(self):
        self._write_parent()
        self._write_child_a()
        self._write_child_b_legacy_source()
        self._write_guardian()
        parent = self.source.metadata(
            self.source.find(TREE_PARENT_UUID, None), TREE_PARENT_UUID)
        self.assertEqual(parent.parent_session_id, "")
        self.assertEqual(parent.thread_source, "")
        child_a = self.source.metadata(
            self.source.find(TREE_CHILD_A_UUID, None), TREE_CHILD_A_UUID)
        self.assertEqual(child_a.parent_session_id, TREE_PARENT_UUID)
        self.assertEqual(child_a.thread_source, "subagent")
        child_b = self.source.metadata(
            self.source.find(TREE_CHILD_B_UUID, None), TREE_CHILD_B_UUID)
        self.assertEqual(child_b.parent_session_id, TREE_PARENT_UUID)
        self.assertEqual(child_b.thread_source, "subagent")
        guardian = self.source.metadata(
            self.source.find(TREE_GUARDIAN_UUID, None), TREE_GUARDIAN_UUID)
        self.assertEqual(guardian.parent_session_id, TREE_PARENT_UUID)
        self.assertEqual(guardian.thread_source, "guardian_review")

    def test_tree_rolls_children_into_parent(self):
        self._write_parent()
        self._write_child_a()
        self._write_child_b_legacy_source()
        rows = self.source.list_sessions(None, True, tree=True)
        self.assertEqual([r.session_id for r in rows], [TREE_PARENT_UUID])
        row = rows[0]
        self.assertAlmostEqual(row.cost, 4.3)
        self.assertEqual(row.tokens_input, 1_700_000)
        self.assertEqual(row.tokens_output, 160_000)
        self.assertEqual(row.rolled_agents, 2)
        self.assertFalse(row.cost_partial)

    def test_children_stay_separate_without_tree(self):
        self._write_parent()
        self._write_child_a()
        self._write_child_b_legacy_source()
        rows = self.source.list_sessions(None, True)
        self.assertEqual(len(rows), 3)
        parent = [r for r in rows if r.session_id == TREE_PARENT_UUID][0]
        self.assertAlmostEqual(parent.cost, 2.0)
        self.assertEqual(parent.rolled_agents, 0)
        self.assertAlmostEqual(sum(r.cost for r in rows), 4.3)

    def test_tree_excludes_guardian_and_keeps_orphans(self):
        self._write_parent()
        self._write_child_a()
        self._write_guardian()
        self._write_orphan()
        rows = self.source.list_sessions(None, True, tree=True)
        self.assertEqual({r.session_id for r in rows},
                         {TREE_PARENT_UUID, TREE_GUARDIAN_UUID, TREE_ORPHAN_UUID})
        parent = [r for r in rows if r.session_id == TREE_PARENT_UUID][0]
        self.assertAlmostEqual(parent.cost, 4.0)
        self.assertEqual(parent.rolled_agents, 1)
        self.assertFalse(parent.cost_partial)
        guardian = [r for r in rows if r.session_id == TREE_GUARDIAN_UUID][0]
        self.assertTrue(guardian.cost_partial)

    def test_tree_partial_child_flags_parent(self):
        self._write_parent()
        self._write_unpriced_child()
        rows = self.source.list_sessions(None, True, tree=True)
        self.assertEqual([r.session_id for r in rows], [TREE_PARENT_UUID])
        row = rows[0]
        self.assertAlmostEqual(row.cost, 2.0)
        self.assertEqual(row.rolled_agents, 1)
        self.assertTrue(row.cost_partial)


if __name__ == "__main__":
    unittest.main()