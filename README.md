# claude-backlog

A backlog board for Claude Code. Put long tasks that Claude can do on its
own into a queue, each with a prompt and a priority. When you leave, Claude
works through them one by one, each on its own git branch, and stops at the
share of your weekly limit that you choose.

![The board: tasks on hold, the queue in three priority groups, the running task, and what is done or needs attention](docs/images/board.png)

> claude-backlog is an independent open-source tool. It is not made or
> endorsed by Anthropic. It runs Claude Code with your own login and
> subscription.

**Status:** alpha (0.1.0). Linux with systemd.

## What it does

- **A board in the browser**, on your own computer: On hold, Queue (High,
  Normal, Low), Running, Done and Needs attention. Drag a card to change its
  priority; click it to read the prompt, the log, the result and the diff.
- **Runs while you are away.** Press **Run now** before you leave, or just
  walk away: when the screensaver has been on for a while (15 minutes by
  default) the queue starts by itself, and it stops when you come back.
- **Stops at a weekly limit you set** (50% by default), so the rest of the
  week stays yours.
- **One task at a time, each on its own branch.** Every task runs in its own
  git worktree on a branch `backlog/<task>`. Your working copy is never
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

<img src="docs/images/phone.png" alt="The board on a phone: tabs for the columns, large buttons to move a task" width="260">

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

## Using it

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
  Claude should do, choose a priority, and press **Add**. The task is on
  the board at once, marked "drafting", while Claude writes the full prompt
  in the background, usually in 10 to 20 seconds: one call (Sonnet at low
  effort by default; see Settings) with an outline of the project that the
  board gathers itself (the file list, README, CLAUDE.md, the build and
  test commands, and the files that match your description), so the prompt
  has real paths and the project's own test commands. Where your
  description leaves something open, the prompt makes an assumption, and
  the card lists the question with that assumption; answering is optional
  and adds your answer to the prompt. Only when a question blocks the task
  (for example goals that contradict each other) does it wait on hold for
  your answer. You can read and change the prompt on the card. Or press
  "Write it myself" and fill in the prompt template.
  If the project has uncommitted changes, the form says so and offers
  **Commit now**: it lists the changed files and commits them all on the
  current branch with the message you write (your git identity, your
  hooks; files in `.gitignore` stay out).
- **The command line.**

  ```bash
  claude-backlog add -p high "Migrate src/api to the v2 client; run the tests after each module"
  claude-backlog add -C ~/projects/site task.md     # a task file, see below
  echo "..." | claude-backlog add -C ~/projects/site -
  ```

  `add` prints a note when the project has uncommitted changes, and adds
  the task anyway.

A task starts from the last commit, so uncommitted changes in your
checkout are not part of it, and merging its branch later can conflict
with them. Commit them first if the task needs them.

The prompt template asks for what guides on unattended coding agents agree
on: **Goal** (and why), **Context** (where to start, how to run it),
**Constraints** (what must not change), **Done when** (observable results,
each with the command that checks it), **Milestones** for long tasks, and
**When unsure** (which choices Claude may make alone and which to leave for
you). You can change it in Settings; `claude-backlog template` prints it.

claude-backlog adds its own rules to every prompt: work without asking,
keep progress notes in `STATE.md` so the work can be resumed, work in small
checked steps and commit them on the task's branch only, do not weaken
tests to make them pass, and finish with a `SUMMARY.md` that lists the
decisions left for you.

### Order and priority

The queue runs top to bottom: High first, then Normal, then Low. Drag cards
to reorder them or move them between groups, or use "Run next" on a card.
Cards on hold do not run. Within one run every queued task gets a turn
before any task gets a second one.

### Start the queue

- **Run now** on the board (or `claude-backlog go`). The small menu next to
  it starts a run that takes no new task after a given time.
- **When you are away**, if "Start when I am away" is on: when the
  screensaver has been on for the set number of minutes. When you come back,
  a run that started this way stops at once; the task goes back to the queue
  and continues from its notes next time. (Settings can let it finish the
  current task instead.) A run you started with Run now is not stopped when
  you come back.

The queue stops when the week's usage reaches "never above", when it is
empty, or when you press **Stop after this task** or **Stop now**. When
the tasks left have spent their weekly budgets, it waits for the first one
that may go on.

To stop one task without stopping the queue, press **Pause** on its card:
it goes On hold, marked "paused by you", and the other tasks go on. Its
branch keeps what it has done. **Resume** on the paused card puts it at the
top of the queue and starts the queue if it is idle.

