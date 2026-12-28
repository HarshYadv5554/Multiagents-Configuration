#!/usr/bin/env python3
"""Host-independent multi-agent workflow runner.

Runs the loop in ``core/loop.md`` without depending on any host agent's native
subagents. Each role is a fresh headless CLI process on the platform assigned
to it in ``config/models.yaml``, using the model configured for that role on
that platform.

Usage::

    python runner/run.py --request "Add rate limiting to the login endpoint"
    python runner/run.py --task-id add-rate-limit --resume
    python runner/run.py --dry-run

Exit codes: ``0`` done (verifier PASS + judge PASS + learner + report),
``1`` config/protocol error, ``2`` interrupted (quota/rate limit, CLI failure,
or timeout; resume with ``--resume``), ``3`` stopped after the maximum failed
rounds without PASS (learner and report ran; the human decides next).

Python 3.10+, standard library only.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

ROLES = (
    "orchestrator",
    "eval-writer",
    "worker",
    "verifier",
    "judge",
    "learner",
)
READONLY_ROLES = frozenset({"verifier", "judge"})
PLATFORMS = (
    "cursor",
    "claude-code",
    "openai-codex",
    "google-antigravity",
    "opencode",
)
DEFAULT_COMMANDS = {
    "cursor": "cursor-agent",
    "claude-code": "claude",
    "openai-codex": "codex",
    "google-antigravity": "agy",
    "opencode": "opencode",
}
DEFAULT_TIMEOUT_SECONDS = 1800
MAX_WORKERS_PER_ROUND = 3
MAX_ROUNDS_CAP = 3
STATE_VERSION = 1

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_INTERRUPTED = 2
EXIT_MAX_ROUNDS = 3

# Tools pre-approved for Claude Code headless runs. This mirrors the allowlists
# in the generated .claude/agents/*.md files.
CLAUDE_TOOLS_READONLY = "Read,Grep,Glob,Bash"
CLAUDE_TOOLS_LEARNER = "Read,Grep,Glob,Edit,Write"
CLAUDE_TOOLS_ORCHESTRATOR = "Read,Grep,Glob,Write,Edit"
CLAUDE_TOOLS_DEFAULT = "Read,Grep,Glob,Write,Edit,Bash"

QUOTA_PATTERN = re.compile(
    r"rate[ _-]?limit|quota|usage limit|limit reached|too many requests|\b429\b|"
    r"resource[_ ]exhausted|insufficient[ _](quota|credit|balance|funds)|"
    r"out of credits|credit balance|billing|exceeded your|plan limit|"
    r"payment required|\b402\b",
    re.IGNORECASE,
)

# `PASS | FAIL` (an unfilled template) must NOT parse as PASS, hence (?!\s*\|).
# Accepts `Verdict: PASS`, `## Verdict: **PASS**`, `**Verdict:** PASS`, etc.
_VERDICT_BODY = (
    r"^\s*(?:#{1,6}\s*)?\*{0,2}\s*LABEL\s*"
    r"(?::\s*\*{0,2}|\*{0,2}\s*:\s*\*{0,2})\s*(?:\*{0,2})\s*"
    r"(PASS|FAIL)\b(?!\s*\|)"
)
VERIFIER_VERDICT_RE = re.compile(
    _VERDICT_BODY.replace("LABEL", "Verdict"), flags=re.IGNORECASE | re.MULTILINE
)
JUDGE_VERDICT_RE = re.compile(
    _VERDICT_BODY.replace("LABEL", "Overall"), flags=re.IGNORECASE | re.MULTILINE
)


class RunnerError(Exception):
    """Configuration or protocol error (exit code 1)."""


class StepInterrupted(Exception):
    """A role process failed, timed out, or was interrupted (exit code 2)."""

    def __init__(self, reason: str, *, quota: bool, label: str, platform: str, model: str):
        super().__init__(reason)
        self.reason = reason
        self.quota = quota
        self.label = label
        self.platform = platform
        self.model = model


def utcnow() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


# ---------------------------------------------------------------------------
# Config (minimal YAML subset parser, same dialect as adapters/_lib/common.py)
# ---------------------------------------------------------------------------


def _strip_inline_comment(value: str) -> str:
    value = value.strip()
    if not value:
        return value
    if value[0] in {'"', "'"}:
        quote = value[0]
        i = 1
        while i < len(value):
            if quote == '"' and value[i] == "\\":
                i += 2
                continue
            if value[i] == quote:
                return value[: i + 1]
            i += 1
        return value
    idx = value.find(" #")
    if idx >= 0:
        value = value[:idx].rstrip()
    return value


def _coerce(val: str) -> Any:
    if val.lower() in {"true", "false"}:
        return val.lower() == "true"
    if re.fullmatch(r"-?\d+", val):
        return int(val)
    if (val.startswith('"') and val.endswith('"')) or (
        val.startswith("'") and val.endswith("'")
    ):
        return val[1:-1]
    return val


def parse_simple_yaml(text: str) -> dict[str, Any]:
    """Minimal YAML subset parser for models.yaml (no PyYAML dependency)."""
    root: dict[str, Any] = {}
    stack: list[tuple[int, dict[str, Any]]] = [(-1, root)]
    for raw in text.splitlines():
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        indent = len(raw) - len(raw.lstrip(" "))
        line = raw.strip()
        while stack and indent <= stack[-1][0]:
            stack.pop()
        parent = stack[-1][1]
        if re.match(r"^[-\w]+:\s*$", line):
            key = line[:-1].strip()
            new: dict[str, Any] = {}
            parent[key] = new
            stack.append((indent, new))
            continue
        m = re.match(r"^([-\w]+):\s*(.*)$", line)
        if not m:
            continue
        key, val = m.group(1), _strip_inline_comment(m.group(2))
        if val == "":
            new = {}
            parent[key] = new
            stack.append((indent, new))
        else:
            parent[key] = _coerce(val)
    return root


def load_config(path: Path) -> dict[str, Any]:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise RunnerError(f"Cannot read config {path}: {exc}") from exc
    return parse_simple_yaml(text)


def resolve_config_path(target: Path, explicit: Path | None, package_root: Path) -> Path:
    if explicit is not None:
        path = explicit if explicit.is_absolute() else (Path.cwd() / explicit)
        path = path.resolve()
        if not path.exists():
            raise RunnerError(f"Config file not found: {path}")
        return path
    for candidate in (target / "config" / "models.yaml", package_root / "config" / "models.yaml"):
        if candidate.exists():
            return candidate
    raise RunnerError(
        "models.yaml not found. Pass --config or create config/models.yaml "
        "(run install/install.py to install the workflow)."
    )


def role_platform(config: dict[str, Any], role: str) -> str | None:
    roles = config.get("roles") or {}
    entry = roles.get(role) or {}
    if isinstance(entry, dict):
        value = entry.get("platform")
        if isinstance(value, (str, int, float)) and str(value).strip():
            return str(value).strip()
    return None


def role_model(config: dict[str, Any], role: str, platform: str | None = None) -> str:
    """Model for a role, matching adapters/_lib/common.py resolution.

    ``roles.<role>.models.<platform>`` wins, then ``roles.<role>.model`` (only
    when the role is not assigned to a different platform), then ``inherit``.
    """
    roles = config.get("roles") or {}
    entry = roles.get(role) or {}
    if isinstance(entry, dict):
        if platform:
            overrides = entry.get("models")
            if isinstance(overrides, dict):
                value = overrides.get(platform)
                if value is not None and str(value).strip() != "":
                    return str(value).strip()
            assigned = entry.get("platform")
            if isinstance(assigned, (str, int, float)) and str(assigned).strip():
                if str(assigned).strip() != platform:
                    return "inherit"
        value = entry.get("model")
        if isinstance(value, (str, int, float)):
            return str(value).strip() or "inherit"
        return "inherit"
    return "inherit"


def load_settings(config: dict[str, Any], max_rounds_arg: int | None = None) -> dict[str, Any]:
    runner = config.get("runner") if isinstance(config.get("runner"), dict) else {}
    raw_max = max_rounds_arg if max_rounds_arg is not None else runner.get("max_rounds", 3)
    try:
        max_rounds = int(raw_max)
    except (TypeError, ValueError) as exc:
        raise RunnerError(f"runner.max_rounds must be an integer, got {raw_max!r}") from exc
    if max_rounds < 1:
        raise RunnerError("runner.max_rounds must be at least 1")
    max_rounds = min(max_rounds, MAX_ROUNDS_CAP)

    raw_timeout = runner.get("timeout_seconds", DEFAULT_TIMEOUT_SECONDS)
    try:
        timeout = int(raw_timeout)
    except (TypeError, ValueError) as exc:
        raise RunnerError(
            f"runner.timeout_seconds must be an integer, got {raw_timeout!r}"
        ) from exc
    if timeout <= 0:
        raise RunnerError("runner.timeout_seconds must be positive")

    default_platform = runner.get("default_platform")
    if default_platform is not None:
        default_platform = str(default_platform).strip() or None
    return {
        "max_rounds": max_rounds,
        "timeout_seconds": timeout,
        "default_platform": default_platform,
    }


def _split_args(raw: Any, what: str) -> list[str]:
    if raw is None:
        return []
    if isinstance(raw, list):
        return [str(x) for x in raw]
    text = str(raw).strip()
    if not text:
        return []
    try:
        return shlex.split(text, posix=True)
    except ValueError as exc:
        raise RunnerError(f"{what} is not valid shell quoting: {exc}") from exc


def platform_options(
    config: dict[str, Any], platform: str
) -> tuple[str, list[str], list[str]]:
    """Return ``(executable, command_prefix_args, extra_args)`` for a platform.

    ``runner.platforms.<id>.command`` is the executable, optionally followed by
    fixed arguments (e.g. ``"npx -y some-cli"`` or a Python script launcher);
    ``extra_args`` are appended after the runner's own platform flags.
    """
    runner = config.get("runner") if isinstance(config.get("runner"), dict) else {}
    platforms = runner.get("platforms")
    opts = platforms.get(platform) if isinstance(platforms, dict) else None
    opts = opts if isinstance(opts, dict) else {}
    raw_command = opts.get("command")
    if raw_command is None or not str(raw_command).strip():
        raw_command = DEFAULT_COMMANDS[platform]
    parts = _split_args(raw_command, f"runner.platforms.{platform}.command")
    if not parts:
        raise RunnerError(
            f"runner.platforms.{platform}.command is empty; set an executable or leave it unset"
        )
    extra = _split_args(opts.get("extra_args"), f"runner.platforms.{platform}.extra_args")
    return parts[0], parts[1:], extra


def claude_allowed_tools(role: str) -> str:
    if role in READONLY_ROLES:
        return CLAUDE_TOOLS_READONLY
    if role == "learner":
        return CLAUDE_TOOLS_LEARNER
    if role == "orchestrator":
        return CLAUDE_TOOLS_ORCHESTRATOR
    return CLAUDE_TOOLS_DEFAULT


def build_invocation(
    platform: str,
    role: str,
    model: str,
    prompt: str,
    *,
    config: dict[str, Any],
    timeout_seconds: int,
) -> tuple[list[str], str | None]:
    """Return ``(argv, stdin_text)`` for one headless role process."""
    if platform not in PLATFORMS:
        raise RunnerError(
            f"Unknown platform {platform!r}. Valid platforms: {', '.join(PLATFORMS)}"
        )
    command, command_args, extra = platform_options(config, platform)
    model = (model or "inherit").strip()
    use_model = bool(model) and model.lower() != "inherit"

    if platform == "claude-code":
        # Prompt goes on stdin to stay well under Windows argv limits.
        argv = [command, *command_args, "-p", "--output-format", "text"]
        if use_model:
            argv += ["--model", model]
        argv += extra
        # Variadic option kept last.
        argv += ["--allowedTools", claude_allowed_tools(role)]
        return argv, prompt

    if platform == "openai-codex":
        sandbox = "read-only" if role in READONLY_ROLES else "workspace-write"
        argv = [
            command,
            *command_args,
            "exec",
            "-",
            "--skip-git-repo-check",
            "-s",
            sandbox,
            "-c",
            'approval_policy="never"',
        ]
        if use_model:
            argv += ["--model", model]
        argv += extra
        return argv, prompt

    if platform == "google-antigravity":
        argv = [command, *command_args]
        if use_model:
            argv += ["--model", model]
        argv += ["--print-timeout", f"{timeout_seconds}s"]
        argv += extra
        argv += ["-p", prompt]
        return argv, None

    if platform == "cursor":
        argv = [
            command,
            *command_args,
            "-p",
            "--force",
            "--trust",
            "--output-format",
            "text",
        ]
        if use_model:
            argv += ["--model", model]
        argv += extra
        argv += [prompt]
        return argv, None

    if platform == "opencode":
        # OpenCode V2: `opencode run` reads the message from stdin when no
        # positional message is given, so the prompt goes on stdin (no argv
        # limits, no Windows .cmd shim newline mangling). `--auto` approves
        # permissions that are not explicitly denied (non-interactive needs
        # this); `--archived` keeps scripted sessions out of the session list.
        argv = [command, *command_args, "run", "--auto", "--archived"]
        if use_model:
            argv += ["--model", model]
        argv += extra
        return argv, prompt

    raise RunnerError(f"Unsupported platform: {platform}")


def resolve_executable(command: str) -> str | None:
    """Find the executable for a configured command (handles .cmd on Windows)."""
    try:
        found = shutil.which(command)
    except OSError:
        found = None
    if found:
        return found
    return None


# ---------------------------------------------------------------------------
# Verdicts and plan validation
# ---------------------------------------------------------------------------


def last_verdict(text: str, pattern: re.Pattern[str]) -> str | None:
    matches = pattern.findall(text)
    return matches[-1].upper() if matches else None


def failure_excerpt(text: str, pattern: re.Pattern[str], limit: int = 4000) -> str:
    matches = list(pattern.finditer(text))
    start = matches[-1].start() if matches else 0
    chunk = text[start:].strip()
    if len(chunk) > limit:
        chunk = chunk[:limit].rstrip() + "\n...[truncated]"
    return chunk


def _scope_key(raw: str) -> str:
    key = raw.strip().replace("\\", "/")
    while key.startswith("./"):
        key = key[2:]
    key = key.rstrip("/")
    for suffix in ("/**", "/*", "*"):
        if key.endswith(suffix):
            key = key[: -len(suffix)].rstrip("/")
    key = re.sub(r"/+", "/", key)
    return key.casefold()


def _scopes_overlap(a: str, b: str) -> bool:
    if not a or not b or a == "." or b == ".":
        return True
    return a == b or a.startswith(b + "/") or b.startswith(a + "/")


def validate_plan_tasks(data: Any) -> list[dict[str, Any]]:
    if not isinstance(data, dict) or not isinstance(data.get("tasks"), list):
        raise RunnerError('plan.json must be a JSON object with a "tasks" list')
    raw_tasks = data["tasks"]
    if not raw_tasks:
        raise RunnerError("plan.json must contain at least one task")
    if len(raw_tasks) > MAX_WORKERS_PER_ROUND:
        raise RunnerError(
            f"plan.json has {len(raw_tasks)} tasks; at most {MAX_WORKERS_PER_ROUND} "
            "workers are allowed per round"
        )
    tasks: list[dict[str, Any]] = []
    for i, raw in enumerate(raw_tasks, 1):
        if not isinstance(raw, dict):
            raise RunnerError(f"plan.json task #{i} must be a JSON object")
        title = str(raw.get("title") or "").strip()
        instructions = str(raw.get("instructions") or "").strip()
        if not title and not instructions:
            raise RunnerError(f"plan.json task #{i} needs a non-empty 'title' or 'instructions'")
        files = raw.get("files", [])
        if isinstance(files, str):
            files = [files]
        if not isinstance(files, list) or not all(
            isinstance(f, str) and f.strip() for f in files
        ):
            raise RunnerError(f"plan.json task #{i} 'files' must be a list of paths")
        task_id = str(raw.get("id") or f"T{i}").strip() or f"T{i}"
        tasks.append(
            {
                "id": task_id,
                "title": title or instructions.splitlines()[0][:80],
                "instructions": instructions,
                "files": [f.strip().replace("\\", "/") for f in files],
            }
        )
    for i in range(len(tasks)):
        for j in range(i + 1, len(tasks)):
            for fa in tasks[i]["files"]:
                for fb in tasks[j]["files"]:
                    if _scopes_overlap(_scope_key(fa), _scope_key(fb)):
                        raise RunnerError(
                            "Non-overlapping file scopes are required: "
                            f"task {tasks[i]['id']} ({fa!r}) overlaps "
                            f"task {tasks[j]['id']} ({fb!r}). Update plan.json."
                        )
    return tasks


def load_plan_tasks(handoff_dir: Path) -> list[dict[str, Any]]:
    plan_json = handoff_dir / "plan.json"
    if not plan_json.exists():
        # Fall back to a single worker that follows plan.md.
        return [
            {
                "id": "T1",
                "title": "Implement the plan in plan.md",
                "instructions": "Follow the ordered tasks and file scopes in plan.md.",
                "files": [],
                "fallback": True,
            }
        ]
    try:
        data = json.loads(plan_json.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RunnerError(f"plan.json is not valid JSON ({plan_json}): {exc}") from exc
    return validate_plan_tasks(data)


# ---------------------------------------------------------------------------
# Prompts
# ---------------------------------------------------------------------------


def _quote(text: str) -> str:
    return "\n".join("> " + line if line else ">" for line in text.strip().splitlines())


class TaskRunner:
    def __init__(
        self,
        *,
        target: Path,
        package_root: Path,
        config: dict[str, Any],
        config_path: Path,
        state: dict[str, Any],
        handoffs: Path,
        platform_override: str | None,
        timeout: int,
    ) -> None:
        self.target = target
        self.package_root = package_root
        self.config = config
        self.config_path = config_path
        self.state = state
        self.handoffs = handoffs
        self.platform_override = platform_override
        self.timeout = timeout

    # -- assignments -------------------------------------------------------

    def assignment(self, role: str) -> tuple[str, str]:
        platform = self.platform_override or role_platform(self.config, role)
        if not platform:
            settings = load_settings(self.config)
            platform = settings["default_platform"]
        if not platform:
            raise RunnerError(
                f"No platform assigned to role '{role}'. Set roles.{role}.platform "
                "or runner.default_platform in config/models.yaml, or pass --platform."
            )
        if platform not in PLATFORMS:
            raise RunnerError(
                f"Unknown platform '{platform}' for role '{role}'. "
                f"Valid platforms: {', '.join(PLATFORMS)}"
            )
        return platform, role_model(self.config, role, platform)

    def validate_assignments(self) -> list[tuple[str, str, str]]:
        out: list[tuple[str, str, str]] = []
        for role in ROLES:
            platform, model = self.assignment(role)
            out.append((role, platform, model))
        return out

    # -- files -------------------------------------------------------------

    @property
    def task_id(self) -> str:
        return str(self.state["task_id"])

    def handoff_path(self, name: str) -> Path:
        return self.handoffs / name

    def read_handoff(self, name: str) -> str:
        path = self.handoff_path(name)
        if not path.exists():
            raise RunnerError(
                f"Expected handoff file is missing: {path}. The role did not write it."
            )
        return path.read_text(encoding="utf-8", errors="replace")

    def require_handoff(self, name: str, role_label: str) -> None:
        path = self.handoff_path(name)
        if not path.exists():
            raise RunnerError(
                f"{role_label} finished but did not write {path.relative_to(self.target)}. "
                "Fix the role run and retry with --resume."
            )

    def load_role_text(self, role: str) -> str:
        for base in (self.target, self.package_root):
            path = base / "core" / "roles" / f"{role}.md"
            if path.exists():
                return path.read_text(encoding="utf-8").strip()
        raise RunnerError(
            f"Role file core/roles/{role}.md not found in the target repository "
            "or the runner package. Install the workflow (core/roles/) first."
        )

    def save_state(self) -> None:
        self.state["updated_at"] = utcnow()
        path = self.handoff_path("state.json")
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(
            json.dumps(self.state, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
            newline="\n",
        )
        os.replace(tmp, path)

    def write_round(self) -> None:
        self.handoff_path("round.txt").write_text(
            f"{self.state['round']}\n", encoding="utf-8", newline="\n"
        )

    def model_display(self, model: str) -> str:
        return "inherit (platform default)" if model.lower() == "inherit" else model

    # -- prompt scaffolding ------------------------------------------------

    def make_prompt(self, role: str, step_label: str, body: str) -> str:
        platform, model = self.assignment(role)
        role_body = self.load_role_text(role)
        return (
            f"# Multi-agent workflow - role: {role}\n\n"
            "You are running as one role in a scripted multi-agent engineering loop. "
            "Other roles run in separate processes with fresh context; the only shared "
            "state is the files in the repository.\n\n"
            f"## Role definition ({role})\n\n"
            f"{role_body}\n\n"
            "---\n\n"
            "## Runner rules (host-independent mode)\n\n"
            f"- Step: {step_label}\n"
            f"- Target repository: {self.target}\n"
            f"- Task id: {self.task_id}\n"
            f"- Handoff directory: .maw/handoffs/{self.task_id}/ (repo-relative)\n"
            f"- Round: {self.state['round']} of {self.state['max_rounds']}\n"
            f"- Backend for this step: {platform}; model: {self.model_display(model)}\n\n"
            "Rules:\n"
            "1. Follow AGENTS.md, core/loop.md, and core/handoff.md in the target repository.\n"
            "2. Do not spawn or wait for subagents. Where the role text says to delegate\n"
            "   or spawn another role, the runner does that for you; only produce the\n"
            "   files for this step.\n"
            "3. Do not ask questions interactively. If the request or criteria are\n"
            "   ambiguous, record explicit assumptions in your handoff. Never perform\n"
            "   destructive actions, paid services, production changes, or push to a\n"
            "   remote; record a blocker in your handoff instead.\n"
            "4. Read the handoff files you need from disk; do not assume prior chat.\n"
            "5. Write complete files at the paths requested below. Use repo-relative\n"
            "   paths when citing files.\n\n"
            "---\n\n"
            f"{body.strip()}\n"
        )

    def prompt_plan(self) -> str:
        request = self.read_handoff("request.md")
        body = f"""
