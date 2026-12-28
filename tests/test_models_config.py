from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from adapters._lib.common import (
    load_models_config,
    map_antigravity_model,
    role_model,
    role_platform,
)


class ModelsConfigTests(unittest.TestCase):
    def test_defaults_inherit(self) -> None:
        cfg = load_models_config(ROOT / "config" / "models.yaml")
        for role in (
            "orchestrator",
            "eval-writer",
            "worker",
            "verifier",
            "judge",
            "learner",
        ):
            self.assertEqual(role_model(cfg, role), "inherit")
        self.assertEqual(cfg["codex"]["max_concurrent_threads_per_session"], 3)

    def test_antigravity_mapping(self) -> None:
        self.assertEqual(map_antigravity_model("inherit"), "inherit")
        self.assertEqual(map_antigravity_model("flash"), "flash")
        self.assertEqual(map_antigravity_model("pro"), "pro")
        self.assertEqual(map_antigravity_model("something-custom"), "inherit")

    def test_per_platform_model_override_from_yaml(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "models.yaml"
            cfg_path.write_text(
                "roles:\n"
                "  worker:\n"
                "    model: inherit\n"
                "    models:\n"
                "      claude-code: sonnet\n"
                "      google-antigravity: flash\n"
                "      opencode: provider/model#high\n"
                "  judge:\n"
                "    model: strong-default\n"
                "    models:\n"
                "      cursor: inherit\n",
                encoding="utf-8",
            )
            cfg = load_models_config(cfg_path)

        self.assertEqual(role_model(cfg, "worker"), "inherit")
        self.assertEqual(role_model(cfg, "worker", "cursor"), "inherit")
        self.assertEqual(role_model(cfg, "worker", "claude-code"), "sonnet")
        self.assertEqual(role_model(cfg, "worker", "google-antigravity"), "flash")
        self.assertEqual(role_model(cfg, "worker", "opencode"), "provider/model#high")
        # Roles without overrides fall back to `model:`.
        self.assertEqual(role_model(cfg, "judge", "claude-code"), "strong-default")
        # An explicit `inherit` override wins over a non-inherit default.
        self.assertEqual(role_model(cfg, "judge", "cursor"), "inherit")

    def test_role_platform_and_cross_platform_model_fallback(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "models.yaml"
            cfg_path.write_text(
                "roles:\n"
                "  orchestrator:\n"
                "    platform: claude-code   # planner\n"
                "    model: opus\n"
                "    models:\n"
                "      cursor: cursor-strong  # explicit override\n"
                "  worker:\n"
                "    platform: cursor\n"
                "    model: auto\n"
                "  eval-writer:\n"
                "    model: sonnet\n",
                encoding="utf-8",
            )
            cfg = load_models_config(cfg_path)

        self.assertEqual(role_platform(cfg, "orchestrator"), "claude-code")
        self.assertEqual(role_platform(cfg, "worker"), "cursor")
        self.assertIsNone(role_platform(cfg, "eval-writer"))
        self.assertEqual(role_platform(cfg, "missing"), None)
        # Role assigned to claude-code: `model:` applies there, and an adapter
        # for a different platform must not pass the claude-code model ID.
        self.assertEqual(role_model(cfg, "orchestrator", "claude-code"), "opus")
        self.assertEqual(role_model(cfg, "orchestrator", "openai-codex"), "inherit")
        # Explicit per-platform override still wins on that platform.
        self.assertEqual(role_model(cfg, "orchestrator", "cursor"), "cursor-strong")
        self.assertEqual(role_model(cfg, "worker", "cursor"), "auto")
        self.assertEqual(role_model(cfg, "worker", "claude-code"), "inherit")
        # No `platform:` on the role: `model:` applies to every platform.
        self.assertEqual(role_model(cfg, "eval-writer", "claude-code"), "sonnet")
        self.assertEqual(role_model(cfg, "eval-writer", "openai-codex"), "sonnet")

    def test_default_config_has_no_role_platform(self) -> None:
        cfg = load_models_config(ROOT / "config" / "models.yaml")
        for role in (
            "orchestrator",
            "eval-writer",
            "worker",
            "verifier",
            "judge",
            "learner",
        ):
            self.assertIsNone(role_platform(cfg, role))


if __name__ == "__main__":
    unittest.main()
