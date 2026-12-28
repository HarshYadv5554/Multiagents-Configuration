"""Installer tests against empty and existing repo fixtures."""

from __future__ import annotations

import importlib.util
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from install.merge import write_file_safe  # noqa: E402


def load_install():
    path = ROOT / "install" / "install.py"
    spec = importlib.util.spec_from_file_location("maw_install", path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def run_cli(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(ROOT / "install" / "install.py"), *args],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )


class InstallerTests(unittest.TestCase):
    def test_empty_repo(self) -> None:
        mod = load_install()
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "empty"
            mod.run(
                target,
                ["cursor", "generic"],
                non_interactive=True,
                force=True,
            )
            self.assertTrue((target / "AGENTS.md").exists())
            self.assertTrue((target / "core" / "loop.md").exists())
            self.assertTrue((target / "runner" / "run.py").exists())
            self.assertTrue((target / ".cursor" / "agents" / "orchestrator.md").exists())
            self.assertTrue((target / ".maw" / "GENERIC_FALLBACK.md").exists())

    def test_existing_repo_merges_agents(self) -> None:
        mod = load_install()
        fixture = ROOT / "tests" / "fixtures" / "existing-repo"
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "existing"
            # copy fixture
            import shutil

            shutil.copytree(fixture, target)
            before = (target / "AGENTS.md").read_text(encoding="utf-8")
            self.assertIn("Existing project notes", before)
            self.assertNotIn("Multi-agent engineering workflow", before)

            mod.run(
                target,
                ["openai-codex"],
                non_interactive=True,
                force=True,
            )
            after = (target / "AGENTS.md").read_text(encoding="utf-8")
            self.assertIn("Existing project notes", after)
            self.assertIn("Multi-agent engineering workflow", after)
            self.assertTrue((target / ".codex" / "agents" / "worker.toml").exists())
            # existing file preserved
            self.assertTrue((target / "README.md").exists())
            self.assertIn("fixture", (target / "README.md").read_text(encoding="utf-8"))

    def test_does_not_overwrite_without_force(self) -> None:
        mod = load_install()
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "once"
            mod.run(target, ["cursor"], non_interactive=True, force=True)
            agent = target / ".cursor" / "agents" / "worker.md"
            agent.write_text("CUSTOM\n", encoding="utf-8")
            mod.run(target, ["cursor"], non_interactive=True, force=False)
            self.assertEqual(agent.read_text(encoding="utf-8"), "CUSTOM\n")

    def test_interactive_prompt_can_decline_overwrite(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "file.txt"
            path.write_text("OLD\n", encoding="utf-8")
            with mock.patch("builtins.input", return_value="n") as ask:
                result = write_file_safe(path, "NEW\n", non_interactive=False)
            self.assertEqual(result, "skipped")
            self.assertEqual(path.read_text(encoding="utf-8"), "OLD\n")
            ask.assert_called_once()
            self.assertFalse((Path(tmp) / "file.txt.bak").exists())

    def test_codex_existing_config_is_merged_with_backup(self) -> None:
        mod = load_install()
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "repo"
            cfg = target / ".codex" / "config.toml"
            cfg.parent.mkdir(parents=True)
            original = (
                'model = "my-model"\n\n'
                "[agents]\n"
                "enabled = true\n"
                "max_concurrent_threads_per_session = 8\n\n"
                "[mcp_servers.docs]\n"
                'url = "https://example.test/mcp"\n'
            )
            cfg.write_text(original, encoding="utf-8")

            mod.run(target, ["openai-codex"], non_interactive=True, force=False)

            merged = cfg.read_text(encoding="utf-8")
            self.assertIn('model = "my-model"', merged)
            self.assertIn("enabled = true", merged)
            self.assertIn("max_concurrent_threads_per_session = 3", merged)
            self.assertIn("[mcp_servers.docs]", merged)
            self.assertIn('url = "https://example.test/mcp"', merged)
            backup = target / ".codex" / "config.toml.bak"
            self.assertTrue(backup.exists())
            self.assertEqual(backup.read_text(encoding="utf-8"), original)
            self.assertTrue((target / ".codex" / "agents" / "worker.toml").exists())

    def test_codex_stricter_cap_stays_unchanged(self) -> None:
        mod = load_install()
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "repo"
            cfg = target / ".codex" / "config.toml"
            cfg.parent.mkdir(parents=True)
            original = "[agents]\nmax_concurrent_threads_per_session = 2\n"
            cfg.write_text(original, encoding="utf-8")

            mod.run(target, ["openai-codex"], non_interactive=True, force=False)

            self.assertEqual(cfg.read_text(encoding="utf-8"), original)
            self.assertFalse((target / ".codex" / "config.toml.bak").exists())

    def test_codex_unsupported_config_is_left_unchanged(self) -> None:
        mod = load_install()
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "repo"
            cfg = target / ".codex" / "config.toml"
            cfg.parent.mkdir(parents=True)
            original = "agents = { enabled = true }\n"
            cfg.write_text(original, encoding="utf-8")

            mod.run(target, ["openai-codex"], non_interactive=True, force=True)

            self.assertEqual(cfg.read_text(encoding="utf-8"), original)
            self.assertFalse((target / ".codex" / "config.toml.bak").exists())

    def test_generic_does_not_overwrite_existing_core_without_force(self) -> None:
        mod = load_install()
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "repo"
            worker_role = target / "core" / "roles" / "worker.md"
            worker_role.parent.mkdir(parents=True)
            worker_role.write_text("CUSTOM WORKER ROLE\n", encoding="utf-8")
            guide = target / ".maw" / "GENERIC_FALLBACK.md"
            guide.parent.mkdir(parents=True)
            guide.write_text("CUSTOM GUIDE\n", encoding="utf-8")

            mod.run(target, ["generic"], non_interactive=True, force=False)

            self.assertEqual(worker_role.read_text(encoding="utf-8"), "CUSTOM WORKER ROLE\n")
            self.assertEqual(guide.read_text(encoding="utf-8"), "CUSTOM GUIDE\n")

            mod.run(target, ["generic"], non_interactive=True, force=True)

            self.assertIn("# Role: worker", worker_role.read_text(encoding="utf-8"))
            self.assertIn("Generic fallback", guide.read_text(encoding="utf-8"))
            self.assertEqual(
                (target / "core" / "roles" / "worker.md.bak").read_text(encoding="utf-8"),
                "CUSTOM WORKER ROLE\n",
            )

    def test_runner_is_copied_and_protected_from_overwrite(self) -> None:
        mod = load_install()
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "repo"
            mod.run(target, ["generic"], non_interactive=True, force=False)
            runner = target / "runner" / "run.py"
            self.assertTrue(runner.exists())
            self.assertEqual(
                runner.read_text(encoding="utf-8"),
                (ROOT / "runner" / "run.py").read_text(encoding="utf-8"),
            )
            runner.write_text("# CUSTOM RUNNER\n", encoding="utf-8")

            mod.run(target, ["generic"], non_interactive=True, force=False)
            self.assertEqual(runner.read_text(encoding="utf-8"), "# CUSTOM RUNNER\n")
            self.assertFalse((target / "runner" / "run.py.bak").exists())

            mod.run(target, ["generic"], non_interactive=True, force=True)
            self.assertIn("Host-independent multi-agent workflow runner", runner.read_text(encoding="utf-8"))
            self.assertEqual(
                (target / "runner" / "run.py.bak").read_text(encoding="utf-8"),
                "# CUSTOM RUNNER\n",
            )

    def test_claude_rule_points_to_agents_and_keeps_claude_md(self) -> None:
        mod = load_install()
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "repo"
            target.mkdir()
            existing = "# Existing Claude instructions\n\nUse tabs.\n"
            (target / "CLAUDE.md").write_text(existing, encoding="utf-8")

            mod.run(target, ["claude-code"], non_interactive=True, force=False)

            self.assertEqual((target / "CLAUDE.md").read_text(encoding="utf-8"), existing)
            rule = target / ".claude" / "rules" / "multi-agent-workflow.md"
            self.assertTrue(rule.exists())
            self.assertIn("AGENTS.md", rule.read_text(encoding="utf-8"))
            self.assertFalse((target / ".claude" / "multi-agent-workflow.md").exists())
            self.assertTrue((target / ".claude" / "agents" / "orchestrator.md").exists())

    def test_cli_installs_all_platforms_into_empty_repo(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "empty"
            proc = run_cli(
                "--target",
                str(target),
                "--platform",
                "cursor",
                "--platform",
                "claude-code",
                "--platform",
                "openai-codex",
                "--platform",
                "google-antigravity",
                "--platform",
                "opencode",
                "--platform",
                "generic",
                "--yes",
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            for rel in [
                "AGENTS.md",
                "config/models.yaml",
                "core/loop.md",
                "runner/run.py",
                ".cursor/agents/worker.md",
                ".cursor/rules/multi-agent-workflow.mdc",
                ".claude/agents/worker.md",
                ".claude/rules/multi-agent-workflow.md",
                ".codex/agents/worker.toml",
                ".codex/config.toml",
                ".agents/agents/worker.md",
                ".opencode/agents/worker.md",
                ".opencode/agents/orchestrator.md",
                ".maw/GENERIC_FALLBACK.md",
                ".gitignore",
            ]:
                self.assertTrue((target / rel).exists(), rel)
            self.assertFalse((target / ".claude" / "multi-agent-workflow.md").exists())

    def test_cli_merges_into_existing_repo_without_clobbering(self) -> None:
        fixture = ROOT / "tests" / "fixtures" / "existing-repo"
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "existing"
            shutil.copytree(fixture, target)
            (target / "CLAUDE.md").write_text("# Keep me\n", encoding="utf-8")
            custom_role = target / "core" / "roles" / "worker.md"
            custom_role.parent.mkdir(parents=True)
            custom_role.write_text("CUSTOM WORKER ROLE\n", encoding="utf-8")
            codex_cfg = target / ".codex" / "config.toml"
            codex_cfg.parent.mkdir(parents=True)
            codex_cfg.write_text(
                'model = "keep-me"\n[agents]\nmax_concurrent_threads_per_session = 8\n',
                encoding="utf-8",
            )

            proc = run_cli(
                "--target",
                str(target),
                "--platform",
                "cursor",
                "--platform",
                "claude-code",
                "--platform",
                "openai-codex",
                "--platform",
                "opencode",
                "--platform",
                "generic",
                "--yes",
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

            agents = (target / "AGENTS.md").read_text(encoding="utf-8")
            self.assertIn("Existing project notes", agents)
            self.assertIn("Multi-agent engineering workflow", agents)
            self.assertIn("fixture", (target / "README.md").read_text(encoding="utf-8"))
            self.assertEqual((target / "CLAUDE.md").read_text(encoding="utf-8"), "# Keep me\n")
            self.assertEqual(
                custom_role.read_text(encoding="utf-8"), "CUSTOM WORKER ROLE\n"
            )
            merged_cfg = codex_cfg.read_text(encoding="utf-8")
            self.assertIn('model = "keep-me"', merged_cfg)
            self.assertIn("max_concurrent_threads_per_session = 3", merged_cfg)
            self.assertTrue((target / ".claude" / "rules" / "multi-agent-workflow.md").exists())
            self.assertTrue((target / ".codex" / "agents" / "worker.toml").exists())
            self.assertTrue((target / ".opencode" / "agents" / "worker.md").exists())
            self.assertTrue((target / ".maw" / "GENERIC_FALLBACK.md").exists())


if __name__ == "__main__":
    unittest.main()
