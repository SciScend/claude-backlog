# Review of the proposal "use the spare part of a 5-hour window"

Reviewer: a separate Claude Opus 5.6 agent, 2026-12-23. It reviews the
first draft, [spare-window-usage-draft-1.md](spare-window-usage-draft-1.md); section
numbers in parentheses refer to that file. The text is the reviewer's own.

**Verdict: do not build section 6 now. Build a reduced version: record data, Run now next to a running task, forecasts for display, and a log-only trigger. In the logs I found no window where the extra-task rule clearly would have helped.**

Everything is verified against data or code unless marked "supposed".

## 1. Is the problem real?

Barely, so far. The logs hold readings for 54 finished 5-hour windows (Oct 18 to Dec 22).

- **30 windows had a run open at the reset.** In 28 it was waiting at Claude's 5-hour limit or the user's own 5-hour ceiling. In one it was waiting at the weekly line. In only one was it working: Dec 13, 05:10, at 72% five minutes before the reset, with the ceiling at 80%. A task from another project was queued, but at most about 5 points below the stop line were at stake.
- **In the other 24, no run was open at the reset.** Mostly the queue had finished. Where a task was waiting, the queue was not running, which section 6 does not fix.
- **One task alone fills a window fast.** Run 85 went from 31% to 100% in 47 minutes. A window ends unused only if work starts late in it.
- **Other losses were larger:** about 8 hours of unreadable usage on Dec 2, and waits for the weekly line (Nov 25-30, Dec 3).
- **Waiting tasks are mostly same-project `after_task` chains** (Dec 13, 15, 22), which cannot run in parallel anyway.

**Was the week tighter?** Mixed. The last readings before four weekly resets were 76, 70, 76 and 87%, so some of the week was often lost. Under today's settings the week is clearly tighter: never above 60, keep 50, 6.3 days left, so the line is about 15%, with 12% used. It rises about 7 points a day, roughly one full window. Extra tasks would then only move usage forward.

**What the data cannot show:** final usage at a reset (readings come mostly at session ends), windows without backlog runs, past On hold states, deleted tasks, and the user's own share.

## 2. Section 4 figures

| Claim | Recomputed |
|---|---|
| Prompt length 0.35 | Right |
| Half under 13 min, 10% over 275 min | **Wrong label.** Reproduced exactly with wall time, waits included. Without waits: about 11 and 50 min |
| Time vs usage 0.94 | 0.94 with wall time, about 0.89 with working time |
| Error factors 2.6 and 2.2 | About 2.2 and 2.1 on working time. On the same tasks the project median is no better than the overall one (2.10 vs 2.10) |
| Rate 0.05 to 0.55 | The 0.05 is run 92 with an 80 min wait counted as work. Real range 0.12 to 0.55, median 0.27 |
| 0.235 per 1% of window, 2.9 per 1% of week | Right, but the first comes from 7 short tasks in one window |

My working times are parsed from log lines, so approximate. Cause: runs before the events file have no recorded waits, and `worked_seconds` then subtracts nothing. Do not seed history from those durations.

## 3. Problems, by importance

**1. The start rule contradicts its own principle and its example (6.4, 4).** Example 3 (10% used, 40 min left, spare 24%) says "one extra task". A second task at the same rate needs 0.85 x 40 = 34%, so condition 4 fails. It starts only if the *forecast total* is under 24%. The unreliable forecast decides, although section 4 says nothing important may depend on it. For long tasks at this rate, starts are possible only below about T = 40 min at 0% used, 24 min at 30%, and never above about 48%. The "90 minutes" is fiction.
*Change:* drop the fit test. An extra task is stopped by the ceiling or the reset anyway, so it need not fit.

**2. "Stop as with Pause, back to the queue" does not exist (7).** Pause gives On hold. The interrupt result that requeues has `stop_queue=True`, and the runner loop then halts the whole queue.
*Change:* a new per-task stop cause: queued, not counted, queue goes on.

**3. The reset is a race (7).** A task at the 5-hour ceiling does not exit. It waits in its slot and resumes 30 seconds after the reset. An extra task that hit the ceiling could therefore start a session in the new window before backlog stops it. `-w 1` does not solve this: it exits 4, which counts as an attempt.
*Change:* a nightshift option such as `--until-reset` with its own exit code. Raise `PROTOCOL` in both packages and update the contract test.

