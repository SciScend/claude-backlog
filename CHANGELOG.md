# Changelog

## Unreleased

- The list of projects in the menu has a search field, in the place of the button:
  type some letters of the name, in their order, and the best match comes first. The arrows
  and Enter pick a project, Escape closes the list without a change. The chosen project has
  a tick, and the projects without unfinished tasks are under "Idle".
  Only the list scrolls while it is open.
- On a phone held sideways the whole menu scrolls, so that the projects and the views can
  be reached.
- "Remove merged worktrees" in List, and `claude-backlog clean`: removes the worktrees of
  merged tasks, for all projects or the chosen one. The tasks, branches, commits, logs and
  reports stay. It shows first what goes and what is kept and why, and keeps every worktree
  with work that is nowhere else. Restart the service after the update.
- When the internet comes back, the usage on the board is right again within about a minute.
  Before, "no answer from the usage service" could stay for 5 minutes. The board tries again
  every minute, in the background, only after an attempt that got no answer. Restart the
  service after the update.
- The Log of a task that was stopped while it only waited for a limit, for example because
  you came back, ends with "Stopped while it waited". Before, it said "Goes on".
- The prompt and the title of a task are written in English, whatever language you use: by
  `/backlog` and from your description in New task. The questions to you stay in your
  language. Run `claude-backlog install` to update the skill, and restart the service.
- The cost of a task is right when its session was continued: each attempt counts only what
  it used itself, at the current prices of the models. Before, the earlier cost of the
  session was added again. Attempts that have ended keep the cost that was recorded.
- Messages on your phone, through ntfy: when a task is finished, needs attention, asks you
  something, waits because of a limit or goes on again, when the 5 hours or the week come
  near what is kept for you (10% and 5% before the tasks stop, or as you set it) or reach it, and when the queue stops. Settings
  has a box for each of them and "Send a test". It is off until you press "Set up" there,
  which makes a secret name and shows a QR code for the ntfy app. Restart the service after the update.
- The queue no longer uses up your 5-hour window early. "5 hours" has an automatic mode,
  the default: the next task waits while more of the window is used than of its time
  has passed (under 20% nothing waits), and 20% is kept for you. A running or an unfinished
  task goes on, and Run now on a task starts it at once. The menu says when the next task starts and why it waits.
- "5 hours" has "Keep for me" like the week, with the striped part and the handle, in
  place of "Never above", also in Settings and on the phone: 20% where it was 80%. It is
  the same limit, and the saved setting (`window_limit`) and its values do not change.
- Both bars have a thin mark at the time that has passed, also when you have set the
  number yourself, and a small gap at half.
- When you move the handle on "5 hours", the tasks start one after another up to exactly
  your value, as before; "Back to automatic", a round arrow as at "Keep for me", ends
  that. Your value also holds after a reset of the window.
- Everybody starts on automatic: the update removes a ceiling that you had saved, once.
  Set it again if you want the queue to go on without waiting.
- This needs the claude-nightshift of the same version (protocol 12), which is installed
  with claude-backlog. Restart the service: the database has a new schema.
- When the week is used up while you are away, the queue starts again by itself after the
  weekly reset, if you are still away. Before, it waited until you came back and left again.
- Long tasks keep their list of steps better: Claude is reminded of it each time its
  context was compacted or its session goes on, for example after a limit. When a running task has
  ticked nothing in 2 hours of work or more, Overview warns that it may be further than
  the list shows.
- A live demo of the board in the browser, with sample tasks and nothing to install:
  https://sciscend.github.io/claude-backlog/ . It is the real page on a stand-in for the
  service, and it sends nothing anywhere.
- Statistics shows the 5-hour windows of the last 7 days on a clock, a row for each day in
  your local time: when each one was open, how much of it was used, and for how long none
  was open. Before, they were bars next to each other, without the hours between them.
- Statistics begins with the 5-hour windows and how they fill the week; cost, time and
  finished tasks are under them.