## Your step: orchestrator plan ({self.task_id})

The runner already wrote `.maw/handoffs/{self.task_id}/request.md` verbatim:

{_quote(request)}

Create these files:

1. `.maw/handoffs/{self.task_id}/criteria.md` - numbered, measurable acceptance
   criteria (C1, C2, ...). If the request is ambiguous, write explicit
   assumptions instead of asking; the human reviews them after the run.
2. `.maw/handoffs/{self.task_id}/plan.md` - ordered tasks, file scopes, dependencies.
3. `.maw/handoffs/{self.task_id}/plan.json` - machine-readable worker tasks:

   ```json
   {{"tasks": [{{"id": "T1", "title": "short title", "files": ["path/or/dir"], "instructions": "what to do"}}]}}
   ```

   Use 1 to {MAX_WORKERS_PER_ROUND} tasks. Each task needs a non-empty "title"
   and its own non-overlapping "files" scopes (files or directories; no two
   tasks may share or nest a path). One task is fine when one worker covers
   the work.

Do not write product code or evals. Do not edit request.md or round.txt.
"""
        return self.make_prompt("orchestrator", "orchestrator-plan", body)

    def prompt_eval_writer(self) -> str:
        body = f"""
## Your step: eval-writer ({self.task_id})

Read `.maw/handoffs/{self.task_id}/request.md`, `criteria.md`, and `plan.md`.

