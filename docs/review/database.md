# Review of the database

Reviewed at commit 99179d9 (schema 26). Line numbers are of that commit. All experiments used
generated databases and the fake nightshift of the tests.

## Verdict

**Keep the structure and make small repairs.** The tables fit what the program does, SQLite with
one connection per thread is used correctly, and the speed is good far beyond the present size: at
100 tasks every query takes under 5 ms, and at 5000 tasks (about ten years) the slowest page takes
under 0.3 s when finished tasks are archived. No table has to be split, merged or rebuilt. The
real problems are not in the shape of the tables but in **how state changes are written**:

- a migration is not one transaction, so an interrupted one can leave a database that never opens
  again, and there is no backup (B1);
- nothing in the database says which service owns it, so a second one runs the same tasks (B2);
- starting and ending an attempt are several separate writes, with states in between that other
  code misreads (B3, B4, B6, B8).

Every one of the fourteen findings has a small fix; together they are changes in `db.py`,
`runner.py`, `tasks.py` and `server.py` and one small migration. The migration, the new way to run
migrations and the claim at the start of an attempt were tried on a scratch copy of the code
("The recommended changes").

| Choice | Cost | What it brings |
|---|---|---|
| No change | none | B1 and B2 stay, and both can lose work or usage |
| **Small repairs (recommended)** | small to medium, five steps, each safe alone | closes the findings that matter; 7 dead columns gone; no page changes |
| A new structure (texts, drafts and git state in tables of their own, `windows` merged) | large: most modules and tests use `tasks` | about 70 ms of the 226 ms of the board at 5000 archived tasks; none of the serious findings, which need the repairs anyway |

## The tables

| Table | Purpose | Written by | Read by | Verdict |
|---|---|---|---|---|
| `meta` | one row: schema version, change counter, next task number, start of the log of extra tasks | `db`, `tasks._new_id` | `db`, `server` (events), `extra` | good. One row that every write changes costs nothing here: SQLite has one writer at a time anyway |
| `tasks` | the task, its settings, git state, draft, questions, place in the queue | `tasks`, `runner`, `server` through `tasks` | nearly all modules | good enough. 45 columns, 7 of them dead (B10). Wide, but each group is read together with the others |
| `runs` | one row per attempt | `runner`, `history`, `steps` | `stats`, `forecast`, `task_usage`, `server`, `decisions` | good. Needs a rule that a task has one open attempt (B2, B8) |
| `settings` | only values that differ from the default | `settings` | everywhere through `settings.get_all` | good. "A missing row is the default" holds everywhere |
| `windows` | how each 5-hour window in which the queue ran ended | `history.Recorder` | `stats`, `extra`, `history` | good; four columns are only written |
| `used_windows` | every 5-hour window with any use | `week.note`, from the recorder | `week`, `history` | good; overlaps with `windows` on purpose (below) |
| `activity` | intervals of what the queue did, to add up the minutes of a window | `history.Recorder` | `history` | good. Needed only until its window closes; may be pruned, need not be |
| `extra_tasks` | log of a rule that starts nothing | `extra` | `extra` | good, but temporary: goes when the experiment ends |
| `forecasts` | what was expected of a task at its first start | `forecast.store` | `forecast`, `task_usage` | good |
| `settled_decisions` | settled questions of older reports | `decisions` | `decisions`, `server` | good |
| `project_colors` | the color of each project | `projects` | `projects` | good; a row stays after the last task by decision (design section 5) |

**`windows` and `used_windows`.** Seven columns are the same: `agent`, `resets_at`,
`five_hour_pct`, `read_at`, `weekly_resets`, `weekly_pct` and `window_cost`. The rules are not: a
reading counts for `windows` only from the last 5 minutes before the reset, and for `used_windows`
at any time; the first has only windows in which the queue ran. The two can therefore show
different percents for one window, and both are right by their definition. Their `resets_at` can
differ by seconds, so an exact join does not work. One table would need two sets of the percent
columns and a flag, which is no simpler. Leave them.

