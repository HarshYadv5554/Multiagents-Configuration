"""Shared helpers for platform adapters."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

try:
    import tomllib
except ImportError:  # Python < 3.11
    tomllib = None  # type: ignore

ROLES = (
    "orchestrator",
    "eval-writer",
    "worker",
    "verifier",
    "judge",
    "learner",
)

READONLY_ROLES = frozenset({"verifier", "judge"})


def repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8", newline="\n")


def load_models_config(config_path: Path | None = None) -> dict[str, Any]:
    path = config_path or (repo_root() / "config" / "models.yaml")
    text = read_text(path)
    return _parse_simple_yaml(text)


def role_platform(
    config: dict[str, Any], role: str, default: str | None = None
) -> str | None:
    """Return the platform assigned to a role for the host-independent runner."""
    roles = config.get("roles") or {}
    entry = roles.get(role) or {}
    if isinstance(entry, dict):
        value = entry.get("platform")
        if isinstance(value, (str, int, float)) and str(value).strip():
            return str(value).strip()
    return default


def role_model(config: dict[str, Any], role: str, platform: str | None = None) -> str:
    """Return the model for a role.

    Resolution order: `roles.<role>.models.<platform>` (optional per-platform
    override), then `roles.<role>.model`, then `inherit`. When
    `roles.<role>.platform` names a different platform, `model` belongs to that
    platform, so a native adapter for another platform falls back to `inherit`
    instead of emitting a model ID the host may not accept. The workflow never
    validates plan entitlements or quota; it simply emits the user's choice.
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


def load_role_body(role: str, core_dir: Path | None = None) -> str:
    root = core_dir or (repo_root() / "core")
    path = root / "roles" / f"{role}.md"
    body = read_text(path).strip()
    loop = read_text(root / "loop.md").strip()
    handoff = read_text(root / "handoff.md").strip()
    return (
        f"{body}\n\n"
        "---\n\n"
        "## Shared loop (excerpt)\n\n"
        "Follow the repository files `core/loop.md` and `core/handoff.md` "
        "when present; otherwise follow the installed copies under the "
        "multi-agent-workflow package path.\n\n"
        "<details><summary>loop.md</summary>\n\n"
        f"{loop}\n\n"
        "</details>\n\n"
        "<details><summary>handoff.md</summary>\n\n"
        f"{handoff}\n\n"
        "</details>\n"
    )


def role_description(role: str) -> str:
    descriptions = {
        "orchestrator": (
            "Coordinates the multi-agent engineering loop: criteria, "
            "eval-writer, workers, verifier, judge, learner. Never writes "
            "product code. Use proactively for non-trivial tasks."
        ),
        "eval-writer": (
            "Writes evals under evals/<task-name>/ before any product code. "
            "Use after acceptance criteria exist."
        ),
        "worker": (
            "Implements one scoped task. Must not edit or weaken evals. "
            "Use for implementation work delegated by the orchestrator."
        ),
        "verifier": (
            "Fresh-context verification: build, types, lint, tests, real user "
            "flow. Returns PASS or FAIL with evidence. Does not fix code."
        ),
        "judge": (
            "Scores results against acceptance criteria and evals. PASS or "
            "FAIL per criterion with evidence. Does not fix code."
        ),
        "learner": (
            "Records mistakes, root causes, and prevention rules in AGENTS.md "
            "lessons (max 50). Merges duplicates and removes stale entries."
        ),
    }
    return descriptions[role]


def map_antigravity_model(model: str) -> str:
    """Antigravity only accepts inherit | flash | pro."""
    m = (model or "inherit").strip().lower()
    if m in {"inherit", "flash", "pro"}:
        return m
    # Best-effort mapping from common aliases without hardcoding vendor IDs
    if m in {"fast", "small", "cheap", "haiku"}:
        return "flash"
    if m in {"large", "strong", "smart", "opus", "sonnet", "default"}:
        return "pro"
    return "inherit"


def ensure_trailing_newline(text: str) -> str:
    return text if text.endswith("\n") else text + "\n"


def _parse_simple_yaml(text: str) -> dict[str, Any]:
    """Minimal YAML subset parser for models.yaml (no PyYAML dependency)."""
    root: dict[str, Any] = {}
    stack: list[tuple[int, dict[str, Any]]] = [(-1, root)]
    pending_key: str | None = None
    pending_indent = 0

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
            pending_key = None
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
            pending_key = key
            pending_indent = indent

    _ = pending_key, pending_indent
    return root


def _strip_inline_comment(value: str) -> str:
    """Drop a trailing ``# comment`` from a scalar value (not inside quotes)."""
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
