# claude-nightshift - usage guide

Run a Claude Code task autonomously for hours. Each time the 5-hour session
limit is hit, nightshift waits for the window to reset and resumes - so an
unattended stretch uses the session gaps that would otherwise be lost - while
keeping a single task from eating your whole weekly budget.

For Pro and Max plans. Nothing here spends tokens on bookkeeping.

---

## Quick start

```bash
claude-nightshift "fix all the failing tests"
```

That runs the task, waits out every 5-hour limit, and stops when weekly usage
reaches 70%.

Leaving it for a long unattended stretch - the case it is built for:

```bash
claude-nightshift -w auto --horizon 20h "migrate the API layer to v2"
```

Now it also refuses to spend more of the week than a 20-hour stretch is
entitled to.

---

## The two limits, and which one bites

| Window | What it is | What nightshift does |
|---|---|---|
| **5-hour** | Resets every 5 hours, all day | Waits it out and resumes. This is the loop. |
| **7-day** | Your weekly pool | Decides whether there *should* be another session at all. |

Within one stretch the 5-hour window decides how *long* you work; the weekly
pool decides how many *stretches* you get this week. They need different
controls, which is why there are two.

---

## Controlling weekly spend

### `-t, --threshold` - the wall

```bash
claude-nightshift -t 85 "long refactor"
```

Never start a session at or above this weekly percentage. Default 70. This is an
absolute ceiling: nothing below can raise it, and it is the right tool for
"always keep 30% in reserve for my interactive work".

On its own it answers *"am I out of weekly budget?"* - but not *"should this one
task be allowed to spend what's left?"*

### `-w, --max-windows N` - the boring, predictable cap

```bash
claude-nightshift -w 2 "big refactor"
```

At most two 5-hour windows, then stop, even if the threshold is nowhere near.
Use it when you know what a task is worth. When the last window is used up the
run exits `4` at once; it does not wait for a reset it may not use.

**Which windows count.** Only those the run got a fair part of, at least half.
The part is the larger of two figures: how far the window's usage rose during
the run's sessions, of what the window allows (`--window-threshold` less
`--window-margin`, or 100%), and the session time in the window, of 5 hours. So
a window that was more than half spent when the run came to it does not count.
Smaller parts are added up, each as at least a tenth of a window, and count as
one when they make a whole one, so the run still ends. A stay of less than 15
minutes is always such a smallest part. Without a 5-hour figure, a window that
ended on the limit counts in full.

**One count for several runs.** `--windows-used N` says how many of the `-w`
windows earlier runs of the same `--task-key` used. The run then goes on with
the count, and with the window the last run left unfinished. `windows` in
`--runs-json` is what each run added:

```bash
claude-nightshift -w 6 --windows-used 2 --run-id api-3 --task-key api "a task"
```

### `-w auto` - spread what's left over the time that's left

```bash
claude-nightshift -w auto --horizon 20h "big refactor"
```

This run is entitled to the share of the remaining pool that its horizon is of
the time before the weekly window resets:

```
allowance = weekly_remaining x (horizon / time_to_reset)
N windows = allowance / measured_cost_of_one_window
```

**Worked example.** 22% used, so 78% left; the weekly window resets in 3d 18h
(90h); you are away for 20h:

```
allowance = 78% x 20/90 = 17.3%     ->  run ceiling 22 + 17.3 = 39.3%
N         = 17.3% / ~8% per window  ->  2 windows
```

A 20-hour stretch could hold four 5-hour windows. `auto` deliberately takes two
and leaves the rest of the week alone. **That trade is the whole point** - if
you would rather have all four tonight, say `-w 4` or drop `-w` entirely.

### `--horizon` - the one input only you know

How long you are actually leaving it unattended: `20h`, `90m`, `2d`, or a bare
number meaning hours. Default `12h`. Only `-w auto` reads it.