## Columns that nothing reads or writes, or that repeat another

| Column | State | What to do |
|---|---|---|
| `tasks.threshold`, `tasks.next_threshold`, `tasks.spend`, `tasks.window_limit`, `tasks.window_budget`, `tasks.max_attempts`, `tasks.rest_for` | never written, never read; only copied into every answer of the API by `SELECT *`. (The words also name settings and options, which are other things.) | drop (B10) |
| `windows.weekly_pct`, `weekly_read_at`, `weekly_resets`, `weekly_line` | written, read by nothing since migration 24 copied two of them | keep: a history cannot be made up later |
| `extra_tasks.code_loose`, `extra_tasks.spare` | written, not read | goes with the table |
| `extra_tasks.agent` | the same as `windows.agent` of its row | goes with the table |
| `forecasts.at`, `model`, `effort`, `weight_low`, `weight_high`, `tasks`, `own` | written, not read after that | keep: the record of how a forecast was made, 80 bytes a task |
| `runs.trigger` | written; sent to the page, which does not show it | keep |
| `runs.waited` | written; read only by migration 18. Nearly `ended_at - started_at - worked` | keep: `worked` is empty after a sleep, this one is not |
| `runs.log_path` | is `tasks/<id>/logs/<run>.log`, except for an attempt that crashed early | keep |
| `runs.agent` = NULL | means `claude`, for attempts from before schema 13. 12 places in the code say so again | fill in the migration; the fallbacks can go later |
| `tasks.note` | text for the user, and also the state "paused" | give the state a column (B7) |
| `tasks.max_windows` | TEXT with a whole number. Every reader converts it | harmless; do not rebuild a table for it |

**NULL with a meaning of its own** is used in a consistent way and documented in design section 5:
"use the setting" in `tasks`, "not known" in `runs`. No case was found where one column has both.

## Measurements

`100`, `1000` and `5000` are the tasks. *Archived*: all but the last 40 finished tasks are archived.
*Open*: none is. Each task has about 10 KB of text (as in the real database), 1.4 attempts, 2 used
windows, 1 window of the queue, 4 intervals and a forecast. Median of 5 to 9 calls, in ms. "Whole"
is the answer as JSON, without the time for git, which these tasks do not use.

| | 100 archived | 1000 archived | 5000 archived | 100 open | 1000 open | 5000 open |
|---|---|---|---|---|---|---|
| **`GET /api/state`, whole** | 9 | 48 | 226 | 17 | 171 | 981 |
| `tasks.list_tasks` | 1.6 | 4.7 | 18 | 4.1 | 56 | 307 |
| the same query without the 3 texts | 0.3 | 3.2 | 17 | 0.7 | 10 | 52 |
| `stats.of_tasks` (cost on the cards) | 1.2 | 18 | 85 | 1.2 | 16 | 87 |
| `stats.spend` | 1.0 | 15 | 68 | 0.9 | 13 | 70 |
| `projects.describe` | 0.4 | 7.4 | 39 | 0.4 | 7.3 | 42 |
| **`GET /api/tasks/{id}`, whole** | 4.4 | 23 | 108 | 8.5 | 100 | 560 |
| **`GET /api/stats`, 30 days** | 4.0 | 30 | 144 | 4.0 | 28 | 139 |
| `GET /api/stats`, all | 5.7 | 52 | 251 | 5.7 | 50 | 269 |
| `forecast.make`, at a first start | 1.3 | 18 | 101 | 1.3 | 18 | 103 |
| `tasks.runnable`, twice a second in a run | 0.14 | 0.14 | 0.14 | 0.14 | 0.14 | 0.14 |
| `db.revision`, once a second per page | <0.01 | <0.01 | <0.01 | <0.01 | <0.01 | <0.01 |
| one write transaction | 5 | 8 | 8 | 8 | 5 | 8 |
| size of the database, MB | 1.2 | 11 | 56 | 1.2 | 11 | 56 |
| size of the state as JSON, MB | 0.4 | 0.4 | 0.4 | 1.0 | 10.6 | 52 |
| of it prompt, description, questions | 0.3 | 0.3 | 0.3 | 0.9 | 9.0 | 44 |

