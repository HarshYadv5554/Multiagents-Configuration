"""Generate generic manual-session fallback docs from /core."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from adapters._lib.common import (  # noqa: E402
    ROLES,
    ensure_trailing_newline,
    read_text,
    repo_root,
)
from install.merge import write_file_safe  # noqa: E402


MANUAL = """# Generic fallback — manual multi-agent sessions

**This mode is manual and weaker** than Cursor, Claude Code, Codex,
Antigravity, or OpenCode adapters. Use it only when your AI coding tool has no
subagents.

## How it works

1. Copy or keep `core/roles/*.md` available in the repo (installer does this).
2. For each step of `core/loop.md`, open a **new** chat/session.
3. Paste or @-mention the role file and the current `.maw/handoffs/<task-id>/` files.
4. The agent writes its handoff Markdown, then you start the next role.

## Order

1. orchestrator → writes criteria + plan
2. eval-writer → writes `evals/<task-name>/`
3. worker (repeat up to 3 sequential sessions if your tool cannot parallelize)
4. verifier
5. judge
6. learner
7. orchestrator report

## Limits

- No automatic parallel workers
- No enforced read-only tools for verifier/judge
- Easy to skip steps — follow `round.txt` and never claim done without PASS/PASS
"""


def _write_safe(path: Path, content: str, written: list[Path]) -> None:
    result = write_file_safe(path, content, non_interactive=False, force=False)
    if result != "skipped":
        written.append(path)


def generate(target: Path, config_path: Path | None = None) -> list[Path]:
    _ = config_path
    written: list[Path] = []
    dest_core = target / "core"
    src_core = repo_root() / "core"
    if src_core.resolve() != dest_core.resolve():
        core_files = ["loop.md", "handoff.md"] + [
            f"roles/{role}.md" for role in ROLES
        ]
        for rel in core_files:
            _write_safe(dest_core / rel, read_text(src_core / rel), written)

    _write_safe(
        target / ".maw" / "GENERIC_FALLBACK.md",
        ensure_trailing_newline(MANUAL),
        written,
    )
    _write_safe(target / ".maw" / "handoffs" / ".gitkeep", "", written)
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
