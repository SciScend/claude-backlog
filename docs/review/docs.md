# Review of the documents

Where the documents, the texts of the page and the code of claude-backlog and claude-nightshift
contradict each other. Reviewed at commit `99179d9`, the state that the other three reviews
([engine](engine.md), [page](ui.md), [database](database.md)) looked at. Nothing was changed. The
common list of all four reviews is in [README.md](README.md).

## Summary

The documents are in good shape. Every option of both command lines, every default, the exit
codes, the protocol number and the database columns were compared one by one, and what a user reads
first (README, the guide, `--help`) is right nearly everywhere. The behavior they describe is the
behavior of the code, apart from the findings below.

| Severity | Findings |
|---|---|
| high | D1 |
| medium | D2 to D5 |
| low | D6 to D19 |

What matters:

1. **D1**: whoever tries the board as CONTRIBUTING.md says and then types `claude-backlog go`
   starts the queue of the installed board, not of the one being tried.
2. **D5**: before the repository becomes public, decide whether the reviews of a proposal, which
   describe the author's own usage in detail, should stay in it.
3. The rest is an afternoon of text: one task (task 14 in the common list).

## Findings

### D1. The commands talk to the installed board while another one is being tried

- **Severity**: high (starts tasks that nobody meant to start)
- **Status**: confirmed (the network call replaced by a stand-in; it shows the address)
- **Where**: `src/claude_backlog/cli.py:115-120` (`_port` reads the setting) and `:293`;
  `CONTRIBUTING.md:26`, `README.md:605`
- **How to see it**: start a trial board as CONTRIBUTING.md says, with a `CLAUDE_BACKLOG_HOME` of
  its own and `serve --port 18765`. In a second terminal, with the same `CLAUDE_BACKLOG_HOME`, type
  `claude-backlog go`. The request goes to `http://127.0.0.1:8765/api/run`, which is the installed
  board, and its queue starts. `stop`, `pause`, `resume` and `open` do the same. Expected: the board
  whose data folder was named. `docs/guide.bg.md:1312` says that the commands use the port of the
  settings; neither CONTRIBUTING.md nor the README does.
- **Suggested fix**: let `serve` write the port it really uses into its data folder (the lock file
  that B2 needs is the right place) and let the commands read it from there; without it they say
  that no service runs on this data. Test: a service with `--port` and `cli.main(["go"])` with the
  same home.
- **Size of the fix**: small

### D2. `claude-backlog go` says "Already running." when nothing runs

- **Severity**: medium
- **Status**: confirmed (`cmd_go` with the answer `{"started": false}`)
- **Where**: `src/claude_backlog/cli.py:264-267`; `src/claude_backlog/runner.py:376-395`
- **How to see it**: `Runner.start()` also returns false when the installed claude-nightshift does
  not belong with the board. The command then prints "Already running." and ends with 0, although no
  task will start. The page has the same fault with other words (U9).
- **Suggested fix**: let `/api/run` give the reason next to `started`, and print it, with exit code
  1 when the queue does not run. Test: a protocol problem, and a queue that already runs.
- **Size of the fix**: small (together with U9)

### D3. The screenshots show a rule for "Keep for me" that no longer exists

- **Severity**: medium (it is the first thing a visitor of the repository sees)
- **Status**: confirmed (the images against `README.md:277-325` and `static/frame.js:171`)
- **Where**: `docs/images/board.png` and `docs/images/statistics.png` (`README.md:8`, `:133`),
  `docs/images/phone.png` (`README.md:47`); the first and the last also in `docs/guide.bg.md:246`
  and `:467`
- **How to see it**: the menu says "Keep for me 50%, ~27% left", with the handle in one place and
  the stripes in another. This is what design.md, section 14, item 29 calls impossible to
  understand and replaced: now there is one number, and handle, stripes and text are all it. The
  README beside the image is right, the image is old. In the phone image the stripes begin at about
  73%, which is no step of the daily plan either.
- **Suggested fix**: make the three images again, from the same invented data. No test.
- **Size of the fix**: small

### D4. The nightshift guide says that `-w` turns on `--no-overshoot`; it no longer does

