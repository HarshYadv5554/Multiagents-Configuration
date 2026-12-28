# Contributing

Thanks for improving this workflow template. Keep the scope to **multi-agent
engineering process** — not product features for end-user apps.

## Development setup

- Python 3.10+ (installer and adapters)
- Clone this repo; no extra packages required for core generation

```bash
python install/install.py --target /tmp/maw-sandbox --platform cursor --yes --force
```

## Principles

1. **One source of truth:** role behavior lives in `core/roles/*.md`.
2. **Adapters only generate** native files — never hand-maintain copies.
3. **No secrets, personal paths, or company names** in the template.
4. **No hardcoded model IDs** in `core/`; use `config/models.yaml`.
5. Do not claim a platform is **tested** unless you ran a real loop on it.

## How to add an adapter

1. Create `adapters/<platform-id>/generate.py` with a `generate(target, config_path=None) -> list[Path]` function that:
   - Loads roles via `adapters._lib.common`
   - Writes only that platform’s native paths under `target`
   - Maps `config/models.yaml` into the platform’s model field
2. Register the platform in `install/install.py` (`MODULE_PATHS`, interactive menu) and, when it has a headless CLI, in `runner/run.py` (`PLATFORMS`, `DEFAULT_COMMANDS`, `build_invocation`).
3. Document the platform in the README support table (mark **untested** until you run a real loop).
4. Add a unit test under `tests/` that generates into a temp dir and asserts expected files exist and mention `AGENTS.md`.
5. Update `CHANGELOG.md`.

### Adapter checklist

- [ ] Reads from `core/`, does not fork role text permanently
- [ ] Points users at root `AGENTS.md` when the platform does not load it
- [ ] Honors readonly / limited tools for `verifier` and `judge` when possible
- [ ] Caps parallel workers at 3 in docs or platform config when applicable
- [ ] Works on empty and existing repos via the installer merge helpers

## Tests

```bash
python -m unittest discover -s tests -v
```

## Pull requests

- Keep diffs focused
- Include test output for adapter/installer changes
- Do not publish releases from contributor forks without maintainer approval
