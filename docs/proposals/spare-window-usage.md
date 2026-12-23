# Proposal: use the spare part of a 5-hour window

Status: second version (2026-12-23), after two reviews. Steps 1 to 4 are
built (tasks 79 to 82), and `design.md` describes them as they are now. Step 5
is not decided: it waits for what step 3 records.

The reviews: [first](spare-window-usage-review.md),
[second](spare-window-usage-review-2.md); the draft they refer to:
[draft 1](spare-window-usage-draft-1.md).

## 1. The problem

The purpose of the board is to put the usage to work that the user will not
use. A 5-hour window can reset with a large part unused although tasks were
waiting. Running several tasks all the time uses the window up early, also
when the user still needs it.

Goal: work carefully at the start of a window, let the user start more tasks
by hand at any time, and perhaps start more automatically near the end of a
window, when usage would otherwise be lost.

## 2. The parts, and where each stands

| Step | What | State |
|---|---|---|
| 1 | Run now starts a task next to the running one; the overlap check | done (task 79) |
| 2 | Record what tasks and windows really use | done (task 80) |
| 3 | The automatic rule, only written to a log, with a summary on the board | done (task 81) |
| 4 | A forecast in a Usage tab of the task, not on the cards | done (task 82) |
| 5 | Extra tasks start automatically | only if step 3 shows a gain |

## 3. What is agreed

1. The user can start one more task at any time with Run now.
2. By itself the queue runs one task ("Parallel tasks", default 1).
3. Extra tasks may start automatically only near the end of a window.
4. At the reset, automatic extra tasks stop, their work is kept, and they go
   back to the queue. Tasks started by hand go on.
5. Tasks of different projects may always run together. Tasks of the same
   project may too, but when they will probably change the same files, or
   nobody can tell, the queue lets the second one wait. With Run now the
   board asks, and the user decides.
6. The 5-hour ceiling, "Keep for me" and the weekly budgets always hold.
7. Forecasts are part of the application and learn from the user's own
   finished tasks.

Item 5 replaces the first idea that tasks of one project never run together.

## 4. Step 1: started by hand (task 79)

The task's prompt has the details. In short: Run now starts the task at once,
at most 2 above "Parallel tasks"; it is an ordinary running task afterwards;
the queue starts nothing new until fewer than "Parallel tasks" run. It does
not start when the queue is stopping or when the running tasks wait at a
limit that all share. No change to nightshift.

The overlap check compares the files that a running task changed or names
with those that the new task names. It is a guess. A conflict that happens
all the same loses nothing: each task has its own branch, and "Combine with
Claude" merges two of them, at the cost of one more task.

## 5. What the data says

From one installation, a small sample; the percentages include some of the
user's own use. Verified by the reviewer from logs and code unless noted.

- **One task after the other normally fills a window.** Since Dec 21 a
  session used about 1.2% of the window per minute (median of 15). From
  these rates, a window is at 77% after about 67 minutes (simulated).
- **A window stays unused** when work starts late in it, or when a task
  waits most of the time, for example for builds. No such task was seen yet.
- **54 past windows:** in none would an extra task clearly have helped. The
  queue was often empty or not running then, and many more tasks are planned
  now, so this says little about the future.
- **The week is the tighter limit with a full queue.** One full window costs
  about 8% of the week. A full queue reaches the weekly line in 1 to 1.5
  days; after that the line rises by about one window a day. Extra tasks then
  use the same usage earlier, not more.
- **Extra tasks really save usage** when the week is behind near its end,
  because the windows left cannot use up what remains. For a stop at 77%,
  that is when the week is under about 69% one day before the reset, or
  under 40% two days before.
- **The usage of a task cannot be predicted well before it starts.** Even
  its working time is typically wrong by a factor of about 2. The length of
  the prompt says little (rank correlation 0.35).

## 6. Step 2: what to record

For each attempt, kept by backlog (nightshift's ledger forgets a run after 7
days): weight (tokens priced in dollars), 5-hour and weekly percent, time
really worked without waits, model, effort, agent, project, result. Durations
from before the events file include waits and must not be used as history.

For each window with tasks:

- usage in the last 5 minutes before the reset; the board has to take this
  reading itself when no task did;