Write evaluations for task `{self.task_id}` under `evals/{self.task_id}/`
(executable checks first, plus `checklist.md` mapped to every acceptance
criterion), then write `.maw/handoffs/{self.task_id}/eval-writer.md` listing
the eval paths and the exact commands to run them.

Do not implement product code and do not modify existing tests or evals.
"""
        return self.make_prompt("eval-writer", "eval-writer", body)

    def prompt_worker(self, index: int, task_index: int | None) -> str:
        label = f"worker-{index}"
        if task_index is None:
            # Rework worker for a round that failed verification/judgment.
            failure = self.state.get("last_failure") or {}
            source = str(failure.get("source") or "verifier")
            failed_round = failure.get("round", max(1, self.state["round"] - 1))
            pattern = JUDGE_VERDICT_RE if source == "judge" else VERIFIER_VERDICT_RE
            failing_file = "judge.md" if source == "judge" else "verifier.md"
            excerpt = failure.get("excerpt")
            if not excerpt and self.handoff_path(failing_file).exists():
                excerpt = failure_excerpt(
                    self.handoff_path(failing_file).read_text(
                        encoding="utf-8", errors="replace"
                    ),
                    pattern,
                )
            excerpt = excerpt or "(see verifier.md / judge.md in the handoff directory)"
            body = f"""