- Claude's usage is read by Claude Code itself (`claude -p "/usage"`). The board and
  nightshift no longer use your login for it, and cclimits is needed only for Codex.
  It is read every 90 seconds instead of every 2 minutes while tasks run. When it cannot
  be read, the board says why.
- While a task runs, the board shows the usage that the tasks go by, at most about 20
  seconds after they have read it and without asking Anthropic or OpenAI for it. Before, it
  could be 5 minutes behind them. The time that it gives for old figures is that of the
  reading.
- After an early reset of the usage the board shows the new figure and the tasks go on,
  once Anthropic has given it twice, at least 5 minutes apart. Before, both kept the old
  figure until the weekly reset.
- A running task stops when the usage could not be read for 10 minutes, also when the
  last figure was far from the limits.
- A task whose base branch was merged into the main branch and deleted is "merged" on the
  board. Before, it stayed "Not merged".
- "Parallel tasks" in the menu is a number that you change there with - and +, with a
  line under it that says what runs and what waits for a limit. Before, it was a row of
  segments that looked like one more usage bar.
- A change in the menu ("5 hours", "Keep for me", "Parallel tasks", "Start when away") is
  confirmed in a balloon next to the control, and an error is told there too, with its
  reason. Before, both were messages at the other end of the screen. When you give the
  tasks more room while the queue is stopped, the balloon says to press Run now.
- "Keep for me" under the bars is a text now. The field that it opened is gone: use the
  handle on "Week" or Settings.
- Every task is told to record its progress in `STATE.md` after each step and before every
  long operation, because it can be stopped at any time without warning. So Pause, Stop now
  or a limit loses little, also when the next attempt starts a new session. Before, the rule
  asked for it when a limit was near, which Claude cannot see.
- The report of every task has a section "Left open", always with this heading: what is
  unfinished or not checked, and problems that the task found but did not fix. It says
  "None" if there is nothing. Before, every task chose its own heading, or had none.
- These two rules are in the prompt of every task, so an unfinished task that was started
  with the old text goes on with a new session once.
- `claude-backlog pause`, `resume` and `export` also take only the number of the task, as
  the board shows it: `claude-backlog pause 141`.
- Without an internet connection the board says that the usage cannot be read and from
  when its figures are. Before, it showed old figures as if they were new.
- "About the task" in the panel has a row "Starts from": the branch that the task starts
  from, or started from. It is there before the task runs too, also for a task on hold.
  Before, the panel showed it only after the start, under "Branch".
- The board and the panel open also when the repository of a task is gone. Before, one
  such task was enough for an error instead of the whole board.
- The tab **Prompt** of a task says who wrote its prompt: "Written by Opus 5.6, medium
  effort", with ", edited by you" after you change it, or "Written by you".
  Older tasks whose author is not known say "Author not recorded".
  `claude-backlog add` has `--written-by` and `--written-effort` for it, which the
  `/backlog` skill gives, and task files keep it. Run `claude-backlog install` for the new
  skill, and restart the service: the database has a new schema.
- The branch of a merged task can be deleted, with `git branch -d` or "Delete the branch":
  the task still shows its commits, files and diff, and that it is merged. "Delete the
  branch" of a task that is not merged forgets them, as before. When git has removed the
  commits (after a squash or rebase merge), the panel says so. For the older tasks the
  commits are recorded when the service starts, so restart it before you delete branches:
  its log then says "the commits of N tasks are recorded".
- When a task is done, the packages that it installed (virtual environments and
  `node_modules` that git ignores) are removed from its worktree and its `tmp` folder.
  Before, they stayed until you archived the task, up to 1 GB for each one. To try the
  result in the worktree, install them again (`uv sync`, `npm ci`).
- On the phone, a filter such as "Blocked 3" or "Not merged 2" goes to a column with
  those tasks when the shown one has none; before, the board looked empty.

