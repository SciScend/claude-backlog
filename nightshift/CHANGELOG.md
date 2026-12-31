# Changelog

## Unreleased

- `weight` in `--runs-json` is only what the run itself used. Claude restores the cost of
  a session that is resumed, and nightshift counted all of it again, for each session of
  a run and also what earlier runs had used. A session that was stopped now has its exact
  cost too, when Claude saved it. `spent` and `window_spent` of runs that worked at the
  same time are split by the weight, so they are right again as well.
- New prices for the tokens: per version of a model, with Fable, one-hour cache writes and
  the long prompts of Haiku 5.5. The figure for Codex is worked out as before.
- Protocol 12: `unreachable` in the answer of a failed `--usage-json` says that it asked
  and got no answer, as without a network.
- Protocol 11: `--reminder-file FILE` gives Claude the text of FILE each time a session is
  continued or its context was compacted, for rules that it can lose. It has no effect
  for Codex.
- Protocol 9: `next_task` in `--usage-json` says whether the clock of the 5-hour window
  allows a next task: not while more of the window is used than of its time has passed,
  unless less than 20% is used. It also gives the clock's percent and the time at which the
  clock reaches the usage. It is for a script that starts one task after another;
  nightshift itself does not hold a run because of it.
- `--usage-request shared` takes a recent reading for Codex also when it has no 5-hour
  figure, as on plans without such a window. Before, each call asked for the usage again.
- Claude's usage is read by Claude Code itself: nightshift runs `claude -p "/usage"` and
  takes the figures that it saved in `~/.claude.json`, if they are at most 2 minutes
  old. nightshift no longer reads the OAuth token, calls the usage endpoint, or makes a
  small `claude` call to refresh an expired token, and `cclimits --claude` is no longer a
  fallback. Figures in an unknown format are refused, with the reason in `--usage-json`.
- `--spend-interval` is 90 seconds by default instead of 120.
- A usage reset before its time (Claude lets you reset it; the reset time stays) is
  noticed: a figure more than 5 points lower counts when the usage endpoint gives it
  twice in a row, at least 5 minutes apart. Before, the old figure held until the reset
  time, runs waited for nothing, and what they spent after the reset was not counted. A
  run that waits for the weekly line or the window limit asks for the usage every 5
  minutes and goes on after such a reset.
- Without a reset time a much lower figure needs the same confirmation. Before, one was
  enough to set what every task had spent to 0.
- A running session stops when the last usage figure is older than 10 minutes, however
  far it was from a ceiling, also after the reset time. Before, it went on unless the
  figure was within 10 points of one.
- `--usage-json` leaves its answer in the ledger by default too, and prints the figure
  that holds for the runs.
- The old figures that cclimits gives without a network (`stale_fallback`) are no longer
  taken for a new reading: a run waits and asks again, for up to
  an hour, and `--usage-json` exits with `5` and says that there was no answer. The cache
  of cclimits is not used for Codex any more, as its figures can be older than they look.

## 1.1.0 - 2026-12-24

- `-w` no longer turns on `--no-overshoot`: it refused a start within 8 points of the
  ceiling. A run with `-w` now starts windows that it refused before; give
  `--no-overshoot` to keep the old behavior.
- A weekly limit is no longer taken for the 5-hour one. When Claude refuses a session
  at the weekly limit of one model, the run ends with exit `7`, with the reset time as
  `retry_at` in `--runs-json`; at the limit of the whole week it ends with exit `3`, or
  waits for the reset with `--next-threshold`. Before, it started a session at every
  5-hour reset that was refused at once.
- With `--limits-file`, a wait for the 5-hour ceiling or the weekly line ends at its time
  also when the computer slept meanwhile. Before, it got longer by the time it slept.
- A weekly figure more than 5 points lower than the last one is no longer taken for a new
  week when both have the same reset time. It set what every task had spent to 0.
- Times in the ledger that are still to come, from when the clock was wrong, no longer
  count. Before, no run asked for the usage until they had passed.
