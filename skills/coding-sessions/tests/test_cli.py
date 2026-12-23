import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

SKILL_ROOT = Path(__file__).resolve().parents[1]
if str(SKILL_ROOT) not in sys.path:
    sys.path.insert(0, str(SKILL_ROOT))

from session_fixtures import (
    CLAUDE_CLI_CWD,
    TempDirTestCase,
    build_claude_fixture,
    build_codex_fixture,
    build_dsh_fixture,
    build_opencode_fixture,
    write_jsonl,
)
from sources.claude import _encode_cwd


class CliTestCase(TempDirTestCase):
    def setUp(self):
        super().setUp()
        self.claude_dir = self.root / "claude"
        self.codex_dir = self.root / "codex"
        self.db_path = self.root / "opencode.db"
        self.claude_id = build_claude_fixture(self.claude_dir)
        self.codex_id = build_codex_fixture(self.codex_dir)
        self.opencode_id = build_opencode_fixture(self.db_path)
        self.env = dict(os.environ)
        self.env.update({
            "CLAUDE_DIR": str(self.claude_dir),
            "CODEX_DIR": str(self.codex_dir),
            "OPENCODE_DB": str(self.db_path),
            "DSH_HOME": str(self.root / "empty-dsh"),
        })

    def run_cli(self, *args):
        return subprocess.run(
            [sys.executable, str(SKILL_ROOT / "session_extract.py"), *args],
            capture_output=True, text=True, env=self.env,
            cwd=str(SKILL_ROOT),
        )

    def test_list_defaults_to_cwd_without_matches(self):
        result = self.run_cli("list")
        self.assertEqual(result.returncode, 0)
        self.assertIn("No sessions found from any source.", result.stdout)

    def test_list_all_three_sources(self):
        result = self.run_cli("list", "--all")
        self.assertEqual(result.returncode, 0)
        self.assertIn(self.claude_id, result.stdout)
        self.assertIn(self.codex_id, result.stdout)
        self.assertIn(self.opencode_id, result.stdout)
        self.assertIn("Total: 3 session(s)", result.stdout)

    def test_list_stats_columns(self):
        result = self.run_cli("list", "--stats", "--all")
        self.assertEqual(result.returncode, 0)
        self.assertIn("Tok in", result.stdout)
        self.assertIn("Tok out", result.stdout)
        self.assertIn("Active", result.stdout)
        self.assertIn("Aborts", result.stdout)
        self.assertIn("P/Task", result.stdout)
        self.assertIn("0.2500", result.stdout)
        self.assertIn("Cost is recorded for opencode and estimated", result.stdout)

    def test_list_stats_codex_estimated_cost_and_quality_guards(self):
        prices = {"version": 1, "usd_per_mtok": {
            "gpt-5.2-codex": {"input": 1.25, "cached_input": 0.125,
                              "output": 10.0}}}
        self.env["CODEX_PRICE_TABLE"] = str(self.root / "codex-prices.json")
        Path(self.env["CODEX_PRICE_TABLE"]).write_text(
            json.dumps(prices), encoding="utf-8")
        result = self.run_cli("list", "--stats", "--source", "codex", "--all")
        self.assertEqual(result.returncode, 0)
        # (200k * 1.25 + 800k * 0.125 + 200k * 10) / 1e6
        self.assertIn("~2.3500", result.stdout)
        self.assertIn("Aborts", result.stdout)
        self.assertIn("P/Task", result.stdout)

    def test_list_stats_unpriced_models_mark_partial(self):
        self.env["CODEX_PRICE_TABLE"] = str(self.root / "empty-prices.json")
        Path(self.env["CODEX_PRICE_TABLE"]).write_text(
            json.dumps({"version": 1, "usd_per_mtok": {}}),
            encoding="utf-8")
        result = self.run_cli("list", "--stats", "--source", "codex", "--all")
        self.assertEqual(result.returncode, 0)
        self.assertIn("~0.0000*", result.stdout)

    def test_list_tree_rolls_subagent_children(self):
        prices = {"version": 1, "usd_per_mtok": {
            "gpt-5.2-codex": {"input": 1.25, "cached_input": 0.125,
                              "output": 10.0}}}
        self.env["CODEX_PRICE_TABLE"] = str(self.root / "codex-prices.json")
        Path(self.env["CODEX_PRICE_TABLE"]).write_text(
            json.dumps(prices), encoding="utf-8")
        child_uuid = "66666666-7777-8888-9999-000000000000"
        usage = {"input_tokens": 200_000, "cached_input_tokens": 0,
                 "cache_write_input_tokens": 0, "output_tokens": 0}
        write_jsonl(
            self.codex_dir / "sessions" / "2026" / "11" / "12" /
            f"rollout-2026-11-12T10-30-00-{child_uuid}.jsonl",
            [
                {"type": "session_meta", "timestamp": "2026-11-12T10:30:00.000Z",
                 "payload": {"id": "s-child", "cwd": "/work/project",
                             "parent_thread_id": self.codex_id,
                             "thread_source": "subagent",
                             "source": {"subagent": {"thread_spawn": {
                                 "parent_thread_id": self.codex_id}}},
                             "agent_nickname": "alpha"}},
                {"type": "turn_context", "timestamp": "2026-11-12T10:30:01.000Z",
                 "payload": {"model": "gpt-5.2-codex"}},
                {"type": "token_usage_record", "timestamp": "2026-11-12T10:30:02.000Z",
                 "payload": {"model": "gpt-5.2-codex", "usage": usage,
                             "thread_token_usage": usage}},
            ])
        result = self.run_cli("list", "--tree", "--stats", "--source", "codex", "--all")
        self.assertEqual(result.returncode, 0)
        self.assertIn("Fix flaky tests (+1)", result.stdout)
        self.assertIn("~2.6000", result.stdout)
        self.assertNotIn(child_uuid, result.stdout)
        self.assertIn("--tree: Codex rows marked", result.stdout)

        result = self.run_cli("list", "--stats", "--source", "codex", "--all")
        self.assertEqual(result.returncode, 0)
        self.assertIn(child_uuid, result.stdout)
        self.assertIn("~2.3500", result.stdout)
        self.assertNotIn("(+1)", result.stdout)

        result = self.run_cli("list", "--tree", "--all")
        self.assertEqual(result.returncode, 0)
        self.assertIn("Total: 3 session(s)", result.stdout)

    def test_summary_codex_estimated_cost_and_tasks(self):
        prices = {"version": 1, "usd_per_mtok": {
            "gpt-5.2-codex": {"input": 1.25, "cached_input": 0.125,
                              "output": 10.0}}}
        self.env["CODEX_PRICE_TABLE"] = str(self.root / "codex-prices.json")
        Path(self.env["CODEX_PRICE_TABLE"]).write_text(
            json.dumps(prices), encoding="utf-8")
        result = self.run_cli("summary", self.codex_id, "--source", "codex")
        self.assertEqual(result.returncode, 0)
        self.assertIn("Cost (est):", result.stdout)
        self.assertIn("2.3500", result.stdout)
        self.assertIn("Tasks:        1 completed, 1 aborted", result.stdout)

    def test_list_stats_absent_cost_prints_dash(self):
        result = self.run_cli("list", "--stats", "--source", "claude", "--all")
        self.assertEqual(result.returncode, 0)
        self.assertIn("claude", result.stdout)
        self.assertNotIn("0.2500", result.stdout)

    def test_list_source_filter(self):
        result = self.run_cli("list", "--source", "codex", "--all")
        self.assertEqual(result.returncode, 0)
        self.assertIn(self.codex_id, result.stdout)
        self.assertNotIn(self.claude_id, result.stdout)
        self.assertNotIn(self.opencode_id, result.stdout)
        self.assertIn("Total: 1 session(s)", result.stdout)

    def test_list_grep_matches_prompt_text(self):
        result = self.run_cli("list", "--grep", "flaky")
        self.assertEqual(result.returncode, 0)
        self.assertIn(self.codex_id, result.stdout)
        self.assertNotIn(self.claude_id, result.stdout)
        self.assertNotIn(self.opencode_id, result.stdout)
        self.assertIn("Total: 1 session(s)", result.stdout)

    def test_list_grep_no_matches(self):
        result = self.run_cli("list", "--grep", "no-such-text")
        self.assertEqual(result.returncode, 0)
        self.assertIn("No sessions matched 'no-such-text'.", result.stdout)

    def test_list_deep_requires_grep(self):
        result = self.run_cli("list", "--deep")
        self.assertEqual(result.returncode, 2)
        self.assertIn("--deep requires --grep", result.stderr)

    def test_list_grep_deep_matches_tool_traffic_only(self):
        # The needle appears only in agent tool traffic — e.g. a ticket ID
        # created by the agent mid-session, never typed by the user.
        deep_uuid = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
        write_jsonl(
            self.codex_dir / "sessions" / "2026" / "11" / "13" /
            f"rollout-2026-11-13T10-00-00-{deep_uuid}.jsonl",
            [
                {"type": "session_meta", "timestamp": "2026-11-13T10:00:00.000Z",
                 "payload": {"id": "s-codex-deep", "cwd": "/work/project",
                             "cli_version": "0.45.0", "source": "vscode"}},
                {"type": "event_msg", "timestamp": "2026-11-13T10:00:05.000Z",
                 "payload": {"type": "item_completed",
                             "item": {"type": "UserMessage",
                                      "content": [{"type": "input_text",
                                                   "text": "Create a task under the epic"}]}}},
                {"type": "response_item", "timestamp": "2026-11-13T10:00:10.000Z",
                 "payload": {"type": "custom_tool_call", "name": "jira",
                             "call_id": "c1", "status": "completed",
                             "input": "jira comment PCCV-17781 ship it"}},
                {"type": "response_item", "timestamp": "2026-11-13T10:00:11.000Z",
                 "payload": {"type": "custom_tool_call_output", "call_id": "c1",
                             "output": "Commented on PCCV-17781"}},
            ])
        result = self.run_cli("list", "--grep", "PCCV-17781")
        self.assertEqual(result.returncode, 0)
        self.assertIn("No sessions matched 'pccv-17781'.", result.stdout)

        result = self.run_cli("list", "--grep", "PCCV-17781", "--deep")
        self.assertEqual(result.returncode, 0)
        self.assertIn(deep_uuid, result.stdout)
        self.assertIn("Total: 1 session(s)", result.stdout)

    def test_list_grep_deep_matches_assistant_text(self):
        result = self.run_cli("list", "--grep", "Running the suite")
        self.assertEqual(result.returncode, 0)
        self.assertIn("No sessions matched 'running the suite'.", result.stdout)

        result = self.run_cli("list", "--grep", "Running the suite", "--deep")
        self.assertEqual(result.returncode, 0)
        self.assertIn(self.opencode_id, result.stdout)
        self.assertIn("Total: 1 session(s)", result.stdout)

    def test_list_grep_deep_matches_claude_assistant_text(self):
        result = self.run_cli("list", "--grep", "I will fix it")
        self.assertEqual(result.returncode, 0)
        self.assertIn("No sessions matched 'i will fix it'.", result.stdout)

        result = self.run_cli("list", "--grep", "I will fix it", "--deep")
        self.assertEqual(result.returncode, 0)
        self.assertIn(self.claude_id, result.stdout)
        self.assertIn("Total: 1 session(s)", result.stdout)

    def test_list_grep_matches_older_segment(self):
        # Two rollout segments of one thread (same session id): the needle
        # lives only in the older segment. Group-level matching surfaces
        # the thread; the representative row is still the newest segment.
        seg_uuid = "cccccccc-dddd-eeee-ffff-000000000000"
        seg_dir = self.codex_dir / "sessions" / "2026" / "11" / "14"
        write_jsonl(seg_dir / f"rollout-2026-11-14T09-00-00-{seg_uuid}.jsonl", [
            {"type": "session_meta", "timestamp": "2026-11-14T09:00:00.000Z",
             "payload": {"id": "s-seg", "cwd": "/work/project",
                         "cli_version": "0.45.0", "source": "vscode"}},
            {"type": "event_msg", "timestamp": "2026-11-14T09:00:05.000Z",
             "payload": {"type": "item_completed",
                         "item": {"type": "UserMessage",
                                  "content": [{"type": "input_text",
                                               "text": "Fix legacy-token leak"}]}}},
        ])
        write_jsonl(seg_dir / f"rollout-2026-11-14T10-00-00-{seg_uuid}.jsonl", [
            {"type": "session_meta", "timestamp": "2026-11-14T10:00:00.000Z",
             "payload": {"id": "s-seg", "cwd": "/work/project",
                         "cli_version": "0.45.0", "source": "vscode"}},
            {"type": "event_msg", "timestamp": "2026-11-14T10:00:05.000Z",
             "payload": {"type": "item_completed",
                         "item": {"type": "UserMessage",
                                  "content": [{"type": "input_text",
                                               "text": "Continue the work"}]}}},
            {"type": "event_msg", "timestamp": "2026-11-14T10:00:06.000Z",
             "payload": {"type": "item_completed",
                         "item": {"type": "UserMessage",
                                  "content": [{"type": "input_text",
                                               "text": "Also check the logs"}]}}},
        ])
        result = self.run_cli("list", "--grep", "legacy-token")
        self.assertEqual(result.returncode, 0)
        self.assertIn(seg_uuid, result.stdout)
        self.assertIn("Total: 1 session(s)", result.stdout)

    def test_summary_unknown_session_exits_1(self):
        result = self.run_cli("summary", "missing-session")
        self.assertEqual(result.returncode, 1)
        self.assertIn("Error: session 'missing-session' not found.",
                      result.stdout)

    def test_summary_claude_session(self):
        result = self.run_cli("summary", self.claude_id)
        self.assertEqual(result.returncode, 0)
        self.assertIn(f"=== SESSION SUMMARY: {self.claude_id} ===",
                      result.stdout)
        self.assertIn("Source:       claude", result.stdout)
        self.assertIn("Fix the login bug", result.stdout)
        self.assertIn("--- Compaction Boundaries ---", result.stdout)
        self.assertIn("Login bug fixed, tests running", result.stdout)

    def test_summary_opencode_autodetected(self):
        result = self.run_cli("summary", self.opencode_id)
        self.assertEqual(result.returncode, 0)
        self.assertIn("Source:       opencode", result.stdout)
        self.assertIn("Fix the failing test", result.stdout)

    def test_summary_codex_explicit_source(self):
        result = self.run_cli("summary", self.codex_id, "--source", "codex")
        self.assertEqual(result.returncode, 0)
        self.assertIn("Source:       codex", result.stdout)
        self.assertIn("Fix the flaky test", result.stdout)

    def test_autodetect_prefers_opencode(self):
        encoded = _encode_cwd(CLAUDE_CLI_CWD)
        write_jsonl(
            self.claude_dir / "projects" / encoded / f"{self.opencode_id}.jsonl",
            [{"type": "user", "timestamp": "2026-11-01T10:00:00.000Z",
              "sessionId": self.opencode_id, "cwd": CLAUDE_CLI_CWD,
              "message": {"role": "user", "content": "Fix the login bug"}}])
        result = self.run_cli("summary", self.opencode_id)
        self.assertEqual(result.returncode, 0)
        self.assertIn("Source:       opencode", result.stdout)

    def test_timeline_tail_shows_last_event_only(self):
        result = self.run_cli("timeline", self.claude_id, "--tail", "1")
        self.assertEqual(result.returncode, 0)
        self.assertIn("AI_TITLE: Fix login bug", result.stdout)
        self.assertNotIn("USER:", result.stdout)
        self.assertNotIn("ASSISTANT:", result.stdout)

    def test_timeline_since_filter(self):
        result = self.run_cli("timeline", self.claude_id,
                              "--since", "2026-11-01T10:02:00")
        self.assertEqual(result.returncode, 0)
        self.assertIn("COMPACT_BOUNDARY", result.stdout)
        self.assertIn("AWAY_SUMMARY", result.stdout)
        self.assertIn("AI_TITLE: Fix login bug", result.stdout)
        self.assertNotIn("USER:", result.stdout)
        self.assertNotIn("ASSISTANT:", result.stdout)

    def test_timeline_until_filter(self):
        result = self.run_cli("timeline", self.claude_id,
                              "--until", "2026-11-01T10:00:30")
        self.assertEqual(result.returncode, 0)
        self.assertIn("USER:", result.stdout)
        self.assertIn("Fix the login bug", result.stdout)
        self.assertNotIn("ASSISTANT:", result.stdout)
        self.assertNotIn("COMPACT_BOUNDARY", result.stdout)

    def test_compact_claude_token_counts(self):
        result = self.run_cli("compact", self.claude_id)
        self.assertEqual(result.returncode, 0)
        self.assertIn("Trigger:    manual", result.stdout)
        self.assertIn("Pre tokens: 1,000", result.stdout)
        self.assertIn("Post tokens:500", result.stdout)
        self.assertIn("Dropped:    500", result.stdout)
        self.assertIn("Login bug fixed, tests running", result.stdout)

    def test_compact_opencode_summary(self):
        result = self.run_cli("compact", self.opencode_id)
        self.assertEqual(result.returncode, 0)
        self.assertIn("Trigger:    auto", result.stdout)
        self.assertIn("--- Away Summaries ---", result.stdout)
        self.assertIn("Failing test recap", result.stdout)

    def test_context_opencode_recap(self):
        result = self.run_cli("context", self.opencode_id)
        self.assertEqual(result.returncode, 0)
        self.assertIn("=== CONTINUATION CONTEXT ===", result.stdout)
        self.assertIn("--- Auto-generated Recap (from away_summary) ---",
                      result.stdout)
        self.assertIn("Failing test recap", result.stdout)
        self.assertIn("Fix the failing test", result.stdout)

    def test_list_missing_sources_warns_and_exits_zero(self):
        self.env.update({
            "CLAUDE_DIR": str(self.root / "none-claude"),
            "CODEX_DIR": str(self.root / "none-codex"),
            "OPENCODE_DB": str(self.root / "none-opencode.db"),
        })
        result = self.run_cli("list", "--all")
        self.assertEqual(result.returncode, 0)
        self.assertIn("No sessions found (some sources were unavailable).",
                      result.stdout)
        self.assertIn("opencode source unavailable", result.stderr)


