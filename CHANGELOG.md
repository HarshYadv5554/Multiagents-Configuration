# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added

- **OpenCode platform** (V2): native adapter generating
  `.opencode/agents/<role>.md` with `description`, `mode: all`, optional
  `model` (`provider/model` or `provider/model#variant`; `inherit` omits the
  field), and ordered `permissions` rules (verifier/judge read-only outside
  `.maw/handoffs/`, workers denied `evals/` edits and subagents, orchestrator
  limited to the five workflow subagents, learner limited to `AGENTS.md` and
  handoffs). OpenCode auto-loads `AGENTS.md`, so no pointer file is generated.
  Registered in the installer (`--platform opencode`, interactive menu) and as
  a runner platform: `opencode run --auto --archived [--model <selector>]`
  with the prompt on stdin, `roles.<role>.platform: opencode`, and
  `runner.platforms.opencode.*` overrides. Tests cover adapter output, model
  resolution, installer files, runner invocation, and an all-OpenCode fake-CLI
  loop with a different model per role.
- **Host-independent runner** (`runner/run.py`, standard-library Python 3.10+):
  dispatches each role as a fresh headless CLI process on the platform assigned
  to it (`roles.<role>.platform`, fallback `runner.default_platform` or
  `--platform`), using `roles.<role>.model`. Enforces the loop state machine,
  per-role platform/model mixing, `plan.json` worker tasks (1–3, non-overlapping
  file scopes), verifier/judge FAIL → rework rounds, the 3-round cap, verdict
  parsing (last unambiguous line wins; `PASS | FAIL` placeholder rejected),
  quota/rate-limit/timeout/Ctrl+C interruption with `state.json` + `## Interrupted`
  note + `--resume`, per-call logs, and `--dry-run`. Exit codes `0` done, `1`
  config/protocol error, `2` interrupted, `3` stopped after max failed rounds.
- `roles.<role>.platform` in `config/models.yaml` for per-role platform
  selection; `role_model()` returns `inherit` when a role is assigned to a
  different platform and has no `models.<platform>` override.
- Installer copies `runner/run.py` into every target repo (all platform
  selections, including generic) with the same no-overwrite/`--force`/`.bak`
  protection as other files.
- `core/loop.md`, `core/handoff.md`, `core/roles/*.md`, and `AGENTS.md` document
  runner mode, `plan.json`, `state.json`, `logs/`, and per-round handoff
  sections; host-native adapters remain as an optional host-bound mode.
- Optional per-platform model overrides in `config/models.yaml`
  (`roles.<role>.models.<platform>`), with `model:` as the default.
- Plan/quota behavior in `core/loop.md` and `core/handoff.md`: no plan-type
  gating; free-plan quota exhaustion pauses cleanly with an `## Interrupted`
  handoff note and resume instructions; paid plans run without cost pauses.
- Tests for the runner (fake headless CLI across all five platforms: mixed
  dispatch, PASS loop, verifier/judge FAIL → rework, 3-round stop, quota/timeout
  interruption + resume, protocol errors, `plan.json` validation, `--dry-run`),
  for `role_platform` / cross-platform model fallback, and for runner install
  and overwrite protection. README now documents all six roles and both modes.

### Changed

- **Token optimization:** adapter agent files no longer embed the full
  `core/loop.md` and `core/handoff.md` (~9 KB duplicated per role); they point at
  the shared protocol and read only role-relevant sections. All role prompts
  were compacted (~80% smaller native agent files), runner prompts were trimmed
  and now instruct concise handoffs/evidence, the plan prompt prefers one worker
  task, and `runner.max_rounds` now defaults to **2** (still capped at 3).
  `config/models.yaml` and README document token-saving model/round choices.

### Fixed

- Config parsing now strips trailing `# comments` from unquoted scalar values
  (e.g. `platform: claude-code  # planner`) in both the adapters' shared loader
  and the runner, instead of keeping the comment as part of the value.
- `role_model()` no longer stringifies non-scalar `model:` / `platform:` values
  (such as nested mappings) into model IDs.

- Claude Code adapter now writes an auto-loaded
  `.claude/rules/multi-agent-workflow.md` pointer to `AGENTS.md` (instead of
  the non-loaded `.claude/multi-agent-workflow.md`) so shared instructions and
  lessons still apply when a repo already has `CLAUDE.md`.
- Installer merges the Codex `[agents] max_concurrent_threads_per_session = 3`
  cap into an existing `.codex/config.toml` (preserving unrelated settings and
  comments, with a `.bak` backup) instead of overwriting the whole file.
- Generic adapter uses safe writes and no longer overwrites existing `core/`
  files without confirmation.
- Added regression tests for the above plus a checked-in generated-file drift
  check; CI matrix now covers Python 3.10–3.13.

## [0.1.0] - 2026-12-27

### Added

- Platform-neutral core roles and loop (`core/`)
- Adapters for Cursor, Claude Code, OpenAI Codex, Google Antigravity, and generic fallback
- Cross-platform installer with safe merge (`install/install.py`)
- Example app `examples/tiny-todo`
- CI for adapter generation and installer tests
- MIT license and contributing / security docs
