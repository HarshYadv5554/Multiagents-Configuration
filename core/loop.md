# Multi-Agent Engineering Loop

Platform-neutral protocol. Adapters wrap these roles in native agent files, and
the host-independent runner (`runner/run.py`) executes the same loop with each
role on its configured platform. Orchestrators must follow this loop exactly.

## Flow

```text
request
  → criteria (orchestrator)
  → eval-writer
  → worker(s)          # ≤3 in parallel; never same files
  → verifier           # fresh context; PASS | FAIL + evidence
  → judge              # PASS | FAIL per criterion + evidence
  → learner            # update AGENTS.md lessons
  → report
```

On **FAIL** from verifier or judge: return evidence to a worker, then re-run
verifier → judge. Stop after **3 failed rounds** and ask the user.

Never report **done** without **PASS** from both verifier and judge.

## Orchestrator duties

1. Clarify the request; ask if acceptance criteria are ambiguous.
2. Write acceptance criteria to `.maw/handoffs/<task-id>/criteria.md`.
3. Delegate **eval-writer** before any product code.
4. Split work into tasks with **non-overlapping file scopes**.
5. Run at most **3 workers** in parallel.
6. Never write product code yourself.
7. After workers finish, run **verifier**, then **judge**, then **learner**.
8. Emit a final report under `.maw/handoffs/<task-id>/report.md`.

## Safety gates (all roles)

Ask the user before:

- Destructive actions (delete, reset, force-push, drop data)
- Paid services or spending money
- Production changes
- Pushing to a remote

## Host-independent runner (not tied to a host agent)

The loop must not depend on the host IDE or its native subagents. The runner
(`runner/run.py`) is a deterministic dispatcher: for every step it starts a
fresh headless CLI process on the platform assigned to that role
(`roles.<role>.platform` in `config/models.yaml`, else `runner.default_platform`,
else `--platform`) using that role's model. Different roles can therefore run
on different platforms and models.

- The runner enforces the flow, the 3-worker cap, non-overlapping file scopes
  from `plan.json`, the 3-round limit, and verdict parsing.
- Roles never call each other; they coordinate only through
  `.maw/handoffs/<task-id>/` files and `state.json`.
- Verifier and judge verdict lines must be unambiguous: `Verdict: PASS|FAIL`
  and `Overall: PASS|FAIL`. A placeholder or both verdicts is a protocol error.
- On verifier FAIL the runner sends evidence straight to a rework worker (judge
  is not called that round); on judge FAIL it sends judge evidence to a rework
  worker. Both count toward the 3-round limit.
- Host-native adapters remain optional: one host tool may instead run all roles
  as its own subagents, with host-bound models.

## Plans, quota, and interruptions

The workflow behaves the same on free and paid plans. It does not check plan
type, model entitlement, or remaining quota. The user chooses which platform(s)
to install, which platform runs each role under the host-independent runner,
and which model each role uses in `config/models.yaml` (optionally per
platform); honor that configuration.

- **Paid plan:** keep running through the loop and rounds without pausing for
  cost. Only the safety gates above and the 3-round limit stop you.
- **Free plan:** keep running while the platform's quota/tokens/rate limit
  allow it. If a model call is refused for quota or rate limits, stop cleanly
  and tell the user. Do not skip verifier or judge, weaken evals, or claim done.
- **On any interruption** (quota, rate limit, crash, user pause): leave the
  handoffs in place, append an `## Interrupted` note to the active handoff with
  the last completed step and next role, keep `round.txt` accurate, and ask the
  user to resume, switch model, or upgrade. Resuming continues from that step.
  Under the runner this state is persisted in `state.json`; resume with
  `python runner/run.py --task-id <task-id> --resume`.

## Done criteria

A task is complete only when:

1. Verifier returned **PASS** with evidence
2. Judge returned **PASS** on every acceptance criterion with evidence
3. Learner finished (or recorded “no new lessons”)
4. Report is written

## Round limit

| Round | Action |
|-------|--------|
| 1–3 | FAIL → worker with evidence → verifier → judge |
| >3 | Stop. Ask the user how to proceed. Do not claim done. |