## Your step: {label} (rework for round {self.state['round']})

This is a rework worker. Round {failed_round} FAILED verification or judgment
(source: `{failing_file}`).

Read `.maw/handoffs/{self.task_id}/request.md`, `criteria.md`, `plan.md`,
`eval-writer.md`, all `worker-*.md`, `verifier.md`, and `judge.md` in the
handoff directory. Fix the root cause of the failure without editing `evals/`,
deleting or weakening tests, or skipping failing tests.

### Failure evidence ({failing_file}, round {failed_round})

{excerpt}

When done, write `.maw/handoffs/{self.task_id}/worker-{index}.md` with:

- What changed (paths)
- How to verify
- Open risks or blockers
"""
            return self.make_prompt("worker", label, body)

        tasks = self.state.get("plan_tasks") or []
        task = tasks[task_index] if 0 <= task_index < len(tasks) else {}
        task_id = task.get("id", f"T{task_index + 1}")
        title = task.get("title") or "Implement the assigned task"
        instructions = (task.get("instructions") or "").strip()
        files = task.get("files") or []
        if task.get("fallback"):
            scope_line = "(not specified in plan.json; follow the file scopes in plan.md)"
        elif files:
            scope_line = ", ".join(f"`{f}`" for f in files)
        else:
            scope_line = "(no file scope declared in plan.json; stay minimal)"
        instructions_block = (
            f"\nTask instructions from plan.json:\n\n{instructions}\n" if instructions else ""
        )
        body = f"""