The denominator is wall-clock time to the reset, not time you are *available*.
If you have 90h before the reset but only two 20h stretches in it, `auto`
under-allocates. That errs on the safe side - the slack stays available for your
daytime interactive use - but it is why `auto` can feel stingy. Raise
`--horizon`, or use an explicit `-w N`, when you want it to lean the other way.

### `--no-overshoot` - don't start what you can't finish

Weekly usage moves in lumps of roughly one window at a time. A plain threshold
can only notice you crossed it *after* a session already did. `--no-overshoot`
checks before starting: if `current + one window` lands past the ceiling, it
stops instead.

`-w` does not turn this on: within a few points of the ceiling it would refuse a start
that a capped run may make. Add the flag when you want both, or use it alone:

```bash
claude-nightshift -t 70 --no-overshoot "long task"
```

### `--min-window-left` - don't start in a window that's already gone

The threshold and the window budget both answer *weekly* questions. Neither
looks at the 5-hour window the next session would actually run in.

Start nine minutes before a 5-hour reset and you get a session that dies on the
limit having done nothing - and, before this flag existed, that stub was still
charged to the window budget. A `-w auto --horizon 10h` run that had budgeted
exactly one window would end after five minutes, having produced nothing.

So before each session the 5-hour window is checked too. If less than
`--min-window-left` percent of it is left, nightshift waits for the reset
instead of spending a budgeted window on it:

```
5-hour window is 100% spent (0% left, need 5%). Waiting for it to reset at
2026-09-04 15:40:00 (~9.5 minutes) rather than spending a window on it.
```

A wait is not a retry and not a window - it costs nothing but time. Three
consecutive waits that fail to clear the window means something is wrong with
the reading, so the session starts anyway rather than looping. With
`--window-threshold` it never does: above that limit the run keeps waiting.

`--min-window-left 0` disables the gate. An unreadable 5-hour figure, or one
with no credible reset time to wait for, reads as ready: this gate only blocks
on a number it has. With `--window-threshold` or `--window-budget` it is the
other way round: without a figure nothing starts.

**A stub is also not a window for accounting.** A session that hits the limit
within 15 minutes ran in a window that was already spent, so for `-w` it is
only a tenth of a window, and it is no sample of what a window costs. It does still
spend real weekly budget, so a tight run ceiling can still stop the run - which
is the other reason to leave this gate on.

### Two things worth knowing about `auto`

**It never quite empties the pool.** Each run takes a *share* of what remains,
so the remainder decays but never reaches zero. Slight systematic under-use, and
the price of never being caught out.

**The last day is generous.** As the reset approaches, `horizon / time_to_reset`
approaches 1, so the allowance approaches everything left. Use-it-or-lose-it,
automatically. Expect the first day of a weekly window to feel much tighter than
the last.

---

## Leaving part of each 5-hour window for you

```bash
claude-nightshift --window-threshold 50 "long task"
```

The run works in a 5-hour window only while the window's usage is below 50%.
It is a ceiling on the window's whole usage, yours included, not the run's
own share: whatever you have used, the rest of the window stays yours, and
parallel runs keep to it together. The `--min-window-left` gate measures what is left up
to the limit instead of up to 100%, and during a session the figure is
checked every `--spend-interval` seconds. At the limit nightshift stops
Claude, waits for the window's reset and resumes the same session:

```
5-hour window limit reached. Resuming at 2026-09-04 15:40:00 (~92.0 minutes).
```

This is not an exit. Such a window counts towards `-w` like any other (when that uses up
`-w`, the run exits `4` at once rather than wait for a reset it may not
use), but it is not a sample of what a full window costs. The figure
is checked every 90 seconds, so a run can go a few
percent past the limit; `--window-margin 3` stops it that much earlier. `--limits-file` can change the limit
(`window_threshold`) while the run goes on, also while it waits for the
reset: the file is read every 30 seconds then, and a new limit ends the wait
at once, so the run looks again and goes on if the window is now below it.

---

## Several runs, one week

### `--run-id` and `--spend` - a budget per run

All runs on one account share the same 5-hour window and the same weekly
pool, and the usage figures only say what the account as a whole has spent.
To give each of several parallel runs its own budget, name the runs and cap
them:

```bash
claude-nightshift --run-id docs --spend 5 -f docs-task.md
claude-nightshift --run-id api  --spend auto --spend-share 2 -f api-task.md
```

`--spend PCT` stops the run once its own share of the weekly pool reaches
PCT. `--spend auto` gives it an even share of what is left below
`--threshold`, split `--spend-share` ways. Unlike the threshold, the spend
budget is also checked during a session (every `--spend-interval` seconds,
default 90), and a session that runs past it is stopped, with exit code `4`.

The runs keep a shared ledger in `~/.claude/nightshift-ledger.json`. Each
time the weekly figure rises, the rise is split between the runs by the
tokens each used since the last rise, priced per model (replaced by
Claude's exact cost when a session ends). It is an estimate: the figures
come in whole percent, and your own use of Claude during a session is
charged to the runs that are in one. `--runs-json` prints the runs with what
each spent and its budget.

A finished run is forgotten after 7 days. For a history of your own,
`--runs-json` gives per run:

| Field | Meaning |
|---|---|
| `spent`, `week_spent` | Percent of the week: in all, and since the last weekly reset. |
| `window_total`, `window_spent` | Percent of the 5-hour windows: added up over all the run worked in, and in the current one. `window_total` is `null` for a run from before it was kept. |
| `weight` | Its tokens priced in US dollars: Claude's own count when it is known, which for a resumed session is what it rose by, else an estimate from the tokens. For Codex it only compares Codex runs with each other. |
| `model` | The model its sessions reported, or `null` (always for Codex). |
| `windows` | The 5-hour windows it counted (`-w`). |

### `--week-of` and `--next-threshold` - staying in one week

The weekly figure drops to about zero when the weekly limit resets, so a run
that is still going would carry on into the new week. `--week-of EPOCH|now`
ties the run to the week that was current at that moment: once the weekly
limit has reset after it, no session starts and the run exits `6`. A session
that is running at the reset is not cut short.

`--next-threshold PCT` lets the run go on into the next week, up to PCT% of
it. Reaching `--threshold` before the reset is then a wait, not a stop; the
run exits `6` at the reset after that.

```bash
# Up to all of this week, but at most 50% of the next one
claude-nightshift -t 100 --week-of now --next-threshold 50 -f task.md
```

### `--keep`, `--reserve` and `--task-budget` - sharing the week with yourself

For a queue of tasks that should work while you are away, but not eat the
whole week:

```bash
claude-nightshift -t 95 --reserve 50 --run-id api-1 --task-key api \
  --task-budget 15 --use-leftover -f api-task.md
```

- `--task-budget PCT` is what the task (all runs with the same
  `--task-key`) may spend of the week since the weekly reset. When it is
  spent the run exits `7`, also during a session, and records in the ledger
  when to try again.
- `--keep auto` keeps a part of the week by days of 24 hours from the weekly
  reset: `kept = max(10, 100 - day x 100/7)`, so 86, 71, 57, 43, 29, 14 and 10%,
  and 0 in the last 10 hours. No session starts while the week's usage, yours and
  the runs' together, would reach `--threshold - kept`; the run waits until the
  plan leaves room. `--keep PCT` keeps exactly that much instead; with
  `--keep-since EPOCH` (when you set it) only until the reset of that week, and then
  `auto` holds. With `--keep`, a run with `--use-leftover` may go past its task
  budget while there is room below that line. `--keep` wins over `--reserve`.
- `--reserve PCT` is another rule: it keeps that much of the week for you, but only the part
  you may still need: `kept = min(PCT x time left / week, PCT - what you
  spent)`. No session starts while the week's usage would reach
  `--threshold - kept`; the run waits and looks again within an hour.
- What you did not use and no longer need is *released*. A run with
  `--use-leftover` may go past its task budget with it.
- `-t` stays the hard ceiling.

`--usage-json -t 95 --reserve 50` prints the shares (`kept`, `released`,
`leftover`, `max_by_reset`) next to the usage. With `--keep` they also say the `mode`
(`auto` or `manual`) and `changes_at`, when the kept part changes next.

`--usage-json` also says when each figure was read (`weekly_at`,
`five_hour_at`) and whether this call asked for the usage (`requested`, also in
the answer of a failed call). A failed call also says whether it asked and got no
answer (`unreachable`), as without a network: then it is worth asking again soon.
`--usage-request` says whether it may ask:

- `always` (default): yes, unless a run read it within `--usage-max-age`. The
  answer goes into the ledger for the runs.
- `shared`: like a run. A reading younger than `--usage-max-age` will do;
  otherwise it asks only when nobody has within `--spend-interval`, and the
  answer goes into the ledger for the runs. Exit `5` when it may not ask yet.
- `never`: prints the last reading in the ledger, however old, as long as its
  window and week are open (a figure whose window is over is `null`). Exit `5`
  when there is none.

When you reset your usage before its time, the reset time stays the same. A figure
that is more than 5 points lower in the same week or window counts only when
two requests for the usage in a row give it, at least 5 minutes apart; until then the
higher one is printed and holds for the runs.

`extra_task` in `--usage-json` says whether the figures allow one more task near
the end of the 5-hour window, whose usage would otherwise be lost at the reset.
nightshift does nothing with the answer: whether there is such a task is for the
script to know. Give it the limits of the runs (`--window-threshold`,
`--window-margin`, `-t`, `--keep` or `--reserve`, `--week-margin`).

| Field | Meaning |
|---|---|
| `minutes_left` | until the 5-hour reset |
| `rate`, `rate_measured` | how fast the window fills, in percent per minute, over the 20 minutes before the last reading; 1.2 (`rate_measured` false) until a run has worked for 20 minutes |
| `spare` | what would be left below the ceiling at the reset: ceiling - margin - usage - rate x minutes left. A ceiling of 100 has no margin |
| `loose` | whether more is left of the week than the windows after this one can use; `null` when the week is not known |
| `allowed`, `code` | true and `null`, or false and the first condition that fails: `no-window`, `too-early` (over 45 minutes left), `too-late` (under 10), `no-spare` (under 10 points), `not-loose`, `old-reading` (5 minutes or older) |
| `allowed_any_week`, `code_any_week` | the same without the condition `loose` |

`next_task` in `--usage-json` says whether a next task may start by the clock of the
5-hour window, so that a script which starts one task after another does not use up the
window long before its reset. The clock is the percent of the window's 5 hours that has
passed (100/300 a minute). A next task may start when not more than that is used, or when
less than 20% is. nightshift does nothing with the answer: no run is held because of it.

| Field | Meaning |
|---|---|
| `allowed` | may a next task start now? Always true without an open window, and for Codex on a plan without a 5-hour window |
| `code` | why not: `ahead` (more is used than of the time has passed) or `no-figure` (the 5-hour usage is not known, or its reset time is not with 20% or more used); else `null` |
| `clock`, `clock_at` | the percent of the time that had passed, and at which moment; `clock` is `null` without an open window |
| `starts_at` | with `ahead`: when the clock reaches the usage, never after the reset; else `null`. More usage meanwhile moves it later, so read the usage again then |

### `--limits-file` - changing the limits of a running run

`--limits-file FILE` is a JSON file with any of `threshold`, `reserve`, `keep`, `keep_since`,
`task_budget`, `use_leftover`, `window_threshold`, `window_budget`,
`window_margin`, `week_margin` and `max_windows` (`-w N`). It is read again before
every session, during one and during a wait for the window limit, so a wrapper (such as claude-backlog) can
change the limits of a run that is already going.

---

## Window cost is measured, not guessed

The budget maths needs one number: what a full 5-hour window costs in weekly
percent. Nightshift reads the weekly figure before and after every window that
ends on a limit - the difference is the real cost, and it is free, because the
figures are already in Claude's output stream.

The median of the last 20 samples lives in `~/.claude/nightshift-state.json`.
After your first real run the arithmetic is calibrated to your actual workload
instead of an assumption.

Until then a conservative estimate (8%) is used, and the log says so:

```
Window cost   : ~8.0% of weekly (estimated, no samples yet)
...
[budget] window 1 cost 6.4% of the weekly pool (estimate now 6.4% from 1 sample(s))
```

Samples that can't be real are discarded: a negative delta (the weekly window
reset mid-run) or an absurd one. Delete the state file to start over.

