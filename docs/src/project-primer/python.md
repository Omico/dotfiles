# Python

Read before changing Python files in this repository.

## Verification

After changing Python files, run these commands from the repository root and fix every reported issue before completing the task:

```shell
uv run --locked ruff check .
uv run --locked ruff format --check .
uv run --locked basedpyright
uv run --locked pytest
```

After a Python edit, Cursor and Codex stop hooks send the agent back to this section until these commands have all succeeded. Both run `hooks/python_primer.py` from separate manifests, because their event names and result fields differ.