## 0.1.0 - 2026-12-24

First version: a backlog board for Claude Code (and Codex) on Linux with systemd.

### The board

- The words say what happens: Resume puts a task at the top of its priority, Top and
  Run also give it High priority, "Start when I am away" has one name, a session is
  continued On or Off in Settings and in a task alike, and dates are English whatever
  the language of the browser.
- A page in the browser with a menu and six views, in a dark and a light theme:
  **Board**, **List** (all tasks in a table, also the archived ones, with actions
  for several at once), **Inbox** (questions and failed tasks that wait
  for you), **Live runs**, **Statistics** and **Settings**. The design is in
  `docs/design.md`, section 3.
- The columns On hold, Queue (High, Normal, Low), Running, Needs attention and Done,
  with drag and drop: also to Running (Run now) and from Running to On hold (Pause).
- Every project has a color, the same one in every column and view, and keeps it when
  all its tasks are finished. Every task has a number, on its card and wherever another
  task is named.
- The card of a running task shows its last action and how far it is, from the list
  of steps that every task keeps ("3 of 6"). Its time stands still while it waits for
  a limit, and the card says for which limit and until when.
- Search, filters (such as "Not merged"), a choice of project, Cmd/Ctrl+K and keys
  ("?" lists them). The address of the page names the view and the open task.
- Cmd/Ctrl+K lists the projects above the views, which the menu already shows.
- A task's panel with the tabs Overview, Choices, Prompt, Settings, Log, Changes and
  Usage. Settings has everything that can be set for the task, its limits too; Prompt
  only the title and the prompt, Usage only figures.
- The head of the panel always says model and effort, and marks what is not the task's
  own: "opus (default)", "opus-5-6 (last run)". "Default" in the forms names its value,
  from the board's settings or else from Claude Code's own, which are only read
  (design section 3, "Model and effort").
  Its width can be changed by its left edge, and the size of the New task form by any
  edge or corner.
- One dropdown for the whole board, in its own style: the open menu covers its field,
  so the chosen value is seen once, with a check mark. It has the keys of a native one.
- An empty field in Settings means the default, and names it. The database stores only
  values of your own, so a new default in an update reaches every setting you left alone.
- On a phone: one column at a time, large buttons in place of dragging, and access
  through `tailscale serve`, limited to one Tailscale login and to the computer's
  `.ts.net` address, so no web page can read the board through the phone port.
- A task's report neither leads away from the board nor loads anything: web links open
  in a new tab, links to files are text with their path, and images are links.
- What you type stays: an update of the page, a failed request or the start of a task
  does not touch a prompt, an answer, a note or a setting that is not saved. Leaving it
  or closing the page asks first, and nothing you start runs before you choose to save
  or discard the change.
- The page says when something is old, cut or failed: usage and statistics that cannot
  be read again, a long log ("Show it from the start") or diff, and a service that does
  not answer. The filter Archived always has what was just archived.
- File names that are not ASCII are shown as they are, and count when the board checks
  whether two tasks change the same file.
- With the keyboard and a screen reader: a task that is opened takes the focus and gives
  it back, Answer goes to its field the first time, and tabs, dialogs, form errors and
  the usage line of the phone have their names. Reduced motion holds for scrolling too.
- Up and Down go over the next task that is shown when a filter or the search is on.
- The board stays quick with hundreds of finished tasks: git is asked about a branch
  only when it moves, and the cards leave the long texts to the detail of a task.
- Plain HTML, CSS and JavaScript without a build step, with one script for each view.
  Its two typefaces are part of the package; nothing is loaded from elsewhere. After
  an update the browser loads the new files by itself.

### Adding tasks

- Agent, model and effort are in sight in the New task form, in this order, because
  the agent decides which models there are. The aliases (`opus`, `sonnet`, `haiku`,
  `fable`) are stored in lower case, however they were typed.
