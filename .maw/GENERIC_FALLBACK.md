# Generic fallback — manual multi-agent sessions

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
