# Changelog

## 0.1.0 - unreleased

First version.

- The board has a new design (design section 3; `docs/proposals/redesign.md` says
  where each part of the old board is now). Nothing of the old one is lost, and
  nothing in the new one holds a task up.
  - A menu at the left, with a dark and a light theme, and six views: **Board**,
    **List** (all tasks in a table, also the archived ones, with actions for
    several at once), **Inbox** (questions, failed tasks and decisions that wait
    for you), **Live runs** (the running tasks next to each other), **Statistics**
    and **Settings**, which is a page now.
  - The cards of a project have the same colour in every column, as long as the
    project has an unfinished task. The colour is kept in the database, so it
    does not change with a reload or with other projects.
  - Finished work that is not merged yet says "Not merged" on its card, and a filter
    in Board and List shows only such tasks.
  - A search, filters, a choice of project, Cmd/Ctrl+K and keys ("?" lists them).
    The page's address names the view and the open task.
  - The limits and "Keep for me" are at the bottom of the menu, with what the
    tasks cost today and in 7 days under them. A cost is what the tokens cost at
    the prices of the API; with a subscription it is not a bill.
  - Statistics: cost, time and finished tasks by day, project, model, agent and
    result, the most expensive tasks, how each 5-hour window was used, and the
    trial with extra tasks, which was in Settings.
  - Statistics also show the week in 5-hour windows, of everything you use and not only
    of the tasks: how many so far and how full, and how many fit in a week. For this the
    service reads the usage at least every 20 minutes, also when no task runs.
  - A card can be dragged to Running (Run now) and from Running to On hold (Pause).
  - An archived task can run again.
  - The board is still plain HTML, CSS and JavaScript without a build step, now one
    script for each view. Its two typefaces, Inter and JetBrains Mono, are part of
    the package; nothing is loaded from elsewhere.
- "Keep for me" has a handle on the "Week" bar (design section 14, item 27): drag
  it, or move it with the arrow keys, and confirm with Save, as on "5 hours".
  To the left keeps more. What is still kept for you now is striped at the end of
  the bar; the thin line where the tasks stop is gone, and pointing at the handle
  says it. The tasks may use everything before the stripes, also past the handle.