- An agent never works on without nightshift:
  - Output that is not UTF-8, or half an emoji in the agent's JSON, no longer ends
    the run. When reading the output fails all the same, the agent is ended too.
  - When nightshift is killed (`kill -9`, out of memory, a closed terminal), a small
    guard process, one for each session, ends the agent.
- What the agent started ends with its session, also after a success: its process
  group and, on Linux, the processes that inherited `NIGHTSHIFT_SESSION` from its
  environment. A server that a later session needs has to be started again, or by
  something else than the agent, such as systemd. Before, such processes stayed, and
  one that held the output open kept a finished run going for ever.
- An outage of the API (HTTP 500, 529 "overloaded", as 502 and 503 before) no longer
  fails the run. It goes on with the same session after 1, 2, 3, 4, 5, 5 ... minutes
  and gives up (exit `1`) after an hour of waiting. These waits use up no
  `--max-retries`, unless the session did work before it broke off.
- The prompt goes to the agent on its standard input, not as an argument. It can be
  longer than 128 KB, and the list of processes no longer shows it.
- Protocol 8: `--keep auto` keeps a part of the week for the user by a daily plan:
  100% less a seventh of the week for each day that has begun since the weekly
  reset, at least 10%, and nothing in the last 10 hours. `--keep PCT` keeps exactly
  that much, with `--keep-since EPOCH` only until the reset of the week in which it
  was set. Who used the week does not matter, unlike with `--reserve`, which stays
  as it was and which `--keep` overrides. A run that has to wait waits until the plan
  leaves room. Both are in `--limits-file` too (`keep`, `keep_since`), and `shares` in
  `--usage-json` has `mode` and `changes_at`. With `--keep`, a run with
  `--use-leftover` goes past its task budget while there is room below the line.
- Protocol 7: `--events-file` also says what a session does: `action` when the
  agent starts a tool, with the file or command it works on, `action-end` when
  it is over and whether it failed, and `say` for what the agent writes in
  between. For Claude and for Codex. A wrapper can show it live without reading
  the log.
- Protocol 6: `extra_task` in `--usage-json` says whether the usage figures
  allow one more task near the end of the 5-hour window, whose usage would be
  lost at the reset: how fast the window fills, what would be left, whether
  the week has more room than the windows after this one can use, and a code
  when the answer is no. It follows `--window-threshold`, `--window-margin`,
  `--threshold`, `--reserve` and `--week-margin`. nightshift does nothing with
  it. For the rate, the ledger keeps the 5-hour readings of the last 20
  minutes.
- Protocol 5: figures for a wrapper that keeps a history.
  - `--runs-json` gives per run `weight` (its tokens priced in US dollars),
    `window_total` (its percent of all the 5-hour windows it worked in;
    `window_spent` is the current one only) and `model` (what its sessions
    reported).
  - `--usage-json` gives `weekly_at` and `five_hour_at` (when each figure was
    read) and `requested` (whether this call asked for the usage).
  - `--usage-request never|shared|always`: `never` prints only the ledger's
    last reading, `shared` asks at most as often as the runs do and leaves the
    answer in the ledger for them. The default is as before.
- Protocol 4: a fair count of 5-hour windows for `-w`, also over several
  runs of one task.
  - A window counts when the run got at least half of it: of the usage the
    window allows, or of its 5 hours. Before, a run that started shortly
    before the limit was charged a whole window, and a slow run that never
    reached a limit none. Smaller parts are added up and count as one window
    when they make a whole one.
  - `--windows-used N`: the windows that earlier runs of the same
    `--task-key` used. The run goes on with that count and with the window
    the last run left unfinished, which the ledger keeps.
  - `--runs-json` gives `windows`, what each run counted. `--limits-file`
    takes `max_windows`.
  - When the last window is used up the run exits `4` at once, also at
    Claude's own limit; it used to wait for the reset first.
  - With `-w`, a wait for the 5-hour reset uses up no `--max-retries`.