- **Severity**: medium (someone relies on a protection that is not there)
- **Status**: confirmed (`build_parser().parse_args(["-w", "2", "x"]).no_overshoot` is false, and
  `cli.py:674` passes only that)
- **Where**: `nightshift/docs/nightshift-guide.md:133`; nothing in `nightshift/CHANGELOG.md`
- **How to see it**: the guide says "`-w` turns this on for you". design.md, section 2, item 8 says
  that `-w` no longer implies it, with the reason (it refused a start within 8 points of the
  ceiling). The design and the code are right.
- **Suggested fix**: correct the sentence, and add the change to the changelog, since a run with
  `-w` now starts windows that it refused before.
- **Size of the fix**: small

### D5. Two documents of the proposals describe the author's own usage

- **Severity**: medium (cannot be taken back once the repository is public)
- **Status**: confirmed
- **Where**: `docs/proposals/spare-window-usage-review.md`,
  `docs/proposals/spare-window-usage-review-2.md`; in part `docs/proposals/spare-window-usage.md`
- **How to see it**: the reviews give dates, times and percentages of real 5-hour windows and
  weeks, and what the queue held then. There are no names or paths,
  but design.md, section 12 says "Nothing personal in the repository". The conclusions are already
  in design.md, section 5 and section 14, item 22.
- **Suggested fix**: a decision, see [README.md](README.md). Recommended: remove the two reviews
  and the first draft, and keep `spare-window-usage.md`. The history of git keeps them unless the
  repository is published with a fresh history.
- **Size of the fix**: small

### D6. The tutorial sends the reader to the wrong tab for "Max 5-hour windows"

- **Severity**: low
- **Status**: confirmed
- **Where**: `docs/tutorial.bg.md:319`
- **How to see it**: the row for "Not finished after N five-hour windows" says to raise the limit in
  the tab Usage. The field is in the tab Settings since design.md, section 14, item 28; Usage has
  only figures. The guide (`docs/guide.bg.md:375`) is right.
- **Suggested fix**: "Settings" in place of "Usage".
- **Size of the fix**: small

### D7. The design says that all commands use the service when it runs

- **Severity**: low
- **Status**: confirmed
- **Where**: `docs/design.md:2615-2617`
- **How to see it**: "The CLI talks to the service's API when it is running and to the database
  directly when it is not (except `go`, `stop`, `pause` and `resume`)". In `cli.py` those four use
  the API, `open` opens the page, and `add`, `list`, `export`, `report` and `template` always use
  the database. The code is right: the page notices a change through `meta.revision`, so a second
  way is not needed.
- **Suggested fix**: say what is so.
- **Size of the fix**: small

### D8. Details of the design that are behind the code

- **Severity**: low
- **Status**: confirmed. In each case the code is right.
- **Where and how to see it**:
  - `docs/design.md:2095`: the command in step 4 has no `--agent`, which the runner always passes
    (`runner.py:1092`). Section 2 names this command as the list of the options of the contract.
  - `docs/design.md:1733-1737`: the settings that are ignored lack `reserve`, the permanent share
    that item 29 dropped (`settings.py:106`).
  - `docs/design.md:190`: `--capabilities` also gives `agents`, which backlog reads
    (`usage.py:73`). Section 15 has it, section 2, "The contract", does not.
  - `docs/design.md:2394-2395`: "the git lines are left out" for a task outside a repository. They are
    replaced by three other rules (`prompt.py`, `PLAIN_RULES`: only this folder, small steps, do not
    commit or push), which the design does not have.
  - Section 5 says nothing about the table `meta` (schema version, change counter, next task
    number, start of the log of extra tasks) nor about `used_windows.weekly_first`.
  - `CLAUDE.md`, last item: "Status: phase 1". Section 11 of the design says that phase 1 is
    implemented and that later work is in section 14.
- **Suggested fix**: one pass over these places.
- **Size of the fix**: small

### D9. Decisions in section 14 that a later one replaced, without a note

