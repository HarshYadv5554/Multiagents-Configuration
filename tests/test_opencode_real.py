"""Opt-in end-to-end test: full workflow on different OpenCode free models.

Skipped unless ``MAW_OPENCODE_REAL_TEST=1``. When enabled this calls the real
OpenCode CLI once per role, so it consumes the account's free usage allowance,
takes several minutes, and is non-deterministic. Set ``MAW_OPENCODE_COMMAND``
to the CLI executable when ``opencode`` on PATH does not support
``run --archived`` (for example the desktop-bundled ``opencode-cli.exe``).
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

FREE_MODELS = {
    "orchestrator": "opencode/deepseek-v4.1-flash-free",
    "eval-writer": "opencode/flint-v1.1-free",
    "worker": "opencode/mimo-v2.6-flash-free",
    "verifier": "opencode/nemotron-3.5-lightning-free",
    "judge": "opencode/iceman-free",
    "learner": "opencode/muse-ember-1.1-free",
}

REQUEST = (
    "Add a count subcommand to tiny_todo that prints the number of stored "
    "todos as count=<N> and add tests for it."
)


def find_opencode_command() -> str | None:
    explicit = os.environ.get("MAW_OPENCODE_COMMAND")
    if explicit:
        path = Path(explicit)
        return str(path) if path.exists() else shutil.which(explicit)
    candidates = [shutil.which("opencode")]
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        candidates.append(
            str(
                Path(local_app_data)
                / "Programs"
                / "ai.opencode.desktop"
                / "resources"
                / "opencode-cli.exe"
            )
        )
    for candidate in candidates:
        if candidate and Path(candidate).exists():
            return candidate
    return None


def supports_archived_flag(command: str) -> bool:
    try:
        proc = subprocess.run(
            [command, "run", "--help"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return proc.returncode == 0 and "--archived" in proc.stdout


class OpenCodeFreeModelsRealTest(unittest.TestCase):
    @unittest.skipUnless(
        os.environ.get("MAW_OPENCODE_REAL_TEST") == "1",
        "set MAW_OPENCODE_REAL_TEST=1 to run the real OpenCode workflow",
    )
    def test_full_loop_with_free_opencode_models(self) -> None:
        command = find_opencode_command()
        if not command:
            self.skipTest("opencode CLI not found (set MAW_OPENCODE_COMMAND)")
        if not supports_archived_flag(command):
            self.skipTest(
                "opencode CLI does not support `run --archived`; set "
                "MAW_OPENCODE_COMMAND to a compatible CLI such as the "
                "desktop-bundled opencode-cli.exe"
            )

        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "repo"
            shutil.copytree(
                ROOT / "examples" / "tiny-todo",
                target,
                ignore=shutil.ignore_patterns("__pycache__", ".todos.json"),
            )
            shutil.copytree(ROOT / "core", target / "core")
            (target / "config").mkdir()
            (target / "AGENTS.md").write_text(
                "# AGENTS.md\n\n"
                "## Project commands\n\n"
                "- Build: _(none needed; pure Python)_\n"
                "- Test: `python -m unittest discover -s tests -v`\n"
                "- Lint: _(none)_\n"
                "- Typecheck: _(none)_\n\n"
                "## Lessons (multi-agent workflow)\n\n_(none yet)_\n",
                encoding="utf-8",
            )
            command_posix = Path(command).as_posix()
            lines = ["roles:"]
            for role, model in FREE_MODELS.items():
                lines += [
                    f"  {role}:",
                    "    platform: opencode",
                    f"    model: {model}",
                ]
            lines += [
                "runner:",
                "  max_rounds: 1",
                "  timeout_seconds: 600",
                "  platforms:",
                "    opencode:",
                "      command: '\"%s\"'" % command_posix,
                "      extra_args: \"\"",
            ]
            (target / "config" / "models.yaml").write_text(
                "\n".join(lines) + "\n", encoding="utf-8"
            )

            proc = subprocess.run(
                [
                    sys.executable,
                    str(ROOT / "runner" / "run.py"),
                    "--target",
                    str(target),
                    "--request",
                    REQUEST,
                    "--task-id",
                    "opencode-free-real",
                ],
                cwd=str(target),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=2400,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

            handoffs = target / ".maw" / "handoffs" / "opencode-free-real"
            report = (handoffs / "report.md").read_text(encoding="utf-8")
            self.assertIn("DONE", report)
            state = json.loads((handoffs / "state.json").read_text(encoding="utf-8"))
            self.assertEqual(state["status"], "done")
            self.assertTrue(
                all(entry["platform"] == "opencode" for entry in state["history"])
            )
            expected_models = [
                FREE_MODELS["orchestrator"],
                FREE_MODELS["eval-writer"],
                FREE_MODELS["worker"],
                FREE_MODELS["verifier"],
                FREE_MODELS["judge"],
                FREE_MODELS["learner"],
                FREE_MODELS["orchestrator"],
            ]
            self.assertEqual(
                [entry["model"] for entry in state["history"]],
                expected_models,
            )


if __name__ == "__main__":
    unittest.main()