- The model is chosen from the models of this computer, as Claude Code itself lists
  them: the current ones, then the older ones under "More models". Codex has its own
  list. The board reads the lists in the background, every hour; without an answer from
  Claude Code the aliases are the list. A model's name is no longer typed on the board
  ("Other" is gone); a task that names a model outside the list keeps it, and
  `claude-backlog add --model` takes any name.
- From a short description: the task is on the board at once while Claude writes the
  prompt in the background, in one call without tools, from an outline of the project
  that is gathered without a model. Claude's questions come with the assumption that
  the prompt makes; only a blocking question holds the task. Save answers accepts the
  assumption of a question left empty, so the card no longer counts it. A failed draft can be
  tried again or written by hand, and one that a usage limit stopped is tried again
  by itself.
- By hand from a prompt template, which can be changed in Settings; with
  `claude-backlog add`; from a task file; or with the `/backlog` skill for Claude Code
  (`$backlog` for Codex).
- A folder picker for the project, which lists a folder that is reachable under
  several paths only once.
- When the project has uncommitted changes, the form offers "Commit now", the skill
  offers to commit them first, and `add` prints a note.
- The form keeps the choice in "Start from" and names it under the folder. A prompt
  that you did not edit follows a changed description; an edited one stays, with a
  line that says so. A double click adds one task.

### Running

- The queue starts with Run now, or when the screensaver has been on for a set time
  (Cinnamon, GNOME, freedesktop screensavers, logind as the fallback), and then stops
  when you come back, also after "Stop after this task". On KDE it no longer starts
  about a second after the screen is locked. `systemd-inhibit` keeps the computer awake
  while it runs.
- Run now says what happened, or why the queue does not start: on the page, and in
  `claude-backlog go`, which then ends with exit code 1. **Keep running** makes a run
  that started by itself yours, and takes back "Stop after this task".
- When claude-nightshift does not answer at the start of the service, it is asked again;
  the queue is no longer blocked until the service restarts.
- Every task runs through claude-nightshift in its own git worktree, on a branch
  `backlog/<id>`. claude-nightshift is in this repository (`nightshift/`) and is
  installed with the board.
- **Run now** on one task starts it at once, next to the running ones, also when all
  "Parallel tasks" places are taken: at most 2 above that setting. A task on hold
  goes to the queue only when it goes on: Cancel in the question about the same
  files leaves it on hold.
- **Pause** and **Resume** for one task, while the queue goes on.
- Who decides in a task: **Decide itself** (the default) or **Stop and ask me**. A task
  that asks goes on hold with its questions, frees its place in the queue, and continues
  the same session once you have answered. The mode can be set for each task (the form,
  its settings, `add --decisions`, `decisions:` in a task file) and in Settings (design
  section 6, "Deciding or asking"). Tasks from before decide themselves.
- Several tasks at once ("Parallel tasks", default 1). The queue does not run two
  tasks of one repository together when they may change the same files; Run now asks.
- The next attempt of an unfinished task continues its Claude session (setting
  "Continue the previous session", on by default, also for each task). "Start fresh
  next time" starts a new one once.
- A note can be sent to a running task, which reads it when it finishes the step it is
  at (a double click sends it once); a finished or failed one can run again with a note.
- A task can be done by Claude, by Codex, or by either, whichever has usage left
  (design section 15). The usage of Codex is read with cclimits. An agent is only given
  a model of its own: a task of Codex starts with Codex's default when the model of the
  settings is Claude's, and the attempt says so.
- A running task keeps the limits of the agent that does it when the default agent
  changes.
- A Claude session interrupted from outside does not count as a finished task: it is
  continued, at most twice in a row, and then the task needs attention.
- After a crash or a restart of the service the running tasks go back to the queue. An
  attempt that was cut short ends when it was last seen to work, so its cost counts on
  the day it worked, not on the day of the restart.
- A task counts as running from the moment it is picked, also while its worktree is
  made: Hold, Archive and Delete no longer come too late, Pause stops it before it
  begins, and new limits reach it.
