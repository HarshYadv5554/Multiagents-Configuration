"""Generate Google Antigravity native files from /core."""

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
    map_antigravity_model,
    role_description,
    role_model,
    write_text,
)


def _tools_for(role: str) -> list[str]:
    base_read = ["read_file", "run_command", "send_message"]
    if role in READONLY_ROLES:
        return base_read
    if role == "orchestrator":
        return [
            "read_file",
            "write_file",
            "edit_file",
            "run_command",
            "invoke_subagent",
            "send_message",
        ]
    if role == "learner":
        return ["read_file", "edit_file", "write_file", "send_message"]
    return ["read_file", "write_file", "edit_file", "run_command", "send_message"]


def generate(target: Path, config_path: Path | None = None) -> list[Path]:
    config = load_models_config(config_path)
    written: list[Path] = []
    agents_dir = target / ".agents" / "agents"

    for role in ROLES:
        model = map_antigravity_model(role_model(config, role, "google-antigravity"))
        body = load_role_body(role)
        tools = _tools_for(role)
        tools_yaml = "\n".join(f"  - {t}" for t in tools)
        policy = "sandbox"
        content = (
            "---\n"
            f"name: {role}\n"
            f"description: {role_description(role)}\n"
            "tools:\n"
            f"{tools_yaml}\n"
            "subagent: true\n"
            "mainAgent: false\n"
            f"model: {model}\n"
            f"commandExecutionPolicy: {policy}\n"
            "---\n\n"
            f"# System Prompt\n\n"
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
