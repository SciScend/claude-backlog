# Contributing

Thank you for helping. Issues and pull requests are welcome.

## Setup

```bash
uv sync --extra dev
uv run pytest                               # both packages
uv run ruff check src tests nightshift demo
```

This repository holds two packages in one uv workspace: claude-backlog at
the root and claude-nightshift in `nightshift/`. A change that needs both
is one commit. `cd nightshift && uv run pytest` runs nightshift's tests
alone.

The tests run without Claude, a Claude login, a desktop or systemd.
`tests/fake_nightshift.py` stands in for claude-nightshift and follows a
plan of exit codes and actions per call; `tests/conftest.py` gives every
test its own data folder and a throwaway git repository.

To try the board by hand without touching your real backlog:

```bash
export CLAUDE_BACKLOG_HOME=$(mktemp -d)
uv run claude-backlog serve --port 18765
```

The data folder is what keeps the two apart: a second service on the same one
refuses to start. In another terminal, set the same `CLAUDE_BACKLOG_HOME` first; then
`claude-backlog go`, `stop` and `open` reach the board you are trying.

## The live demo

`demo/` builds the [live demo](https://sciscend.github.io/claude-backlog/): the page of
`src/claude_backlog/static/` with a stand-in for the service in front of it. Build it and
look at it under a sub-path, as on GitHub Pages:

```bash
uv run python demo/build.py                 # into demo/dist/claude-backlog
python3 -m http.server --directory demo/dist 8000
```

Then open http://localhost:8000/claude-backlog/ . It needs no Claude and never reads your
own backlog.

- `demo/backlog.py` has the invented projects and tasks, `demo/sample.py` puts them into a
  temporary data folder and saves what the real API answers.
- `demo/mock.js` gives these answers to the page and plays the queue in the browser.
- A change of the page alone reaches the demo with the next build. A new route in
  `server.py` needs an entry in `ROUTES` of the mock; `tests/test_demo.py` fails without it.
- A push to `main` that changes the page or the demo publishes it
  (`.github/workflows/demo.yml`). A fork must first set Settings > Pages > Source to
  "GitHub Actions".

## Guidelines

- Keep the split with claude-nightshift: nightshift runs one task and owns
  everything about usage limits; claude-backlog never decides anything from
  usage figures. If backlog needs nightshift to behave differently, change
  nightshift, in the same commit.
- Backlog talks to nightshift only through its options, exit codes, files,
  JSON output and events file (docs/design.md, section 2, "The contract"),
  never by parsing its log. A change to that contract raises `PROTOCOL` in
  `nightshift/src/claude_nightshift/events.py` and
  `src/claude_backlog/usage.py` together; `tests/test_contract.py` checks
  that they agree and that the real nightshift accepts every option the
  runner passes.
- Use only ASCII punctuation in code, docs and commit messages.
- Nothing machine-specific in code, defaults, tests or examples.
- Every change comes with tests.
- Changes to behaviour go into `docs/design.md` first or together with the
  code.

## Adding a desktop to away detection

Away detection asks the desktop how long the screensaver has been on. Each
desktop is a small detector in `src/claude_backlog/presence.py`: a class with
an `away_seconds()` method that returns the seconds (0 when the screensaver is
off, `None` when it cannot tell). Add it to `DETECTORS` before the logind
fallback, with a test that fakes the command's output.

## Reporting a security problem

Please do not open a public issue. Write to the maintainer through the
contact on the SciScend GitHub organization page.