- The end of an attempt is written in one step, so a crash cannot make a finished task
  run again. After an error of the board itself ("internal error: ...") the attempt does
  not stay open, and the note says whether the report is written.
- When the API is down (HTTP 500, 529), the task waits and goes on with the same
  session, for up to an hour, instead of going to Needs attention at once.
- Claude never works on without limits: it ends with its nightshift, whatever ended
  that. What a task left running (a server, a watcher) ends with its session.

- A finished task that goes back to the queue begins a new round, also when it was on
  hold in between: an attempt without a report is never "done" with the old one.
- A paused task keeps Resume when files were left out of its commit. An answer no
  longer overwrites an edit of the prompt that is saved at the same moment, and a card
  stays where it is dropped, however often.

### Limits

- The same for all tasks, running ones too (design section 4, "Ceilings and budgets"):
  the 5-hour window is used up to a ceiling (default 80%), and of the week a part is
  kept for you ("Keep for me"). By itself it goes down by a seventh of the week each
  day since the weekly reset, to 10% on the last day and 0 in the last 10 hours; what
  you use yourself does not change it. When you set a number, exactly that much is
  kept until the reset, and one click goes back to automatic. Tasks that a limit stops go on later with the same session. Codex has a
  "keep for me" of its own, a permanent share that shrinks (default 50%).
- Both have a handle on the bars in the menu: drag it, or move it with the arrow keys,
  and the new value is saved by itself; Escape before that puts it back. The stripes at the end of the "Week" bar are what is kept
  for you; the handle stands where they begin and the number under them is the same.
- The color of each bar is its used percentage, on one scale: green at 0%, amber at
  50%, red at 100% of the limit. "Parallel tasks" above them is in quiet greys.
- For one task: a weekly budget (default 25%), a safety net against one that goes round
  in circles, which it may exceed while the week has room for tasks ("Use what I leave unused", on
  for new tasks); and
  "Max 5-hour windows" (default 6), how many windows it may use in all before it needs
  your attention (design section 4, "How long a task may work"). A window counts when
  the task got at least half of it. Run again starts a new count.
- The limits can change while a task runs. What a task used is an estimate and is shown
  with a tilde ("~4% of 25%").
- A task whose model is at a weekly limit of its own (Claude has one for some models)
  rests until that resets, and tasks with another model go on. It tries again at once
  when you give it another model.
- When the usage cannot be read, nothing starts; the queue tries again after 30
  minutes, up to 3 times.

### Results

- Overview shows the task's report, its steps, its branch and the files it used;
  Changes the diff; Log every action live and the full log, for each attempt.
- The tab Choices has what a task decided itself and what you answered it (design
  section 3, "The task's Choices tab"). What only you can do is at the top of the report.
  A report from before the two modes of decision keeps its "Decisions for me", which can
  be marked as settled.
- The board checks finished branches for merge conflicts with their base branch and
  with each other, and warns before a task runs that it may change the same files as
  another one. A task can start after another one, from its branch. When that one is
  archived before it was done, the task does not start: its card says that it waits in
  vain, and "Start after" can be taken out.
- The project, the base branch and "Start after" are fixed as long as a task has a
  branch, also after Run again or a pause, so a merge never brings in other work.
- "Merge into <base branch>" merges a finished branch in the project folder, only when
  that is safe, and never pushes. "Update with Claude" and "Combine with Claude" queue
  a task that resolves a conflict on a branch of its own. Claude does it, also when
  Codex is the default agent.
- What a task leaves uncommitted is committed on its branch at the end of an attempt.
  When that cannot be done (the commit fails, a merge is not finished, the task worked
  beside its branch), its note says why, and a finished task needs attention instead.
  Work on a detached HEAD is kept as the branch `backlog/<id>-detached`.