---

## Reading the startup banner

```
Starting claude-nightshift
  Command       : claude --model opus --output-format stream-json --verbose -p ...
  Weekly gate   : start a session only below 70.0%
  Window budget : auto, over a 20h horizon
  Window cost   : ~6.4% of weekly (measured)
  Max retries   : 10
  Compress after: 3 resumes
  Auto budget   : 17.3% of the weekly pool (78.0% left, 20h horizon of 90h to reset)
  Window budget : 2 x 5h window(s) at ~6.4%/window (measured)
  Run ceiling   : stop before 7-day usage reaches 39.3%
Gate open: 7-day usage 22.0%, run ceiling 39.3%, window 1/2
```

The first `Window budget` line is what you asked for; the second is what that
worked out to once real usage was read. `Run ceiling` is the number actually
enforced - always the *lower* of your threshold and the auto allowance.

### Why it stopped

| Message | Meaning |
|---|---|
| `window budget spent - 2 of 2 five-hour window(s) used` | `-w` count exhausted. |
| `7-day usage X% is at or above the run ceiling Y%` | The `auto` allowance for this run is gone. The week isn't - a new run gets a fresh share. |
| `7-day usage X% is at or above the threshold Y%` | The real wall. |
| `another window would reach ~X%, past the ceiling Y%` | `--no-overshoot` declined to start a window that wouldn't fit. |
| `5-hour window is X% spent ... Waiting for it to reset` | Not a stop - a wait. The next window is worth more than the minutes left in this one. |
| `... at or above the threshold Y%; waiting for the weekly reset` | Not a stop either: `--next-threshold` lets the run go on in the next week, up to its own limit. |
| `the usage endpoint is rate limited (HTTP 429)` (Codex) or `there was no answer (no network, or the usage service is busy). Asking again in ~N minutes` | Not a stop: the usage cannot be read for now. The gate waits 5, 10, 15, 15 ... minutes and gives up after an hour. |
| `... would reach the X% kept for you ... Looking again at <time>` | Not a stop: `--keep` or `--reserve` keeps part of the week for you, and that part shrinks as the week goes by (a `--keep PCT` holds until the reset). |
| `this task spent X% of the week, its budget is Y%; try again at <time>` | `--task-budget` is spent (exit `7`). |
| `The weekly limit of this model is reached (seven_day_opus); try again at <time>` | Claude refused the session, and only this model is used up (exit `7`). A task with another model can run. |
| `5-hour window limit reached. Resuming at <time>` | Not a stop: `--window-threshold` leaves the rest of the window for you; the session goes on after the reset. |
| `The Claude session was interrupted from outside, not by nightshift` | Another process sent `claude` SIGINT or SIGTERM. The same session is continued, at most twice in a row; after that the run fails (exit `1`). |
| `Transient error ... Retrying in Ns` | Not a stop: the API is down or overloaded (HTTP 500, 502, 503, 529) or refuses the connection. The same session goes on after 1, 2, 3, 4, 5, 5 ... minutes; after an hour of waiting without an answer the run fails (exit `1`). |
| `weekly usage could not be determined` | Couldn't read usage; stopping rather than running blind. `--allow-unknown-usage` flips this. |

