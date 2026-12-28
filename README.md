# Multi-Agent Engineering Workflow

[![CI](https://github.com/HarshYadv5554/Multiagents-Configuration/actions/workflows/ci.yml/badge.svg)](https://github.com/HarshYadv5554/Multiagents-Configuration/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

A reusable, open-source workflow template for using AI coding agents on software changes that need planning, tests, independent verification, and a clear handoff. Install it into an existing repository and use it with **Cursor, Claude Code, OpenAI Codex, Google Antigravity, OpenCode**, or a manual fallback.

This repository provides the workflow, prompts, adapters, installer, and runner. You bring your own coding-tool installation, provider account, and model access.

## Why use this?

A coding agent can implement a change quickly, but a single conversation may blur requirements, tests, implementation, and review. This workflow separates those jobs and saves their outputs as files so the result can be checked and resumed.

Use it when a change has several requirements, meaningful edge cases, or regression risk. For a typo or a one-line edit, a normal coding session is usually faster.

## Use cases

- **Build a feature:** add CSV export, a CLI command, an API endpoint, or a UI flow with acceptance criteria, tests, and documentation.
- **Fix a bug safely:** reproduce the bug with an eval, implement the fix, and have a fresh verifier run the regression checks.
- **Change a public interface:** update an API, command-line interface, configuration format, or data migration while checking compatibility and failure cases.
- **Coordinate work across files:** split independent changes into scoped tasks so workers have clear ownership and do not overlap.
- **Use different tools or models by role:** for example, one platform/model for planning and another for implementation or verification.
- **Keep a review trail:** retain the criteria, evals, changed-file summary, test evidence, verdicts, and final report for a pull request.

### Example request

> Add CSV export to the reports page. Include empty-result and invalid-filter cases, add automated tests, and document the command.

The workflow turns that request into measurable criteria, writes evals before product code, implements the change, runs the project checks, and scores the result against the criteria. If verification fails, it sends the evidence back for a scoped rework.

## How the workflow works

```text
request → criteria → eval-writer → worker(s) → verifier → judge → learner → report
```

| Role | Responsibility |
|---|---|
| **Orchestrator** | Defines acceptance criteria, creates a scoped plan, and writes the final report. Does not implement product code. |
| **Eval-writer** | Creates criterion-mapped evals before implementation. Does not implement product code. |
| **Worker** | Implements one assigned task and reports the changed paths and verification steps. Does not weaken or edit evals. |
| **Verifier** | Independently runs applicable project checks and exercises the user flow. Returns PASS or FAIL with evidence; does not fix code. |
| **Judge** | Scores each acceptance criterion against the evals and verifier evidence. Returns PASS or FAIL; does not fix code. |
| **Learner** | Records real process lessons in the target repository’s `AGENTS.md`. |

The loop requires **both verifier PASS and judge PASS** before it reports completion. It reworks failures for up to 3 rounds; the runner default is 2.

## Quick start

### Requirements

- Python **3.10 or newer**
- One supported coding tool/CLI installed and authenticated for the mode you choose
- A project repository where you want to install the workflow

### 1. Get the installer

```bash
git clone https://github.com/HarshYadv5554/Multiagents-Configuration.git
cd Multiagents-Configuration
```

### 2. Install an adapter into your project

Replace `../my-project` with the path to your repository. Choose one or more platforms:

```bash
python install/install.py --target ../my-project --platform opencode --yes
```

Examples:

```bash
# Install Cursor and OpenCode support
python install/install.py --target ../my-project --platform cursor --platform opencode --yes

# Install interactively and choose platforms from a menu
python install/install.py --target ../my-project
```

Available platform IDs: `cursor`, `claude-code`, `openai-codex`, `google-antigravity`, `opencode`, and `generic` (manual fallback).

The installer adds or merges `AGENTS.md`, copies the shared workflow files, and generates native agent files for the selected platform. It skips existing files in non-interactive `--yes` mode. `--force` replaces differing generated files and creates `.bak` backups; review those changes before keeping them.

### 3. Add your project instructions

In the installed project, edit `AGENTS.md` and fill in the project’s actual build, test, lint, and typecheck commands. The verifier uses these commands when they exist and records a reason when a gate does not apply.

### 4. Choose how to run the workflow

There are two modes:

#### Mode A: use the host tool’s native agents

Open the installed project in the selected coding tool and ask it to use the **orchestrator** role. For example:

> Use the orchestrator role to add CSV export to the reports page. Include tests for empty results and invalid filters. Follow the repository workflow and do not report completion without verifier and judge PASS.

The host tool runs the roles as its own subagents. This mode is convenient when you want to stay inside one IDE/tool; its roles run on that host’s available models.

#### Mode B: use the host-independent runner

The runner starts a fresh headless CLI process for each role. Configure the platform and model in `config/models.yaml` first. For example, use one OpenCode installation for all roles by setting:

```yaml
runner:
  default_platform: opencode
  max_rounds: 2
  timeout_seconds: 1800
```

The role models can remain `inherit` to use OpenCode’s configured default model. You can instead set `platform` and `model` on individual roles to mix tools and models.

Authenticate OpenCode and see the model selectors available to your account:

```bash
opencode auth login
opencode auth list
opencode models
```

Other supported CLIs must likewise be installed and authenticated. This project does not include provider credentials or guarantee access to a particular model.

Then run from the installed project directory:

```bash
cd ../my-project
python runner/run.py --dry-run
python runner/run.py --request "Add CSV export to reports with tests and documentation" --task-id csv-export
```

`--dry-run` validates the configuration and shows the resolved platform, model, and CLI without making model calls. The request’s task ID is optional; when supplied, use a short kebab-case name.

## Configure platforms and models

The shipped `config/models.yaml` uses `model: inherit` and leaves role platforms unset because the installer cannot know which tools you use.

For the runner, assign a platform either once with `runner.default_platform` or per role:

```yaml
roles:
  orchestrator:
    platform: opencode
    model: provider/model
  eval-writer:
    platform: opencode
    model: inherit
  worker:
    platform: opencode
    model: provider/model
  verifier:
    platform: opencode
    model: inherit
  judge:
    platform: opencode
    model: provider/model
  learner:
    platform: opencode
    model: inherit

runner:
  max_rounds: 2
  timeout_seconds: 1800
```

Replace `provider/model` with a selector shown by your OpenCode installation. For other platforms, use the model value accepted by that platform. `inherit` omits an explicit model selection and uses the platform’s configured default.

For **host-native adapters**, the installer generates agent files from this configuration. Set models before installation; if you change them later, rerun the installer for the affected platform with `--force` to regenerate the files (the previous versions are backed up as `.bak`).

If the OpenCode CLI is not on `PATH`, set its executable in the same file:

```yaml
runner:
  default_platform: opencode
  platforms:
    opencode:
      command: "C:/path/to/opencode-cli.exe"
```

Use forward slashes in Windows paths. `runner.max_rounds` accepts 1–3 (default 2). Assign the runner a platform before starting a run; `--platform` can override every role for a single run.

## What gets created

The workflow uses two kinds of artifacts:

- `evals/<task-id>/` — durable executable checks and manual checklist items for the task.
- `.maw/handoffs/<task-id>/` — request, criteria, plan, role handoffs, verdicts, and report. Runner mode also stores `state.json` and per-call logs here.

Typical handoff files include `criteria.md`, `plan.md`, `plan.json`, `eval-writer.md`, `worker-1.md`, `verifier.md`, `judge.md`, `learner.md`, and `report.md`. On interruption, the runner preserves state and tells you how to resume:

```bash
python runner/run.py --task-id csv-export --resume
```

### Runner exit codes

| Code | Meaning |
|---|---|
| `0` | Verifier PASS, judge PASS, learner and report completed. |
| `1` | Configuration or workflow-protocol error; fix it before resuming. |
| `2` | Interrupted by quota/rate limit, CLI failure, timeout, or Ctrl+C; resume with `--resume` after resolving the cause. |
| `3` | Maximum failed rounds reached without PASS; review the report and decide what to do next. |

## Example project

`examples/tiny-todo` is a small JSON-backed Python CLI used to demonstrate the workflow. Its README shows the app commands and test command. Use it as a reference for a project with a clear user flow and testable acceptance criteria.

## Cost, safety, and limitations

- Each role runs in its own context and consumes model usage. Verifier and judge add independent passes; rework adds more calls. Prefer one worker task unless work is genuinely independent.
- The workflow does not bypass free-plan limits. If quota or rate limits prevent a role from running, runner mode pauses and can resume after you change the model/platform or usage becomes available. It never skips verification or invents a PASS.
- Role prompts and file scopes are workflow guidance, not a security sandbox. Use your coding tool’s real permission and isolation controls, and review changes before merging.
- Host-native adapters are tied to their host tool. Use the runner when roles need to run on different CLIs/models.
- Generic mode is manual: start a fresh session per role and pass the handoff files yourself.

## Development and contribution

Run the automated test suite from the repository root:

```bash
python -m unittest discover -s tests -v
```

The tests cover adapter generation/sync, installer behavior, configuration, and runner orchestration using a fake CLI. Real provider calls are optional, account-dependent, and not part of the normal test suite.

See [CONTRIBUTING.md](CONTRIBUTING.md) for contribution guidance and [SECURITY.md](SECURITY.md) for security reporting. Adapter files are generated from `core/`; edit the source role or adapter generator, then regenerate instead of hand-editing generated copies.

## License

MIT — see [LICENSE](LICENSE).