For comparison, git costs far more than the database: `server._cards` for finished tasks that have
a branch took 4 to 9 ms **per card** (50 cards 0.2 to 0.4 s, 200 cards 0.9 to 1.6 s).

**Size.** `tasks` is 87% of the file at 1000 tasks. A task with all its rows takes about 11 KB, so
ten years are about 56 MB. The WAL file grows to 4.1 MB and is used again from there; it did not
grow past that in 3000 writes.

**Would the texts in a table of their own help?** They are stored before `status` and most other
columns, so a query that scans `tasks` for `project_dir` or `status` reads over the long texts.
With them elsewhere the join of `runs` and `tasks` takes 2.3 instead of 6.0 ms at 1000 tasks (13
instead of 31 at 5000), and the sums per project 0.4 instead of 3.5 ms (1.9 instead of 19). The
board asks each of the two twice, so it would save about 70 of its 226 ms at 5000 tasks: not worth a
rebuild.

**Query plans** (1000 and 5000 tasks give the same ones):

| Query | Plan | Judgment |
|---|---|---|
| all cards (`tasks.py:208`) | SCAN tasks, sort | right: it needs nearly every row |
| the queue | SEARCH tasks USING INDEX tasks_status (status) | right |
| `end_position` | SEARCH ... COVERING INDEX tasks_status (status, priority) | right |
| attempts of a task | SEARCH runs USING INDEX runs_task (task_id) | right |
| attempts with their tasks (`stats.py`) | SCAN runs, SEARCH tasks by id, sort | right: the sums are over all attempts |
| open attempts (`ended_at IS NULL`) | SCAN runs | 0.1 ms at 1000, 1.3 ms at 5000; the index of step 2 serves it too |
| sums per project (twice, `projects.py`) | SCAN tasks, sort | right |
| windows for the drawing | SCAN windows, sort | right at this size |
| open windows, every 30 s | SCAN windows, sort | 0.6 ms at 5000 |
| windows of the weeks | SEARCH used_windows USING its unique index (agent) | right |
| `_discover` | SEARCH activity and windows, both COVERING INDEX | right |
| extra tasks of a window | SEARCH USING INDEX extra_tasks_window | right |

No index is missing and none is unused. Do not add one for `ORDER BY`: the sorts are not what costs.

The main part of the script (`conn` is a generated database, `svc` a `server.Service`):

```python
def ms(call, times=7):
    call()
    found = []
    for _ in range(times):
        start = time.perf_counter()
        call()
        found.append((time.perf_counter() - start) * 1000)
    return statistics.median(found)

ms(lambda: json.dumps(server._state(svc)))
ms(lambda: json.dumps(server._detail(svc, last_task)))
ms(lambda: json.dumps(stats.collect(conn, 30)))
ms(lambda: tasks.list_tasks(conn))

seen = {}
conn.set_trace_callback(lambda sql: seen.setdefault(sql))
...  # the calls above once more
for sql in seen:
    if sql.startswith("SELECT"):
        print(sql, [r[3] for r in other_conn.execute("EXPLAIN QUERY PLAN " + sql)])
```

## Findings

### B1. An interrupted migration leaves a database that never opens again, and there is no backup

- **Severity**: critical
- **Status**: confirmed
- **Where**: `src/claude_backlog/db.py:395`
- **How to see it**: `connect()` opens with `isolation_level=None`, so `with conn:` begins no
  transaction and `executescript()` commits each statement by itself. A process that was killed at
  each statement in turn (`os._exit` from a trace callback) left a database that does not open at
  35 of 104 points from an empty file, at 33 of 102 from schema 1, and at 2 of 13 from schema 24.
  Each later start fails with, for example, `duplicate column name: decision_mode`, and so do the
  service and every command. It should go on, or be as before. A power cut, a full disk or
  `systemctl kill` during the update is enough. Nothing makes a copy before, and neither README nor
  the design says how to make one. The functions (17, 18, 19 and 26) are safe: they use
  `_migrate_once`.
