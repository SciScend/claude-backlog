# Proposal: use the spare part of a 5-hour window

Status: first draft (2026-12-23), kept because the two reviews refer to its
sections. Replaced by [spare-window-usage.md](spare-window-usage.md).

## 1. The problem

The queue runs one task at a time. Sometimes a 5-hour window resets with a
large part of it unused, although tasks were waiting. That part is lost.
Running several tasks all the time ("Parallel tasks") uses the window up
early, also when the user still needs it.

Goal: work carefully at the start of a window, and run more tasks at once
only near its end, and only as many as fit into what would otherwise be
lost. To do that, backlog has to estimate what a task will use before and
while it runs, and to improve that estimate by itself.

## 2. What was agreed

1. Tasks that run together are from different projects, so their branches
   cannot conflict.
2. At the start of each window, one task runs automatically.
3. Near the end of the window, when it is clear that usage would be left
   over, more tasks are started automatically.
4. At the reset, the extra tasks stop. Their work is kept, they go back to
   the queue and continue later. One task goes on.
5. The user can always start one more task by hand, with Run now on it, if
   its project is free.
6. The common ceilings, "keep for me" and the weekly budgets always hold.
7. The estimate is part of the application and learns from the user's own
   finished tasks. A card shows the forecast, and later what was really
   used. Forecast errors correct later forecasts.

## 3. What exists already

- "Parallel tasks" (default 1): the runner keeps that many slots busy.
- nightshift's ledger gives each run a *weight*: its tokens priced in
  approximate US dollars, replaced by Claude's exact cost when a session
  ends. It also splits each rise of the account's 5-hour and weekly
  percentages between the runs. The percentages are whole numbers, read
  about every two minutes, and include what the user uses meanwhile.
- The ledger drops a run after 7 days. backlog keeps, for each attempt,
  the start, end, time waited, result and weekly percent, but not the
  weight or the 5-hour percent.

## 4. What the data says

From one installation: 53 tasks with a known weekly percent, and 21 runs
that were still in the ledger. The percentages contain some of the user's
own use. The sample is small.

| Question | Result |
|---|---|
| Does the length of the prompt predict the usage? | Weakly (rank correlation 0.35) |
| Does the working time go with the usage? | Strongly (0.94), but it is not known before the start |
| How long do tasks work? | 10% under 1 min, half under 13 min, 10% over 275 min |
| Guess the time from the median of all other tasks | Typically wrong by a factor of 2.6 |
| Guess it from the median of the same project (3 or more tasks) | Typically wrong by a factor of 2.2 |
| Weight per minute | 0.05 to 0.55, mostly 0.1 to 0.35 |
| Weight per 1% of the 5-hour window | 0.23 overall, 0.19 to 0.39 in 7 runs |
| Weight per 1% of the week | about 2.9 |

What follows:

- The total usage of a task cannot be predicted well before it starts. A
  forecast has to be a range, and nothing important may depend on it alone.
- The *rate* (usage per minute) varies much less than the total. Near the
  end of a window the rate matters most, because a long task is cut off by
  the reset anyway.
- Weight is a better unit for learning than percent: it is not rounded and
  does not contain the user's own use. Percent is only needed at the end,
  through the ratio "weight per 1%".

## 5. The estimate

### 5.1 What is recorded

For each attempt, when it ends: weight, minutes worked (without waits),
5-hour and weekly percent, model, effort, agent, project, result, and the
forecast made before the start. For each window: the ratio of weight to
percent, from the stretches in which tasks ran.

### 5.2 Forecast of a task's total

In the logarithm of the weight, because usage spans several orders of
magnitude. Only finished tasks count, with all their attempts added up.

```
mean(group) = (n x average(group) + 5 x mean(parent group)) / (n + 5)
groups      = all tasks -> same agent, model and effort -> same project too
low, high   = the 20% and 80% points of the past forecast errors
```

With few tasks in a group the forecast stays near that of the wider group.
Below 10 finished tasks in all, the card says "not enough data yet".

An unfinished task shows only a lower limit of its total, so it is not used
here. This makes the forecast too low for long tasks; how to correct that
is an open question.

### 5.3 Self-correction

```
error      = ln(real weight / forecast weight)
correction = exp(sum of the last 20 errors of the project / (n + 5))
             kept between 0.5 and 2
```

The next forecasts for the project are multiplied by the correction.

### 5.4 Rate

