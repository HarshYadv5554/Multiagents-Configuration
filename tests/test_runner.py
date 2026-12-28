"""Tests for the host-independent runner (runner/run.py).

End-to-end loop tests use a fake headless CLI configured through
`runner.platforms.<id>.command`, so no real model/plan is ever called.
"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
PLATFORMS = (
    "cursor",
    "claude-code",
    "openai-codex",
    "google-antigravity",
    "opencode",
)

FAKE_CLI = r'''#!/usr/bin/env python3
"""Fake headless platform CLI driven by a JSON scenario (tests only)."""
import json
import os
import re
import sys
import time
from pathlib import Path


def main():
    platform = sys.argv[1]
    args = sys.argv[2:]
    if platform in ("claude-code", "openai-codex", "opencode"):
        prompt = sys.stdin.read()
    else:
        prompt = args[-1] if args else ""

    log_path = Path(os.environ["MAW_FAKE_LOG"])
    scenario_path = os.environ.get("MAW_FAKE_SCENARIO")
    scenario = {}
    if scenario_path and Path(scenario_path).exists():
        scenario = json.loads(Path(scenario_path).read_text(encoding="utf-8"))

    def search(pattern, default=None):
        m = re.search(pattern, prompt, flags=re.MULTILINE)
        return m.group(1).strip() if m else default

    role = search(r"^# Multi-agent workflow - role: ([a-z-]+)$")
    step = search(r"^- Step: (.+)$")
    task_id = search(r"^- Task id: (.+)$")
    round_s = search(r"^- Round: (\d+) of \d+$")
    round_no = int(round_s) if round_s else 1

    entries = []
    if log_path.exists():
        for line in log_path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                entries.append(json.loads(line))
    attempt = sum(1 for e in entries if e.get("step") == step) + 1

    entry = {
        "platform": platform,
        "argv": args,
        "role": role,
        "step": step,
        "task_id": task_id,
        "round": round_no,
        "attempt": attempt,
        "cwd": os.getcwd(),
        "prompt": prompt,
    }
    entries.append(entry)
    log_path.write_text(
        "".join(json.dumps(e) + "\n" for e in entries), encoding="utf-8"
    )

    fails = scenario.get("fail", {})
    fail_cfg = fails.get(step)
    if isinstance(fail_cfg, dict) and attempt <= int(fail_cfg.get("times", 1)):
        mode = fail_cfg.get("mode", "error")
        if mode == "quota":
            sys.stderr.write(
                "Error: rate limit exceeded (429 Too Many Requests). Try again later.\n"
            )
        elif mode == "sleep":
            time.sleep(8)
        else:
            sys.stderr.write("fake CLI: simulated failure\n")
        return 1

    handoffs = Path(".maw") / "handoffs" / task_id
    handoffs.mkdir(parents=True, exist_ok=True)

    if step == "orchestrator-plan":
        (handoffs / "criteria.md").write_text(
            "# Criteria\n\n- C1: works\n", encoding="utf-8"
        )
        (handoffs / "plan.md").write_text(
            "# Plan\n\n- T1 implement\n", encoding="utf-8"
        )
        if scenario.get("write_plan_json", True):
            plan = scenario.get(
                "plan",
                {
                    "tasks": [
                        {
                            "id": "T1",
                            "title": "Implement feature",
                            "files": ["app.py"],
                            "instructions": "Do the thing.",
                        }
                    ]
                },
            )
            (handoffs / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
    elif step == "eval-writer":
        (handoffs / "eval-writer.md").write_text(
            "# Eval writer\n\n- evals/%s/README.md\n" % task_id, encoding="utf-8"
        )
    elif role == "worker":
        m = re.match(r"worker-(\d+)", step or "")
        index = m.group(1) if m else "1"
        note = "rework" if "rework for round" in prompt else "initial"
        (handoffs / ("worker-%s.md" % index)).write_text(
            "# Worker %s\n\n%s round %s\n" % (index, note, round_no),
            encoding="utf-8",
        )
    elif role == "verifier":
        if scenario.get("omit_verdict"):
            verdict_text = "## Verdict: PASS | FAIL\n"
        else:
            verdicts = scenario.get("verifier", ["PASS"])
            verdict = verdicts[min(round_no - 1, len(verdicts) - 1)]
            verdict_text = "## Verdict: %s\n" % verdict
        with (handoffs / "verifier.md").open("a", encoding="utf-8") as fh:
            fh.write(
                "\n## Round %s\n\n%s\n## Failures\n\n- simulated verifier note for round %s\n"
                % (round_no, verdict_text, round_no)
            )
    elif role == "judge":
        verdicts = scenario.get("judge", ["PASS"])
        verdict = verdicts[min(round_no - 1, len(verdicts) - 1)]
        with (handoffs / "judge.md").open("a", encoding="utf-8") as fh:
            fh.write(
                "\n## Round %s\n\n## Overall: %s\n\n## Summary\n\n- simulated judge note for round %s\n"
                % (round_no, verdict, round_no)
            )
    elif role == "learner":
        (handoffs / "learner.md").write_text(
            "# Learner\n\nNo new lessons for %s.\n" % step, encoding="utf-8"
        )
    elif role == "orchestrator":
        outcome = (
            "DONE"
            if step == "report-pass"
            else "NOT DONE - stopped after max failed rounds"
        )
        (handoffs / "report.md").write_text(
            "# Report\n\n%s\n" % outcome, encoding="utf-8"
        )
    else:
        sys.stderr.write("fake CLI: unknown step %r\n" % (step,))
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
'''

MIXED_ROLES = {
    "orchestrator": ("claude-code", "opus"),
    "eval-writer": ("openai-codex", "inherit"),
    "worker": ("cursor", "cursor-fast"),
    "verifier": ("google-antigravity", "gemini-3.1-pro-high"),
    "judge": ("claude-code", "opus"),
    "learner": ("claude-code", "haiku"),
}


def load_runner():
    path = ROOT / "runner" / "run.py"
    spec = importlib.util.spec_from_file_location("maw_runner_module", path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


RUNNER = load_runner()


class InvocationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.config = RUNNER.parse_simple_yaml(
            """
runner:
  platforms:
    claude-code:
      extra_args: "--max-turns 50"
    openai-codex:
      extra_args: "--ephemeral"
    google-antigravity:
      extra_args: "--dangerously-skip-permissions"
    cursor:
      extra_args: "--sandbox enabled"
    opencode:
      extra_args: "--standalone"