Leave the laptop lid open: closing it suspends the computer even while the
queue runs. The board warns you when the computer would go to sleep before
the away delay is reached.

### How much of the week the tasks may spend

The weekly limit is one pool for claude.ai, Claude Code and the queue, and
it resets at a fixed time each week. A full 5-hour window costs about 7-8%
of the week, whatever the model, so the account can spend only about 1.5%
of the week per hour. Three numbers decide what the queue may take:

- **Weekly budget** of each task (default 15%, about two windows): what
  the task may spend of the week, over all its attempts. It starts again
  at the weekly reset, so an unfinished task goes on in the new week.
  When it is spent the task rests ("Weekly budget spent; tries again
  ...") and the queue goes on with the next task.
- **Keep for me** (Settings, default 50%): your own share. Only the part
  you may still need is kept: it shrinks as the week goes by. What you did
  not use is *released*, a little every day, and a task with **Use what I
  leave unused** checked may go past its budget with it. In a week when
  you use your share, nothing is released.
- **Never above** (Settings, or drag the marker on the usage bar; default
  95%): the hard ceiling on the week's usage.

The **5-hour window limit** of a task (Settings for new tasks, default 100,
that is no limit) does the same for the 5-hour window: with 50, the task
works in a window only while the window's usage is below 50%, then waits
for the window's reset and goes on in the next one. Your own use counts
too, so half of every window is left for you, however much of it you have
used. Meanwhile the card turns grey, counts down to when the task goes on,
and says "Waiting until ..., for the 5-hour reset (the task's window
limit)"; the status line at the top says so too. The time the task has
worked stands still during such a wait, so the card, the Attempts table and
the report give only the time Claude worked. With 50 a window costs about half of the usual
7-8% of the week, so a weekly budget lasts about twice as many windows.