- **Severity**: low (the design is what the next change is checked against)
- **Status**: confirmed
- **Where**: `docs/design.md:2709` and following
- **How to see it**: items 2 and 3 say at their place that they were changed. The others do not, so
  who reads only the item believes it. The later item always says what it replaces:

  | Item | What no longer holds | Replaced by |
  |---|---|---|
  | 8 | the budget "auto" of an attempt; tasks of one repository run together freely | 11, 20 |
  | 9, 10 | a queue stays in its week; a limit for the next week | 11 |
  | 11 | "never above", the defaults, how the kept part is released | 15, 16, 19, 29 |
  | 12 | a 5-hour limit for each task | 15 |
  | 15 | the 5-hour budget of a task; 90% for the week | 16, 19 |
  | 17 | the handle for "never above"; none for "Keep for me" | 19, 27 |
  | 19 | "keep for me" shrinks evenly | 29 |
  | 20 | no forecasts, as a rule for everything | 23 (for information only) |
  | 23 | the limits of a task are in the tab Usage | 28 |
  | 25 | "Decisions for me" | 30 |
  | 26 | only active projects have a color | 31 |
  | 27 | the handle is not at the edge of what is kept | 29 |

- **Suggested fix**: one sentence in brackets at each, as items 2 and 3 have.
- **Size of the fix**: small

### D10. The changelog names an old schema

- **Severity**: low
- **Status**: confirmed
- **Where**: `CHANGELOG.md:160` ("now schema 24"); `src/claude_backlog/db.py:20` has 26
- **Suggested fix**: leave the number out; nobody needs it to update.
- **Size of the fix**: small

### D11. Gaps in the Bulgarian guide

- **Severity**: low
- **Status**: confirmed
- **Where and how to see it**:
  - `docs/guide.bg.md:1044-1056`, the table of exit codes: exit 0 with `QUESTIONS.json` (the task
    waits for an answer) is missing, and so is Pause at 130, which puts the task on hold and not in
    the queue.
  - `docs/guide.bg.md:1066-1074`, the files of a task: `NOTES.md` and `limits.json` are missing.
  - `docs/guide.bg.md:1103`: "every stop of the queue writes a report". It does so only when at
    least one attempt ran (`runner.py:838`).
  - `docs/guide.bg.md:1304`: `pause` and `resume` need the service too, not only `go`, `stop` and
    `open`.
- **Suggested fix**: add them.
- **Size of the fix**: small

### D12. One switch has three names, and a warning names a setting that does not exist

- **Severity**: low
- **Status**: confirmed
- **Where**: `static/index.html:107` "Start when away", `:47` "Start when I am away", `:198`
  "Start the queue when I am away"; `src/claude_backlog/server.py:432`
- **How to see it**: README, guide and tutorial use the second, design.md the first two, Settings
  the third. The warning about a computer that suspends too early says "lower 'start when away
  after'"; the field is called "Away means the screensaver has been on for, minutes".
- **Suggested fix**: "Start when I am away" everywhere, with the short form only on the button in
  the header, and the real name of the field in the warning.
- **Size of the fix**: small

### D13. Texts that name something that is not there

- **Severity**: low
- **Status**: confirmed
- **Where and how to see it**:
  - `static/index.html:191`: "A task's "Start fresh"". The action is "Start fresh next time", under
    More.
  - `static/index.html:345`: "After Add ... You can read and change it on the card". The button is
    "Add to the queue" or "Put on hold", and the prompt is changed in the tab Prompt of the panel.
  - `src/claude_backlog/tasks.py:399`: "only its weekly budget and 5-hour windows can change while
    it runs". "Use what I leave unused" can change too (`RUNNING_EDITABLE`, line 64).
- **Suggested fix**: the real names.
- **Size of the fix**: small

### D14. Details in the documents and the help of nightshift

- **Severity**: low
- **Status**: confirmed
- **Where and how to see it**:
  - `nightshift/README.md:78`: exit 4 without `--spend`. The guide and `--help` have it.
  - The help of `--windows-used` (`nightshift/src/claude_nightshift/cli.py:154`) says "With -w N and
    --task-key". What is required is `--run-id` and `-w N` (`cli.py:624`); without `--task-key` the
    run id is the key.
  - `nightshift/docs/nightshift-guide.md:430`: the event `wait` also has `agent` (`events.py`).
  - `nightshift/docs/nightshift-guide.md:441`: `agents` also says where the usage of each is read.
- **Suggested fix**: correct the four places.
- **Size of the fix**: small

