# Revised review of the proposal "use the spare part of a 5-hour window"

Reviewer: the same Claude Opus 5.6 agent as in
[the first review](spare-window-usage-review.md), 2026-12-23, after it was
told what had changed: many more tasks are planned, the weekly "never above"
is gone (task 78), and a task has one limit for its length (task 76). The
draft it reviews is [spare-window-usage-draft-1.md](spare-window-usage-draft-1.md). The text
is the reviewer's own.

**Revised verdict: build Run now next to a running task now. Put the automatic start in the log only, with a board summary. A full queue makes the automatic part less useful, not more: one task normally fills a window, and the week runs out long before the windows do.**

"Verified" means read in code or computed from logs. Task 78 is now merged into main too (feb8c6a). Of the merged work I read the code, not a real run.

## a. What changes, what stays

**Corrected**
- *The 15% weekly line:* out of date. The line is now 100 - kept - 1, about 54%, with 14% used.
- *"The queue was empty":* no longer evidence about the future. The finding about how fast one task fills a window does not depend on it and stays.
- *Problem 3:* exit 4 no longer counts an attempt. The race itself still holds: a task at the ceiling waits in its slot and resumes after the reset. `-w 1` is still no solution, because a tail under half a window does not count as a window, so nothing ends at the reset.
- *Problem 4:* holds for automatic extras only. For hand-started ones, today's `_fill` already does the right thing (see e).
- *My fallback rate of 1% per minute:* slightly low.

**Unchanged:** problem 2. Pause still gives On hold, and the interrupt result still halts the whole queue. Problems 1 and 5 to 9 also stay.

**New:** each short tail an extra task gets adds at least a tenth to its count of "Max 5-hour windows".

**Window or week, with a queue that is always full?** The week, for most of it. A full window costs about 8% of the week (nightshift's own samples: median 8). The settings now show a 5-hour ceiling of 95, so tasks stop at 92.

| | Stop at 77 (ceiling 80) | Stop at 92 (ceiling 95) |
|---|---|---|
| Weekly cost of a window | 6.2 | 7.4 |
| Windows until the weekly line stops tasks | 6-7 | 5-6 |
| Windows the rest of this week can pay for | about 14 | about 12 |
| Windows left this week | about 30 | about 30 |

This assumes that the user uses nothing more. A full queue reaches the line in 1 to 1.5 days. After that the line rises about 7 points a day, roughly one window per day. Extra tasks would then only move usage forward.

**Last days of the week:** if the queue has been at the line, nothing changes, and the week ends near 99%. The 5-hour window becomes the tighter limit only when the week is behind:

| Before the weekly reset | Window is tighter if the week is below (stop at 77 / 92) |
|---|---|
| 48 h | 40% / 28% |
| 24 h | 69% / 64% |
| 10 h | 87% / 84% |

Past weeks ended around 70-87%, so this can happen. It is the one situation where extra tasks save usage.

## b. How often would 10 or more points stay unused?

Almost never while one task follows another. I measured 57 sessions, user's own use included:

- **Rate:** median 1.9% of the window per minute, slowest 0.52. Since Dec 21 (15 sessions): median 1.2.
- **Time to fill a window** (simulated from the Dec 21+ rates): typically 67 min to 77%, 81 min to 92%. In 9 of 10 cases under 108 min.

| Case, simulated, stop at 92 | 10+ points unused |
|---|---|
| Work starts at the reset | 0% |
| Same, half the time waiting for builds or tests | 0% |
| Same, 70% of the time waiting | 18% (4% if the stop is 77) |
| Slow half of the sessions, and 70% waiting | 89% |
| Queue starts at a random moment in an unused window | 25% |

To leave 10 points, a task must average under about 0.27% per minute over the whole window, half of the slowest session measured. The last row applies only to the first window after the queue was idle, since a waiting task resumes right after each reset. The 70% cases are assumptions: I saw no such task. The sample is small.

## c. Log-only first

**Recommendation: log-only.** The expected gain is near zero in most windows. Automatic at once needs the hardest parts: a new stop at the reset, extra slots and a protocol change. Log-only needs none of them, and it answers the question with the user's new way of working.

**Record per window:**
- usage in the last 5 minutes before the reset. The board must take this reading itself if no run did;
- weekly usage, line, window cost, and hours to the weekly reset;
- minutes a task worked, waited, or none ran;
- whether a runnable task of another project was queued;
- each time the rule would fire: time, usage, rate, spare, task. If not, the first condition that failed.

**Gain of a window** = the smaller of the points really unused below the stop line, and what the extra tasks could have used (rate x minutes left). It counts as *saved* only if the week was loose (see d), otherwise as *moved forward*.

**Board, one line in Settings, Usage:** "Last 14 days: 41 windows with tasks. Extra tasks would have started in 3 and saved ~2% of the week (4% more only moved forward)." A click lists the windows. (Figures invented.)

**Decide after 4 weeks**, because the useful case comes at most once a week:
- **Switch on** if it would have saved 3% of a week or more on average, in at least 3 windows.
- **Drop it** if it is under 1%.
- **Between:** wait 4 more weeks.

The limits are my judgement.

## d. Final start rule

One real change: a test whether the week is loose.

```
rate  = rise of the 5-hour percent over the last 20 min / 20
        (1.2% per min until a task has worked for 20 min)
spare = ceiling - margin - now - rate x T
loose = weekly line - weekly now
        > windows after this one until the weekly reset x cost of a window

start one extra if
  10 <= T <= 45, spare >= 10, loose,
  reading < 5 min old, no running task waits at a limit,
  the user did not come back in the last 30 min,
  a runnable task of another project exists,
  10 min since the last extra, fewer than 3 tasks run
```

Cost of a window = `window_cost` x stop line / 100. Compute it all in nightshift, per agent. For the log, run the rule without `loose` too, so both sums can be shown.

## e. Run now next to a running task

**Yes, build it now.** It needs no estimate, no nightshift change and no protocol change. It matters more since task 76: a long task can hold the only slot for up to 6 windows, waits included.

Specify first:

1. **Slots.** The task starts above "Parallel tasks". When either task ends, nothing refills until fewer than "Parallel tasks" run. `_fill` already behaves so. Neither task is "extra", and both go on after a reset.
2. **Project.** Same `repo_root`, or overlapping folders outside git. `_clash` allows two tasks of one repository today. Decide whether the stricter rule also applies to "Parallel tasks" above 1. The user's point 1 says yes, and that changes design section 4.
3. **Project busy.** "Next when it becomes free" needs new code. With one slot, two tasks running and the clashing one ending, `_fill` starts nothing until the other ends too. Keep a list of forced tasks that `_fill` starts as soon as their project is free.
4. **Forced start.** Only the runner loop should start tasks. `run_now` adds to that list under the lock.
5. **No room.** If the window or week is at its line, refuse with the reason and time. Otherwise the task only waits in a second slot.
6. **Maximum.** A fixed limit, for example 3 tasks at once.
7. **Stops.** Stop now, Stop after this task, "until" and coming back apply to all running tasks, as now. Run now still turns an away run into the user's own.
8. **Text.** The confirmation should say that two tasks reach the 5-hour ceiling about twice as fast.