- weekly usage, weekly line, cost of a window, hours to the weekly reset;
- minutes in which a task worked, waited, or none ran;
- whether a task that could run next to the others was in the queue.

## 7. Step 3: the rule, only in the log

```
T     = minutes until the 5-hour reset
rate  = rise of the 5-hour percent over the last 20 minutes / 20
        (1.2 per minute until a task has worked for 20 minutes)
spare = 5-hour ceiling - margin - usage now - rate x T
loose = weekly line - weekly usage now
        > windows after this one until the weekly reset x cost of a window

one extra task may start if
  10 <= T <= 45, spare >= 10, loose,
  the last reading is under 5 minutes old,
  no running task waits at a limit,
  the user did not come back in the last 30 minutes,
  a task that may run next to the others is in the queue (section 3, item 5),
  the last extra task started 10 minutes ago or more,
  fewer than 3 tasks run
```

The cost of a window is nightshift's `window_cost` x (ceiling - margin) /
100. The rule needs no forecast: a wrong guess is stopped by the ceiling or
the reset. The observed rate already contains the user's own use.

nightshift calculates this per agent and returns the result with a reason;
backlog only chooses the task. That keeps the split of `design.md`.

Examples with a ceiling of 80 and a margin of 3, when the week is loose:

| Usage now | T | Rate | Spare | Extra task |
|---|---|---|---|---|
| 58% | 40 min | 1.2 | -29 | no, the running task is enough |
| 30% | 40 min | 1.2 | -1 | no |
| 10% | 40 min | 1.2 | 19 | yes |
| 30% | 40 min | 0.5 | 27 | yes, the running task is slow |
| 10% | 90 min | 0.5 | 22 | no, too early |

**On the board**, one line in Settings, Usage (figures invented): "Last 14
days: 41 windows with tasks. Extra tasks would have started in 3 and saved
~2% of the week (4% more only moved forward)." A click lists the windows.

- *Gain* of a window: the smaller of what was really left under the ceiling
  and what the extra tasks could have used (rate x minutes left).
- *Saved* if the week was loose, otherwise *moved forward*. So the log
  evaluates the rule with and without `loose`.

**The decision after 4 weeks**, since the useful case comes at most once a
week. The limits are a judgement:

| Saved per week, on average | Then |
|---|---|
| 3% or more, in at least 3 windows | build step 5 |
| 1% to 3% | log for 4 more weeks |
| under 1% | drop step 5 |

## 8. Step 4: a forecast in the Usage tab

For information only; nothing is decided from it. The prompt of task 82 has the
details and replaces what this section says about cards.

```
in the logarithm of the weight of finished tasks, all attempts added up:
mean(group) = (n x average(group) + 5 x mean(parent group)) / (n + 5)
groups      = all tasks -> same agent, model and effort -> same project too
```

- It corrects itself: every finished task moves the mean of its group. A
  separate correction factor, as in draft 1, would count each error twice.
- A card shows a range ("~3-15% of a 5-hour window"), from the errors of
  earlier forecasts, and after the end what was used next to it.
- Under 10 finished tasks: "not enough data yet". An unfinished task shows
  "at least X so far". Unfinished tasks are not learned from, which makes
  forecasts for long tasks too low.

## 9. Step 5: if extra tasks start automatically

To be designed only after step 3. What is known to be needed:

- A setting, off at first.
- A mark on extra tasks, so that they do not count as "Parallel tasks". When
  the ordinary task ends, the oldest extra task takes its place.
- A new way to stop one task: back to the queue at its old place, while the
  queue goes on. Pause puts a task on hold, and an interrupted task stops
  the whole queue today.
- The stop at the reset has to be nightshift's, for example an option
  `--until-reset` with an exit code of its own. A task that waits at the
  ceiling otherwise goes on 30 seconds after the reset, before backlog can
  stop it. This raises `PROTOCOL`.
- Each short stay of an extra task adds at least a tenth of a window to its
  "Max 5-hour windows", and continuing it reads its conversation once more.

## 10. Open questions

- (Decided: log-only first, tasks 80 and 81.)
- With nothing kept for the user any more, tasks use the week up to 99%.
  Should a small part always stay free?