- **Two at the same time**: with three processes that open an old database together, one wins and
  the others stop with the same kind of error (60 of 90 processes from schema 1, 59 of 90 from
  schema 23). The database was good afterwards in all 150 tries. It is not always so: when a second
  process has read version 15 and the first migrates to the end, the second runs 16, **sets the
  version back to 16**, and the database never opens again (reproduced with a forced order).
  Migration 16 can do that because it only updates rows; the next one like it brings it back.
- **Suggested fix**: run all missing migrations in one `BEGIN IMMEDIATE`, read the version again
  inside it, and execute the text statement by statement (`sqlite3.complete_statement`). Before it,
  copy the file with `VACUUM INTO` (0.03 s for 1 MB, 0.2 s for 56 MB). Test: stop at each statement
  and open again; three processes at once. With this change all 246 points and all 360 processes on
  an existing database were good.
- **Size of the fix**: small

### B2. A second service on the same data takes over the tasks of the first and runs them again

- **Severity**: critical
- **Status**: confirmed
- **Where**: `src/claude_backlog/server.py:1323`, `src/claude_backlog/runner.py:1083`,
  `README.md:605`
- **How to see it**: nothing says that a service is using the database. (a) `serve` calls
  `recover()` before it binds its port (line 1349). A second `claude-backlog serve` on the taken
  port ends with an error, but by then each running task is `queued` and its attempt `interrupted`,
  while it still works. The board then offers to edit, archive or delete it. (b) With another port
  the second service goes on. Two runners on one database started the same task at the same time:
  two attempts, twice the usage, in the same worktree. Both services also watch for "away", so it
  happens without a click. README's line for developers, `uv run claude-backlog serve --port
  18765    # try it without installing`, does this to anyone who has the board installed;
  CONTRIBUTING has the right command, with `CLAUDE_BACKLOG_HOME`.
- **Suggested fix**: `serve` takes an exclusive `flock` on a file in the data folder before
  `recover()` and stops with a clear message when it is held. The claim of B3 and the unique index
  of step 2 are a second line of defense. Correct the README. Test: a second `serve` changes
  nothing in the database.
- **Size of the fix**: small

### B3. A task that is being started is still "queued", so Hold, Delete and new limits are lost

- **Severity**: high
- **Status**: confirmed
- **Where**: `src/claude_backlog/runner.py:1044` to `1083`
- **How to see it**: the runner picks a task, waits for the lock of the repository, makes the
  worktree, and only then sets `running`, without looking at the status again. That lasts as long
  as `git worktree add` and any git work of another task there. In a test that stopped inside
  `ensure_worktree`:
  - *Hold* is accepted and the card moves to On hold. Then the task runs all the same, to `done`.
  - *Delete* is accepted; the attempt ends with "internal error: no task" and the new worktree and
    branch stay behind with no task.
  - A new 5-hour ceiling in Settings does not reach the task: `_rewrite_limits` only looks at
    `running` tasks, and the runner then writes the limits file from the settings it read before.
    The whole attempt runs with the old ceiling.
- **Suggested fix**: claim the task first: `UPDATE tasks SET status = 'running' ... WHERE id = ? AND
  status = 'queued'`, stop when no row changed, and read the settings and the task after that.
  `move`, `update` and `delete` then refuse it by their present checks. Tried on the scratch copy:
  Hold and Delete can no longer slip in, and a second runner finds nothing to claim. Test: the
  three cases above.
- **Size of the fix**: small

### B4. Delete removes the worktree first and then finds that the task is running

