"""Generate Claude Code native files from /core."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from adapters._lib.common import (  # noqa: E402
    READONLY_ROLES,
    ROLES,
    ensure_trailing_newline,
    load_models_config,
    load_role_body,
    role_description,
    role_model,
    write_text,
)


def _tools_for(role: str) -> str:
    if role in READONLY_ROLES:
        return "Read, Grep, Glob, Bash"
    if role == "learner":
        return "Read, Grep, Glob, Edit, Write"
    if role == "orchestrator":
        return "Read, Grep, Glob, Write, Edit, Bash, Agent"
    if role == "eval-writer":
        return "Read, Grep, Glob, Write, Edit, Bash"
    return "Read, Grep, Glob, Write, Edit, Bash"


def _permission_mode(role: str) -> str:
    # default = ask as needed; readonly roles still need Bash for tests
    if role in READONLY_ROLES:
        return "default"
    return "default"


def generate(target: Path, config_path: Path | None = None) -> list[Path]:
    config = load_models_config(config_path)
    written: list[Path] = []
    agents_dir = target / ".claude" / "agents"

    for role in ROLES:
        model = role_model(config, role, "claude-code")
        body = load_role_body(role)
        content = (
            "---\n"
            f"name: {role}\n"
            f"description: {role_description(role)}\n"
            f"tools: {_tools_for(role)}\n"
            f"model: {model}\n"
            f"permissionMode: {_permission_mode(role)}\n"
            "---\n\n"
            f"{body}\n"
            "\n"
            "Also follow repository `AGENTS.md` for shared instructions and lessons.\n"
        )
        path = agents_dir / f"{role}.md"
        write_text(path, ensure_trailing_newline(content))
        written.append(path)

    # `.claude/rules/*.md` is loaded at session start, even when a CLAUDE.md
    # exists (Claude Code then stops reading AGENTS.md on its own). This rule
    # makes the shared AGENTS.md instructions visible without editing or
    # depending on the user's CLAUDE.md.
    pointer = (
        "# Multi-agent workflow\n\n"
        "This project uses root `AGENTS.md` for shared instructions and lessons. "
        "Read and follow `AGENTS.md`, including its lessons section, even when a "
        "`CLAUDE.md` also exists in this repository.\n\n"
        "- Follow `core/loop.md` and `core/handoff.md` when present.\n"
        "- For non-trivial work, start with the `orchestrator` subagent.\n"
        "- Never claim done without verifier PASS and judge PASS.\n"
        "- Ask before destructive actions, paid services, production changes, or push.\n\n"
        "Custom subagents live in `.claude/agents/` and are generated from "
        "`core/roles/` — do not hand-edit; re-run the adapter.\n"
    )
    pointer_path = target / ".claude" / "rules" / "multi-agent-workflow.md"
    write_text(pointer_path, ensure_trailing_newline(pointer))
    written.append(pointer_path)
    return written


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", type=Path, default=Path.cwd())
    parser.add_argument("--config", type=Path, default=None)
    args = parser.parse_args()
    for p in generate(args.target.resolve(), args.config):
        print(p)


if __name__ == "__main__":
    main()
