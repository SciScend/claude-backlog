# claude-backlog - design

Status: reviewed (2026-10-18) and implemented: phase 1 (section 11) and what the
decisions of section 14 added since. Version 0.1.0 was released on 2026-12-24.

This version replaces the CLI-only draft of 2026-10-17. It keeps what was
good there (claude-nightshift as the engine, the unattended preamble,
`STATE.md` and `SUMMARY.md`, the exit code mapping, `systemd-inhibit`) and
puts a board in the browser at the center.

Decided so far:

- The queue starts in two ways: when I press **Run now**, or **when I am
  away**, i.e. when the screensaver has been on for a while (section 4).
  There are no run windows or timers.
- The tasks leave a part of the week for me ("Keep for me"). By itself it goes
  down by a seventh of the week each day, so they cannot use up the week in its
  first days; or I set it by hand until the weekly reset. They stop at **80%**
  of a 5-hour window, and by itself the next task waits while more of the window is
  used than of its time has passed (section 4, "Ceilings and budgets" and "The clock
  of the 5 hours").
- Every task in a git repository runs on **its own branch, in its own git
  worktree**, from the first version on.
- The board can also be opened **from the phone**, from anywhere, through
  Tailscale (section 3, "Access").
- **Open source** on GitHub (MIT), written so that anyone with Claude Code
  on Linux can install and use it, not only on the author's machine
  (section 12).

## 1. Goal

Use Claude as fully as possible while I am away from the computer.

- When I have a long task that Claude can do on its own, I put it in the
  backlog with its prompt and a priority.
- When I leave, I press "Run now", or I just walk away and the queue starts
  by itself once the computer notices I am gone. Claude works through the
  backlog, one task at a time or several, and stops when the week is used up,
  when the queue is empty, when I come back (if it started by itself), or when
  I stop it. What is kept for me of the week it leaves alone.
- A board in the browser shows every task. On it I add tasks, change their
  priority by dragging, watch the running one and read the results.
- Each task's work lands on its own branch, so I review it as a diff and
  merge what I want. My working copy is never touched while tasks run; the
  only change to it is a merge I start myself.

## 2. Overview

One program, `claude-backlog` (Python, uv). It runs as a systemd user
service (`claude-backlog serve`) that does three things:

```
                 browser (http://127.0.0.1:8765)
                          |
+-------------------------v--------------------------+
| claude-backlog serve  (systemd user service)       |
|                                                    |
|   web UI + JSON API  <-->  SQLite backlog.db       |
|        | Run now / Stop       ^                    |
|        v                      |                    |
|   runner ---------------------+                    |
|        ^ away / back                               |
|   presence watcher (screensaver state)             |
+--------|-------------------------------------------+
         | one process for each running task
         v
  git worktree add -b backlog/<id> ~/.local/share/claude-backlog/worktrees/<id>
  systemd-inhibit claude-nightshift -f prompt -t 100 ...  (cwd: the worktree)
         |
         v
   claude -p ...
```

- **Web UI and API**: the board (section 3).
- **Runner**: when started, it takes the top task, prepares its worktree,
  builds its prompt, runs it through claude-nightshift, records the result,
  and goes on with the next task until a stop condition (section 4).
- **Presence watcher**: notices when I am away and when I am back, and
  starts or stops the runner accordingly (section 4).

Everything lives in one data folder, by default
`~/.local/share/claude-backlog/` (`$XDG_DATA_HOME/claude-backlog`, or
`$CLAUDE_BACKLOG_HOME` when set):

```
~/.local/share/claude-backlog/
  backlog.db                  tasks, runs, settings (SQLite)
  backlog.db.schema-<N>       the database before it was migrated from schema N
  service.lock                held by the service that runs; says its port
  tasks/<id>/                 per task, outside the project:
    prompt.md                   the last built prompt
    STATE.md                    progress across attempts (written by Claude)
    SUMMARY.md                  the result and done signal (written by Claude)
    NOTES.md                    my notes to the task (section 6)
    QUESTIONS.json              what the task asks me, when it may (section 6,
                                "Deciding or asking")
    ANSWERS.md                  my answers (written by the board)
    limits.json                 its limits, which nightshift reads again as it runs
    nightshift-status.md        nightshift's status file
    session-id                  the last Claude session of the task (nightshift
                                --session-file), continued by the next attempt
    logs/<run>.log              nightshift --log-file output, one per attempt
    logs/<run>.events.jsonl     nightshift --events-file output: waits, sessions
  worktrees/<id>/             the task's git worktree
  reports/YYYY-MM-DD-HHMMSS.md  one report per run of the queue
```

The folder is only for me (mode 0700), because it has my prompts, the logs and
copies of my projects. The service and the commands close one that is open, from an
older version, when they open the database.

Keeping the task's own files in `tasks/<id>/`, outside the worktree, means
they never end up in a commit and survive when the worktree is removed.

Other ways in, for when the browser is not the easiest:

- CLI: `claude-backlog add`, `list`, `go`, `stop` (section 9).
- A Claude Code skill, `/backlog`, that turns the task being discussed in
  the current session into a backlog task (section 7).
- Codex, as an agent that adds tasks (the same skill) and as an agent
  that does them (section 15).

### Why a service

The board should be there whenever I open it, like a bookmark, without
starting anything first, and something has to watch for "away" all the
time. One long-running user service does both. It is wanted by
`default.target`, not `graphical-session.target`: some desktops (Cinnamon,
checked 2026-10-18) never start the latter, and the screensaver is reachable
on the user's session bus either way. The unit uses `KillMode=mixed`, so on
shutdown the service stops the running task itself (it goes back to the
queue) before anything else is killed. `claude-backlog install` writes and
enables the unit.

### One service for each data folder

Two services on the same data would run the same tasks twice, in the same
worktrees, and the second one would take the running tasks of the first for those
of a service that died. So `serve` first takes an exclusive lock (`flock`) on
`service.lock` in the data folder and holds it for as long as it lives. A second one
says which process and address the first has, ends with exit code 1 and has not even
opened the database. The system frees the lock when the process ends, also after a
crash, so nothing has to be cleaned up.

The service binds its two ports before it touches a task, and then writes the port
and its process id into the file. The commands that need the service (section 9) read
the port there, and only while the lock is held. They do not use the port of the
settings: the service may have been started with `--port`, and another board, with
another data folder, may listen on that one.

### claude-nightshift: one repository, its own process

nightshift does the hard part of running one task: waiting out 5-hour
limits, resuming, and stopping at the common limits and the task's
budget. It is tested and useful on its own. Backlog runs it as a separate
process once per attempt and acts on its exit code; it does not decide
anything from usage figures itself. The separate process stays: a
crashed or killed attempt never takes the board down, Stop is a plain
SIGINT, and nightshift's "one task, one exit code" boundary keeps both
sides simple.

**One repository** (since 2026-12-05, section 14, item 13). nightshift
lives in this repository under `nightshift/`, as a member of a uv
workspace whose root is claude-backlog. It is still its own package
(`claude-nightshift`, with its own README, changelog and version) and
can be installed and used without backlog. Almost every backlog feature
since the first release needed a change in nightshift too; in one
repository such a feature is one commit, tested by one CI run, and a
checkout always has a backlog and a nightshift that belong together.
Installing backlog installs the nightshift next to it (an editable
install of the checkout makes both editable). The old
SciScend/claude-nightshift repository is archived and points here.

**The contract** between them, all of it in nightshift's options and
files, never in its log text:

- Options: what the runner passes (section 6, step 4).
- Exit codes: section 6, step 5. `7` is the task's weekly budget, or the
  weekly limit of its model (below, change 16). `8` (protocol 3) is
  nightshift's 5-hour budget of a task (`--window-budget`), which backlog
  does not use (section 14, item 16).
- Files nightshift reads or writes for backlog: the limits file
  (`--limits-file`, read again during the run), the status file
  (`--status-file`), the session file (`--session-file`) and the events
  file (`--events-file`, below).
- JSON on stdout: `--usage-json` (the usage bars, the last reading of a
  5-hour window, the figures of the rule for extra tasks, section 5, and
  `next_task`, whether the clock of the 5 hours allows a next task, section 4),
  `--runs-json` (what each run spent of the
  week and, `window_spent`, of the current 5-hour window, `window_total`,
  the same over all its windows, `weight`, its tokens priced in US dollars,
  `model`, the model its sessions reported, and `windows`, the 5-hour
  windows it counted, from the ledger) and `--capabilities`.
- The events file: one JSON object per line, appended as things happen,
  each with `time` (epoch seconds) and `event`:
  - `wait`: nightshift sleeps; `reason` is `5-hour`, `window-limit`,
    `weekly`, `reserve` or `usage-endpoint`, `until` the epoch it wakes
    at, `message` the line it also logs. `window-limit` is the common
    5-hour ceiling, `reserve` the tasks' weekly line (section 4).
  - `wait-end`: the sleep is over (time up, or a changed limits file).
  - `session`: a Claude session starts.
  - `resume-failed`: the session given with `--resume-session` could not
    be continued; the task starts afresh.
  - `action` (protocol 7): the agent starts a tool; `id`, `tool` (its name)
    and `target`, what it works on in one line of at most 300 characters:
    the file, the command, the pattern. `agent` is true when an agent that the
    session started does it. `action-end` with the same `id` when it is over;
    `failed` says how. Never the output or the content of a file.
  - `say` (protocol 7): what the agent writes between its actions, at most 600
    characters.

  The board says "Waiting until ..." when the last event is a `wait`,
  takes the waits (each `wait` to the next `wait-end`, or to now while it
  lasts) off an attempt's time, and records an attempt as fresh after
  `resume-failed`. The log stays for
  people to read; nothing is parsed out of it.
- `--capabilities` prints `{"name", "version", "protocol", "agents"}`.
  `agents` says which agents are installed and where the usage of each is
  read (section 15). `protocol` is an integer that nightshift raises whenever it changes something in
  the contract that backlog relies on. Backlog knows the protocol it was
  written for; when the nightshift it runs reports another one (or is
  too old to know `--capabilities`), the board warns that the two do not
  belong together and tasks are not started. Within one repository this
  only happens when the installation is mixed up. The answer is kept until the
  service restarts. When nightshift could not be asked (it took too long, or
  failed), the board says so and asks again, at most every 10 seconds.

Changes backlog needed from nightshift so far, all made in nightshift:

1. `--usage-json`: print current usage (7-day %, 5-hour %, reset times)
   and exit. The board shows it; nothing is decided from it.
2. `--status-file PATH`: put the status file where backlog says
   (`tasks/<id>/nightshift-status.md`) instead of the working directory.
3. A separate exit code, `5`, for "usage unreadable" (today it is part of
   exit `1`). It is an environment problem, not a task failure, so backlog
   does not fail every task in turn on it. nightshift itself waits for
   up to an hour when there is no answer (no network, or the usage service
   is busy; for Codex also an HTTP 429) before it exits `5`; backlog then
   waits too (sections 4 and 6) and stops the queue only when the usage
   stays unreadable.
4. A session that hits the usage limit counts as a limit even when it
   then ends with a "success" result (background agents reporting back
   after the limit), so a task is not taken for finished at a limit.
5. Budgets (section 4, "Ceilings and budgets"): a weekly budget per task key over all
   its runs (`--task-key`, `--task-budget`, `--use-leftover`), my
   reserve released gradually (`--reserve`, now only for Codex), limits read again from a
   file while the run goes on (`--limits-file`), exit `7` with a time to
   try again in the ledger, and the reserve figures in `--usage-json`.
6. `--session-file PATH` and `--resume-session ID` (section 6,
   "Continuing the session"): nightshift writes the id of each session it
   runs to the file, and a run can start by continuing a given session
   (falling back to a fresh start when that session cannot be resumed).
7. `--events-file PATH` and `--capabilities` (above), so the board reads
   events instead of log lines and checks the protocol instead of
   searching `--help` for option names.
8. Common ceilings that hold during a session (protocol 3; section 4,
   "Ceilings and budgets"): `--hard-stop` for a run in the ledger checks
   the tasks' weekly line in the watcher that already checks the budgets;
   `--window-margin` and `--week-margin` stop a little early;
   `--min-week-left` is the room a start needs; `--window-budget` is a
   5-hour budget of the task (exit `8`), for use without backlog. `-w` no longer implies
   `--no-overshoot`, which refused a start within one window's cost (8
   points) of the ceiling.
9. A Claude session whose result is not a success is never a completed
   task, also when the process exits 0 (without a structured result, in
   raw text mode, exit 0 still is one). A session interrupted from outside
   - its result is `error_during_execution` with exit 0, or the process
   ended by SIGINT or SIGTERM - while nightshift was not asked to stop goes
   on with the same session, at most twice in a row and without counting as
   a retry. The message that continues it says that the interruption did not
   come from the user, because the interrupted session ends with a note that
   tells Claude to wait for them. After that, or when the session's id is
   not known, the run fails (exit `1`) and the log names the interruption.
   A stop by nightshift itself (Stop, Pause, a ceiling, a budget) is
   handled as that stop, whatever result the session ends with.