## Your step: {label} (round {self.state['round']})

Implement task {task_id}: {title}
{instructions_block}
Allowed file scope: {scope_line}

Read `.maw/handoffs/{self.task_id}/request.md`, `criteria.md`, `plan.md`, and
`eval-writer.md` first. Implement only this task inside the allowed scope, make
the evals pass, and do not edit `evals/` or weaken tests. If the task is
blocked, stop and record the blocker instead of widening scope.

When done, write `.maw/handoffs/{self.task_id}/worker-{index}.md` with:

- What changed (paths)
- How to verify
- Open risks or blockers
"""
        return self.make_prompt("worker", label, body)

    def prompt_verifier(self) -> str:
        rnd = self.state["round"]
        body = f"""
## Your step: verifier (round {rnd})

Read the handoff files in `.maw/handoffs/{self.task_id}/` (`request.md`,
`criteria.md`, `plan.md`, `eval-writer.md`, `worker-*.md`, and any earlier
`verifier.md` / `judge.md` rounds). Independently verify round {rnd} in a
fresh context.

Run the project's build, type check, lint, and tests where they exist (SKIP
with a reason when a gate does not exist), then exercise the real user flow.
Do not edit product code, evals, or tests.

Write your result to `.maw/handoffs/{self.task_id}/verifier.md`. If the file
already exists from an earlier round, append a new `## Round {rnd}` section
instead of deleting earlier rounds. The last verdict line in the file must be
unambiguous (as in core/roles/verifier.md), on its own line:

    Verdict: PASS

or

    Verdict: FAIL

Never leave `PASS | FAIL` as a placeholder and never include both.
"""
        return self.make_prompt("verifier", "verifier", body)

    def prompt_judge(self) -> str:
        rnd = self.state["round"]
        body = f"""
## Your step: judge (round {rnd})

The verifier returned PASS for round {rnd}. Read `request.md`, `criteria.md`,
`eval-writer.md`, the evals under `evals/{self.task_id}/`, all `worker-*.md`,
and `verifier.md`. Score every acceptance criterion PASS or FAIL with evidence.
Do not edit product code, evals, or tests.

Write your result to `.maw/handoffs/{self.task_id}/judge.md`. If the file
already exists from an earlier round, append a new section for round {rnd}
instead of deleting earlier rounds. Include one unambiguous overall verdict
line (format in core/roles/judge.md), on its own line:

    Overall: PASS

or

    Overall: FAIL
"""
        return self.make_prompt("judge", "judge", body)

    def prompt_learner(self, stopped: bool) -> str:
        rnd = self.state["round"]
        if stopped:
            situation = (
                f"The loop STOPPED after {rnd} failed round(s) (max "
                f"{self.state['max_rounds']}) without PASS from both verifier and "
                "judge. Read all handoffs and record what went wrong."
            )
        else:
            situation = (
                f"Verifier and judge returned PASS for round {rnd}. Read "
                "`request.md`, `criteria.md`, `eval-writer.md`, all `worker-*.md`, "
                "`verifier.md`, and `judge.md`."
            )
        label = "learner-stop" if stopped else "learner-pass"
        body = f"""
## Your step: {label}

{situation}

Update the lessons section of `AGENTS.md`: record real mistakes, root causes,
and prevention rules from this task (merge duplicates, remove stale entries,
keep at most 50). Do not invent lessons and do not change product code. If
nothing new was learned, leave `AGENTS.md` unchanged.

Write `.maw/handoffs/{self.task_id}/learner.md` summarizing what you added,
merged, removed, or "no new lessons".
"""
        return self.make_prompt("learner", label, body)

    def prompt_report(self, stopped: bool) -> str:
        rnd = self.state["round"]
        if stopped:
            outcome = (
                f"The loop STOPPED after {rnd} failed round(s) without verifier PASS "
                "+ judge PASS. State clearly that the task is NOT DONE, what passed, "
                "what failed, and what decision the human needs to make next. Do not "
                "claim done."
            )
            label = "report-stop"
        else:
            outcome = (
                f"The loop completed: verifier PASS and judge PASS in round {rnd}, and "
                "the learner finished. Outcome is DONE (only because verifier PASS and "
                "judge PASS were observed). List rounds used, per-role evidence links "
                "(paths), role -> platform/model assignments from `state.json`, and "
                "residual risks or follow-ups."
            )
            label = "report-pass"
        body = f"""
## Your step: {label}

{outcome}