Exit code is `0` only when the task actually completed. The other codes say
why the run stopped, so a script can decide what to do next:

| Exit code | Meaning | What a wrapper should do |
|---|---|---|
| `0` | The task completed. | Mark it done. |
| `1` | Failed: Claude exited with an error, `--max-retries` ran out, the API stayed down for an hour of waiting, or the Claude session was interrupted from outside three times in a row (it is continued twice). | Look at the log. |
| `2` | Usage error: bad arguments (argparse), unreadable or empty `--task-file`. | Fix the command. |
| `3` | Weekly limit: `--threshold` reached (also by `--hard-stop`), or Claude refused a session at the limit of the whole week. No budget left this week. | Stop; nothing else should start either. |
| `4` | Run budget spent: the `-w N` window count, the `-w auto` run ceiling or `--spend`, task not finished. | Run it again later; it resumes from the status file. |
| `5` | Weekly usage could not be read (still no answer after an hour of waiting, or at once when waiting would not help), so no session was started. | Stop; it is an environment problem (login, network), not the task. |
| `6` | The week ended: the weekly limit reset after `--week-of` (with `--next-threshold`: reset a second time). | Stop; start again when you want to spend the new week. |
| `7` | The task's weekly budget (`--task-budget`) is spent (with `--use-leftover`: and nothing of the `--reserve` is released for it), or Claude refused a session at the weekly limit of this model. | Let the task rest until the `retry_at` the ledger gives (`--runs-json`), and run other tasks meanwhile. |
| `8` | The task's 5-hour budget (`--window-budget`) is spent in this window. | The same: `retry_at` is just after the window's reset. |
| `130` | Interrupted (Ctrl-C). | Stop. |

