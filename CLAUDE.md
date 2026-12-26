# claude-backlog

- Use only ASCII punctuation (ASCII range 32-126) in code, docs and commit
  messages: no typographic dashes, quotes or arrows.
- Two packages in one repository (a uv workspace): claude-backlog at the
  root, claude-nightshift in `nightshift/`. Keep the tool split:
  claude-nightshift runs one task across usage windows; claude-backlog
  owns the queue, the board UI, starting and stopping runs (Run now, away
  detection), git worktrees, `systemd-inhibit`, task conventions and the
  reports. Do not reimplement usage or budget logic in backlog; run
  `claude-nightshift` as a process and act on its exit code and files. If
  a change needs nightshift to behave differently, change nightshift in
  the same commit.
- Backlog talks to nightshift only through its options, exit codes, files,
  JSON output and events file (docs/design.md, section 2, "The
  contract"), never by parsing its log. A change to that contract raises
  `PROTOCOL` in both packages together and updates the contract test.
- `uv run pytest` at the root runs the tests of both packages;
  `uv run ruff check src tests nightshift demo` lints both and the live demo.
- This project will be published on GitHub for others to use: no personal
  paths, names or machine-specific settings in code, defaults, tests or
  examples; English for UI, docs and code.
- Status: phase 1 of docs/design.md, section 11, is implemented; later
  work is in section 14. The design is reviewed; change it first when the implementation needs to differ from it.
