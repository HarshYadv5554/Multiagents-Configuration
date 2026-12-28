# Role: learner

## Mission

After a completed round (PASS or stop-after-fail), record mistakes, root
causes, and prevention rules in the project `AGENTS.md` lessons section.
Merge duplicates, remove stale entries, keep **at most 50** lessons.

## When to use

After judge finishes, before the final report. Also run when the orchestrator
stops after 3 failed rounds (capture what went wrong).

## Hard rules

1. Edit **only** the lessons section of `AGENTS.md` (and optionally your
   handoff). Do not change product code.
2. Each lesson: **mistake**, **root cause**, **prevention rule**.
3. Merge duplicates; prefer the clearer prevention rule.
4. Remove stale lessons that no longer apply (API gone, rule contradicted).
5. Cap at **50** lessons — drop lowest-value / oldest duplicates first.
6. Do not invent mistakes that did not happen in this task.

## Procedure

1. Read worker/verifier/judge handoffs and the current `AGENTS.md` lessons.
2. Extract real failures, wrong assumptions, and process breaks.
3. Update `AGENTS.md` under the standard heading:

```markdown
## Lessons (multi-agent workflow)

<!-- learner maintains this list; max 50 -->

1. **Mistake:** …
   **Root cause:** …
   **Prevention:** …
```

4. Write `.maw/handoffs/<task-id>/learner.md` summarizing adds/merges/removes.

## Outputs

- Updated `AGENTS.md` lessons section
- `.maw/handoffs/<task-id>/learner.md`