class CliDshTestCase(TempDirTestCase):
    """CLI coverage for the DeepSeek harness source (isolated env)."""

    def setUp(self):
        super().setUp()
        self.dsh_home = self.root / "dsh"
        self.dsh_id = build_dsh_fixture(self.dsh_home)
        self.env = dict(os.environ)
        self.env.update({
            "CLAUDE_DIR": str(self.root / "empty-claude"),
            "CODEX_DIR": str(self.root / "empty-codex"),
            "OPENCODE_DB": str(self.root / "empty-opencode.db"),
            "DSH_HOME": str(self.dsh_home),
        })

    def run_cli(self, *args):
        return subprocess.run(
            [sys.executable, str(SKILL_ROOT / "session_extract.py"), *args],
            capture_output=True, text=True, env=self.env,
            cwd=str(SKILL_ROOT),
        )

    def test_list_source_filter(self):
        result = self.run_cli("list", "--source", "dsh", "--all")
        self.assertEqual(result.returncode, 0)
        self.assertIn(self.dsh_id, result.stdout)
        self.assertIn("Fix flaky test", result.stdout)
        self.assertIn("Total: 1 session(s)", result.stdout)

    def test_list_autodetect_includes_dsh(self):
        result = self.run_cli("list", "--all")
        self.assertEqual(result.returncode, 0)
        self.assertIn(self.dsh_id, result.stdout)

    def test_list_stats_columns(self):
        result = self.run_cli("list", "--stats", "--source", "dsh", "--all")
        self.assertEqual(result.returncode, 0)
        self.assertIn("9,096", result.stdout)
        self.assertIn("765", result.stdout)
        self.assertIn("4s", result.stdout)

    def test_list_grep_matches_edited_prompt(self):
        result = self.run_cli("list", "--grep", "backoff")
        self.assertEqual(result.returncode, 0)
        self.assertIn(self.dsh_id, result.stdout)
        self.assertIn("Total: 1 session(s)", result.stdout)

    def test_list_grep_deep_matches_tool_result_and_reasoning(self):
        result = self.run_cli("list", "--grep", "3 passed")
        self.assertEqual(result.returncode, 0)
        self.assertIn("No sessions matched '3 passed'.", result.stdout)

        result = self.run_cli("list", "--grep", "3 passed", "--deep")
        self.assertEqual(result.returncode, 0)
        self.assertIn(self.dsh_id, result.stdout)
        self.assertIn("Total: 1 session(s)", result.stdout)

        result = self.run_cli("list", "--grep", "checking logs", "--deep")
        self.assertEqual(result.returncode, 0)
        self.assertIn(self.dsh_id, result.stdout)

    def test_list_no_sessions_message(self):
        self.env["DSH_HOME"] = str(self.root / "missing-dsh")
        result = self.run_cli("list", "--source", "dsh", "--all")
        self.assertEqual(result.returncode, 0)
        self.assertIn("No DeepSeek harness sessions found.", result.stdout)

    def test_summary_autodetected(self):
        result = self.run_cli("summary", self.dsh_id)
        self.assertEqual(result.returncode, 0)
        self.assertIn("Source:       dsh", result.stdout)
        self.assertIn("Fix flaky test", result.stdout)
        self.assertIn("deepseek-flash", result.stdout)
        self.assertIn("9,096 in / 765 out", result.stdout)
        self.assertIn("--- Compaction Boundaries ---", result.stdout)
        self.assertIn("Recap of earlier work", result.stdout)
        self.assertIn("--- Todos ---", result.stdout)

    def test_timeline(self):
        result = self.run_cli("timeline", self.dsh_id, "--source", "dsh")
        self.assertEqual(result.returncode, 0)
        self.assertIn("USER:", result.stdout)
        self.assertIn("Fix the flaky test", result.stdout)
        self.assertIn("TOOL_CALL(bash)", result.stdout)
        self.assertIn("COMPACT_BOUNDARY", result.stdout)
        self.assertIn("AWAY_SUMMARY", result.stdout)

    def test_compact(self):
        result = self.run_cli("compact", self.dsh_id, "--source", "dsh")
        self.assertEqual(result.returncode, 0)
        self.assertIn("Trigger:    auto", result.stdout)
        self.assertIn("Pre tokens: 1,000", result.stdout)
        self.assertIn("Dropped:    500", result.stdout)
        self.assertIn("Recap of earlier work", result.stdout)

    def test_context_recap_and_label(self):
        result = self.run_cli("context", self.dsh_id, "--source", "dsh")
        self.assertEqual(result.returncode, 0)
        self.assertIn("=== CONTINUATION CONTEXT ===", result.stdout)
        self.assertIn("--- Auto-generated Recap (from away_summary) ---",
                      result.stdout)
        self.assertIn("Recap of earlier work", result.stdout)
        self.assertIn("previous DeepSeek harness session", result.stdout)


class FmtCostTests(unittest.TestCase):
    def test_markers(self):
        from session_extract import _fmt_cost
        self.assertEqual(_fmt_cost(0.0), "-")
        self.assertEqual(_fmt_cost(0.25), "0.2500")
        self.assertEqual(_fmt_cost(2.35, estimated=True), "~2.3500")
        self.assertEqual(_fmt_cost(0.0, estimated=True, partial=True),
                         "~0.0000*")
        self.assertEqual(_fmt_cost(0.25, estimated=True, partial=True),
                         "~0.2500*")


if __name__ == "__main__":
    unittest.main()