### For a program that runs nightshift

The log is for people; its wording may change. A wrapper (such as
claude-backlog) reads these instead:

- **`--events-file PATH`**: one JSON object per line, appended as things
  happen, each with `time` (epoch seconds) and `event`:

  | `event` | Fields | Meaning |
  |---|---|---|
  | `wait` | `reason`, `until`, `message`, `agent` | The run sleeps until `until` (epoch). `reason` is `5-hour`, `window-limit`, `weekly`, `reserve` or `usage-endpoint`; `message` is the line it also logs; `agent` is `claude` or `codex`, whose usage the run waits for. |
  | `wait-end` | | The sleep is over (time up, or a changed `--limits-file`). |
  | `session` | | A Claude session starts. |
  | `resume-failed` | `session` | The `--resume-session` session could not be continued; the task starts afresh. |
  | `action` | `id`, `tool`, `target`, `agent` | The agent starts a tool. `target` is what it works on, in one line of at most 300 characters (a file, a command, a pattern); `agent` is true for an agent that the session started. |
  | `action-end` | `id`, `failed` | That action is over. An action without an end ended with its session. |
  | `say` | `text`, `agent` | What the agent writes between its actions, at most 600 characters. |

  The run is waiting when its last event is a `wait`. What a tool gave back and
  the content of files are never in it.
- **`--capabilities`**: prints `{"name": "claude-nightshift", "version": ...,
  "protocol": N, "agents": {...}}` and exits. `agents` says for `claude` and
  `codex` whether its command is installed (`cli`) and where its usage is read
  (`usage`: `claude /usage`, `cclimits`, `npx cclimits`, or null when neither is there). `protocol` is raised whenever an option, an exit
  code, a file or a JSON output changes in a way a wrapper relies on, so a
  wrapper checks it instead of the version.
- The exit codes above, `--status-file`, `--session-file`, `--limits-file`,
  `--usage-json` and `--runs-json`.

---

## Everything else

### Resuming and context

On each limit hit nightshift resumes automatically. The first `--compress-after`
resumes (default 3) continue the real conversation by session id, carrying full
history. After that it starts fresh sessions seeded with the original task plus
a progress summary Claude writes to `.nightshift-status.md` before each session
ends - which keeps context from growing without bound across a long night.

```bash
claude-nightshift --compress-after 2 "very large refactor"
```

Commit `.nightshift-status.md` or add it to `.gitignore`; it is the handoff
between sessions and is rewritten constantly.

### Continuing a session in the next run

A run that stops before the task is done (a window budget, a task budget, a
pause) can hand its conversation to the next run:

