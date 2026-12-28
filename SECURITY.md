# Security Policy

## Supported versions

Security fixes are applied to the latest commit on the default branch.

## Reporting a vulnerability

Please open a **private** security advisory on the repository host if available,
or email the maintainers listed in the repository profile. Do not file public
issues for undisclosed vulnerabilities.

Include:

- Description of the issue
- Steps to reproduce
- Affected versions / commit
- Any known mitigations

## Scope notes

This project installs **workflow instructions and agent role files**. It does
not ship credentials, cloud deploy scripts, or privileged daemons. Still:

- Review generated agent files before committing them to a shared repo.
- Do not paste secrets into `AGENTS.md`, role prompts, or handoff files.
- Treat installer prompts seriously when merging into existing projects.
