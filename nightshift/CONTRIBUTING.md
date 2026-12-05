# Contributing

claude-nightshift lives in the
[claude-backlog repository](https://github.com/SciScend/claude-backlog),
in `nightshift/`. Issues and pull requests go there; its
[CONTRIBUTING.md](../CONTRIBUTING.md) covers both packages.

## Setup

```bash
git clone https://github.com/SciScend/claude-backlog
cd claude-backlog
uv sync --extra dev
cd nightshift && uv run pytest     # nightshift's tests alone
cd .. && uv run pytest             # both packages
```

## Before you open a pull request

- `uv run pytest` passes. New behaviour comes with a test.
- Tests never touch your real state file: `tests/conftest.py` points
  `$NIGHTSHIFT_STATE_PATH` at a temporary file.
- Tests never call Claude or the usage endpoint; mock them instead.
- claude-backlog relies on nightshift's options, exit codes, files, JSON
  output and events file. A change there that it would notice raises
  `PROTOCOL` in `src/claude_nightshift/events.py`, together with the change
  in claude-backlog.

## Releases

1. Bump `__version__` in `src/claude_nightshift/__init__.py`.
2. Move the changes under a new heading in `CHANGELOG.md`.
3. Tag the commit `nightshift-vX.Y.Z` and push the tag.