```bash
claude-nightshift -w 1 --session-file task.session -f task.md
claude-nightshift -w 1 --session-file task.session \
  --resume-session "$(cat task.session)" -f task.md
```

`--session-file PATH` writes the id of the run's Claude session to PATH (just
the id, one line) as soon as it appears in the stream, so it is there whatever
the exit code. `--resume-session ID` makes the first session continue that
session (`claude --resume ID -p continue`, plus the status-file instruction)
instead of starting with the task prompt; sub-agents that the earlier session
started can then still be continued with SendMessage. The task, if given, is
still the original task of a compressed resume, and `--compress-after` counts
from 0 in every run.

If the resume fails at once - claude exits with an error before any answer, as
it does for a session that no longer exists - the run logs `Could not resume
session ID ...; starting the task afresh instead` (and writes a
`resume-failed` event to `--events-file`) and starts the task with its
prompt. Without a task it exits 1. A usage limit or a network error on the
resume is handled as on any resume: wait or retry, then resume the same session.

### Model and effort

```bash
claude-nightshift -m opus -e medium "long refactor"
```

`-e/--effort` is `low|medium|high|xhigh|max`. Lower effort spends fewer thinking
tokens, so more work fits inside one 5-hour window - often a better trade than a
bigger budget.

### Bounded sessions

```bash
claude-nightshift --max-turns 50 "fix all lint errors"
```

Hitting the turn cap ends the session and nightshift resumes; it is not an
error. Turn-capped sessions do **not** count against `-w`, because they don't
consume a whole 5-hour window.

### Logging

```bash
claude-nightshift -l "task"              # nightshift_YYYYMMDD_HHMMSS.log
claude-nightshift --log-file run.log "task"
```

### Full control

```bash
claude-nightshift -w auto -- claude -p "task" --model opus --allowedTools Edit,Write
```

Everything after `--` is passed to `claude` verbatim; nightshift only adds
`--dangerously-skip-permissions` and the stream format.

### Other flags