The budget, "Use what I leave unused" and the 5-hour window limit of a
running task can be changed
in its panel, and the settings at any time; nightshift picks the change up
before its next session. The header shows how the week is shared:
`5h 12% (2h05m) | 7d 38% (3d19h) | never above 95% | kept for me 21% |
released 6% | max ~28% by the reset`. Click "kept for me" to change your
share. The Usage tab of Settings shows the week as a bar (your share, the
tasks' budgets, what is free, the part above "never above"), and a task's
overview shows it as a ring chart, with what was spent so far inside. The
figures are estimates: usage comes in whole percent, and your
own use of Claude while a task is in a session counts partly towards it.

Each attempt at a task may use two 5-hour windows by default (a window
stopped at the 5-hour window limit counts as one). This is the length of a
task's turn, not a spending limit: a task that is not finished goes back to
its place in the queue, the other tasks get their turn, and it is tried
again, up to three attempts, after which it needs your attention.

The next attempt of a task that did not finish (its windows or budget used
up, the weekly limit, Stop now, Pause) continues the Claude session the
previous attempt left, so agents that session started can be continued
instead of starting over. An attempt starts a new session instead when it
is the task's first, when the previous one ended done or needing attention
(except "not finished after N attempt(s)": **Run again** then continues the
session), when you changed the task's prompt since, or after **Start fresh** in the
task's panel. The Attempts table in the panel shows which it was. Turn it
off for all tasks with "Continue the previous session" in Settings, Queue
(setting `resume_session`, on by default). A task can override it with its
own "Continue the previous session" (Default, Yes or No) in the new task
form or its panel: No suits a task made of small independent steps, where
`STATE.md` holds all it needs. It needs a claude-nightshift
with `--resume-session` and `--session-file`; with an older one every
attempt starts a new session, as before.

### Tasks done by Codex

A task can be done by OpenAI's Codex CLI instead of Claude: choose the agent
in the new task form or the task's panel, give `--agent codex` to
`claude-backlog add`, or `agent: codex` in a task file. **Either** lets the
queue use whichever agent has usage left: when the task's agent reaches
"never above", its budget there is spent, or its usage cannot be read, the
task goes on with the other agent (in a new session, from its `STATE.md` and
branch). A task for Claude or for Codex always keeps that agent.

Codex has a weekly pool of its own, so Settings, Usage has a "keep for me"
and a "never above" for Codex; a task's budget and window limit count in the
pool of the agent that does it. The usage of Codex is read with cclimits and
shown under the usage bar. Plans without a 5-hour window (some ChatGPT plans
have only a weekly one) work too: the window limit does not apply there, and
"5-hour windows per attempt" counts 5 hours of work each. A free ChatGPT plan
may not include the Codex CLI or may allow very little; the board then shows
what cclimits reports.

`claude-backlog install` also puts the backlog skill where Codex finds it
(`~/.agents/skills/backlog/`, called with `$backlog`) when `codex` is
installed.

### Several tasks at once

"Parallel tasks" in Settings, tab Queue (default 1), says how many tasks run at the same
time. They share the same 5-hour window and weekly pool, so they do not get
more usage between them, but a long task no longer holds up the short ones.
Tasks of the same repository can run together, each in its own worktree;
two tasks in the same folder outside git never do.

Each task keeps to its own weekly budget, so parallel tasks do not take
each other's share. The running card shows what the task spent this week
against its budget.

### Results

Finished tasks appear under **Done**, marked "new" until you open them. The
task panel shows Claude's `SUMMARY.md`, the commits and the diff of its
branch, every attempt with its log, and the command to merge the branch:

```bash
git -C ~/projects/site merge backlog/migrate-the-api-client-to-v2-1
```

Or press **Merge into main** (the task's base branch) at the top of the
panel, also from the phone. It merges with a merge commit, your git hooks
and your git identity, and never pushes. The board offers it only when the
merge is safe: the base branch is checked out in the project folder, no
tracked file has uncommitted changes, no merge or rebase is unfinished
there, and the merge check finds no conflict. Otherwise the panel says
which of these is in the way. If the merge still fails (a hook says no),
it is aborted and nothing changes.

Archiving a task removes its worktree and keeps the branch. Every run also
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
  done, then starts from that task's branch, so merging it brings in both.
- The board checks every finished, unmerged branch against its base branch
  and against the other finished branches of the same repository (with
  `git merge-tree`, which touches no files; git 2.38 or later). A card that
  would conflict says so, and the task panel lists the files.
- A conflict is not a failed task, and you need not resolve it by hand:
  **Update with Claude** (a conflict with the base branch) or **Combine
  with Claude** (a conflict with another task's branch) queues a follow-up
  task that starts from the task's branch, merges the other branch into
  it, resolves the conflicts and runs the checks. You then review and
  merge that task's branch, which brings in the original one.
- Before a task runs, its card warns when its prompt names files that
  another unmerged task changes ("may change the same files as ..."), with
  a **Start after it** button. The new task form lists the tasks of the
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

On the phone the columns become tabs, and each card has Top, Up, Down and
Hold buttons.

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
- Phone access goes through `tailscale serve` to your own devices, and only
  the Tailscale login set in Settings gets in. Never expose the board with
  Tailscale Funnel or an open port.

## Commands

```
claude-backlog install [--phone]     install the service, the /backlog skill and a launcher
claude-backlog uninstall             remove them (your tasks stay)
claude-backlog open                  open the board in the browser
claude-backlog add [-C DIR] [-p high|normal|low] [-t TITLE] [--hold] [--after ID]
                   [-m MODEL] [-e EFFORT] [-w N|auto] [-b PCT] [--use-leftover]
                   [--window-limit PCT] [--resume-session yes|no] PROMPT | FILE | -
claude-backlog list [-a] [-C DIR]    the queue, what runs, what needs attention;
                                     -C: the tasks of DIR's repository not merged yet
claude-backlog go [--until HH:MM]    start the queue now
claude-backlog stop [--now]          stop after the running tasks, or now
claude-backlog pause ID             stop one running task now and put it on hold
claude-backlog resume ID            back to the top of the queue; starts the queue if idle
claude-backlog export ID             print a task as a task file
claude-backlog report                print the latest run report
claude-backlog template              print the prompt template
claude-backlog serve [--port N]      run the service in the foreground
```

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

Optional fields: `status: hold`, `budget` (weekly %), `use-leftover: yes`,
`window-limit` (5-hour %), `max-attempts`, `resume-session: yes|no`,
`agent: claude|codex|either`,
`base-branch`, `after` (the id of a task to start after). Without `project`, `add` uses the git root of the
file's folder.

## Where things are

- Data: `~/.local/share/claude-backlog/` (or `$CLAUDE_BACKLOG_HOME`): the
  database, each task's folder (`tasks/<id>/` with the prompt, `STATE.md`,
  `SUMMARY.md`, logs and `session-id`, the session the next attempt
  continues), the worktrees and the reports.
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
uv run ruff check src tests nightshift
uv run claude-backlog serve --port 18765    # try it without installing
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