- **Severity**: high
- **Status**: confirmed
- **Where**: `src/claude_backlog/server.py:857`
- **How to see it**: `delete` on a running task answers 400 "the task is running; stop it first",
  but its worktree is gone already, with everything not committed (`git worktree remove --force`).
  The page hides the button for a running task, but it asks "Delete this task?" first: a queued
  task that starts while that question is open is hit. `archive` and `delete-branch` check first.
- **Suggested fix**: delete the row first, in a transaction that checks the status, then remove the
  worktree. Test: `delete` on a running task leaves the folder.
- **Size of the fix**: small

### B5. A finished task that goes to On hold and then to the queue can be "done" with its old report

- **Severity**: high
- **Status**: confirmed
- **Where**: `src/claude_backlog/tasks.py:507`, `src/claude_backlog/runner.py:1034`
- **How to see it**: `attempts = 0` means "a new round", and only then is the old `SUMMARY.md` set
  aside. `move()` sets it for done -> queued. For done -> hold -> queued, which the board offers by
  dragging, it resets only `windows_used`; the second move sees `hold` and keeps `attempts` and
  `finished_at`. An attempt that then ends without a report is `done`, with the report of the
  earlier round. Without the stop at On hold the same attempt correctly needs attention.
- **Suggested fix**: begin the new round (attempts, finished_at, note, windows_used) when a
  finished task leaves its state, whatever the target. Test: both ways give `attention`.
- **Size of the fix**: small

### B6. The end of an attempt is written in three steps; a crash in between repeats a finished task

- **Severity**: medium
- **Status**: confirmed
- **Where**: `src/claude_backlog/runner.py:1196` to `1204`, `src/claude_backlog/runner.py:286`
- **How to see it**: the attempt gets its result in one transaction, its figures in a second write,
  and the task its status in a third. When the process ends after the first, the attempt says
  `done` with exit code 0 and the task `running`. At the next start `recover()` puts the task back
  in the queue, does not count its windows (the attempt is closed, so it is not looked at), and as
  `attempts` is still 0 the report is set aside and the whole task runs again. The gap is short, as
  it only reads the events file; a normal stop of the service waits for it.
- **Suggested fix**: one transaction for all three; read the events file before it. Test: raise in
  `record_attempt` as a crash would, then `recover()`.
- **Size of the fix**: small

### B7. A paused task whose files were left out of the commit is no longer "paused"

- **Severity**: medium
- **Status**: confirmed
- **Where**: `src/claude_backlog/server.py:373`, `src/claude_backlog/tasks.py:512`,
  `src/claude_backlog/runner.py:1173`
- **How to see it**: "paused" is not stored; it is the note being exactly `paused by you`. Pause a
  task that has a file in `tmp/` of its worktree: the note becomes "paused by you; 1 temporary or
  big new file(s) not committed, ...". The card has no "Resume", and after "Queue it" the queued
  card still says "Paused by you; ...". Any change of the wording breaks the older rows too.
- **Suggested fix**: a column `paused`, set by the runner and cleared by `move()`; the note is only
  text. Test: pause with a left-out file, `card["paused"]` is true.
- **Size of the fix**: small

### B8. An internal error leaves the attempt open until the service starts again

- **Severity**: medium
- **Status**: confirmed
- **Where**: `src/claude_backlog/runner.py:970`
- **How to see it**: an exception after `INSERT INTO runs` (tried: "No space left on device" when
  the limits file is written) sets the task to `attention`, but the attempt keeps `ended_at` NULL.
  It counts as running in Statistics and in the task's panel, its time goes on, and after Run again
  the task has two open attempts. The next start calls it "interrupted".
- **Suggested fix**: close the open attempt of the task in the same place, with a result of its
  own. The unique index of step 2 makes a second open attempt impossible. Test: as above.
- **Size of the fix**: small

### B9. An old service stops silently when a newer program migrates its database