- A session that was interrupted or broke off no longer counts as a
  completed task: a structured result that is not a success is not made one
  by exit code 0. A session interrupted from outside (the result
  `error_during_execution` with exit code 0, or `claude` ended by SIGINT or
  SIGTERM) is continued by its id, at most twice in a row, with a message
  that says the interruption did not come from the user; after that the run
  fails (exit `1`) and the log names the interruption. Before, the first
  kind ended the run as completed.
- Protocol 3: ceilings that hold while a session runs.
  - With `--run-id`, `--hard-stop` stops the session at `--threshold`, or at
    `--threshold` less what `--reserve` keeps; the run waits there and goes
    on with the same session, or exits `3` when waiting cannot help. Without
    `--run-id` it works as before.
  - `--window-margin` and `--week-margin` stop that many points early;
    `--min-week-left` is what must be free of the week to start.
  - `--window-budget PCT`: what a task may spend of each 5-hour window; exit
    `8` when it is spent. `--runs-json` gives `window_spent`.
  - With `--window-threshold` or `--window-budget`, no session starts without
    a 5-hour figure, and none starts "anyway" above the threshold after
    three waits. An old reading near a ceiling stops the session.
  - `--limits-file` takes `window_budget`, `window_margin` and `week_margin`.
- `--agent codex` runs OpenAI's Codex CLI (`codex exec --json`) instead of
  Claude Code. Codex usage is read with `cclimits --codex --json`, windows
  told apart by their length (plans with only a weekly window work too), and
  Codex has its own ledger (`nightshift-ledger-codex.json`) and window-cost
  samples. Without a 5-hour window, `-w N` counts 5-hour blocks of session
  time.
- Protocol 2: `--agent`; `--capabilities` lists the agents and whether each
  one's CLI and usage source are found; `wait` events carry `agent`;
  `--usage-json` and `--runs-json` give each figure's `agent`.
- claude-nightshift now lives in the claude-backlog repository, under
  `nightshift/`, and is released from there. Install it with
  `uv tool install "git+https://github.com/SciScend/claude-backlog#subdirectory=nightshift"`.
  The SciScend/claude-nightshift repository is archived (read-only); its
  history stays there.
- `--events-file FILE` appends what the run does as JSON lines: `wait` (with
  `reason`, `until` and `message`), `wait-end`, `session` and
  `resume-failed`, so a wrapper no longer reads the log, whose wording may
  change.
- `--capabilities` prints the name, version and protocol number as JSON; the
  protocol is raised whenever something a wrapper relies on changes.
- The fallback wait after a limit without a reset time is logged as a
  warning, like the other waits, instead of an error.
- `--resume-session ID` starts a run by continuing the Claude session ID
  (`claude --resume ID -p continue`) instead of starting the task afresh, so
  a later run goes on with the same conversation and its sub-agents. If the
  resume fails at once (the session no longer exists), the run logs it and
  starts the task afresh. `--session-file FILE` writes the id of the run's
  session to FILE as soon as it is known, whatever the exit code.
- The startup banner writes `x` instead of a multiplication sign.

- A new `window_threshold` in `--limits-file` ends a wait for the window
  limit at once: the file is read every 30 seconds during that wait, and the
  run looks again instead of sleeping until the 5-hour reset.

- An expired OAuth access token no longer blocks the usage gate for hours.
  Only Claude Code refreshes the token, so after a long wait with no session
  it expires and the usage endpoint answers 401 or 429. nightshift now
  refreshes it with one tiny `claude -p` call (smallest model, no tools, at
  most once every 10 minutes) before asking, and after a 401.
- A `Retry-After` from a rate-limited usage endpoint is honoured only up to
  15 minutes, so a run does not sleep most of an hour on an endpoint that is
  already answering again.
- Distinct exit codes, so a wrapper can tell why a run stopped: `0` completed,
  `1` failed, `2` usage error, `3` weekly limit (`--threshold`) reached, `4` run
  budget (`-w N` / `-w auto`) spent with the task unfinished, `130`
  interrupted. Previously every stop other than completion or Ctrl-C exited `1`.
