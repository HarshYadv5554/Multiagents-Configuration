# File-Based Handoff Protocol

Used by every platform for durable artifacts, and as the **only** coordination
channel for the **generic fallback** (tools without subagents).

## Directory layout

```text
.maw/
  handoffs/
    <task-id>/
      request.md
      criteria.md
      plan.md
      plan.json           # optional machine-readable worker tasks (runner)
      eval-writer.md      # summary + paths under /evals/<task-name>/
      worker-<n>.md       # one per worker (index increases on rework rounds)
      verifier.md         # PASS | FAIL + evidence (append per round)
      judge.md            # PASS | FAIL per criterion + evidence (append per round)
      learner.md
      report.md
      round.txt           # integer 1..3
      state.json          # runner state (host-independent runner only)
      logs/               # per-invocation CLI logs (runner only)
```

## plan.json (optional, used by the host-independent runner)

The orchestrator may write `plan.json` next to `plan.md` so the runner can
dispatch workers without guessing:

```json
{
  "tasks": [
    {
      "id": "T1",
      "title": "Short task title",
      "files": ["src/feature.py", "tests/test_feature.py"],
      "instructions": "What this worker must implement and verify."
    }
  ]
}
```

- 1 to 3 tasks per round; each task needs a non-empty `title` or `instructions`.
- `files` lists files or directories owned by that worker. Scopes must not
  overlap or nest across tasks. Overlapping scopes are a protocol error.
- When `plan.json` is absent, the runner falls back to a single worker that
  follows `plan.md`.

## Task id

Use a short kebab-case slug from the request, e.g. `add-login-rate-limit`.
If collision, append `-2`, `-3`, …

## Host-independent runner

`python runner/run.py --request "..."` starts each role as a fresh headless
process of the platform assigned to that role (see `core/loop.md`):

1. The runner writes `request.md`, `round.txt`, and `state.json` for a new task.
2. The orchestrator role runs once to write `criteria.md`, `plan.md`,
   `plan.json`, and runs again at the end to write `report.md`.
3. Every later role reads the earlier handoffs from disk and writes its own
   handoff file. Verifier and judge append a `## Round N` section when their
   file already exists; the **last** `Verdict:` / `Overall:` line is scored.
4. On verifier/judge FAIL the runner dispatches a rework worker with the
   failure evidence, increments `round.txt`, and re-runs verifier (then judge).
5. On quota/rate-limit/CLI failure or timeout the runner records the failed
   attempt in `state.json` and appends `## Interrupted` to the active handoff.
   Resume with `python runner/run.py --task-id <task-id> --resume`.
6. The runner's exit code is `0` only when verifier PASS + judge PASS + learner
   + report all completed; `2` means interrupted; `3` means stopped after the
   maximum failed rounds without PASS.

## Generic fallback (manual, weaker)

For tools **without** native subagents:

1. Start a **new session** per role.
2. Point the agent at the role file under `core/roles/<role>.md` (or the
   installed copy) and the current `.maw/handoffs/<task-id>/` files.
3. The agent writes its output handoff file, then stops.
4. You start the next role session yourself.

This is **manual and weaker** than native subagents: no automatic parallel
dispatch, no enforced tool isolation, and easy to skip steps. Prefer a
platform adapter when available.

## Handoff file rules

- Write complete, self-contained Markdown. Next roles may have **no** prior chat.
- Include absolute or repo-relative paths to files you created or changed.
- On FAIL, include commands run, exit codes, and relevant output excerpts.
- Never delete prior round handoffs; append a `## Round N` section instead.
  The latest round's verdict is the one that counts.
- Verdict lines must be unambiguous: `Verdict: PASS` or `Verdict: FAIL` for the
  verifier, `Overall: PASS` or `Overall: FAIL` for the judge. Never leave the
  `PASS | FAIL` placeholder as the final verdict.

## Resuming after interruption

If the run stops for quota/rate-limit exhaustion, a crash, or a user pause:

1. Leave existing handoffs in place; never fabricate a role's output.
2. Append `## Interrupted` to the active role's handoff (create the file if
   needed) with: last completed step, next role to run, and any pending FAIL
   evidence. Keep `round.txt` at the current round.
3. Tell the user how to resume (free quota reset, switch model in
   `config/models.yaml`, or upgrade plan).
4. On resume, read `request.md`, `criteria.md`, `plan.md`, `round.txt`, and the
   latest handoffs, then continue with the recorded next role.