### D15. A second nightshift guide in HTML, which nothing links to and which is behind

- **Severity**: low
- **Status**: confirmed
- **Where**: `nightshift/docs/nightshift-guide.html`
- **How to see it**: it has no Codex, `--events-file`, `--capabilities`, `--window-budget`,
  `--window-margin` or `--week-margin`, which the Markdown guide has. No file links to it, and
  nothing generates it, so every change has to be made twice by hand, and only some were.
- **Suggested fix**: a decision, see [README.md](README.md). Recommended: delete it.
- **Size of the fix**: small

### D16. Typographic characters in nightshift, against the rule in CLAUDE.md

- **Severity**: low
- **Status**: confirmed (searched for characters above 126 in all text files)
- **Where**: long dashes, arrows, a multiplication sign or an ellipsis in `nightshift/README.md` (14
  lines), `nightshift/docs/nightshift-guide.md` (29), its HTML copy (34), and in comments, help and
  log texts of `__init__.py`, `budget.py`, `cli.py`, `runner.py`, `session.py`, `timeutil.py` and
  `usage.py`. The log also has three emoji or symbols (`runner.py`, `session.py`).
- **How to see it**: `LC_ALL=C grep -nP '[^\x00-\x7F]'`. The rest is clean, apart from the two
  Bulgarian documents, a table of Cyrillic letters in `tasks.py` with its test, and the prototype
  in `docs/proposals`, all rightly so.
- **Suggested fix**: replace them, and add a test that looks for them in tracked text files, with
  these exceptions.
- **Size of the fix**: small

### D17. A folder of the author's computer is used as an example

- **Severity**: low
- **Status**: confirmed
- **Where**: `docs/design.md:895` and the comment at `src/claude_backlog/server.py:1002`
- **How to see it**: the example for a folder reached through a link is the real one. CLAUDE.md and
  design.md, section 12 rule this out. No other personal path, name or account was found in code,
  tests, defaults, documents or images; the author's name in the licenses and the package data is
  meant to be there.
- **Suggested fix**: a neutral path, such as `/srv/code`.
- **Size of the fix**: small

### D18. Code that nothing uses

- **Severity**: low
- **Status**: confirmed (searched in Python, JavaScript, HTML, tests and documents)
- **Where and how to see it**:
  - three routes that neither the page nor the command line calls and no document names:
    `POST /api/usage` and `GET /api/extra-tasks` (`server.py:1280-1281`; Statistics gets the same
    figures from `/api/stats`) and `GET /api/report` (`server.py:1287`);
  - `tasks.task_files()` (`tasks.py:777`);
  - in the state of the board: `project_name` (`tasks.py:196`) and `has_summary` (`server.py:355`)
    of each card, `task_id` and `task_started_at` of the runner (`runner.py:709`), left from when one
    task ran at a time;
  - the icons `grip` and `eye` (`static/core.js:172-173`) and the CSS variable `--r1`
    (`static/style.css:133`).

  The dead columns of the database are B10. No setting, no option and no CSS class is unused.
- **Suggested fix**: remove them, with the tests of the routes; `tests/test_server.py:94` uses
  `POST /api/usage` as a tool and needs another way to read the usage.
- **Size of the fix**: small

### D19. An idea that is half done and quotes old texts

- **Severity**: low
- **Status**: confirmed
- **Where**: `docs/proposals/ideas.md`
- **How to see it**: it quotes "weekly ceiling reached, less what is kept for you" and "never
  above" for the week. The setting is gone, and the text is now "the rest of the week is kept for
  you now" (`static/core.js:494`). What still holds: the time in the line is the next look and not
  when the task goes on.
- **Suggested fix**: shorten it to the part that is open.
- **Size of the fix**: small

## Contradictions whose cause is a finding of another review