**4. "First slot" is undefined.** If the first task ends while an extra one runs, `_fill` with parallel = 1 sees the slot taken and starts nothing. If Parallel tasks is 2, it is unclear which tasks are extra.
*Change:* extras are a flag on the slot, not counted against `parallel`. When a normal slot empties, promote the oldest extra.

**5. Double correction (5.2, 5.3).** The project mean already learns from each result, and the correction then applies the same residual again. In my simulation (log noise 0.94, 5 finished tasks) the error of the centre rose from 0.21 to 0.33 with no project bias, and fell only from 0.41 to 0.37 with a two-fold bias. By 20 tasks it did not help in either case.
*Change:* delete 5.3. Shrinkage is the self-correction the user asked for. If drift matters, weight recent tasks more.

**6. Weak rate and user estimates (5.4, 5.5).**

- *Live weight:* it uses streamed estimates, replaced by Claude's exact cost at session end, so history and live rates are on different scales. Models the price table does not know (fable) get sonnet prices.
- *Ratio:* the percent includes the user's use, so the ratio is biased low when the user works.
- *User rate:* "at least 0" turns rounding noise into a positive rate.
- *Safety factor:* 1.25 covers running tasks but not the candidate.

*Change:* use the observed rise of the percent, which already contains the user and all tasks.

**7. Unfinished tasks left out (5.2).** This biases forecasts low, as the proposal admits. A median is also not an expected value: with this spread the mean is about 1.5 times higher. The 20-80% range at the observed spread is about a factor of 5 wide, so "~5-15%" is optimistic.
*Change:* show "at least X so far" for unfinished tasks, and a wide range otherwise.

**8. Missing guards.**

- *Stale readings:* no maximum age. On Dec 21 the endpoint returned HTTP 429 repeatedly. Require a reading under 5 minutes old and a reset in the future.
- *User starts working:* a 30-minute rate reacts late. Start no extras for 30 minutes after the user returns.
- *Weekly rule:* it ignores `week_margin`, and 5.5 defines no weekly ratio. nightshift already measures `window_cost` (about 8% of the week per window). Use spare x window_cost / 100.
- *Agents:* the rule must be per pool (Claude, Codex).
- *Project:* must mean `repo_root`, or a non-overlapping folder outside git. Today same-repository tasks may run in parallel, so this is a design change.

**9. Who decides (10).** The design says backlog decides nothing from usage figures. Conditions 4 and 5 as split would.
*Change:* nightshift returns `spare` and `may_start_extra` with a reason in `--usage-json`. Backlog only picks the task.

**Edge cases that work:** an empty queue starts nothing. An extra that ends early is replaced at the next check. Whole-percent rounding is covered by the 5 points. The other three examples are arithmetically right.

## 4. Simpler rule

```
rate  = rise of the 5-hour percent over the last 20 min / 20
        (at least 1% per min while a task runs, until 20 min are observed)
spare = ceiling - margin - now - rate x T
start one extra if 10 <= T <= 45, spare >= 10, reading < 5 min old,
      week has room, a runnable task of another project exists,
      and 10 min have passed since the last extra
```

No weight, ratio or forecast. **The pre-start forecast is not needed for the start decision.** It belongs only on the card. If the guess is wrong, the ceiling stops the tasks a little before the reset, and the cost is one conversation read again: about 2-3% of a window for 100k tokens (supposed, from list prices). The constants are my judgement; test them in the log first.

## 5. What to keep

- Different projects only, extras only late, requeue without counting the attempt, manual tasks never "extra".
- The setting off at first, and log-only before real starts.
- Recording weight and 5-hour percent, and showing forecast against real use.
- The honest open questions. The first one is the decisive one.

## 6. Order

1. **Now:** store weight, 5-hour percent and true working time per attempt. The ledger prunes after 7 days, so the Dec 21 runs vanish from Dec 28. Also log, at each reset, the last usage, whether an eligible task waited, and what blocked it.
2. **Run now next to a running task (section 8).** Useful by itself and it needs no estimates. Specify the slot rules from problem 4 first.
3. **Forecast on cards**, without 5.3.
4. **Log-only simple rule for 3-4 weeks.** Build automatic extras only if it fires in several windows that really ended with 10 or more points unused while the week had room.
5. **For more throughput sooner**, look first at usage-read failures, the keep-for-me setting, and a queue that is not running while tasks wait.