"""
        )

    def build(self, platform: str, role: str, model: str) -> tuple[list[str], str | None]:
        return RUNNER.build_invocation(
            platform,
            role,
            model,
            "PROMPT",
            config=self.config,
            timeout_seconds=1800,
        )

    def test_claude_code(self) -> None:
        argv, stdin = self.build("claude-code", "worker", "sonnet")
        self.assertEqual(
            argv,
            [
                "claude",
                "-p",
                "--output-format",
                "text",
                "--model",
                "sonnet",
                "--max-turns",
                "50",
                "--allowedTools",
                "Read,Grep,Glob,Write,Edit,Bash",
            ],
        )
        self.assertEqual(stdin, "PROMPT")

        argv, stdin = self.build("claude-code", "verifier", "inherit")
        self.assertNotIn("--model", argv)
        self.assertEqual(stdin, "PROMPT")
        self.assertEqual(argv[-2:], ["--allowedTools", "Read,Grep,Glob,Bash"])

        argv, _ = self.build("claude-code", "judge", "inherit")
        self.assertEqual(argv[-2:], ["--allowedTools", "Read,Grep,Glob,Bash"])

        argv, _ = self.build("claude-code", "learner", "haiku")
        self.assertEqual(argv[-2:], ["--allowedTools", "Read,Grep,Glob,Edit,Write"])

        argv, _ = self.build("claude-code", "orchestrator", "opus")
        self.assertEqual(argv[-2:], ["--allowedTools", "Read,Grep,Glob,Write,Edit"])

    def test_openai_codex(self) -> None:
        argv, stdin = self.build("openai-codex", "worker", "gpt-x")
        self.assertEqual(
            argv,
            [
                "codex",
                "exec",
                "-",
                "--skip-git-repo-check",
                "-s",
                "workspace-write",
                "-c",
                'approval_policy="never"',
                "--model",
                "gpt-x",
                "--ephemeral",
            ],
        )
        self.assertEqual(stdin, "PROMPT")

        argv, _ = self.build("openai-codex", "verifier", "inherit")
        self.assertNotIn("--model", argv)
        self.assertIn("read-only", argv)

        argv, _ = self.build("openai-codex", "judge", "inherit")
        self.assertIn("read-only", argv)

        argv, _ = self.build("openai-codex", "learner", "inherit")
        self.assertIn("workspace-write", argv)

    def test_google_antigravity(self) -> None:
        argv, stdin = self.build("google-antigravity", "verifier", "gemini-x")
        self.assertEqual(
            argv,
            [
                "agy",
                "--model",
                "gemini-x",
                "--print-timeout",
                "1800s",
                "--dangerously-skip-permissions",
                "-p",
                "PROMPT",
            ],
        )
        self.assertIsNone(stdin)

        argv, _ = self.build("google-antigravity", "worker", "inherit")
        self.assertNotIn("--model", argv)
        self.assertEqual(argv[-1], "PROMPT")

    def test_cursor(self) -> None:
        argv, stdin = self.build("cursor", "worker", "auto")
        self.assertEqual(
            argv,
            [
                "cursor-agent",
                "-p",
                "--force",
                "--trust",
                "--output-format",
                "text",
                "--model",
                "auto",
                "--sandbox",
                "enabled",
                "PROMPT",
            ],
        )
        self.assertIsNone(stdin)

        argv, _ = self.build("cursor", "judge", "inherit")
        self.assertNotIn("--model", argv)

    def test_opencode(self) -> None:
        argv, stdin = self.build("opencode", "worker", "provider/model#high")
        self.assertEqual(
            argv,
            [
                "opencode",
                "run",
                "--auto",
                "--archived",
                "--model",
                "provider/model#high",
                "--standalone",
            ],
        )
        self.assertEqual(stdin, "PROMPT")

        # `inherit` omits --model so OpenCode uses its configured default.
        argv, stdin = self.build("opencode", "verifier", "inherit")
        self.assertEqual(
            argv,
            ["opencode", "run", "--auto", "--archived", "--standalone"],
        )
        self.assertEqual(stdin, "PROMPT")

        # No read-only CLI flag for OpenCode run: the role prompt carries it.
        argv, _ = self.build("opencode", "judge", "inherit")
        self.assertIn("--auto", argv)
        self.assertNotIn("--agent", argv)

    def test_command_may_include_fixed_arguments(self) -> None:
        config = RUNNER.parse_simple_yaml(
            """
runner:
  platforms:
    cursor:
      command: '"C:/Program Files/tool/run.exe" launcher --profile cursor'
"""
        )
        argv, _ = RUNNER.build_invocation(
            "cursor",
            "worker",
            "inherit",
            "PROMPT",
            config=config,
            timeout_seconds=60,
        )
        self.assertEqual(
            argv[:4],
            ["C:/Program Files/tool/run.exe", "launcher", "--profile", "cursor"],
        )
        self.assertIn("PROMPT", argv)

    def test_prompt_with_newlines_and_quotes_passes_through_argv(self) -> None:
        prompt = 'line one\nline two with "quotes" and {json} & symbols'
        argv, stdin = self.build("cursor", "worker", "inherit")
        argv = [x if x != "PROMPT" else prompt for x in argv]
        self.assertEqual(argv[-1], prompt)
        self.assertIsNone(stdin)

    def test_unknown_platform_rejected(self) -> None:
        with self.assertRaises(RUNNER.RunnerError):
            self.build("generic", "worker", "inherit")


class ConfigAndParsingTests(unittest.TestCase):
    def test_config_with_inline_comments(self) -> None:
        cfg = RUNNER.parse_simple_yaml(
            """
roles:
  orchestrator:
    platform: claude-code   # host for planning
    model: opus # strong
    models:
      cursor: "cursor-model"   # override
  worker:
    platform: cursor
  eval-writer:
    model: sonnet
  verifier:
    platform: opencode   # local opencode models
    model: provider/model#high
runner:
  default_platform: openai-codex   # fallback
  max_rounds: 5    # clamped to 3
  timeout_seconds: 60
  platforms:
    cursor:
      command: cursor-agent
      extra_args: "--sandbox enabled"
    opencode:
      command: opencode
      extra_args: "--standalone"
