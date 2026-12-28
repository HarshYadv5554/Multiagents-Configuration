# AGENTS.md

Shared instructions for AI coding agents in this repository.
Installed by [multi-agent-workflow](https://github.com/HarshYadv5554/Multiagents-Configuration).
Platform adapters generate native agent files from
`core/`, and `runner/run.py` dispatches the same roles without any host agent.
Do not hand-maintain copies of role prompts in `.cursor/`, `.claude/`,
`.codex/`, `.agents/`, or `.opencode/`.

## Multi-agent engineering workflow

Follow `core/loop.md` for the full protocol.

```text
request → criteria → eval-writer → worker(s) → verifier → judge → learner → report
```

- **Orchestrator** clarifies, writes criteria, delegates. Never writes product code.
- **eval-writer** writes evals under `evals/<task-name>/` before any code.
- **worker** implements one scoped task; must not edit or weaken evals.
- **verifier** runs build/types/lint/tests and the real user flow; PASS/FAIL only.
- **judge** scores criteria + evals with evidence; PASS/FAIL only.
- **learner** updates lessons below (max 50).

Handoffs live in `.maw/handoffs/<task-id>/`. See `core/handoff.md`.

**Done** means verifier PASS **and** judge PASS. Max 3 fail rounds, then ask
the human. Ask before destructive actions, paid services, production changes,
or pushing.

**Plans and models:** free and paid plans both work; the workflow never checks
plan type or quota. The user chooses each role's platform and model in
`config/models.yaml`. The host-independent runner
(`python runner/run.py --request "..."`) runs each role as a fresh headless CLI
process on its configured platform/model, so the loop does not depend on a host
agent; native adapters remain optional when one host runs all roles itself. On
paid plans keep going through the loop without pausing for cost. On free plans
run while quota lasts; if quota or rate limits stop a role, pause, record state
in `.maw/handoffs/<task-id>/`, and ask the user to resume — never skip
verifier/judge or claim done.

### Parallelism

At most 3 workers in parallel. Never assign overlapping file paths.

### Generic / manual fallback

If your tool has no subagents, run each role in a separate session and pass
state through `.maw/handoffs/`. This is **manual and weaker** than native
adapters.

## Project commands

Document build, test, lint, and typecheck commands here after install (or let
the installer leave this stub for you to fill):

- Build: _(add command)_
- Test: _(add command)_
- Lint: _(add command)_
- Typecheck: _(add command)_

## Lessons (multi-agent workflow)

<!-- learner maintains this list; max 50 -->

_(none yet)_