10. The windows of a task over several runs (protocol 4; section 4, "How
   long a task may work"): `--windows-used N` says how many of the `-w`
   windows the task's earlier runs used, `windows` in `--runs-json` how
   many this run added, and `max_windows` in the limits file changes `-w`
   during the run. A window counts only when the run got a fair part of it.
   When the last one is used up the run exits `4` at once, without waiting
   for the reset, and with `-w N` a wait for a reset uses up none of
   `--max-retries`.
11. What the history needs (protocol 5; section 5, "The history of the
   usage"): `weight`, `window_total` and `model` per run in `--runs-json`;
   `five_hour_at` and `weekly_at` (when each figure was read) and
   `requested` (whether this call asked for the usage) in `--usage-json`;
   and `--usage-request`, which says whether `--usage-json` may ask:
   `always` as before (its answer goes into the ledger too), `never` (only
   the ledger's last reading), or
   `shared`, which follows the rule of the runs: a recent reading of a run
   will do, only one process asks per interval, and the answer goes into
   the ledger for the runs.
12. The figures of the rule for extra tasks (protocol 6; section 5, "Extra
   tasks near the end of a window"): `extra_task` in `--usage-json`, and in
   the ledger the 5-hour readings of the last 20 minutes and since when
   sessions have been going on.
13. What a session does (protocol 7; section 3, "The task's panel"): the
   events `action`, `action-end` and `say`, for Claude and for Codex, so the
   board can show "Edit src/parser.py" without reading the log.
14. The daily plan of the week (protocol 8; section 4, "Keep for me"):
   `--keep auto` keeps what the plan says, `--keep PCT` exactly that much, in the
   week that was going on at `--keep-since EPOCH`; after its reset the plan holds
   again. Both are also in the limits file (`keep`, `keep_since`), and win over
   `--reserve`. `shares` in `--usage-json` gets `mode` (`auto`, `manual`, or
   `reserve` for the old rule) and `changes_at`, when what is kept changes next.
   With `keep`, `released` is 0 and `leftover` is the room below the line.
15. An agent never works without nightshift (no change of the protocol):
   - Output that is not UTF-8 is read with replacements. When reading it fails
     all the same, nightshift ends the agent before it ends itself. For the case
     that nightshift is killed, each session has a small guard process that sees
     it and ends the agent (`PR_SET_PDEATHSIG` would reach only the agent itself,
     and only on Linux).
   - What the agent started ends with its session, also after a success: its
     process group and, on Linux, all processes with the mark that the agent gets
     in its environment (`NIGHTSHIFT_SESSION`), because Claude Code runs each shell
     command in a session of its own. A process that holds the output open keeps
     the task for 3 seconds at most. The time counts from the end of the agent's
     process, not from its `result`: a session can go on after a result.
   - An outage of the agent's API (HTTP 5xx, a refused connection) is waited out with the
     same session, in steps of 1 to 5 minutes, for up to an hour of waiting; then
     exit `1`. A session that did work before it broke off starts a new hour and
     counts for `--max-retries`. The events file does not name this wait.
   - The prompt goes to both agents on stdin: an argument has at most 128 KB, and
     every user of the computer can read it.
16. Which limit refused a session (no change of the protocol). Claude names it in its
   output, with its reset time. The 5-hour limit is waited out as before. The limit of
   the whole week ends the run with exit `3`. The weekly limit of one model ends it with
   exit `7` and its reset time in the ledger: the task rests, and tasks with another
   model go on. Before, nightshift took each of them for the 5-hour limit and started a
   session at every 5-hour reset, only to be refused again.
17. The clock of the 5 hours (protocol 9; section 4, "The clock of the 5 hours"):
   `next_task` in `--usage-json` says whether the figures allow a next task. It has
   - `allowed`, and `code`, why not: `ahead` (the usage is ahead of the clock),
     `no-figure` (there is no 5-hour figure although the pool has such a window, or no
     reset time with 20% or more used), or null;
   - `clock`, the percent of the window's time that had passed at `clock_at` (epoch), or
     null without an open window;
   - `starts_at`, with `ahead`: when the clock reaches the usage, never after the reset.

   nightshift itself does nothing with it: a run is not held because of the clock.
   `--usage-request shared` now also takes a recent reading without a 5-hour figure
   for Codex, whose plan may have no such window; before, each call asked again.
18. `--reminder-file FILE` (protocol 11; section 6, "The reminder of the steps"): Claude
    gets the text of the file each time a session is continued or its context was
    compacted. In a session that goes on it is a part of the message, after "continue";
    after a compaction there is no message, so nightshift passes a `SessionStart` hook for
    `compact` with `--settings`, beside the user's own hooks. It has no effect for Codex.
19. `unreachable` in the answer of a failed `--usage-json` (protocol 12; section 3, "What
    is old, cut or failed"): it asked and got no answer, as without a network.

## 3. The board

```
+------------------+-----------------------------------------------------------------------+
| # claude-backlog | Board  (2 running) (3 needs you) (6 queued)  [Search] [Away] [Run now v] [+ New task] |
| [All projects v] |-----------------------------------------------------------------------|
|                  | [All] [Active] [Needs you 3] [Blocked] [Not merged 1]  Idle. 6 tasks in the queue. |
| > Board          |-----------------------------------------------------------------------|
|   List           | On hold 2  | Queue 6  High | Running 2   | Needs attention 1 | Done 24 |
|   Inbox        3 | .--------. | .----------.  | .---------. | .-------------.   | .------.|
|   Live runs    . | |api  53 | | |web    61 |  | |api   58 | | |cli      49  |   | |docs  ||
|   Statistics     | |Title   | | |Title     |  | |Title    | | |Title        |   | |Title ||
|   Settings       | |        | | |          |  | |> Edit x | | |! Failed     |   | |done  ||
|                  | |opus    | | |2 after 53|  | |### 3of6 | | |             |   | |$1.20 ||
| Parallel   - 3 + | '--------' | '----------'  | |12m $0.48| | '-------------'   | '------'|
| 5 hours 62%      |            |  Normal       | '---------' |                   |         |
| Week 38%         |            |  ...          |             |                   |         |
|  // Keep for me 43%|            |               |             |                   |         |
| Today      $4.10 |            |               |             |                   |         |
| [Light] [Ctrl K] |            |               |             |                   |         |
+------------------+-----------------------------------------------------------------------+
```

The board has six views: **Board**, **List**, **Inbox**, **Live runs**,
**Statistics** and **Settings**. The frame around them is always the same: a
side menu, a header and, under it, a bar for warnings when there are any. A
task opens in a panel at the right, over any view. The address of the page
names the view and the open task (`#/list`, `#/board/api-v2-17`), so reloading
keeps both and Back closes the panel.

It follows a design made as a prototype
(`docs/proposals/claude-backlog-design-by-gemini.jsx`); which part of it became
what is in `docs/proposals/redesign.md`.

Three rules hold for all of it:

- Nothing here holds a task up. The board shows what waits for me; it never
  makes a running task wait for an answer.
- Only what is true and does something is shown: a figure that is not known is
  "-" or absent, and an action that is not possible now is absent, or disabled
  with its reason.
- The page talks only to the service on this computer. It is plain HTML, CSS
  and JavaScript without a build step; the two typefaces, Inter and JetBrains
  Mono, are files of the package (SIL Open Font License).

### The look

- **Surfaces**: four steps, from the canvas to a raised part, with hairlines
  between them. The dark theme is a warm graphite, not black; the light one a
  cool white. The theme is the one of the system until the button in the menu
  changes it; the choice is kept in the browser, and is forgotten when it is
  the system's again.
- **Tones**, soft and each with one meaning, always together with a word or an
  icon: terracotta for the brand, the main button and work that goes on; amber
  for what needs me; sage for what is done and for "on"; rose for a failure and
  for what cannot be undone; plum for a prompt that Claude writes. Everything
  else is grey: there is no blue. The two usage bars have a scale of their own,
  from green to red (below, "The menu").
- **Type**: Inter for text, JetBrains Mono for numbers that change, branches,
  files and models. 14 px for text and titles of cards, 12 px for the rest,
  never below 11 px.
- All text has a contrast of at least 4.5:1 to what is behind it, in both
  themes, also on the colours of the projects. `tests/test_contrast.py`
  computes it from the style sheet.
- **One dropdown** for the whole board, in its own style instead of the browser's. The
  open menu covers its field, so the chosen value is seen once, in the menu, with a
  check mark. It opens over dialogs and the panel, and stays inside the window: it
  moves or scrolls when there is no room. The keys are those of a native one: arrows,
  Home, End, Page Up and Down, the first letters, Enter, Space, Tab (takes the marked
  one and goes on) and Escape (closes only the menu). On a closed field the arrows and
  letters open the menu and change nothing yet. A redraw waits while a menu
  is open in the part it would replace.
- Motion only answers an action, except for two signs of work that goes on: the
  dot of a running task and the current step. With reduced motion they stand
  still, and what a script scrolls to is there at once (`gliding` in `core.js`).

### Colours of the projects

Which cards belong together must be visible at a look, across the columns.

- Every project with a task has a colour, also when all its tasks are finished or
  archived. Grey would look disabled, and a project should be known by its colour
  everywhere. Grey is for what is not a project: surfaces, muted text, the heads of
  finished cards.
- The **head of the card**, a strip over its whole width, is in the colour of
  the project, with a solid square and the project's name. The rest of the card
  stays neutral, so the tones above keep their meaning there. A finished card has a
  grey head with the square in the colour, so that twenty projects in Done do not make
  a rainbow. The same square and name stand in the project menu, List, the Inbox,
  Live runs, the panel, Statistics and Cmd/Ctrl+K.
- The service gives the colour (table `project_colors`, section 5), so it is
  the same after a reload and on the phone. A project keeps it when its last task is
  finished, and what other projects do does not change it.
- Projects that are **active**, with at least one task that is not finished
  (drafting, on hold, in the queue, running or needs attention), come first: they have
  different colours as long as there are enough. A project that becomes active gets a
  colour that no active project has, if possible one that no finished project has
  either. If it had a colour, it keeps it, unless another active project has it by then.
  A finished project without a colour gets the least used one.
- There are seven hues of equal strength, chosen to be far from each other and
  from blue: teal, lilac, olive, pink, mint, sand and clay. The eighth to the
  fourteenth project have the same hues with a striped head. With more than
  fourteen projects a finished one may share its colour, and with more than fourteen
  active ones the least used colour is given twice; the name tells them apart.
- Two projects whose folders have the same name are shown with the folder above
  it ("work/site", "home/site").
- There is no setting for the colours.

### The menu

- The name and version of the board.
- **The projects**: all, or one of them, with their colours; the active ones
  first, with the number of their unfinished tasks, then the others
  ("Idle"). "All projects" has no number: next to "Active" it would look like the
  number of active projects. The choice holds in every view, is kept in the browser, and
  the counts in the header and the menu keep counting all projects.
  - A click on the button puts a search field exactly in its place, with the list under
    it. The field has the focus and is empty each time; the arrow at its end closes the
    list. The typed characters must be in the name in this order, not necessarily next
    to each other, in any case and any script; spaces do not count. The best comes
    first: the beginning of the name, the beginning of a word, characters in a row.
    What fits equally well keeps the order of the list.
  - While something is typed there are only matching projects, without headings; with
    none the menu says so. An empty field gives the whole list, with "All projects".
  - Up and Down move the mark (at first on the chosen project, or on the first match),
    Enter takes it, Escape and Tab close without a change. A redraw replaces only the
    rows: the field, its text and the marked project stay.
  - The list lies over the page and ends in the part of the window that is seen, also
    above the keyboard of a phone. While it is open the left panel does not scroll, so
    there is at most one scrollbar, that of the list.
  - In a low window (a phone on its side) the whole left panel scrolls, not only its
    upper part, which would be too small for the button.
  - Only the field has a frame. The marked row has a darker background, the chosen
    project a tick.
  - Only this list has the field: the one dropdown (above, "The look") has none.
- The views. The Inbox has the number of things that wait for me; Live runs a
  dot while a task works.
- **Parallel tasks**, above the box with the limits: how many tasks may run at once
  (the setting "Parallel tasks") between two buttons that change it, and under it
  what runs now, in words. There is no bar: a bar here is always a usage limit.

  ```
  Parallel tasks          [-] 3 [+]
  1 running, 1 waiting for a limit
  ```

  - The line is "None running", "2 running", "1 running, 1 waiting for a limit" or
    "2 waiting for a limit". When more tasks run than the number (it was lowered, or
    Run now on a task added some), it goes on with ", no new one until fewer than 2
    run", or ", no new one until they end" when the number is 1.
  - A click changes the number by 1, from 1 to 8 as the slider in Settings. A higher
    number set there is shown, and here it can only go down. The change saves by
    itself one second after the last click, so several clicks are one save; until
    then the number is in the brand color, and Escape puts the saved one back.
  - A higher number lets a running queue start the next task at once; an idle queue
    stays idle, and the balloon says to press Run now. A lower one stops no task.
- **Two usage bars**, "5 hours" and "Week": the used percentage right after the
  name, above the filled part ("Week 41%"), when the window resets at the right,
  and the bar with a handle for its common limit. Hovering "Week 41%" says "Used
  this week, by you and tasks". Both bars, also on the phone, take their colour from
  one scale (`limitColor` in `frame.js`), each by its own used percentage: green at
  0%, amber at 50%, red at 100%, with a smooth passage between them. Red is the end
  of the whole limit: the ceiling and what is kept for me do not change the colour,
  the handles and the stripes show them.

  ```
  5 hours 74%            resets in 2h 14m
  [#########:##.....|///////]
                  [//] Keep for me 20%
           Next task starts at 12:30
  Week 41%                   resets in 4d
  [########:....|///////////]
                  [//] Keep for me 43%
  ```

- **The handle on "5 hours"** is "keep for me" of every 5-hour window, measured from the
  right end of the bar: 20% on automatic, or the value set by hand. It is the common
  ceiling seen from the other side: the setting `window_limit` is 100 less what is kept,
  and only the page turns one into the other (`windowKept` in `frame.js`). Hovering it
  says where the tasks begin to stop, a little before it. Dragging it sets the value by
  hand, in whole percents from 0 to 99; the filled part, the usage, does not move, and a
  click elsewhere on the bar does nothing. Until the value is saved, it is next to the
  handle ("Keep for me 20%"). The move saves by itself, once, when the handle is
  released; there is no Save and no Cancel. The handle has the `slider` role, and the
  arrow keys move it by 1 (Left and Right in the direction of the arrow, Up and Down
  raise and lower what is kept): that is saved one second after the last key, or at once
  with Enter or when the handle loses the focus. Escape during a drag, or before the
  keys are saved, puts it back to the saved value and saves nothing. A handle
  left at the old value saves nothing either. When saving fails, the handle goes
  back and the balloon over it says why. A drawing of the board after a server event
  does not move a handle that is dragged, or whose value is not saved yet. At 0
  (nothing kept) it stays visible at the end of the bar, so it can be dragged back.
  On the phone the rows are higher, so a finger can take it. While the value is set by
  hand the handle has the colour `--brand`.
- **The clock mark**, on both bars: a thin line across the bar at the percent of the
  window's time that has passed. It is no control, much thinner than the handle, and
  lies under it, over the stripes. On "5 hours" it moves by itself between two
  readings: from nightshift's `clock` at `clock_at` to 100 at the reset (section 4, "The
  clock of the 5 hours"). Its tooltip says "36% of the time of the 5 hours has passed.
  The next task starts when not more than that is used"; with a value set by hand only
  the first sentence, because the clock then holds nothing. On "Week" it comes from the
  reset alone, holds nothing, and says "62% of the time of the week has passed". With no
  open window there is no mark.
- **Half of the bar**, on both: a gap of one pixel at 50%, under the stripes, so it
  cannot be seen where they cover it. It has no text.
- **Keep for me 20%**, at the right under the bar, as "Keep for me 43%" is under
  the other one, with the same striped square and the same small button, "Back to
  automatic", at its left while the value is set by hand. Hovering it says "Automatic,
  the next task waits while the usage is ahead of the clock" or "Set by you until you go
  back to automatic".
- **Next task starts at about 12:30**, a line of its own under that one, only while the
  clock holds a task; its tooltip and the status line have the reason: "83% of the 5
  hours is used, but only 36% of their time has passed". The Codex pool is named when
  it is the one that is held. When the usage cannot be read, the line says that
  the next task waits for that.
- **The handle on "Week"** is "keep for me", measured from the right end of the
  bar: it stands at 100 less what is kept now, exactly where the stripes begin.
  Only a value that is not saved yet moves it away from them.
  On automatic it moves by itself, once a day. It works as the one above, with
  values from 0 to 100, and saving a value sets it by hand. Left and Right move
  it in the direction of the arrow, Up and Down raise and lower the value. While
  it is set by hand the handle has the colour `--brand`.
- **The stripes at the end of a bar** are what is kept for me: from the handle to
  the end of the bar. They are no control: no edge line, no grip, and the mouse
  goes through them. They lie over the filled part, so usage that has gone into
  them can be seen, and have two colours, one of which stands out from the empty
  track and from every colour of the filled part.
- **Keep for me 43%**, one number, at the right under the stripes, with a small
  striped square before it as their legend. It is only a text: the handle or
  Settings changes the value. Hovering it (or the handle) says "Automatic, goes down about 14% a day" or "Set by you until the
  weekly reset". While it is set by hand, a small button with only an icon (a
  round arrow, "Back to automatic") stands left of the square; the text does not
  move when it appears. With 0% kept there are no stripes and no square, and the
  handle is at the right end. Without a reading of the usage an automatic value is
  not known: "-", and no handle. While the value is changed, with the handle or in
  Settings, a warning appears under it when it leaves the tasks under 10 points of the
  week: "Tasks get almost no room until the weekly reset." It does not block
  saving. After a move of the handle, which saves at once, it stays for as long as
  that value holds.
- **Codex** has a line of its own with the same figures, shown only when its
  usage can be read (Codex is signed in) or a task uses it.
- **Cost of the tasks**, under the limits and quieter: today and in the last 7
  days. It is no limit; a click opens Statistics, which says what it is.
- The theme, and the button for Cmd/Ctrl+K.

**What a change in the menu says** is in a balloon next to the control, not in a
message at the bottom right, which is at the other end of the screen. It looks like
the value over a handle, moves nothing, and lets clicks through. It is over the
control, or under it where there is no room, and never outside the menu or the
window; a long text goes on to the next line.

| Control | Saved, with the icon of a tick | For |
|---|---|---|
| The handle on "5 hours", its "Back to automatic" | "Keep for me 30%" and under it "Set by you until you go back to automatic" or "Automatic, the next task waits while the usage is ahead of the clock" | 3 s |
| The handle on "Week", "Back to automatic" | "Keep for me 30%" and under it "Set by you until the weekly reset" or "Automatic, goes down about 14% a day" | 3 s |
| Parallel tasks | "Up to 3 at once" or "One at a time" | 1 s |
| Start when away, also in the header | "On" or "Off" | 1 s |

- When the change gives the tasks more room, the queue is idle and tasks wait in it,
  the second line is "Press Run now to go on with the queue", and it stays for 4 s.
- When saving fails, the balloon is red, says "Not saved" and the reason, and stays
  for 6 s. The control shows the saved value again.
- When the control cannot be seen (the menu on the phone was closed, or a dialog is
  open), an error is a message at the bottom right, with the name of the control; a
  success says nothing. The same goes for a balloon whose control disappears.
- The next change of the same control takes the old balloon away at once. When a save
  ends while its control is being changed again, its balloon waits: a new save makes
  it out of date, and it is shown when the change is taken back.
- "Back to automatic" waits for the new automatic value. When that is not known, there
  is no handle and the balloon is at "Keep for me -".
- A drawing of the board neither hides a balloon nor shows it again; it only keeps it
  at its control. Screen readers are told what it says (`aria-live`).
- Messages at the bottom right stay for everything else: the board, the List, a task,
  Settings, Run now and Stop, and "Start when I am away" from Cmd/Ctrl+K.

A percentage that comes from splitting the usage between me and the tasks is an
estimate and has a tilde directly before it, here and everywhere else ("~4% of
25%"). What Anthropic or Codex reports and what I set are exact
and have none.

### The header

- The name of the view, and three counts: running, needs you (what the
  Inbox counts) and queued. A click on one goes there.
- **Search**: number, title, project, branch, model, note. It holds in Board,
  List, the Inbox and Live runs. "/" goes to it, Escape empties it.
- **Start when away**, on or off with one click: start the queue when I am away. Its
  tooltip says after how many minutes, or that this desktop does not tell when I
  am away. Off is for days when I want to keep the week for myself. A balloon at the
  button confirms it (see "The menu").
- **Run now**, with a small menu: until the queue is empty or a limit is reached
  (default), or "until HH:MM" (no new task starts after that time). This is the
  "I am leaving" button.
- While the queue runs, in the same place: **Stop after this task** and, in its
  menu, **Stop now** (the running task goes back to the queue; its `STATE.md`
  and its branch keep its progress). With several tasks running, both apply to
  all of them. When the run started because I was away, there is also **Keep
  running**, so it does not stop when I come back; in a window without room for
  it, it is in the menu of Stop. It also takes back Stop after this task, and it is
  gone while the run stops now.
- **New task**.

With less room the header first gives up the words of the counts, then the
counts, then "after this task" on the button Stop.

Under the header, in Board and List, a strip: at the left the filters, at the
right the **status line**: idle, running (started by me or because I was away),
or stopped and why. The filters are All, Active (drafting, in the queue,
running), Needs you (what the Inbox counts), Blocked (waits for another task,
for the same files or for an answer) and Not merged (finished, with commits that
are neither in the base branch nor in the branch of another task); List has Done and Archived besides.

Warnings (the computer may sleep, nightshift does not fit) and "The board cannot
reach the service" are a bar between the header and the view, in every view.

### Columns

Five columns share the width; one without cards takes less of it. Every column
scrolls by itself, so the names of the columns and the header stay. The first
card of every column is at the same height: the label of the first priority
group that has cards is on the line of the column's name, at its right end; the
other groups have theirs above their cards. The empty groups before the first
one take no room: their drop zones appear only while a card is dragged. An empty
queue says so and offers New task.

- **On hold**: tasks that exist but must not run yet (drafts, waiting for
  something, or waiting for an answer to a question: of the draft, or of the task
  itself, section 6, "Deciding or asking"). The new task form can put a task here.
- **Queue**: what will run, in the order shown, top first. A task marked "waits
  for ..." is skipped until the task it starts after is done (section 6, "Tasks
  on the same project"). One marked "waits for ... (same files)" or "(files
  unknown)" was left out because of a running task of its repository (section 4,
  "Several tasks at once"). It has three priority groups: High, Normal, Low.
  Dragging a card moves it within a group or into another group; that is how
  priority is changed.
- **Running**: the tasks being worked on (up to the "Parallel tasks" setting,
  and up to 2 more started by hand).
- **Needs attention**: failed tasks, and tasks that used up their 5-hour windows
  ("Not finished after 6 five-hour windows. Run again to continue."). The column
  has an amber border while it has cards.
- **Done**: finished tasks, newest first; those finished since I last looked
  carry "new".

A task whose prompt Claude is still writing shows in the column it will go to;
it cannot be dragged until the draft is done (section 3, "New task form").

Dragging between columns: On hold <-> Queue; Done or Needs attention -> Queue
means "run it again" (on the same branch, with the same or an edited prompt); a
card from the queue or On hold -> Running is Run now on it, with its question
about the same files; Running -> On hold is Pause. While a card is dragged only
the columns that would take it light up.

A redraw replaces only the cards that changed, so a click, a selection, the
focus and the place of a scrolled column survive it.

### What is old, cut or failed

The page never shows something old, or a part, as if it were new and whole.

- **The usage** that cannot be read again keeps its last figures, and an amber line
  under the bars says from when they are and why they cannot be read now
  (`value_at` in `/api/state` is the time at which nightshift read the figures, that of
  the older one when the two differ; `read_at` is the time of the last attempt of the
  board). It goes when a run has read both figures after that attempt. Without a network the reason is "no answer from the usage
  service (is this computer online?)", and the board tries again about every minute
  while a page is open, not every 5 minutes. It does so in the background: the page does
  not wait, and hears of the answer. Each try starts Claude Code for about 3 seconds.
  Other errors, such as a rate limit, are not tried again sooner. The line on the phone has the word "old"; Codex's line says the
  same as the amber one. A window whose reset has passed says "reset was 14:05".
- **Statistics** that cannot be read show the error in place of the figures of another
  period or project, and above those of the chosen one.
- **A long log or diff** says that it is cut: Full log has "Show it from the start",
  and Changes counts all changed files and says how many of them are here.
- **When the service does not answer**, a bar under the header says so until it answers
  again, and every action says "The service does not answer. Is it running?".

### What is not saved

What I type stays until I save it, send it or agree to lose it. One list in `core.js`
(`UNSAVED`) knows all of it: the prompt and the settings of a task, answers to its
questions in the panel and in the Inbox, a note, the board's settings and a filled New
task form.

- **An update never changes it.** The text, the caret and the focus stay. When a task
  no longer asks for the answers that I am typing, because it started or was answered
  elsewhere, its questions stay with them; so does an item of the Inbox that a search or
  an update would take away, and the note when the task ends (Send is then off, and the
  hint says why). After a request that failed the panel stays as it is; it closes when
  the task no longer exists (HTTP 404), and not even then over something that is not saved.
- **Leaving it asks** "Discard the changes?": another tab, task or item of the Inbox,
  closing the panel, leaving Settings. Going from the Inbox to another view does not ask,
  because the answer is still there afterwards. Closing or reloading the page asks for
  everything in the list.
- **Nothing starts without it.** What makes a task run or puts it in the queue asks first
  when this task has an unsaved prompt, setting or answer, with Save, Discard and Cancel;
  Save is the one that Enter takes, and when saving fails nothing starts. This holds for
  every button, menu and drag, and for Run now of the queue, which asks for the tasks in
  the queue and for the board's settings. A note does not count: it stays in its field.
  What the service starts by itself, such as when I am away, cannot ask.

### Cards

From top to bottom, in every column:

1. **The head** in the colour of the project: its name, the number of the task
   (the one at the end of its id) and the priority as bars.
2. **The title**, up to three lines.
3. **One strip for each thing that matters now**, with an icon and a tone. At
   most three; the rest is "2 more" and stands in the panel. In the order of
   their weight:
   - a running task: its last action with the file ("Edit src/parser.py"), or
     "Waiting until 14:20, for the 5-hour reset"; then the card is grey with a
     dashed edge;
   - what needs me: questions to answer before it can run or go on (for those of
     the task itself also the first question), a failed draft (and
     when Claude tries again by itself), why it failed, the decisions of an older
     report (a click opens their tab; the same tasks as in the Inbox);
   - what it waits for: another task, the same files as a running one, its
     weekly budget ("tries again Mon 09:00"), the end of the week;
   - finished work that is on its own branch only: "Ready to merge", "Needs update" or
     "Not merged" (section 6, "From done to merged");
   - what may go wrong: a merge conflict, the same files as another task.
4. **The steps** of a running task: a segment for each step of its list (section
   5, "The list of steps") and "3 of 6". Finished ones are filled, the current
   one is taller and pulses gently. Its name is in the tooltip and the
   accessible text. When the task goes back to an earlier step, so does the bar.
   Without a known list there is no bar. It shows steps, not time.
5. **The foot**: at the left model and effort when they differ from the
   defaults, the agent when it is not Claude, "attempt 2", "no branch"; at the
   right the time worked and the cost. A finished card has the time it was
   finished, its commits, and "merged" or "included in 58". A report from
   before the Choices tab adds its number, "4 decisions", without a strip: it
   does not tell questions from choices.

The **time worked** is without the waits: it stands still while nightshift waits
and goes on when the wait ends. The **cost** is only a sum ("$1.20"): what all
attempts of the task cost at the prices of the API. Its tooltip says that it is
not a bill and when it is not exact; Statistics explains it once.

Buttons: Pause and Resume are always there. Top, Up, Down and Hold appear in the
head of the card, and Queue it, Run again, Answer, Retry the draft and Write it
myself in its foot, when the mouse or the focus is on the card. On a touch screen
all of them are always there, large, at the bottom of the card. With a filter or a
search on, Up and Down go over the next card that is shown, also past hidden ones.

### The task's panel

A click on a card, a row or an item opens it at the right. It lies over the view
but does not cover all of it, and another card can be clicked while it is open.
Its left edge can be dragged; the width is kept in the browser, and a double click
on the edge sets it back. Escape, the
cross and a click on the empty board close it; Back too. On the phone it fills
the screen. Opened with the keyboard, it takes the focus to its title, and closing it
gives the focus back. Answer, Write it myself and Write a note go to their field.

Its head has the project, the number, the state, the title, the branch and the
worktree (a click copies them), the model and effort ("Model and effort" below),
the time and the cost. The **state** is a menu with the changes that are possible now: a
queued task can go on hold, a paused one can resume, a finished one can run
again. Under the head a banner says what the task needs from me, or that merging
it conflicts with something, with the button that solves it or leads there.

The **actions** are at the bottom of the panel, in every tab: Run now (in the
queue; section 4, "Run now on a task"), Run next, Put on hold, Add to the queue,
Pause, Resume, Run again with or without a note, Merge into <base branch>, as far
as the state allows them. Under **More** are the rarer ones: Start fresh next
time (section 6, "Continuing the session"), Archive, Delete the branch, Delete the
task. A finished task with nothing left to merge or to decide has Archive first
instead. Only the next step is highlighted; what the banner offers already is not
repeated. While the prompt or a setting is being changed, Save and Discard are in
their place, and what drops the changes or starts the task asks first ("What is not
saved"). Save sends only the fields that were changed here.

Below are up to seven tabs: **Overview**, **Choices** (only when there are any),
**Prompt**, **Settings**, **Log**, **Changes** and **Usage**. Each fact has one place in it; a
tab that needs a fact of another one links to it.

- **Overview**:
  - when the task stopped to ask, its questions: each with why it recommends what
    it recommends, a button for each answer with the recommended one marked, and a
    field for an answer of my own; and "Send answers" (section 6, "Deciding or
    asking");
  - after a draft, Claude's questions with their assumptions and an answer field
    each;
  - for a task that has not started, the files it shares with other unmerged
    tasks, with "Start after it";
  - `SUMMARY.md` rendered, when there is one, without what the Choices tab shows.
    What only I can do ("## Only you can do") and what is left open ("## Left
    open") stay here. A report, here and in
    the other places, neither leads away from the board nor loads anything: a web
    link opens in a new tab, a link to a file is text with its path, and an image
    is a link (one that is in the report itself, as `data:`, is shown);
  - **Steps**: the list of the task's steps, with ticks at the finished ones and
    a mark at the current one while the task runs. Steps that are open after the
    end stay open. While a task runs without a list it says "No steps yet".
    Below it, when it applies, one hint that the list was not kept as it should
    be (section 5, "The list of steps");
  - the branch: name, base commit, number of commits, the merge check (which
    branches it conflicts with, and in which files) with "Update with Claude" or
    "Combine with Claude", and the command to merge by hand (section 6, "After a
    task"). When the branch is deleted, one line says so and what became of its
    commits ("The branch is deleted; its commits are in main."), and the commits are
    still listed (section 6, "A deleted branch");
  - the notes the task got while it ran, and whether it has read them;
  - the files that the last attempt changed and read, from nightshift's events;
  - the first lines of the prompt, with a link to its tab;
  - "About the task": the folder, priority, what it starts after, "Starts from",
    agent, its files and when it was added. "Starts from" is the branch that the
    task's branch starts from, or did (section 6, "Tasks on the same project"),
    also before the task runs; "no branch (detached HEAD)" when the project had
    none checked out. A folder without git has no such row;
  - the progress notes (`STATE.md`) without the steps, folded;
  - no usage figures. When a task waits, rests or stopped because of a limit, it
    shows the same text as the card and a link **Usage**, which opens that tab.
    When its own limits stopped it, the link is to **Settings**, where they can be
    raised.
- **Prompt**: the title and the prompt, editable while the task is not running. Right
  under the prompt one line says who wrote it: "Written by Opus 5.6, medium effort",
  the same with ", edited by you" once I changed its text, "Written by you", or
  "Author not recorded" for an older task
  (section 5, "Who wrote the prompt"). It is there in every state, but not while Claude
  writes the prompt or while there is none after a failed draft. The cards, List and
  Overview do not show it.
- **Settings**: everything else that can be set for the task, in two groups:
  - **Task**: folder, "start after"; agent, model and effort on one line; priority,
    decisions ("Decide itself" or "Stop and ask me") and "Continue the previous
    session". Locked while the task runs, with a note that
    says why; the folder and "start after" stay fixed as long as it has a branch.
  - **Limits**: weekly budget, "Max 5-hour windows" and "Use what I leave
    unused". They can be changed while the task runs too. An empty field is the
    default, which is named.
- **Log**, for one attempt (a select chooses which), live while it runs. Without a
  choice it is the newest one, and it follows when the task begins another:
  - **Activity**: what the agent did, a row for each action with the hour, the
    action, its file or command and how long it took; a failed one is marked.
    What the agent said stands between the rows. It comes from nightshift's
    events (section 2, "The contract"), not from the log. A filter shows only
    changes, only commands or only what failed.
  - **Full log**: nightshift's log as it is; of a long one the end, with a button
    for all of it. An attempt from before the events were recorded has only this one.
  - **Note to the task**, while it runs (section 6, "Notes to a running task");
    Send does nothing while a note is on its way.
- **Changes**: the number of lines added and removed, the changed files, and the
  diff of the chosen one with its line numbers. It shows the same after the branch is
  deleted; when the commits are not in git any more, it says that in words.

### Model and effort

They are always shown together and in one form, in the head of the panel and in
the List: "sonnet-5-6, medium effort". A value that is not the task's own says
where it comes from:

- "opus-5-6 (last run)": the task names no model, and this is what its last
  attempt used ("this run" while it runs). An attempt of the agent that does not do
  the task now does not count. The effort of the last attempt the same way.
- "opus (default)", "high effort (default)": what the task would start with now. A
  model of the other agent does not count, neither the task's nor that of the
  settings (section 15, "The task's agent").
- "default model", "default effort": it is not known which; a tooltip says so.

**Default** in a field for the model or the effort names its value too: "Default
(opus)", "Default (high)". This holds for the New task form, the task's Settings
tab and the board's Settings. The value comes from the board's settings, and when
that is empty from Claude Code's own (in the board's Settings only from those).
It follows what is chosen in the form: Claude Code's effort depends on the model,
and for Codex nothing of Claude Code is shown. It is only shown, never stored: a
task without a choice starts with the settings of that moment.

**Claude Code's settings** are only read, for `model` and the effort. From the
highest to the lowest:

1. `.claude/settings.local.json` at the root of the repository (Claude Code uses
   that one for its worktrees too), or in a folder without git;
2. `.claude/settings.json` of the project folder. In a repository only when git
   tracks it: the task runs in a worktree, which does not have the file otherwise;
3. `settings.json` in `$CLAUDE_CONFIG_DIR`, or else in `~/.claude`.

The model is the first `model` found. The effort is the first one that holds for
the model with which the task would start: in each file its own entry in
`modelSettings`, else `effortLevel`. In the user's file (3) Claude Code ignores
`effortLevel` for Opus, Sonnet and Haiku from 5.5 and Fable from 5.2 on, so the
board does too. An alias such as `opus` is the latest version, and which one that
is only Claude Code knows: when a file has entries for versions of that family,
the effort is not known.

What cannot be told is "Default" without a value, never a guess: no file, a file
that cannot be read, a name the board does not know. The board does not look at
environment variables (`ANTHROPIC_MODEL`) and at settings managed by an
organization, which can override these files. The page gets the model and the
effort and nothing else of the files.

**The model is chosen from a list**, never typed: the models that are available on
this computer, as `/model` in Claude Code lists them. The list is the same in the New
task form, the task's Settings tab, the board's Settings and "Model for writing
prompts":

1. "Default", with its value;
2. the current models, each by its name and with a line on what it is for ("Opus 5.6",
   "For complex work and everyday tasks");
3. "More models": a click on it shows the older ones in the same menu. The menu opens
   with them when the chosen model is one of them.

What is stored is what `--model` takes: an alias (`opus`) for a current model, so the
task moves with it to the next version, and a full name for an older one. A task or a
setting that names a model outside the list keeps it: the field shows "claude-opus-4-1
(not in the list)", and saving the form does not change it. The command line still
takes any name.

**The agent decides which models there are**, so Agent, Model and Effort stand
together, in this order, in every form. For Claude and for Either it is Claude's list,
for Codex its own. When another agent is chosen in a form and does not have the chosen
model, the field goes to "Default", and back when the first agent is chosen again.
An effort that a model does not have is not hidden.

**Where the list comes from.** The service asks Claude Code itself: it starts
`claude -p` with streaming input and sends it one `initialize` request. That is no
prompt, so it costs no usage. Of the answer only `models` is used; the rest, such as the
account, is neither stored nor logged. Hooks, tools and MCP servers are off for that
start. The models marked `overflow` are those under "More models". Codex keeps its list
in `models_cache.json` in `$CODEX_HOME`, or else in `~/.codex`; the board takes the
models that Codex itself would list. Without that file only "Default" is offered for
Codex.

The page never waits for it: a thread reads the lists when the service starts and then
every hour (after a failure every 10 minutes), and the page gets what was read last.
Until the first answer, and when Claude Code is missing, too old or fails, the list is
the aliases Opus, Sonnet, Haiku and Fable, without "More models". A list that was read
stays when a later reading fails, unless Claude Code is gone.

**Aliases are stored in one spelling**, from the form, the API, the command line
and task files: without spaces around them and in lower case ("Opus" is `opus`).
Any other name is stored as it was typed. Tasks from before keep what they have.

### The task's Choices tab

What was decided in the task, apart from the report: by the task, and by me.

- The tab stands directly after Overview and only when it has something to show.
- **Your answers**: the questions the task stopped with and what I answered
  (section 6, "Deciding or asking"). They stay here after the end.
- **Choices the task made**: "## Choices made" of its `SUMMARY.md`. That section is
  left out of the summary in Overview, so nothing stands twice, and nothing is
  lost: each part of the file is in one of the two tabs.
- Nothing here waits for me, so there are no buttons and no number.

**Older reports.** Until 2026-12-23 every report also had "## Decisions for me":
questions of a task that was already done, with no way to answer them. A task does
not write that section any more. For a report that has it nothing changes: the tab
is named **Decisions** and has the number of open questions; first come the open
ones, each with **Mark as settled**, then the settled ones, dimmed, with **Open
again**, then "Choices made". Settling only changes the number here, in Overview and
on the card. It starts and changes no task, and the board never writes to
`SUMMARY.md`. Whether a report is an older one is told by the task's last attempt,
which has no `decision_mode` (section 5, runs). Should a newer task write the section
all the same, it stays in Overview as a part of the report, and nothing waits for me.

How the summary is split:

- The heading "Choices made" says that a report is of the new kind. Without it
  nothing is split: no tab, the whole summary in Overview, and the number on the
  card is every list item under "Decisions for me", in its foot.
- In a newer report only "Choices made" is a section of its own; the rules about
  questions below are for the older ones.
- It works on the parsed Markdown, not on lines, so a "#" in a code block is no
  heading. A section goes up to the next heading of the same or a higher level,
  or to the other section. Level, case, a number before the heading and a text
  after it do not matter; such a text is shown.
- Each item of a top-level list is a question, with everything inside it. Text
  after an item that is not indented belongs to that item, a heading between
  items to the next one, and text before the first list is shown above the
  questions. A section with text but no list is one question.
- "None", "None needed.", "No open questions" and similar short answers are no
  item. A longer sentence is one, even when it begins with "None": a question
  too many is better than a lost warning.
- When it cannot be split safely, such as with words before "Decisions for me"
  in the heading, the summary is treated as one of the old kind.

A question is recognized by its text, without its number and line breaks
(section 5, `settled_decisions`). So after Run again an unchanged question stays
settled, and a new or reworded one is open.

### The task's Usage tab

Everything about what a task may use, will probably use and used, and only
here. It answers three questions at a look:
how much has this task used, how near is it to its limits, was that more or
less than expected. The order is Limits, Used or Forecast, Attempts while the
task can still run; for a done or archived task Used comes first.

**Limits**, one row each, with a thin bar like those of the menu:

```
This week                 [####------------]   ~4% of 25%
Counted 5-hour windows    [###-------------]   1 of 6
Uses what you leave unused: yes                    Change in Settings
```

- The tilde says that the used value is an estimate (section 4, "Ceilings
  and budgets"); a tooltip explains it. It stands wherever the board or
  the report shows what a task or an attempt used, never before a limit,
  and not on the menu's bars, which show Anthropic's own figures.
- The windows are a count, not usage (section 4, "How long a task may
  work"). While the task runs, the windows that nightshift reports for this
  attempt are added. When they are used up the row says that Run again starts
  a new count.
- The tab only shows figures. The link leads to the group Limits of the tab
  Settings, where the three values can be changed, also while the task runs.
- The week row names its agent when it is not clear ("This week, Codex").
- Done: one line without bars, "Limits if it runs again: ...", with the link.
  Archived: no limits.

**Used**, once an attempt has started, for all attempts together:

```
Worked 2h 10m    ~34% of a 5-hour window    ~3% of a week
Expected ~10-25%: more than expected
```

- Above 100% it is "~3.1 full 5-hour windows". The week is left out when
  Limits shows the same figure: all attempts began after the last weekly
  reset, and Limits has its bars.
- A total in which an attempt is not known says "at least ~34%".
- "Expected" is the forecast stored at the first start. Until the task is
  done for the first time it only says "so far", and never "less": the task
  may still use more. A task without a stored forecast has no such line.
- With attempts of both Claude and Codex there is one line per agent; only
  the time is added up, and nothing is compared with the forecast, since a
  percent of the two is not the same amount.
- A plan without a 5-hour window has no 5-hour figures; usage and forecast
  are in percent of a week.

**Forecast**, in the place of Used before the first start: "Will probably use
~3-15% of a 5-hour window (from 24 finished tasks, 6 of this project)."
Section 5, "The forecast", says how it is made.

**Attempts**, newest first: started, worked, 5-hour window, week, result and
Log; a click on one opens its exit code, session and agent. A single attempt
is one line without the figures that Used shows already.

A value that is not known is "-", with the reason as a tooltip, and is never
replaced by another one: without recorded waits the working time is "-", not
the time between start and end. A tooltip here is a button too: a click or a
tap writes its text below the line. What I opened, and the focus,
survive a redraw of the panel. In a narrow panel an attempt is two lines.

### New task form

The form asks first what I want, not for a page of fields, and does not
make me wait for Claude. It can be resized by any edge or corner.

**1. What should Claude do?** The project folder and, in my own words,
what the task is, then the task's settings:

| Field | Default | Notes |
|---|---|---|
| Priority | Normal | High / Normal / Low |
| Put in | Queue | Queue or On hold: where the task goes once its prompt is written |
| Start from | the main branch, else the one that is checked out | a branch (the task's branch starts from its latest commit), or "after" another task of the same repository (section 6, "Tasks on the same project"). The choice stays when the form reads the project again; one that is gone by then is said, and the task is not added until I press again |
| Agent | from Settings (Claude) | Claude, Codex or Either (section 15, "The task's agent"); first in its row, because it decides which models there are |
| Model, effort | from Settings, else Claude Code's own | always in sight, after the agent; "Default" names its value; the model is chosen from the models of this computer ("Model and effort" above) |
| Max 5-hour windows | from Settings (6) | folded away, under "5-hour windows and session"; how many 5-hour windows the task may use in all before it goes to Needs attention (section 4, "How long a task may work") |
| Continue the previous session | from Settings (yes) | folded away; section 6, "Continuing the session" |
| Decisions | from Settings (Decide itself) | "Decide itself" or "Stop and ask me", with one sentence about each (section 6, "Deciding or asking") |
| Weekly budget | from Settings (25) | how much of the week the task may spend, over all its attempts: a safety net (section 4, "Ceilings and budgets") |
| Use what I leave unused | on | the task may go past its own weekly budget while there is room below the weekly line; never past a common ceiling or what is kept for me |

Then either **Add to the queue** ("Put on hold" when that is chosen; "Add" below)
or **Write it myself**. Add creates the task at once,
in the "drafting" state, and closes the form; Claude writes the prompt in
the background (below). Write it myself goes to step 2.
While an Add is under way its button is disabled, so a double click adds one
task.

The project folder is the board's own picker, not the browser's
suggestion list (which cannot be styled and scrolls too fast). Typing
filters the list; it offers, in this order:

- recent project folders (from the tasks);
- project folders under the project roots: folders up to two levels down
  that hold `.git` or a build file (`pyproject.toml`, `package.json`,
  `Makefile`, ...) or `CLAUDE.md`/`AGENTS.md`. The parent folders of
  recent projects count as project roots too, so a folder used once brings
  its neighbours with it;
- when what I type starts with `/` or `~`, the subfolders of that path, so
  any folder can be reached by typing it (Tab goes into the highlighted
  folder).

A folder reachable under several paths through symlinks (say `~/projects`
is a link to `/srv/projects`) is offered once, under the first path it was
found as: a recent project with the path its tasks store, otherwise the path
under the first project root that reaches it. Project roots that are the
same real folder count as one.

Arrow keys move, Enter picks, Esc closes. Under the field the form says
whether the folder is a git repository (the task gets its own branch) or
not (it then runs in the folder itself, without a branch, see section 6),
names where the task starts from according to "Start from", says when another branch is
checked out (its commits are not part of the task unless I choose it), and warns when the repository has uncommitted changes (they are not part
of the task's starting point, and merging the task's branch later can
conflict with them). It also lists the tasks of the same repository that
are not merged yet, with their state ("2 tasks of this project are not
merged yet: ..."): the new task starts without their work, so if it
changes the same files, "Start from" should be "after" one of them.

The warning about uncommitted changes offers **Commit now**, so I can deal with them while I am
there to see what gets committed. It opens the list of changed files
(from `git status --porcelain`; the first 50, then "and N more") and a
commit message field that starts empty; the commit button stays disabled
while the message is empty, so nothing is committed with a text I did not
write. The commit takes all changes (`git add -A`, which respects
`.gitignore`) on the branch the repository has checked out, with my own
git identity and with the repository's hooks running. Afterwards the form
reads the project again: the warning goes away and the task's branch
starts from the new commit. Errors are shown in the form in plain words:
a hook that failed (with its output), no git identity (with the command
to set one), nothing left to commit, or a detached HEAD (no branch to
commit on; the board does not guess). Only the project folder's own
repository is committed, never pushed, and only when I press the button;
a task itself never commits my checkout.

**2. Write the prompt** (only with Write it myself): the prompt and the
title (by default the first line of the prompt; headings that come from
the prompt template are skipped). "Back" returns to step 1 without losing
anything. A prompt that I did not edit is built again from a changed
description; an edited one stays, and a line under it says that the
description changed. The buttons stay at the bottom of the form at all times; on the
phone the form fills the screen.

With "Write it myself" the prompt field opens with the prompt template
from Settings: a few headings with one line in angle brackets under each
that says what goes there (the description from step 1, if any, replaces
the first one). The form refuses to add the task while a line from the
template is still there unchanged, so every hint is either replaced or
deleted, and while nothing but the template's headings is left. An empty
template gives an empty field.

The default template asks for what the guides on unattended coding agents
agree on (Anthropic's prompting and Claude Code best practices, the
long-running harness article, OpenAI's Codex best practices and ExecPlans,
Devin's and GitHub Copilot's task guides):

| Section | Why |
|---|---|
| Goal | what should be true, and why: Claude makes better calls when it knows the reason |
| Context | where to start, and code to follow as a pattern, so the first session is not spent searching |
| Constraints | what must not change and what is out of scope |
| Done when | observable results, each with the command that checks it: without a check Claude stops when the work only looks done |
| Milestones | for long tasks, steps that can each be checked on their own, so work across sessions stays incremental |
| When unsure | which choices Claude may make alone, which to leave for me, and what to do when something blocks the task |

Rules that hold for every task (who decides, STATE.md, small checked
steps, not weakening tests, SUMMARY.md) are in the preamble (section 6),
not in the template.

**Claude writes the prompt in the background.** After Add, the service
drafts the prompt from the description in about 10 to 20 seconds, while
the card is on the board and says "Claude is writing the prompt" (in the column
chosen under "Put in"). A drafting task is never started by the runner: it has
its own status, `drafting`, and the queue only takes `queued` tasks; it
cannot be moved or have its prompt edited until the draft is done. It is
fast because the draft is one model call, not an agent session that reads
the project file by file:

1. **Project pack**, built in Python without a model: the file list
   (`git ls-files`, or a walk of the folder when it is not a repository;
   capped), the start of `README`, `CLAUDE.md` and `AGENTS.md`, the build
   and test commands (`pyproject.toml`, the `scripts` of `package.json`,
   `Makefile` targets, the `run` steps of the CI workflows in
   `.github/workflows/`), and the files the description names or that
   match its key words (a cheap search over paths and contents, the best
   matches first, capped by total size). The part that does not depend on
   the description is cached per project and reused while git `HEAD`
   stays the same; a new commit rebuilds it.
2. **One `claude -p` call** with the pack inline in the request (sent on
   standard input, since it can be larger than one command-line argument
   may be) and no tools: `--tools ""`, `--strict-mcp-config`,
   `--no-session-persistence`, `--output-format json`, `--json-schema`
   for the structured answer, and always `--model` and `--effort` from the
   two draft settings (section 3, "Settings"; default Sonnet at low
   effort), so the user's own Claude Code defaults do not decide them. An
   empty setting leaves the flag out (Claude Code's default).

The answer is the prompt, written to the template from what the pack
shows (real paths, the project's own build and test commands; where the
pack does not show something, the prompt says where to look instead of
guessing), a title, and up to five questions where my description leaves
a choice open that matters. Each question comes with its `assumption`
(what the prompt assumes, and is written into the prompt) and a
`blocking` flag. The request says that the default is to assume and go
on: `blocking` is true only when the task cannot sensibly be done without
the answer (contradictory goals, a choice between incompatible designs
where a guess wastes the whole run).

When the draft is done it fills the task's prompt and title. With a
blocking question the task goes On hold; otherwise it goes where "Put in"
said (the queue by default). If the draft fails (Claude not installed,
not signed in, usage limit, a bad answer), the task goes On hold with the
error on its card and two ways on: "Retry the draft", or "Write it
myself", which fills the prompt with the template and the description to
edit by hand. When Claude's usage limit stopped the draft, nobody has to
come back for it: the service drafts it again by itself a minute after
the reset time in Claude's message (half an hour later when the message
names none), and the card says when. Whether a message is a usage limit,
and its reset time, come from nightshift's limit helpers
(`claude_nightshift.limits`), so backlog keeps no limit wording of its
own. A task left drafting when the service stopped is drafted again when
it starts.

The draft also records its author (section 5, "Who wrote the prompt"). The setting may
be only an alias or empty, so the model comes from `modelUsage` in Claude's JSON answer,
whose keys are full names. If it has several, it is the one of the family that was asked
for, else the one with the most `outputTokens`; if it is missing or not as expected, the
setting, and with an empty setting only "Claude". That never fails a draft. The effort is
the setting `draft_effort`; an empty one is left out.

The card says how many questions there are; the panel's Overview and the Inbox
list them, each with its assumption and an answer field. Answering is optional and needs no new call to Claude: the
answered questions are added to the end of the prompt in a short
"## Answers from the user" section (each question with its answer), which
says that these answers replace what the prompt assumed; answering again
rewrites that section. Unanswered questions keep the assumption written
in the prompt. Saving accepts the assumption of every question left empty
(`accepted` in the question), also when all are empty: the card and the Inbox
no longer count it, and it can still be answered in the panel. A blocking
question is never accepted this way. A task held for blocking questions cannot be queued until
every blocking question is answered. The prompt stays editable in the
panel, like any task's.

The draft uses a little of the normal Claude usage; it is something I
start, so the queue's limits do not apply. It calls `claude`
directly, not nightshift: it is one short call with no usage logic beyond
waiting out a limit that stopped it. Tasks
added from the command line are not drafted and do not use the template;
the `/backlog` skill follows it (`claude-backlog template` prints it).

### List

All tasks in one table: number, title with the branch, project, state, priority,
agent with model and effort, steps, cost, last change, and the next step of the
task as a button (Answer, Decide, Run now, Pause, Resume, Merge, Run again or
Open). A click on a column's name sorts by it, a second one the other way round;
the choice is kept. A click on a row opens the task.

In a narrower window the columns that matter less give way: agent, last change,
steps, priority and at last the button; a title takes two lines.

Archived tasks are here too, under the filter Archived, with Run again and
Delete. They are read when the filter is chosen, and again with every new state
while it is.

The cards that the page gets, here and on the board, have no prompt and no
description: these come with the detail of a task (`GET /api/tasks/{id}`).

**Several at once**: the box of a row, or the one in the head for all rows that
the filters show (Shift selects a range). Then a bar offers Run, Queue, Hold,
Priority, Archive and Delete, each with the number of selected tasks that it is
for; what is for none of them is absent. Run puts them at the top of the queue,
with High priority, in the order of the table and starts the queue. Delete asks first. When Archive
or Delete would lose work in some of the worktrees (section 6, "After a task"),
one question names it for all of them; without my OK those stay. When it did
not work for some, the message says for which and why; those stay selected.

Above the table, "Remove merged worktrees" (section 6) is there while a merged task has
a worktree.

### Inbox

What waits for me, one item for each task, at the left; its details with the
actions at the right. In this order:

1. **Question**: a task that stopped to ask, with its questions as in Overview; or
   a draft with a question that must be answered before the task can run, with the
   assumptions and "Save answers and queue it".
2. **Failed**, **Windows used up**, **Draft failed**: the reason, the end of the
   report, and Run again (with or without a note to the task), Retry the draft,
   Write it myself, or Archive.
3. **Decision**: the open questions of a finished task with an older report ("The
   task's Choices tab"), each with "Mark as settled", and Merge when it is possible.

These are counted in the menu and the header. Below them, without a count, are
"To merge": the done tasks whose work is not merged (section 6, "From done to merged");
"Can also be answered": the drafts whose questions have an assumption that is
good enough, until I answer or accept them; and "Recently settled": the decisions settled in the last 14 days,
with "Open again".

After an action the next item is chosen. The arrow keys go through the list. A
report from before the two sections existed has nothing to settle, so it is not
here; its card still shows the number.

### Live runs

The running tasks next to each other, two in a row on a wide screen. Each has
its project, number and title, Pause and "Open task"; branch, time, cost and the
part of its weekly budget; the steps with the name of the current one; and the
last actions, as in the tab Log, live. When it waits for a limit it says for
which and counts down.

While fewer tasks run than may, one empty place says how many are free. It starts
the queue when there is a task that can start; otherwise it says why nothing
starts, or offers New task.

### Statistics

How the limits were used and what the tasks cost, for the last 7, 30 (default)
or 90 days or all of it, and for all projects or the chosen one. What concerns the
5-hour windows and how they fill the week comes first, because the limits decide how
much can be done; cost, time and finished tasks are under it.

- **5-hour windows this week**, of everything I use and not only of the tasks:
  how many so far and how full, how many full ones that is, how many fit in a
  week, when each one was open, and the weeks before (section 5, "The windows of
  the week"). It is the same for every period and project. The windows stand on a
  clock from 00:00 to 24:00, in the time zone of the browser like every time on
  the page, with a row for each of the last 7 days (and all of this week, which can
  touch 8), today last. So it shows what bars in a row did not: at which hours the
  windows begin, and when none was open. The percent is written in each and is also
  the depth of the one color of the charts, in four steps: under 50%, under 75%,
  under 100%, and 100%, where I had to wait. It is not the green to red of
  the limits, because a full window is not a fault. A window over midnight goes on in
  the next row; an early reset ends one where the next begins; lines mark now
  and the start of the week, and stripes the time before the record. Under it, how
  long no window was open.
- **5-hour windows**: for each recorded window how much of it was used at its
  reset, and how its 300 minutes were spent (worked, waited, idle, not known);
  and why nothing more was started, when something was left (section 5, "The
  history of the usage").
- **Extra tasks near the end of a window**: one line for Claude, and one for
  Codex if it has windows, for the last 28 days or since the log began (section
  5, "Extra tasks near the end of a window"): "Last 14 days: 41 windows with
  tasks. Extra tasks would have started in 3 and saved ~2% of the week (~4% more
  only moved forward)." A click opens the list of these windows.
- **In all**: cost, time worked, tasks finished and cost of a finished task
  (the median), each with the figure of the same time before, when there is one.
- **By day** (by week above 90 days): a bar for each, of the cost, the time or
  the finished tasks. The value is in the tooltip and in a table that can be
  opened.
- **Where it went**: by project, by model (with a sum for each agent when there
  are two) and by result of the attempt, each with cost, time and attempts.
- **The most expensive tasks**, ten of them; a click opens one.

**What the cost is** stands here, once: the tokens of the attempts at the prices
of the API. With a subscription nobody pays this sum; it is a measure that can
be compared. It is exact for a Claude session that ended by itself, and an
estimate from the tokens otherwise. Attempts without a known cost are left out
of the sums, and their number is given. Where no attempt has a known cost or
time, the figure is "-" or "not recorded", never 0.

An attempt counts on the day it ended, a running one today, and so does
one that ended in the future because the clock was wrong. A task counts as
finished on the day it was done. Deleting a task deletes its attempts, so they
leave the statistics too; archiving keeps them.

### Settings

One page of cards, and beside them **In effect now**: what the settings mean at
this moment, in words ("The tasks begin to stop at 77% of the 5 hours", "They
stop at 56% of the week now, because 43% is kept for you", "A new task: Opus,
up to 6 windows and 25% of a week"), with **Copy as JSON** for the settings
themselves. When something was changed, a bar with Save settings and Discard appears
at the bottom; leaving the page with changes asks first. A field that is not valid
is scrolled to.

**The defaults are in the code, and the database has only values of my own.** A setting
without one shows an empty field that names the default ("Default (25)"), a list its
first choice ("Default (On)"). Only what I change is sent. An empty field is sent as
`null` (`PUT /api/settings`), which removes the saved value, so the setting follows the
code again, also when a new version changes the default. A number equal to the default is
a value of its own and stays. The template of a prompt shows its text, because an empty
one means no template; the text of the default is not stored. Until 2026-12-23 Save stored
the whole form, defaults too: schema 26 removes the saved values that equal the default.
Older defaults among them cannot be told from chosen values, and stay.

- **All tasks together**: 5 hours, keep for me, % (setting `window_limit`, which
  is 100 less the number in the field): empty is automatic, with 20 kept and the clock, a
  number is set by hand until I empty it; week, keep for me, % (`keep`): empty is automatic, a number is set by hand until
  the weekly reset. A line under them says for each which one holds, and its "Back to
  automatic" empties the field. And how many points
  early the tasks stop in each window (`window_margin` 3, `week_margin` 1):
  section 4, "Ceilings and budgets".
- **Each task**, for a task without a value of its own: the weekly budget, %
  (`budget`, default 25), and "Max 5-hour windows" (`max_windows`, default 6;
  section 4, "How long a task may work").
- **Running the queue**: parallel tasks (`parallel`, default 1), a slider from 1 to
  8 with a field for more; and "Continue the previous session" (setting `resume_session`,
  default on): an attempt of an unfinished task continues the Claude session the
  previous attempt left (section 6, "Continuing the session"). Off: every
  attempt starts a fresh session. A task can override it (its own "Continue the
  previous session": Default, On or Off).
- **When I am away**: start the queue, on/off (default on), after how many
  minutes of screensaver (default 15), what this computer reports; and, when I
  come back to a run that started by itself: stop it now (default) or let the
  task finish.
- **New tasks**: the agent of a task that names none (`default_agent`, default
  Claude), model (the same list as in the new task form), effort (for both
  "Default" is what Claude Code's own settings say, and names it), and who decides
  in a task that does not say it (`decision_mode`: `auto`, "Decide itself", the
  default, or `ask`, "Stop and ask me").
- **Codex**: my share of its week (`codex_reserve`, default 50; section 15,
  "Budgets per agent").
- **Prompts**: the model (the same list, always Claude's; setting
  `draft_model`, default `sonnet`, the alias, not a pinned model) and the effort
  (setting `draft_effort`, default `low`; empty means Claude Code's default) for
  writing prompts. They are separate from the task model, which is for runs
  only. The folders that hold my projects, for the folder picker (default: the
  home folder; the parent folders of recent projects are added by themselves).
  The template of a prompt ("New task form"), with a button that restores the
  default one.
- **Phone**: my Tailscale login, the phone address and its QR code.
- **Messages on the phone**: "Set up", then the name, its QR code and "New name"; the
  address of the ntfy topic (`push_url`), a box for each event
  (`push_events`), how many points before the stop "near" is (`window_near_points`,
  `week_near_points`) and "Send a test" (section 8). The boxes as they are by default are no
  value of their own; none of them is one.

The port (`port`, default 8765, from 1024 to 65534; the Tailscale port is the next one) has no field
here; `claude-backlog serve --port N` uses another one for that start only, and the
commands find it there (section 2, "One service for each data folder").

### Cmd/Ctrl+K and the keys

Cmd/Ctrl+K opens a field over the page that finds actions and tasks as I type:
New task; Run now, or Stop after this task; Start when I am away on or off; the first item
of the Inbox; the theme; a project; the six views; and tasks by number, title,
project or branch, archived ones too. The projects are above the views, which the
menu already shows. The arrow keys choose, Enter does it.

Outside of a field, N opens New task, 1 to 6 the views, "/" the search (in a view
without one, Cmd/Ctrl+K), and "?" the list of these keys. Every action of the board can be reached with Tab and
Enter; the focus is always visible. Every dialog, tab and form error has the name or
role by which a screen reader says it, and the usage line of the phone says its figures.

### On the phone

The same page below a width of 860 px:

- The menu is hidden behind a button, and slides in over the page. The two usage
  bars stay visible as a thin line under the header, with the stripes,
  the clock and the half on both but no handles; a tap on it opens the menu,
  where they can be changed. The status line, "Start when I am away" and the
  button Find, for Cmd/Ctrl+K, are in the menu too.
- The board shows one column at a time. The columns slide sideways under a
  finger and snap; above them stand their names with the counts, which can be
  tapped. The last one is remembered. A filter counts the tasks of all columns, so
  when a filter or a project is chosen and nothing in the shown column fits, the
  first column with a task that fits slides into sight.
- Every card in the queue has large "Top", "Up", "Down" and "Hold" buttons,
  because dragging on a phone is fiddly.
- New task is a button at the bottom, except in the Inbox and Settings, where the
  answers and Save are there. Its form fills the screen. So does the panel; its
  tabs fit in one line, with Decisions too: their text is smaller then.
- List shows each task as a small card, the Inbox its list first and the chosen
  item after it, Live runs and Statistics one part under the other.
- The page never scrolls sideways.

Everything works as on the computer. A change made on the phone shows up at once
on the computer and the other way round (Server-Sent Events). The board can be
added to the home screen.

Typical use when I am out: open the board, move the task I want next to
the top of the queue (or press "Run next" on it), and, if nothing is
running, press Run now. For one task, its own Run now does both.

### Access

Tasks run with `--dangerously-skip-permissions`, so whoever can reach the
board can run any command as me. The board is therefore never open to the
internet or the local network.

- **On the computer**: the service listens on `127.0.0.1:8765`, no login.
  Every request that changes something must come from the board's own
  origin (Origin header check), so other web pages open in the browser
  cannot use it.
- **From the phone**: through [Tailscale](https://tailscale.com), a private
  network between my own devices. The computer and the phone need Tailscale,
  logged in to the same account. Then
  `tailscale serve --bg --https=443 http://127.0.0.1:8766` makes the board
  reachable from my devices only, at
  `https://<machine>.<tailnet>.ts.net`, with a real HTTPS certificate.
  It works from anywhere (mobile data, other Wi-Fi) without opening any
  port on the router.
  - Tailscale Funnel (public internet) is never used.
  - The service listens on a second port, `127.0.0.1:8766`, only for
    Tailscale. There every request must carry the `Tailscale-User-Login`
    header that `tailscale serve` adds, and it must match my login (set in
    Settings). So even a device on the tailnet that is not mine gets
    nothing.
  - A web page open in the browser of this computer can reach that port too: its
    name is made to point to 127.0.0.1 (DNS rebinding), and then it may send any
    header. So the `Host` must also be a name in `.ts.net`, which `tailscale
    serve` passes on as it came; everything else is refused, reading too.
  - `claude-backlog install --phone` runs the `tailscale serve` command
    once; it persists across reboots. The board's Settings show the phone
    address as a QR code to open it on the phone the first time and add it
    to the home screen.
  - When Tailscale is not running, phone access is simply off; the board
    on the computer is not affected.

## 4. Running the queue

The queue starts in two ways:

1. **Run now** on the board, or `claude-backlog go`; also Run now on one
   task (below), and Resume.
2. **When I am away** (if "Start when I am away" is on): the screensaver has
   been on for N minutes (default 15) and the queue has a task that can
   run (one that does not wait for another task).

It runs the tasks one after another, or several at a time (below). While the usage of
the 5-hour window is ahead of its clock, the next task waits ("The clock of the 5
hours", below); that is a wait, not an end of the run. It stops when:

- nightshift reports that the week is used up (exit 3);
- the queue is empty, or the tasks left in it all wait for other tasks
  (a task that rests until its budget allows it again is waited for);
- the "until HH:MM" time has passed (the running task is not cut short;
  its "Max 5-hour windows" bounds it);
- I press Stop after this task, or Stop now;
- the database cannot be opened for the next task, most often because a newer
  version of claude-backlog has migrated it (section 5, "Migrations"): the tasks
  that run finish, that task stays in the queue, and the reason says what to do;
- I come back, if the run started because I was away (below).

Run now answers with what happened, and the page and `claude-backlog go` show that:
`/api/run` gives `started` (the queue was started, or a run that started because I was
away is mine now), `running` (the queue runs and takes new tasks) and `message`, in
words, with the reason when nothing starts. That is so when nightshift does not
belong with the board, and while the queue is stopping: nothing is remembered and
started later, I press it again. A run of my own that stops after this task is left
to stop.

### Run now on a task

**Run now** in the panel of a queued task (or its button in List, or its card,
from the queue or On hold, dropped on Running) starts that task. It goes to
the top of the queue with High priority, as with Run next, and:

- when the queue is idle, the queue starts with it, and goes on with the
  other tasks after it, as after Run now in the header. The clock of the 5 hours holds
  those, but not this task, whether the queue was idle or not;
- when the queue runs, nothing is stopped, and the task starts at once,
  next to the tasks that run, also when every slot of "Parallel tasks" is
  taken. At most 2 tasks run above that setting this way. A run that
  started because I was away becomes mine, as with Run now in the header.

A task started this way is an ordinary running task: it goes on after a
5-hour reset, and Pause, Stop now, Stop after this task, "until" and
coming back apply to it as to every other. When a task ends, the queue
starts no new one until fewer than "Parallel tasks" run.

The task does not start, and stays at the top of the queue, when:

- the queue is stopping, or the "until" time has passed;
- the pool of its agent has no room in this run;
- a running task of the same agent waits at a limit that all tasks share
  (`5-hour`, `window-limit`, `weekly` or `reserve` in its events file,
  section 2): a second task would only wait as well;
- 2 tasks above "Parallel tasks" run already;
- it works in a folder outside git that a running task works in. This one
  starts as soon as the folder is free, also when another task still holds
  the normal slot.

In these cases, except the last, it is a queued task like the others from then on, so
the clock can hold it.

Before a start next to a task of the same repository, the server compares
the files of the two (section 6, "Tasks on the same project", rule 4). When
they share files, or when it cannot tell, nothing starts and nothing moves:
the answer to the request holds the running tasks and the files, and the
board asks with a dialog:

- **Start now** sends the request again with `confirmed`, the ids of the
  tasks that the dialog named. The server decides again; an overlap with a
  task that is not among them is a new question. So a page that knows
  nothing of the question cannot skip it.
- **Start after it** sets "start after" to that task; a task on hold then also
  goes to the queue. A task that has a branch has a fixed "start after", so
  the dialog leaves this out.
- **Cancel** changes nothing.

A task on hold stays on hold while the question is open: the server moves it to
the queue only when it goes on, in the same request. A refusal, also for a
task without a prompt or with an open blocking question, leaves it on hold.

The message after the click says which of these happened. After a start
next to a task of the same agent it also says that the tasks share the
5-hour window, so it fills faster.

Only the runner's loop starts tasks. Run now records the wish under the
runner's lock and wakes the loop, so two quick clicks start a task once.

A task that waits for another task, or rests until its budget allows it
again, cannot start now. Its button is disabled, with the reason as the
tooltip, and the server refuses the action, so that the queue does not
start with a different task instead.

### Pausing one task

**Pause** on a running card (or in its panel, or `claude-backlog pause
ID`) stops that task only, also while nightshift waits out a limit:
SIGINT to its nightshift, killed after 30 seconds like Stop now. The
task goes On hold, marked "Paused by you"; the attempt is not counted, and
its branch and `STATE.md` keep its progress, as with Stop now. The run goes on with the other tasks, and
ends as usual when nothing is left. The next attempt continues the paused
session (section 6, "Continuing the session").

**Resume** on the paused card (also on the desktop, or in its panel, or
`claude-backlog resume ID`) puts the task at the top of its priority
group in the queue and, when the queue is idle, starts it as Run now
does. When the queue runs and every slot is taken, the task starts at
the next free slot. "Add to the queue" puts a paused task back without starting
anything.

### Away and back

"Away" means the screensaver has been on for N minutes. The screensaver
is a better signal than the lock: many people have it come on without
locking (the author's machine, Cinnamon on X11, does exactly that), and
video players keep it off, so watching something does not count as away.

- **Away**: every 30 seconds the watcher asks the desktop how long the
  screensaver has been on, over the session D-Bus. One small detector per
  desktop, tried in this order:

  | Desktop | Source |
  |---|---|
  | Cinnamon | `org.cinnamon.ScreenSaver.GetActiveTime` |
  | GNOME | `org.gnome.ScreenSaver.GetActiveTime` |
  | KDE Plasma, Xfce, others | `org.freedesktop.ScreenSaver.GetActive` (its `GetActiveTime` is in milliseconds on KDE and in seconds elsewhere, so away is counted from when it was first seen) |
  | anything with logind | `LockedHint` / `IdleHint` of the session (no duration: away is counted from when the hint was first seen) |

  When the time reaches N minutes, the queue starts. With a screensaver
  that comes on after 5 minutes and the default N of 15, that is about 20
  minutes after the last key press. The board shows which detector is in
  use and its current reading, so a user can see at once whether away
  detection works on their desktop. New detectors are a small,
  self-contained contribution.
- **Back**: the screensaver goes off. For a run that started because I was
  away, the runner then stops the running task right away (Stop now: it
  goes back to the queue, and its progress is kept in `STATE.md` and in a
  work-in-progress commit on its branch), so Claude does not use the same
  5-hour window as I do. A setting can make it finish the current task
  instead; a task whose nightshift only waits then (for a reset, or for
  a usage reading, as its events file shows) has no session to
  finish and would start one later while I am here, so it is stopped
  right away all the same. This holds also after Stop after this task, which
  must not make the run stay longer. A run I started with Run now is not
  stopped when I come back.
- When backlog stops a task (I came back, Stop now, Pause, the service
  stopping), it adds one line at the end of the attempt's log saying why:
  nightshift only logs "Interrupted by user." for any SIGINT.
- If I leave again, the next "away" starts the queue again, and the
  stopped task continues from where it was.
- When the week is used up, each "away" still starts the
  queue, nightshift sees it and exits 3 at once, without
  starting Claude. Nothing is spent; the board and the notification say
  "the week is used up".
- The queue starts once for each time I am away, with one exception: when it
  stopped because the week was used up and that week resets while I am still
  away, it starts again 2 minutes after the reset. The watcher takes the time
  of the reset from nightshift's last reading (`--usage-request never`), so
  it makes no request. With two agents the first reset counts. A run that I
  stopped, or whose "until" time has passed, does not start again this way.

Things that would stop it from working, and what to do:

- **Idle suspend**: if the machine suspends after less idle time than the
  away delay, the queue never starts. Once the queue runs, the inhibitor
  (below) keeps the machine awake. Where the desktop exposes its power
  settings (GNOME and Cinnamon through gsettings), the board reads them and
  warns when the suspend timeout is shorter than the away delay; otherwise
  the README explains what to check.
- **Closing the lid** suspends the laptop even with the inhibitor, because
  logind lets the lid switch override it. Leave the lid open.

While the queue runs, `systemd-inhibit --what=sleep:idle` keeps the machine
awake. The lock covers the whole run, including nightshift's waits for the
5-hour reset, and is released when the queue stops, so the machine can
sleep afterwards.

### Ceilings and budgets

The limits are one pool for the whole account: claude.ai, Claude Code, my
own sessions and the queue all draw on the same 5-hour window and the
same week. **Every percentage here is the whole account's, as Anthropic
reports it: my own use and all the tasks together.** Facts this design
rests on (checked 2026-12-01):

- One full 5-hour window costs about 7-8% of the weekly pool, whatever
  the model and effort: heavier work only reaches the 5-hour limit
  sooner and then waits. About 13 full windows fit in a week.
- So the account can spend at most about 1.5% of the week per hour, some
  36% a day, however many tasks run at once.
- What is not spent by the reset is lost.

A task normally works until it is finished or a common ceiling stops it,
so that as much as possible of the usage is put to work. The weekly budget
of a task is a safety net against one that goes round in circles:

| | 5 hours | Week | Whom it stops |
|---|---|---|---|
| **For all tasks**: up to where | 80%, or `window_limit` set by hand: the rest is "keep for me" of the 5 hours | all that is not kept for me now ("keep for me") | every task |
| **Budget of a task**: how much | none | `budget`, default 25% | only that task |
| Counts from 0 again | at the window's reset | at the weekly reset | |

Whichever is reached first stops the task. With 20% kept for me now and a
budget of 25%, a task that starts at 40% stops at 65% (its budget) and one
that starts at 70% stops near 80% (the rest is kept for me).

**All of them stop a running task too.** nightshift looks at the usage
while a session runs, ends the session, and later goes on with the same
one; the files stay, at most the last step is done again. The attempt is
not counted for it. (A window stopped at the 5-hour ceiling is one of the
task's windows: "How long a task may work", below.)

**What these limits guarantee** is that tasks do not work while the usage
is above them. They cannot guarantee that the usage stays below: I spend
from the same pool, and backlog cannot stop my work.

**The 5 hours have two modes**, like "keep for me". *Automatic*, the default: the
ceiling is 80%, and the clock says when the next task may start (below, "The clock of
the 5 hours"). *Set by hand*: as soon as I move the handle, the clock is off, and the
tasks start one after another up to exactly my value; 100 is no ceiling. A value
set by hand holds until I go back to automatic, also after a reset of the window. This
differs from the week on purpose: a reset at night must not end it.

**Keep for me** is the part of the week that the tasks leave alone, and the only
common setting for the week. The number on the board is exactly what is kept. The 5
hours show the same words for the part above their ceiling.

*Automatic*, the default: the week has 7 periods of 24 hours that begin at the
weekly reset. With n the number of the period that has begun (1 to 7):

```
kept = max(10, 100 - n x 100/7)
kept = 0 in the last 10 hours before the reset
line = 100 - kept
```

| Day | 1 | 2 | 3 | 4 | 5 | 6 | 7 | last 10 hours |
|---|---|---|---|---|---|---|---|---|
| Kept | 85.7% | 71.4% | 57.1% | 42.9% | 28.6% | 14.3% | 10% | 0% |

So each day the tasks may use a seventh of the week more, and never the whole week
in its first days. What was not used on a day is carried over by itself, since the
line is a sum of the days. The **line** is where the tasks stop, running ones too,
and it is about everything used in the week, by me and by them: how much of it was
mine does not matter for what is kept. The 10 hours give the tasks two 5-hour
windows, since the last 10% do not fit in one (a full one is about 7-8%). When the
reset is not known, the first day's part is kept. The seventh, the 10% and the 10
hours are constants of nightshift, not settings, and all times count from the
reset, not from a day of the week.

*Set by hand*: as soon as I change the value, up or down, exactly that much is
kept, without going down, without the 10% and without the last 10 hours. It holds
until I change it, go back to automatic, or the week resets; then automatic holds
again. nightshift gets the value with the time it was set and compares that with
the week of the reading, so it also ends on time while no board is open and when
Anthropic moves the reset; the board then drops its saved value.

nightshift computes all of it: backlog passes `-t 100` with `--keep` and
`--keep-since`. Codex keeps the rule of before, a share that shrinks (section 15,
"Budgets per agent").

**A little early.** Usage is read every 90 seconds, so tasks stop `window_margin` points (default 3) before the
5-hour ceiling and `week_margin` (default 1) before the weekly line, also
when nothing is kept any more: at 99% then.
A 5-hour ceiling of 100 means none: Claude Code's own limit is then the
only one, and no margin applies.

**Starting needs 2 points of room** below where the tasks stop, in the
window and in the week. Without that, a task stopped at a limit could start
again with hardly any room, work for a few minutes and stop, reading its whole
conversation again each time.
This replaced a hidden reserve of one window's cost (8 points) that
stopped new sessions at about 82% with the weekly ceiling of 90% of then.

**When there is no figure.** For a 5-hour ceiling to hold:

- without a 5-hour percentage no session starts; nightshift asks again
  like for an unreadable weekly figure (exit `5` after an hour);
- above the ceiling nothing starts, however many waits there were and
  also when the reset time is not known (it looks again in 10 minutes);
- during a session, when the last reading is older than 10 minutes, the
  session stops until there is a figure again, however far the ceilings
  were then: nobody knows what it spends meanwhile;
- readings come from Claude's own stream and from requests for the usage,
  and one can lag the other, so within one window the highest one counts.

**A reset before its time.** I can reset my usage early. The percentages then
fall, but the reset times stay, so a lower figure in the same week or window is
either such a reset or a wrong figure. The two errors do not weigh the same: a task
that waits for nothing I can see and start again, a week spent while I sleep is gone.
So:

- a higher figure counts at once, from any source;
- one that is lower by more than 5 points counts only when two requests for the
  usage in a row give it, at least 5 minutes apart; the higher of the two counts.
  Claude's stream neither begins nor confirms this. A figure near the old one in
  between starts it over. A smaller drop is ignored;
- until then the old figure holds everywhere, on the board too. A start that it
  refuses waits for the second answer (`usage-endpoint`) instead of ending the run;
- then what the tasks spent of the week (or window) counts from 0, and a task that
  waits at the weekly line or the 5-hour ceiling goes on: during such a wait
  nightshift asks for the usage every 5 minutes;
- "keep for me" does not change: what the plan keeps depends on the day alone, and
  a value set by hand holds until the weekly reset time.

A pool without a 5-hour window (some Codex plans) has no 5-hour rules.

**What happens at each limit**

| Reached | The task | Goes on |
|---|---|---|
| 5-hour ceiling | waits in its slot (`window-limit`): every task would | at the window's reset |
| Weekly line, some of it kept for me | waits in its slot (`reserve`) until the plan leaves 2 points free; with a value set by hand, until the weekly reset | at that time, or when I change the value |
| The week is used up (less than 2 points would be free with nothing kept: above 97% with the default margin) | exit `3`, back to the queue; the queue stops | after the reset: by itself when I am away then, else with Run now or when I leave |
| The task's weekly budget | exit `7`, rests; the next task starts | at the weekly reset; with "Use what I leave unused" it does not stop here |
| The weekly limit of the task's model (Claude has one for some models) | exit `7`, rests; the next task starts | when that limit resets, or when I give the task another model |

**The budget** counts how much the week's usage rose while the task
worked, over all its attempts since the weekly reset. nightshift's ledger
splits a rise between the tasks in a session by the tokens each used. What
I spend while a task is in a session counts towards that task too, and
Anthropic reports only the whole account's usage, in whole percents:
nothing converts tokens to percent. So what a task used is an estimate,
and the board and the report show it with a tilde ("~4% of 25%").

**There is no 5-hour budget of a task** (section 14, item 16): in the
5-hour window only the common ceiling holds, the same for every task.

**Use what I leave unused** (per task, `use_leftover`, on for new tasks):
a task whose own *weekly* budget is spent goes on as long as there is room below
the weekly line. It never goes past the 5-hour ceiling or that line, where it waits
like every other task. (For Codex it goes on with the released part of my share,
as before: section 15.) So while it is on, the weekly budget does not stop a task
that goes round in circles; its number of 5-hour windows does (below, "How long a
task may work").

Example: a task with a budget of 25% has spent it on the third day, when the week
is at 30% and the line at 43%. It goes on to the line, waits there, and goes on the
next day up to 57%. Without the tick it rests at its 25% until the weekly reset.

**Changing them while a task runs.** Backlog writes the limits to
`tasks/<id>/limits.json`, which nightshift reads again before every
session, every 15 seconds during one and every 30 seconds while it waits
for a ceiling (`--limits-file`): a lower ceiling stops a running session,
a higher one ends the wait, and so does a lower "keep for me" or going back to
automatic. A changed
budget or model wakes a resting task. Only a queue that has stopped does not start by
itself when there is more room: the board then says to press Run now.

All of it is nightshift's to measure and enforce (section 2): backlog
passes the numbers (section 6, step 4) and acts on the exit code, and on
nightshift's answer whether the clock allows a next task. Usage
is asked for at most every 90 seconds for all runs together
(Claude Code answers from its saved figures for about a minute): the runs share each reading through the
ledger.

### The clock of the 5 hours

The ceiling alone lets the queue use up the window early, while I work: 83% was used
when 36% of its time had passed, and three more tasks waited in the queue. So on
automatic the usage may not run ahead of the time. A running task finishes, but

```
clock = the part of the window's 5 hours that has passed, in percent (100/300 a minute)
the next task starts when  usage <= clock,  or  usage < 20
```

The usage is the whole account's, mine and the tasks' together. The 80%, the 20% and
the 5 minutes below are constants, not settings.

**What it holds**: a task that would start its work now, from the queue. Not

- a running task: only the ceiling stops it, with its margin;
- a task that goes on: its last attempt ended unfinished (section 6, "Continuing the
  session"), also when I put it back in the queue myself. An attempt that ended before
  its first session does not count: that task has not begun;
- a task that I start with its own Run now. Run now for the queue, and starting
  when I am away, obey the clock.

The queue takes the first task that nothing holds, so one that goes on can pass a new
one that waits. While the answer for a task is not known yet, the queue waits for it: no
later task passes it.

**Who does what.** nightshift calculates (`next_task`, section 2, change 17); backlog
only acts on it. Before a held or a next task starts, the runner asks for
the usage of its pool with `--usage-request shared`: a reading of at most 2 minutes,
from a run or the board, will do, otherwise it is a request. So the decision always
rests on a fresh reading, and one answer serves the starts of the next 30 seconds. When
the answer is no, the runner asks again after 5 minutes, and at `starts_at` when that is
sooner. More use moves that time later, but never past the reset; a reset frees the
task. The request is made beside the loop, so Stop and the end of a running task do not
wait for it.

**Per pool.** Claude and Codex have a window each (section 15). A held pool does not
hold the other one, and an "either" task goes to the free one, once it is known that its
own is held. No open window (it has not begun, or its reset has passed), and a pool
without a 5-hour window: the clock holds nothing.

**Usage that cannot be read** starts nothing: the runner asks again every minute. After an
hour it does what an attempt does that ended with exit `5` after nightshift's own hour of
asking: that pool pauses 30 minutes, up to 3 times in a row, and then the run ends
(section 6, step 5). A 5-hour figure that Claude does not give counts as unreadable,
as it does for nightshift.

**It takes effect at once.** Moving the handle, or a number in Settings, turns the clock
off, and a held task starts, if there is room below the ceiling (else its
nightshift waits there, as always). "Back to automatic" turns it on for the next task; a
running one stops only when its usage is at the 80% ceiling.

**While a task is held** the run goes on and keeps the computer awake. Stop, "until" and
coming back end it as in every other wait. The page says when the next task starts
(section 3, "The menu"), from `clock_held` in the runner's status: for each pool that
holds a task `code`, `starts_at`, `used` and `clock`.

There is no forecast of what the next task will use, so one task can still take the
usage far ahead of the clock; then the one after it waits longer.

### How long a task may work

**Max 5-hour windows** (`max_windows`, default 6) is the one setting for a
task's length, and it is a total: the number of 5-hour windows the task may
use from its first attempt on. A task with 2 works until the window is used
up, waits in its slot for the reset, goes on in the next window with the
same session, and no other task starts in its slot meanwhile. If it is not
finished after its last window, it goes to Needs attention ("Not finished
after 2 five-hour windows. Run again to continue.") and the next task
starts at once.

The weekly budget of a task protects against spending too much; the number
of windows protects against a task that never ends. It is not there to give
other tasks a turn: a long task keeps its place until it is done, and I can
pause it or put it on hold.

**Which windows count.** A window counts when the task got a fair part of
it, at least half. The part is the larger of two figures:

- *usage*: how far the usage of the window rose while the task was in a
  session, of what the common ceiling allows (77 points with a ceiling of
  80 and a margin of 3). For a task that works in a window until its end,
  this says: a window that it entered with less than half left does not
  count;
- *time*: the session time in the window, of 5 hours. So a slow task that
  never reaches the ceiling uses up its windows too. In a pool without a
  5-hour window (some Codex plans) this is the only figure: every 5 hours
  of session time are one window.

A smaller part is not lost, or a task that never gets a fair part would go
on forever: the small parts are added up, each as at least a tenth, and
count as one window when they make a whole one. A stay of less than 15
minutes is always such a smallest part. Without a 5-hour percentage, a
window that ended on a limit counts in full.

A window is judged when it is over for the task: at the ceiling or Claude's
limit, or when the task goes on in a later window. Pause, Stop and the
weekly limits do not end a window: a task that goes on in the same window
adds to the same part, and one that goes on in a later window counts the
earlier one if it got at least half of it. The windows used before stay
counted.

**Who counts.** nightshift counts, and keeps the unfinished window of a
task in its ledger, by task key. Backlog passes the total (`-w`) and what
the earlier attempts used (`--windows-used`), and adds the number that
nightshift reports for each attempt (`windows` in `--runs-json`) to
`tasks.windows_used`; also for an attempt that was running when the service
died. The first attempt of a count has no `--windows-used`: nightshift then
starts at 0 and ignores the window that an earlier run left unfinished.

**Run again** starts a new count and continues the same session (section 6,
"Continuing the session"). A changed number takes effect at once, also for a
task that is running or waits for a reset (`max_windows` in the limits
file), and for all tasks without a number of their own when the setting
changes.

### Several tasks at once

The setting "Parallel tasks" (default 1) says how many tasks run at the
same time. The runner keeps that many going: when one ends, the next
runnable task starts. Running in parallel does not buy more usage: all
tasks draw on the same 5-hour window and the same weekly pool, so the
window just runs out sooner. What it buys is that a long task no longer
holds up the short ones behind it. **Run now** on a task can start up to 2
more by hand (above, "Run now on a task"); the queue itself never goes
above the setting.

Each task has its own weekly budget (above), so parallel tasks do not
take each other's share. The budget is enforced during a session too: a
task that spends it in a session is stopped (nightshift exit 7)
and rests like one that found it spent at the start. Tasks that run
together stop at the same common ceiling, since they read the same
figure. Live runs and the task's Usage tab show what the task spent this week,
and the tab and the report what each attempt spent
(`claude-nightshift --runs-json`).

Which tasks may run together:

- Tasks in different git repositories, or in the same repository: each
  has its own worktree and branch. Git commands on one repository (making
  a worktree, committing leftovers) are serialized, so they do not
  collide on the repository's locks.
- In the same repository the queue leaves out a task that will probably
  change the same files as a running one, or when it cannot tell (section
  6, "Tasks on the same project", rule 4), and looks at the next one. The
  task keeps its place, its card says for whom it waits, and it starts when
  the other task has ended. When nothing else can run, the slot stays
  empty; the run goes on, since a task still runs. Run now asks me instead.
- Two tasks in the same folder that is not a git repository, or in a folder
  and one inside it, never run together, not by hand either; the second
  waits for the first.
- A task that starts after another one waits until that one is done, as
  before; one that was archived unfinished does not count as done.

Stop after this task, Stop now, and coming back while away apply to all
running tasks. When one task reports that the week is used up (exit 3) or
unreadable usage (exit 5), no new task starts; the ones still running
stop by themselves at their next session, as nightshift sees the same
limit. Unreadable usage first pauses the run instead: no new task for 30
minutes, then the queue goes on, up to 3 times in a row; only then does
the run stop. The board says "Weekly usage could not be read; trying
again at <time>", and the first such pause of a run also sends a
notification, so I learn about it at once rather than hours later when
the run stops. One report covers the whole run.

## 5. Data

SQLite, so the board and the runner can both write safely, and order can
be changed by dragging without rewriting files.

### Migrations

The database has a schema version. Whichever process opens an older one first, the
service or a command, brings it up to date:

- All missing migrations are one transaction, under SQLite's write lock. A process
  that dies in it leaves the database as it was. Of several processes that open it at
  once, one migrates; the others wait, read the version again and go on.
- Before the first change, still under the lock, it copies the database to
  `backlog.db.schema-<version>` (`VACUUM INTO` under another name, then a rename). If
  that fails, nothing is migrated. A newer copy from the same schema replaces the
  older one; otherwise the copies stay.
- Foreign keys are off during a migration, because one that rebuilds a table drops
  it, which would delete the rows that refer to it. Instead, a migration after which
  more rows refer to nothing than before is undone.

A database with a newer schema than the program knows is refused. The service meets
one when the program was updated and a command migrated the database before the
service was restarted. Then the queue stops with "claude-backlog was updated: restart
the service" (section 4), a new draft goes On hold with that reason, a draft that waits
for a limit is left to the restarted service, and the API answers 503 with the reason.
The service does not restart itself: that would interrupt the tasks that run.

### Tables

**meta**: one row: `schema_version`, `revision` (the change counter that the
page watches), `next_task_number`, and `extra_since`, when the log of extra
tasks began.

**tasks**

| Column | Meaning |
|---|---|
| `id` | short slug from the title plus a number, e.g. `api-v2-17`; also used for the branch and folder names |
| `title`, `prompt` | |
| `project_dir` | absolute path of the project as I chose it |
| `subdir` | the project folder inside `repo_root`, when it is a subfolder of the repository |
| `repo_root`, `base_branch`, `base_commit` | empty when the project is not a git repository; `base_commit` is fixed at the first attempt, and the project and `base_branch` with it (section 6, "A new round") |
| `after_task` | the task this one starts after, or empty (section 6, "Tasks on the same project"); fixed as `base_branch` is |
| `base_ref` | the branch `base_commit` was taken from when it is not the base branch: the branch of the task this one starts after; empty otherwise |
| `merge_ref` | for a task made by "Update with Claude" or "Combine with Claude": the branch it merges into its own branch (the base branch, or the other task's branch); empty otherwise |
| `kept_base`, `kept_tip` | the first and the last commit of the task's branch (full hashes), for when the branch is deleted (section 6, "A deleted branch"); written together, empty when nothing is recorded |
| `branch`, `worktree` | `backlog/<id>` and `~/.local/share/claude-backlog/worktrees/<id>`, once created |
| `status` | `drafting`, `hold`, `queued`, `running`, `done`, `attention`, `archived` |
| `archived_from` | the status the task had when it was archived (schema 28): only one that was `done` lets the tasks after it start |
| `description` | what I asked for in my own words, when Claude wrote the prompt from it |
| `draft_target` | where a drafting task goes when its prompt is written: `queued` or `hold` |
| `draft_error` | why the last draft failed, or empty |
| `draft_retry_at` | when a draft stopped by a usage limit is tried again by itself, or empty |
| `questions` | Claude's questions from the draft (JSON: question, assumption, blocking, answer), and those the task itself stopped with (question, answers, recommended, why, blocking, answer, and `asked`: when it asked; the questions of one stop have the same time) |
| `decision_mode` | `auto` or `ask`; empty means "use the setting" (section 6, "Deciding or asking") |
| `note` | why the task is where it is ("paused by you", "the week is used up"), shown on the card. It is only text: nothing is decided by it |
| `priority` | 1 high, 2 normal, 3 low |
| `position` | order within the priority group (a float, so a drop between two cards only changes the dropped one; when there is no number left between them, the group is numbered again) |
| `model`, `effort`, `max_windows`, `budget` | settings; empty means "use the default", which is looked up when the task starts, never copied here |
| `windows_used` | the 5-hour windows used since the count began (section 4, "How long a task may work"); empty before the first attempt and in a new round |
| `agent`, `current_agent` | who does the task: `claude`, `codex` or `either`, empty means the setting; and which of the two an `either` task uses now (section 15) |
| `use_leftover` | 1 when the task may use what I leave unused (section 4, "Ceilings and budgets") |
| `resume_session` | 1 or 0: the task's own "Continue the previous session"; empty means "use the setting" (section 6, "Continuing the session") |
| `rest_until` | when a task whose weekly budget is spent, or whose model is at its weekly limit, may try again, or empty |
| `paused` | 1 when I paused the task (section 4, "Pausing one task"). The runner sets it, and a move to the queue clears it |
| `attempts` | attempts counted in this round (section 6, "A new round"); not a limit |
| `written_by`, `written_effort` | the model that wrote the prompt and its effort ("Who wrote the prompt", below); without a model I wrote it |
| `prompt_edited` | 1 when I changed the prompt after `written_by` wrote it |
| `created_at`, `updated_at`, `finished_at`, `seen_at` | `seen_at` drives the "new" mark |

Schema 27 (2026-12-24) dropped the columns that nothing used any more: `spend`,
`threshold` and `next_threshold`, from before budgets; `window_limit`, a task's own
5-hour ceiling; `window_budget` and `rest_for`, from when a task could have a 5-hour
budget; and `max_attempts`, from when `max_windows` was per attempt. With an SQLite
older than 3.35, which cannot drop a column, they stay and do no harm.

Schema 28 (2026-12-24) added `archived_from`; for a task archived before that, it is
`done` when its last attempt was. It also fills `paused` once more from the notes,
since nothing kept that column up to date in schema 27, and begins a new round for the
tasks on hold or in the queue that still had the round of a finished one.

Schema 29 (2026-12-26) added `written_by`, `written_effort` and `prompt_edited`. An older
prompt that a draft wrote (the task has a `description`, a prompt and `questions`, which a
finished draft always sets) is by `claude`, a task with `merge_ref` by `claude-backlog`,
one with a `description` but no `questions` by me (after a failed draft), and the others by
`unknown`: they came from the form or from `claude-backlog add`, and nothing says which.
Whether they were edited is not known.

Schema 30 (2026-12-26) added `kept_base` and `kept_tip`. The migration leaves them empty,
because it must not depend on git or on whether the repositories are there. The service
fills them when it starts (section 6, "A deleted branch").

Schema 31 (2026-12-27) removes a saved `window_limit`, once: everybody starts on automatic
(section 4, "The clock of the 5 hours"). A value saved after that is one set by hand.

**runs**: one row per attempt; a task has at most one that is open (without
`ended_at`), which a unique index ensures: `task_id`, `started_at`, `ended_at`,
`exit_code`, `result`, `log_path`, `trigger` (`run-now` or `away`),
`spent` (weekly percent the attempt spent, from nightshift's ledger),
`session` (`continued` or `fresh`) and `session_note` (the session id it
continued, or why it started fresh), section 6, "Continuing the session";
`agent`; `waited` (seconds nightshift waited out limits); and, for the
history (below), `weight`, `window_spent`, `worked`, `model` and `effort`;
`steps_log` ("The list of steps", below); and `decision_mode`, the mode it ran in,
empty for an attempt from before the two modes: its report may be an older one.

**forecasts**: what a task was expected to use when it first started ("The
forecast", below).

**settled_decisions**: the questions of a task's summary that I marked as
settled (section 3, "The task's Choices tab"): `task_id`, `key` (a hash of the
question's text) and `at`. Deleting the task deletes them. A mark stays when a
new summary no longer has the question.

**project_colors**: the colour of a project (section 3, "Colours of the
projects"): `project_dir`, `color` (0 to 13) and `active`, which is 1 while the
project has an unfinished task. Every project with a task has a row, which stays when
its last task is finished or deleted; without a task it no longer counts as a use of
the colour. The service brings the table up to date, also with the finished projects
that had no row in older versions, whenever it gives out the state of the board; it
writes only when something changed.

An attempt from when a task could have a 5-hour budget may have the result
`window-budget` (exit `8`); it is still shown, and the next attempt still
continues its session.

**settings**: key/value. A saved key that is no longer a setting
(`window_budget`, `max_attempts`, `reserve`, `threshold`,
`codex_threshold`) is ignored. The last three, Claude's permanent share of
the week and the weekly "never above" until 2026-12-23, are also
ignored in a request that changes settings, so a page that was open during
the update can still save.

Queue order: `status = queued`, then `priority`, then `position`. Tasks
that wait for another task are skipped until that task is done. An
unfinished task keeps its place, so a high-priority one is picked up again
first, in the same run too (when its rest is over, for example). There are
no turns: a task works until it is done or its windows are used up (section
4, "How long a task may work").

### Who wrote the prompt

A weak result can come from a prompt that a weak model wrote, or one at a low effort. So a
task keeps the author of its prompt, which has nothing to do with the model and effort that
do the task:

- a draft records its own (section 3, "New task form"), and is not edited;
- `claude-backlog add` records what `--written-by` and `--written-effort` say. Without
  `--written-by` the prompt is mine: the command does not guess from its environment. An
  effort without a model is not kept;
- a task of "Update with Claude" or "Combine with Claude" has a ready prompt, by
  `claude-backlog`;
- everything else, also the prompt I write after a failed draft, is mine;
- a prompt from before schema 29 whose author cannot be told is by `unknown`, and the panel
  says "Author not recorded", not that I wrote it.

`prompt_edited` is set when I save a prompt that differs from the one before in more than
the ends of the lines and the space around the text, if the prompt has another author.
A new title or setting does not count, nor do the answers to the questions of the draft,
which the board adds to the prompt.

The service puts the line of the panel together: "claude-opus-5-6" is "Opus 5.6",
"claude-sonnet-5" "Sonnet 5" and "sonnet" "Sonnet", without "[1m]" and a date at the end.
A name it does not know is shown as it is.

### The list of steps

Every task keeps the list of its steps in its `STATE.md`, in a section
"## Steps" (section 6, "The unattended preamble"). It is the only source of the
bar on the card and of the list in Overview. The board does not read the
prompt's milestones, which are free text in any language.

How it is read:

- The first heading "Steps" (any level, any case) up to the next heading. A
  step is a line that starts with `- [ ]`, `- [x]` or `- [X]` (`*` also works);
  any other single mark, such as `[~]`, counts as open. Other lines are ignored,
  also indented ones, and stay in the notes. Names are plain text, cut to 200
  characters.
- No list is known when the section is missing, has fewer than 2 or more than
  20 steps, or has a line with several boxes, or when the file is over 256 KB.
  This is no error: the card looks as it does without a bar.
- While a task runs, the last good list stays for 10 seconds after the file
  became bad, since it may be half written.
- Later attempts, Run again and Start fresh keep the list. When every step is
  ticked and the file is older than the running attempt, the list is from an
  earlier round: it is not known until the file changes.
- The page is told of a changed list by the events it listens to, like of any
  other change.

The rule is only text to a model, so the board also checks from outside whether
the list is kept. That costs no tokens: the task is not stopped or restarted because
of it, and its result stays the same. (The only reminder comes after a compaction
and when a session goes on, section 6.) The service looks at the list of each
running task every 15 seconds, also when no page is open, and once more when the
attempt ends. `runs.steps_log` keeps `[[time, ticked steps], ...]`: the first
entry is when a valid list was first seen, the next ones when the number of
ticked steps changed (the time is that of the file). It is `[]` while no list
was seen, and empty for an attempt from before this rule.

From the last attempt, Overview shows the first of these that applies, as a
hint under the list. Only the second is a warning (`steps_behind`), in amber with an
icon above the list: the count beside it is probably wrong, and the task still runs.

| When | Text |
|---|---|
| it runs or ended, worked 10 minutes or more, and no valid list was seen | "This task has not written its list of steps." |
| it runs, steps are open, and it worked 2 hours or more since the number of ticked steps changed, in all its attempts together | "No step was ticked in the last 5 hours of work, so the task may be further than this list shows." |
| done, but steps are open | "The task is done, but 2 of 6 steps are not ticked." |
| done after 10 minutes of work or more, 3 steps or more, and nothing was ticked before the last minute | "The steps were ticked only at the end, so the progress was not shown while it worked." |

Work is time without the waits; when it is not known, the first and the last
one are left out. With the first text no list is shown, also when an old
finished one is still in the file. An attempt from before the rule has no hint,
and nothing of this is on the card, in a notification or in the status.

### The history of the usage

Backlog keeps for good what each attempt used and how each 5-hour window
ended. It is only recorded: nothing starts because of it. The board shows it in the task's
Usage tab, and works out from it the forecast and the line about extra tasks (the
next two parts). Nothing else keeps it: nightshift's ledger
forgets a run 7 days after it ended, and nobody recorded how a window ended.
All values are numbers, ids and codes.

**Per attempt**, in `runs`, when it ends, whatever its result:

| Column | Meaning |
|---|---|
| `weight` | its tokens priced in US dollars, only of this attempt ("What the weight is", below) |
| `spent` | weekly percent (as before) |
| `window_spent` | 5-hour percent, summed over all windows it worked in, so it can be above 100 |
| `worked` | seconds it worked, without the waits. Empty when that is not known: no events were recorded, or the computer slept during the attempt. An attempt from before waits were recorded has none |
| `agent`, `model`, `effort` | what they were for this attempt, since the task's settings can change later. `model` is the one the session reported, else the one that was asked for; `effort` the one that was asked for. Empty: the agent's own default, which is not known |

An attempt that was running when the service died is recorded at the next
start. It worked, and ended, when the service last saw its agent work or wait
(`activity`, below); if that never happened, at the last event of its events file, or
else at its start. Until 2026-12-24 its end was the time of the restart. Deleting
a task still deletes its attempts; the windows stay.

**What the weight is.** nightshift adds up the sessions of the attempt:

- Claude's own count of the cost (`total_cost_usd` in a result) replaces the
  estimate. It goes on when a session is resumed, over all attempts since the
  conversation began, so a session counts with what it rose by. The count from
  before is the last `cost-state` line in the conversation's file, which Claude Code
  writes when a session ends and restores from; without one, the last count that this
  run saw, if nothing came after it. A fresh session starts at 0.
- A session that was stopped sends no result. The `cost-state` it saved gives its cost.
- With none of these, as while a session runs or when it was killed, the weight is an
  estimate: the messages of the stream at the prices in nightshift's `ledger.py`. It
  is mostly too low, because the calls that compact the context are not in the stream.
- The `cost-state` line is not documented. If it goes away, stopped sessions and the
  first resumed session of an attempt fall back to estimates.

Until the end of December 2026 the earlier cost was not taken off: an older attempt
that resumed a session can have the cost of earlier sessions in its weight.

**Per 5-hour window and agent**, in `windows`, one row for each window in
which the queue ran for that agent: a task of the agent ran, or the queue
was on and held one.

| Column | Meaning |
|---|---|
| `agent`, `resets_at` | which window; reset times that differ by less than 30 minutes are the same window |
| `five_hour_pct`, `read_at` | the last 5-hour percent before the reset, and when it was read |
| `weekly_pct`, `weekly_read_at`, `weekly_resets`, `weekly_line`, `window_cost` | the week with that reading: usage, when it was read, reset, where the tasks' weekly line was (100 less what is kept, before the margin), and what a full window costs in weekly percent |
| `window_limit`, `window_margin` | the 5-hour ceiling (80 on automatic) and margin in the last 5 minutes |
| `could_start`, `could_start_code` | 1 when, at the last reading, a queued task could have run next to the running ones; else 0 and why (below) |
| `minutes_worked`, `minutes_waited`, `minutes_idle`, `minutes_unknown` | of the 300 minutes: at least one task worked; tasks ran but all waited; none ran; the computer slept while the queue was on |
| `asked_at` | when the service asked for the usage itself, or empty |
| `closed_at` | when the row was completed, after the reset |

The check behind `could_start` is the one of "Run now on a task" (section
4), so the clock of the 5 hours is no reason in it. The codes: `queue-empty` (no
task of this agent in the queue),
`not-running` (there are, but the queue is off), `resting` (they all wait for
another task or rest), `stopping`, `no-pool`, `folder`, `same-files`,
`files-unknown`, `limit-wait` (a running task waits at a limit that all
share) and `too-many` (2 above "Parallel tasks" run). With several tasks that
could not start, it is the code of the first in the queue.

**The last reading** must be from the last 5 minutes before the reset. The
service looks at the ledger during those minutes (`--usage-request never`)
and at what the board has read. If there is no such reading 90 seconds
before the reset, it asks itself, once per window and agent
(`--usage-request shared`). `asked_at` is stored before the request, so a
restart does not lead to a second one. When the request fails, the computer
slept or the service was off, the row stays without the figures: nothing is
estimated. A window that is not known (no run and no board read its reset
time while the queue ran) gets no row, and a pool without a 5-hour window has
none.

**The minutes** come from the table `activity`: per agent the intervals in
which the queue was on, with `state` `work`, `wait`, `none` or `slept`. The
service extends the current interval every 30 seconds and when the runner
changes, so a restart, a crash or a deleted task loses at most that much, and
a window that spans a restart adds up. `minutes_idle` is the rest of the
window.

This runs in a thread of the service (`history.Recorder`), apart from the
runner. An error in it is logged and never reaches a task. For this
table it starts no process and makes no request while the queue is off and no
window is open.

#### The windows of the week

To plan a week I need to know how many 5-hour windows fit in it and how full
they are. That is about all my usage, so `windows`, which has only those in
which the queue ran, is not enough. The table `used_windows` (schema 24,
`week.py`) has a row for each window with any use: `agent`, `resets_at`, the
highest `five_hour_pct` read, `read_at`, the week it began in (`weekly_resets`),
the first (`weekly_first`) and the highest (`weekly_pct`) percent of that week
read during it, and nightshift's
`window_cost`. It begins with the rows of `windows`.

The recorder fills it with every reading of the board. When the last one is 20
minutes old, and once more 2 minutes before the reset of a known window, it asks
with `--usage-request shared`, which makes no request when a run has just read
the usage. This goes on with the queue off and the board closed: it is the only
way to see a window that I use without a task. What is used after the last
reading of a window is missing from its percent, not from that of the week.

For the week that goes on (`GET /api/stats`, `weeks`): the number of windows; the
average of those that ended; the percent of the week divided by `window_cost`, as
full windows; and how many fit in a week, `100 / window_cost`, for full windows
and for windows as full as the average. When the record begins in the middle of a
week it says so, and the number is "at least". Its `windows`, which the page
draws, go back 7 days also when the week is younger; the figures are of this week only.

**What Statistics shows** is worked out from these two tables when it is asked
for, and stored nowhere (`stats.py`, `GET /api/stats?days=30&project=...`). The
sums are over `runs`: `weight`, `worked` and the number of attempts, each
counted on the local day of `ended_at`. An attempt that runs counts today, with
the cost and time nightshift reports for it now. An attempt whose `weight` or
`worked` is empty is left out of that sum and counted as not known.

### What an attempt did

The tab Log and Live runs show the actions of an attempt (section 3) from the
events that nightshift writes next to the attempt's log.
`GET /api/tasks/{id}/activity?run=...&offset=...` gives them from a place in the
file on, so a page that follows an attempt reads only what is new. Paths inside
the worktree are shown relative to it. Nothing of it goes into the database.

The end of a wait is shown as "Goes on". When it is the last event of an attempt
that has ended, the attempt was stopped during the wait (I came back, Stop now,
Pause), so it is shown as "Stopped while it waited".

### The forecast

Before a task starts for the first time, its Usage tab says what it will
probably use, from what finished tasks used. The table `forecasts` keeps the
forecast of that moment, one row per task, never changed afterwards: `task_id`,
`at`, `agent`, `model`, `effort`, `mean`, the range as weight (`weight_low`,
`weight_high`), in percent of a 5-hour window (`window_low`, `window_high`) and
of a week (`week_low`, `week_high`; empty when it cannot be converted), and
from how many tasks it was made (`tasks`, `own`). A task that started without
a forecast has none, and none is worked out afterwards.

```
in the natural logarithm of a task's weight:
mean(group) = (n x average(group) + 5 x mean(parent group)) / (n + 5)
groups      = all tasks of the agent (plain average, no parent)
              -> same model and effort -> same project too
error       = ln(actual weight) - mean at that time
range       = exp(mean + 20% point of the errors) to exp(mean + 80% point)
```

- **What it learns from**: tasks with a `done` attempt, archived ones too, in
  which every attempt up to the first `done` has a known weight and the same
  agent. Their sum counts. Unfinished tasks are left out, because what they
  would have used is not known. Long tasks are more often unfinished, so the
  forecast is too low for them; the tooltip says so.
- **The errors** are those of the stored forecasts of the finished tasks;
  while there are fewer than 10 of those, each task against the mean that the
  other tasks give for it. About 3 of 5 tasks should end inside the range.
- **Model and effort** are those of the first attempt; for a task that has not
  run, its settings with the defaults filled in. The model is compared by its
  family (opus, sonnet, haiku, fable): a task names an alias, an attempt
  records the full name that the session reported. When neither the task nor
  the settings name one, it is that of the agent's latest attempt of a task
  that named none. The project is the project folder.
- **Percent** = weight / ratio, where ratio = sum of weight / sum of percent
  over the agent's last 20 attempts that have both and more than 0%. The weekly
  percent the same way; it is shown where the plan has no 5-hour window.
- There is **no forecast** with under 10 tasks of the agent to learn from, or
  without a ratio.
- Less, within or more compares the percent that is shown, up to the first
  `done`: attempts after Run again were not forecast.
- An "either" task that has not run is forecast for the agent it would use
  first, and the sentence names it.
- It corrects itself, because each finished task moves the means. There is no
  correction factor on top of that: it would count each error twice.

**Why this is not usage or budget logic** (section 13: that is nightshift's
job): nothing is decided from it. No task is started, ordered, stopped or
warned about because of a forecast. It is a summary of backlog's own history,
which nightshift does not have, since its ledger forgets a run after 7 days.

### Extra tasks near the end of a window

Near the end of a 5-hour window usage can be lost although tasks wait. A rule
says when one extra task could start then. **It starts nothing yet**: it is
evaluated and logged, and Statistics sums up what it would have saved.

Why log first: one task after the other normally fills a window, and with a
full queue the week runs out before the windows do. An extra task then only
uses the same usage earlier. It really saves usage only when the week is
behind near its end, or when the tasks work slowly. How often that happens is
not known.

**The rule**, per agent:

```
T     = minutes until the 5-hour reset
rate  = rise of the 5-hour percent over the last 20 minutes / 20
        (1.2 per minute until a task has worked for 20 minutes)
spare = 5-hour ceiling - margin - usage now - rate x T
loose = weekly line less its margin - weekly usage now
        > windows after this one until the weekly reset
          x window_cost x (ceiling - margin) / 100

one extra task may start if
  10 <= T <= 45, spare >= 10, loose,
  the last reading is under 5 minutes old,
  no running task waits at a limit,
  the user did not come back in the last 30 minutes,
  a task that may run next to the others is in the queue,
  the last extra task was 10 minutes ago or more,
  fewer than 3 tasks run
```

- "Windows after this one" is a fraction, (weekly reset - 5-hour reset) / 5
  hours, at least 0. A 5-hour ceiling of 100 means that no margin applies.
- `loose` says that the week will not run out anyway: more is left of it than
  the windows after this one can use. Only then is usage saved that would
  otherwise be lost for good. When the week's figures are not known it is not
  loose.
- "The last extra task" is the last logged start, and logged starts of the
  windows still open count as running tasks: the next one must also fit next
  to them.

**Who does what.** nightshift calculates: `extra_task` in `--usage-json` has
`minutes_left`, `rate`, `rate_measured`, `spare`, `loose`, `allowed` and
`code`, the first condition on the figures that fails, or null. The same
without `loose` is in `allowed_any_week` and `code_any_week`. Its codes, in
the order of the rule: `no-window`, `too-early`, `too-late`, `no-spare`,
`not-loose`, `old-reading`. For the rate the ledger keeps the readings of the
current window from the last 20 minutes (a new window begins with none), and
since when sessions have been going on; a break of up to 2 minutes, from one
task to the next, does not count as one. Backlog adds what only it knows:
`limit-wait`, `came-back` (the screensaver went off), the codes of
`could_start` (above) and `queue-starts` when no task can run next to the
others as an extra one, `clock`, `recent-start` and `too-many`. `queue-starts`: fewer
tasks than "Parallel tasks" run, so the queue starts the task itself; `clock`: it does
not, because the clock of the 5 hours holds it.

**When.** In the thread of the history, at each new reading in the ledger
while at least one task of the agent runs (with none the queue starts one
anyway). It looks once a minute (`--usage-request never`, no request), and
only between 45 and 10 minutes before the reset: outside them the answer is
known.

**The log** is the table `extra_tasks`: `window_id`, `agent`, `at`, `code`
(null: it would have started a task), `code_loose` (the same with `loose`
required), `five_hour_pct`, `rate`, `spare`, `minutes_left`, `loose`,
`task_id` and `running` (how many tasks of the agent ran). There is one row
for each start, and at most one per window for "would not start", with the
last evaluation. Starts follow the rule without `loose`, so the log also says
what extra tasks would do in a week that is not loose; `loose` tells them
apart.

**What a window would have gained**, once it is over:

- gain = the smaller of what was left (ceiling - margin - last percent before
  the reset) and what the extra tasks could have used (for each: rate per
  running task at its start x minutes left), at least 0;
- in percent of the week: gain x window_cost / 100;
- *saved* if the week was loose at the first start, otherwise *moved
  forward*: the same usage, only earlier.

A window whose last percent is not known is counted as unknown, not as 0.
This is worked out from the log when it is shown and stored nowhere.

**How to decide after 4 weeks** (from the line in Statistics; its
percentages are the sum of all its weeks, so divide by 4):

- 3% of a week or more saved per week on average, in at least 3 windows:
  build the automatic start;
- under 1%: drop the rule;
- between: log for 4 more weeks.

What only moved forward does not count.

### Task files (import and export)

A task file format serves as an exchange format, for writing a long prompt
in an editor or keeping one in a project:

```markdown
---
title: Migrate the API client to v2
project: ~/projects/acme-app
priority: high
model: opus
effort: high
max-windows: 2
budget: 20
use-leftover: no
resume-session: no
decisions: ask
after: api-client-tests-16
---
Migrate every call in src/api/ from the v1 client to the v2 client. ...
```

`decisions` is `auto` or `ask`; without it the setting holds.

`written-by`, `written-effort` and `prompt-edited: yes` say who wrote the prompt ("Who
wrote the prompt", above), so that it is still known after an export and an import. A file
without them has a prompt of mine.

Fields of older task files (`window-budget`, `window-limit`, `spend`,
`threshold`, `next-threshold`) are read and ignored. In a file with
`max-attempts`, `max-windows` is per attempt (2 when it is missing), and
the product of the two is the total. `max-windows: auto` means the default.

`claude-backlog add task.md` imports it; `claude-backlog export ID` writes
one. The database is the only source of truth; files are not watched.

## 6. Running a task

1. Take the first queued task that does not wait for another task and **claim** it:
   it becomes `running` in one write that only succeeds while it is still `queued`.
   If I put it on hold or deleted it a moment before, nothing starts and the queue
   goes on. From the claim on, Hold, Archive, Delete and edits are refused, as for
   every running task, although its worktree may still take a while; the settings and
   the task are read after it. Pause and Stop now in that time work too: nightshift is
   then not started at all.
2. Prepare where it runs:
   - **Git repository, first attempt**: record the base commit (the latest
     commit of the base branch, or of the branch of the task it starts
     after, see below) and run
     `git -C <repo_root> worktree add -b backlog/<id> ~/.local/share/claude-backlog/worktrees/<id> <base_commit>`.
     If the project folder is a subfolder of the repository, Claude works
     in the same subfolder of the worktree.
   - **Git repository, later attempt**: reuse the existing worktree and
     branch, so the work continues where it stopped.
   - **Not a git repository**: run in the project folder itself, with no
     branch and no commits. The board marks such tasks.
3. Create `tasks/<id>/`. Build the prompt: the unattended preamble (below)
   plus the task's prompt. Save it to `tasks/<id>/prompt.md`.
4. Add the `runs` row and write `limits.json`, from the settings and the task as they
   are then, so limits that I changed since the claim count. The service writes the file
   of a running task again when I change them; both read and write under one lock, so
   that older limits never replace newer ones.
   Then run, with the worktree (or project folder) as the working directory:

   ```
   claude-nightshift -f ~/.local/share/claude-backlog/tasks/<id>/prompt.md \
     --agent <claude|codex> -t 100 --week-margin <n> --min-week-left 2 --hard-stop \
     --window-threshold <5-hour ceiling> --window-margin <n> \
     --min-window-left 2 \
     --keep <auto, or the value set by hand> [--keep-since <when>] \
     -w <max-windows> [--windows-used <n>] --compress-after 1000 \
     [-m <model>] [-e <effort>] \
     --run-id <id>-<run> --task-key <id> --task-budget <budget> \
     [--use-leftover] \
     --limits-file ~/.local/share/claude-backlog/tasks/<id>/limits.json \
     --status-file ~/.local/share/claude-backlog/tasks/<id>/nightshift-status.md \
     --log-file ~/.local/share/claude-backlog/tasks/<id>/logs/<run>.log \
     --events-file ~/.local/share/claude-backlog/tasks/<id>/logs/<run>.events.jsonl \
     --session-file ~/.local/share/claude-backlog/tasks/<id>/session-id \
     [--resume-session <id of the previous attempt's last session>] \
     [--reminder-file ~/.local/share/claude-backlog/tasks/<id>/reminder.md]
   ```

   For Codex, `--reserve <keep for me>` is in the place of `--keep`, and there is no
   `--reminder-file`.
   See "Continuing the session" below for `--session-file` and
   `--resume-session`, and section 4, "How long a task may work", for `-w`
   and `--windows-used`. `--compress-after` is so high that a task goes on
   with the same session in every window.

   (The whole run is already under `systemd-inhibit`, section 4.)

5. Map the exit code:

| nightshift exit | Meaning | Task becomes | Queue |
|---|---|---|---|
| `0` and a new `QUESTIONS.json`, in a task that may ask | stopped with questions for me | hold, with the questions (not counted) | next task |
| `0` and a `QUESTIONS.json` that cannot be used | wanted to ask | attention, with what is wrong with the file | next task |
| `0` and `SUMMARY.md` exists | completed | done | next task |
| `0`, no `SUMMARY.md` | ended without finishing the convention | attention | next task |
| `1` | failure: Claude error, retries used up, the API down for more than an hour, session interrupted from outside again and again (section 2, change 9) | attention | next task |
| `2` | bad arguments | attention | next task |
| `3` | the week is used up: under 2 points would be free with nothing kept for me, or Claude refused a session at the limit of the whole week | queued (deferred, keeps its place) | **stop** |
| `4` | the task's 5-hour windows are used up, unfinished | attention, "Not finished after N five-hour windows. Run again to continue." | next task |
| `5` | usage unreadable (new in nightshift) | queued (not counted) | **pause** 30 minutes and go on; **stop** after 3 in a row |
| `6` | the weekly limit reset since `--week-of` (backlog no longer passes it) | queued (not counted) | **stop** |
| `7` | the task's weekly budget is spent (and it may not use what I leave unused), or Claude refused a session at the weekly limit of its model | queued (not counted), rests until the time nightshift gives | next task |
| `130` | stopped by me, or because I came back | queued (not counted) | **stop** |
| `130` after Pause | I paused this task | hold, "paused by you" (not counted) | next task |
| other | killed or crashed (or `8`, a 5-hour budget, which backlog never passes) | attention | next task |

If the number of windows was raised just as the run ended with `4`, the
task goes back to the queue instead and goes on.

**The end of an attempt is one transaction**: the result, the figures and the exit
code of the attempt, and the new state of the task. A service that dies at any moment
leaves an attempt that is open or one that is finished with its task, never a finished
attempt of a task that would run again.

A task found `running` when the service starts means the service died: it goes back
to the queue, with a note, and its attempt ends as `interrupted`, in one transaction
too. The attempt ended when it was last seen to work ("The history of the usage",
section 5), not when the service came back: the computer may have been off for days,
and its cost belongs to the day it worked.

**An error of claude-backlog itself** (a full disk, a bug) during an attempt puts the
task in Needs attention with "internal error: ..." and closes the attempt with the
result `error`, with what it used and nightshift's exit code when it had ended. The
note then also says whether `SUMMARY.md` is written, because the work may be complete
and only the bookkeeping failed.

"Stop now" sends SIGINT to nightshift, which ends Claude and all that it
started and exits 130.

After the attempt, backlog commits anything Claude left uncommitted in the
worktree as one commit "backlog: commit what attempt N left uncommitted",
so nothing is lost and the branch always shows the full state. New files
that look temporary (a path part named `tmp` or `temp`, or starting with
`.tmp`, `tmp-` or `tmp_`) and new files over 5 MB are left out of that
commit: they stay in the worktree for the next attempt, but not in the
branch's history, where deleting them later would not take them out of a
merge. The task's note says how many were left out and where. The prompt
asks Claude (and the agents it starts) to keep such files in
`{task-dir}/tmp` in the first place.

This commit is not signed, also where `commit.gpgsign` is on: nobody is
there to type the passphrase of the key.

Work that is not on the task's branch at the end of an attempt is said in
the task's note, and a task that would be done needs attention instead, so
that no task which starts after it starts without that work. An unfinished
one keeps its state, since its next attempt goes on in the same worktree:

- **The commit failed** (a lock that a killed git left, a file that cannot
  be read): the note has what git said. The files stay in the worktree.
- **A merge, rebase, cherry-pick or revert is unfinished there**, or a file
  has unresolved conflicts: nothing is committed, because the conflict
  markers would become its result. The next attempt finds it as it was.
- **HEAD is detached**: the commit is made there, and what no branch has is
  kept as the branch `backlog/<id>-detached` (with a number when that name
  has other work).
- **Another branch is checked out**: it may be one of mine, so nothing is
  committed on it. The note has its name, how many commits are only there and
  how many files are not committed.

### A new round

The attempts of a task until it is done or needs attention are one round. A finished
task (done, needs attention or archived) that goes back to the queue **or to On hold**
begins a new round, in one place (`tasks.NEW_ROUND`): `attempts` is 0, and
`windows_used`, `finished_at`, `note` and `paused` are empty. The first attempt of a
round sets the old `SUMMARY.md` aside, so an attempt that ends without a report needs
attention and never counts as done with the report of an earlier round. A task that
was only paused, stopped or deferred goes on with its round.

A new round keeps the branch and the worktree. So **the project, the base
branch and "start after" are fixed as long as the task has a branch** (or a counted
attempt, outside git), not only while `attempts` is above 0: otherwise the next merge
would bring other work into the new base branch, or the task would go on in the old
repository. Delete the branch is the way to begin anew: it empties `branch`,
`base_commit` and `base_ref`, but of a merged task not what is recorded of its work ("A
deleted branch", below). The API gives this as `fixed`,
and the page offers the fields and "Start after it" by it. The one exception is a
"start after" that waits in vain (below), which can be taken out.

Moving, editing, answering and deleting a task read it in the same transaction in
which they write, so none of them works from what another change has just replaced.

### Continuing the session

Every attempt used to start a new Claude session. Sub-agents that the
earlier session started could then not be continued with SendMessage, so
a long agent step was done again from scratch. Within one nightshift run
the session is already resumed by its id; across attempts backlog does
the same:

- nightshift writes the id of each session it runs to
  `tasks/<id>/session-id` (`--session-file`).
- The next attempt passes `--resume-session <that id>`, so nightshift's
  first session continues it. `-f prompt.md` is still passed: nightshift
  uses it for compressed resumes, and to start afresh when the session
  can no longer be resumed.

An attempt continues the previous session only when all of these hold:

- the task's own "Continue the previous session" (`tasks.resume_session`:
  yes or no) says so, or, when the task has none, the setting of the same
  name (`resume_session`) is on;
- the previous attempt of the task ended unfinished: weekly limit (`3`),
  windows used up (`4`, so **Run again** goes on with the same session),
  usage unreadable (`5`), week ended (`6`), budget spent (`7`), stopped
  (`130`), paused, stopped to ask me, or the service stopped while it ran. Other reasons for Needs attention (no `SUMMARY.md`,
  nightshift failed) start fresh;
- the prompt it builds (`prompt.md`) is the same as the previous
  attempt's: an edit of the task's prompt starts fresh, as Claude would
  otherwise go on with the old instructions;
- `tasks/<id>/session-id` exists. **Start fresh** in the task's panel
  (shown when a session is kept and the task is not running) deletes
  it, so the next attempt starts a new session.

Otherwise (the first attempt, after done, after other attention, ...) the attempt
starts fresh, and `session-id` is deleted first, so an attempt that ends
before its first session cannot hand an older session on. Each attempt
records in `runs.session` and `runs.session_note` whether it continued a
session (and which) or started fresh (and why); the attempts in
the task's Usage tab show it. When nightshift could not resume the session
and started afresh (a `resume-failed` event), the attempt is recorded as fresh,
"the session could not be continued".

Why a per-task choice and no automatic rule: continuing costs little (the
session's conversation is read again once at the start of the attempt)
and saves the most when the session started agents or built up a lot of
context. The cases where a fresh session is better are a session that
went off track, or a task made of small independent steps whose
`STATE.md` holds everything; neither can be told reliably from the
prompt or the log. A rule from the log (did the previous attempt start
agents?) would only switch short, agent-free attempts to fresh, where
the saving is negligible. So the setting stays on by default, and a task
where I want a new session every time says No (in the new task form, the
task's panel, a task file `resume-session: no`, or `add
--resume-session no`); Start fresh is for a one-off.

### Tasks on the same project

**The base branch** of a new task is the one that I choose ("Start from", `add --base`,
`base-branch` in a task file). Otherwise it is that of the task it starts after, so that
a stack is merged into one place, and else the main branch ("A deleted base branch"),
not the branch that happens to be checked out; that one counts only when there is no
main branch. A task that has no branch yet gets its base branch anew by this rule when
its repository or its "start after" is changed.

Each task starts from the base branch as it is when the task starts,
also when several tasks run at once. Two tasks on the same project therefore do not see
each other's work unless the first one has been merged by then, and their
branches can conflict when both are merged. Five rules handle that:

1. **Independent by default.** Each task's branch starts from its base
   branch, so every branch can be reviewed, merged or thrown away on its
   own. Tasks that touch different parts of a project merge cleanly.
2. **"Start after" for tasks that build on each other.** A task can be set
   to start after another task of the same repository (the form's "Start
   from" list, the panel's tab Settings, `add --after ID`, `after:` in a task file).
   It stays in the queue, marked "Waits for ...", and the runner skips it
   until that task is done (or archived after it was done). One that was
   archived unfinished will not come: the card then says "Waits for ...,
   which was archived before it was done", and nothing starts until I run
   that task again, delete it, or take out "start after", which is possible
   then even if this task has a branch already. Its first
   attempt then starts from the other task's branch, so its own branch
   contains both; merging it brings in both. If that branch is already
   merged into the base branch, or was deleted, it starts from the base
   branch as usual. Deleting a task clears "start after" on the tasks that
   waited for it. Chains are allowed; a task cannot wait for itself, for a
   task of another repository, or in a circle.
   "Starts from" in the panel names the branch by this same rule, for the
   open task only. While the other task is not finished, it names that
   task's branch also when the branch is not there or has no commits yet,
   because the next attempt makes it. After the start it names the branch the
   task really started from (`base_ref`, else `base_branch`), also when
   that is merged or deleted later.
3. **Merge check, with no model.** For every finished task whose branch is
   not merged yet, the board checks whether merging it would conflict with
   its base branch, and with the branches of the other finished tasks of
   the same repository: `git merge-tree --write-tree` (git 2.38 or later)
   merges in memory and touches no files. Results are cached by the
   commits involved, so they are only computed again when a branch moves;
   so is the number of commits of each task. With hundreds of finished tasks
   an update of the board then asks git once for each repository.
   The card says "Needs update" when it would conflict with the base branch
   ("From done to merged", below), and the task's panel lists the files of
   every conflict; it says plainly that the task itself finished, and only
   merging needs care. A branch that is contained in the branch of another
   done task (because that one started after it) is not checked on its own:
   its card says "included in <task>", since merging that one brings it in. With an older
   git, the check is left out. A conflict is resolved by merging one
   branch, then the other by hand, or with rule 5.
4. **A hint before a task starts, with no model.** When the prompt of a
   task that has not started yet names files (by path or file name, as a
   drafted prompt does) that another unmerged task of the same repository
   changes, the card says "May change the same files as <task>" and the
   task's panel lists the files with a **Start after it** button. The
   other task is one that runs before it: running, finished with a branch
   that is not merged, or ahead of it in the queue (for a task on hold:
   any queued task). Its files are the ones its branch changed (`git diff
   --name-only`, plus what its prompt names while it runs), or, before it
   has run, the ones its prompt names. A task that already starts after
   another one gets no hint, and neither does one whose prompt names no
   files. It is only a hint: tasks stay independent unless I choose
   otherwise.

   **To run at the same time** the same files decide, with no model
   (section 4, "Several tasks at once" and "Run now on a task"). A task's
   files are those its prompt names and those its branch changed, for a
   running task also the uncommitted changes in its worktree (without new
   temporary files, which are never committed). A new file of one task that
   the other one's prompt names counts too. Two tasks *overlap* when they
   have a file in common; it is *unknown* when no files are known for one of
   them. The queue starts neither kind next to the other task; Run now asks.
   Tasks of different repositories need no check. Every file counts the same,
   also one that nearly every task changes, such as a changelog. A guess it
   stays: a task may change files that nothing named.

   Before a prompt exists, the new task form lists the
   unmerged tasks of the repository (section 3), and the `/backlog` skill
   checks `claude-backlog list -C <folder>` (section 7).
5. **Resolving a conflict with Claude.** For a done task, each conflict
   the merge check finds comes with a button that queues a follow-up task
   whose prompt the board writes itself, with no model:
   - **Update with Claude** (a conflict with the base branch): the new
     task starts after the conflicting one, so its branch starts from
     that branch; it merges the base branch into its own branch, resolves
     the conflicts so that both sides keep what they meant to do, and
     runs the project's checks.
   - **Combine with Claude** (a conflict with another done task): the
     same, merging the other task's branch instead.

   The follow-up task stores the branch to merge in `merge_ref`, and its
   preamble allows that one merge into its own branch. Merging the
   follow-up task's branch brings in the original task's work (and with
   Combine, the other task's too), so their cards then say "included in
   <follow-up>". The buttons are left out while another task already
   builds on the branch. Backlog still merges nothing into the base
   branch on its own.

### After a task

Backlog never merges, pushes or deletes branches on its own. For a done
task the board offers:

- the diff between the base commit and the branch, in the panel's tab Changes;
- the path of the worktree, which a click in the head of the panel copies (to
  try the result, or open it in an editor);
- Merge into <base branch>, at the bottom of the panel, after a confirmation
  that names the branch, the base branch, the folder and the number of
  commits. It is the only action that writes to the user's own checkout,
  so it is offered only when nothing can go wrong there, and the server
  checks again right before merging (`merging.py`):
  - the task is done or needs attention, and its branch has commits that
    are not in the base branch yet;
  - the base branch is checked out in `<repo_root>`;
  - no merge, cherry-pick, revert or rebase is unfinished there;
  - no tracked file has uncommitted changes (untracked files are fine: git
    refuses a merge that would overwrite one);
  - `git merge-tree` finds no conflict;
  - the branch is still at the commit the user saw when they confirmed.
  When a check fails, the panel says which one and why, and the copy
  command is still there. The merge itself is `git merge --no-ff` with
  the message "Merge backlog/<id>" and the task title, the repository's
  hooks and the user's own git identity (no fallback). If it fails for any
  reason (a hook, a file git will not overwrite, 10 minutes are over), it
  is undone. After 10 minutes git and what it started are ended; when the
  merge was staged by then and nothing else was, it is taken out again. Then
  the checkout is compared with what it was before, and the message says what
  is true: nothing changed; or which files are not as before; or that the
  branch is merged and only what runs after a merge did not end well. Nothing
  is pushed, and the task is not archived: the card then says "merged".
- the command to merge by hand, with a Copy button: `git -C <repo_root> merge
  backlog/<id>`;
- Archive, which removes the worktree (`git worktree remove`) but keeps
  the branch; Delete the branch deletes it too, after a confirmation.

Delete removes the task from the database, its worktree and its folder
`tasks/<id>/` with the prompt, notes, report and logs, and keeps the branch. The
question before it says so. When the folder cannot be removed whole, the message
names it, since nothing on the board leads to it any more.

Archive, Delete the branch and Delete all remove the worktree. They refuse a
task that runs or is just being started, and change nothing then. When the
worktree has work that no branch has, they ask first and name it: files that
are not committed (also those that the note calls "still in the worktree"; what
git ignores does not count), an unfinished merge or the like, and commits of a
detached HEAD. They ask as well when git cannot tell. The API answers 409 with
that text as `unsaved`, and does it only for a request that has the same text as
`discard`: when something else is there by then, it asks again. The check is
`gitops.unsaved`, the same as for the commit at the end of an attempt.

### Installed packages

Every worktree has its own `.venv` or `node_modules`, up to 1 GB each, and stays until I
archive the task. So when a task is **done**, and before its place is free for the next
one, backlog removes the packages that it installed (`packages.py`). Installing them
again needs one command (`uv sync`, `npm ci`), and `uv run` does it by itself.

- **Where**: in the task's worktree and in its `tasks/<id>/tmp`. A task that ran in the
  project folder itself (no git) has only the second: nothing is removed from my folders.
- **What**: a folder with a `pyvenv.cfg` that has nothing at its top but what a virtual
  environment has, and a `node_modules` next to a `package.json`. Links are not followed
  and not removed. Build results, caches and data stay, also when git ignores them:
  whether they can be made again, backlog cannot know.
- **Only what git ignores**: a folder with a tracked file, or a new one that is not
  ignored, stays. So does everything when git cannot tell.
- **Not** for a task in any other state: it goes on in the same worktree. A done task that
  runs again installs its packages again.
- What cannot be removed stays, the log of the service says so, and the task is still
  done. The tasks that were done before this was added are left as they are.

### Remove merged worktrees

The worktree of a merged task stays until I archive the task, and then the task leaves
the board. "Remove merged worktrees" in List (also in Cmd/Ctrl+K, and `claude-backlog
clean`) removes only the worktrees (`cleanup.py`). The branch, the task, its folder
`tasks/<id>/` with the logs and reports, and the sessions of Claude stay. It uses no
model, only git and the files. Nothing is removed without my OK.

- **The button** is there while a done task that is merged still has a worktree, in the
  project that the menu shows. It has no number: some of these worktrees may be kept, and
  checking each one is too slow for every refresh. The worktrees are checked when the
  dialog opens: it lists what goes, with the space it frees and a box for each
  one, and what is kept and why, both under the name of the project. A file with other
  hard links (the cache of uv) is not counted, since removing it frees nothing.
- **Kept** is the worktree of a task that is not done or archived, that is not merged
  (`conflicts.is_merged`; a squash merge is not recognized), or whose branch is gone; and
  one with something that is nowhere else:
  - unsaved work (`gitops.unsaved`);
  - files that git ignores, except the caches `__pycache__`, `.pytest_cache` and
    `.ruff_cache`, and installed packages as in "Installed packages";
  - commits that are only in its own history, the reflog of its HEAD. Those that are in the
    history of the branch stay there, for as long as git keeps them;
  - submodules, or a lock (`git worktree lock`).
  So is one that cannot be checked. There is no "remove anyway": Archive asks about that.
- **At the removal** everything is checked again, under the lock that a starting task
  takes for its worktree, and git removes it without `--force`, so it refuses too when
  there are changes. Each task is its own request (`POST /api/tasks/{id}/action`,
  `remove-worktree`): when one fails, the others go on and the message names it. The log
  of the service has each removal with the branch and its last commit.
- **The task** loses only `worktree`. Its attempts, its open questions and `updated_at`
  stay. Run again makes the worktree again from the branch.

### A deleted branch

A merged branch can be deleted, with `git branch -d` or with Delete the branch, and the
task still shows its commits, files and diff, and that it is merged. For this the task
keeps the commit its branch started from and the last one (`kept_base`, `kept_tip`).
Backlog keeps no refs or tags for them: the commits of a merged branch are in the base
branch.

- **As long as the branch exists, it is the truth**, and the recorded pair is not looked
  at. `conflicts.work` is the one place that chooses between the two.
- **It is recorded** after every attempt; before a merge from the board; before Delete
  the branch; and when the service reads the tips of the branches for an answer and one
  is not at the recorded commit (a commit or a merge by hand). It writes only what
  differs, and changes neither `updated_at` nor `revision`, so reading the board twice
  writes nothing and the page does not refresh because of it. A commit made by hand is
  not known when the branch is deleted before the board was read again.
- **When the service starts** it records the pair for every task whose branch still
  exists, also the finished and archived ones, in all projects. A repository that is
  missing or broken is left out. The log says how many tasks have their commits recorded,
  and how many have a branch that was not found.
- **Delete the branch** keeps the pair of a merged task and empties that of one that is
  not merged: the question before it says that those commits are lost. The project can be
  changed after it, and another repository empties the pair too.
- **Whether it is merged** is asked in the same way as with a branch: is the last commit
  in the base branch? `base_branch` stays after Delete the branch.
- **A new branch** begins with an empty history: the runner overwrites the pair when it
  makes the branch, so the old work is never shown as a part of the new one.
- **What needs a real branch** does not use the pair: Merge and its command, "Update with
  Claude", "Combine with Claude", the check for conflicts, "start after" and the files in
  `claude-backlog list -C`. A deleted branch is not "Not merged" on the board.

The panel says what became of the commits: they are in the base branch (or in the main
branch, see below); they are not in
it; there were none; they were not recorded, because the branch was deleted before the
service saw it; or they are not in git any more (after a squash or rebase merge git
removes them some time after the branch). When the repository cannot be read, it says
that instead.

### A deleted base branch

A task can have a feature branch as its base branch. When the feature branch is merged and deleted, there is nothing left to compare
with, and the task would say "Not merged" for ever. So when the base branch cannot be
found, "is it merged?" is asked of the main branch.

- **The main branch** is the local branch that the remote `origin` names as its default
  (`refs/remotes/origin/HEAD`), else `main`, else `master`. Without any of them the task
  stays "Not merged".
- `conflicts.merged_into` gives the name of the branch that has the work, and the panel
  names that one: "Merged into main."
- **Only this question** uses the main branch. When the work is not in it, the task is
  "Not merged", and nothing is offered against a branch that the task was not made for:
  Merge says that the base branch does not exist any more, and there is no check for
  conflicts with the main branch. `base_branch` is not changed, so when the branch is
  made again, it counts again.

### From done to merged

The question about a done task is only "can I merge this, and what first?". So the board
shows one state of its branch and not the parts of git behind it (`gitState` in `core.js`),
on the card, in the Inbox and at the top of "Branch" in the panel. The first that is true:

| State | When | What the panel offers |
|---|---|---|
| Merged into main | the last commit is in the base branch | the removals below |
| No commits | the branch has none of its own | |
| Included in 58 | its branch is in the branch of another done task with the same base branch | that task |
| Needs update | merging into the base branch would conflict | Update with Claude |
| Not merged | git cannot tell, or there is no base branch to merge into | the reason |
| Ready to merge | none of the above | Merge into main |

- "Ready to merge" is about the branch. When only my checkout is in the way (another
  branch, uncommitted changes), the state stays, and the panel says the reason.
- A conflict with another done task is not on the card. Either one can be merged first, and
  only then does the other need an update. "Merge check" in the panel still has it, with
  "Combine with Claude".
- Of a stack, the last done task is the one to merge; the others are "Included in" that
  one. A task that is not done, or has another base branch, includes nothing, so that no
  work is hidden behind it.
- The commits, where the branch started and the command to merge by hand are under
  "Details", closed at first.

**"To merge" in the Inbox** has these tasks of all projects, the ready ones first, then by
project, each with Merge or Update with Claude, its changes and its report. A stack is one
item that names the tasks that come along, as links. It is below what waits for an answer
and is not counted in the menu or the header. A task that also has a decision for me is
only there, until that is settled. There is no "Merge all": every merge has its own
confirmation, and after each one the others are checked again.

**Every removal is an action of its own, and its button names all that it removes.** Merge
only merges; its confirmation and its message say that the worktree and the branch stay.
"Remove merged worktrees" never removes a branch. After the merge the panel has what is
left, each on its own line with what goes and what stays:

| Button | Removes | Keeps |
|---|---|---|
| Remove the worktree | worktree | branch, task, reports |
| Delete the branch and the worktree | both | task, reports, the commits in main |
| Archive and remove the worktree | worktree; the task leaves the board | branch, task, reports |

Git cannot delete a branch that a worktree has checked out, so that button takes both.
Without a worktree the names are "Delete the branch" and "Archive". They are the same under
"More", in the Inbox and in List ("Archive and remove worktrees"). The checks for work that
is nowhere else ("After a task", "Remove merged worktrees") are not changed by this.

**Archive asks when the work is not merged**, and names the commits and the base branch: an
archived task is in no list of what is left to merge. It does not ask when the work is
included in a task on the board. For several tasks it is one question. The question is the
page's; the API archives without it.

**Left out**: a button "Delete merged branches" in List (merged branches that stay do no
harm, and one more button works against the aim), and the reports and changes of a whole
stack in one view. Both can come when they are missed.

### Deciding or asking

Every task has a mode for its decisions (`tasks.decision_mode`; empty: the setting of
the same name):

- **Decide itself** (`auto`, the default): the task takes the best decision, goes on,
  and reports it with the reason under "## Choices made". It leaves nothing for me to
  decide, even where the "When unsure" of its prompt says so. When a decision could
  delete data or cannot be undone, it takes the safe way and reports that.
- **Stop and ask me** (`ask`): for an important decision the task stops and waits for
  my answer, then goes on from where it was. Important is what cannot be undone, what
  has more than one reasonable option with visibly different results, and what "When
  unsure" explicitly leaves to me. The small ones it takes itself and reports.

The mode is about decisions, not permissions: a task works with the same rights in
both, and in both it changes only its own worktree, does not push and does not merge.
What only I can do (a password, a login, a service that is down) is no decision either:
the task does the rest and names it in the report under "## Only you can do", which
stays in Overview.

How a task asks:

1. It finishes the work that does not depend on the answer, then writes all its
   questions at once to `{task-dir}/QUESTIONS.json` and ends its turn, without a
   `SUMMARY.md`:

   ```json
   [{"question": "Keep the old export format?",
     "answers": ["Keep both formats", "Only the new one"],
     "recommended": 1,
     "why": "Two scripts in tools/ still read the old one."}]
   ```

   Every field is needed: 2 to 4 different answers, and `recommended` is the number of
   one of them, counted from 1.
2. nightshift ends with `0`. For a task that runs in this mode the runner reads the file
   before it looks for `SUMMARY.md`; a `SUMMARY.md` next to it is set aside, since the
   task is not done. The task goes On hold with the questions, the attempt is not
   counted, and its place is free for the next task. Tasks that start after this one go
   on waiting.
3. I answer in the panel or in the Inbox. Answers can be sent a few at a time; with the
   last one the task goes to the top of its priority group in the queue. Until then it
   cannot be queued. The answers of a stop can be changed until they are complete;
   after that, "Run again with a note" or a note says what I think now. Answering does
   not start an idle queue.
4. Before every attempt the runner writes all my answers so far to
   `{task-dir}/ANSWERS.md`, from the database. The preamble tells the task to read it
   when it goes on. So the prompt stays the same, and the attempt continues the session
   that asked ("Continuing the session"); nightshift needs no change for it. Where the
   session cannot be continued, the new one has `STATE.md` and `ANSWERS.md`.

A file that is empty, no valid JSON, incomplete or longer than 100 KB sends the task to
Needs attention, with the reason; the queue goes on. At the start of every attempt a
`QUESTIONS.json` that is there is set aside (renamed with the time, like an old
`SUMMARY.md`), so an earlier one cannot stop the task again. If the attempt ended in
another way than with `0` just after the file was written, the task goes on as after
any limit, and the preamble tells it to write the file again. In the other mode the
file means nothing. The texts are shown as plain text, never as HTML.

The mode can be changed while the task does not run; that changes the prompt, so the
next attempt starts a new session.

### The unattended preamble

Prepended to every prompt. `{...}` is filled in from the task; the git
lines are there only when the task runs in a worktree; without one, three
other rules stand in their place (only the project and the task folder, small
steps with checks, no commit, push or pull request). The line
about `{base_ref}` is there only when the branch started from the branch
of the task it starts after (`{base_ref}` is otherwise the base branch).
For a task with `merge_ref` (section 6, rule 5 of "Tasks on the same
project"), one more line follows it: "This task merges {merge_ref} into
{branch}: that one merge is allowed, and it is the task itself."


```
This is an unattended run. Nobody will answer questions or approve anything.

- Do not ask questions and do not wait for input. Make every decision
  yourself: take the best option, go on, and write it down in
  {task-dir}/STATE.md with the reason. Follow the task's "When unsure"
  section, if it has one, but where it leaves a choice to the user, choose
  what you would recommend. When a decision could delete data or cannot be
  undone, take the safe way.
- Read {task-dir}/STATE.md first if it exists. It records what earlier
  sessions did. Trust it and continue from where it says.
- The work may take several sessions: your context is compacted when it
  fills up, and the task is resumed after usage limits. Do not stop early
  or cut corners to finish within one session.
- Keep {task-dir}/STATE.md current: this session can be stopped at any time
  without warning, and the next one may know only what is written there.
  After each step and before every long operation (a build, a long test run,
  agents), record the exact progress: what is done, what is half done, and
  the next step. Chain this to a command of the step, such as its check or
  commit, or write it together with the start of the long operation; do not
  use a turn only for it.
- Near the top of {task-dir}/STATE.md keep the list of your steps; the board
  shows it to the user. Write it before you change anything else:

  ## Steps
  - [x] Design
  - [ ] Tests

  Use this heading and these marks exactly, one short step on each line: the
  task's milestones if it has them, otherwise your own plan of 2 to 8 steps.
  The last step is the final checks and the summary. Tick a step only when
  it is really done, untick it if it must be done again, and change the list
  when the plan changes. Never use a turn only for the list: write it
  together with your first notes, and chain each tick with && to the command
  that checks or commits the step. Later sessions go on with this list.
- You are working in a separate git worktree on the branch {branch}, started
  from {base_ref} at {base_commit}. It is a fresh checkout: install
  dependencies if the task needs them, and expect files that are not in git
  (for example .env) to be missing.
- Work in small steps. After each step, run the relevant checks and commit
  on {branch} with a clear message, so every commit leaves the project
  working. Do not push, do not switch or create branches, do not merge.
- Only change files inside this worktree and {task-dir}. Do not touch
  anything else, including the original project folder {project_dir}.
- {base_ref} is the branch of the task "{after_title}", which ran before
  this one and is not merged into {base_branch} yet. Its work is already in
  this worktree: build on it, and do not undo it.
- Do only what the task asks: no features, refactoring or configurability
  it does not ask for.
- Fix causes, not symptoms. Do not delete, skip or weaken tests or checks
  to make them pass, do not hard-code results for test inputs, and do not
  bypass git hooks. If a test or the task itself looks wrong, say so in
  SUMMARY.md instead of working around it.
- If something blocks part of the task (a missing credential, a service
  that is down), do the rest, and record what is blocked and why.
- Keep temporary files and helper scripts you make for yourself (downloads,
  scratch data, notes for later) in {task-dir}/tmp, not in the project, and
  tell any agents you start to do the same. Remove them when they are no
  longer needed.
- Do not look for or stop processes by the text of their command line
  (`pkill -f`, `pgrep -f`, `killall`): your own process carries this prompt
  on its command line, so you can find and stop yourself. Save the process
  id when you start something, and stop only that id.
- Do not end your turn while any agent you started is still running. Wait
  for all of them to finish.
- The user may leave you notes in {task-dir}/NOTES.md. Look there at the
  start and after each step (chain it to another command, not in a turn of
  its own); no such file means no notes. A note is newer than the task's text
  and counts more. Say in STATE.md what you did about it.
- Before you finish, check every completion criterion of the task (its
  "Done when" section, if it has one) and run the checks one last time.
- When the task is done, write {task-dir}/SUMMARY.md: what was done, and
  the checks you ran with their results. Do not write a
  section "Decisions for me". Only if something is left that the user alone
  can do (a password, a login, a service that is down), begin with a short
  section with exactly this heading:

  ## Only you can do
  One list item each: what to do, and what of the task waits for it.

  After what was done and the checks, always write a section with exactly
  this heading, in English also in a report in another language:

  ## Left open
  One list item each: what of the task is unfinished or not checked, and
  problems you found but did not fix that need action. If they are many and
  in a document, the most important ones and a link to it. Do not repeat
  what is under "Only you can do". "None" if there is nothing.

  End with a section with exactly this heading; the board shows it apart:

  ## Choices made
  What you decided yourself and the user may want to know, as a list, each
  with its reason; first where you took the safe way. Always write this
  heading, with "None" if there is nothing.

  In the same command, tick the finished steps in
  STATE.md; keep the list. Write SUMMARY.md only when the task is really
  finished; it is the signal that the task is complete.

The task:
```

In a task that may ask, it begins with this instead of the first two paragraphs:

```
This is an unattended run. Nobody will approve anything, and the user
answers questions only in the way described here.

- Make the small decisions yourself, following the task's "When unsure"
  section, if it has one, and write them down in {task-dir}/STATE.md with
  the reason. Stop and ask only for an important decision: one that cannot
  be undone, one with more than one reasonable option and visibly different
  results, or one that "When unsure" explicitly leaves to the user.
- To ask, first finish all the work that does not depend on the answer and
  bring STATE.md up to date. Then write all your questions at once to
  {task-dir}/QUESTIONS.json, do not write SUMMARY.md, and end your turn:

  [{"question": "Keep the old export format?",
    "answers": ["Keep both formats", "Only the new one"],
    "recommended": 1,
    "why": "Two scripts in tools/ still read the old one."}]

  Use exactly these fields, in valid JSON: 2 to 4 short, different answers,
  the number of the one you recommend, counted from 1, and why. Each
  question must be clear without anything else, because it is all the user
  sees. Questions are for decisions, not for permissions: the rules below
  hold whatever the answer is.
- The user's answers come in {task-dir}/ANSWERS.md, and then this session or
  a new one goes on. Read that file, if it exists, at the start and whenever
  you are told to continue. An answer is newer than the task's text and
  counts more; do not ask the same again. If you have asked something and
  its answer is not there, write QUESTIONS.json again and end your turn.
```

- `STATE.md` carries progress across attempts; nightshift's status file
  carries it across 5-hour windows within one attempt.
  It is written after each step and before a long operation, not when a limit
  is near: Claude does not see a limit coming, and Pause and Stop now end the
  session at once. So a stop loses at most the step it interrupts, also when
  the session cannot be continued.
- "Left open" is always there, so I know where to look for what is unfinished,
  not checked, or found and not fixed. The board does not read it: it is a part
  of the report in Overview, like "Only you can do".
- "Choices made" is how the board finds what goes to the Choices tab (section 3, "The
  task's Choices tab").
- A task that decides itself and has answers of mine, from when it could still ask,
  gets one more line: where they are, and that they hold.
- The list of steps is what the board shows as progress (section 5, "The list
  of steps"). "Never use a turn only for the list" matters: every turn reads
  the whole conversation again, so ticks in turns of their own would make a
  short task noticeably more expensive.

### The reminder of the steps

The rules above are at the start of the conversation, and the summary that takes its
place in a long task can lose them: a task whose context was compacted 18 times wrote
its notes to the end but ticked no step for hours. So Claude gets a short text
(`reminder.md` in the task's folder, `--reminder-file`) after every compaction, and each
time a session goes on, after a limit, a pause or a restart of the service: tick what is
really finished, leave open what is not sure, write the list when it is missing or from
earlier work, now, in the first command, together with the next work. A session that goes
on gets a message anyway, so this costs no turn. There the text is in that message: when
it came from a hook beside a bare "continue", a task read its list and ticked nothing. There is no reminder by time, and none in a fresh session,
which has the rule: a small task that is done in one session gets none. Neither does
Codex.

### Notes to a running task

I can write to a task while it runs (section 3, tab Log), and when I run a
finished or failed one again ("Run again with a note"). The board adds the text
with the time to `{task-dir}/NOTES.md`; the preamble tells every task to look
there at the start and after each step. So a note reaches the task when it
finishes the step it is at, for Claude and for Codex alike, and no session is
interrupted for it. The panel shows the notes, and "read" once the task opened
the file after the last one (its actions say so).

It is no question and no answer ("Deciding or asking"): a task never waits for a note. The other way,
writing into the running session itself, would need another way of running
Claude (`--input-format stream-json`), in which a session no longer ends by
itself; that is not worth it for something the task can read a few minutes
later.

## 7. Adding tasks

Writing a prompt that works without me is the hard part, so there are
three ways, from most to least help:

1. **`/backlog` in a Claude Code session.** When I am working with Claude
   and see a long job, I type `/backlog` (optionally with a hint). Claude
   writes a self-contained unattended prompt from the conversation and the
   project (goal, files, how to check the result, what not to touch), shows
   it with the proposed title, priority and folder, and on my OK runs
   `claude-backlog add`. It runs `claude-backlog list -C <project folder>`
   to see the tasks of the same repository that are not merged yet; when
   the new task builds on one of them, or will change the same files, it
   proposes `--after <id>` and says why. Before the
   proposal it runs `git -C <project folder> status --porcelain`; when the
   repository has uncommitted changes, the proposal says so and offers to
   commit them first, with the list of files and a proposed message. It
   commits only after my OK, and never as part of the task's prompt. The
   skill ships with the tool and is installed by `claude-backlog install`. It names
   the author of the prompt: `--written-by` with the exact model ID of the agent, or
   "claude" or "codex" when the agent does not know it, and `--written-effort` with
   `$CLAUDE_EFFORT`, which Claude Code sets.
2. **The board's form** (section 3): a description in my own words, and
   Claude writes the prompt in the background.
3. **CLI**: `claude-backlog add -C ~/projects/acme-app -p high "prompt"`,
   `add task.md`, or `add -` to read the prompt from stdin. When the
   project's repository has uncommitted changes, `add` prints a one-line
   note on stderr (they are not part of the task's starting point); the
   task is still added and the exit code does not change.

## 8. Results

- The Done column with "new" marks, the Inbox, and the task's panel with
  `SUMMARY.md` and the branch diff, are the "when I am back" view.
- Each run of the queue that ran a task also writes
  `reports/YYYY-MM-DD-HHMMSS.md`: why it stopped, a table of tasks (result, exit
  code, time, what it spent of the week, commits, log), for each finished task
  the first lines of its `SUMMARY.md`, and what is still in the queue.
  `claude-backlog report` prints the latest one.
- A desktop notification (`notify-send`) when the queue stops.

### Messages on the phone

The board can send a message to my phone through [ntfy](https://ntfy.sh): an app that
shows what is posted to a topic. It is off until I set the address of a topic
(`push_url`, for example `https://ntfy.sh/<a long random name>`, or a server of my own).
What the messages are about is a list that I choose from (`push_events`):

| Event | When | Default |
|---|---|---|
| `done` | a task is finished | on |
| `attention` | a task needs attention, with the short note why | on |
| `asked` | a task stopped to ask me something | on |
| `waits` | a running task begins to wait for a limit (5 hours, the week, a ceiling), or an attempt ends at one and the task is back in the queue; with the time it goes on, when that is known | on |
| `resumed` | a task goes on: after such a wait, or with a new attempt at unfinished work | on |
| `started` | the first attempt at a task starts | off |
| `window_near` | the usage of the 5 hours comes near the point where the tasks stop: `window_near_points` before it (default 10, from 1 to 50) | on |
| `window` | the usage of the 5 hours reaches the point where the tasks stop: what is kept for me, less the margin | on |
| `week_near` | the same for the week, also Codex's: `week_near_points` before it (default 5) | on |
| `week` | the same as `window` for the week, also Codex's | on |
| `stopped` | the queue stops (what the desktop shows) | on |
| `usage` | the weekly usage could not be read and is tried again (what the desktop shows) | on |

- What I do on the board myself (move, hold, pause, stop, archive) sends nothing. Neither
  does a task that waits for the clock of the 5 hours: no limit is reached then.
- A wait is told once. Between two waits nightshift only looks at the usage again; the
  task goes on when a session starts. Waits for the usage service itself are not told.
- `window` and `week` compare each reading of the usage with the one before. Only a rise
  over the line is told, by the tasks or by me: not a line that I moved, and not what was
  over it when the service started. Once for each window or week, and again when the line
  has gone up since (each day, on automatic) and is reached too. While no task runs and the
  board is closed, the usage is read every 20 minutes, so the message can be that late.
- `window_near` and `week_near` follow the same rules, for the point before
  that line that Settings gives. The defaults are 10 and 5 points: in the runs measured in December 2026 a task used about 47 points of the 5
  hours and 4 of the week in an hour of work, so that is about a quarter of an hour and
  over an hour before the stop. They are told again only when that point has gone up by at
  least 2.5, since Codex's line rises all the time. A reading that passes
  both points sends one message, that the line is reached.
- A message has the task's title, the event and the short note: never a prompt, the text
  of a question, a file or a diff. With a Tailscale login set, a tap opens the task on the
  board, so the server also sees the board's address in my tailnet.
- The address works like a password, since who knows it can read the messages. It is in no
  log and no error message. A user name in it is refused; `?auth=` may carry a token.
- The messages are sent by a thread of their own, with a time limit and two more tries when
  the server cannot be reached. An error is only logged; it never changes a task or holds
  up the queue. Redirects are not followed, because the message would be lost on the way.
- **Set up** in Settings makes the topic: a long random name on ntfy.sh, saved at once. It
  is a button and not the default, because from then on titles go through that server.
  Then Settings shows the name, a link and a QR code: `ntfy://<server>/<topic>`, which opens
  the app on Android and subscribes. They leave out a token of the address. **New name**
  makes another one, on the same server, for when the name is known to others.
- "Send a test" in Settings sends an example, which looks like a real one, to the address
  in the field, saved or not, and says what went wrong.

## 9. CLI

```
claude-backlog serve [--port N]      run the service in the foreground (what the unit runs)
claude-backlog install [--phone] | uninstall
                                     systemd user unit, /backlog skill, desktop launcher;
                                     --phone also sets up tailscale serve
claude-backlog open                  open the board in the browser
claude-backlog add [-C DIR] [-p high|normal|low] [-t TITLE] [--hold] [--after ID]
                   [-m MODEL] [-e EFFORT] [-w N] [-b PCT] [--agent claude|codex|either]
                   [--use-leftover | --no-use-leftover] [--resume-session yes|no]
                   [--decisions auto|ask] [--written-by MODEL] [--written-effort LEVEL]
                   PROMPT | FILE | -
claude-backlog list [-a] [-C DIR]    the queue in run order, plus running and attention;
                                     -a adds done and archived; -C DIR shows the tasks of
                                     that repository that are not merged yet
claude-backlog go [--until HH:MM]    same as Run now; ends with 1 when the queue does not run
claude-backlog stop [--now]          stop after the running tasks, or now
claude-backlog pause ID              stop one running task now and put it on hold
claude-backlog resume ID             back to the top of its priority; starts the queue if idle
claude-backlog clean [-C DIR] [-y]   the worktrees of merged tasks: what would be removed, and
                                     what is kept and why; -y removes them
claude-backlog export ID             write the task as a task file
claude-backlog report                print the latest run report
claude-backlog template              print the prompt template (the /backlog skill follows it)
```

`--written-by` and `--written-effort` say which model wrote the prompt (section 5, "Who
wrote the prompt"). Both are optional, and an empty value is like none.

`pause`, `resume` and `export` take the task's id or only its number, which is unique
over all projects (`claude-backlog pause 141`). The command line looks up the id in the
database before it asks the service; the API takes only ids. A number has to match as a
whole, and with an unknown one the command says so and ends with 2.

`go`, `stop`, `pause`, `resume` and `clean` use the API of the service that runs on the same
data folder, and `open` opens its page (section 2, "One service for each data
folder"); without one they say so and do nothing. The other commands use the database
directly, whether the service runs or not.

## 10. Stack

- Python 3.10+, uv. claude-nightshift is a package of the same uv
  workspace (`nightshift/`, section 2) and a normal dependency of
  backlog, so installing backlog installs it too.
- Starlette + uvicorn for the web server, sqlite3 from the standard library.
- Front end: one HTML page with plain JavaScript and CSS, no build step and no
  library. The scripts are split by view (`static/*.js`); the two typefaces are
  files in `static/fonts`, with their licences. Live updates through Server-Sent
  Events.
- Tests: the runner with a fake nightshift script that exits with each code
  and a throwaway git repository; API tests; the presence watcher with
  fake D-Bus answers. A contract test checks that the real nightshift
  accepts every option the runner passes and reports the protocol
  backlog expects, so the fake cannot drift from it. One `pytest` at the
  root runs the tests of both packages. No test needs Claude, a Claude login, a desktop or
  systemd, so they run in CI.

### The live demo

`demo/` builds a copy of the board that runs in any browser without the service,
as static files for GitHub Pages (section 12): sample tasks that a visitor can
click through before installing anything.

- **The real page.** `demo/build.py` takes the files of `static/` as they are,
  makes their links relative, so that they work under a sub-path, and puts
  `demo/mock.js` in front of them. A change of the board reaches the demo with
  the next build. `demo/` is not a part of the installed package, and nothing in
  the package knows of it.
- **The mock** replaces `fetch` for `/api/`, `EventSource` and `localStorage`. It
  sends nothing anywhere. Of what the page remembers only the theme is kept, under
  a name of its own; everything else begins anew with a reload.
- **The sample data comes from the real API.** `demo/sample.py` makes throwaway
  repositories and a data folder with invented tasks, in a temporary home folder,
  and saves the answers of the app of section 10 to the page's requests. So their
  shape is that of the server. It never looks at the builder's own data, settings
  or programs. Its clock stands still, so the same sources give the same demo.
- **Every task is saved in three states**: as the demo begins, finished, and
  merged. When a task runs in the demo, the mock goes from the first to the second:
  it ticks the steps, shows the actions one after the other and raises the usage.
  Nothing is made up in the browser except for a task that the visitor adds.
- **Times** are moved by the time between the build and the visit, so the demo
  never looks old. The simulation stands still while the page is hidden.
- **The rules of the mock** are a small part of those of the service: the order of
  the queue, "Parallel tasks", "Start after", the two limits, the clock of the 5 hours,
  Run now, Stop, Pause and the questions. What it leaves out: whether two tasks change the same files, and
  the statistics, which stay as they were built.
- **What has no meaning there** (the folders of the computer, a commit, the phone)
  answers with a sentence that says so, in the place where the page shows errors.
- **A note** in a corner says that it is a demo and links to the install section. It
  is added by the build only.

A test builds the demo, compares the routes that the page asks for with those that the
mock answers, and runs the page's scripts on the mock with node. A workflow builds it
and publishes it on GitHub Pages when the page or the demo changes on `main`.

## 11. Phases

**Phase 1** is the first version that can really be used: everything below,
built in this order. It is implemented; what came after it is in section 14.

1. Database, task model, CLI `add` / `list` / `export`.
2. Runner: worktree and branch, prompt builder, task folder, nightshift
   call, exit code mapping, attempts, recovery, `systemd-inhibit`.
3. nightshift: `--usage-json`, `--status-file`.
4. Service: API, Run now, Stop, presence watcher (away and back).
5. Board: columns, drag and drop, new task form (with the prompt drafted
   in the background from a project pack), the task's panel with diff and
   live log, usage bar, settings, phone layout.
6. Phone access: second port with the Tailscale login check,
   `install --phone`, QR code.
7. Report file and desktop notification.
8. `install`: systemd unit, `/backlog` skill, launcher.
9. One real run with several tasks while I am away, to check the away
   start, the stop when I come back, deferral, worktrees and inhibit.

**Phase 2** (later, only if wanted): a "check this prompt" button. A merge button on the
board and messages on the phone were on this list too; they exist since (section 6,
"After a task", and section 8, "Messages on the phone").

## 12. Open source

The project is written from the start to be published on GitHub and used
by others.

- **License**: MIT, like nightshift.
- **Install**: `uv tool install git+https://github.com/SciScend/claude-backlog`
  (it brings the nightshift of the same commit), then `claude-backlog
  install`. A PyPI release would publish both packages from this repository.
- **Requirements**, stated in the README: Linux with systemd, Claude Code
  installed and logged in (the user's own subscription), git, Python 3.10+.
  Tailscale only for phone access.
- **Nothing personal in the repository**: no paths, names or settings from
  the author's machine in code, defaults, tests or examples. Everything
  machine-specific is a setting with a neutral default. The hand-made run
  that led to this design (the author's scripts, with the author's paths)
  is kept out of the repository.
- **Safety first in the README**: a short, visible section on what
  `--dangerously-skip-permissions` means, why tasks run in a separate
  worktree, why the board listens only on localhost, and why phone access
  goes through Tailscale and never through Funnel or an open port.
- **English** for the UI, docs, code and commit messages; there is a user guide and
  a tutorial in Bulgarian besides. The UI texts stand in the page and its scripts;
  there are no translations of them.
- **No telemetry.** The tool talks only to Claude Code (through
  nightshift) and to the local machine, and to the ntfy server if I set one (section 8).
- **A live demo** of the board on GitHub Pages, linked from the README (section 10,
  "The live demo"): the real page with sample tasks, without an install.
- **Repository files**: README with screenshots, CHANGELOG, CONTRIBUTING (how to run
  the tests, how to add a presence detector, how to report a security problem).
  Not there yet: a short GIF of the board and issue templates.
- **CI**: GitHub Actions running pytest and ruff on Python 3.10-3.13, for
  both packages; nightshift's tests also on macOS.
- **Versioning**: semantic versions; the database has a schema version and
  migrations from the first release on, so updates never lose a backlog.

## 13. Out of scope

- Starting the queue at set times (timers, run windows).
- Running tasks on more than one machine.
- Usage or budget logic of its own (nightshift's job).
- Dependencies between tasks beyond "start after one other task"
  (section 6, "Tasks on the same project").
- Pushing, opening pull requests, merging automatically.
- macOS and Windows in the first version. The platform-specific parts
  (service, keeping awake, away detection) sit behind three small
  interfaces, so a macOS port (launchd, `caffeinate`, `ioreg` idle time)
  can be added later, also by contributors.

## 14. Decisions and open questions

Decided in review (2026-10-18):

1. **Exit 0 without `SUMMARY.md`**: the task needs attention, so a person
   looks at it. No automatic retry.
2. **Unreadable usage**: nightshift gets its own exit code (`5`), and
   backlog stops the queue on it. (Changed 2026-12-01: a short network
   outage stopped an overnight run, so nightshift waits up to an hour and
   backlog pauses 30 minutes, 3 times, before the queue stops.)
3. **Windows per attempt**: default 2, so one big task cannot take the
   whole run while others wait; it can be raised per task. (Replaced by
   item 18: one limit for the whole task, and no turns.)
4. **GitHub owner**: the SciScend organization, where claude-nightshift
   was published first. The git identity for this folder follows from
   that.
5. **Name**: `claude-backlog`. It says plainly what the tool is. The
   README says it is unofficial and not affiliated with Anthropic.
6. **Tasks on the same project**: independent branches by default, "start
   after" for tasks that build on each other, and a merge check on the
   board; backlog still never merges on its own (section 6).
7. **Overlapping tasks** (after a run where four tasks on one project
   came back with branches that conflicted with each other): a hint
   before a task starts when its prompt names files another unmerged
   task changes, and follow-up tasks that resolve a conflict ("Update
   with Claude", "Combine with Claude") in a branch of their own, so the
   branch to merge is reviewed like any other. Chaining every task on a
   project by default was rejected: one failed task would hold up the
   rest, and no branch could be merged on its own.
8. **Several tasks at once** (2026-10-19): a "Parallel tasks" setting,
   default 1. Each attempt has a budget in weekly percent, "auto" by
   default (what is left below the threshold, split evenly between the
   slots), which can be set per task. nightshift measures and enforces it
   through a shared ledger (`--run-id`, `--spend`), since usage and budget
   logic is nightshift's. Tasks of the same git repository may run
   together, each in its own worktree; tasks in the same non-git folder
   may not.
    (No longer so: the budget "auto" of an attempt (item 11), and that
    tasks of one repository run together freely (item 20).)
9. **The weekly reset** (2026-10-19): the threshold is a share of the
   current week, so a queue running at the weekly reset would go on into
   the new week. By default a queue stays in the week it started in:
   every attempt gets nightshift's `--week-of` with the queue's start
   time and stops with exit 6 after the reset, before its next session.
   A session that is running at the reset is not stopped; that can be
   added in nightshift later.
    (No longer so: a queue stays in its week (item 11).)
10. **Into the next week** (2026-11-24): a queue may go on into the next
    week with a limit of its own (`next_week_threshold`, nightshift's
    `--next-threshold`). Reaching this week's threshold then waits for the
    weekly reset instead of stopping the queue. The limit belongs to the
    running queue, not to the calendar week; a per-week limit would also
    cover queues started later in that week and can be added if needed.
    A task can have a next-week threshold of its own, and the board header
    shows the next week's limit, which can be changed from there.
    (No longer so: the limit for the next week (item 11).)
11. **Budgets** (2026-12-01) replace items 8 to 10 (section 4,
    "Ceilings and budgets"): a weekly budget per task over all its attempts, "keep
    for me" that releases my unused share gradually, and "never above"
    as a hard ceiling (defaults 15%, 50%, 95%). A task may use what I
    leave unused only when I allow it (default off); the queue order
    decides which task gets released usage first. A task whose budget is
    spent rests (nightshift exit 7) instead of holding up the queue.
    Changes reach a running task through a limits file. Reasons: a task
    started early in the week with a low threshold slept until the reset
    while most of the week went unused; the next-week threshold and the
    per-attempt budget were easy to confuse; a changed threshold did not
    reach the running task.
    (Changed since: "never above", the defaults and how the kept part is
    released (items 15, 16, 19 and 29).)
12. **The 5-hour window limit** (2026-12-01): a limit per task on the
    5-hour window's usage (default 100, none), so a task leaves part of
    each window for me and goes on in the next one (section 4,
    "Ceilings and budgets"; nightshift `--window-threshold`). It is a ceiling on the
    window's whole usage rather than the task's own share: that keeps
    what is left for me whatever I spent, needs no estimate, and holds
    for parallel tasks together. Windows per attempt stays, as the
    length of a task's turn and what counts its attempts, not as a
    spending limit.
    (Replaced by item 15: there is no 5-hour limit for each task.)
13. **One repository with nightshift** (2026-12-05): almost every backlog
    feature since the first release needed a nightshift change as well,
    and the two repositories made each one a sequence: change, test and
    push nightshift first, then backlog, with code in backlog for an
    older nightshift, a second editable install to keep in step, and a
    board that broke (exit 2, unknown options) whenever an update
    fetched a nightshift without the new options. The board also read
    waits and failed resumes out of nightshift's log text, so rewording a
    log message broke the board without a failing test. Now nightshift
    lives under `nightshift/` as a uv workspace member, the board reads a
    JSONL events file instead of the log, and `--capabilities` gives a
    protocol number instead of searching `--help` for option names
    (section 2). The separate process stays. Merging nightshift into
    backlog as a module was rejected: it is useful on its own, and its
    boundary keeps both sides simple. Moving the budget logic (reserve,
    shared ledger, task keys) into backlog was not done either: it is
    usage logic, and keeping it in one place was the point of the split.
    The old SciScend/claude-nightshift repository is archived (read-only)
    with a README that points here; its CI badge and workflow were
    removed first, so it does not show a run that never started.
14. **Other agents** (2026-12-12): a task can be done by Codex instead
    of Claude, or by either (section 15). nightshift gets an agent
    adapter (`--agent`) and reads Codex usage with cclimits; each agent
    has its own weekly pool, settings and ledger. Backlog only records
    the task's agent and, for an `either` task, moves it to the other
    agent on exit `3`, `5` or `7`; it still judges no usage itself.
15. **Guaranteed ceilings** (2026-12-22): the same two rules for the
    5-hour window and the week, a common ceiling and a budget per task
    (section 4, "Ceilings and budgets"), replace items 11 and 12 where
    they differ. "Never above" and what is kept for me now stop running
    tasks too; before, one could work on for hours past them. The 5-hour
    limit was a ceiling per task that any task could raise, and is now
    one ceiling for all (default 80), with an optional budget per task
    that frees the task's slot. The defaults are 90% for the week and "use
    what I leave unused" on. The hidden 8-point reserve before a start is
    gone, now that a session can be stopped; 2 points of room are enough.
    Rejected: sizes (more room / normal / less room) and a separate fuse
    of 25%, as the budget does the same; counting by tokens, as nothing
    converts them to percent reliably; reading the usage more often than
    every two minutes, as Anthropic refuses it (since then every 90 seconds, asked
    of Claude Code itself: section 15, "Reading Claude's usage").
    (Changed since: a task has no 5-hour budget, and the week no "never
    above" of 90% (items 16 and 19).)
16. **The weekly budget is a safety net; no 5-hour budget of a task**
    (2026-12-22), replacing what item 15 says of budgets. Backlog should
    help get as much as possible out of the usage, so a task normally works
    until it is finished or a common ceiling stops it. A 5-hour budget
    mostly added stops, after each of which the session's whole
    conversation is read again, and made the board harder to understand:
    each task showed a line "5 hours 0%", and it was not clear whether the
    field was for one task or for all. It is gone from backlog; nightshift
    keeps `--window-budget` and exit `8` for use without backlog, so the
    protocol stays the same. The default weekly budget is 25% instead of
    15%, generous enough to stop only a task that goes round in circles. What a
    task used is shown with a tilde, because it is an estimate (section 4,
    "Ceilings and budgets").
17. **The marks on the usage bars can be dragged** (2026-12-22). Before,
    a mark was only a sign, and the 5-hour ceiling was changed only in
    Settings. Now a mark is a handle for its common ceiling (section 3,
    "The menu"). A lower ceiling can stop a running session, so a drag only
    proposes a value, and Save confirms it. "Keep for me", the margins and
    Codex's limits have no handle.
    (Changed since: "never above" and its handle are gone (item 19), and
    "keep for me" has a handle (item 27).)
18. **One limit for a task's length** (2026-12-22), replacing "windows per
    attempt" (default 2) and a number of attempts (default 3) of item 3 and
    the turn that items 3 and 12 describe. The two could not be told apart,
    and I run one task at a time to use as much of my usage as possible.
    "Max 5-hour windows" is the total for the task (section 4, "How long a
    task may work"), 6 by default, as much as before. Giving other tasks a
    turn after some windows is dropped on purpose. nightshift counts, since
    it sees the windows, and only the fair ones: before, a task that started
    shortly before the limit was charged a whole window for a small part of
    one.
19. **Only "keep for me" for the week** (2026-12-23), replacing the weekly
    "never above" of items 11 and 15 and its handle of item 17, for Claude
    and for Codex. The tasks stopped at "never above" less what is kept, and
    two numbers that are subtracted from each other confused: with 60% and
    50% the tasks stopped at about 15%, which nobody expects from either.
    The tasks are there to use what I will not use, and "keep for me", which
    shrinks towards the reset by itself, already says that. So the line is
    `100 - kept`. The margins and the 2 points to start stay, and so does the
    5-hour ceiling. The mark on the week's bar is no longer a setting: it
    shows where the tasks stop now. Saved values of the old setting have no
    effect and are not turned into another one, since no value of "keep for
    me" means the same. nightshift keeps `--threshold` for use on its own, so
    the protocol stays the same.
    (Changed since: what is kept no longer shrinks evenly (item 29).)
20. **Run now starts at once; tasks of one repository run together with
    care** (2026-12-23). A long task can hold the only slot for hours, and
    Run now on a second one only put it first in line. Now it starts next to
    the running tasks, at most 2 above "Parallel tasks": a fixed number, not
    a setting, since more tasks only fill the same 5-hour window faster. The
    queue itself still never goes above the setting. Nothing can break in
    the base branch, as each task has its own branch and I merge, but every
    merge conflict costs another task or my time. So the files that rule 4
    of section 6 already found for the hint now also decide what runs
    together: the queue leaves a task out, Run now asks. "Unknown" counts as
    an overlap for the queue, because a wait costs less than a conflict.
    This replaces what item 8 says of tasks of the same repository.
    Rejected: starting extra tasks automatically, and forecasts of how long
    the window lasts.
    (No forecasts is no longer a rule for everything: item 23 has one, for
    information only.)
21. **A history first, before any rule for extra tasks** (2026-12-23). Item
    20 rejected starting tasks automatically and forecasts, because nothing
    says how often usage is lost at a reset or how much a task uses. Now that
    is recorded (section 5, "The history of the usage"), with no effect on
    the queue or the board. A rule can be judged against it later.
22. **A rule for extra tasks that only logs** (2026-12-23). Item 20 rejected
    starting tasks automatically. Whether that is worth building is measured
    first: the rule is evaluated and logged for about 4 weeks (section 5,
    "Extra tasks near the end of a window", with the numbers to decide by).
    There is no setting to switch it on.
23. **A Usage tab for a task, with a forecast for information** (2026-12-23).
    What a task may use and what it used was spread over Overview (the budget,
    the attempts), Prompt (the windows) and the log, so "is this a
    lot?" had no answer in one place. Now each of these facts stands only in
    the task's Usage tab (section 3), and what other tabs need of them is a
    link. The cards stay as they are: fuller cards are harder to scan. Item 20
    rejected forecasts for deciding what to start; this one decides nothing
    (section 5, "The forecast"). It is a range and not one number, because
    tasks differ by a factor of several, and it is kept from the first start,
    since a forecast made afterwards would always look good.
    (The limits of a task are no longer in the tab Usage (item 28).)
24. **Progress in steps, from the task's own notes** (2026-12-23). The card of
    a running task said how long it had worked, not how far it was; for that I
    had to open it and read the notes. Now every task keeps one list of steps in
    `STATE.md`, and the card and Overview show it (sections 3 and 5). It is in
    the notes and not in a second file, because the task needs the list there
    anyway and two copies would differ. There is no time left and no percentage:
    how long similar tasks take differs too much for an honest estimate, and
    steps are not equally long. The rule is only text to a model, so the board
    looks from outside whether the list is kept and says so in Overview; it does
    not remind the task, which would cost tokens.
25. **Questions apart from choices, in a tab of their own** (2026-12-23). The
    card said "4 decisions for you", but they were the last section of a long
    report, and most were choices the task had already made and only reported.
    A number that is mostly not for me teaches me to ignore it. Now a task
    writes two sections, and only open questions count (section 3, "The task's
    Choices tab"). "Choices made" is always written, since the board needs a
    sure sign of the new kind; the older reports have both kinds mixed, which no
    rule can separate, so they stay as they were. A question is known by its
    text, not by its place, because Run again writes a new report. Answering on
    the board, making a task from a question and a list of the questions of all
    tasks are left out: first it has to show that tasks keep the two apart.
    (The list came with item 26: the Inbox.)
    ("Decisions for me" was replaced by item 30.)
26. **A new design, from a prototype** (2026-12-23). The board had grown one
    line at a time: everything was in one header and one page. The prototype in
    `docs/proposals` has a menu with views, and a look that is easier to read;
    the board now follows it (section 3). What it has for approving actions,
    plans and pull requests is left out, since a task here never waits for
    an approval; `docs/proposals/redesign.md` goes through it part by part. Three
    things were added because the views needed them: a colour for each active
    project, the actions of a task as events of nightshift, and notes to a
    running task. The colour is on the head of the card and not on the whole
    card or its edge: a tinted card would drown the tones that say what state it
    is in, and an edge is too thin to group five columns at a look. The service
    gives the colours, not a hash of the name: with a hash, two of five projects
    get the same hue too often.
    (Item 31 replaced that only an active project has a color.)
27. **"Keep for me" has a handle, and what is kept now has stripes**
    (2026-12-23), replacing what items 17 and 19 say about the week's mark. The
    thin line where the tasks stop looked like the handle above it but could not
    be moved. Now the week's bar has a handle for its one common setting, "keep
    for me", which works as the 5-hour one, and what is kept at the moment is a
    striped zone at the end of the bar (section 3, "The menu"). The handle is at
    the setting and not at the edge of what is kept: that edge moves by itself,
    and a handle has to stay where it was put. How the kept part is worked out
    does not change, no weekly "never above" comes back, and the margins and
    Codex's limits still have no handle.
    (Changed since: the handle is at the edge of what is kept (item 29).)
28. **A Settings tab for a task, and "Default" says what it is** (2026-12-23).
    The settings of a task stood below its long prompt, where nothing said that
    they were there, and its three limits in the Usage tab. Now they are in one
    tab, Prompt has only the prompt, and Usage only figures (section 3, "The
    task's panel"). The head of the panel left out what was not set, so one task
    showed a model and another did not; now both values are always there ("Model
    and effort"). Claude Code's own settings are read for that, and where they do
    not settle the value the board says "Default" and does not guess.
29. **"Keep for me" follows a daily plan, or a value set by hand** (2026-12-23),
    replacing the rule of items 11, 15 and 19 and what item 27 says about the place of
    the handle. "Keep for me 20%, ~10% left", with the handle and the stripes at
    different places, could not be understood, and what I spent was taken off what
    was kept, so the tasks could use up the week in its first days. Now one number
    is shown, and it is the one that is kept (section 4, "Keep for me"): the handle,
    the stripes and the text are all it. A share that shrinks evenly was replaced
    by steps of a day, because a day can be checked by eye. Changing the value turns
    the plan off until the reset, since a number that I set and that then moves
    would again not be what I set. The saved permanent share is dropped and not
    turned into a value set by hand: everybody starts on automatic. "Use what I
    leave unused" relied on the released part of that share, so now it means the
    room below the line. How the use is split between me and the tasks no longer
    decides anything for Claude, so the menu does not show it. Codex keeps the old
    rule for now.
30. **A task decides itself, or stops and asks** (2026-12-23), replacing the questions
    of item 25. "Decisions for me" asked for an answer and had no place for one: "Mark
    as settled" told the task nothing. Whether I want to be asked depends on the task, so
    it is a mode of the task (section 6, "Deciding or asking"). The default is to decide,
    because a queue that works while I am away should not stand still for a question. A
    task that asks ends its attempt instead of waiting inside its session: a waiting
    session would hold its place in the queue. The answers are in a file and not in the
    prompt, because another prompt would start a new session. The questions use the list
    that the draft's questions have, with the same rule that a task with an open one
    cannot be queued.
31. **Every project has a colour, also a finished one** (2026-12-23), replacing the
    rule of item 26 that only an active project has one. A grey square and name looked
    disabled, and a project could no longer be known by its colour in List, Statistics
    and the menu once its work was done. The calm of Done comes from the grey heads of
    finished cards alone. A finished project keeps its colour and does not give it
    back, so that nothing changes while I am not working on it; the price is that a
    finished and an active project may share one when there are more than fourteen.
    "Active" and "Idle" in the menu go by the number of unfinished tasks.
32. **An interrupted attempt ends when it was last seen to work** (2026-12-24),
    replacing the time of the restart. That was chosen because the real end is not
    known, but `activity` knows it to about 30 seconds, and after three days with the
    computer off the cost counted on the wrong day.
33. **The data folder is only for me** (2026-12-24): mode 0700, also for one that
    exists already. Other users of the computer could read the prompts, the logs and
    the worktrees. The local port still asks for no login (section 3, "Access").
34. **The colour of a usage bar is its percentage** (2026-12-24), from green over amber
    to red at 100% of the limit, the same scale for both bars. Before, a bar was green
    until 85% of the place where the tasks stop, then amber, and red from there. That
    place is already shown by the handle and the stripes, and with an automatic
    "Keep for me" it moves every day, so one percentage had different colours. The
    segments of "Parallel tasks" lost their terracotta, which drew the eye before the
    limits did.
35. **A moved handle saves by itself** (2026-12-24), replacing "Save confirms it" of
    items 17 and 27. A limit has to change with one movement. The reason for the
    confirmation, that a lower ceiling can stop a running session, weighs less: such a
    task goes on later with the same session, and Escape during the drag takes the move
    back. A handle left where it was saves nothing, because a save of "keep for me"
    would turn its automatic value into one set by hand.
36. **A reset before its time is believed the second time** (2026-12-26). After I reset
    my usage early, the board showed 89% instead of 17% for most of a day and the tasks
    waited, because a lower figure with the same reset time was taken for a wrong one.
    Taking every lower figure would have been simpler, but one wrong figure could then
    let the tasks spend my week while I sleep, which is worse than a wait. For the same
    reason a session no longer goes on without a fresh figure when the last one was far
    from the ceilings (section 4, "When there is no figure").
37. **"Parallel tasks" in the menu is a number with two buttons** (2026-12-26), not
    segments. The segments looked like one more usage bar, also in grey (item 34), and
    the number could be changed only in Settings. A row of buttons 1, 2, 3, 4 would need
    one click for every change, but it has a fixed top and looks like the segments. The
    save waits for a second, because a higher number starts a task at once.
38. **A change in the menu is confirmed next to its control** (2026-12-26), in a
    balloon, for successes and errors. The messages at the bottom right are at the
    other end of the screen from the menu, so I had to look away from what I had just
    changed. A permanent line for it would crowd the menu. The field that "Keep for me"
    opened is gone: the handle and Settings change the same value, and a third way
    needed a Save button that nothing else in the menu has (item 35).
39. **One heading for what is left open** (2026-12-26). The preamble asked only for
    "problems left open", so every task made up its own heading ("Problems left open",
    "Not checked", "Open") or none, and I did not know where to look. Now every report
    has "## Left open", with "None" when there is nothing. Problems that a task found
    but did not fix belong there too: under the findings they did not look like work
    that is left. Older reports stay as they are.
40. **A done task does not keep its installed packages** (2026-12-27). 47 worktrees took
    16 GB, nearly all of it `.venv` and `node_modules`. Archiving done tasks on its own
    would free the same, but it would take tasks off the board that I have not reviewed
    or merged. Only packages, and not all that git ignores: that can be data.
41. **The next task waits for the clock of the 5 hours** (2026-12-27). The queue used 83%
    of a window in a third of its time, while I worked in it too. A lower ceiling would
    only move the problem: what is left would still be used up early, and less of the
    window would be used in all. Holding only the start keeps the rule simple and
    interrupts nobody's work. Rejected: pausing running tasks to keep pace (each pause
    makes a session read its conversation again), hours of sleep, a forecast of the next
    task, and settings for the constants. Under 20% nothing is held, so that a new window
    does not begin with a wait. A value set by hand has no end, unlike the week's: I set
    it for a night of work, and the resets come in the night. Everybody starts on
    automatic, also who had saved a ceiling.
42. **"Keep for me" on the 5 hours too, and the clock on both bars** (2026-12-27).
    "Never above 80%" and "keep for me 20%" are the same rule, so two wordings and two
    looks suggested a difference that does not exist; "never above" also promised too
    much, since my own use can pass it. Only the page changed: the setting, nightshift
    and the contract keep the ceiling. What still differs is said in the tooltips: a value
    set by hand ends at the weekly reset, but not at that of the 5 hours. The clock mark
    stays when the value is set by hand, as information.

43. **A new task starts from the main branch** (2027-01-01), not from the branch that is
    checked out. That was easy to miss, and the task was then also merged into that
    branch. Of 141 tasks, 11 had such a base. Another base is now a choice, and the form
    and `add` say when another branch is checked out. A task that starts after another one
    takes its base, because a stack with two bases cannot be merged in one step.
44. **One state from done to merged, and removals that say what they are** (2027-01-01;
    section 6, "From done to merged"). Bases, stacks, conflicts between pairs of tasks and
    worktrees were all on the board, when the question is what to merge. 17 done tasks in
    12 repositories were forgotten there, and "Archive" removed the worktree without
    saying so. Rejected: working on the main branch directly (work that nobody reviewed,
    next to my own changes); one branch for all tasks of a project (no task can be
    dropped, and none run in parallel); merging on its own when nothing conflicts (the
    review is the point); a merge that also cleans up, also as a box to tick (it hides two
    actions in a third).

## 15. Other agents (Codex)

Status: reviewed (2026-12-12), implemented (2026-12-12). Implementation
notes: an "either" task's current agent is kept in `tasks.current_agent`;
each attempt's agent in `runs.agent`. nightshift keeps Codex's ledger and
window-cost samples in files named after Claude's with `-codex` (for
example `~/.claude/nightshift-ledger-codex.json`), and `--runs-json`
without `--agent` lists the runs of both pools.

Everything above assumes that the agent is Claude Code. This section
describes how a task can be done by another coding agent instead, starting
with OpenAI's Codex CLI, and how other agents can put tasks into the
backlog. Codex is the first one because it has what an unattended run
needs: a non-interactive mode with a JSONL event stream, sessions that can
be continued by id, `AGENTS.md`, and subscription usage limits that can be
read without spending anything. The design keeps a place for further
agents, but only Codex is planned.

The rules of section 2 stay: backlog does not read or judge usage itself.
Everything that is about an agent's session or its usage goes into
nightshift; backlog only says which agent a task uses and acts on the
same exit codes.

### Two directions

1. **Codex adds tasks** (the easy part). A Codex session can already run
   `claude-backlog add`; what is missing is the guidance the `/backlog`
   skill gives Claude. Codex reads skills in the same `SKILL.md` format
   (checked 2026-12-11: user skills in `~/.agents/skills/<name>/`, called
   with `$backlog` or chosen by their description). `claude-backlog
   install` also writes the skill there by default when `codex` is on
   `PATH` (it is one small file, and `uninstall` removes it), with the
   same "not ours, skipped" rule as for `~/.claude/skills`. The skill text
   is made agent-neutral ("the agent", "the next session"), and it asks
   which agent should do the task (below), defaulting to the setting.
2. **Codex does tasks** (the main part). A task has an agent, `claude`,
   `codex` or `either`; the runner passes it to nightshift, which starts the right
   CLI, reads the right usage and keeps the right budget.

### The task's agent

- New column `agent` in **tasks** (`claude`, `codex` or `either`; empty
  means the setting `default_agent`, which is `claude`), and `agent` in
  **runs**, so the report shows who did each attempt.
- Task file: `agent: codex`. CLI: `claude-backlog add --agent codex`.
- A task keeps the agent I chose, also when that agent's pool is spent:
  it waits or rests as in section 4. Only a task marked `either` may be
  moved to the other agent (below, "Either agent").
- The board: an agent choice in the new task form and in the task's
  panel, the agent on the card when it is not Claude, and the usage of Codex
  when it can be read or a task uses it (section 3, "The menu").
- A running task keeps the limits of the agent that does it, also when
  `default_agent` changes meanwhile; the new default holds for the task's
  next attempt.
- The agent can be changed while the task is not running. A session
  cannot be continued by another agent, so the next attempt after a
  change starts fresh (`session_note`: "agent changed"), from `STATE.md`
  and the branch as usual.
- An agent is only given a model of its own. A name in Codex's list
  (section 3, "Model and effort") is Codex's; an alias, or a name with
  "claude" in it, is Claude's; any other name belongs to the agent for
  which it was chosen (for `either` that is Claude, whose list the forms
  offer then). A task whose model is not the agent's starts with the
  model of the settings, and when that is not the agent's either, without
  `-m`: with the agent's own default. `session_note` of the attempt names
  the model that was left out, and the board shows the model that holds.
  So the one `model` of the settings is for the tasks of its own agent.
  The effort goes to both agents.
- Drafting the prompt (section 3, "New task form") and the conflict
  tasks ("Update with Claude", "Combine with Claude") keep using Claude
  in this version, whatever `default_agent` is: a conflict task has the
  agent `claude`, and takes over the model of the first task only when it
  is one of Claude's. Drafting with Codex can come later; it needs no
  nightshift change, only `codex exec` with no tools allowed.

### Running a Codex session (nightshift)

nightshift gets `--agent claude|codex` (default `claude`, so nightshift
on its own behaves as today). Inside nightshift the agent is a small
adapter with four jobs: build the command for a fresh session and for a
continued one, turn the event stream into session results, tell a usage
limit from other errors, and read usage. The Claude adapter is today's
code moved behind that interface. The Codex adapter:

- **Fresh session**: in the task's working directory,
  `codex exec --json --skip-git-repo-check
  --sandbox danger-full-access -c approval_policy="never"
  [-m <model>] [-c model_reasoning_effort=<effort>] -`, with the prompt
  on stdin. Full access matches Claude's
  `--dangerously-skip-permissions`; the safety is the worktree and the
  README's safety section, not the sandbox. `workspace-write` is not
  enough: the task folder `tasks/<id>/` and the worktree's git directory
  (`<repo>/.git/worktrees/<id>`, where every commit writes) are outside
  the working directory. The exact flags are checked against the
  installed Codex when this is built; they have changed before (for
  example `--full-auto` was removed).
- **Continued session**: `codex exec resume <session id> ... -` with the
  same "continue" prompt nightshift gives Claude. The session id is the
  `thread_id` of the `thread.started` event, written to `--session-file`
  like a Claude session id. A resume that fails is a `resume-failed`
  event and a fresh start, as for Claude.
- **Events**: `codex exec --json` prints `thread.started`,
  `turn.started`, `turn.completed` (with token counts), `turn.failed`,
  `item.*` and `error`. The log shows them like Claude's stream; the
  token counts of `turn.completed` go to the ledger, which splits a rise
  in usage between runs by tokens (section 4, "Ceilings and budgets"), as it does for
  Claude.
- **Done or not**: a session that ends with `turn.completed` is a
  success; the task is finished only when `SUMMARY.md` exists, as for
  Claude (section 6, step 5). A `turn.failed` or `error` that is a usage
  limit counts as a limit (wait for the reset and continue the same
  session); any other is a failure with retries, as for Claude.
- **Project instructions**: Codex reads `AGENTS.md`, not `CLAUDE.md`.
  The preamble (section 6) stays the same text for both agents; it does
  not name the agent.

### Reading Claude's usage

It comes from Claude's own stream while a session runs, and else from Claude Code
itself: nightshift runs `claude -p "/usage"` (no model call, no tokens, about 3
seconds) and reads what that saved in `~/.claude.json`, `cachedUsageUtilization`:
`fetchedAtMs`, and per window `utilization_precise` (or `utilization`) and
`resets_at`. Checked with Claude Code 2.1.358 on 2026-12-26:

- The text that the command prints is not used. Without a network it shows figures up
  to an hour old, and the command reports success all the same. The fetch time tells:
  more than 2 minutes old is no answer, and a run waits as for a network that is down.
- Claude Code fetches at most about once a minute and answers from the saved figures in
  between. Figures from before a reset that has passed since do not count either.
- It refreshes an expired login in the same call.
- The entry is not documented. If it is missing or looks different, the usage is
  unknown, with the reason on the board, and nothing starts. It is never guessed.

**What the board shows** (`UsageCache`, the same for Codex). It asks nightshift for the
usage when its last answer is 5 minutes old (about a minute after an attempt that got no
answer), which costs a request unless a run has just
read it. While a task runs, the runs read it about every 90 seconds. So that the board does
not lag behind the figures that the tasks go by, it takes over their last reading
(`--usage-request never`, no request):

- it looks every 20 seconds, only while a page is open and a task of that agent runs. A
  look starts one short process (about 0.15 seconds);
- each figure counts by its own time (`weekly_at`, `five_hour_at`), because Claude's stream
  may give the 5-hour figure alone. A newer one replaces an older one, also when it is
  lower, as after a reset; an older one never does;
- a look does not count as an attempt: it neither delays the next question nor is it told
  when it finds nothing.

Rejected: calling the usage endpoint with the login of Claude Code, as before, and
`cclimits --claude`, which does the same. Anthropic means that login for its own
applications, a tool for others should not handle it, and the endpoint refuses more
than a request every two minutes.

### Reading Codex usage: cclimits

For Codex, [cclimits](https://github.com/cruzanstx/cclimits)
(MIT, Python, installed with `npm install -g cclimits` or as a single
script) is the source:

```
cclimits --codex --json
```

cclimits asks the installed Codex itself (`codex app-server`, the
read-only `account/rateLimits/read` call) and falls back to the ChatGPT
usage endpoint with `~/.codex/auth.json`. Nothing is spent and no
credentials pass through nightshift. Parallel tasks and the board share
their readings in the ledger, so an app-server is not started every few
seconds. The cache of cclimits (`--cached`) is not used: each call of
cclimits, also one for another agent, renews the time of the whole cache, so
a figure in it can be hours old and look new.

For the same reason nightshift refuses the old figures that cclimits gives
when it gets no answer itself (`status` is `ok`, with
`stale_fallback`). Without a network the usage is then unreadable, which the
board says (section 3, "What is old, cut or failed"), and a run waits as for
an endpoint that cannot be reached.

What nightshift reads from the `codex` object of the output (cclimits
1.7.4, 2026-12-10; the output has no documented schema, so a recorded
sample is part of nightshift's tests):

| Field | Use |
|---|---|
| `status` = `ok`, or `error`; `stale_fallback` | readable or not |
| `primary_window`, `secondary_window`: `used_percent`, `resets_at`, `window_duration_minutes` | the two windows |
| `limit_reached`, `rate_limit_reached_type` | a limit is reached now |

Windows are told apart by `window_duration_minutes`, not by their slot
(cclimits does the same: OpenAI does not keep the 5-hour window in the
first slot). A window of at most a day is the **short window**, a longer
one the **weekly** window.

- **Unreadable**: cclimits missing, its `error` set, or no weekly window
  is exit `5` after the same hour of waiting as for Claude. The board
  says "Codex usage unknown", with the reason.
- **Plans without a short window**: Codex plans change; in 2026 the
  5-hour limit was removed for some plans and restored for others. When
  there is no short window, the 5-hour ceiling does not apply, and
  the task's windows are 5-hour blocks of its session time instead (section
  4, "How long a task may work"), so a task still ends.
- **Credits**: a ChatGPT plan can buy credits past a limit. nightshift
  never spends them: at a limit it waits for the reset, as for Claude.

### Budgets per agent

Claude and Codex are separate subscriptions with separate weekly pools,
so every number of section 4, "Ceilings and budgets", belongs to one agent's pool:

- "Keep for me" is per agent. Claude's follows the daily plan or a value set by
  hand (`keep`, section 4). Codex's is a permanent share that shrinks
  (`codex_reserve`, default 50%): with T the time left until the reset,

  ```
  kept     = min(share x T / 7 days, share - what I spent this week)
  released = share - what I spent - kept
  ```

  What I spent is the week's usage minus what the tasks spent. A Codex task that
  may use what I leave unused goes past its budget with the released part, as long
  as such tasks have not used it up; without any it rests until enough is
  released. Backlog writes the rule of the right agent into the task's limits file.
- A task's budget and "use what I leave unused" are in percent of its
  own agent's pool. The 5-hour ceiling (with its automatic mode) and the two margins are
  one setting each, applied to each pool's own figure. So the clock of the 5 hours
  holds each pool by its own window, and never one without such a window. The figures of section 4 (a full
  5-hour window costs about 7-8% of the week) are Claude's.
- nightshift's ledger keeps a pool per agent: it splits a rise in Codex
  usage only between Codex runs, and "what I spent" is per agent too.
  `--runs-json` gives each run's agent.
- A queue can run Claude and Codex tasks together (section 4, "Several
  tasks at once"). Exit `3` (that week is used up) then stops only new
  tasks of that agent; the queue goes on with the other agent's tasks,
  and stops when no task is left that may run. Exit `5` pauses only that
  agent's tasks. The report says which pool stopped what.

### Either agent

A task marked `either` may be done by Claude or Codex, whichever pool
has room. Backlog still decides nothing from usage figures (section 2);
it acts on exit codes only:

- The task starts with its **current agent**: the agent of its last
  attempt, or `default_agent` for the first one. The run records it.
- When nightshift exits `3` (that pool's week is used up), `7`
  (the task's weekly budget in that pool is spent, or its model is at its
  weekly limit) or `5` (that pool's usage cannot be read) for it, the task's current agent becomes the other one, and
  the task goes back to the queue without counting an attempt. It starts
  again at its place in the queue, with the other agent. A task that must rest (exit
  `7`) does not rest when the other agent may still take it.
- Once a pool has given exit `3` or `5` in this run, an `either` task
  starts with the other agent directly, without trying that pool first.
- When both agents have given one of these exit codes for the task, it
  is handled as section 6 says for the last one (deferred, rests, or
  pauses the run), and it starts with whichever agent comes free first.
- The task's budget is per pool: up to its budget of Claude's week and
  up to its budget of Codex's week. nightshift keeps them apart by task
  key and agent.
- Moving to the other agent starts a fresh session (`session_note`:
  "agent changed"), from `STATE.md` and the branch. The card shows the
  current agent and, in the panel, which agent did each attempt.

### Contract changes

All in nightshift, with `PROTOCOL` raised to 2 in both packages and the
contract test updated (section 2):

1. `--agent claude|codex` for a run, and for `--usage-json`, which then
   prints that agent's usage (the short window may be missing).
2. `--capabilities` adds `"agents"`: the agents this nightshift supports
   and whether each one's CLI and usage source are found, so the board
   reads Codex usage only where its CLI is installed.
3. Events and exit codes stay the same; `wait` gets an `agent` field.
4. The ledger keeps an `agent` per run and per pool (a migration gives
   the existing runs `claude`).

### Out of scope here

- Agents other than Claude and Codex, though the adapter is meant to make
  one more a small, self-contained contribution, like a presence detector.
- Moving a task between agents in the middle of an attempt: an `either`
  task changes agent only between attempts.
- Spending Codex credits or API keys (pay per token): only the
  subscription's limits are used.
- Codex Cloud tasks: tasks run on this machine, in a worktree.

### Decided in review (2026-12-12)

1. **The Codex skill** is installed by default whenever `codex` is on
   `PATH`. It costs nothing when unused, and an opt-in flag would mean
   most Codex users never find it.
2. **Sandbox**: Codex runs with `danger-full-access`, the equivalent of
   Claude's `--dangerously-skip-permissions`. `workspace-write` plus
   `--add-dir` for the task folder and the repository's git directory
   was considered: it would give write access to the whole `.git` of my
   original repository anyway, so it protects little, and it would make
   Codex behave differently from Claude in the same worktree. The worktree
   and the README's safety section stay the protection for both.
3. **Picking the agent**: the queue keeps the agent I chose. Only a task
   marked `either` is moved to the other agent when its pool is spent
   ("Either agent" above).
