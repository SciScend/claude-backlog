# Four reviews, one list

The common list of [engine.md](engine.md) (E), [ui.md](ui.md) (U), [database.md](database.md) (B)
and [docs.md](docs.md) (D). All four reports were there. They looked at commit `99179d9`; nothing
has been fixed since.

## Summary

**The app is sound and can go on being used while it is repaired.** The structure, the split from
nightshift, the database and the documents hold; no review asks for a rebuild. All 1189 tests pass.
What is wrong sits at the edges: what happens when something fails, when two things happen at once,
and when the page redraws while I type. Nearly every fix is small.

| | critical | high | medium | low | all |
|---|---|---|---|---|---|
| Findings, duplicates joined | 5 | 18 | 32 | 34 | 89 |

All 24 critical and high findings of the other three reports (22 when the duplicates are joined) were
checked again against the code, 13 of them by running a test. **None was refuted.** One became certain
(E12). Where two reports gave the same fault another severity, this list settles it (see "Severity and
corrections").

**Fix first**, in this order:

1. **Task 1, the page does what I chose.** "Start from" in the New task form is lost every time, so
   a task that should build on another one starts without its work. This is ordinary use, and the fix
   is a few lines.
2. **Task 2, finished work is never lost.** When a commit fails, the task looks done and Archive
   deletes its work. Deleting a running task through the API does the same.
3. **Task 3, an agent never works without limits.** One wrong byte in its output ends nightshift, and
   the agent goes on spending. A short outage of the API sends the whole queue to Needs attention.
4. **Task 4, only my page reads the board.** Before the phone access is used further.
5. **Tasks 5 and 6, the database and its owner.** Until task 6 is done, do not run
   `claude-backlog serve` without a `CLAUDE_BACKLOG_HOME` of its own: it takes over the running tasks.

Tasks 1 to 6 have all critical findings and half of the high ones. Tasks 7, 8 and 9 have the other
half, but for E12, which matters only on KDE (task 10). Tasks 11 to 14 can wait.

Two things should be decided before the repository is published: D5 and D15, in "Decide first".

## The proposed tasks

File names without a folder are in `src/claude_backlog`. Three chains can run side by side, because
they change mostly different files; inside a chain each task
starts after the one before it:

- the service: 2, 4, 5, 6, 7, 8, 10, 12
- the page: 1, 9, 13
- nightshift: 3, 11

Task 14 comes last. "Start after" on the board takes one task; where two are named, merge the first
before the second is started. Every task takes its details, and the test to write, from the reports.

### 1. New task and Run now do what I chose

- **Fixes**: U1, U2, U3, U22
- **Why together**: all are choices made in a form or a question that the page then drops or sends
  twice.
- **Files**: `static/new-task.js`, `static/board.js`, `static/log.js`, tests of the page
- **After**: none
- **Model and effort**: sonnet, medium

### 2. Work of a task is never lost: commit, Archive, Delete, merge

- **Fixes**: E1, B4, E3, E7, E22, E23, E24, and from E35 the test that a running task cannot be
  archived
- **Why together**: all end with work that is deleted, or committed wrongly, without a word. They
  share one new check: what in this worktree is not committed, and is a merge unfinished.
- **Files**: `gitops.py`, `runner.py`, `server.py`, `static/panel.js` and `static/list.js` (the
  question before Archive; "Archive keeps it all" in the text of Delete), design section 6
- **After**: none
- **Model and effort**: opus, high

### 3. nightshift: an agent never works without limits, and ends with its session

- **Fixes**: E4, E9, E13, E26, E33, and from E35 the test that the agent's process group is ended
- **Why together**: one place starts the agent, reads its output and ends it. E13 and E33 are one
  fix.
- **Files**: nightshift's `session.py`, `control.py`, `agents.py`, `runner.py`, its changelog
- **After**: none
- **Model and effort**: opus, high

### 4. Only my own page reads the board, and a report loads nothing

- **Fixes**: E10, U15
- **Why together**: both are about what other web sites get from the board. Small and quick.
- **Files**: `server.py`, `decisions.py`, `static/panel.js`
- **After**: 2 (`server.py`)
- **Model and effort**: opus, medium

### 5. Migrations that cannot break the database, and a service that notices a newer one

- **Fixes**: E17, B1, E8, B9, and from E35 the test that a newer schema is refused
- **Why together**: step 1 of database.md. Every later change of the database relies on it, so it
  comes before 6 and 7.
- **Files**: `db.py`, `runner.py`, `server.py`
- **After**: 4 (`server.py`, and 2 through it for `runner.py`)
- **Model and effort**: opus, high

### 6. One service for each data folder; an attempt starts and ends in one step

- **Fixes**: E2, B2, E18, B3, B6, E32, B8, B10, D1, and from E35 the tests for the worktrees of one
  repository and for the lock of the ledger
- **Why together**: steps 2 and 3 of database.md. The lock file also carries the port, which solves
  D1. The migration drops the dead columns in the same go. The texts that tell to try the board
  without a data folder of its own (`README.md:605`, `docs/guide.bg.md:197` and `:1311`) change here.
- **Files**: `db.py`, `server.py`, `runner.py`, `history.py`, `cli.py`, `README.md`,
  `CONTRIBUTING.md`, `docs/guide.bg.md`, design sections 5 and 6
- **After**: 5 (`db.py`, `runner.py`, `server.py`)
- **Model and effort**: opus, high

### 7. The states of a task

- **Fixes**: E5, E6, E21, B5, B7, B12, B14
- **Why together**: all are in `move()` and `update()`: what a new round resets, and what stays fixed
  once there is a branch. Step 4 of database.md, with its column `paused`.
- **Files**: `tasks.py`, `runner.py`, `server.py`, `db.py`, design sections 5 and 6
- **After**: 6 (`runner.py`, `db.py`)
- **Model and effort**: opus, high

### 8. Each agent gets its own model and limits

- **Fixes**: E11, E16, E29
- **Why together**: all three mix up Claude and Codex. Only for who uses both; without Codex it can
  wait.
- **Files**: `runner.py`, `server.py`, `conflicts.py`, `settings.py` if Codex gets a model of its own,
  design section 15
- **After**: 7 (`runner.py`, `server.py`)
- **Model and effort**: opus, medium

### 9. What I type in the page stays

- **Fixes**: U4, U5, U6, U7, U8, U10, U19
- **Why together**: one cause, an update draws over a field, and one answer: one function that knows
  what is not saved. U7 is in the same part of the tab Log.
- **Files**: `static/panel.js`, `static/inbox.js`, `static/log.js`, `static/settings.js`,
  `static/core.js`
- **After**: 1 (`log.js`), with 2 and 4 merged (`panel.js`)
- **Model and effort**: opus, high

### 10. Starting, stopping and being away

- **Fixes**: E12, E19, E20, E27, E28, E34, U9, U20, D2
- **Why together**: when the queue starts and stops, and what is said about it. `/api/run` gives a
  reason, which the page and the command line both use.
- **Files**: `presence.py`, `runner.py`, `server.py`, `cli.py`, `settings.py`, `usage.py`,
  `install.py`, `static/frame.js`
- **After**: 8 (`runner.py`, `server.py`)
- **Model and effort**: opus, medium

### 11. nightshift: which limit was hit, and when the clock is wrong

- **Fixes**: E14, E15, E30, E31
- **Why together**: all are about times and readings in the waits and the ledger.
- **Files**: nightshift's `runner.py`, `session.py`, `ledger.py`, its changelog; `stats.py`
- **After**: 3 (`session.py`, `runner.py`)
- **Model and effort**: opus, high

### 12. Fast with hundreds of finished tasks, and nothing left behind

- **Fixes**: U16, U24, B11, B13, D18
- **Why together**: step 5 of database.md: what the state of the board has, what Delete leaves, and
  the routes and fields that nothing uses.
- **Files**: `server.py`, `tasks.py`, `gitops.py`, `runner.py`, `static/core.js`, `static/style.css`,
  the scripts that read the texts of a task from the state
- **After**: 10 (`server.py`, `runner.py`)
- **Model and effort**: opus, medium

### 13. The page shows the truth, also with the keyboard

- **Fixes**: E25, U11, U12, U13, U14, U17, U18, U21, U23, U25, U26, U27
- **Why together**: twelve small, separate faults of display. Split it by file if it is too long.
- **Files**: `gitops.py`, `server.py`, `static/panel.js`, `frame.js`, `stats.js`, `list.js`, `main.js`,
  `core.js`, `board.js`, `new-task.js`, `index.html`
- **After**: 9 (`panel.js`), with 12 merged (`gitops.py`, `server.py`, `core.js`, `frame.js`)
- **Model and effort**: opus, medium

### 14. Documents, names and screenshots

- **Fixes**: D3, D4, D6, D7, D8, D9, D10, D11, D12, D13, D14, D16, D17, D19, U28
- **Why together**: only texts. Last, because the tasks before it change what the documents describe,
  and the screenshots should show the result.
- **Files**: `README.md`, `CHANGELOG.md`, `CLAUDE.md`, `docs/` with its images, `nightshift/` (its
  documents, comments and messages), `static/index.html`, `static/board.js`, `static/core.js`,
  `cli.py`, `server.py`, `tasks.py`
- **After**: 13 and 11
- **Model and effort**: sonnet, medium. The screenshots need a browser (Playwright).

## Decide first

Nothing in tasks 1 to 7 waits for these. The first two are findings; the others are decisions of the
design that the reviews would look at again.

| From | Question | Recommendation |
|---|---|---|
| D5 | Should the two reviews of a proposal, which describe your own usage in detail, be in a public repository? | No: remove them and the first draft before publishing. `spare-window-usage.md` has what was decided. They stay in the history of git, so publish with a fresh history if that matters to you. |
| D15 | Is the HTML copy of the nightshift guide still wanted? | No: delete it. Nothing links to it and it is behind the Markdown guide. If you want HTML, make it from the Markdown. |
| engine.md | May every program and user of this computer use the board's API and read its data? | Set the data folder to mode 0700, now, with task 6. A token for changes is worth it before others use the app: today an agent that is misled by a text can merge its own work. |
| engine.md | Should the queue slow down when tasks fail at once? | Yes, after task 3: two attempts in a row that fail within a minute pause it for 30 minutes, as an unreadable usage does. With task 10. |
| engine.md | The weekly budget does not stop a task while "Use what I leave unused" is on. Is that right? | Leave it. The number of 5-hour windows stops a task that goes in circles. Say so where the budget is explained (task 14). |
| ui.md | Should "Stop after this task" have a way back? | Yes: the button becomes "Go on after this task". With task 10. |
| ui.md | Should Run now on a task leave it at High priority? | No: raise it only while it waits for a place, and give the old priority back when it starts. With task 7. |
| database.md | An attempt that was interrupted ends, on paper, when the service starts again, so its cost may count on a wrong day. | Use the last time it was seen to work, which `activity` has. With task 6. |
| database.md, docs.md | The log of extra tasks is to be judged after 4 weeks, in late January 2027. Nothing reminds of it. | Put a task On hold for it now. If the rule is dropped, drop its table too. |

## All findings

The task is the one above that fixes the finding. "Read again" and "test run again" say how this
review checked the critical and high ones; the others are as their report says. "=" joins
duplicates.

| Id | Finding | Severity | Status | Size | Task |
|---|---|---|---|---|---|
| E1 = B4 | Deleting a running task through the API removes its worktree, then refuses | critical | confirmed; test run again | small | 2 |
| E2 = B2 | A second `claude-backlog serve` takes over the running tasks and runs them again | critical | confirmed; test run again | small | 6 |
| E3 | When the commit of the leftovers fails, the task is done without a word and Archive deletes the work | critical | confirmed; test run again | medium | 2 |
| U1 | The choice in "Start from" is lost: the task starts from the current branch | critical | confirmed; read again | small | 1 |
| U2 | Cancel in the question of Run now puts a held task into the queue | critical | confirmed; read again | small | 1 |
| E4 | A byte that is not UTF-8 ends nightshift, and the agent works on without limits | high | confirmed; test run again | small | 3 |
| E5 | Changing the base branch after Run again merges other work into the new one | high | confirmed; test run again | small | 7 |
| E6 | A project changed after a pause: the task still works in the old repository | high | confirmed; test run again | small | 7 |
| E7 | A task stopped in the middle of a merge commits the conflict markers | high | confirmed; test run again | small | 2 |
| E8 = B9 | After an update of the program the running service hangs until it is restarted | high | confirmed; test run again | small | 5 |
| E9 | A short outage of the API (500, 529) empties the queue into Needs attention | high | confirmed; test run again | small | 3 |
| E10 | The phone port does not check the Host, so another web site can read the board | high | confirmed; test run again | small | 4 |
| E11 | The model of the settings, which is Claude's, is given to Codex too | high | confirmed; test run again | small | 8 |
| E12 | On KDE the queue starts about a second after the screen is locked | high | confirmed; test run again, and KDE's source read | small | 10 |
| E17 = B1 | A migration that is cut short, or run by two processes at once, leaves a database that never opens; no backup | high | confirmed; reproduced again | small | 5 |
| E18 = B3 | Hold, Archive, Delete and new limits come too late while a task is being started | high | confirmed; read again | medium | 6 |
| B5 | A finished task that goes to On hold and then to the queue can be done with its old report | high | confirmed; read again | small | 7 |
| U3 | A double click adds a task twice, and sends a note twice | high | confirmed; read again | small | 1 |
| U4 | Typed answers and notes are dropped without a question | high | confirmed; read again | medium | 9 |
| U5 | A note that I am typing is wiped when the task reads the previous one | high | confirmed; read again | small | 9 |
| U6 | One failed request closes the panel and loses an unsaved prompt | high | confirmed; read again | small | 9 |
| U7 | The tab Log shows the old attempt under the name of the new one | high | confirmed; read again | small | 9 |
| D1 | `go`, `stop`, `pause`, `resume` and `open` reach the installed board while another one is being tried | high | confirmed | small | 6 |
| E13 | A process of the agent that keeps the output open keeps a finished task running | medium | confirmed | medium | 3 |
| E14 | A wait at a ceiling gets longer by the time the computer slept | medium | confirmed | small | 11 |
| E15 | The weekly limit of one model is taken for a 5-hour limit, again and again | medium | confirmed | medium | 11 |
| E16 | Changing the default agent gives a running task the limits of the other one | medium | confirmed | small | 8 |
| E19 | Run now says "started" while an away run is stopping, and nothing runs | medium | confirmed | small | 10 |
| E20 | After "Stop after this task", coming back no longer stops an away run | medium | confirmed | small | 10 |
| E21 | Archiving an unfinished task starts the task that waits for it | medium | confirmed | small | 7 |
| E22 | Work on a detached HEAD or another branch is not on the task's branch, and nobody says so | medium | confirmed | small | 2 |
| E23 | Archive deletes the files that the note calls "still in the worktree" | medium | confirmed | small | 2 |
| E24 | A merge that runs into the time limit says "nothing changed" but leaves staged changes | medium | confirmed | small | 2 |
| E25 = U11 | File names that are not ASCII: overlaps between tasks are not seen, and Changes shows octal codes | medium | confirmed | small | 13 |
| E26 | A prompt above 128 KB cannot start | medium | confirmed | small | 3 |
| E27 | The settings take a port on which the service cannot start | medium | confirmed | small | 10 |
| E28 | One failed look at nightshift's version blocks the queue until the service restarts | medium | confirmed | small | 10 |
| E29 | "Update with Claude" and "Combine with Claude" go to Codex when it is the default agent | medium | confirmed | small | 8 |
| B6 | The end of an attempt is written in three steps; a crash in between repeats a finished task | medium | confirmed | small | 6 |
| B7 | A paused task whose files were left out of the commit is no longer "paused" | medium | confirmed | small | 7 |
| U8 | Text typed in Settings changes under the hands when the page updates itself | medium | confirmed | small | 9 |
| U9 | The toast "The queue is started" also comes when it is not started | medium | confirmed | small | 10 |
| U10 | A task can be started while a change of its prompt is not saved | medium | confirmed | small | 9 |
| U12 | After a failed request Statistics shows the old figures under the new period | medium | confirmed | small | 13 |
| U13 | The filter Archived does not show a task that was archived from the panel | medium | confirmed | small | 13 |
| U14 | When the usage can no longer be read, the bars keep the old figures without a word | medium | confirmed | small | 13 |
| U15 | Links in a report lead away from the board, and its images are loaded from the network | medium | confirmed | small | 4 |
| U16 | With 300 finished tasks every update of the page takes more than a second | medium | confirmed | medium | 12 |
| U17 | Opening a task does not take the keyboard to it; "Answer" does so only the second time | medium | confirmed | small | 13 |
| U18 | After a toast over the list of keys no toast can be shown any more | medium | confirmed | small | 13 |
| D2 | `claude-backlog go` says "Already running." when nothing runs | medium | confirmed | small | 10 |
| D3 | The screenshots show a rule for "Keep for me" that no longer exists | medium | confirmed | small | 14 |
| D4 | The nightshift guide says that `-w` turns on `--no-overshoot`; it no longer does | medium | confirmed | small | 14 |
| D5 | Two documents of the proposals describe the author's own usage | medium | confirmed | small | decision |
| E32 = B8 | An error in the bookkeeping turns finished work into "internal error" and leaves the attempt open | medium | confirmed | small | 6 |
| E30 | A clock that was wrong once blocks the reading of the usage and the statistics | low | confirmed | small | 11 |
| E31 | A reading that is 6 points lower than the last one sets all task budgets to 0 | low | confirmed | small | 11 |
| E33 | What the agent started in the background lives on after the task | low | confirmed | small | 3 |
| E34 | The unit file cuts PATH at a space and changes a percent sign in it | low | confirmed | small | 10 |
| E35 | Five guards can be taken out and no test notices | low | confirmed | medium | 2, 3, 5, 6 |
| U19 | A change of another task takes the focus out of the tab Settings of a task | low | confirmed | small | 9 |
| U20 | "Press Run now to go on with the queue" comes after settings that make no room | low | confirmed | small | 10 |
| U21 | Long logs and large diffs are cut without saying so | low | confirmed | small | 13 |
| U22 | "Write it myself" for the second time ignores a changed description | low | confirmed | small | 1 |
| U23 | "Up" and "Down" seem to do nothing while a filter or the search is on | low | confirmed | small | 13 |
| U24 | An archived task that was merged offers the merge command again | low | confirmed | small | 12 |
| U25 | When the service does not answer, the messages mislead | low | confirmed | small | 13 |
| U26 | Names and roles that a screen reader misses | low | confirmed | small | 13 |
| U27 | Three smooth scrolls ignore "reduce motion" | low | confirmed | small | 13 |
| U28 | Words that do not say what happens, or differ from place to place | low | confirmed | small | 14 |
| B10 | Seven columns of `tasks` are dead | low | confirmed | small | 6 |
| B11 | The state of the board has the full text of every task | low | confirmed | small | 12 |
| B12 | An edit of the prompt is lost when an answer is saved at the same moment | low | confirmed | small | 7 |
| B13 | Deleting a task leaves its folder with the prompt and the logs | low | confirmed | small | 12 |
| B14 | After 55 drops at the same place a card lands in the wrong one | low | confirmed | small | 7 |
| D6 | The tutorial sends the reader to the wrong tab for "Max 5-hour windows" | low | confirmed | small | 14 |
| D7 | The design says that all commands use the service when it runs | low | confirmed | small | 14 |
| D8 | Details of the design that are behind the code | low | confirmed | small | 14 |
| D9 | Decisions in section 14 that a later one replaced, without a note | low | confirmed | small | 14 |
| D10 | The changelog names an old schema | low | confirmed | small | 14 |
| D11 | Gaps in the Bulgarian guide | low | confirmed | small | 14 |
| D12 | One switch has three names, and a warning names a setting that does not exist | low | confirmed | small | 14 |
| D13 | Texts that name something that is not there | low | confirmed | small | 14 |
| D14 | Details in the documents and the help of nightshift | low | confirmed | small | 14 |
| D15 | A second nightshift guide in HTML, unlinked and behind | low | confirmed | small | decision |
| D16 | Typographic characters in nightshift, against CLAUDE.md | low | confirmed | small | 14 |
| D17 | A folder of the author's computer is used as an example | low | confirmed | small | 14 |
| D18 | Code that nothing uses | low | confirmed | small | 12 |
| D19 | An idea that is half done and quotes old texts | low | confirmed | small | 14 |

### Severity and corrections

- **E17 = B1**: medium in engine.md, critical in database.md. Here high: nothing is deleted and the
  file can be repaired by hand, but the board does not open any more, and two processes that start
  together after an update are enough.
- **E18 = B3**: medium and high. Here high: Hold and Delete are answered with yes, and the task runs.
- **E8 = B9**: high and medium. Here high: the queue stands still until someone looks.
- **E32 = B8**: low and medium. Here medium, because the open attempt also spoils the statistics.
- **E1 = B4**: critical and high. Here critical: it deletes work.
- **E25 = U11**: one cause, `core.quotePath`, in three calls of git.
- **E12** was plausible and is confirmed: KDE gives the time in milliseconds (its source was read).
- **E8**: its test fails as printed, because pytest counts the exception that it provokes. The
  finding holds (docs.md, "Corrections to the other reports").
- **D1** is from docs.md and was confirmed there.

## What was checked

- The tests of E1 to E12 in engine.md were run again from a temporary file: they show what the report
  says. B1 was reproduced on a scratch database: after half of migration 9 it cannot be opened.
- U1 to U7, E18 and B5 were read again in the code, with the guards around them. A browser was not
  used; ui.md has a list of what to look at in one.
- The suites of both packages (731 and 458 tests) and ruff pass on the reviewed commit.
- The medium and low findings of the other reports were taken over as they are. Where their code was
  read for docs.md, nothing spoke against them.