| Flag | Default | Purpose |
|---|---|---|
| `--agent` | `claude` | The coding agent to run: `claude` (Claude Code) or `codex` (OpenAI's Codex CLI). Each has its own usage and ledger; see [Codex](../README.md#codex). |
| `-f, --task-file FILE` | - | Read the task prompt from a file, `-` for stdin. Not together with a task argument. |
| `--windows-used N` | new count | With `-w N` and `--run-id`: the windows that earlier runs of the task used. |
| `--min-window-left` | 5 | Minimum % of the 5-hour window left before a session may start; `0` disables. |
| `--window-threshold` | 100 | Work in a 5-hour window only below this % of it (all usage, yours too); at the limit wait for the reset, also stopping and later resuming a running session. |
| `--run-id ID` | - | Name the run in the shared ledger. Needed for `--spend` and `--task-budget`. |
| `--spend PCT\|auto` | off | Stop once this run has spent PCT% of the week (its own share), also during a session. |
| `--spend-share N` | 1 | With `--spend auto`: how many runs share what is left. |
| `--spend-interval SEC` | 90 | How often the budgets and the window limit are checked during a session. |
| `--keep auto\|PCT` | off | Keep a part of the week for you: by the daily plan, or exactly PCT%. Wins over `--reserve`. |
| `--keep-since EPOCH` | - | When `--keep PCT` was set: it holds until the reset of that week, then `auto`. |
| `--reserve PCT` | 0 | Keep PCT% of the week for you, the part you may still need. |
| `--task-key KEY` | the run id | Runs with the same key share one `--task-budget`. |
| `--task-budget PCT` | off | The task may spend PCT% of the week, over all its runs; then exit 7. |
| `--window-budget PCT` | off | The task may spend PCT% of each 5-hour window; then exit 8. |
| `--window-margin`, `--week-margin` | 0 | Stop this many points before `--window-threshold` and before `--threshold`. |
| `--min-week-left` | 0 | Points of the week that must be free for a session to start. |
| `--use-leftover` | off | With `--task-budget`: go on with the released part of the reserve, or with `--keep` while there is room below the line. |
| `--limits-file FILE` | - | JSON with limits that are read again before and during sessions. |
| `-r, --max-retries` | 10 | Resume attempts across limits and turn caps. With `-w`, waits for a reset do not count: `-w` bounds them. Nor do waits for an API that is down, which end after an hour. |
| `--resume` | off | Resume the last Claude session. |
| `--resume-session ID` | - | Start by continuing Claude session ID; if that fails at once, start the task afresh. |
| `--session-file FILE` | - | Write the id of the run's Claude session to FILE as soon as it is known. |
| `--reminder-file FILE` | - | Give Claude the text of FILE each time a session is continued or its context was compacted, for rules that it can lose. Not for Codex. |
| `--status-file FILE` | `.nightshift-status.md` | Where the progress summary between sessions goes. |
| `--usage-json` | off | Print the current usage (and the shares, with `--keep` or `--reserve`) as JSON, then exit. |
| `--usage-request` | always | With `--usage-json`: may it ask for the usage (`always`, `shared`, `never`)? |
| `--runs-json` | off | Print the runs in the ledger as JSON, then exit. |
| `--usage-max-age` | 120 | How long a usage reading from the stream stays fresh before re-querying. |
| `--allow-unknown-usage` | off | Run even when usage can't be read. |
| `--raw-output` | off | Plain text instead of stream-json; falls back to matching limit messages as English. |
| `--dry-run` | off | Print the command that would run, then exit. |
| `--week-of EPOCH\|now` | off | Stop when the weekly limit resets after this moment (exit 6). |
| `--next-threshold PCT` | off | With `--week-of`: go on into the next week up to PCT%; reaching `-t` first waits for the weekly reset. |
| `--hard-stop` | off | Stop a *running* session at the threshold, see below. |
| `-i, --interval` | 300 | Poll interval, `--hard-stop` without `--run-id` only. |

### `--hard-stop`

By default the threshold is a **gate before a session starts**; a session
already running always finishes. With `--hard-stop` a running session stops there
too.

With `--run-id` the usage is checked every `--spend-interval` seconds, less often
when another run has just read it. The session also stops at what `--keep` or `--reserve` keeps
below the threshold. The run then waits until there is room and goes on with the
same session, or exits `3` when only the weekly reset would help.

Without `--run-id` it polls every `--interval` seconds and ends the run. The
status file may then not be written, so the compressed-resume handoff breaks.

---

## Where the numbers come from

In priority order, none of which cost tokens:

1. **`rate_limit_event` in Claude's own output stream** - free, already there,
   carries both windows and the exact reset time.
2. **`claude -p "/usage"`** - Claude Code fetches its usage itself, with its own
   login, in about 3 seconds. nightshift reads the figures that it saved in
   `~/.claude.json`, with the time they were fetched; older than 2 minutes is no
   answer. It never reads or sends your login.

A typical overnight run asks at startup and after each 5-hour wait. During a session
it asks at most every `--spend-interval` seconds, once for all runs together.

---

## Recipes

```bash
# Overnight, unattended, don't blow the week
claude-nightshift -w auto --horizon 10h "task"

# Long weekend stretch, generous
claude-nightshift -w auto --horizon 20h -t 85 "task"

# Exactly two windows, no arithmetic
claude-nightshift -w 2 "task"

# Old behaviour, plus don't overshoot the wall
claude-nightshift -t 70 --no-overshoot "task"

# Everything you've got before the weekly reset
claude-nightshift -t 95 "task"

# Leave half of every 5-hour window for yourself
claude-nightshift --window-threshold 50 -w auto --horizon 10h "task"

# A task from a queue: 15% of the week, half of the week kept for you
claude-nightshift -t 95 --reserve 50 --run-id t-1 --task-key t --task-budget 15 "task"

# Cheap and bounded, for something exploratory
claude-nightshift -m haiku -e low --max-turns 30 -w 1 "task"
```
