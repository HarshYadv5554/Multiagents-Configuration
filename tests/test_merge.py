"""Tests for safe Codex config merging (no third-party dependencies)."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from install.merge import merge_codex_config_text  # noqa: E402

try:
    import tomllib
except ImportError:  # Python 3.10
    tomllib = None  # type: ignore[assignment]


class CodexConfigMergeTests(unittest.TestCase):
    def assert_toml(self, text: str | None) -> dict:
        self.assertIsNotNone(text)
        if tomllib is None:
            return {}
        return tomllib.loads(text or "")

    def test_appends_agents_table_preserving_existing(self) -> None:
        existing = (
            'model = "custom"\n'
            'approval_policy = "on-request"\n\n'
            "[mcp_servers.docs]\n"
            'url = "https://example.test/mcp"\n'
        )
        result = merge_codex_config_text(existing, 3)
        self.assertIsNotNone(result)
        data = self.assert_toml(result)
        if data:
            self.assertEqual(data["model"], "custom")
            self.assertEqual(data["agents"]["max_concurrent_threads_per_session"], 3)
            self.assertEqual(data["mcp_servers"]["docs"]["url"], "https://example.test/mcp")
        self.assertIn('model = "custom"', result or "")
        self.assertIn("[agents]\nmax_concurrent_threads_per_session = 3", result or "")

    def test_lowers_existing_cap_preserving_comments_and_other_keys(self) -> None:
        existing = (
            "[agents]\n"
            "enabled = true\n"
            "max_concurrent_threads_per_session = 8  # current limit\n\n"
            "[agents.reviewer]\n"
            'description = "review"\n'
        )
        result = merge_codex_config_text(existing, 3)
        self.assertIsNotNone(result)
        self.assertIn("enabled = true", result or "")
        self.assertIn("max_concurrent_threads_per_session = 3  # current limit", result or "")
        self.assertIn('[agents.reviewer]\ndescription = "review"', result or "")
        data = self.assert_toml(result)
        if data:
            self.assertEqual(data["agents"]["max_concurrent_threads_per_session"], 3)
            self.assertEqual(data["agents"]["reviewer"]["description"], "review")

    def test_keeps_stricter_existing_cap(self) -> None:
        existing = "[agents]\nmax_concurrent_threads_per_session = 2\n"
        result = merge_codex_config_text(existing, 3)
        self.assertEqual(result, existing)

    def test_inserts_cap_when_agents_table_has_no_key(self) -> None:
        existing = (
            "[agents] # keep this comment\n"
            "enabled = true\n\n"
            "[features]\n"
            "shell_tool = true\n"
        )
        result = merge_codex_config_text(existing, 3)
        self.assertIsNotNone(result)
        self.assertIn(
            "[agents] # keep this comment\nmax_concurrent_threads_per_session = 3\nenabled = true",
            result or "",
        )
        data = self.assert_toml(result)
        if data:
            self.assertEqual(data["agents"]["max_concurrent_threads_per_session"], 3)
            self.assertTrue(data["agents"]["enabled"])
            self.assertTrue(data["features"]["shell_tool"])

    def test_root_dotted_cap_is_lowered(self) -> None:
        existing = (
            'model = "x"\n'
            "agents.max_concurrent_threads_per_session = 8\n"
        )
        result = merge_codex_config_text(existing, 3)
        self.assertIsNotNone(result)
        self.assertNotIn("[agents]", result or "")
        self.assertIn("agents.max_concurrent_threads_per_session = 3", result or "")
        data = self.assert_toml(result)
        if data:
            self.assertEqual(data["agents"]["max_concurrent_threads_per_session"], 3)

    def test_adds_dotted_cap_when_other_dotted_agents_keys_exist(self) -> None:
        existing = (
            'agents.default_subagent_model = "fast"\n\n'
            "[mcp_servers.x]\n"
            'url = "u"\n'
        )
        result = merge_codex_config_text(existing, 3)
        self.assertIsNotNone(result)
        self.assertNotIn("[agents]", result or "")
        self.assertIn(
            'agents.default_subagent_model = "fast"\n'
            "agents.max_concurrent_threads_per_session = 3\n",
            result or "",
        )
        data = self.assert_toml(result)
        if data:
            self.assertEqual(data["agents"]["max_concurrent_threads_per_session"], 3)
            self.assertEqual(data["agents"]["default_subagent_model"], "fast")
            self.assertEqual(data["mcp_servers"]["x"]["url"], "u")

    def test_fake_agents_table_inside_multiline_string_is_ignored(self) -> None:
        existing = (
            'instructions = """\n'
            "[agents]\n"
            "max_concurrent_threads_per_session = 99\n"
            '"""\n'
            'model = "x"\n'
        )
        result = merge_codex_config_text(existing, 3)
        self.assertIsNotNone(result)
        self.assertIn("max_concurrent_threads_per_session = 99", result or "")
        self.assertIn("[agents]\nmax_concurrent_threads_per_session = 3", result or "")
        data = self.assert_toml(result)
        if data:
            self.assertEqual(data["agents"]["max_concurrent_threads_per_session"], 3)
            self.assertIn("[agents]", data["instructions"])

    def test_refuses_inline_agents_table(self) -> None:
        existing = "agents = { enabled = true }\n"
        self.assertIsNone(merge_codex_config_text(existing, 3))

    def test_refuses_non_integer_cap(self) -> None:
        existing = '[agents]\nmax_concurrent_threads_per_session = "three"\n'
        self.assertIsNone(merge_codex_config_text(existing, 3))

    @unittest.skipIf(tomllib is None, "tomllib requires Python 3.11+")
    def test_refuses_invalid_toml(self) -> None:
        existing = "[agents]\nmax_concurrent_threads_per_session = 8\nbroken line\n"
        self.assertIsNone(merge_codex_config_text(existing, 3))


if __name__ == "__main__":
    unittest.main()