- **Severity**: medium
- **Status**: confirmed
- **Where**: `src/claude_backlog/runner.py:967`, `734`, `src/claude_backlog/server.py:233`
- **How to see it**: after `uv tool install`, and before `claude-backlog install` restarts the
  service, any command (also `add` from the `/backlog` skill) migrates the database. The old
  service keeps its open connections, but each new one raises "newer than this version". In `_work`
  that is outside the `try`: the thread ends, no attempt comes back, and the runner stays "running"
  with its place taken and the task `queued`, without a message, until a restart. In `_draft` the
  task stays "drafting".
- **Suggested fix**: open the connection inside the `try`, and let the runner stop with the reason
  "claude-backlog was updated: restart the service". Test: raise the version in the database while
  a runner works; it ends and says why.
- **Size of the fix**: small

### B10. Seven columns of `tasks` are dead

- **Severity**: low
- **Status**: confirmed (searched in Python and JavaScript; dropped in a scratch copy, where only
  tests that name them failed)
- **Where**: `src/claude_backlog/db.py:162`, `163`, `217`, `222`, `234`, `266`, `267`
- **How to see it**: the table above. `threshold`, `spend` and `window_limit` are also names of
  things that live, which makes every search for them longer.
- **Suggested fix**: `ALTER TABLE ... DROP COLUMN` (step 2). Test: the columns of a new database are
  those that design section 5 lists.
- **Size of the fix**: small

### B11. The state of the board has the full text of every task

- **Severity**: low (medium when hundreds of finished tasks are not archived)
- **Status**: confirmed
- **Where**: `src/claude_backlog/tasks.py:208`, `src/claude_backlog/server.py:349`, `513`
- **How to see it**: 85% of the answer of `/api/state` is prompt, description and questions, and
  each open page fetches it after every change: 1 MB with 100 tasks that are not archived, 10.6 MB
  with 1000. The page shows the prompt and the description from the answer for one task, so the
  cards do not need them. The server needs the prompt of tasks not yet started, for the hint about
  common files. This is the one place where the large texts cost something.
- **Suggested fix**: leave `prompt` and `description` out of the cards in `_state`, after the check
  of the files; the questions stay, since the board counts them. Test: no card has a `prompt`.
- **Size of the fix**: small

### B12. An edit of the prompt is lost when an answer is saved at the same moment

- **Severity**: low
- **Status**: confirmed (with a forced order)
- **Where**: `src/claude_backlog/tasks.py:625`, also `471` (`move`)
- **How to see it**: `answer()` reads the task, works out the prompt and writes it whole, outside a
  transaction. A prompt saved in between is overwritten by the old one. `move()` reads the status
  the same way before it writes a new one. With one user the moment is very short.
- **Suggested fix**: read inside `db.transaction()`, which takes the write lock first. Test: save a
  prompt between the two steps.
- **Size of the fix**: small

### B13. Deleting a task leaves its folder with the prompt and the logs

- **Severity**: low
- **Status**: confirmed
- **Where**: `src/claude_backlog/tasks.py:662`, `src/claude_backlog/server.py:857`
- **How to see it**: after Delete, `tasks/<id>/` still has `prompt.md`, `SUMMARY.md` and `logs/`.
  The question before says that the history is removed and that branches are kept, but not this.
  Nothing removes the folder later, and no row leads to it any more. Numbers are never used twice,
  so a new task cannot get an old folder.
- **Suggested fix**: remove the folder after the row, or say in the question that it stays and
  where. Test: no folder after Delete.
- **Size of the fix**: small

### B14. After 55 drops at the same place a card lands in the wrong one

- **Severity**: low
- **Status**: confirmed
- **Where**: `src/claude_backlog/tasks.py:502`
- **How to see it**: a dropped card gets the middle of its neighbors' positions. Moving the last of
  three queued tasks to the second place again and again goes wrong at the 55th time: the middle
  equals a neighbor and `created_at` decides. "Run next" and the ends are not affected.