- What a running task does is shown live: its last action on the card, and all of
  them in Live runs and in the tab Log, next to the full log (design section 2, "The
  contract", item 13). It comes from new events of nightshift, not from its log.
- A running task can be sent a note (design section 6, "Notes to a running task").
  It reads the note when it finishes the step it is at, and does not stop for it.
  - The rules before every prompt changed, so an unfinished task that would go on
    with its session starts a new one once.
  - Database schema 24, nightshift protocol 7.
- While a task's panel is open, only the panel shows a scrollbar at the right edge
  of the window (design section 3, "Task card and detail panel"). The board stays
  where it is and still scrolls with the mouse over it; the wheel over the panel no
  longer scrolls the page.
- What a finished task leaves for you to decide is in a tab of its own,
  **Decisions**, next to Overview (design section 3, "The task's Decisions tab").
  Each question can be marked as settled and opened again; the choices the task
  made itself are below them. The number on the card counts only open questions,
  and a click on it opens the tab.
  - Every task is told to write two sections in its `SUMMARY.md`: "Decisions for
    me", only what needs your answer or action, and "Choices made". Reports from
    before, without "Choices made", look and count as they did.
  - The rules before every prompt changed, so an unfinished task that would go on
    with its session starts a new one once.
  - Database schema 22.
- The card of a running task shows how far it is: a bar with one segment for each
  step and "3 of 6" (design section 3, "Task card and detail panel"). Overview
  shows the same steps as a list with ticks, for finished tasks too.
  - Every task is told to keep this list in its `STATE.md`, under "## Steps"
    (design section 5, "The list of steps"). A task without a list has no bar.
  - Overview says when a task did not write the list, was done with open steps, or
    ticked everything only in its last minute. That changes nothing else.
  - The rules before every prompt changed, so an unfinished task that would go on
    with its session starts a new one once.
  - Database schema 21.
- A task's panel has a new tab, **Usage** (design section 3, "The task's Usage
  tab"): its limits, what it used in all, and its attempts. The weekly budget, "Use
  what I leave unused", "Max 5-hour windows" and the table of attempts are now only
  there, not in Overview or Prompt and settings; the limits can still change while
  the task runs. A task that waits or stopped at a limit says so in Overview as on
  its card, with a link to the tab.
  - A forecast from the finished tasks says what a task will probably use before it
    starts, and later whether it used less or more (design section 5, "The
    forecast"). It needs 10 finished tasks with recorded usage, and nothing is
    decided from it.
  - The working time of an attempt whose waits were not recorded is "-" now, not
    the time between its start and end.
  - The Log tab can show the log of any attempt.
  - Database schema 20.
- Settings, Usage says what extra tasks near the end of a 5-hour window would
  have saved in the last 28 days (design section 5, "Extra tasks near the end
  of a window"). A rule is evaluated at each new usage reading while a task
  runs, and only logged: it starts nothing and there is no setting to switch it
  on. A click on the line lists the windows. "Saved" is usage that would have
  been lost for good; "moved forward" would only have been used earlier.
  - Database schema 19, nightshift protocol 6.
- The database keeps a history of the usage (design section 5, "The history of
  the usage"). Nothing is decided from it.
  - Per attempt: its weight (tokens in US dollars), its percent of all the
    5-hour windows it worked in, its working time without waits, and the model
    and effort it had. Older attempts get a working time only when their waits
    were recorded.
  - Per 5-hour window in which the queue ran, for Claude and Codex apart: the
    last usage before the reset with the week's figures and the limits that
    held, the minutes in which tasks worked, waited or did not run, and whether
    one more task could have run. When no run read the usage in the last 5
    minutes, the service asks once.
  - Database schema 18, nightshift protocol 5.
- **Run now** on a task starts it at once, next to the running tasks, also when
  all "Parallel tasks" places are taken: at most 2 above that setting (design
  section 14, item 20). Before, it only went to the top of the queue. The queue
  itself does not go above the setting. The task stays at the top of the queue,
  and the message says why, when the queue is stopping, its agent has no room in
  this run, or a running task waits at a limit that all tasks share.
- With "Parallel tasks" above 1, the queue no longer runs two tasks of one
  repository together when they share a file, or when no files are known for one
  of them. It looks at the files their prompts name and their branches changed,
  also uncommitted ones. The task left out keeps its place, its card says for
  whom it waits, and a later task that fits starts instead.
- Run now asks before it starts a task that may change the same files as a
  running one: "Start now", "Start after it" or Cancel.
- The week has one common setting, "Keep for me" (design section 14, item
  19). The weekly "never above" is gone, for Claude and for Codex: the tasks
  may use everything that is not kept for you at the moment. Before, what is
  kept was subtracted from "never above", and with 60% and 50% the tasks
  stopped at about 15%.
  - With the defaults the tasks now stop up to 10 points later than before,
    and at 99% when nothing is kept any more. A saved "never above" for the
    week has no effect; if you had lowered it, look at "Keep for me".
  - The handle on "This week" for "never above" is gone. The 5-hour ceiling and
    its handle stay as they are.
  - A queue that stops at the end of the week says "the week is used up".
- One limit for a task's length, "Max 5-hour windows" (default 6), instead
  of "5-hour windows per attempt" and "Attempts" (design section 4, "How long
  a task may work"). It is the total for the task: the task works, waits for
  the reset and goes on in the next window, and the other tasks wait for it.
  After its last window it goes to Needs attention, and Run again continues
  it with a new count.
  - A window counts only when the task got at least half of it; smaller parts
    add up. The windows of all attempts are added up, also over Pause, Stop
    and the weekly limits.
  - The number can change while the task runs or waits.
  - The queue has no turns any more: an unfinished task keeps its place.
  - Existing tasks and saved settings get the product of their two old values
    (2 windows and 3 attempts become 6; "auto" becomes the default), and so
    do older task files with `max-attempts`. Tasks in the queue start with a
    new count. Database schema 17, nightshift protocol 4.
- A task works until it is finished or a common ceiling stops it (design
  section 14, item 16). The weekly budget of a task is a safety net against
  one that goes round in circles: its default is 25% (was 15%; a value you
  saved in Settings stays). What a task or an attempt used is shown with a
  tilde ("~4% of 25%"), because it is an estimate. A task has no 5-hour
  budget: one set in an older database or task file (`window-budget`) is
  ignored, and a task that rested for it may run again. Database schema 16.
- Every other estimated percentage on the board has a tilde too: what is left
  of "Keep for me" ("~20% left") and where the tasks begin to stop now while
  something is kept. Measured usage and settings have none.
- The first cards of all columns are at the same height: the label of the
  first priority group is on the line of the column's name.
- The mark on the "5 hours" bar is a handle: drag it, or move it with the
  arrow keys, to change the common 5-hour ceiling. Save (Enter) confirms the
  new value; Cancel (Escape) puts the mark back.
- Run now in the Overview of a queued task: the task goes to the top of the
  queue with High priority and the queue starts with it. When the queue is
  running, nothing is stopped: the task takes the next free slot, and the
  message says so. For a task that waits for another one, or rests until its
  budget allows it again, the button is disabled and says why.
- The New task and Settings dialogs can be resized by dragging any edge
  or corner, and the task details panel by dragging its left edge.
- A Claude session interrupted from outside no longer counts as a finished
  task: nightshift continues the same session, at most twice in a row, and
  then fails (Needs attention). The unattended preamble tells Claude not to
  look for or stop processes by their command line text (`pkill -f`,
  `pgrep -f`, `killall`), which can hit its own process.
- Limits that hold (design section 4). Two rules, the same for the 5-hour
  window and the week: a common ceiling for all tasks, which now stops a
  running task too, and a weekly budget per task.
  - "Never above" (default now 90%) and the new common 5-hour ceiling
    (default 80%) stop running tasks 1 and 3 points early; what is kept for
    you does too. The same session goes on later, and the stop does not
    count as an attempt. Nothing starts without 2 free points, or without a
    5-hour figure.
  - The setting `window_limit` is now the common 5-hour ceiling and keeps
    its saved value. The 5-hour window limit of a single task is gone
    (`--window-limit`; `window-limit` in a task file is ignored).
  - "Use what I leave unused" is on for new tasks; existing tasks keep
    theirs. The hidden reserve of 8 points before a start is gone.
  - Needs nightshift protocol 3; database schema 15.
- The header has a bar each for the 5 hours and the week, and "Never above"
  and "Keep for me" are changed by a click. A task's overview shows what it
  used against its weekly budget, with a way to change it. A waiting card says
  which limit it waits for and until when. The ring chart, the number of
  windows and the bar of the week in Settings are gone, and Codex is in the
  header only when it is signed in or used.
- The board shows each task's number before its title ("53. Fix the
  imports"): on the cards, in the panel and where another task is named.
  It is the number at the end of the task's id.
- Tasks done by Codex (design section 15): a task's agent is Claude, Codex
  or Either, in the board, `add --agent` and task files (`agent:`).
  nightshift runs `codex exec` for it and reads Codex usage with cclimits.
  Codex has its own "keep for me" and "never above" (Settings, Usage) and
  its usage is shown under the usage bar. "Never above" or unreadable usage
  in one agent's pool stops or pauses only that agent's tasks. An Either
  task goes on with the other agent when its agent's pool or its budget
  there is spent. `install` also installs the skill for Codex
  (`$backlog`). Needs nightshift protocol 2.
- claude-nightshift moved into this repository (`nightshift/`, a uv
  workspace member, with its history). Installing claude-backlog installs
  the nightshift of the same commit; an editable install of a checkout
  makes both editable, so the second `uv pip install` of nightshift is no
  longer needed. One `uv run pytest` runs the tests of both, and a contract
  test checks that the real nightshift accepts every option the runner
  passes.
- The board reads nightshift's events file (`logs/<run>.events.jsonl`)
  to tell that a task waits and that a session could not be continued,
  instead of reading log lines.
- A running task's time is the time it worked: it stands still while
  nightshift waits out a limit (a 5-hour reset, the task's window limit,
  the part of the week kept for you, a busy usage endpoint) and goes on
  when the wait ends, from the `wait` and `wait-end` events. The Attempts
  table and the report give each attempt's time without its waits too
  (recorded in the new `runs.waited` column; older attempts keep their
  whole time).
- The board checks nightshift's protocol (`--capabilities`) instead of
  searching its `--help` for option names. With a nightshift that does not
  belong to it, the board says so and the queue does not start (before,
  its tasks failed with exit 2). Without the session options, an older
  nightshift no longer runs tasks that start fresh each time.
- The next attempt of a task that did not finish continues the previous
  attempt's Claude session (claude-nightshift `--resume-session` and
  `--session-file`), so agents it started can be continued. A first
  attempt, an attempt after done or attention, after a prompt edit or after
  "Start fresh" in the task's panel starts a new session; after a
  task used up its 5-hour windows, Run again continues the session. Setting
  `resume_session` (Settings, Queue, on by default); the Attempts table
  shows whether an attempt continued a session or started fresh. A task can
  override the setting with its own "Continue the previous session"
  (Default, Yes or No: in the new task form, its panel, a task file
  `resume-session: no`, or `add --resume-session no`).
- Settings in tabs (Usage, Queue, When away, Prompts, Phone), with a bar of
  the week in Usage that follows the fields as they are typed. A task's
  overview shows the week as a ring chart: the plan (this task's budget,
  the other tasks' budgets, your share, what is free, above "never
  above") and what this task, the other tasks and you spent so far.
- A tutorial in Bulgarian on sharing the week with the tasks
  (docs/tutorial.bg.md).
- Pause and Resume for one task: Pause on a running card stops only that
  task and puts it On hold, marked "paused by you", while the queue goes
  on; Resume puts it at the top of the queue and starts the queue if it is
  idle. Also `claude-backlog pause ID` and `claude-backlog resume ID`.
- A running task that waits out a limit is easier to see: the card turns
  grey and counts down to when it goes on, and the status line says it
  waits.
- Board in the browser: On hold, Queue (High, Normal, Low), Running, Done and
  Needs attention; drag and drop; task panel with summary, attempts, live
  log, branch commits and diff; a two-step new-task form with a project
  folder picker and a prompt template (editable in Settings); settings.
- Add a task from a short description: it is on the board at once while
  Claude drafts the prompt in the background in one tool-less call, with
  an outline of the project gathered without a model (file list, README,
  CLAUDE.md, build and test commands, matching files; cached per git HEAD).
  The draft model and effort are their own settings (default Sonnet, low
  effort). Claude's questions come with the assumption the prompt makes;
  only a blocking question holds the task, answers go into the prompt
  without a new call, and a failed draft can be retried or written by hand.
  A draft stopped by Claude's usage limit is tried again by itself after the
  reset time in Claude's message.
- Phone layout with tabs and move buttons; phone access through
  `tailscale serve`, limited to one Tailscale login.
- Runner: one task at a time through claude-nightshift, each in its own git
  worktree on `backlog/<id>`; exit code mapping, attempts, recovery after a crash, `systemd-inhibit`
  while the queue runs.
- Starts on Run now, or when the screensaver has been on for a set time
  (Cinnamon, GNOME, freedesktop screensavers, logind fallback); stops when you
  come back.
- Weekly limit setting (default 50%) passed to nightshift. By default a
  queue stays in the week it started in: nightshift's `--week-of` stops it
  after the weekly reset (exit 6) instead of going on with the new week
  (setting "Stop when the weekly limit resets").
- "At the weekly reset" in Settings: stop the queue, go on into the next
  week with a limit of its own (for example all of this week, at most 50% of
  the next), or go on with the same threshold. With the next week's limit, a
  task that reaches this week's threshold waits for the reset and goes on
  (nightshift's `--next-threshold`). The header shows what happens at the
  reset, and a click there sets the next week's limit. A task can have a
  next-week limit of its own ("Next week, stop at %", `next-threshold` in a
  task file).
- Several tasks at once: a "Parallel tasks" setting (default 1). Each attempt
  has a budget of the weekly pool ("auto" splits what is left below the
  threshold between the parallel tasks; a percentage per task or as the
  default), measured and enforced by claude-nightshift (`--run-id`,
  `--spend`). The running cards and the run report show what each attempt
  spent. Tasks of one repository may run together; tasks in the same folder
  outside git may not.
- A 5-hour window limit per task (default 100, none; a setting for new
  tasks, `window-limit` in a task file, `--window-limit` for `add`): the
  task works in a 5-hour window only while the window's usage, yours
  included, is below it, then waits for the window's reset and goes on
  (claude-nightshift `--window-threshold`). It can change while the task
  runs.
- Tasks on the same project: a task can start after another one (it waits,
  then starts from that task's branch); the board checks finished branches
  for merge conflicts with their base branch and with each other.
- Overlapping tasks: a task that has not run yet warns when its prompt
  names files that another unmerged task changes, with "Start after it";
  the new-task form lists the project's unmerged tasks, and `list -C DIR`
  shows them for the `/backlog` skill. A merge conflict comes with "Update
  with Claude" or "Combine with Claude", which queue a follow-up task that
  merges the other branch into a branch of its own and resolves the
  conflicts. A branch contained in another finished branch is shown as
  part of it instead of being checked on its own.
- Merge into <base branch>: a button at the top of a finished task's
  panel merges its branch in the project folder (`git merge --no-ff`, your
  hooks and git identity, never a push), after a confirmation. It is
  offered only when the base branch is checked out, no tracked file has
  uncommitted changes, nothing is half merged or rebased, and the merge
  check finds no conflict; otherwise the panel says what is in the way. A
  merge that still fails is aborted.
- Uncommitted changes when a task is added: the new-task form offers
  "Commit now" (the changed files, a commit message, your hooks and git
  identity); the `/backlog` skill offers to commit them first; `add` prints
  a note.
- `/backlog` skill for Claude Code, CLI (`add`, `list`, `go`, `stop`,
  `export`, `report`), systemd user service and launcher (`install`).
- Run report and desktop notification when the queue stops.
- A calmer, more consistent look for the board, the task panel and the
  dialogs, in light and dark mode and on the phone: one scale for spacing,
  radii and type, softer borders and shadows, clear hover, pressed and focus
  states, and amber kept for the running task and the stop threshold only.
- The project folder picker lists a folder that is reachable under several
  paths through symlinks (say `~/projects` -> `/data/projects`) only once.
- The usage line in the header reads like the Claude Code statusline:
  `5h 84% (53m) | 7d 31% (1d20h) | STOP at 50%`, with the time left until
  each window resets instead of the weekly reset date.
- The board page links `app.js` and `style.css` with a hash of their
  content, so a browser that still has the old files loads the new ones
  after an update.
