"""Generate OpenCode native agent files from /core (OpenCode V2).

OpenCode discovers project agents in `.opencode/agents/<id>.md` and reads
`AGENTS.md` automatically, so only the role agents are generated here.
"""

from __future__ import annotations

import argparse
import json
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

# OpenCode edits paths as Location-relative (or canonical absolute) paths, and
# `*` matches `/`. These patterns allow the handoff directory in both forms.
_HANDOFFS = "*.maw/handoffs/*"
_EVALS = "*evals/*"
_SUBAGENT_CHILDREN = ("eval-writer", "worker", "verifier", "judge", "learner")


def _rule(action: str, resource: str, effect: str) -> dict[str, str]:
    return {"action": action, "resource": resource, "effect": effect}


def _permissions_for(role: str) -> list[dict[str, str]]:
    """Rules appended after OpenCode's base allow-all policy.

    Last matching rule wins, so broad denies come before narrow allows.
    Restrictions cover the role's hard limits where a file/tool boundary
    exists; shell can still write files, so prompt rules remain the first line
    of defense.
    """
    allow_handoffs = _rule("edit", _HANDOFFS, "allow")
    deny_subagents = _rule("subagent", "*", "deny")

    if role == "orchestrator":
        rules = [
            _rule("edit", "*", "deny"),
            allow_handoffs,
            deny_subagents,
        ]
        rules.extend(
            _rule("subagent", child, "allow") for child in _SUBAGENT_CHILDREN
        )
        return rules

    if role == "eval-writer":
        return [
            _rule("edit", "*", "deny"),
            _rule("edit", _EVALS, "allow"),
            allow_handoffs,
            deny_subagents,
        ]

    if role == "worker":
        return [
            _rule("edit", _EVALS, "deny"),
            deny_subagents,
        ]

    if role in READONLY_ROLES:
        # verifier and judge may only write their handoff files (and any log
        # artifacts they place there); shell stays available for build/tests.
        return [
            _rule("edit", "*", "deny"),
            allow_handoffs,
            deny_subagents,
        ]

    if role == "learner":
        return [
            _rule("edit", "*", "deny"),
            _rule("edit", "*AGENTS.md", "allow"),
            allow_handoffs,
            _rule("shell", "*", "deny"),
            deny_subagents,
        ]

    raise KeyError(f"Unknown role: {role}")


def _frontmatter(role: str, model: str) -> str:
    lines = [
        "---",
        f"description: {json.dumps(role_description(role))}",
        "mode: all",
    ]
    if model and model.lower() != "inherit":
        # Quote so selectors like `provider/model#variant` stay YAML-safe.
        lines.append(f"model: {json.dumps(model)}")
    lines.append("permissions:")
    for rule in _permissions_for(role):
        lines.append(f"  - action: {json.dumps(rule['action'])}")
        lines.append(f"    resource: {json.dumps(rule['resource'])}")
        lines.append(f"    effect: {json.dumps(rule['effect'])}")
    lines.append("---")
    return "\n".join(lines)


def generate(target: Path, config_path: Path | None = None) -> list[Path]:
    config = load_models_config(config_path)
    written: list[Path] = []
    agents_dir = target / ".opencode" / "agents"

    for role in ROLES:
        model = role_model(config, role, "opencode")
        body = load_role_body(role)
        content = (
            f"{_frontmatter(role, model)}\n\n"
            f"{body}\n"
            "\n"
            "Also follow repository `AGENTS.md` for shared instructions and lessons.\n"
        )
        path = agents_dir / f"{role}.md"
        write_text(path, ensure_trailing_newline(content))
        written.append(path)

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
