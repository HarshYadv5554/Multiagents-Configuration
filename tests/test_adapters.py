"""Validate adapters generate expected native files from core."""

from __future__ import annotations

import importlib.util
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def load_generate(platform_dir: str):
    path = ROOT / "adapters" / platform_dir / "generate.py"
    spec = importlib.util.spec_from_file_location(f"gen_{platform_dir}", path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.generate


class AdapterTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.target = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_cursor(self) -> None:
        paths = load_generate("cursor")(self.target)
        self.assertTrue((self.target / ".cursor" / "agents" / "orchestrator.md").exists())
        self.assertTrue((self.target / ".cursor" / "rules" / "multi-agent-workflow.mdc").exists())
        text = (self.target / ".cursor" / "agents" / "verifier.md").read_text(encoding="utf-8")
        self.assertIn("readonly: true", text)
        self.assertIn("AGENTS.md", text)
        self.assertGreaterEqual(len(paths), 7)

    def test_claude_code(self) -> None:
        load_generate("claude-code")(self.target)
        text = (self.target / ".claude" / "agents" / "worker.md").read_text(encoding="utf-8")
        self.assertIn("name: worker", text)
        self.assertIn("AGENTS.md", text)
        rule = self.target / ".claude" / "rules" / "multi-agent-workflow.md"
        self.assertTrue(rule.exists())
        rule_text = rule.read_text(encoding="utf-8")
        self.assertIn("AGENTS.md", rule_text)
        self.assertIn("CLAUDE.md", rule_text)
        self.assertIn("orchestrator", rule_text)
        # The old non-loaded pointer must not come back.
        self.assertFalse((self.target / ".claude" / "multi-agent-workflow.md").exists())

    def test_openai_codex(self) -> None:
        load_generate("openai-codex")(self.target)
        text = (self.target / ".codex" / "agents" / "judge.toml").read_text(encoding="utf-8")
        self.assertIn('name = "judge"', text)
        self.assertIn("developer_instructions", text)
        cfg = (self.target / ".codex" / "config.toml").read_text(encoding="utf-8")
        self.assertIn("max_concurrent_threads_per_session = 3", cfg)
        try:
            import tomllib
        except ImportError:
            return
        for path in (self.target / ".codex").rglob("*.toml"):
            tomllib.loads(path.read_text(encoding="utf-8"))

    def test_openai_codex_clamps_worker_cap(self) -> None:
        cfg = self.target / "custom-models.yaml"
        cfg.write_text(
            "roles:\n  worker:\n    model: inherit\n"
            "codex:\n  max_concurrent_threads_per_session: 9\n",
            encoding="utf-8",
        )
        load_generate("openai-codex")(self.target, cfg)
        text = (self.target / ".codex" / "config.toml").read_text(encoding="utf-8")
        self.assertIn("max_concurrent_threads_per_session = 3", text)

        cfg.write_text(
            "roles:\n  worker:\n    model: inherit\n"
            "codex:\n  max_concurrent_threads_per_session: 2\n",
            encoding="utf-8",
        )
        load_generate("openai-codex")(self.target, cfg)
        text = (self.target / ".codex" / "config.toml").read_text(encoding="utf-8")
        self.assertIn("max_concurrent_threads_per_session = 2", text)

    def test_opencode(self) -> None:
        paths = load_generate("opencode")(self.target)
        agents_dir = self.target / ".opencode" / "agents"
        roles = (
            "orchestrator",
            "eval-writer",
            "worker",
            "verifier",
            "judge",
            "learner",
        )
        self.assertEqual(sorted(p.name for p in paths), sorted(f"{r}.md" for r in roles))
        for role in roles:
            text = (agents_dir / f"{role}.md").read_text(encoding="utf-8")
            self.assertTrue(text.startswith("---\n"), role)
            self.assertIn("mode: all", text)
            self.assertIn("permissions:", text)
            self.assertIn("AGENTS.md", text)
            # The default `inherit` must omit `model:` so OpenCode uses its
            # configured default model instead of a literal "inherit".
            self.assertNotIn("\nmodel:", text)

        worker = (agents_dir / "worker.md").read_text(encoding="utf-8")
        # Workers may not touch evals and may not launch subagents.
        self.assertIn('- action: "edit"\n    resource: "*evals/*"\n    effect: "deny"', worker)
        self.assertIn('- action: "subagent"\n    resource: "*"\n    effect: "deny"', worker)

        verifier = (agents_dir / "verifier.md").read_text(encoding="utf-8")
        for name in ("verifier", "judge"):
            text = (agents_dir / f"{name}.md").read_text(encoding="utf-8")
            # Read-only everywhere except the handoff directory.
            self.assertIn('- action: "edit"\n    resource: "*"\n    effect: "deny"', text)
            self.assertIn(
                '- action: "edit"\n    resource: "*.maw/handoffs/*"\n    effect: "allow"',
                text,
            )
            self.assertIn('- action: "subagent"\n    resource: "*"\n    effect: "deny"', text)
        self.assertIn("Verdict: PASS | FAIL", verifier)

        eval_writer = (agents_dir / "eval-writer.md").read_text(encoding="utf-8")
        self.assertIn('- action: "edit"\n    resource: "*"\n    effect: "deny"', eval_writer)
        self.assertIn('- action: "edit"\n    resource: "*evals/*"\n    effect: "allow"', eval_writer)

        learner = (agents_dir / "learner.md").read_text(encoding="utf-8")
        self.assertIn('- action: "edit"\n    resource: "*"\n    effect: "deny"', learner)
        self.assertIn('- action: "edit"\n    resource: "*AGENTS.md"\n    effect: "allow"', learner)
        self.assertIn('- action: "shell"\n    resource: "*"\n    effect: "deny"', learner)

        orchestrator = (agents_dir / "orchestrator.md").read_text(encoding="utf-8")
        self.assertIn('- action: "edit"\n    resource: "*"\n    effect: "deny"', orchestrator)
        self.assertIn('- action: "subagent"\n    resource: "*"\n    effect: "deny"', orchestrator)
        for child in ("eval-writer", "worker", "verifier", "judge", "learner"):
            self.assertIn(
                f'- action: "subagent"\n    resource: "{child}"\n    effect: "allow"',
                orchestrator,
            )
        self.assertNotIn('resource: "orchestrator"\n    effect: "allow"', orchestrator)

    def test_generated_agents_do_not_embed_full_protocol(self) -> None:
        targets = (
            ("cursor", ".cursor/agents/*.md"),
            ("claude-code", ".claude/agents/*.md"),
            ("openai-codex", ".codex/agents/*.toml"),
            ("google-antigravity", ".agents/agents/*.md"),
            ("opencode", ".opencode/agents/*.md"),
        )
        for platform_dir, pattern in targets:
            with self.subTest(platform=platform_dir):
                target = self.target / platform_dir
                load_generate(platform_dir)(target)
                files = sorted(target.glob(pattern))
                self.assertEqual(len(files), 6)
                for path in files:
                    text = path.read_text(encoding="utf-8")
                    self.assertIn("Shared protocol", text)
                    self.assertNotIn("Shared loop (excerpt)", text)
                    self.assertNotIn("File-Based Handoff Protocol", text)
                    self.assertLess(len(text), 4000, f"{path} is too large")

    def test_per_platform_model_overrides(self) -> None:
        cfg = self.target / "custom-models.yaml"
        cfg.write_text(
            "roles:\n"
            "  worker:\n"
            "    model: inherit\n"
            "    models:\n"
            "      cursor: cursor-model\n"
            "      claude-code: sonnet\n"
            "      openai-codex: codex-model\n"
            "      google-antigravity: flash\n"
            "      opencode: provider/model#high\n",
            encoding="utf-8",
        )
        load_generate("cursor")(self.target, cfg)
        load_generate("claude-code")(self.target, cfg)
        load_generate("openai-codex")(self.target, cfg)
        load_generate("google-antigravity")(self.target, cfg)
        load_generate("opencode")(self.target, cfg)

        self.assertIn(
            "model: cursor-model",
            (self.target / ".cursor" / "agents" / "worker.md").read_text(encoding="utf-8"),
        )
        self.assertIn(
            "model: sonnet",
            (self.target / ".claude" / "agents" / "worker.md").read_text(encoding="utf-8"),
        )
        self.assertIn(
            'model = "codex-model"',
            (self.target / ".codex" / "agents" / "worker.toml").read_text(encoding="utf-8"),
        )
        self.assertIn(
            "model: flash",
            (self.target / ".agents" / "agents" / "worker.md").read_text(encoding="utf-8"),
        )
        # OpenCode selectors may contain `#variant`; emitted quoted and intact.
        self.assertIn(
            'model: "provider/model#high"',
            (self.target / ".opencode" / "agents" / "worker.md").read_text(encoding="utf-8"),
        )
        # Roles without an override keep the default.
        self.assertIn(
            "model: inherit",
            (self.target / ".cursor" / "agents" / "judge.md").read_text(encoding="utf-8"),
        )
        self.assertNotIn(
            "\nmodel:",
            (self.target / ".opencode" / "agents" / "judge.md").read_text(encoding="utf-8"),
        )

    def test_antigravity(self) -> None:
        load_generate("google-antigravity")(self.target)
        text = (self.target / ".agents" / "agents" / "orchestrator.md").read_text(encoding="utf-8")
        self.assertIn("invoke_subagent", text)
        self.assertIn("model: inherit", text)

    def test_generic(self) -> None:
        load_generate("generic")(self.target)
        self.assertTrue((self.target / ".maw" / "GENERIC_FALLBACK.md").exists())
        guide = (self.target / ".maw" / "GENERIC_FALLBACK.md").read_text(encoding="utf-8")
        self.assertIn("manual and weaker", guide)
        self.assertTrue((self.target / "core" / "roles" / "orchestrator.md").exists())


if __name__ == "__main__":
    unittest.main()