| Document | What it says | See |
|---|---|---|
| `README.md:605`; `docs/guide.bg.md:197`, `:1311` | try the board with `claude-backlog serve`, without a data folder of its own. That works on the real data. `CONTRIBUTING.md:26` does it right | E2, B2; the texts have to change also when the lock is there |
| `docs/design.md:2080` | the task is `running` before its worktree is made. The code does it after. The design is right | E18, B3 |
| `docs/design.md:318` | "The page talks only to the service on this computer". An image in a report is loaded from the network. The design is right | U15 |
| `README.md:261`, `:537`; `docs/design.md:2609`; `cli.py:101`, `:288` | Resume puts a task at the top of the queue. It is the top of its own priority group, as section 4 of the design and the guide say | U28 |
| `docs/design.md`, section 15 | the prompt goes to Codex on stdin. It is an argument. The design is right | E26 |
| `static/panel.js:286` | "Archive keeps it all". It removes the worktree, with files that were left out of the commit | E23 |
| `static/board.js:69` | Top: "To the top of the queue". It also sets High priority, as the design says; the page does not | U28 |

## Corrections to the other reports

- `engine.md` says that it is the first of three reviews. There are four.
- `engine.md`, E12 is "plausible". It is confirmed: in KDE's screen locker `GetActiveTime` returns
  `QElapsedTimer::elapsed()`, which is milliseconds (`ksldapp.cpp`, `activeTime()`, read on
  2026-12-24). A look on a real KDE desktop is still worth it.
- `engine.md`, the test of E8 fails when it is run as the report says, because pytest counts the
  exception of the dead thread as an error (`filterwarnings = error`). With
  `-W default::pytest.PytestUnhandledThreadExceptionWarning` it passes. The exception is the finding,
  so E8 holds.
- E17 is medium and B1 critical for the same fault. See the common list: high.

## Decisions worth another look

- **CLAUDE.md asks for ASCII in code and documents, and nightshift came from a repository without
  that rule** (D16). If the rule is meant for new text only, CLAUDE.md should say so.
- **Items 21 and 22 of section 14 count from different days**: the log of extra tasks is to be
  decided on after 4 weeks, in late January 2027, and nothing reminds of it (also in database.md).

## What was checked

| Document | Compared with | Result |
|---|---|---|
| `README.md` | every command and option with `--help`; every "the board does ..." with `runner.py`, `server.py`, `tasks.py`, `gitops.py` and the scripts of the page; defaults with `settings.py`; paths with `paths.py` and `install.py`; links | D1, D3, and the table above |
| `CHANGELOG.md` | features, protocol and schema with the code | D10 |
| `CONTRIBUTING.md` | commands, the test helpers it names, the CI | D1 |
| `docs/design.md`, all sections | section 2 with `usage.py` and nightshift's `cli.py`, `events.py`; section 3 with the page; 4 with `runner.py`, `presence.py`; 5 with the schema, column by column; 6 with `runner.py`, `gitops.py`, and the unattended preamble word for word with `prompt.py`; 9 with `cli.py`; 12 with `pyproject.toml` and the CI; 14 item by item against the later ones; 15 with nightshift | D7 to D9, D17. The preamble is the same but for D8 |
| `docs/guide.bg.md` | as README; also the exit codes, the table of settings with names and defaults, the files of a task, the messages in "Often met problems" | D11 |
| `docs/tutorial.bg.md` | the figures of the daily plan, the messages, the tabs and fields it names | D6 |
| `nightshift/README.md`, `nightshift/docs/nightshift-guide.md` | every option, default and requirement with `cli.py`; exit codes; events; constants of the counting of windows, waits and samples | D4, D14, D16 |
| `nightshift/docs/nightshift-guide.html` | the Markdown guide | D15 |
| `nightshift/CHANGELOG.md`, `nightshift/CONTRIBUTING.md` | protocol, commands | D4 |
| `docs/proposals` | whether what they say is still so, and personal data | D5, D19. `redesign.md` agrees with the page where it was sampled |
| the `/backlog` skill | the template of a prompt, the options of `add`, the design | nothing |
| texts of the page, messages of the service and of the commands | the same terms in the documents and in both languages | D12, D13 |
| all text files | ASCII, personal paths, names, accounts; the three images | D3, D5, D16, D17 |
| routes, settings, Python functions, JavaScript functions, icons, CSS classes and variables | whether something uses them | D18 |
| links inside the documents | files and headings | all right |

The state that was reviewed passes its own checks: 731 tests of backlog, 458 of nightshift, and
ruff.

Not checked: links to other web sites, installing from the address in the README, and how the
pages look beyond the three images.