```
expected rate(task) = as in 5.2, with weight per minute; all attempts of
                      5 minutes or more count, finished or not
live rate(run)      = weight of the last 10 minutes / 10
rate(run)           = expected rate in the first 10 minutes, then the
                      average of expected and live rate, 1 to 3
```

### 5.5 From weight to percent

```
ratio     = median, over the last 10 windows, of weight per 1% of the window
user rate = rise of the 5-hour percent in the last 30 minutes
            - weight of all runs in that time / ratio, at least 0, per minute
```

## 6. The decision to start one more task

Every two minutes, after a new reading of the usage:

```
L    = 5-hour ceiling - its margin              (percent)
p    = usage of the window now                  (percent)
T    = minutes until the reset
use  = T x (user rate + sum of rate(run) of the running tasks / ratio)
       x 1.25 (safety)
spare = L - p - use
```

The first slot is assumed to be busy until the reset while the queue has
a task that can run, because the next task starts when one ends.

One more task starts only when all of this holds:

1. T is between 15 and 90 minutes.
2. The setting "Use the spare part of a window" is on, and fewer than its
   maximum number of tasks run (default 3).
3. At least 10 minutes have passed since the last extra task started, so
   its real rate is already part of `use`.
4. There is a task in the queue, in queue order, that can run, whose
   project has no running task, and for which
   `spare >= min(forecast total, rate x T) / ratio` and `spare >= 5`.
5. The week has room: the tasks' weekly line, less the weekly usage now, is
   at least 2 points more than what all running tasks and the new one are
   expected to use until the reset.

### Examples

Ceiling 80%, margin 3, so L = 77. One task runs at 0.2 weight per minute,
the ratio is 0.235, the user uses nothing. One task then uses about 0.85%
per minute, 1.06% with the safety factor.

| Usage now | Until the reset | Expected use | Spare | Result |
|---|---|---|---|---|
| 58% | 40 min | 43% | -24% | no extra task: the one that runs is enough |
| 30% | 40 min | 43% | 4% | no: under 5 points |
| 10% | 40 min | 43% | 24% | one extra task; the next check is in 10 min |
| 10% | 90 min | 96% | -29% | no: too early |

So extra tasks start only when the window is nearly unused late in its
time. If one task keeps running, a window is usually used up without them.

## 7. At the reset

- The task in the first slot goes on.
- Extra tasks that were started automatically are stopped as with Pause,
  but go back to the queue at their old place. The attempt is not counted,
  and the next one continues the same session.
- Tasks that the user started by hand go on. They are never "extra".
- In the new window nothing extra starts until the rules in section 6 hold.

Continuing a stopped session means that its conversation is read again
once, which costs usage in the new window.

## 8. Started by hand

Run now on a queued task starts it at once next to the running ones, also
when all slots are taken, if its project is free and the ceilings leave
room. If the project is busy, the task is next when it becomes free, and
the message says so.

## 9. On the board

- A queued card: "forecast ~5-15% of a 5-hour window", or "not enough data
  yet".
- A finished card: "used ~9%, forecast ~5-15%".
- An extra task: "extra, until the reset at 00:50".
- Settings, Usage: "Use the spare part of a window" (off at first) and the
  largest number of tasks at once.

## 10. Who does what

nightshift measures: weights, rates, the ratio and the expected spare
percent come from it as JSON. backlog keeps the history of its tasks, makes
the forecast of a task, and starts and stops tasks. This is a change of the
contract between the two.

## 11. Order of work

1. Record the data of 5.1. No visible change.
2. Show forecasts and results. Look at the errors after about 30 tasks.
3. Run now next to a running task (section 8).
4. The decision of section 6, first only written to the log: "would have
   started X". Compare with what each window had left at its reset.
5. Start extra tasks for real, if step 4 shows that it helps.

## 12. Open questions

- How often is a window really left unused while a task was waiting? If
  that is rare, or happens only because the queue was empty or the user
  stopped it, the whole mechanism may not be worth its complexity.
- The unused part of a window is lost only if the week has room for it. With
  the weekly line as the tighter limit, extra tasks only move usage forward.
- Is it better to let an extra task finish after the reset when it seems
  nearly done, instead of reading its conversation again?
- Are the fixed numbers (15, 90, 10 minutes, 5 points, 1.25) right?
- Tasks of the same project are left out completely. Would separate
  worktrees make that rule stricter than needed?