- Archive, Delete and Delete the branch refuse a running task, and ask before they
  remove a worktree with work that no branch has, which they name. A merge that fails
  or takes longer than 10 minutes is undone, or the message says what is left.
- Delete removes the task's folder too, with its prompt, notes, report and logs, and the
  question before it says so. The branch stays.
- An archived task still says that it was merged, and does not offer the merge command
  again.
- A report for each run (`claude-backlog report`) and a desktop notification when the
  queue stops.

### Usage and statistics

- The tab Usage of a task: its limits, what it used in all and in each attempt, and,
  once 10 tasks have finished, a forecast of what it will probably use (design section
  5, "The forecast"). Nothing is decided from it.
- Statistics: how many 5-hour windows fit in a week, from everything you use; cost,
  time and finished tasks by day, project, model, agent and result; the most expensive
  tasks; and how each window was used. For this the service reads the usage at least
  every 20 minutes, also when no task runs. A cost is what the tokens cost at the prices
  of the API; with a subscription it is not a bill.
- A clock that was wrong for a while stops neither the statistics nor the reading of the
  usage: an attempt that ended in the future counts today.
- Statistics also say what extra tasks near the end of a 5-hour window would have saved
  (design section 5, "Extra tasks near the end of a window"). This is only counted: no
  extra task is started.

### Command line

- `add`, `list`, `go`, `stop`, `pause`, `resume`, `export`, `report`, `template`,
  `open`, `serve`, and `install` / `uninstall` for the systemd user service, the skill
  and a launcher. The service also finds its programs when PATH has a folder with a
  space or a percent sign in its name.
- One service works with a data folder. A second `serve` on the same data says which one
  runs and ends, where it used to run the same tasks again. `go`, `stop`, `pause`,
  `resume` and `open` reach the service of their own data folder, on whatever port, and
  never another board that is being tried.

### Updating from an earlier checkout

- The database is migrated when the service starts, or by the first
  command of the new version. It is copied to `backlog.db.schema-<version>` first, and a
  migration that is cut short or started by several processes at once does no harm.
- A service that still runs the old version after an update says "claude-backlog was
  updated: restart the service" and starts no new task, where it used to hang.
- The data folder is closed to other users of the computer (mode 0700), also one that
  exists already.
- The board needs the claude-nightshift of the same commit (protocol 8), which is
  installed with it: a second install of claude-nightshift is no longer needed. With
  another one the board says so and no task starts.
- The weekly "never above" is gone, for Claude and for Codex, and a saved value has no
  effect: the tasks may use everything that is not kept for you. If you had lowered it,
  look at "Keep for me". The setting for what happens at the weekly reset and the limit
  for the next week are gone too.
- The permanent share of the week ("Keep for me", `reserve`) is gone for Claude: everybody
  starts on automatic, and a saved value has no effect. Codex keeps `codex_reserve`.
- The setting `window_limit` was the 5-hour limit of new tasks. It is now the common
  5-hour ceiling of all tasks and keeps its saved value.
- "Max 5-hour windows" is the total of a task, no longer the number per attempt, and
  there is no number of attempts any more. Saved settings, existing tasks and task files
  with `max-attempts` get the product of the two (2 windows and 3 attempts become 6);
  "auto" becomes the default. `-w auto` is no longer accepted.
- The default weekly budget of a task is 25%; a value you saved stays. "Use what I leave
  unused" is on for new tasks; existing ones keep theirs.
- A task has no 5-hour limit or budget of its own. In a task file `window-limit`,
  `window-budget`, `spend`, `threshold` and `next-threshold` are read and ignored; the
  option `--window-limit` of `add` is gone.
- Tasks take no turns: an unfinished one keeps its place in the queue.
- The rules before every prompt changed, so an unfinished task that would go on with its
  session starts a new one once.
- Reports without a section "Choices made" are shown whole in Overview, as before.
  Attempts from before their usage, time or actions were recorded show "-" or only their
  full log.