- **Suggested fix**: when the middle equals a neighbor, number the group again from 1 in the same
  transaction. Test: 200 drops at one place.
- **Size of the fix**: small

## The recommended changes

Five steps in this order. Each one leaves the program working and can be the last one.

**Step 1. Migrations that cannot break the database (B1, B9).** No new schema. In `db.py` replace
`_migrate_once` and `_migrate`: when the version is old, copy the file with `VACUUM INTO` to
`backlog.db.schema-<version>` (under a temporary name, then rename it), then `BEGIN IMMEDIATE`, read
the version again, run every missing migration, `COMMIT`. This has to come first, because all later
steps rely on it. Touches `db.py`; `runner.py` and `server.py` for B9.

```python
def _statements(script):
    part = ""
    for line in script.splitlines(keepends=True):
        part += line
        if sqlite3.complete_statement(part):
            yield part
            part = ""
```

One thing remains: the very first `connect()` of several processes on a file that does not exist
can still say "database is locked" (23 of 90), from `PRAGMA journal_mode = WAL`. Trying again helps.

**Step 2. Schema 27 (B10; prepares B2, B7, B8).** Tried on databases of every old version with
data. The column `paused` belongs to step 4:

```sql
ALTER TABLE tasks DROP COLUMN threshold;
ALTER TABLE tasks DROP COLUMN next_threshold;
ALTER TABLE tasks DROP COLUMN spend;
ALTER TABLE tasks DROP COLUMN max_attempts;
ALTER TABLE tasks DROP COLUMN window_limit;
ALTER TABLE tasks DROP COLUMN window_budget;
ALTER TABLE tasks DROP COLUMN rest_for;

ALTER TABLE tasks ADD COLUMN paused INTEGER NOT NULL DEFAULT 0;
UPDATE tasks SET paused = 1 WHERE status = 'hold' AND note LIKE 'paused by you%';

UPDATE runs SET agent = 'claude' WHERE agent IS NULL;

-- A task has at most one open attempt.
UPDATE runs SET ended_at = started_at, result = 'interrupted'
    WHERE ended_at IS NULL AND id NOT IN
        (SELECT MAX(id) FROM runs WHERE ended_at IS NULL GROUP BY task_id);
CREATE UNIQUE INDEX runs_open ON runs (task_id) WHERE ended_at IS NULL;
```

`DROP COLUMN` needs SQLite 3.35 (March 2021), which Python 3.10 does not guarantee: it uses the
library of the system. Check `sqlite3.sqlite_version_info` and leave the columns when it is older.
Touches `db.py`, design section 5, and tests: those that compare the version or the columns, and
`test_the_changes_of_the_ticks_are_kept`, which has two open attempts of one task. All others passed
in the copy.

**Step 3. One owner, and a start and an end in one piece (B2, B3, B6, B8).** No migration. The lock
in `serve`; the claim at the top of `_run_task`; one transaction at its end; the open attempt closed
in `_work`. Touches `server.py`, `runner.py`, `history.py`, the README. This is the step with the
most value and the only one of medium size.

**Step 4. The states of a task (B4, B5, B7, B12, B14).** No migration. `move`, `answer` and `delete`
read inside their transaction, a new round begins in one place, `paused` replaces the comparison of
the note. Touches `tasks.py`, `runner.py`, `server.py`.

**Step 5. Less data to the page (B11), and what Delete leaves (B13).** Touches `server.py`.

**A trap for later migrations.** `connect()` turns foreign keys on before it migrates. A migration
that rebuilds `tasks` in the usual way (new table, copy, `DROP TABLE tasks`, rename) then **deletes
every attempt, forecast and settled question**, because dropping a table deletes its rows and
`runs` has `ON DELETE CASCADE`. `PRAGMA foreign_keys = OFF` has no effect inside a transaction. This
was tried: 1 attempt before, 0 after. Turn foreign keys on after the migrations, and run
`PRAGMA foreign_key_check` before the `COMMIT`. This is also a reason not to rebuild `tasks` for
CHECKs or types.

