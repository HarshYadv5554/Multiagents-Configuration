# Evals: add-clear-command

## Run

```bash
cd examples/tiny-todo
python -m unittest discover -s tests -v
```

## Coverage

- Happy path: mixed done/undone → only done removed
- Edge: empty store → 0 removed
- Edge: no completed items → 0 removed
- Regression: add/list/done still green
