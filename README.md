# multi-agent-workflow

Open-source **template** that adds a multi-agent engineering workflow to any
repository, for any AI coding tool. It ships **process only** — roles, loop,
adapters, a host-independent runner, and an installer — not product features.
You can run the loop on one host tool's native subagents, or **without any host
agent** by assigning each role its own platform and model.

**Supported first:** Cursor, Claude Code, OpenAI Codex, Google Antigravity,
OpenCode. New platforms are one adapter away (`CONTRIBUTING.md`).

## Problem

Single-agent coding chats blur planning, implementation, and verification.
Evals get written after the fact (or never). Mistakes do not become durable
rules. Tools differ in how they store instructions and subagents, so teams
copy-paste brittle prompts per IDE.

## Loop

```text
request → criteria → eval-writer → worker(s) → verifier → judge → learner → report
```

On FAIL, evidence returns to a worker. Stop after at most **3** failed rounds
(runner default **2**) and ask the human. Never report **done** without
**PASS** from both verifier and judge.

## Roles

Each role runs in a fresh context and talks to the others only through
`.maw/handoffs/<task-id>/` files. Source of truth: `core/roles/*.md`.

| Role | What it does | Hard limits |
|---|---|---|
| **orchestrator** | Turns the request into numbered acceptance criteria (`criteria.md`) and an ordered plan (`plan.md` + `plan.json`), dispatches the rest of the loop, and writes the final `report.md`. | Never writes product code or evals. At most **3 workers** in parallel, with **non-overlapping** file scopes. Owns `round.txt`. |
| **eval-writer** | Writes executable evals and a criterion-mapped checklist under `evals/<task-id>/` **before** any implementation code, then summarizes them in `eval-writer.md`. | Never implements product code; never edits existing tests or evals. |
| **worker** | Implements one scoped task from the plan inside its declared file scope, makes the evals pass, and records what changed, how to verify, and any blockers in `worker-<n>.md`. On rework rounds it fixes the root cause of the FAIL evidence. | Must not edit or weaken evals/tests, delete or skip failing tests, or widen its scope. |
| **verifier** | In a fresh context, runs build / typecheck / lint / tests (or SKIP with a reason when a gate does not exist) and exercises the real user flow. Writes `verifier.md` with an unambiguous `Verdict: PASS` or `Verdict: FAIL` plus evidence. | Never fixes code; read-only. Never skips a gate silently or fakes PASS. |
| **judge** | Scores **every** acceptance criterion PASS/FAIL with evidence, cross-checks eval coverage, and writes `judge.md` with `Overall: PASS` or `Overall: FAIL`. | Never fixes code; read-only. A missing critical check is a FAIL or a called-out gap. |
| **learner** | After PASS — or after the loop stops following a FAIL — records real mistakes, root causes, and prevention rules in the lessons section of `AGENTS.md`, merging duplicates and removing stale entries, summarized in `learner.md`. | Never invents lessons, never edits product code, keeps at most **50** lessons. |

```mermaid
flowchart LR
  R[request] --> C[criteria]
  C --> E[eval-writer]
  E --> W[worker ≤3]
  W --> V[verifier]
  V --> J[judge]
  J -->|PASS| L[learner]
  J -->|FAIL rounds&lt;3| W
  J -->|FAIL rounds=3| H[ask human]
  L --> P[report]
```

## 5-minute quickstart

Requires **Python 3.10+**.

```bash
# from this repository
python install/install.py --target /path/to/your/repo --platform cursor --platform claude-code --yes
```

Interactive (asks which platforms; never overwrites without confirmation):

```bash
python install/install.py --target /path/to/your/repo
```

Then run the loop in either mode.

**Mode A — host-native adapters (optional).** In your AI tool:

1. Open the target repo.
2. Ask the agent to run as **orchestrator** (or invoke the `orchestrator` subagent).
3. Give a small task (see `examples/tiny-todo`).

**Mode B — host-independent runner (recommended when mixing platforms).** From
any terminal, no host agent needed:

```bash
cd /path/to/your/repo
python runner/run.py --request "Add a clear command to the todo CLI"
```

