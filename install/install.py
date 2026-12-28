#!/usr/bin/env python3
"""Install multi-agent engineering workflow into a target repository.

Works on macOS, Linux, and Windows. Asks which platforms to set up.
Never overwrites files without asking (unless --yes / --force).
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from install.merge import (  # noqa: E402
    merge_agents_md,
    merge_codex_config,
    prompt_yes_no,
    write_file_safe,
)

MODULE_PATHS = {
    "cursor": ROOT / "adapters" / "cursor" / "generate.py",
    "claude-code": ROOT / "adapters" / "claude-code" / "generate.py",
    "openai-codex": ROOT / "adapters" / "openai-codex" / "generate.py",
    "google-antigravity": ROOT / "adapters" / "google-antigravity" / "generate.py",
    "opencode": ROOT / "adapters" / "opencode" / "generate.py",
    "generic": ROOT / "adapters" / "generic" / "generate.py",
}


def _load_generate(platform: str):
    path = MODULE_PATHS[platform]
    import importlib.util

    spec = importlib.util.spec_from_file_location(f"maw_{platform.replace('-', '_')}", path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Cannot load adapter for {platform}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.generate


def choose_platforms(selected: list[str] | None, non_interactive: bool) -> list[str]:
    if selected:
        bad = [p for p in selected if p not in MODULE_PATHS]
        if bad:
            raise SystemExit(f"Unknown platforms: {', '.join(bad)}")
        return selected
    if non_interactive:
        return list(MODULE_PATHS.keys())
    print("Which platforms should be set up?")
    print("  1) cursor")
    print("  2) claude-code")
    print("  3) openai-codex")
    print("  4) google-antigravity")
    print("  5) opencode")
    print("  6) generic (manual fallback)")
    print("  a) all")
    raw = input("Enter numbers or names (comma-separated) [a]: ").strip() or "a"
    if raw.lower() in {"a", "all"}:
        return list(MODULE_PATHS.keys())
    mapping = {
        "1": "cursor",
        "2": "claude-code",
        "3": "openai-codex",
        "4": "google-antigravity",
        "5": "opencode",
        "6": "generic",
    }
    out: list[str] = []
    for part in raw.split(","):
        part = part.strip().lower()
        out.append(mapping.get(part, part))
    return choose_platforms(out, non_interactive=True)


def copy_core_and_config(target: Path, non_interactive: bool, force: bool) -> None:
    # runner/run.py is installed for every platform selection: it is the
    # host-independent way to run the loop with any mix of platform CLIs.
    for rel in [
        "core/loop.md",
        "core/handoff.md",
        "core/roles/orchestrator.md",
        "core/roles/eval-writer.md",
        "core/roles/worker.md",
        "core/roles/verifier.md",
        "core/roles/judge.md",
        "core/roles/learner.md",
        "config/models.yaml",
        "runner/run.py",
    ]:
        src = ROOT / rel
        dst = target / rel
        write_file_safe(
            dst,
            src.read_text(encoding="utf-8"),
            non_interactive=non_interactive,
            force=force,
        )


def install_gitignore(target: Path, non_interactive: bool, force: bool) -> None:
    snippet = (
        "\n# multi-agent-workflow runtime\n"
        ".maw/handoffs/*/\n"
        "!.maw/handoffs/.gitkeep\n"
        "*.md.bak\n"
        ".codex/config.toml.bak\n"
    )
    gi = target / ".gitignore"
    if not gi.exists():
        write_file_safe(gi, snippet.lstrip(), non_interactive=non_interactive, force=force)
        return
    text = gi.read_text(encoding="utf-8")
    if "multi-agent-workflow runtime" in text:
        return
    if prompt_yes_no(
        f"Append multi-agent-workflow entries to {gi}?",
        default=True,
        non_interactive=non_interactive,
    ):
        gi.write_text(text.rstrip() + "\n" + snippet, encoding="utf-8", newline="\n")


def run(
    target: Path,
    platforms: list[str] | None,
    *,
    non_interactive: bool = False,
    force: bool = False,
    config: Path | None = None,
) -> None:
    target = target.resolve()
    target.mkdir(parents=True, exist_ok=True)
    platforms = choose_platforms(platforms, non_interactive)

    print(f"Installing into {target}")
    print(f"Platforms: {', '.join(platforms)}")

    template = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
    status = merge_agents_md(target, template, non_interactive=non_interactive)
    print(f"AGENTS.md: {status}")

    copy_core_and_config(target, non_interactive=non_interactive, force=force)
    install_gitignore(target, non_interactive=non_interactive, force=force)

    # Ensure .maw scaffolding
    write_file_safe(
        target / ".maw" / "handoffs" / ".gitkeep",
        "",
        non_interactive=True,
        force=True,
    )

    cfg = config or (target / "config" / "models.yaml")
    for name in platforms:
        generate = _load_generate(name)
        # Generate into a temp dir, then merge file-by-file into the target.
        # Adapters never write directly into the user's repository.
        import tempfile

        with tempfile.TemporaryDirectory(prefix="maw-") as tmp:
            tmp_path = Path(tmp)
            paths = generate(tmp_path, cfg if cfg.exists() else None)
            for p in paths:
                rel = p.relative_to(tmp_path)
                dest = target / rel
                content = p.read_text(encoding="utf-8")
                if name == "openai-codex" and rel.as_posix() == ".codex/config.toml":
                    result = merge_codex_config(
                        dest,
                        content,
                        non_interactive=non_interactive,
                        force=force,
                    )
                else:
                    result = write_file_safe(
                        dest,
                        content,
                        non_interactive=non_interactive,
                        force=force,
                    )
                print(f"  [{name}] {rel}: {result}")

    print("Done. See AGENTS.md and core/loop.md to start.")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--target",
        type=Path,
        default=Path.cwd(),
        help="Repository to install into (default: cwd)",
    )
    parser.add_argument(
        "--platform",
        action="append",
        dest="platforms",
        help="Platform to install (repeatable). One of: "
        + ", ".join(MODULE_PATHS),
    )
    parser.add_argument(
        "--yes",
        action="store_true",
        help="Non-interactive defaults (merge AGENTS.md yes; skip overwrites)",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Replace differing generated files (creates .bak)",
    )
    parser.add_argument("--config", type=Path, default=None)
    args = parser.parse_args()
    run(
        args.target,
        args.platforms,
        non_interactive=args.yes,
        force=args.force,
        config=args.config,
    )


if __name__ == "__main__":
    main()