Read the handoff files in `.maw/handoffs/{self.task_id}/` (including `state.json`)
and write `.maw/handoffs/{self.task_id}/report.md`. Do not edit product code.
"""
        return self.make_prompt("orchestrator", label, body)

    # -- execution ---------------------------------------------------------

    def run_step(self, label: str, role: str, prompt: str) -> None:
        platform, model = self.assignment(role)
        argv, stdin_text = build_invocation(
            platform,
            role,
            model,
            prompt,
            config=self.config,
            timeout_seconds=self.timeout,
        )
        seq = len(self.state["history"]) + 1
        log_rel = f"logs/{seq:02d}-{label}.log"
        log_path = self.handoff_path(log_rel)
        log_path.parent.mkdir(parents=True, exist_ok=True)

        print(f"[{seq:02d}] {label} -> {platform} (model: {model}) ... ", end="", flush=True)

        exe = resolve_executable(argv[0])
        if exe is None:
            print("NOT FOUND")
            raise RunnerError(
                f"CLI for platform '{platform}' not found: {argv[0]!r}. Install it "
                f"and make sure it is on PATH, or set runner.platforms.{platform}.command "
                "in config/models.yaml."
            )
        run_argv = [exe] + argv[1:]
        env = os.environ.copy()
        env["MAW_TASK_ID"] = self.task_id
        env["MAW_STEP"] = label

        try:
            rc, out, err, timed_out = execute(
                run_argv, stdin_text, self.target, self.timeout, env
            )
        except KeyboardInterrupt:
            print("INTERRUPTED")
            raise StepInterrupted(
                "interrupted by user (Ctrl+C)",
                quota=False,
                label=label,
                platform=platform,
                model=model,
            ) from None

        try:
            log_path.write_text(
                render_log(
                    label=label,
                    platform=platform,
                    model=model,
                    argv=argv,
                    prompt=prompt,
                    cwd=self.target,
                    rc=rc,
                    out=out,
                    err=err,
                    timed_out=timed_out,
                ),
                encoding="utf-8",
                newline="\n",
            )
        except OSError:
            pass  # logging must never break the loop

        combined = (out or "") + "\n" + (err or "")
        quota = bool(QUOTA_PATTERN.search(combined))
        entry = {
            "seq": seq,
            "step": label,
            "role": role,
            "platform": platform,
            "model": model,
            "exit_code": rc,
            "timed_out": timed_out,
            "quota_or_rate_limit": quota,
            "log": log_rel,
            "at": utcnow(),
        }
        self.state["history"].append(entry)
        self.save_state()

        if timed_out:
            print("TIMED OUT")
            raise StepInterrupted(
                f"timed out after {self.timeout}s",
                quota=quota,
                label=label,
                platform=platform,
                model=model,
            )
        if rc != 0:
            print(f"FAILED (exit {rc})")
            detail = "quota/rate limit detected" if quota else "non-zero exit"
            raise StepInterrupted(
                f"CLI exited with code {rc} ({detail})",
                quota=quota,
                label=label,
                platform=platform,
                model=model,
            )
        print("ok")


def execute(
    argv: list[str],
    stdin_text: str | None,
    cwd: Path,
    timeout: int,
    env: dict[str, str],
) -> tuple[int, str, str, bool]:
    try:
        proc = subprocess.run(
            argv,
            input=stdin_text,
            cwd=str(cwd),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )
        return proc.returncode, proc.stdout or "", proc.stderr or "", False
    except subprocess.TimeoutExpired as exc:
        out = exc.stdout
        err = exc.stderr
        if isinstance(out, bytes):
            out = out.decode("utf-8", errors="replace")
        if isinstance(err, bytes):
            err = err.decode("utf-8", errors="replace")
        return -1, out or "", err or "", True
    except FileNotFoundError as exc:
        raise RunnerError(f"Executable not found: {argv[0]!r} ({exc})") from exc
    except OSError as exc:
        raise RunnerError(f"Could not start {argv[0]!r}: {exc}") from exc


def render_log(
    *,
    label: str,
    platform: str,
    model: str,
    argv: list[str],
    prompt: str,
    cwd: Path,
    rc: int,
    out: str,
    err: str,
    timed_out: bool,
) -> str:
    lines = [
        f"Step: {label}",
        f"Platform: {platform}",
        f"Model: {model}",
        f"CWD: {cwd}",
        f"Exit code: {rc}",
        f"Timed out: {timed_out}",
        "Command (display form, before PATH resolution): "
        + json.dumps(argv, ensure_ascii=False),
        "",
        "--- PROMPT ---",
        prompt,
        "",
        "--- STDOUT ---",
        out,
        "",
        "--- STDERR ---",
        err,
        "",
    ]
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# State machine
# ---------------------------------------------------------------------------


def active_handoff(state: dict[str, Any], step: str) -> str:
    if step == "orchestrator-plan":
        return "criteria.md"
    if step == "eval-writer":
        return "eval-writer.md"
    if step == "workers":
        pending = state.get("pending_workers") or []
        index = pending[0]["index"] if pending else state.get("next_worker_index", 1)
        return f"worker-{index}.md"
    if step == "verifier":
        return "verifier.md"
    if step == "judge":
        return "judge.md"
    if step in ("learner-pass", "learner-stop"):
        return "learner.md"
    return "report.md"


def step_label_for(state: dict[str, Any], step: str) -> str:
    if step == "orchestrator-plan":
        return "orchestrator (plan)"
    if step == "workers":
        pending = state.get("pending_workers") or []
        index = pending[0]["index"] if pending else "?"
        rework = bool(pending) and pending[0].get("task_index") is None
        return f"worker-{index}" + (" (rework)" if rework else "")
    if step in ("learner-pass", "learner-stop"):
        return "learner"
    if step in ("report-pass", "report-stop"):
        return "orchestrator (report)"
    if step == "done":
        return "done"
    return str(step)


def handle_fail(
    state: dict[str, Any],
    runner: TaskRunner,
    source: str,
    text: str,
) -> None:
    pattern = JUDGE_VERDICT_RE if source == "judge" else VERIFIER_VERDICT_RE
    state["last_failure"] = {
        "source": source,
        "round": state["round"],
        "handoff": f"{source}.md",
        "excerpt": failure_excerpt(text, pattern),
    }
    if state["round"] >= state["max_rounds"]:
        state["next"] = "learner-stop"
        return
    state["round"] += 1
    runner.write_round()
    index = state["next_worker_index"]
    state["next_worker_index"] = index + 1
    state["pending_workers"] = [{"index": index, "task_index": None}]
    state["next"] = "workers"


def dispatch(step: str, state: dict[str, Any], runner: TaskRunner) -> None:
    if step == "orchestrator-plan":
        runner.run_step("orchestrator-plan", "orchestrator", runner.prompt_plan())
        runner.require_handoff("criteria.md", "orchestrator plan")
        runner.require_handoff("plan.md", "orchestrator plan")
        try:
            tasks = load_plan_tasks(runner.handoffs)
        except RunnerError as exc:
            raise RunnerError(f"Invalid plan.json: {exc}") from exc
        state["plan_tasks"] = tasks
        state["pending_workers"] = [
            {"index": i + 1, "task_index": i} for i in range(len(tasks))
        ]
        state["next_worker_index"] = len(tasks) + 1
        state["next"] = "eval-writer"
        state["last_completed"] = step
        runner.save_state()
        return

    if step == "eval-writer":
        runner.run_step("eval-writer", "eval-writer", runner.prompt_eval_writer())
        runner.require_handoff("eval-writer.md", "eval-writer")
        state["next"] = "workers"
        state["last_completed"] = step
        runner.save_state()
        return

    if step == "workers":
        pending = state.get("pending_workers") or []
        if not pending:
            raise RunnerError("Internal state error: no pending workers")
        item = pending[0]
        index = int(item["index"])
        task_index = item.get("task_index")
        label = f"worker-{index}"
        runner.run_step(label, "worker", runner.prompt_worker(index, task_index))
        runner.require_handoff(f"worker-{index}.md", label)
        pending.pop(0)
        state["pending_workers"] = pending
        state["last_completed"] = label
        if not pending:
            state["next"] = "verifier"
        runner.save_state()
        return

    if step == "verifier":
        runner.run_step("verifier", "verifier", runner.prompt_verifier())
        text = runner.read_handoff("verifier.md")
        verdict = last_verdict(text, VERIFIER_VERDICT_RE)
        if verdict is None:
            raise RunnerError(
                "verifier.md has no unambiguous 'Verdict: PASS' or 'Verdict: FAIL' "
                "line (unfilled 'PASS | FAIL' does not count). Fix verifier.md and "
                "resume with --resume."
            )
        state["last_completed"] = f"verifier:{verdict.lower()}"
        if verdict == "PASS":
            state["next"] = "judge"
        else:
            handle_fail(state, runner, "verifier", text)
        runner.save_state()
        return

    if step == "judge":
        runner.run_step("judge", "judge", runner.prompt_judge())
        text = runner.read_handoff("judge.md")
        verdict = last_verdict(text, JUDGE_VERDICT_RE)
        if verdict is None:
            raise RunnerError(
                "judge.md has no unambiguous 'Overall: PASS' or 'Overall: FAIL' line. "
                "Fix judge.md and resume with --resume."
            )
        state["last_completed"] = f"judge:{verdict.lower()}"
        if verdict == "PASS":
            state["next"] = "learner-pass"
        else:
            handle_fail(state, runner, "judge", text)
        runner.save_state()
        return

    if step in ("learner-pass", "learner-stop"):
        stopped = step == "learner-stop"
        runner.run_step(step, "learner", runner.prompt_learner(stopped))
        runner.require_handoff("learner.md", "learner")
        state["next"] = "report-stop" if stopped else "report-pass"
        state["last_completed"] = step
        runner.save_state()
        return

    if step in ("report-pass", "report-stop"):
        stopped = step == "report-stop"
        runner.run_step(step, "orchestrator", runner.prompt_report(stopped))
        runner.require_handoff("report.md", "orchestrator report")
        state["status"] = "max_rounds" if stopped else "done"
        state["next"] = "done"
        state["last_completed"] = step
        runner.save_state()
        return

    raise RunnerError(f"Unknown step {step!r} in state.json")


def append_interrupted_note(
    path: Path,
    *,
    step_label: str,
    platform: str,
    model: str,
    reason: str,
    last_completed: str,
    next_label: str,
    resume_cmd: str,
    pending_failure: dict[str, Any] | None,
) -> None:
    lines = [
        "",
        "## Interrupted",
        "",
        f"- When: {utcnow()}",
        f"- Step: {step_label} (platform: {platform}, model: {model})",
        f"- Reason: {reason}",
        f"- Last completed step: {last_completed}",
        f"- Next role on resume: {next_label}",
        f"- Resume: `{resume_cmd}`",
    ]
    if pending_failure:
        lines.append(
            "- Pending FAIL evidence: "
            f"{pending_failure.get('handoff')} (round {pending_failure.get('round')})"
        )
    lines.append("")
    path.parent.mkdir(parents=True, exist_ok=True)
    existing = path.read_text(encoding="utf-8", errors="replace") if path.exists() else ""
    prefix = existing.rstrip("\n") + "\n" if existing.strip() else ""
    path.write_text(prefix + "\n".join(lines), encoding="utf-8", newline="\n")


def run_loop(state: dict[str, Any], runner: TaskRunner) -> int:
    while True:
        step = state["next"]
        if step == "done":
            status = state.get("status")
            return EXIT_MAX_ROUNDS if status == "max_rounds" else EXIT_OK
        try:
            dispatch(step, state, runner)
        except StepInterrupted as exc:
            handoff_name = active_handoff(state, step)
            resume_cmd = (
                f'python runner/run.py --target "{runner.target}" '
                f"--task-id {state['task_id']} --resume"
            )
            append_interrupted_note(
                runner.handoff_path(handoff_name),
                step_label=exc.label,
                platform=exc.platform,
                model=exc.model,
                reason=exc.reason,
                last_completed=str(state.get("last_completed") or "none"),
                next_label=step_label_for(state, step),
                resume_cmd=resume_cmd,
                pending_failure=state.get("last_failure"),
            )
            state["status"] = "interrupted"
            runner.save_state()
            print(
                f"\nInterrupted at {exc.label}: {exc.reason}",
                file=sys.stderr,
            )
            print(
                f"State saved in {runner.handoff_path('state.json')}. "
                f"Interrupted note appended to {runner.handoff_path(handoff_name)}.",
                file=sys.stderr,
            )
            if exc.quota:
                print(
                    "Quota or rate limit was hit. Resume after the quota resets, "
                    "switch the model/platform for this role in config/models.yaml, "
                    "or upgrade the plan, then run the resume command above.",
                    file=sys.stderr,
                )
            print(
                f"Resume: python runner/run.py --target \"{runner.target}\" "
                f"--task-id {state['task_id']} --resume",
                file=sys.stderr,
            )
            return EXIT_INTERRUPTED
        except RunnerError:
            state["status"] = "error"
            runner.save_state()
            raise


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------


def slugify(text: str, max_len: int = 40) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    if len(slug) > max_len:
        slug = slug[:max_len].rstrip("-")
    return slug or "task"


def validate_task_id(task_id: str) -> str:
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", task_id):
        raise RunnerError(
            f"Invalid task id {task_id!r}. Use kebab-case: lowercase letters, "
            "digits, and hyphens (max 64 chars)."
        )
    return task_id


def unique_task_id(base: str, handoffs_root: Path) -> str:
    candidate = base
    n = 2
    while (handoffs_root / candidate).exists():
        candidate = f"{base}-{n}"
        n += 1
    return candidate


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--target",
        type=Path,
        default=Path.cwd(),
        help="Target repository (default: current directory)",
    )
    parser.add_argument("--request", default=None, help="Task request text for a new run")
    parser.add_argument(
        "--request-file",
        type=Path,
        default=None,
        help="Read the task request from a file for a new run",
    )
    parser.add_argument(
        "--task-id",
        default=None,
        help="Kebab-case task id (folder under .maw/handoffs/)",
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=None,
        help="Path to models.yaml (default: <target>/config/models.yaml, then this package's config)",
    )
    parser.add_argument(
        "--platform",
        choices=PLATFORMS,
        default=None,
        help="Override the platform for every role in this run",
    )
    parser.add_argument(
        "--max-rounds",
        type=int,
        default=None,
        help="Maximum verify/rework rounds (1-3, default 3)",
    )
    parser.add_argument(
        "--resume",
        action="store_true",
        help="Resume an interrupted or failed task from state.json",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate config and print role -> platform/model/command without running roles",
    )
    return parser.parse_args(argv)


def print_plan(
    config_path: Path,
    target: Path,
    settings: dict[str, Any],
    runner: TaskRunner,
) -> None:
    print(f"Config: {config_path}")
    print(f"Target: {target}")
    print(f"max_rounds={settings['max_rounds']} timeout_seconds={settings['timeout_seconds']}")
    print("Role assignments:")
    for role, platform, model in runner.validate_assignments():
        command, command_args, _ = platform_options(runner.config, platform)
        resolved = resolve_executable(command)
        where = resolved if resolved else "NOT FOUND on PATH"
        display = " ".join([command, *command_args])
        print(
            f"  {role:<13} platform={platform:<19} model={model:<28} "
            f"command={display} ({where})"
        )
    if runner.platform_override:
        print(f"Note: --platform {runner.platform_override} overrides all role platforms.")
    print("Modes: host-independent runner (this script). Roles run as fresh headless CLI processes.")


def run_task(args: argparse.Namespace) -> int:
    target = args.target.resolve()
    if not target.exists() or not target.is_dir():
        raise RunnerError(f"Target is not a directory: {target}")
    package_root = Path(__file__).resolve().parents[1]
    config_path = resolve_config_path(target, args.config, package_root)
    config = load_config(config_path)
    settings = load_settings(config, args.max_rounds)
    platform_override = args.platform

    handoffs_root = target / ".maw" / "handoffs"

    if args.dry_run:
        probe_state: dict[str, Any] = {"task_id": args.task_id or "dry-run"}
        runner = TaskRunner(
            target=target,
            package_root=package_root,
            config=config,
            config_path=config_path,
            state=probe_state,
            handoffs=handoffs_root / probe_state["task_id"],
            platform_override=platform_override,
            timeout=settings["timeout_seconds"],
        )
        print_plan(config_path, target, settings, runner)
        return EXIT_OK

    if args.resume:
        if not args.task_id:
            raise RunnerError("--resume requires --task-id (the folder name under .maw/handoffs/).")
        if args.request is not None or args.request_file is not None:
            raise RunnerError("--resume reads the request from state.json; do not pass --request/--request-file.")
        task_id = validate_task_id(args.task_id)
        handoffs = handoffs_root / task_id
        state_path = handoffs / "state.json"
        if not state_path.exists():
            raise RunnerError(
                f"Cannot resume: {state_path} not found. Start a new run with --request."
            )
        try:
            state = json.loads(state_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise RunnerError(f"Cannot read {state_path}: {exc}") from exc
        if state.get("status") == "done":
            print(f"Task {task_id} is already done. See {handoffs / 'report.md'}.")
            return EXIT_OK
        if state.get("status") == "max_rounds":
            print(
                f"Task {task_id} already stopped after {state.get('max_rounds')} failed "
                f"rounds. See {handoffs / 'report.md'} and decide next steps."
            )
            return EXIT_MAX_ROUNDS
        state["max_rounds"] = int(state.get("max_rounds") or settings["max_rounds"])
        if args.max_rounds is not None:
            wanted = max(1, min(MAX_ROUNDS_CAP, int(args.max_rounds)))
            state["max_rounds"] = max(int(state.get("round", 1)), wanted)
        state["status"] = "running"
        state.setdefault("history", [])
        state.setdefault("pending_workers", [])
        state.setdefault("plan_tasks", [])
        state.setdefault("last_failure", None)
        state.setdefault("next_worker_index", 1)
        if platform_override is not None:
            state["platform_override"] = platform_override
        else:
            platform_override = state.get("platform_override")
        runner = TaskRunner(
            target=target,
            package_root=package_root,
            config=config,
            config_path=config_path,
            state=state,
            handoffs=handoffs,
            platform_override=platform_override,
            timeout=settings["timeout_seconds"],
        )
        print(
            f"Resuming task {task_id}: round {state.get('round')}/{state['max_rounds']}, "
            f"next={state.get('next')} ({state.get('last_completed') or 'nothing completed yet'})"
        )
    else:
        request = args.request
        if args.request_file is not None:
            if args.request is not None:
                raise RunnerError("Pass either --request or --request-file, not both.")
            try:
                request = args.request_file.read_text(encoding="utf-8")
            except OSError as exc:
                raise RunnerError(f"Cannot read request file {args.request_file}: {exc}") from exc
        if request is None or not request.strip():
            raise RunnerError(
                "A new run needs --request \"...\" or --request-file PATH "
                "(or use --resume --task-id ... to continue)."
            )
        request = request.strip() + "\n"
        if args.task_id:
            task_id = validate_task_id(args.task_id)
            if (handoffs_root / task_id).exists():
                raise RunnerError(
                    f"Task folder already exists: {handoffs_root / task_id}. "
                    "Use --resume --task-id "
                    f"{task_id} to continue it, or choose a different task id."
                )
        else:
            task_id = unique_task_id(slugify(request), handoffs_root)
        handoffs = handoffs_root / task_id
        handoffs.mkdir(parents=True, exist_ok=True)
        (handoffs / "request.md").write_text(
            f"# Request\n\n{request}", encoding="utf-8", newline="\n"
        )
        (handoffs / "round.txt").write_text("1\n", encoding="utf-8", newline="\n")
        state = {
            "version": STATE_VERSION,
            "task_id": task_id,
            "request": request,
            "platform_override": platform_override,
            "max_rounds": settings["max_rounds"],
            "timeout_seconds": settings["timeout_seconds"],
            "round": 1,
            "next": "orchestrator-plan",
            "status": "running",
            "plan_tasks": [],
            "pending_workers": [],
            "next_worker_index": 1,
            "last_failure": None,
            "last_completed": None,
            "history": [],
            "created_at": utcnow(),
            "updated_at": utcnow(),
        }
        runner = TaskRunner(
            target=target,
            package_root=package_root,
            config=config,
            config_path=config_path,
            state=state,
            handoffs=handoffs,
            platform_override=platform_override,
            timeout=settings["timeout_seconds"],
        )
        runner.validate_assignments()
        runner.save_state()
        print(f"Task {task_id}: handoffs in {handoffs}")

    runner.validate_assignments()
    exit_code = run_loop(state, runner)
    if exit_code == EXIT_OK:
        print(f"\nDONE: verifier PASS + judge PASS. Report: {handoffs / 'report.md'}")
    elif exit_code == EXIT_MAX_ROUNDS:
        print(
            f"\nSTOPPED after {state['max_rounds']} failed round(s) without PASS. "
            f"Not done. See {handoffs / 'report.md'} and decide next steps."
        )
    return exit_code


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        return run_task(args)
    except RunnerError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_ERROR
    except KeyboardInterrupt:
        print("\ninterrupted by user", file=sys.stderr)
        return 130


if __name__ == "__main__":
    sys.exit(main())