**Not recommended**: CHECKs on `status`, `priority` or `agent`, which need a rebuild while all
writes go through functions that check them; a foreign key on `after_task`, since `delete()` clears
it in the same transaction and a missing task is handled everywhere; one on `extra_tasks.task_id`,
which is a log and is read through a join; drafts or git state in a table of their own.

## Decisions worth another look

- **The end of an interrupted attempt is the time of the restart** (design section 5: the end is not
  known). When the computer was off for three days, its cost counts on the day of the restart in
  "Cost today" and in Statistics. `activity` knows when it was last seen to work, and `worked` is
  already taken from there; `ended_at` could be too.
- **The log of extra tasks has an end** (design section 5: decide after 4 weeks, so in late January
  2027). When the rule is dropped, drop `extra_tasks` and `meta.extra_since` as well, and
  `could_start` in `windows` if nothing else wants it. Nothing in the code reminds of that.

## What was checked

- **The leads of the task.** Confirmed: the replaced columns (seven are dead; `max_windows` is
  alive), no CHECKs, text migrations that are not atomic. Refuted as problems: `max_windows` as
  TEXT, `after_task` and `extra_tasks.task_id` without a foreign key, the overlap of the two tables
  of windows, the one row of `meta`.
- **Old versions.** Databases of schema 1 to 25 with 5 tasks, 10 attempts and settings: all migrate
  to exactly the schema of a new database, `integrity_check` and `foreign_key_check` are clean, no
  row is lost, and the windows are multiplied as the design says.
- **A newer database** is refused by an older program with a clear message (but see B9).
- **Threads and processes.** `foreign_keys` is on for every connection, as all come from
  `connect()`. All transactions begin with `BEGIN IMMEDIATE`, so none fails on the way from reading
  to writing. None has git or a request inside; `recover()` reads events files in one, at the start
  only. Four writers and four readers at full speed for 5 s: no error, 600 of 600 writes kept, the
  longest wait 3.5 s of the 30 s allowed, no read of this small database above 3 ms.
  `synchronous` is FULL, so a commit survives a power cut.
- **Writes without a new revision** (the recorder, colors, steps, forecasts) are single statements
  or have their own transaction, and the page does not need to hear of them.
- **Deletion.** Attempts, forecasts and settled questions go with the task, by foreign keys; windows
  and activity stay, as decided.
- **Times** are epoch seconds in REAL everywhere. Durations are seconds in `runs` and minutes in
  `windows`, where the name says so. Local days are worked out when shown, also around a change of
  the clock.
- **Unique windows.** `UNIQUE (agent, resets_at)` is on a REAL whose value differs by seconds
  between readings, so it does not stop a double row. The check of 30 minutes in the code does, as
  there is one recorder thread; with two services (B2) it does not.
- **The database and the files.** Text that an agent writes (STATE.md, SUMMARY.md, notes, logs,
  events) is rightly in files, and the board reads it from there and copies nothing. Two files are
  copies of the database, written at each start: `prompt.md` and `limits.json` (B3 is where the
  second goes wrong). `runs` is a copy of nightshift's ledger, on purpose, as that one forgets a run
  after 7 days; a missing entry leaves the figures empty and is counted as not known. The figures
  of an attempt are read once, at its end, and the two are not compared later. Moving the ledger
  into the database would tie nightshift to backlog, against CLAUDE.md.
- **Growth.** Nothing is ever cleaned up in the database, and at 11 KB a task nothing has to be.
  `activity` is the only table that is useless after some hours; at 5000 tasks it has 20 000 rows,
  1.3 MB with its index.
- **Not checked**: the real database, other versions of SQLite than 3.50, a disk that is really
  full, two services as real processes (two runners and a second `serve()` in one process were
  used), and what an attempt does with an unknown effort: `tasks.create` and task files store any
  text there, while agent, priority and the mode of decision are checked.