- `-f/--task-file FILE` reads the task prompt from a file, or from stdin with
  `-f -`.
- Exit code `5` when weekly usage cannot be read and no session is started.
  It was part of `1` before; a wrapper can now tell an environment problem
  from a failed task.
- `--status-file FILE` sets where the progress summary between sessions is
  written (default `.nightshift-status.md` in the working directory).
- `--usage-json` prints the current 5-hour and 7-day usage and reset times as
  JSON and exits (`5` if usage cannot be read).
- Several runs at once: `--run-id ID` records the run in a shared ledger
  (`~/.claude/nightshift-ledger.json`) that splits the rise in weekly usage
  between the runs by the tokens each used. `--spend PCT|auto` caps a run's own
  share of the weekly pool, also during a session (exit `4`), and
  `--spend-share N` splits `auto` between N runs. `--usage-json` lists the runs,
  and `--runs-json` prints only them, without reading usage.
- `--week-of EPOCH|now` keeps a run in one week: once the weekly limit has
  reset after that moment, no session starts and the run exits `6` (week
  ended), instead of spending the next week's pool.
- `--next-threshold PCT` (with `--week-of`) lets a run go on into the next
  week up to PCT% of it: reaching `--threshold` before the weekly reset waits
  for the reset instead of exiting `3`, and the run exits `6` at the reset
  after that.
- A usage endpoint that answers HTTP 429 no longer ends a run: the gate waits
  5, 10, 15, 15 ... minutes (or what `Retry-After` asks) and asks again, for
  up to an hour, before it exits `5`. A 429 at a 5-hour reset used to stop an
  overnight run after three minutes.
- Shares of the week. `--task-budget PCT` with `--task-key KEY`: what a task
  may spend of the week over all its runs, counted per week in the ledger;
  exit `7` when it is spent (also during a session), with a `retry_at` in
  the ledger. `--reserve PCT` keeps part of the week for the user, released
  gradually as the week goes by; the run waits while the kept part is in
  the way. `--use-leftover` lets a task go past its budget with what was
  released. `--limits-file FILE` changes the limits of a running run.
  `--usage-json` prints the shares with `--reserve`; `--runs-json` gives
  each run's key, week's spend, budget and retry time.
- The same wait now covers a usage endpoint that cannot be reached (no DNS,
  no route, a timeout, HTTP 5xx). A short network outage at the gate used to
  stop the run with exit `5`.
- A session that hits the usage limit is a limit, even when it then ends with
  a "success" result (background agents reporting back after the limit).
  nightshift now remembers a rejected `rate_limit_event` or Claude Code's own
  limit notice ("You've hit your 5-hour limit") for the whole session; before,
  only the last result counted and the run ended as completed with the task
  unfinished.
- `--window-threshold PCT`: work in a 5-hour window only while its usage is
  below PCT, so the rest of the window is left for the user. It counts all
  usage, the user's too. At the limit nightshift waits for the window's
  reset before a session, or stops the running session, waits and resumes
  it; it is not an exit. Such a window counts towards `-w`. It can change
  through `--limits-file` (`window_threshold`).

## 1.0.0 - never tagged

The first public version, installed from the former repository `claude-nightshift`
(now archived). It has no tag; the first tagged release is 1.1.0.

- Runs a Claude Code task across 5-hour limits: waits for the reset and resumes.
- Weekly budget: `--threshold`, `--max-windows N` and `--max-windows auto --horizon`.
- Measures what one 5-hour window costs in weekly percent and keeps the median
  of recent runs in `~/.claude/nightshift-state.json`.
- Reads usage from Claude's `stream-json` output, the OAuth usage endpoint, or
  `cclimits`, without spending tokens.
- 5-hour gate (`--min-window-left`, default 5%): waits for the reset instead of
  starting a session in an almost spent window, and a session that hits the
  limit within 15 minutes is not counted as a window or a cost sample.
- Long runs switch to fresh sessions seeded with a progress summary after
  `--compress-after` resumes.
