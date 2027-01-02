# claude-backlog

A backlog board for Claude Code. Put long tasks that Claude can do on its
own into a queue, each with a prompt and a priority. When you leave, Claude
works through them one by one, each on its own git branch, and leaves you
the share of your weekly limit that you choose.

[![The board: tasks on hold, the queue in three priority groups, two running tasks, and what needs attention or is done; the head of each card has the color of its project](docs/images/board.png)](https://sciscend.github.io/claude-backlog/)

**[Live demo](https://sciscend.github.io/claude-backlog/)** - the real board with sample
tasks, in your browser, with nothing to install.

> claude-backlog is an independent open-source tool. It is not made or
> endorsed by Anthropic. It runs Claude Code with your own login and
> subscription.

**Status:** alpha (0.1.0). Linux with systemd.

**Contents:** [What it does](#what-it-does) - [A closer look](#a-closer-look) -
[Requirements](#requirements) - [Install](#install) - [Using it](#using-it) -
[Safety](#safety) - [Commands](#commands) - [Where things are](#where-things-are) -
[How it fits with claude-nightshift](#how-it-fits-with-claude-nightshift) -
[Development](#development)

## What it does

- **A board in the browser**, on your own computer: On hold, Queue (High,
  Normal, Low), Running, Needs attention and Done. Drag a card to change its
  priority; click it to read the prompt, the log, the result and the diff. The
  cards of a project have the same color in every column.
- **One place for what waits for you**: the questions of a task and the tasks that
  failed. None of it stops the others.
- **You choose who decides**, for each task: it decides everything itself and reports
  it, or it stops at an important decision and asks you, with answers to click.
- **Live runs and statistics**: what the running tasks do at this moment, and
  what all of them cost, by day, project and model.
- **Runs while you are away.** Press **Run now** before you leave, or just
  walk away: when the screensaver has been on for a while (15 minutes by
  default) the queue starts by itself, and it stops when you come back.
- **Keeps a part of the week for you** and uses the rest. That part shrinks by a
  seventh of the week each day, so the tasks cannot use up the week in its first
  days, and what you do not use is not lost. Or you set it yourself.
- **One task at a time, or several, each on its own branch.** Every task runs in its
  own git worktree on a branch `backlog/<task>`. Your working copy is never
  touched; you review the result as a diff and merge what you want.
- **Waits out the 5-hour limits** through
  [claude-nightshift](nightshift/), which resumes the task when the
  window resets.
- **Keeps the computer awake** while the queue runs (`systemd-inhibit`).
- **From your phone too**, through your own Tailscale network: see what is
  running and change what Claude does next.
- **Easy to add tasks:** type `/backlog` in a Claude Code session and Claude
  writes the unattended prompt for the task you were discussing. There is
  also a form on the board and a command line.

## A closer look

### See what every task is doing

**Live runs** puts the running tasks next to each other: the step each one is at, its
last actions, and what it has used of its weekly budget.

![Live runs: two running tasks next to each other, each with its steps, its cost, its share of the weekly budget and the list of its actions](docs/images/live-runs.png)

### Answer with a click

A task that may ask you stops only at an important decision. It gives you answers to
choose from, recommends one and says why. Meanwhile the next task runs.
([Who decides](#who-decides))

![The Inbox: a task asks two questions, each with answers to click and the recommended one marked](docs/images/question.png)

### Review the result, then merge it

A finished task has a report, its commits and a diff. Nothing reaches your branch
until you merge it, with one button or with git. ([Results](#results))

![The panel of a finished task: the changed files, the diff of one of them, and the button Merge into main](docs/images/result.png)

### Keep your share of the limits

<img src="docs/images/limits.png" alt="The limits in the menu: the 5-hour window and the week, each with the striped part that is kept for you, a thin mark for the time that has passed and a gap at half" width="240" align="right">

The striped part of each bar is yours: no task touches it. Drag its handle to where you
want it; on automatic it is 20% of the 5 hours, and the part of the week shrinks by
itself from day to day.

The thin mark is the clock: how much of the window's time has passed. The
next task waits while more than that of the 5 hours is used, so the queue does not use up
your window early, while you work. At the stripes the running tasks
wait for the next window.

The bars show the usage of your whole account, so what you use yourself counts too.
([How much the tasks may use](#how-much-the-tasks-may-use))

<br clear="right">

## Requirements

- Linux with systemd (user services).
- [Claude Code](https://docs.claude.com/en/docs/claude-code), installed and
  logged in.
- git and Python 3.10 or newer, and [uv](https://docs.astral.sh/uv/) (or
  pipx).
- For phone access: [Tailscale](https://tailscale.com) on the computer and
  the phone.
- Optional, for tasks done by Codex: OpenAI's
  [Codex CLI](https://github.com/openai/codex), logged in with your ChatGPT
  plan, and [cclimits](https://github.com/cruzanstx/cclimits)
  (`npm install -g cclimits`) to read its usage.

## Install

```bash
uv tool install git+https://github.com/SciScend/claude-backlog
claude-backlog install
```

`install` sets up a systemd user service that runs the board at
<http://127.0.0.1:8765/>, installs the `/backlog` skill for Claude Code into
`~/.claude/skills/backlog/`, and adds a "Claude Backlog" launcher to your
desktop menu. claude-nightshift, which lives in this repository
(`nightshift/`), is installed with it. To get its own `claude-nightshift`
command as well, add `--with-executables-from claude-nightshift` to the
`uv tool install` line.

The service keeps running when you log out only if lingering is on
(`loginctl enable-linger`); `install` tells you if it is off.

### Update and restart

```bash
uv tool install --force --reinstall git+https://github.com/SciScend/claude-backlog
claude-backlog install
```

The first line fetches the latest claude-backlog, with the
claude-nightshift of the same commit. The
second rewrites the service file and restarts the service, so the board runs
the new code; the database is migrated on start. To restart the service
without updating:

```bash
systemctl --user restart claude-backlog
systemctl --user status claude-backlog     # is it running?
```

A restart stops a running task cleanly: it goes back to the queue without
counting an attempt, and Run now (or the next away start) resumes it.

Before a new version migrates the database, it copies it to
`backlog.db.schema-<version>` in the data folder. A migration is done as a whole or
not at all, so one that is cut short (a power cut, a full disk) is simply done again
at the next start. To go back to an older version, install that version, stop the
service, move `backlog.db`, `backlog.db-wal` and `backlog.db-shm` away, put the
copy in place as `backlog.db` and start the service; what changed since the update is
not in it. The copies are not deleted by themselves.

Any command of the new version, such as `add`, migrates the database too. A service
that still runs the old version then starts no new task: the queue stops with
"claude-backlog was updated: restart the service", and the tasks that run finish.

## Using it

### The board

The menu at the left has six views. Under them are the number of parallel tasks, the
two usage limits and what the tasks cost.

- **Board**: the columns. The head of a card has the color and name of its
  project; the head of a finished card is grey, with a square in that color. A project
  keeps its color in every view, after a reload and when all its tasks are finished.
- **List**: all tasks in a table that can be sorted, also the archived ones.
  Select several to run, queue, hold, archive or delete them together.
- **Inbox**: what waits for you, with the buttons to deal with it. The number in
  the menu says how much there is. Below that, **To merge** lists the finished work of
  all projects that is not merged yet.
- **Live runs**: the running tasks next to each other, with their steps and what
  they do, action by action.
- **Statistics**: how many 5-hour windows fit in your week, and at
  which hours of each day they were open and how full they got, and how each
  window was used; under that cost, time and finished tasks by day, project, model
  and result, and the most expensive tasks. The cost is what the tokens would cost
  at the prices of the API. With a subscription it is not a bill, only a measure to
  compare by.
- **Settings**.

![Statistics: the 5-hour windows of the last 7 days on a clock, a row for each day, and how much of each window was used](docs/images/statistics.png)

The menu can also show one project only. **Ctrl+K** (Cmd+K on a Mac) finds a task,
a view or an action as you type; "?" lists the other keys. The board has a dark
and a light theme.

A click on a card opens the task's **panel** at the right. Drag its left edge to
change its width, which is kept for the next time; a double click on the edge sets
it back. The **New task** form can be resized too, by any edge or corner.

While a task runs you can write it a **note**, in the tab Log of its panel. It
reads the note when it finishes the step it is at; nothing stops for it. A
finished or failed task can also **Run again with a note**.

### When to use the backlog

Work directly in Claude Code when you want to steer, or when the task is small. Use the
backlog when the task is long, can be described completely and can wait.

| The task | Where |
|---|---|
| A question, or a small fix in files that the session already knows | directly |
| You do not know yet exactly what you want | directly, until it is decided |
| You want to look and correct as it goes, such as the look of a page | directly |
| Long, with a result that can be checked | backlog |
| You are leaving, and the rest of your 5-hour window would be lost | backlog, smaller tasks too |
| Several independent tasks | backlog, one task for each |

**A task in the backlog costs a little more**, because its prompt has to be written and
its session starts without knowing your project. For a small task that is a noticeable
part of the cost, for a long one it is not. A long task can even be cheaper in the
backlog: every request reads the whole conversation again, and a task does not carry
yours along.

**A way of working:**

1. **Decide first.** Talk the open choices through with Claude until you can say how you
   will know that the task is done.
2. **Add the task where the knowledge is.** If the details are in the conversation, type
   `/backlog` there. If a few sentences say it all, use **New task** on the board:
   it writes the prompt with one small call and reads no conversation.
3. **Check two parts of the prompt:** "Done when" has commands that can be run, and "When
   unsure" covers the choices you care about. A run in the wrong direction costs far more
   than the prompt.
4. **Put tiny related fixes into one task**, and keep unrelated work in separate tasks.
5. **Use a higher effort only where the task needs it.** It can cost several times more.
6. **Before you leave**, look at the order of the queue. In a week that will reach its
   limit, queue only what matters: the tasks use the same limits as you.
7. **When you come back**, read the results, first "Left open" and "Choices made". Make
   small corrections directly, and add a new task only for larger ones.

<details>
<summary>Where this comes from</summary>

From the records of one user: 133 tasks and about 600 direct sessions in three months,
mostly with Opus, at API prices. In the 56 tasks that could be matched with the
conversation that added them, `/backlog` took about 12% of the cost, the notes and the
report 3%, and the rules added to the prompt under 1%. By an estimate, the same work done
directly in a new session, without writing a prompt, would have cost about 30% less for
tasks under $2, 10% less for those of $5 to $12, and the same above that (only two
tasks). No task was done both ways, so these are rules of thumb.

</details>

### Add tasks

The prompt is everything the next Claude session will know. Nobody will be
there to answer questions, so write it for someone who cannot ask you
anything: the goal, the files involved, how to check the result, and when
it is done.

- **`/backlog` in Claude Code.** While you work with Claude and see a long
  job coming, type `/backlog` (optionally with a hint). Claude writes a
  self-contained prompt from the conversation and the code, shows it to you,
  and adds it after your OK. If the project has uncommitted changes, it
  lists them and offers to commit them first, with a proposed message.
- **The board.** Press "New task", pick the project folder (type to search
  your projects, or type a path), say in a few sentences of your own what
  Claude should do, choose a priority, and press **Add to the queue**. Claude
  writes the prompt from your description ([below](#the-new-task-form)).
- **The command line.**

  ```bash
  claude-backlog add -p high "Migrate src/api to the v2 client; run the tests after each module"
  claude-backlog add -C ~/projects/site task.md     # a task file, see below
  echo "..." | claude-backlog add -C ~/projects/site -
  ```

  `add` prints a note when the project has uncommitted changes, and adds
  the task anyway.

A task starts from the last commit of the main branch, also when another branch is
checked out. To start from another one, choose it in **Start from**, or use
`add --base BRANCH`; the task is then merged into that one too. Uncommitted changes in your
checkout are not part of it, and merging its branch later can conflict
with them. Commit them first if the task needs them.

#### The New task form

![The New task form: the project folder, the description, the priority, where to start from, the agent, the model and the weekly budget](docs/images/new-task.png)

The task is on the board at once, and its card says "Claude is writing the prompt".
This happens in the background, usually in 10 to 20 seconds. It is one call (Sonnet at
low effort by default; see Settings) with an outline of the project that the board
gathers itself: the file list, README, CLAUDE.md, the build and test commands, and the
files that match your description. So the prompt has real paths and the project's own
test commands.

- **Questions about the prompt.** Where your description leaves something open, the
  prompt makes an assumption, and the card says "1 question from Claude". The task's
  panel shows the question with that assumption. Answering is optional: an answer is
  added to the prompt, and **Save answers** with an empty field accepts the assumption.
  Only when a question blocks the task (for example goals that contradict each other)
  does it wait on hold for your answer.
- **Changing it later.** You can read and change the prompt in the panel, tab
  **Prompt**; the task's model, effort, limits and other settings are in the tab
  **Settings**. "Default" there names the value from the board's Settings, or else from
  Claude Code's own, when it can be told.
- **The model** is chosen from those that Claude Code (or Codex, for a task of Codex)
  has on this computer, the older ones under "More models". One that is not in the list
  can be given with `claude-backlog add --model`.
- **Write it myself** skips the call: you fill in the prompt template.
- **Commit now** is there when the project has uncommitted changes. It lists the changed
  files and commits them all on the current branch with the message you write (your git
  identity, your hooks; files in `.gitignore` stay out).

#### What is in a prompt

The prompt template asks for what guides on unattended coding agents agree
on: **Goal** (and why), **Context** (where to start, how to run it),
**Constraints** (what must not change), **Done when** (observable results,
each with the command that checks it), **Milestones** for long tasks, and
**When unsure** (which choices Claude may make alone and which to ask you
about, if the task may ask). You can change it in Settings; `claude-backlog template` prints it.

claude-backlog adds its own rules to every prompt: who decides (below),
record the progress in `STATE.md` after each step and before every long
operation, so little is lost when the task is stopped, work in small
checked steps and commit them on the task's branch only, do not weaken
tests to make them pass, and finish with a `SUMMARY.md`. What only you can
do, such as a login, is at its top. After the work and the checks, "Left
open" always says what is unfinished or not checked and which problems were
found but not fixed ("None" if there is nothing). At the end are the choices
the task made itself.

### Who decides

**Decisions** in the new task form, in the task's Settings tab, in `add --decisions` and
in a task file says what happens at a decision. The default is in Settings, "New tasks".

- **Decide itself** (`auto`, the default): the task takes the best option, goes on and
  reports it with the reason. It leaves nothing for you to decide. Where data could be
  lost or a step cannot be undone, it takes the safe way.
- **Stop and ask me** (`ask`): at an important decision the task finishes what does not
  depend on it, then goes On hold with its questions, and the next task starts. The card
  and the **Inbox** show them. Each has 2 to 4 answers to click, with the recommended one
  marked, and a field for your own. When all are answered the task goes back to the top of
  its priority group and continues the same session.

This is about decisions, not permissions: in both, a task changes only its own worktree
and never pushes or merges. The tab **Choices** of the task's panel keeps your answers
and the choices the task made. Reports from before this had "Decisions for me"; for those
the tab is named **Decisions**, and **Mark as settled** works as before.

### Steps

Every task also keeps a list of its steps in `STATE.md` (a section `## Steps`
with `- [x]` and `- [ ]` lines), and the board shows it. The card of a running
task has a bar with one segment for each step and "3 of 6" beside it; **Overview**
in the task's panel shows the same steps with ticks. It shows steps, not time:
there is no estimate of the time left. When a task does not write the list, leaves
steps open or ticks everything only at the end, Overview says so.

### Order and priority

The queue runs top to bottom: High first, then Normal, then Low. Drag cards
to reorder them or move them between groups, or use **Top** on a card (**Run
next** in the task's panel). A card dropped on Running starts at once, and a
running one dropped on On hold is paused. Cards on hold do not run. A task that
is not finished keeps its place in the queue; tasks do not take turns.

### Start the queue

- **Run now** on the board (or `claude-backlog go`). The small menu next to
  it starts a run that takes no new task after a given time.
- **Run now** on one task, in its panel: that task starts at once, also
  while others run ("Several tasks at once", below).
- **When you are away**, if "Start when I am away" is on: when the
  screensaver has been on for the set number of minutes. When you come back,
  a run that started this way stops at once; the task goes back to the queue
  and continues from its notes next time. (Settings can let it finish the
  current task instead.) **Stop after this task** does not change that; **Keep
  running** makes the run yours. A run you started with Run now is not stopped
  when you come back.

The queue stops when the week is used up, when it is
empty, when claude-backlog was updated and the service not restarted yet, or
when you press **Stop after this task** or **Stop now**. When
the tasks left have spent their budgets, or their model is at its weekly
limit, it waits for the first one that may go on.

To stop one task without stopping the queue, press **Pause** on its card:
it goes On hold, marked "Paused by you", and the other tasks go on. Its
branch keeps what it has done. **Resume** on the paused card puts it at the
top of its priority in the queue and starts the queue if it is idle.

Leave the laptop lid open: closing it suspends the computer even while the
queue runs. The board warns you when the computer would go to sleep before
the away delay is reached.

### How much the tasks may use

The limits are one pool for claude.ai, Claude Code and the queue: a 5-hour
window and a week. **Every percentage on the board is the whole account's:
your own use and all the tasks together.** A task normally works until it is
finished or a limit for all tasks stops it. Its weekly budget is a safety net
against a task that goes round in circles:

| | 5 hours | Week | Whom it stops |
|---|---|---|---|
| **All tasks**: up to where | 80%: 20% is kept for you ("Keep for me"); the next task also waits for the clock | all that is not kept for you now ("Keep for me") | every task |
| **Budget** of a task: how much | none | 25% | only that task |

Whichever is reached first stops the task, **a running one too**. Its files
stay, and it later goes on with the same session; such a stop does not
count as an attempt. With 20% kept for you now and a budget of 25%, a task that
starts at 40% stops at 65%, and one that starts at 70% stops near 80%.

- **5 hours, keep for me**: the part of every 5-hour window that the tasks leave
  alone. Where it begins is the ceiling: at it the tasks wait for the window's reset. They do not work above
  it, but the usage itself can still pass it, because you use Claude too.
  *Automatic* (the default) keeps 20%, with [the clock](#the-clock-of-the-5-hours) for
  the next task. *Set by you*: as soon as you change the number, the clock holds nothing, and
  the tasks start one after another up to the part that is kept; 0 keeps nothing. It
  holds until you go back to automatic, also after a reset of the window.
- **Week, keep for me**: the part of the week that the tasks leave alone, and the only
  common setting for the week. The number on the board is exactly what is kept.
  *Automatic* (the default) goes by days of 24 hours from the weekly reset and
  keeps 86, 71, 57, 43, 29, 14 and on the last day 10% of the week, and nothing in
  the last 10 hours. The tasks stop at the rest, counted over everything used in
  the week, by you and by them, so what was not used on one day is there on the
  next. How much of it was yours does not change what is kept. *Set by you*: as soon
  as you change the number, exactly that much is kept, until you change it again, go
  back to automatic, or the week resets. The tasks go on when 2 points are free. If
  you want to give them more room now, lower "Keep for me"; the board warns you when
  it leaves the tasks less than 10% of the week.
- **A little early**: usage is read every 90 seconds, so the tasks stop 3
  points before the 5-hour ceiling and 1 before what is kept for you (both in
  Settings). When nothing is kept any more they stop at 99%. With fewer than
  2 points free below that, the week is used up: the queue stops. After the
  reset it goes on by itself if you are away then, also when you have been away
  since before it; otherwise with Run now or when you leave.
- **Weekly budget** of a task (default 25%): how much of the week the task
  may use, over all its attempts. At its budget the task rests ("Weekly
  budget or model limit reached; tries again Mon 09:00") and the next one
  starts; it counts from 0 again after the reset. What you use while a task works counts
  towards it too, because Anthropic reports only the whole account's usage.
  So what a task used is an estimate, shown with a tilde: "~4%".
- **Use what I leave unused** (on for new tasks): the task may go past its
  own weekly budget while the week has room for tasks. It never goes past the
  5-hour ceiling or what is kept for you. So while it is on, the weekly budget
  does not stop a task that goes round in circles; its number of 5-hour windows
  does.

If the usage cannot be read, nothing starts, and a running task stops when the
last figure is older than 10 minutes. The queue tries again after half an hour, up to
three times in a row, and then stops.

When you reset your usage early, the board and the tasks take over the lower figure
after Anthropic has given it twice, at least 5 minutes apart, so one wrong figure
cannot let the tasks spend your week. What is kept for you stays kept.

#### The clock of the 5 hours

On automatic the queue does not run ahead of the time. When 83% of the 5 hours is used
but only 36% of their time has passed, the running task finishes, and the next one
starts when 83% of the time has passed, or at the reset. The menu says when: "Next task
starts at about 12:30". More use meanwhile, yours or a task's, moves that time later,
never past the reset. While less than 20% is used, nothing waits.

- The clock never stops a running task; only the ceiling does.
- An unfinished task that goes on does not wait for it, and neither does a task that you
  start with its own **Run now**. Run now for the queue and "Start when I am away" do.
- To let the queue go on at once, move the handle on "5 hours".
- Claude and Codex each have their own window: when one waits, the other can go on, and a
  task for either agent goes to the free one. A plan without a 5-hour window has no clock.
- While a task waits, the queue is still running, so the computer stays awake. The usage
  is read again every 5 minutes. If it cannot be read, no task starts: the queue asks
  every minute for an hour, then waits half an hour, up to three times, and stops.

#### The bars in the menu

The menu shows both windows ([picture](#keep-your-share-of-the-limits)). The color of a bar
is its used percentage: green at 0%, amber at 50%, red at 100% of the limit, wherever
the handle stands.

- **The handles.** Both are "Keep for me": drag one to the left to keep more. The
  stripes from the handle to the end are what is kept for you; the tasks may use
  everything before them.
- **The clock.** The thin mark is the part of the window's time that has passed. It is
  no handle, and it is there while the window is open. Only the one on "5 hours" holds
  tasks, and only on automatic.
- **Half.** The small gap in each bar is at 50%.
- **Saving.** A new value is saved when you release the handle. The arrow keys move it
  too, and save one second after the last key, or at once with Enter; Escape before that
  puts it back. A balloon next to the control confirms the change for a moment. If it
  could not be saved, the balloon is red and says why, and the old value comes back.
- **Automatic or yours.** On automatic the handle of "Week" moves by itself, and the one
  of "5 hours" keeps 20%. When you have set a number, its handle is colored, and a
  round arrow next to "Keep for me" goes back to automatic. Your number
  for the week holds until the weekly reset, the one for the 5 hours until you go back.

Both settings are in Settings too, where you can type a number.

#### What one task used

A task's **Usage** tab shows what it used against its weekly budget ("This week ~4% of
25%") and how many 5-hour windows it has used up. Both limits are set in its tab
**Settings** and can be changed while the task runs, without a restart. The tab also says
what the task used in all and in each attempt.

Once 10 tasks have finished, it also says what a task will probably use before it
starts, and afterwards whether it used more or less than that. The forecast is for
information only; it starts and stops nothing.

A card that waits says which limit it waits for and when it goes on.

#### Usage that would be lost

A full 5-hour window costs about 7-8% of the week, whatever the model, so the
account can spend only about 1.5% of the week per hour.

Usage that is left when a 5-hour window resets is lost, although tasks may wait.
The board records when one more task could have started near the end of a window,
and Statistics sums up what that would have saved in the last 28 days: how
much of the week would really have been saved, and how much only used earlier.
**These windows** under the line lists them. It only records: no extra task is
started.

#### How long a task may work

**Max 5-hour windows** is the number of 5-hour windows a task may use in all
(default 6, in Settings; or per task). The task works until the window is used up, waits for the reset, and goes on in
the next one; the other tasks wait for it. If it is not finished after its
last window, it goes to Needs attention ("Not finished after 6 five-hour
windows. Run again to continue.") and the next task starts. The weekly budget
protects against spending too much, this against a task that never ends. To
let another task go first, pause the long one or put it on hold.

- A window counts when the task got at least half of it: of the usage the
  5-hour ceiling allows, or of its five hours. So a task that starts shortly
  before the ceiling does not lose a window. Smaller parts add up, and count
  as one window when they make a whole one.
- The windows used stay counted over Pause, Stop and the weekly limits. **Run
  again** starts a new count.
- You can change the number at any time, also while the task runs.

#### Continuing the session

The next attempt of a task that did not finish (its windows or budget used up, the
weekly limit, Stop now, Pause) continues the Claude session the previous attempt left.
So agents that session started can be continued instead of starting over.

An attempt starts a new session instead:

- when it is the task's first;
- when the previous one ended done or needing attention, except when it used up its
  5-hour windows: **Run again** then continues the session;
- when you changed the task's prompt since;
- after **Start fresh next time** in the task's panel, under More.

A click on the attempt in the task's Usage tab shows which it was.

"Continue the previous session" in Settings (on by default) turns this off for all
tasks. A task can override it with its own "Continue the previous session" (Default, On
or Off) in the new task form or its panel. Off suits a task made of small independent
steps, where `STATE.md` holds all it needs.

### Tasks done by Codex

A task can be done by OpenAI's Codex CLI instead of Claude: choose the agent
in the new task form or the task's panel, give `--agent codex` to
`claude-backlog add`, or `agent: codex` in a task file. **Either** lets the
queue use whichever agent has usage left: when the week of the task's agent is
used up, its budget there is spent, or its usage cannot be read, the
task goes on with the other agent (in a new session, from its `STATE.md` and
branch). A task for Claude or for Codex always keeps that agent.

An agent is only given a model of its own. When the task's model, or the one in
Settings, is one of the other agent's, the task starts with this agent's default
model, and the tab Usage says so at the session of the attempt.

A task that names no agent is done by the one under "New tasks" in Settings
(Claude by default). Codex has a weekly pool of its own, so Settings has a "keep
for me" for Codex too: a permanent share (50% by default) that shrinks as its week
goes by and as you use it; a task's budget counts in the pool of the
agent that does it. The usage of Codex is read with cclimits and shown under the
usage bars when Codex is signed in or a task uses it. Plans without a 5-hour
window (some ChatGPT plans have only a weekly one) work too: the 5-hour ceiling and the clock
do not apply there, and
each of the task's "Max 5-hour windows" is 5 hours of work. A free ChatGPT plan
may not include the Codex CLI or may allow very little; the board then shows
what cclimits reports.

`claude-backlog install` also puts the backlog skill where Codex finds it
(`~/.agents/skills/backlog/`, called with `$backlog`) when `codex` is
installed.

### Several tasks at once

"Parallel tasks" (default 1) says how many tasks run at the same time. Change it
with - and + in the menu, or in Settings; a lower number stops no task. They
share the same 5-hour window and weekly pool, so they do not get more usage
between them, but a long task no longer holds up the short ones.

**Run now** on a queued task starts it at once, also when all these places are
taken: at most 2 tasks above the setting. It then runs like every other task,
and the queue starts no new one until fewer than "Parallel tasks" run. When the
task cannot start, it goes to the top of the queue and the message says why: the
queue is stopping, its agent has no usage left in this run, 2 extra tasks run
already, or a running task waits at a limit that this one would only wait at
too.

Tasks of the same repository can run together, each in its own worktree and
branch, but two that change the same files may give a merge conflict later. So
the board compares the files that their prompts name and that their branches
have changed, with no model involved:

- The queue leaves out a task that shares a file with a running one, or when no
  files are known for one of them. Its card says for whom it waits, and the next
  task that fits starts instead.
- Run now shows the files and lets you choose: **Start now**, **Start after it**
  or Cancel, which changes nothing: a task on hold stays on hold.

So name the files in your prompts when you want tasks of one project to run
side by side. Two tasks in the same folder outside git never run together.

Each task keeps to its own weekly budget, so parallel tasks do not take each
other's share, and all of them stop at the same limits. **Live runs** shows what
each running task used against its budget.

### Results

Finished tasks appear under **Done**, marked "new" until you open them. The
task panel shows Claude's `SUMMARY.md`, the commits and the diff of its
branch, every attempt with its log, and the command to merge the branch:

```bash
git -C ~/projects/site merge backlog/migrate-the-api-client-to-v2-1
```

Or press **Merge into main** (the task's base branch) at the bottom of the
panel, also from the phone. It merges with a merge commit, your git hooks
and your git identity, and never pushes. The board offers it only when the
merge is safe: the base branch is checked out in the project folder, no
tracked file has uncommitted changes, no merge or rebase is unfinished
there, and the merge check finds no conflict. Otherwise the panel says
which of these is in the way. If the merge still fails (a hook says no),
it is undone; should something be left in your checkout, the message names
the files.

The card of a finished task says where its work is: **Ready to merge**, **Needs update**
(merging would conflict), **Included in** another task, or merged. Merging only merges: the
worktree and the branch stay, and the panel then has a button for each thing that is left,
which names what it removes. Archive asks first when the work is not merged.

When a task is done, the packages that it installed (virtual environments and
`node_modules` that git ignores) are removed from its worktree and its `tmp`
folder, because they can take 1 GB per task. To try the result there, install them
again, for example with `uv sync` or `npm ci`. Everything else stays.

Archiving a task removes its worktree and keeps the branch. Delete removes the
task's folder too, with its prompt, notes, report and logs; the branch stays. Once a
task is merged you can delete its branch, with `git branch -d` or **Delete the branch**:
the panel still shows its commits, files and diff. When the
worktree has work that is on no branch (files that are not committed, a merge
that is not finished), Archive, Delete and Delete the branch name it and
ask first. A task whose work could not be committed on its branch needs
attention and says why.

**Remove merged worktrees** in List frees the space of the tasks that are merged, also
those that you merged in a terminal, and keeps the tasks on the board. Only the worktrees
go: the branches, commits, logs and reports stay. It shows first what it would remove and
what it keeps and why, for example work that is not merged or not committed, or files that
git ignores and that are not caches or installed packages. It is for the project chosen in
the menu, or for all of them. In a terminal, `claude-backlog clean` shows the same list,
and `claude-backlog clean --yes` removes them.

Every run also
writes a report (`claude-backlog report`) and shows a desktop notification
when the queue stops.

A folder that is not a git repository works too: the task then runs in the
folder itself, without a branch.

### Several tasks on the same project

Each task's branch starts from the base branch as it is when the task
starts, so two tasks on the same project do not see each other's work
unless you merged the first one in between. That keeps every branch
independent: you can merge or drop each one on its own.

- When a task builds on another one, set **Start from** to "after" that
  task (or `add --after ID`). It waits in the queue until the other task is
  done, then starts from that task's branch, so merging it brings in both. Its base
  branch is that of the other task, unless you give another one.
  If you archive the other task before it is done, this one does not start: run
  that one again, or take it out of "Start after" in the tab Settings.
- The project folder, the base branch and "Start after" are fixed as long as the
  task has a branch. To begin anew with others, use **Delete the branch** first.
- The board checks every finished, unmerged branch against its base branch
  and against the other finished branches of the same repository (with
  `git merge-tree`, which touches no files; git 2.38 or later). A card that
  would conflict with the base branch says "Needs update", and the task panel lists the
  files of every conflict.
- A conflict is not a failed task, and you need not resolve it by hand:
  **Update with Claude** (a conflict with the base branch) or **Combine
  with Claude** (a conflict with another task's branch) queues a follow-up
  task that starts from the task's branch, merges the other branch into
  it, resolves the conflicts and runs the checks. Claude does it, also when
  the default agent is Codex. You then review and
  merge that task's branch, which brings in the original one.
- Before a task runs, its card warns when its prompt names files that
  another unmerged task changes ("May change the same files as ..."), and its
  panel has a **Start after it** button. The new task form lists the tasks of the
  project that are not merged yet, and `/backlog` checks them with
  `claude-backlog list -C <folder>`.

### From your phone

1. Install Tailscale on the computer and the phone, logged in to the same
   account, and start it (`tailscale up`).
2. Run `claude-backlog install --phone`. It runs
   `tailscale serve --bg --https=443 http://127.0.0.1:8766` once; this
   persists across reboots.
3. On the board, open Settings, enter your Tailscale login, and scan the QR
   code with the phone. Add the page to the home screen.

<img src="docs/images/phone.png" alt="The board on a phone: the usage limits, the names of the columns and the running tasks" width="260">

On the phone one column fills the screen: slide to the next one, or tap its name.
Each card in the queue has Top, Up, Down and Hold buttons.

### Messages on your phone

The board can tell your phone when a task is finished, needs attention, waits because of
a limit or goes on again, and when the 5 hours or the week come near what is kept
for you (10% and 5% before the tasks stop, or as you set it) or reach it. It uses [ntfy](https://ntfy.sh) and does not need Tailscale.

1. On the board, open Settings and press **Set up** under "Messages on the phone". It makes
   a long random name for your messages. Who knows the name can read them, so treat it
   like a password; **New name** replaces it.
2. Install the ntfy app on the phone, allow its notifications, and scan the QR code on the
   board with the camera. If nothing opens, tap + in the app and enter the name.
3. Press **Send a test**, and choose what you want to hear about.

It is off until you set it up. The messages go through the server in the address:
the title of the task, what happened and a short note, but no prompts, files or questions.
If you set a Tailscale login, a tap on a message opens the task, and the server also sees
the board's address in your tailnet. For an ntfy server of your own, enter
the address of a topic there.

## Safety

Claude runs unattended with `--dangerously-skip-permissions`: nobody is
there to approve its actions, so it can run any command as you. Codex runs
the same way, with `--sandbox danger-full-access` and no approvals. Keep that
in mind when you write tasks.

- Each task works in a separate git worktree on its own branch. Claude is
  told not to push, merge or touch anything outside the worktree and its
  task folder, and the branch is only merged when you do it (with git, or
  with the board's Merge button, which checks first that your checkout is
  clean and the merge has no conflict).
- When Claude writes a task's prompt on the board, it gets no tools and
  no MCP servers (`--tools ""`, `--strict-mcp-config`): it only reads the
  outline of the project that the board puts in the request.
- The board listens on `127.0.0.1` only and refuses requests from other web
  pages, because anyone who can use it can make Claude run commands.
- A task's report loads nothing from the network when you open it: its images
  are links, and its web links open in a new tab.
- Phone access goes through `tailscale serve` to your own devices, and only
  the Tailscale login set in Settings gets in, at the computer's own address
  (`https://<machine>.<tailnet>.ts.net`): requests under any other name are
  refused, so no web page can read the board through the phone port. Never expose the board with
  Tailscale Funnel or an open port.

## Commands

```
claude-backlog install [--phone]     install the service, the /backlog skill and a launcher
claude-backlog uninstall             remove them (your tasks stay)
claude-backlog open                  open the board in the browser
claude-backlog add [-C DIR] [-p high|normal|low] [-t TITLE] [--hold] [--after ID] [--base BRANCH]
                   [-m MODEL] [-e EFFORT] [-w N] [-b PCT] [--agent claude|codex|either]
                   [--use-leftover | --no-use-leftover] [--resume-session yes|no]
                   [--decisions auto|ask] [--written-by MODEL] [--written-effort LEVEL]
                   PROMPT | FILE | -
claude-backlog list [-a] [-C DIR]    the queue, what runs, what needs attention;
                                     -C: the tasks of DIR's repository not merged yet
claude-backlog go [--until HH:MM]    start the queue now; exit code 1 and the reason
                                     when it does not run
claude-backlog stop [--now]          stop after the running tasks, or now
claude-backlog pause ID              stop one running task now and put it on hold
claude-backlog resume ID             back to the top of its priority; starts the queue if idle
claude-backlog clean [-C DIR] [-y]   worktrees of merged tasks: show them; -y removes them
claude-backlog export ID             print a task as a task file
claude-backlog report                print the latest run report
claude-backlog template              print the prompt template
claude-backlog serve [--port N]      run the service in the foreground
```

`--written-by` and `--written-effort` name the model that wrote the prompt, and its
effort; the task's tab **Prompt** shows them. Without them, you wrote it.

`pause`, `resume` and `export` take the task's id or only its number, the one the
board shows: `claude-backlog pause 141`.

### Task files

A task can also be written as a Markdown file with front matter:

```markdown
---
title: Migrate the API client to v2
project: ~/projects/acme-app
priority: high
model: opus
effort: high
max-windows: 3
---
Migrate every call in src/api/ from the v1 client to the v2 client. ...
```

Other fields: `status: hold`, `budget` (weekly %), `use-leftover: yes|no`,
`resume-session: yes|no`, `agent: claude|codex|either`, `decisions: auto|ask`,
`base-branch`, `after` (the id of a task to start after), and `written-by`,
`written-effort` and `prompt-edited: yes`, which say who wrote the prompt. `max-windows` is the
total for the task; in an older file with `max-attempts` too, the product of
the two is. Without `project`, `add` uses the git root of the
file's folder.

## Where things are

- Data: `~/.local/share/claude-backlog/` (or `$CLAUDE_BACKLOG_HOME`): the
  database with the copies made before a migration, each task's folder (`tasks/<id>/` with the prompt, `STATE.md`,
  `SUMMARY.md`, logs and `session-id`, the session the next attempt
  continues), the worktrees and the reports.
  Only you can read the folder (mode 0700).
- One service works with a data folder: a second `claude-backlog serve` on the same
  data refuses to start. `go`, `stop`, `pause`, `resume` and `open` find the service of
  their own data folder, whatever port it has.
- Service: `~/.config/systemd/user/claude-backlog.service`; restart it with
  `systemctl --user restart claude-backlog`, logs with
  `journalctl --user -u claude-backlog`.
- `$CLAUDE_BACKLOG_NIGHTSHIFT` overrides how claude-nightshift is run.

## How it fits with claude-nightshift

claude-nightshift runs **one** task across 5-hour windows within a weekly
budget, and says through its exit code why it stopped. claude-backlog owns
everything around it: the queue, the board, starting and stopping, worktrees
and reports. It never decides anything from usage figures itself.

Both live in this repository: claude-backlog at the root, claude-nightshift
in [nightshift/](nightshift/) (a uv workspace). nightshift is still a
package of its own and works without the board. The board runs it as a
separate process and talks to it only through its options, exit codes,
files and an events file, never by reading its log; `claude-nightshift
--capabilities` tells the board whether the two belong together.

The design is in [docs/design.md](docs/design.md).
A detailed user guide in Bulgarian is in [docs/guide.bg.md](docs/guide.bg.md), and a
tutorial in Bulgarian on sharing the week with the tasks (budgets, your
share, the limits) in [docs/tutorial.bg.md](docs/tutorial.bg.md).

## Development

```bash
git clone https://github.com/SciScend/claude-backlog
cd claude-backlog
uv sync --extra dev
uv run pytest                               # the tests of both packages
uv run ruff check src tests nightshift demo

# Try it without installing: with a data folder of its own, next to an installed board
CLAUDE_BACKLOG_HOME=$(mktemp -d) uv run claude-backlog serve --port 18765
```

To run the service from your checkout, install it editable; the
claude-nightshift of the checkout comes with it, editable too:

```bash
uv tool install --force -e .
claude-backlog install
```

After that, a code change needs only a restart:

```bash
systemctl --user restart claude-backlog
```

The update command in "Update and restart" installs from GitHub and replaces
the editable install; run the lines above again after it.

The tests need neither Claude nor a desktop: a fake nightshift script plays
each exit code. See [CONTRIBUTING.md](CONTRIBUTING.md).

## License

MIT, see [LICENSE](LICENSE).