"""
        )
        self.assertEqual(RUNNER.role_platform(cfg, "orchestrator"), "claude-code")
        self.assertEqual(RUNNER.role_model(cfg, "orchestrator", "claude-code"), "opus")
        self.assertEqual(RUNNER.role_model(cfg, "orchestrator", "cursor"), "cursor-model")
        self.assertEqual(RUNNER.role_platform(cfg, "worker"), "cursor")
        self.assertIsNone(RUNNER.role_platform(cfg, "eval-writer"))
        self.assertEqual(RUNNER.role_model(cfg, "worker", "claude-code"), "inherit")
        self.assertEqual(RUNNER.role_model(cfg, "eval-writer", "openai-codex"), "sonnet")
        # OpenCode `provider/model#variant` selectors survive comment stripping.
        self.assertEqual(RUNNER.role_platform(cfg, "verifier"), "opencode")
        self.assertEqual(
            RUNNER.role_model(cfg, "verifier", "opencode"), "provider/model#high"
        )
        self.assertEqual(
            RUNNER.platform_options(cfg, "opencode"),
            ("opencode", [], ["--standalone"]),
        )
        settings = RUNNER.load_settings(cfg)
        self.assertEqual(settings["max_rounds"], 3)
        self.assertEqual(settings["timeout_seconds"], 60)
        self.assertEqual(settings["default_platform"], "openai-codex")
        self.assertEqual(
            RUNNER.platform_options(cfg, "cursor"),
            ("cursor-agent", [], ["--sandbox", "enabled"]),
        )

    def test_default_roles_have_no_platform(self) -> None:
        cfg = RUNNER.load_config(ROOT / "config" / "models.yaml")
        for role in RUNNER.ROLES:
            self.assertIsNone(RUNNER.role_platform(cfg, role))
            self.assertEqual(RUNNER.role_model(cfg, role, "claude-code"), "inherit")
        settings = RUNNER.load_settings(cfg)
        self.assertEqual(settings["max_rounds"], 2)
        self.assertIsNone(settings["default_platform"])

    def test_setting_validation(self) -> None:
        self.assertEqual(RUNNER.load_settings({})["max_rounds"], 2)
        self.assertEqual(RUNNER.load_settings({}, max_rounds_arg=9)["max_rounds"], 3)
        self.assertEqual(RUNNER.load_settings({}, max_rounds_arg=2)["max_rounds"], 2)
        with self.assertRaises(RUNNER.RunnerError):
            RUNNER.load_settings({}, max_rounds_arg=0)
        with self.assertRaises(RUNNER.RunnerError):
            RUNNER.load_settings({"runner": {"timeout_seconds": 0}})
        with self.assertRaises(RUNNER.RunnerError):
            RUNNER.load_settings({"runner": {"max_rounds": "three"}})

    def test_verdict_parsing_last_round_wins(self) -> None:
        text = (
            "\n## Round 1\n\n## Verdict: FAIL\n\n- failed\n"
            "\n## Round 2\n\n## Verdict: **PASS**\n"
        )
        self.assertEqual(RUNNER.last_verdict(text, RUNNER.VERIFIER_VERDICT_RE), "PASS")
        self.assertEqual(
            RUNNER.last_verdict(
                "## Verdict: PASS\n## Verdict: FAIL\n", RUNNER.VERIFIER_VERDICT_RE
            ),
            "FAIL",
        )

    def test_placeholder_verdict_is_not_accepted(self) -> None:
        self.assertIsNone(
            RUNNER.last_verdict(
                "## Verdict: PASS | FAIL\n", RUNNER.VERIFIER_VERDICT_RE
            )
        )
        self.assertIsNone(
            RUNNER.last_verdict("## Overall: PASS | FAIL\n", RUNNER.JUDGE_VERDICT_RE)
        )
        self.assertEqual(
            RUNNER.last_verdict("**Overall:** PASS\n", RUNNER.JUDGE_VERDICT_RE), "PASS"
        )

    def test_plan_validation(self) -> None:
        tasks = RUNNER.validate_plan_tasks(
            {
                "tasks": [
                    {"id": "T1", "title": "A", "files": ["src/a.py"]},
                    {"id": "T2", "instructions": "B", "files": ["src/b"]},
                    {"id": "T3", "title": "C", "files": ["docs/"]},
                ]
            }
        )
        self.assertEqual([t["id"] for t in tasks], ["T1", "T2", "T3"])
        with self.assertRaises(RUNNER.RunnerError):
            RUNNER.validate_plan_tasks({"tasks": [{"title": "x"} for _ in range(4)]})
        with self.assertRaises(RUNNER.RunnerError):
            RUNNER.validate_plan_tasks({"tasks": []})
        with self.assertRaises(RUNNER.RunnerError):
            RUNNER.validate_plan_tasks({"nope": []})
        with self.assertRaises(RUNNER.RunnerError):
            RUNNER.validate_plan_tasks({"tasks": [{"files": ["a.py"]}]})
        with self.assertRaises(RUNNER.RunnerError):
            RUNNER.validate_plan_tasks(
                {
                    "tasks": [
                        {"id": "T1", "title": "A", "files": ["src"]},
                        {"id": "T2", "title": "B", "files": ["src/a.py"]},
                    ]
                }
            )
        with self.assertRaises(RUNNER.RunnerError):
            RUNNER.validate_plan_tasks(
                {
                    "tasks": [
                        {"id": "T1", "title": "A", "files": ["./src/a.py"]},
                        {"id": "T2", "title": "B", "files": ["src/a.py"]},
                    ]
                }
            )
        with self.assertRaises(RUNNER.RunnerError):
            RUNNER.validate_plan_tasks(
                {
                    "tasks": [
                        {"id": "T1", "title": "A", "files": ["src"]},
                        {"id": "T2", "title": "B", "files": ["src/**"]},
                    ]
                }
            )

    def test_slug_and_task_id_validation(self) -> None:
        self.assertEqual(RUNNER.slugify("Fix the Login Bug!"), "fix-the-login-bug")
        self.assertEqual(RUNNER.slugify("!!!"), "task")
        self.assertEqual(RUNNER.validate_task_id("add-rate-limit"), "add-rate-limit")
        with self.assertRaises(RUNNER.RunnerError):
            RUNNER.validate_task_id("Bad_ID")
        with self.assertRaises(RUNNER.RunnerError):
            RUNNER.validate_task_id("../escape")


class RunnerLoopTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.repo = self.root / "repo"
        (self.repo / "config").mkdir(parents=True)
        shutil.copytree(ROOT / "core", self.repo / "core")
        (self.repo / "AGENTS.md").write_text(
            "# AGENTS.md\n\n## Lessons (multi-agent workflow)\n\n_(none yet)_\n",
            encoding="utf-8",
        )
        self.fake_script = self.root / "fake_cli.py"
        self.fake_script.write_text(FAKE_CLI, encoding="utf-8")
        self.log_path = self.root / "fake.log"
        self.scenario_path = self.root / "scenario.json"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    # -- helpers -----------------------------------------------------------

    def fake_command(self, platform: str) -> str:
        return '"{}" "{}" {}'.format(
            Path(sys.executable).as_posix(),
            self.fake_script.as_posix(),
            platform,
        )

    def write_config(
        self,
        roles: dict[str, tuple[str | None, str | None]],
        *,
        default_platform: str | None = None,
        max_rounds: int | None = None,
        timeout_seconds: int | None = None,
        platform_overrides: dict[str, str] | None = None,
    ) -> None:
        lines = ["roles:"]
        for role, (platform, model) in roles.items():
            lines.append(f"  {role}:")
            if platform:
                lines.append(f"    platform: {platform}")
            if model:
                lines.append(f"    model: {model}")
        lines.append("runner:")
        if default_platform:
            lines.append(f"  default_platform: {default_platform}")
        if max_rounds is not None:
            lines.append(f"  max_rounds: {max_rounds}")
        if timeout_seconds is not None:
            lines.append(f"  timeout_seconds: {timeout_seconds}")
        lines.append("  platforms:")
        for platform in PLATFORMS:
            command = (platform_overrides or {}).get(platform, self.fake_command(platform))
            lines.append(f"    {platform}:")
            lines.append(f"      command: '{command}'")
        (self.repo / "config" / "models.yaml").write_text(
            "\n".join(lines) + "\n", encoding="utf-8"
        )

    def run_runner(
        self,
        *args: str,
        scenario: dict | None = None,
        cwd: Path | None = None,
    ) -> tuple[int, str, str]:
        if scenario is not None:
            self.scenario_path.write_text(json.dumps(scenario), encoding="utf-8")
        elif self.scenario_path.exists():
            self.scenario_path.unlink()
        env = {
            "MAW_FAKE_LOG": str(self.log_path),
            "MAW_FAKE_SCENARIO": str(self.scenario_path),
        }
        out, err = io.StringIO(), io.StringIO()
        old_cwd = Path.cwd()
        try:
            if cwd is not None:
                os.chdir(cwd)
            with mock.patch.dict(os.environ, env, clear=False):
                with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                    rc = RUNNER.main(["--target", str(self.repo), *args])
        finally:
            os.chdir(old_cwd)
        return rc, out.getvalue(), err.getvalue()

    def log_entries(self) -> list[dict]:
        if not self.log_path.exists():
            return []
        return [
            json.loads(line)
            for line in self.log_path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]

    def steps(self) -> list[str]:
        return [e["step"] for e in self.log_entries()]

    def state(self, task_id: str) -> dict:
        return json.loads(
            (self.repo / ".maw" / "handoffs" / task_id / "state.json").read_text(
                encoding="utf-8"
            )
        )

    def handoff(self, task_id: str, name: str) -> str:
        return (self.repo / ".maw" / "handoffs" / task_id / name).read_text(
            encoding="utf-8"
        )

    def handoff_path(self, task_id: str, name: str) -> Path:
        return self.repo / ".maw" / "handoffs" / task_id / name

    def model_arg(self, entry: dict) -> str | None:
        argv = entry["argv"]
        if "--model" in argv:
            return argv[argv.index("--model") + 1]
        return None

    @staticmethod
    def by_step(entries: list[dict], step: str) -> list[dict]:
        return [e for e in entries if e["step"] == step]

    # -- tests -------------------------------------------------------------

    def test_dry_run_mixed_platforms_without_running_roles(self) -> None:
        self.write_config(MIXED_ROLES)
        rc, out, err = self.run_runner("--dry-run")
        self.assertEqual(rc, 0, err)
        self.assertIn("platform=claude-code", out)
        self.assertIn("platform=openai-codex", out)
        self.assertIn("platform=cursor", out)
        self.assertIn("platform=google-antigravity", out)
        self.assertIn("model=gemini-3.1-pro-high", out)
        self.assertIn("model=cursor-fast", out)
        self.assertEqual(self.log_entries(), [])
        self.assertFalse((self.repo / ".maw").exists())

    def test_dry_run_requires_platform_assignment(self) -> None:
        self.write_config(
            {role: (None, "inherit") for role in RUNNER.ROLES},
        )
        rc, out, err = self.run_runner("--dry-run")
        self.assertEqual(rc, 1)
        self.assertIn("No platform assigned to role 'orchestrator'", err)

    def test_dry_run_platform_override_and_default_platform(self) -> None:
        self.write_config(
            {
                "orchestrator": ("claude-code", "opus"),
                "eval-writer": (None, "sonnet"),
                "worker": ("cursor", "cursor-fast"),
                "verifier": ("google-antigravity", "gemini-3.1-pro-high"),
                "judge": ("claude-code", "opus"),
                "learner": ("claude-code", "haiku"),
            }
        )
        rc, out, err = self.run_runner("--dry-run", "--platform", "claude-code")
        self.assertEqual(rc, 0, err)
        lines = {
            line.split()[0]: line
            for line in out.splitlines()
            if line.strip().startswith(tuple(RUNNER.ROLES))
        }
        self.assertIn("platform=claude-code", lines["orchestrator"])
        self.assertIn("model=opus", lines["orchestrator"])
        self.assertIn("platform=claude-code", lines["eval-writer"])
        self.assertIn("model=sonnet", lines["eval-writer"])
        # worker/model belonged to cursor, so a global override falls back to inherit.
        self.assertIn("platform=claude-code", lines["worker"])
        self.assertIn("model=inherit", lines["worker"])

        self.write_config(
            {role: (None, "inherit") for role in RUNNER.ROLES},
            default_platform="openai-codex",
        )
        rc, out, err = self.run_runner("--dry-run")
        self.assertEqual(rc, 0, err)
        self.assertEqual(out.count("platform=openai-codex"), len(RUNNER.ROLES))

    def test_dry_run_unknown_platform_in_config(self) -> None:
        self.write_config({**{r: ("claude-code", "inherit") for r in RUNNER.ROLES}, "worker": ("generic", "inherit")})
        rc, out, err = self.run_runner("--dry-run")
        self.assertEqual(rc, 1)
        self.assertIn("Unknown platform 'generic'", err)

    def test_full_loop_mixed_platforms_and_models(self) -> None:
        self.write_config(MIXED_ROLES)
        rc, out, err = self.run_runner(
            "--request", "Add a clear command", "--task-id", "add-clear-command"
        )
        self.assertEqual(rc, 0, out + err)
        self.assertIn("DONE: verifier PASS + judge PASS", out)

        entries = self.log_entries()
        self.assertEqual(
            [e["step"] for e in entries],
            [
                "orchestrator-plan",
                "eval-writer",
                "worker-1",
                "verifier",
                "judge",
                "learner-pass",
                "report-pass",
            ],
        )
        # Each role ran on its configured platform in a fresh process.
        platforms = {e["step"]: e["platform"] for e in entries}
        self.assertEqual(
            platforms,
            {
                "orchestrator-plan": "claude-code",
                "eval-writer": "openai-codex",
                "worker-1": "cursor",
                "verifier": "google-antigravity",
                "judge": "claude-code",
                "learner-pass": "claude-code",
                "report-pass": "claude-code",
            },
        )
        # Models: per-role model on the assigned platform, inherit omits --model.
        by_step = {e["step"]: e for e in entries}
        self.assertEqual(self.model_arg(by_step["orchestrator-plan"]), "opus")
        self.assertIsNone(self.model_arg(by_step["eval-writer"]))
        self.assertEqual(self.model_arg(by_step["worker-1"]), "cursor-fast")
        self.assertEqual(
            self.model_arg(by_step["verifier"]), "gemini-3.1-pro-high"
        )
        self.assertEqual(self.model_arg(by_step["judge"]), "opus")
        self.assertEqual(self.model_arg(by_step["learner-pass"]), "haiku")
        self.assertEqual(self.model_arg(by_step["report-pass"]), "opus")
        # Every invocation is a separate process in the target repository.
        for entry in entries:
            self.assertEqual(entry["attempt"], 1)
            self.assertEqual(Path(entry["cwd"]).resolve(), self.repo.resolve())
            self.assertIn("Runner rules (host-independent mode)", entry["prompt"])
            self.assertIn(
                "Do not spawn or wait for subagents", entry["prompt"]
            )
            self.assertIn("role-relevant sections", entry["prompt"])
            self.assertNotIn("File-Based Handoff Protocol", entry["prompt"])
            self.assertLess(len(entry["prompt"]), 8000)
        # Verifier/judge prompts are fresh-context role prompts.
        self.assertIn("verifier (round 1)", by_step["verifier"]["prompt"])
        self.assertIn("verifier returned PASS for round 1", by_step["judge"]["prompt"])

        # Handoffs and state.
        handoffs = self.repo / ".maw" / "handoffs" / "add-clear-command"
        for name in [
            "request.md",
            "criteria.md",
            "plan.md",
            "plan.json",
            "eval-writer.md",
            "worker-1.md",
            "verifier.md",
            "judge.md",
            "learner.md",
            "report.md",
            "round.txt",
            "state.json",
        ]:
            self.assertTrue((handoffs / name).exists(), name)
        self.assertIn("Add a clear command", (handoffs / "request.md").read_text(encoding="utf-8"))
        self.assertIn("DONE", (handoffs / "report.md").read_text(encoding="utf-8"))
        self.assertEqual((handoffs / "round.txt").read_text(encoding="utf-8"), "1\n")
        logs = sorted((handoffs / "logs").glob("*.log"))
        self.assertEqual(len(logs), len(entries))
        self.assertIn("--- STDOUT ---", logs[0].read_text(encoding="utf-8"))
        state = self.state("add-clear-command")
        self.assertEqual(state["status"], "done")
        self.assertEqual(state["next"], "done")
        self.assertEqual(state["round"], 1)
        self.assertEqual(state["last_completed"], "report-pass")
        self.assertEqual(len(state["history"]), len(entries))
        self.assertEqual(
            [(h["role"], h["platform"], h["model"]) for h in state["history"]],
            [
                ("orchestrator", "claude-code", "opus"),
                ("eval-writer", "openai-codex", "inherit"),
                ("worker", "cursor", "cursor-fast"),
                ("verifier", "google-antigravity", "gemini-3.1-pro-high"),
                ("judge", "claude-code", "opus"),
                ("learner", "claude-code", "haiku"),
                ("orchestrator", "claude-code", "opus"),
            ],
        )

    def test_verifier_fail_then_rework_pass(self) -> None:
        self.write_config(MIXED_ROLES)
        rc, out, err = self.run_runner(
            "--request", "Add a clear command",
            "--task-id", "verify-rework",
            scenario={"verifier": ["FAIL", "PASS"], "judge": ["PASS"]},
        )
        self.assertEqual(rc, 0, out + err)
        self.assertEqual(
            self.steps(),
            [
                "orchestrator-plan",
                "eval-writer",
                "worker-1",
                "verifier",
                "worker-2",
                "verifier",
                "judge",
                "learner-pass",
                "report-pass",
            ],
        )
        entries = self.log_entries()
        rework = self.by_step(entries, "worker-2")[0]
        self.assertIn("rework for round 2", rework["prompt"])
        self.assertIn("Failure evidence (verifier.md, round 1)", rework["prompt"])
        self.assertIn("simulated verifier note for round 1", rework["prompt"])
        self.assertIn("worker-2 (rework for round 2)", rework["prompt"])
        # Judge only runs after verifier PASS (round 2).
        judge = self.by_step(entries, "judge")[0]
        self.assertEqual(judge["round"], 2)
        self.assertIn("verifier returned PASS for round 2", judge["prompt"])
        self.assertIn("Round: 2 of 2", judge["prompt"])
        # Both verifier rounds are preserved; the latest verdict wins.
        verifier_text = self.handoff("verify-rework", "verifier.md")
        self.assertIn("## Round 1", verifier_text)
        self.assertIn("## Verdict: FAIL", verifier_text)
        self.assertIn("## Round 2", verifier_text)
        self.assertIn("## Verdict: PASS", verifier_text)
        self.assertEqual(
            self.handoff("verify-rework", "round.txt"), "2\n"
        )
        self.assertIn("initial", self.handoff("verify-rework", "worker-1.md"))
        self.assertIn("rework", self.handoff("verify-rework", "worker-2.md"))
        state = self.state("verify-rework")
        self.assertEqual(state["status"], "done")
        self.assertEqual(state["round"], 2)
        self.assertEqual(state["last_failure"]["source"], "verifier")
        self.assertEqual(state["last_failure"]["round"], 1)

    def test_judge_fail_then_rework_pass(self) -> None:
        self.write_config(MIXED_ROLES)
        rc, out, err = self.run_runner(
            "--request", "Add a clear command",
            "--task-id", "judge-rework",
            scenario={"verifier": ["PASS", "PASS"], "judge": ["FAIL", "PASS"]},
        )
        self.assertEqual(rc, 0, out + err)
        self.assertEqual(
            self.steps(),
            [
                "orchestrator-plan",
                "eval-writer",
                "worker-1",
                "verifier",
                "judge",
                "worker-2",
                "verifier",
                "judge",
                "learner-pass",
                "report-pass",
            ],
        )
        entries = self.log_entries()
        rework = self.by_step(entries, "worker-2")[0]
        self.assertIn("Failure evidence (judge.md, round 1)", rework["prompt"])
        self.assertIn("simulated judge note for round 1", rework["prompt"])
        judge_text = self.handoff("judge-rework", "judge.md")
        self.assertIn("## Overall: FAIL", judge_text)
        self.assertIn("## Overall: PASS", judge_text)
        self.assertEqual(self.handoff("judge-rework", "round.txt"), "2\n")
        state = self.state("judge-rework")
        self.assertEqual(state["last_failure"]["source"], "judge")
        self.assertEqual(state["round"], 2)

    def test_stops_after_max_rounds_without_pass(self) -> None:
        self.write_config(MIXED_ROLES)
        rc, out, err = self.run_runner(
            "--request", "Never passes",
            "--task-id", "never-passes",
            scenario={"verifier": ["FAIL"]},
        )
        self.assertEqual(rc, 3, out + err)
        self.assertEqual(
            self.steps(),
            [
                "orchestrator-plan",
                "eval-writer",
                "worker-1",
                "verifier",
                "worker-2",
                "verifier",
                "learner-stop",
                "report-stop",
            ],
        )
        self.assertNotIn("judge", self.steps())
        self.assertIn("STOPPED after 2 failed round(s) without PASS", out)
        self.assertIn("Not done", out)
        self.assertEqual(self.handoff("never-passes", "round.txt"), "2\n")
        report = self.handoff("never-passes", "report.md")
        self.assertIn("NOT DONE", report)
        learner_prompt = self.by_step(self.log_entries(), "learner-stop")[0]["prompt"]
        self.assertIn("STOPPED after 2 failed round(s)", learner_prompt)
        report_prompt = self.by_step(self.log_entries(), "report-stop")[0]["prompt"]
        self.assertIn("NOT DONE", report_prompt)
        state = self.state("never-passes")
        self.assertEqual(state["status"], "max_rounds")
        self.assertEqual(state["next"], "done")
        self.assertEqual(state["round"], 2)
        # Resuming a stopped task does not run anything and reports exit 3.
        count = len(self.log_entries())
        rc, out, err = self.run_runner("--task-id", "never-passes", "--resume")
        self.assertEqual(rc, 3)
        self.assertEqual(len(self.log_entries()), count)
        self.assertIn("already stopped", out)

    def test_judge_fails_all_rounds_stops(self) -> None:
        self.write_config(MIXED_ROLES)
        rc, out, err = self.run_runner(
            "--request", "Judge always fails",
            "--task-id", "judge-fails",
            scenario={"verifier": ["PASS"], "judge": ["FAIL"]},
        )
        self.assertEqual(rc, 3, out + err)
        steps = self.steps()
        self.assertEqual(steps.count("verifier"), 2)
        self.assertEqual(steps.count("judge"), 2)
        self.assertEqual(steps.count("learner-stop"), 1)
        self.assertEqual(steps.count("report-stop"), 1)
        self.assertEqual(steps[-2:], ["learner-stop", "report-stop"])
        self.assertIn("NOT DONE", self.handoff("judge-fails", "report.md"))

    def test_max_rounds_override(self) -> None:
        self.write_config(MIXED_ROLES)
        rc, out, err = self.run_runner(
            "--request", "One round only",
            "--task-id", "one-round",
            "--max-rounds", "1",
            scenario={"verifier": ["FAIL"]},
        )
        self.assertEqual(rc, 3, out + err)
        self.assertEqual(
            self.steps(),
            [
                "orchestrator-plan",
                "eval-writer",
                "worker-1",
                "verifier",
                "learner-stop",
                "report-stop",
            ],
        )
        self.assertEqual(self.handoff("one-round", "round.txt"), "1\n")

    def test_quota_interruption_appends_note_and_resume_continues(self) -> None:
        self.write_config(MIXED_ROLES)
        rc, out, err = self.run_runner(
            "--request", "Add a clear command",
            "--task-id", "quota-task",
            scenario={"fail": {"verifier": {"mode": "quota", "times": 1}}},
        )
        self.assertEqual(rc, 2, out + err)
        self.assertEqual(
            self.steps(),
            ["orchestrator-plan", "eval-writer", "worker-1", "verifier"],
        )
        self.assertIn("quota", err.lower())
        self.assertIn("--resume", err)
        verifier_text = self.handoff("quota-task", "verifier.md")
        self.assertIn("## Interrupted", verifier_text)
        self.assertIn("Next role on resume: verifier", verifier_text)
        self.assertIn("Last completed step: worker-1", verifier_text)
        self.assertIn("quota/rate limit detected", verifier_text)
        self.assertEqual(self.handoff("quota-task", "round.txt"), "1\n")
        state = self.state("quota-task")
        self.assertEqual(state["status"], "interrupted")
        self.assertEqual(state["next"], "verifier")
        self.assertEqual(state["round"], 1)
        self.assertTrue(state["history"][-1]["quota_or_rate_limit"])
        self.assertNotEqual(state["history"][-1]["exit_code"], 0)

        # Resume: only the failed role (and later roles) run again.
        rc, out, err = self.run_runner("--task-id", "quota-task", "--resume")
        self.assertEqual(rc, 0, out + err)
        self.assertEqual(
            self.steps(),
            [
                "orchestrator-plan",
                "eval-writer",
                "worker-1",
                "verifier",
                "verifier",
                "judge",
                "learner-pass",
                "report-pass",
            ],
        )
        verifier_text = self.handoff("quota-task", "verifier.md")
        self.assertIn("## Interrupted", verifier_text)
        self.assertIn("## Verdict: PASS", verifier_text)
        state = self.state("quota-task")
        self.assertEqual(state["status"], "done")
        self.assertEqual(state["next"], "done")
        # History carries the failed attempt and the resumed run.
        self.assertEqual(state["history"][3]["exit_code"], 1)
        self.assertEqual(state["history"][4]["exit_code"], 0)
        # Resuming a finished task is a no-op.
        count = len(self.log_entries())
        rc, out, err = self.run_runner("--task-id", "quota-task", "--resume")
        self.assertEqual(rc, 0)
        self.assertEqual(len(self.log_entries()), count)
        self.assertIn("already done", out)

    def test_worker_failure_interrupts_and_resume_reruns_that_worker(self) -> None:
        self.write_config(MIXED_ROLES)
        rc, out, err = self.run_runner(
            "--request", "Worker failure",
            "--task-id", "worker-fail",
            scenario={"fail": {"worker-1": {"mode": "error", "times": 1}}},
        )
        self.assertEqual(rc, 2, out + err)
        self.assertEqual(self.steps(), ["orchestrator-plan", "eval-writer", "worker-1"])
        state = self.state("worker-fail")
        self.assertEqual(state["status"], "interrupted")
        self.assertEqual(state["next"], "workers")
        self.assertEqual(state["pending_workers"], [{"index": 1, "task_index": 0}])
        self.assertIn("## Interrupted", self.handoff("worker-fail", "worker-1.md"))
        self.assertIn(
            "Next role on resume: worker-1",
            self.handoff("worker-fail", "worker-1.md"),
        )

        rc, out, err = self.run_runner("--task-id", "worker-fail", "--resume")
        self.assertEqual(rc, 0, out + err)
        self.assertEqual(
            self.steps(),
            [
                "orchestrator-plan",
                "eval-writer",
                "worker-1",
                "worker-1",
                "verifier",
                "judge",
                "learner-pass",
                "report-pass",
            ],
        )
        self.assertEqual(self.state("worker-fail")["status"], "done")

    def test_resume_after_quota_during_rework_worker(self) -> None:
        self.write_config(MIXED_ROLES)
        rc, out, err = self.run_runner(
            "--request", "Rework quota",
            "--task-id", "rework-quota",
            scenario={
                "verifier": ["FAIL", "PASS"],
                "fail": {"worker-2": {"mode": "quota", "times": 1}},
            },
        )
        self.assertEqual(rc, 2, out + err)
        state = self.state("rework-quota")
        self.assertEqual(state["next"], "workers")
        self.assertEqual(state["round"], 2)
        self.assertEqual(state["last_failure"]["source"], "verifier")
        note = self.handoff("rework-quota", "worker-2.md")
        self.assertIn("Pending FAIL evidence: verifier.md (round 1)", note)
        self.assertIn("Next role on resume: worker-2 (rework)", note)

        rc, out, err = self.run_runner("--task-id", "rework-quota", "--resume")
        self.assertEqual(rc, 0, out + err)
        self.assertEqual(
            self.steps(),
            [
                "orchestrator-plan",
                "eval-writer",
                "worker-1",
                "verifier",
                "worker-2",
                "worker-2",
                "verifier",
                "judge",
                "learner-pass",
                "report-pass",
            ],
        )

    def test_timeout_interrupts_and_resume_continues(self) -> None:
        self.write_config(MIXED_ROLES, timeout_seconds=1)
        rc, out, err = self.run_runner(
            "--request", "Timeout test",
            "--task-id", "timeout-task",
            scenario={"fail": {"worker-1": {"mode": "sleep", "times": 1}}},
        )
        self.assertEqual(rc, 2, out + err)
        self.assertIn("timed out after 1s", err)
        note = self.handoff("timeout-task", "worker-1.md")
        self.assertIn("## Interrupted", note)
        self.assertIn("timed out after 1s", note)
        state = self.state("timeout-task")
        self.assertTrue(state["history"][-1]["timed_out"])
        self.assertEqual(state["next"], "workers")

        rc, out, err = self.run_runner("--task-id", "timeout-task", "--resume")
        self.assertEqual(rc, 0, out + err)

    def test_placeholder_verdict_is_protocol_error_then_resume(self) -> None:
        self.write_config(MIXED_ROLES)
        rc, out, err = self.run_runner(
            "--request", "Placeholder verdict",
            "--task-id", "placeholder",
            scenario={"omit_verdict": True},
        )
        self.assertEqual(rc, 1)
        self.assertIn("no unambiguous 'Verdict: PASS' or 'Verdict: FAIL'", err)
        self.assertEqual(
            self.steps(),
            ["orchestrator-plan", "eval-writer", "worker-1", "verifier"],
        )
        state = self.state("placeholder")
        self.assertEqual(state["status"], "error")
        self.assertEqual(state["next"], "verifier")
        self.assertIn("PASS | FAIL", self.handoff("placeholder", "verifier.md"))

        # Fixed on resume: the old placeholder must not count; the new PASS does.
        rc, out, err = self.run_runner("--task-id", "placeholder", "--resume")
        self.assertEqual(rc, 0, out + err)
        self.assertIn("## Verdict: PASS", self.handoff("placeholder", "verifier.md"))
        self.assertEqual(self.state("placeholder")["status"], "done")

    def test_overlapping_scopes_are_rejected_before_any_worker(self) -> None:
        self.write_config(MIXED_ROLES)
        plan = {
            "tasks": [
                {"id": "T1", "title": "A", "files": ["src"]},
                {"id": "T2", "title": "B", "files": ["src/app.py"]},
            ]
        }
        rc, out, err = self.run_runner(
            "--request", "Overlap",
            "--task-id", "overlap",
            scenario={"plan": plan},
        )
        self.assertEqual(rc, 1)
        self.assertIn("Non-overlapping file scopes are required", err)
        self.assertEqual(self.steps(), ["orchestrator-plan"])
        state = self.state("overlap")
        self.assertEqual(state["status"], "error")
        self.assertEqual(state["next"], "orchestrator-plan")

    def test_more_than_three_tasks_rejected(self) -> None:
        self.write_config(MIXED_ROLES)
        plan = {
            "tasks": [
                {"id": f"T{i}", "title": f"Task {i}", "files": [f"src/f{i}.py"]}
                for i in range(1, 5)
            ]
        }
        rc, out, err = self.run_runner(
            "--request", "Too many", "--task-id", "too-many", scenario={"plan": plan}
        )
        self.assertEqual(rc, 1)
        self.assertIn("at most 3 workers", err)
        self.assertEqual(self.steps(), ["orchestrator-plan"])

    def test_three_tasks_dispatch_three_workers_with_scopes(self) -> None:
        self.write_config(MIXED_ROLES)
        plan = {
            "tasks": [
                {
                    "id": "T1",
                    "title": "Alpha",
                    "files": ["src/a.py"],
                    "instructions": "Implement alpha.",
                },
                {
                    "id": "T2",
                    "title": "Beta",
                    "files": ["src/b.py"],
                    "instructions": "Implement beta.",
                },
                {
                    "id": "T3",
                    "title": "Docs",
                    "files": ["docs/"],
                    "instructions": "Document it.",
                },
            ]
        }
        rc, out, err = self.run_runner(
            "--request", "Three tasks", "--task-id", "three-tasks", scenario={"plan": plan}
        )
        self.assertEqual(rc, 0, out + err)
        self.assertEqual(
            self.steps(),
            [
                "orchestrator-plan",
                "eval-writer",
                "worker-1",
                "worker-2",
                "worker-3",
                "verifier",
                "judge",
                "learner-pass",
                "report-pass",
            ],
        )
        entries = self.log_entries()
        by_step = {e["step"]: e for e in entries}
        self.assertIn("Implement task T1: Alpha", by_step["worker-1"]["prompt"])
        self.assertIn("`src/a.py`", by_step["worker-1"]["prompt"])
        self.assertIn("Implement task T2: Beta", by_step["worker-2"]["prompt"])
        self.assertIn("`src/b.py`", by_step["worker-2"]["prompt"])
        self.assertIn("Implement task T3: Docs", by_step["worker-3"]["prompt"])
        self.assertIn("`docs/`", by_step["worker-3"]["prompt"])
        for name in ("worker-1.md", "worker-2.md", "worker-3.md"):
            self.assertTrue(self.handoff_path("three-tasks", name).exists())

    def test_missing_plan_json_falls_back_to_single_worker(self) -> None:
        self.write_config(MIXED_ROLES)
        rc, out, err = self.run_runner(
            "--request", "No plan json",
            "--task-id", "no-plan-json",
            scenario={"write_plan_json": False},
        )
        self.assertEqual(rc, 0, out + err)
        self.assertEqual(
            self.steps(),
            [
                "orchestrator-plan",
                "eval-writer",
                "worker-1",
                "verifier",
                "judge",
                "learner-pass",
                "report-pass",
            ],
        )
        worker_prompt = self.by_step(self.log_entries(), "worker-1")[0]["prompt"]
        self.assertIn("Implement the plan in plan.md", worker_prompt)
        self.assertIn("not specified in plan.json", worker_prompt)
        state = self.state("no-plan-json")
        self.assertTrue(state["plan_tasks"][0]["fallback"])

    def test_auto_task_id_and_collision(self) -> None:
        self.write_config(MIXED_ROLES)
        rc, out, err = self.run_runner("--request", "Fix the Login Bug!")
        self.assertEqual(rc, 0, out + err)
        self.assertTrue(
            (self.repo / ".maw" / "handoffs" / "fix-the-login-bug" / "state.json").exists()
        )
        rc, out, err = self.run_runner("--request", "Fix the Login Bug!")
        self.assertEqual(rc, 0, out + err)
        self.assertTrue(
            (self.repo / ".maw" / "handoffs" / "fix-the-login-bug-2" / "state.json").exists()
        )

    def test_argument_validation(self) -> None:
        self.write_config(MIXED_ROLES)
        rc, out, err = self.run_runner("--resume")
        self.assertEqual(rc, 1)
        self.assertIn("--resume requires --task-id", err)
        rc, out, err = self.run_runner("--resume", "--task-id", "missing")
        self.assertEqual(rc, 1)
        self.assertIn("not found", err)
        rc, out, err = self.run_runner("--request", " ")
        self.assertEqual(rc, 1)
        self.assertIn("needs --request", err)
        request_file = self.root / "request.md"
        request_file.write_text("From file request\n", encoding="utf-8")
        rc, out, err = self.run_runner(
            "--request", "inline", "--request-file", str(request_file)
        )
        self.assertEqual(rc, 1)
        self.assertIn("not both", err)
        rc, out, err = self.run_runner(
            "--request", "From file",
            "--task-id", "from-file",
            "--resume",
        )
        self.assertEqual(rc, 1)

    def test_request_file_and_existing_task_folder(self) -> None:
        self.write_config(MIXED_ROLES)
        request_file = self.root / "task.md"
        request_file.write_text("Build from a request file\n", encoding="utf-8")
        rc, out, err = self.run_runner(
            "--request-file", str(request_file), "--task-id", "from-file"
        )
        self.assertEqual(rc, 0, out + err)
        self.assertIn(
            "Build from a request file",
            self.handoff("from-file", "request.md"),
        )
        rc, out, err = self.run_runner(
            "--request", "Duplicate", "--task-id", "from-file"
        )
        self.assertEqual(rc, 1)
        self.assertIn("already exists", err)
        self.assertIn("--resume --task-id from-file", err)

    def test_missing_cli_is_config_error_not_loop_failure(self) -> None:
        self.write_config(
            MIXED_ROLES,
            platform_overrides={"cursor": "definitely-not-a-real-cli-xyz-123"},
        )
        rc, out, err = self.run_runner(
            "--request", "Missing cli", "--task-id", "missing-cli"
        )
        self.assertEqual(rc, 1)
        self.assertIn("not found", err.lower())
        self.assertIn("runner.platforms.cursor.command", err)
        self.assertEqual(self.steps(), ["orchestrator-plan", "eval-writer"])
        state = self.state("missing-cli")
        self.assertEqual(state["status"], "error")
        self.assertEqual(state["next"], "workers")

    def test_resume_uses_state_platform_override(self) -> None:
        # Run with --platform claude-code, interrupt, then resume without the
        # flag: the stored override must be honored.
        self.write_config(
            {
                "orchestrator": ("cursor", "cursor-fast"),
                "eval-writer": ("cursor", "cursor-fast"),
                "worker": ("cursor", "cursor-fast"),
                "verifier": ("cursor", "cursor-fast"),
                "judge": ("cursor", "cursor-fast"),
                "learner": ("cursor", "cursor-fast"),
            }
        )
        rc, out, err = self.run_runner(
            "--platform", "claude-code",
            "--request", "Override resume",
            "--task-id", "override-resume",
            scenario={"fail": {"judge": {"mode": "quota", "times": 1}}},
        )
        self.assertEqual(rc, 2, out + err)
        self.assertTrue(all(e["platform"] == "claude-code" for e in self.log_entries()))
        # Role model was configured for cursor, so the claude-code override
        # must use inherit instead of leaking the cursor model ID.
        self.assertTrue(all(self.model_arg(e) is None for e in self.log_entries()))

        rc, out, err = self.run_runner("--task-id", "override-resume", "--resume")
        self.assertEqual(rc, 0, out + err)
        self.assertTrue(all(e["platform"] == "claude-code" for e in self.log_entries()))

    def test_full_loop_opencode_only_with_different_models_per_role(self) -> None:
        # Local testing with OpenCode: every role runs through `opencode run`,
        # with a different model selector (or inherit) per role.
        roles = {
            "orchestrator": ("opencode", "provider/model-a#high"),
            "eval-writer": ("opencode", "provider/model-b"),
            "worker": ("opencode", "inherit"),
            "verifier": ("opencode", "inherit"),
            "judge": ("opencode", "provider/model-c#high"),
            "learner": ("opencode", "provider/model-a"),
        }
        self.write_config(roles)

        rc, out, err = self.run_runner("--dry-run")
        self.assertEqual(rc, 0, err)
        self.assertEqual(out.count("platform=opencode"), len(RUNNER.ROLES))
        self.assertIn("model=provider/model-a#high", out)
        self.assertIn("model=provider/model-c#high", out)
        self.assertIn("fake_cli.py opencode", out)

        rc, out, err = self.run_runner(
            "--request", "Runs on OpenCode only", "--task-id", "opencode-only"
        )
        self.assertEqual(rc, 0, out + err)
        entries = self.log_entries()
        self.assertEqual(len(entries), 7)
        self.assertTrue(all(e["platform"] == "opencode" for e in entries))
        by_step = {e["step"]: e for e in entries}
        self.assertEqual(
            self.model_arg(by_step["orchestrator-plan"]), "provider/model-a#high"
        )
        self.assertEqual(self.model_arg(by_step["eval-writer"]), "provider/model-b")
        self.assertIsNone(self.model_arg(by_step["worker-1"]))
        self.assertIsNone(self.model_arg(by_step["verifier"]))
        self.assertEqual(self.model_arg(by_step["judge"]), "provider/model-c#high")
        self.assertEqual(self.model_arg(by_step["learner-pass"]), "provider/model-a")
        self.assertEqual(self.model_arg(by_step["report-pass"]), "provider/model-a#high")
        for entry in entries:
            self.assertEqual(entry["argv"][:3], ["run", "--auto", "--archived"])
            self.assertIn("Runner rules (host-independent mode)", entry["prompt"])
        self.assertEqual(self.state("opencode-only")["status"], "done")
        self.assertIn("DONE", self.handoff("opencode-only", "report.md"))

    def test_full_loop_opencode_free_models_per_role(self) -> None:
        # Distinct free OpenCode models at every level (no inherit): the
        # host-independent runner must dispatch each role's configured model.
        free_models = {
            "orchestrator": "opencode/deepseek-v4.1-flash-free",
            "eval-writer": "opencode/flint-v1.1-free",
            "worker": "opencode/mimo-v2.6-flash-free",
            "verifier": "opencode/nemotron-3.5-lightning-free",
            "judge": "opencode/iceman-free",
            "learner": "opencode/muse-ember-1.1-free",
        }
        roles = {role: ("opencode", model) for role, model in free_models.items()}
        self.write_config(roles)

        rc, out, err = self.run_runner("--dry-run")
        self.assertEqual(rc, 0, err)
        self.assertEqual(out.count("platform=opencode"), len(RUNNER.ROLES))
        for model in free_models.values():
            self.assertIn(f"model={model}", out)

        rc, out, err = self.run_runner(
            "--request",
            "Runs free OpenCode models at every level",
            "--task-id",
            "opencode-free-models",
        )
        self.assertEqual(rc, 0, out + err)
        entries = self.log_entries()
        self.assertEqual(len(entries), 7)
        self.assertTrue(all(e["platform"] == "opencode" for e in entries))
        self.assertTrue(
            all(e["argv"][:3] == ["run", "--auto", "--archived"] for e in entries)
        )
        by_step = {e["step"]: e for e in entries}
        self.assertEqual(
            self.model_arg(by_step["orchestrator-plan"]), free_models["orchestrator"]
        )
        self.assertEqual(
            self.model_arg(by_step["eval-writer"]), free_models["eval-writer"]
        )
        self.assertEqual(self.model_arg(by_step["worker-1"]), free_models["worker"])
        self.assertEqual(self.model_arg(by_step["verifier"]), free_models["verifier"])
        self.assertEqual(self.model_arg(by_step["judge"]), free_models["judge"])
        self.assertEqual(
            self.model_arg(by_step["learner-pass"]), free_models["learner"]
        )
        self.assertEqual(
            self.model_arg(by_step["report-pass"]), free_models["orchestrator"]
        )
        self.assertEqual(self.state("opencode-free-models")["status"], "done")
        self.assertIn("DONE", self.handoff("opencode-free-models", "report.md"))

    def test_cli_subprocess_entrypoint(self) -> None:
        # One test launches runner/run.py the way docs tell users to.
        self.write_config(MIXED_ROLES)
        env = os.environ.copy()
        env["MAW_FAKE_LOG"] = str(self.log_path)
        env["MAW_FAKE_SCENARIO"] = str(self.root / "no-scenario.json")
        proc = subprocess.run(
            [
                sys.executable,
                str(ROOT / "runner" / "run.py"),
                "--target",
                str(self.repo),
                "--request",
                "Subprocess run",
                "--task-id",
                "subprocess-run",
            ],
            cwd=str(ROOT),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("DONE: verifier PASS + judge PASS", proc.stdout)
        self.assertEqual(
            self.steps()[-1], "report-pass"
        )


if __name__ == "__main__":
    unittest.main()
