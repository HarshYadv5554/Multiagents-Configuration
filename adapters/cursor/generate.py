"""Generate Cursor native files from /core."""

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


def generate(target: Path, config_path: Path | None = None) -> list[Path]:
    config = load_models_config(config_path)
    written: list[Path] = []
    agents_dir = target / ".cursor" / "agents"

    for role in ROLES:
        model = role_model(config, role, "cursor")
        readonly = "true" if role in READONLY_ROLES else "false"
        body = load_role_body(role)
        content = (
            "---\n"
            f"name: {role}\n"
            f"description: {role_description(role)}\n"
            f"model: {model}\n"
            f"readonly: {readonly}\n"
            "---\n\n"
            f"{body}\n"
            "\n"
            "Also follow repository `AGENTS.md` for shared instructions and lessons.\n"
        )
        path = agents_dir / f"{role}.md"
        write_text(path, ensure_trailing_newline(content))
        written.append(path)

    # Workflow rule pointing at AGENTS.md + loop
    rules_dir = target / ".cursor" / "rules"
    rule = (
        "---\n"
        "description: Multi-agent engineering workflow — use orchestrator for "
        "non-trivial tasks; follow AGENTS.md and core/loop.md\n"
        "alwaysApply: true\n"
        "---\n\n"
        "# Multi-agent workflow\n\n"
        "- Read and follow `AGENTS.md`.\n"
        "- For non-trivial work, delegate via the `orchestrator` subagent "
        "and the loop in `core/loop.md`.\n"
        "- Never claim done without verifier PASS and judge PASS.\n"
        "- Ask before destructive actions, paid services, production changes, or push.\n"
    )
    rule_path = rules_dir / "multi-agent-workflow.mdc"
    write_text(rule_path, ensure_trailing_newline(rule))
    written.append(rule_path)
    return written


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--target",
        type=Path,
        default=Path.cwd(),
        help="Repository root to write into",
    )
    parser.add_argument("--config", type=Path, default=None)
    args = parser.parse_args()
    paths = generate(args.target.resolve(), args.config)
    for p in paths:
        print(p)


if __name__ == "__main__":
    main()