The runner takes care of the whole loop and exits `0` only when verifier PASS +
judge PASS + learner + report all completed. See
[Host-independent runner](#host-independent-runner-not-tied-to-a-host-agent).

Fill in project commands under `AGENTS.md`. Configure each role's platform and
model in `config/models.yaml` (placeholders default to `inherit` — **no
hardcoded model names**).

## Plans, quota, and model choices

- **No plan gating.** The workflow never checks free vs paid plan and never
  requires a specific model. `inherit` uses your current session model, so the
  default works with whatever your account provides.
- **Free plans:** the loop runs normally while tokens/quota/rate limits last.
  If a role cannot run because quota is exhausted, the run pauses cleanly: the
  active handoff gets an `## Interrupted` note (last completed step + next
  role), `round.txt` stays accurate, and you are told how to resume (quota
  reset, switch model, or upgrade). Verifier/judge are never skipped and PASS
  is never faked.
- **Paid plans:** the loop continues through all roles and rounds without
  pausing for cost. Only the safety gates (destructive actions, paid services,
  production changes, pushing) and the round limit stop it.
- **You choose the platform and the model per role.** Under the
  host-independent runner, `roles.<role>.platform` selects which platform's
  headless CLI runs that role, and `roles.<role>.model` selects the model passed
  to it. Models also work as per-platform overrides (`models.<platform>`) for
  the native adapters:

```yaml
roles:
  orchestrator:
    platform: claude-code
    model: opus
  eval-writer:
    platform: openai-codex
    model: inherit
  worker:
    platform: cursor
    model: inherit
  verifier:
    platform: google-antigravity
    model: gemini-3.1-pro-high
  judge:
    platform: claude-code
    model: opus
  learner:
    platform: claude-code
    model: haiku
```

Platform ids: `cursor`, `claude-code`, `openai-codex`, `google-antigravity`,
`opencode`.
The workflow does not verify that a model is included in your plan; if you pick
one your plan lacks, the platform itself rejects it. Models count toward the
same plan usage limits as any other session on that platform.

There are two execution modes:

- **Host-independent runner** (`runner/run.py`, recommended for mixing): the
  runner starts a fresh headless CLI process per role on the platform assigned
  to that role (`claude -p`, `codex exec`, `agy -p`, `cursor-agent -p`,
  `opencode run`), with that role's model. The loop never depends on any host
  agent, so different
  roles can genuinely run on different platforms and models. The runner needs
  the relevant CLI installed and logged in. `inherit` omits `--model` so the
  platform's own default/current model is used.
- **Host-native adapters** (optional): one host tool runs all roles as its own
  subagents. Native subagents belong to their host tool, so one `orchestrator`
  run cannot dispatch another platform's subagent; each installed platform runs
  the whole loop with its own agents and your per-role model choices. A Claude
  Code host runs its subagents on Claude models available to your Claude Code
  account/provider (aliases such as `sonnet` / `opus` / `haiku` / `fable`, full
  Claude model IDs, or whatever your Bedrock / Vertex / Foundry / LLM gateway
  exposes); a Codex host runs on models offered to Codex; Antigravity runs on
  its available tiers; Cursor runs on models configured in Cursor; OpenCode
  runs on any provider/model you have configured in OpenCode
  (`provider/model` or `provider/model#variant`, see `opencode models`).

For host-native adapters, after editing `config/models.yaml`, re-run the
installer for the affected platforms and confirm the overwrite prompts (or pass
`--force`, which writes `.bak` files). Antigravity native agent files accept
only tiers (`inherit` / `flash` / `pro`); other values map to `inherit`.
OpenCode native agent files accept `inherit` (omits `model:`, so OpenCode
inherits the parent session's model) or any OpenCode model selector
(`provider/model#variant`).

## Host-independent runner (not tied to a host agent)

`runner/run.py` is installed into every target repo (any platform selection
including generic). It is a self-contained, standard-library-only Python 3.10+
script that dispatches the loop in `core/loop.md`.

First assign a platform to each role in `config/models.yaml` (or just set
`runner.default_platform: claude-code` under `runner:` to start with one
platform for every role). The shipped defaults leave role platforms unset so
nothing is presumed about which CLIs you have installed. See the commented
mixed-platform example at the top of `config/models.yaml`:

```yaml
roles:
  orchestrator:
    platform: claude-code
    model: opus
  eval-writer:
    platform: openai-codex
    model: inherit
  worker:
    platform: cursor
    model: inherit
  verifier:
    platform: google-antigravity
    model: gemini-3.1-pro-high
  judge:
    platform: claude-code
    model: opus
  learner:
    platform: claude-code
    model: haiku

runner:
  max_rounds: 2          # 1-3; lower = fewer rework passes and fewer tokens
  timeout_seconds: 1800
  # default_platform: claude-code   # used when a role omits `platform`
  # platforms:                      # optional CLI path / extra flags per platform
  #   claude-code:
  #     command: claude
  #     extra_args: ""
```

### Test locally with OpenCode models only

To try the whole loop on your machine with OpenCode and a different model per
role, first list the model selectors your OpenCode install offers
(`opencode models`) and confirm providers are logged in (`opencode auth list`).
Then set every role to `opencode` in `config/models.yaml`:

```yaml
roles:
  orchestrator:
    platform: opencode
    model: inherit          # OpenCode's configured default model
  eval-writer:
    platform: opencode
    model: provider/model-a#high
  worker:
    platform: opencode
    model: provider/model-b
  verifier:
    platform: opencode
    model: inherit
  judge:
    platform: opencode
    model: provider/model-c#high
  learner:
    platform: opencode
    model: provider/model-a

runner:
  platforms:
    opencode:
      command: opencode
      extra_args: ""        # e.g. "--standalone" for the desktop-bundled CLI
```

`model: inherit` omits `--model`, so OpenCode uses its configured default;
`models.opencode` under a role works as a per-platform override too. If
`opencode` is not on your PATH (the desktop app may only bundle
`opencode-cli.exe`), point `runner.platforms.opencode.command` at the full path
(use forward slashes on Windows, e.g.
`C:/Users/you/AppData/Local/Programs/ai.opencode.desktop/resources/opencode-cli.exe`).

```bash
python runner/run.py --dry-run
python runner/run.py --request "..." --task-id try-opencode
```

The runner calls `opencode run --auto --archived [--model <selector>]` with the
role prompt on **stdin**. `--auto` approves permissions not explicitly denied
(needed for unattended runs); `--archived` keeps scripted sessions out of your
session list. Run a single small task first: every role call consumes your
OpenCode provider's quota/tokens.

To run the opt-in end-to-end test with a different free OpenCode model at each
level (against a temporary copy of `examples/tiny-todo`):

```bash
MAW_OPENCODE_REAL_TEST=1 python -m unittest tests.test_opencode_real -v
```

It is skipped unless the environment variable is set, consumes free-tier usage,
and requires a CLI that supports `run --archived` (set
`MAW_OPENCODE_COMMAND` to the desktop-bundled `opencode-cli.exe` if the
`opencode` on your PATH is older).

### Run the loop

```bash
# see what would run, and with which CLI/model, without calling a model
python runner/run.py --dry-run

# start a new task (task id defaults to a slug of the request)
python runner/run.py --request "Add a clear command to the todo CLI" --task-id add-clear-command
python runner/run.py --request-file task.md

# resume after quota/rate limit, timeout, or any protocol error you fixed
python runner/run.py --task-id add-clear-command --resume

# override every role's platform for one run, or cap the rounds (1-3)
python runner/run.py --request "..." --platform claude-code --max-rounds 2
```

The runner:

- runs each step as a **fresh process** on `roles.<role>.platform` (fallback
  `runner.default_platform`, then `--platform`) using `roles.<role>.model`;
  `inherit` omits `--model`. Platform dispatch is `claude -p`, `codex exec -`,
  `agy -p`, `cursor-agent -p`, or `opencode run --auto --archived`; `opencode`,
  `claude`, and `codex` receive the prompt on stdin, `cursor` and `agy` as an
  argument;
- writes `request.md`, `round.txt`, `state.json`, and per-call logs under
  `logs/` in `.maw/handoffs/<task-id>/`; role prompts embed the role text from
  `core/roles/<role>.md` and the rules to coordinate only through handoffs;
- enforces the state machine: orchestrator plan → eval-writer → 1–3 workers →
  verifier → judge → learner → orchestrator report. Verifier FAIL goes straight
  to a rework worker with the failure evidence (judge is skipped that round);
  judge FAIL goes to a rework worker with judge evidence. Rounds increment up to
  `runner.max_rounds` (default 2, capped at 3);
- validates `plan.json`: 1–3 tasks, each with a non-empty title/instructions and
  non-overlapping `files` scopes. If `plan.json` is missing, one worker follows
  `plan.md`;
- scores the **last** unambiguous `Verdict: PASS|FAIL` / `Overall: PASS|FAIL`
  line in `verifier.md` / `judge.md` (roles append `## Round N` sections). An
  unfilled `PASS | FAIL` placeholder is a protocol error, never a PASS;
- on quota/rate limit, non-zero CLI exit, timeout, or Ctrl+C: appends an
  `## Interrupted` note to the active handoff (last completed step, next role,
  pending FAIL evidence, resume command), saves `state.json` with
  `status: "interrupted"`, and exits `2`. `--resume` continues at the same step
  and keeps the stored `--platform` override;
- never simulates a result and never claims done without an observed verifier
  PASS and judge PASS.

Exit codes:

| Code | Meaning |
|---|---|
| `0` | Done: verifier PASS + judge PASS + learner + report completed (or task was already done) |
| `1` | Config or protocol error (missing platform assignment, unknown platform, CLI not found, invalid/overlapping/more than 3 tasks in `plan.json`, missing handoff, missing/ambiguous verdict). Fix and `--resume` |
| `2` | Interrupted: quota/rate limit, non-zero CLI exit, timeout, or Ctrl+C. `--resume` after the quota resets or after changing the role's platform/model in `config/models.yaml` |
| `3` | Stopped after `max_rounds` failed rounds without PASS. Learner and report ran; the report says NOT DONE and asks the human to decide |

`--dry-run` prints each role's resolved platform, model, and CLI (with PATH
lookup) and runs nothing. Under the runner, roles cannot ask questions
interactively; the orchestrator records explicit assumptions in `criteria.md`
and any role records blockers in its handoff, which the human reviews after the
run.

**Test status:** the runner's config parsing, invocation building for all five
platforms (including an all-OpenCode loop with a different model per role),
state machine, rework rounds, max-round stop, interruption/resume, and protocol
errors are covered by automated tests using a **fake CLI**
(`tests/test_runner.py`). **No real CLI/model run of the runner has been
executed yet**, so real end-to-end runs are **untested** on every platform.

## Design

| Piece | Role |
|-------|------|
| `core/` | Platform-neutral Markdown roles + loop + handoff protocol |
| `adapters/` | Generate native files from `core/` — never hand-maintain copies |
| `AGENTS.md` | Shared instructions + lessons (learner updates) |
| `config/models.yaml` | Per-role platform + model selection (optional per-platform overrides) |
| `runner/run.py` | Host-independent dispatcher: runs each role as a fresh headless CLI process on its configured platform/model |
| `install/` | macOS / Linux / Windows installer with safe merge |
| `.maw/handoffs/` | Durable artifacts between roles (`state.json` + `logs/` under the runner) |

**Generic fallback:** tools without subagents run each role in a **separate
session** and pass handoffs through files. This is **manual and weaker** than
native adapters (see `.maw/GENERIC_FALLBACK.md` after install).

## Platform support

| Capability | Cursor | Claude Code | OpenAI Codex | Google Antigravity | OpenCode | Generic |
|---|---|---|---|---|---|---|
| Shared instructions | `AGENTS.md` (root/nested) | `.claude/rules/multi-agent-workflow.md` points to `AGENTS.md`; native `AGENTS.md` read needs v2.1.277+ and no `CLAUDE.md` | `AGENTS.md` | `AGENTS.md` | `AGENTS.md` (auto-loaded) | Manual |
| Native agent files | `.cursor/agents/*.md` | `.claude/agents/*.md` | `.codex/agents/*.toml` | `.agents/agents/*.md` | `.opencode/agents/*.md` | `core/roles/*.md` |
| Subagents | Yes | Yes | Yes | Yes | Yes | No |
| Parallel workers | Yes (cap 3 in protocol) | Yes | Yes (`[agents] max_concurrent_threads_per_session = 3`; merged into existing config) | Yes | Yes (cap 3 in protocol) | Sequential sessions |
| Readonly verifier/judge | `readonly: true` | tool allowlist (`Read, Grep, Glob, Bash`); Bash can still write and parent permission mode overrides | **Prompt only** — custom agents inherit parent sandbox/approvals and cannot set their own read-only sandbox | tool allowlist + `commandExecutionPolicy: sandbox`; inherits parent scopes | `permissions`: `edit` denied except `.maw/handoffs/`; shell stays available for tests and can still write files | Honor system only |
| Model config (native) | `inherit` or model ID | `inherit`, aliases, or full ID | model ID + reasoning effort | tiers only: `inherit` / `flash` / `pro` | `inherit`, `provider/model`, or `provider/model#variant` | Not enforced |
| Runner CLI (headless) | `cursor-agent -p --force --trust` | `claude -p` (+ per-role `--allowedTools`) | `codex exec -` (`read-only` for verifier/judge) | `agy -p` (+ `--print-timeout`) | `opencode run --auto --archived` (prompt on stdin; no CLI read-only flag) | N/A |
| **Real full loop (native subagents)** | **untested** | **untested** | **untested** | **untested** | **untested** | **N/A** (manual fallback) |
| **Real full loop (runner, real CLIs)** | **untested** | **untested** | **untested** | **untested** | **untested** | **N/A** |
| **Runner logic (fake CLI)** | **unit-tested** | **unit-tested** | **unit-tested** | **unit-tested** | **unit-tested** | **unit-tested** |
| **Installer / generated files** | **unit-tested** | **unit-tested** | **unit-tested** | **unit-tested** | **unit-tested** | **unit-tested** |

Docs checked **2026-12-27**:

- Cursor: [subagents](https://cursor.com/docs/subagents), [rules](https://cursor.com/docs/context/rules)
- Claude Code: [subagents](https://code.claude.com/docs/en/sub-agents), [memory / AGENTS.md](https://code.claude.com/docs/en/memory), [parallel agents](https://code.claude.com/docs/en/agents)
- OpenAI Codex: [subagents](https://developers.openai.com/codex/subagents), [AGENTS.md](https://developers.openai.com/codex/agent-configuration/agents-md), [config reference](https://developers.openai.com/codex/config-reference)
- Google Antigravity: [subagents](https://antigravity.google/docs/subagents), [rules](https://antigravity.google/docs/rules), [permissions](https://antigravity.google/docs/permissions)
- OpenCode: [agents](https://opencode.ai/docs/agents/), [permissions](https://opencode.ai/docs/permissions/), [config](https://opencode.ai/docs/config/)

**Test status details:** No platform has a verified real full-loop run yet —
neither through native subagents nor through the runner with real CLIs. A
handoff set under `.maw/handoffs/add-clear-command/` predates the adapter
fixes and could not be verified as a live platform run, so Cursor is not marked
tested. Installer merges, overwrite protection, generated-file sync, per-role
platform/model resolution, and the example app are covered by automated tests,
which CI runs on Ubuntu, Windows, and macOS with Python 3.10–3.13. The runner's
full loop (mixed per-role platform/model dispatch, PASS, verifier/judge FAIL →
rework, 3-round stop, quota/timeout interruption + `--resume`, protocol errors,
`plan.json` validation) is covered by automated tests with a fake headless CLI
(`tests/test_runner.py`), not by real model calls. The OpenCode adapter output
was additionally loaded by the real `opencode-cli` v2.5.1 (`opencode debug
agents`, no model call): all six agents, their permissions, and
`provider/model#variant` / omitted (`inherit`) model fields parsed as intended.
That is still not a model run. A platform may be marked **tested** only after a
real loop run is observed and recorded. Running real CLIs consumes plan
quota/tokens and needs your explicit go-ahead.

## Cost warnings

- Each subagent (and each runner role process) has its **own** context and
  token usage. Parallel workers multiply cost; under the runner, workers are
  dispatched sequentially (one fresh CLI process each), and every round adds
  full verifier/judge passes.
- Verifier + judge add full passes even when workers were cheap.
- Failed rounds (up to `runner.max_rounds`, default 2, max 3) re-run workers and
  verification — budget accordingly.

### Token-saving checklist

- Use a **strong model for orchestrator/judge** (prevents rework) and
  **cheaper/free models for eval-writer, learner, and mechanical workers**.
- Prefer lower reasoning variants where supported (e.g.
  `provider/model#low`; Codex `model_reasoning_effort`).
- Keep `runner.max_rounds` at **1-2** for most tasks; pass `--max-rounds 3`
  only when rework is genuinely expected.
- Let the orchestrator plan **1 worker task** by default; split into 2-3 only
  for independent, non-overlapping scopes.
- Keep handoffs, criteria, evals, and evidence concise — every later role
  re-reads them. Do not paste large logs or full files into handoffs.
- Adapters no longer embed `loop.md` / `handoff.md` in every agent file; roles
  point at `core/loop.md` / `core/handoff.md` and read only relevant sections.
- Do not run the full loop for trivial one-line changes; use a single chat.

## Limitations

- Adapters encode **today’s** native formats; vendors change schemas. Re-verify
  fields before relying on them.
- Prompt rules are not a security boundary — use each tool’s real permission system.
- **Codex:** custom agent files cannot override sandbox or approval policy, so
  the verifier and judge are read-only by prompt only. The installer merges the
  `[agents]` worker cap into an existing `.codex/config.toml` (preserving
  unrelated settings and comments, backing up to `.bak`); if the file cannot be
  merged safely it is left unchanged with a warning.
- **Claude Code:** when the repo already has `CLAUDE.md`, Claude Code does not
  auto-read `AGENTS.md`. The adapter installs
  `.claude/rules/multi-agent-workflow.md` (auto-loaded) pointing at `AGENTS.md`,
  without editing your `CLAUDE.md`. Native `AGENTS.md` reading also requires
  Claude Code v2.1.277+.
- **Cursor:** subagents share the checkout unless you ask for isolation;
  `readonly: true` blocks edits and state-changing shell commands.
- **Antigravity:** models map to tiers (`inherit` / `flash` / `pro`), not
  arbitrary IDs; subagents inherit parent permission scopes and bubble approval
  requests up.
- **OpenCode:** agent files use the **V2** schema (`permissions` list with
  `action` / `resource` / `effect`; `shell` and `subagent` action names). The
  installed native agents deny `edit` outside handoffs (and `evals/` for
  workers) and give the orchestrator access only to the five workflow
  subagents, but `shell` still runs with your user's filesystem authority, so
  prompt rules remain the first line of defense. `opencode run` has no
  CLI-level read-only or tool-allowlist flag, so under the runner the
  verifier/judge read-only rule is **prompt only** (`--auto` approves
  non-denied permissions). The bundled desktop CLI may not be on `PATH`; set
  `runner.platforms.opencode.command` to the executable path. Runner flags were
  checked against `opencode-cli` v2.5.1, and `opencode run` takes the prompt on
  stdin and stores sessions in your OpenCode history unless `--archived` is
  passed (the runner passes it).
- **Generic mode** will not stop a model from editing files outside its role,
  and the installer will not overwrite existing `core/` or `.maw/` files unless
  you confirm or pass `--force` (a `.bak` is written first).
- Adapters do not validate model IDs or plan entitlements; unsupported choices
  are rejected by the platform. Free-plan quota exhaustion pauses the run and
  requires the user to resume — the workflow cannot run past the plan's limit.
- **Runner:** headless CLI flags were built against the CLI versions installed
  at the time (`claude` 2.1.x, `codex` 0.139.0, `agy` 1.0.8, `opencode-cli`
  v2.5.1, `cursor-agent` per its docs); vendors change flags, so re-check
  `--help` if a call fails and use `runner.platforms.<id>.extra_args` to adapt.
  Real CLI runs are untested. `cursor-agent` must be installed separately from
  the Cursor IDE. The Antigravity runner call does not pass
  `--dangerously-skip-permissions` by default (add it via `extra_args` only if
  you accept fully unattended runs); likewise the runner relies on each CLI's
  own headless permission model, and for OpenCode it passes `--auto` (approves
  permissions that are not explicitly denied). On Windows, CLIs installed as
  `.cmd` shims (e.g. npm-installed `cursor-agent`) can mangle command-line
  arguments containing newlines or special characters; `claude`, `codex`, and
  `opencode` receive their prompt on stdin, but `cursor` and `agy` receive it
  as an argument. Workers under the runner run sequentially, not in parallel.
  The runner cannot answer interactive prompts;
  roles must record blockers/assumptions in handoffs instead. `runner/run.py` is
  fetched into the target repo at install time, so re-run the installer (or copy
  the file) after updating the template.
- This repo does **not** auto-publish or push; you control remotes.

## Example

`examples/tiny-todo` is a tiny in-memory todo CLI used to exercise the loop.

```bash
cd examples/tiny-todo
python -m tiny_todo add "write evals first"
python -m tiny_todo list
python -m unittest discover -s tests -v
```

## Development / CI

```bash
python -m unittest discover -s tests -v
```

CI runs the unit tests on Ubuntu, Windows, and macOS (Python 3.10–3.13). The
suite regenerates every adapter into a temp dir and fails if checked-in
generated files drift from `core/`, tests safe `AGENTS.md` / Codex config /
generic-fallback merging, exercises the installer CLI against empty and
existing-repo fixtures, and runs the host-independent runner end-to-end against
a fake headless CLI for every platform's invocation format. The example app
tests run in the same job.

## License

MIT — see `LICENSE`.
