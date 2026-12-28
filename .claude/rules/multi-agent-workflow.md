# Multi-agent workflow

This project uses root `AGENTS.md` for shared instructions and lessons. Read and follow `AGENTS.md`, including its lessons section, even when a `CLAUDE.md` also exists in this repository.

- Follow `core/loop.md` and `core/handoff.md` when present.
- For non-trivial work, start with the `orchestrator` subagent.
- Never claim done without verifier PASS and judge PASS.
- Ask before destructive actions, paid services, production changes, or push.

Custom subagents live in `.claude/agents/` and are generated from `core/roles/` — do not hand-edit; re-run the adapter.
