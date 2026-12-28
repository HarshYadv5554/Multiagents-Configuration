# tiny-todo

Minimal example app for practicing the multi-agent engineering loop.

```bash
python -m tiny_todo add "write evals first"
python -m tiny_todo list
python -m tiny_todo done 1
python -m unittest discover -s tests -v
```

Suggested orchestrator prompt after installing the workflow into a parent repo:

> Use the orchestrator role. Add a `clear` command that removes completed todos,
> with evals first. Do not claim done without verifier and judge PASS.
