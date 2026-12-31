"""Command-line interface for claude-nightshift."""

from __future__ import annotations

import argparse
import datetime
import json
import signal
import sys
import threading

from claude_nightshift import __version__, agents, control, events, pace
from claude_nightshift.budget import (
    DEFAULT_MIN_WINDOW_LEFT,
    Budget,
    keep_arg,
    margin_arg,
    max_windows_arg,
    spend_arg,
    threshold_arg,
    week_of_arg,
    window_budget_arg,
    window_threshold_arg,
    windows_used_arg,
)
from claude_nightshift.ledger import Ledger, read_runs, reading_as_usage
from claude_nightshift.logsetup import get_logger, setup_logging
from claude_nightshift.runner import (
    Outcome,
    build_session_resume_command,
    run,
    spend_watch_thread,
    watchdog_thread,
    window_clock_thread,
)
from claude_nightshift.session import set_session_file
from claude_nightshift.share import AUTO
from claude_nightshift.status import reminder, set_reminder_file, set_status_file
from claude_nightshift.timeutil import fmt_epoch, parse_duration
from claude_nightshift.usage import Usage, fetch_usage, usage_error, usage_unreachable

__all__ = [
    "build_claude_command",
    "build_parser",
    "capabilities",
    "load_task_file",
    "main",
    "usage_as_json",
]

logger = get_logger(__name__)

DESCRIPTION = (
    "Run Claude Code autonomously until done. Waits out each 5-hour session "
    "limit and resumes, as long as weekly usage stays below --threshold."
)

EPILOG = """Examples:
  claude-nightshift "fix all lint errors"
  claude-nightshift -f task.md -w auto --horizon 10h
  claude-nightshift -t 85 --model opus "refactor auth"
  claude-nightshift -t 90 --effort medium "long refactor"
  claude-nightshift -w auto --horizon 20h "big refactor"
  claude-nightshift -w 2 "spend at most two 5h windows"
  claude-nightshift --run-id a --spend 5 "spend at most 5% of the week"
  claude-nightshift --run-id b --spend auto --spend-share 2 "one of two runs"
  claude-nightshift --week-of now "stop at the weekly reset"
  claude-nightshift -t 95 --reserve 50 --run-id t-1 --task-key t --task-budget 15 "a task"
  claude-nightshift --keep auto "leave me a part of the week that goes down each day"
  claude-nightshift --window-threshold 50 "leave half of each 5-hour window for me"
  claude-nightshift -t 90 --hard-stop --week-margin 1 --run-id a "never past 89%"
  claude-nightshift -t 100 --week-of now --next-threshold 50 "this week, then half of the next"
  claude-nightshift --resume
  claude-nightshift --resume-session ID --session-file s.txt -f task.md
  claude-nightshift --usage-json
  claude-nightshift --runs-json
  claude-nightshift -- claude -p "task" --allowedTools Edit
  claude-nightshift --agent codex -f task.md
  claude-nightshift --agent codex --usage-json

The weekly threshold is checked before each session starts; a running
session is interrupted at it only when you pass --hard-stop. The limits
--window-threshold, --task-budget and --window-budget always hold during a
session too.
-w/--max-windows caps what a single run may spend; 'auto' spreads the
remaining weekly budget evenly over the time left before it resets.
--spend caps this run's own share of the weekly pool, also while other
runs share it; it is enforced during a session too.
--week-of stops the run when the weekly limit resets, so it does not go on
spending the next week's pool. With --next-threshold it may also spend the
next week, up to that threshold: reaching --threshold before the reset
waits for the reset instead of stopping.
Usage figures are read from Claude's own stream, else Claude Code is asked for
them (claude -p /usage) - neither costs tokens.
--agent codex runs OpenAI's Codex CLI (codex exec) instead of Claude Code.
Codex has its own weekly pool: its usage is read with cclimits --codex
(npm install -g cclimits), and its runs have a ledger of their own.

Exit codes:
  0    task completed
  1    failed: Claude error or retries exhausted
  2    usage error (bad arguments)
  3    weekly limit: --threshold reached, no budget left this week
  4    run budget spent (-w N, -w auto or --spend), task not finished yet
  5    weekly usage could not be read, no session started
  6    the week ended: the weekly limit reset after --week-of (with
       --next-threshold: reset a second time)
  7    the task's weekly budget (--task-budget) is spent; the ledger
       (--runs-json) says when to try again
  8    the task's 5-hour budget (--window-budget) is spent; the ledger says
       when to try again (the window's reset)
  130  interrupted
"""


def split_raw_args(argv):
    """Split argv on a bare ``--`` so argparse does not consume the claude args."""
    if "--" in argv:
        idx = argv.index("--")
        return argv[:idx], argv[idx + 1 :]
    return list(argv), []


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="claude-nightshift",
        description=DESCRIPTION,
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("task", nargs="?", default=None,
                        help="Task prompt for Claude (quoted string)")
    parser.add_argument("-f", "--task-file", type=str, default=None, metavar="FILE",
                        help="Read the task prompt from FILE ('-' for stdin) instead "
                             "of the positional argument")
    parser.add_argument("-V", "--version", action="version",
                        version=f"claude-nightshift {__version__}")
    parser.add_argument("--agent", choices=agents.AGENTS, default="claude",
                        help="The coding agent to run: claude (Claude Code) or "
                             "codex (OpenAI's Codex CLI). Each has its own usage "
                             "pool and ledger (default: claude)")
    parser.add_argument("-t", "--threshold", type=float, default=70.0,
                        help="7-day usage %% at or above which no new session is "
                             "started (default: 70)")
    parser.add_argument("-w", "--max-windows", type=max_windows_arg, default=None,
                        metavar="N|auto",
                        help="Cap this run at N five-hour windows, so one task cannot "
                             "spend the whole week. 'auto' derives N from the weekly "
                             "budget left and --horizon. A window counts when the "
                             "run got at least half of it; smaller parts add up "
                             "(default: no cap)")
    parser.add_argument("--windows-used", type=windows_used_arg, default=None,
                        metavar="N",
                        help="With -w N and --run-id: how many of the windows "
                             "earlier runs of the task used (the task is --task-key, "
                             "else the run id). The run goes on with "
                             "that count, and with the window the last run left "
                             "unfinished. The windows a run counts are in "
                             "--runs-json (default: a new count)")
    parser.add_argument("--run-id", type=str, default=None, metavar="ID",
                        help="Name this run in the shared ledger "
                             "(~/.claude/nightshift-ledger.json), which splits the "
                             "weekly usage between runs that are going at the same "
                             "time. Needed for --spend")
    parser.add_argument("--spend", type=spend_arg, default=None, metavar="PCT|auto",
                        help="Stop once this run has spent PCT%% of the weekly pool, "
                             "counting only its own share when several runs go at "
                             "once. Stops a running session too. 'auto' gives it an "
                             "even share of what is left below --threshold "
                             "(see --spend-share)")
    parser.add_argument("--spend-share", type=int, default=1, metavar="N",
                        help="With --spend auto: how many runs share what is left "
                             "below --threshold (default: 1)")
    parser.add_argument("--spend-interval", type=int, default=90, metavar="SEC",
                        help="How often --spend is checked during a session "
                             "(default: 90)")
    parser.add_argument("--week-of", type=week_of_arg, default=None,
                        metavar="EPOCH|now",
                        help="The run belongs to the week that was current at this "
                             "moment (unix seconds, or 'now'): once the weekly limit "
                             "resets after it, start no session and exit 6, instead "
                             "of spending the next week. A session that is running "
                             "at the reset is not cut short (default: off)")
    parser.add_argument("--next-threshold", type=threshold_arg, default=None,
                        metavar="PCT",
                        help="With --week-of: the run may also spend the week "
                             "after that one, up to PCT%% of it. Reaching "
                             "--threshold before the weekly reset waits for the "
                             "reset instead of exiting 3; the run exits 6 at the "
                             "reset after that (default: off)")
    parser.add_argument("--reserve", type=threshold_arg, default=0.0, metavar="PCT",
                        help="Keep PCT%% of the week for yourself, but only the part "
                             "you may still need: it shrinks as the week goes by, and "
                             "what you did not use is released for runs with "
                             "--use-leftover. No session starts while the week's "
                             "usage would reach --threshold minus the kept part; the "
                             "run waits instead (default: 0)")
    parser.add_argument("--keep", type=keep_arg, default=None, metavar="auto|PCT",
                        help="Keep a part of the week for yourself; all tasks stop at "
                             "--threshold minus it. auto: a daily plan, 100%% less a "
                             "seventh of the week for each day that has begun since "
                             "the weekly reset, at least 10%%, and 0 in the last 10 "
                             "hours before the reset. PCT: exactly that much. Wins "
                             "over --reserve (default: off)")
    parser.add_argument("--keep-since", type=float, default=None, metavar="EPOCH",
                        help="When --keep PCT was set (unix time): it holds until the "
                             "reset of that week, then auto does (default: PCT holds "
                             "every week)")
    parser.add_argument("--task-key", type=str, default=None, metavar="KEY",
                        help="The task this run belongs to: runs with the same key "
                             "share one --task-budget (default: the --run-id)")
    parser.add_argument("--task-budget", type=threshold_arg, default=None,
                        metavar="PCT",
                        help="The task may spend PCT%% of the week, over all its runs "
                             "since the weekly reset; then the run exits 7, also "
                             "during a session. Needs --run-id")
    parser.add_argument("--window-budget", type=window_budget_arg, default=None,
                        metavar="PCT",
                        help="The task may raise the usage of each 5-hour window by "
                             "PCT%% of the window, over all its runs since the "
                             "window's reset; then the run exits 8, also during a "
                             "session. Needs --run-id (default: no such budget)")
    parser.add_argument("--use-leftover", action="store_true",
                        help="With --task-budget: go on past the budget with the part "
                             "of the --reserve that was released and not used yet, "
                             "or with --keep while there is room below where all "
                             "tasks stop")
    parser.add_argument("--limits-file", type=str, default=None, metavar="FILE",
                        help="JSON file with any of threshold, reserve, keep, "
                             "keep_since, task_budget, "
                             "use_leftover, window_threshold, window_budget, "
                             "window_margin, week_margin, max_windows; read again "
                             "before every "
                             "session, during one and while waiting, so the limits "
                             "of a running task can change")
    parser.add_argument("--window-threshold", type=window_threshold_arg,
                        default=100.0, metavar="PCT",
                        help="5-hour usage %% at which this run stops working in "
                             "the window, also during a session, waits for the "
                             "window's reset and goes on; the rest of the window is "
                             "left for you. It counts all usage, yours too "
                             "(default: 100, no limit). With a limit no session "
                             "starts while the 5-hour usage cannot be read")
    parser.add_argument("--window-margin", type=margin_arg, default=0.0,
                        metavar="POINTS",
                        help="Stop this many points before --window-threshold: usage "
                             "is read with a delay (default: 0)")
    parser.add_argument("--week-margin", type=margin_arg, default=0.0,
                        metavar="POINTS",
                        help="Stop this many points before --threshold, and before "
                             "what --keep or --reserve keeps below it (default: 0)")
    parser.add_argument("--min-week-left", type=margin_arg, default=0.0,
                        metavar="POINTS",
                        help="Do not start a session unless this many points of the "
                             "week are free below where it would stop (default: 0)")
    parser.add_argument("--horizon", type=parse_duration, default=12 * 3600,
                        metavar="DURATION",
                        help="How long you are leaving nightshift unattended, e.g. 20h, "
                             "90m, 2d. Only used by --max-windows auto (default: 12h)")
    parser.add_argument("--min-window-left", type=float,
                        default=DEFAULT_MIN_WINDOW_LEFT, metavar="PCT",
                        help="Do not start a session unless at least PCT%% of the "
                             "5-hour window is left; wait for the reset instead of "
                             "spending a budgeted window on a few minutes of work "
                             "(default: 5, 0 disables)")
    parser.add_argument("--no-overshoot", action="store_true",
                        help="Do not start a window that is predicted to cross the "
                             "threshold, from what a window cost before")
    parser.add_argument("-i", "--interval", type=int, default=300,
                        help="Seconds between usage checks, --hard-stop without "
                             "--run-id only "
                             "(default: 300)")
    parser.add_argument("-r", "--max-retries", type=int, default=10,
                        help="Max resume attempts across limits and turn caps "
                             "(default: 10). Waits for an API that is down do "
                             "not count; they end after an hour")
    parser.add_argument("-m", "--model", type=str, default=None,
                        help="Claude model: alias (opus, sonnet, haiku, fable) or full "
                             "name (claude-opus-5, claude-sonnet-5, claude-fable-5-1, "
                             "claude-haiku-4-5-20251001)")
    parser.add_argument("-e", "--effort", type=str, default=None,
                        choices=["low", "medium", "high", "xhigh", "max"],
                        help="Effort level for each session. Lower effort spends fewer "
                             "thinking tokens, so more work fits in one 5-hour window")
    parser.add_argument("--resume", action="store_true",
                        help="Resume the last Claude session (claude -c -p continue)")
    parser.add_argument("--resume-session", type=str, default=None, metavar="ID",
                        help="Start by continuing the Claude session ID (claude "
                             "--resume ID -p continue); if that fails at once, start "
                             "the task afresh")
    parser.add_argument("--session-file", type=str, default=None, metavar="FILE",
                        help="Write the id of each Claude session of this run to "
                             "FILE as soon as it is known, for --resume-session later")
    parser.add_argument("-l", "--log", action="store_true",
                        help="Log all output to nightshift_YYYYMMDD_HHMMSS.log")
    parser.add_argument("--log-file", type=str, default=None, metavar="FILE",
                        help="Log all output to a specific file")
    parser.add_argument("--status-file", type=str, default=None, metavar="FILE",
                        help="Where Claude writes its progress summary between "
                             "sessions (default: .nightshift-status.md in the "
                             "working directory)")
    parser.add_argument("--events-file", type=str, default=None, metavar="FILE",
                        help="Append what the run does (waits, sessions, a failed "
                             "--resume-session) to FILE as JSON lines, for a program "
                             "that watches the run")
    parser.add_argument("--capabilities", action="store_true",
                        help="Print the version and the protocol number of the "
                             "options, exit codes and files a wrapper relies on as "
                             "JSON, and exit")
    parser.add_argument("--usage-json", action="store_true",
                        help="Print the current 5-hour and 7-day usage as JSON and "
                             "exit (exit 5 if it cannot be read). Costs no tokens")
    parser.add_argument("--usage-request", choices=["always", "shared", "never"],
                        default="always",
                        help="With --usage-json: may it ask for the usage? always "
                             "(default): yes, unless a run read it within "
                             "--usage-max-age. shared: like a run, only when nobody "
                             "asked within --spend-interval, and the answer goes into "
                             "the ledger for the runs. never: only the ledger's last "
                             "reading, however old, while its windows are open")
    parser.add_argument("--runs-json", action="store_true",
                        help="Print the runs in the shared ledger (what each spent of "
                             "the weekly pool and its --spend budget) as JSON and "
                             "exit. Reads only the local ledger")
    parser.add_argument("--max-turns", type=int, default=None, metavar="N",
                        help="Max agentic turns per Claude session. Hitting it ends the "
                             "session and nightshift resumes, it is not an error")
    parser.add_argument("--compress-after", type=int, default=3, metavar="N",
                        help="After N resumes, switch from full context (--resume "
                             "<session-id>) to compressed context via the status file "
                             "(default: 3)")
    parser.add_argument("--reminder-file", type=str, default=None, metavar="FILE",
                        help="Give Claude the text of FILE each time a session is "
                             "continued or its context was compacted, for rules "
                             "that it can lose. Claude only")
    parser.add_argument("--hard-stop", action="store_true",
                        help="Terminate a RUNNING session once --threshold (less what "
                             "--keep or --reserve keeps) is reached; off by default. With "
                             "--run-id the usage is checked like --spend, and the "
                             "session goes on later when there is room again; "
                             "without it, every --interval seconds, and the run ends")
    parser.add_argument("--allow-unknown-usage", action="store_true",
                        help="Start a session even when weekly usage cannot be read. "
                             "By default an unreadable usage figure stops the run")
    parser.add_argument("--usage-max-age", type=int, default=120, metavar="SEC",
                        help="How long a usage reading from Claude's stream stays "
                             "usable before Claude Code is asked again (default: 120)")
    parser.add_argument("--raw-output", action="store_true",
                        help="Do not use stream-json; show Claude's plain text output "
                             "and fall back to matching limit messages as text")
    parser.add_argument("--dry-run", action="store_true",
                        help="Print the command that would be run, then exit")
    return parser


def load_task_file(path):
    """Read a task prompt from ``path``, or from stdin when it is ``-``.

    Raises ``ValueError`` with a user-facing message when the file cannot be
    read or holds nothing but whitespace.
    """
    try:
        if path == "-":
            text = sys.stdin.read()
        else:
            with open(path, encoding="utf-8") as f:
                text = f.read()
    except (OSError, UnicodeDecodeError) as exc:
        raise ValueError(f"cannot read task file {path!r}: {exc}") from None
    text = text.strip()
    if not text:
        raise ValueError(f"task file {path!r} is empty")
    return text


def capabilities() -> dict:
    """What ``--capabilities`` prints: a wrapper checks ``protocol``."""
    return {"name": "claude-nightshift", "version": __version__,
            "protocol": events.PROTOCOL, "agents": agents.agent_status()}


def usage_as_json(usage, runs=None, shares=None, window_cost=None, requested=False,
                  read_at=None, extra_task=None, next_task=None):
    """The ``--usage-json`` document for a Usage snapshot, the ledger's runs
    and, with ``--keep`` or ``--reserve``, the shares of the week. ``requested``: this call
    asked for the usage. ``read_at``: when the weekly and the 5-hour figure
    were read, when not together. ``extra_task``: whether the figures allow one
    more task near the end of the window (:mod:`claude_nightshift.extra`).
    ``next_task``: whether the clock of the window allows a next task
    (:mod:`claude_nightshift.pace`)."""
    weekly_at, five_hour_at = read_at or (usage.observed_at, usage.observed_at)
    return json.dumps({
        "weekly_pct": usage.weekly_pct,
        "weekly_resets": usage.weekly_resets,
        "five_hour_pct": usage.five_hour_pct,
        "five_hour_resets": usage.five_hour_resets,
        "source": usage.source,
        "observed_at": usage.observed_at,
        "weekly_at": weekly_at if usage.weekly_pct is not None else None,
        "five_hour_at": five_hour_at if usage.five_hour_pct is not None else None,
        "requested": requested,
        "runs": runs or {},
        "shares": shares.as_dict() if shares else None,
        "window_cost": window_cost,
        "extra_task": extra_task,
        "next_task": next_task,
        "agent": agents.current_name(),
    })


def _last_reading(ledger):
    """The ledger's last reading as ``(usage, (weekly_at, five_hour_at))``,
    each figure only while its week or window is open; ``(None, None)`` when
    there is none."""
    last, now = ledger.last_reading() or {}, ledger.clock()

    def figure(name):
        pct, resets = last.get(f"{name}_pct"), last.get(f"{name}_resets")
        return (None, None) if resets and resets <= now else (pct, resets)

    weekly, five = figure("weekly"), figure("five_hour")
    if weekly[0] is None and five[0] is None:
        return None, None
    read_at = (last["at"], last.get("five_hour_at"))
    known = [at for at, (pct, _) in zip(read_at, (weekly, five), strict=True)
             if pct is not None]
    return Usage(*weekly, *five, source="ledger",
                 observed_at=min(at or 0.0 for at in known)), read_at


def print_usage_json(args) -> int:
    # Not a run of its own: it only shares its reading with the runs.
    ledger = Ledger("usage-json", entry=False)
    is_claude = agents.current_name() == "claude"
    requested, read_at = False, None
    has_window = is_claude
    if args.usage_request == "never":
        usage, read_at = _last_reading(ledger)
        # Its last window may be over: that is not a missing figure.
        has_window = is_claude and (ledger.last_reading() or {}).get("five_hour_pct") is None
    elif args.usage_request == "shared":
        def recent():
            last = ledger.last_reading()
            # A Codex plan may have no 5-hour window: its readings are whole without it.
            with_window = is_claude or (last or {}).get("five_hour_pct") is not None
            return reading_as_usage(last, ledger.clock(), args.usage_max_age, with_window)

        usage = recent()
        if usage is None and ledger.claim_request(args.spend_interval):
            requested = True
            usage = fetch_usage(attempts=1)
    else:
        # Runs that are going have just asked: no second request.
        usage = ledger.recent_reading(args.usage_max_age, with_window=True)
        if usage is None:
            requested = True
            usage = fetch_usage(attempts=1)
    if requested:
        ledger.observe(usage)
    # The last reading may be of the 5-hour window alone.
    if usage is None or (usage.weekly_pct is None and args.usage_request != "never"):
        error = "usage could not be read"
        if args.usage_request == "never":
            error = "the ledger has no reading of the current windows"
        elif not requested:
            error = "the usage was asked for a moment ago"
        elif usage_unreachable():
            error = "no answer from the usage service (is this computer online?)"
        elif agents.current_name() == "codex":
            error = ("Codex usage could not be read (is cclimits installed and "
                     "Codex logged in?)")
        elif usage_error():
            error = f"usage could not be read: {usage_error()}"
        print(json.dumps({"error": error, "agent": agents.current_name(),
                          "requested": requested,
                          "unreachable": requested and usage_unreachable()}))
        return int(Outcome.USAGE_UNKNOWN)
    budget = Budget(args.threshold, reserve=args.reserve, ledger=ledger,
                    keep=args.keep, keep_since=args.keep_since,
                    window_threshold=args.window_threshold,
                    window_margin=args.window_margin, week_margin=args.week_margin)
    if requested:  # what the runs go by
        usage = budget.highest(usage)
    shares = (None if usage.weekly_pct is None else
              budget.compute_shares(usage.weekly_pct, usage.weekly_resets))
    five_hour_at = read_at[1] if read_at else usage.observed_at
    print(usage_as_json(usage, read_runs(agent=agents.current_name()), shares,
                        budget.window_cost, requested, read_at,
                        budget.extra_task(usage, five_hour_at, shares),
                        pace.figures(usage, ledger.clock(), has_window=has_window)))
    return 0


def build_base_flags(args, structured):
    """Flags that apply to every session, including resumes."""
    return agents.current().base_flags(model=args.model, effort=args.effort,
                                       max_turns=args.max_turns,
                                       structured=structured,
                                       reminder_file=args.reminder_file)


def build_claude_command(args, base_flags, structured):
    """Build the claude command list from parsed args.

    Two modes: raw claude args after ``--`` (full control), or the simple form
    built from the task prompt and nightshift's own flags.
    """
    agent = agents.current()
    if args.claude_raw:
        cmd = list(args.claude_raw)
        if agent.name == "claude" and structured and "--output-format" not in cmd:
            cmd.extend(["--output-format", "stream-json", "--verbose"])
        if agent.name == "codex" and structured and "--json" not in cmd:
            cmd.insert(2 if cmd[1:2] == ["exec"] else 1, "--json")
        return cmd

    if args.resume:
        return agent.continue_last_command(base_flags, "continue" + reminder())

    if not args.task:
        return None

    return agent.fresh_command(base_flags, args.task)


def resolve_log_path(args):
    if args.log_file:
        return args.log_file
    if args.log:
        return f"nightshift_{datetime.datetime.now():%Y%m%d_%H%M%S}.log"
    return None


def log_banner(args, budget, claude_cmd) -> None:
    logger.info("Starting claude-nightshift")
    logger.info(f"  Agent         : {agents.current().label}")
    logger.info(f"  Command       : {' '.join(claude_cmd)}")
    logger.info(f"  Weekly gate   : start a session only below {args.threshold}%")
    if args.run_id:
        logger.info(f"  Run id        : {args.run_id}")
    if args.spend == "auto":
        logger.info(f"  Spend budget  : auto, split {args.spend_share} way(s)")
    elif args.spend:
        logger.info(f"  Spend budget  : {args.spend:g}% of the weekly pool")
    if args.week_of is not None and args.next_threshold is not None:
        logger.info(f"  Week          : the one current at {fmt_epoch(args.week_of)} "
                    f"up to {args.threshold:g}%, then the next one up to "
                    f"{args.next_threshold:g}%; stop at the reset after that")
    elif args.week_of is not None:
        logger.info(f"  Week          : the one current at {fmt_epoch(args.week_of)}; "
                    f"stop when the weekly limit resets")
    if budget.keep is not None:
        how = ("by the daily plan" if budget.keep == AUTO
               else f"{budget.keep:g}% of the week"
               + (", until the weekly reset" if budget.keep_since else ""))
        logger.info(f"  Kept for you  : {how}")
    elif budget.reserve:
        logger.info(f"  Kept for you  : {budget.reserve:g}% of the week, released as "
                    f"the week goes by")
    if budget.task_budget is not None:
        key = args.task_key or args.run_id
        extra = ", may use what you leave unused" if budget.use_leftover else ""
        logger.info(f"  Task budget   : {budget.task_budget:g}% of the week for "
                    f"task {key}{extra}")
    if budget.window_limited:
        logger.info(f"  Window limit  : work in a 5-hour window only below "
                    f"{budget.window_threshold - budget.window_margin:g}% of it "
                    f"(limit {budget.window_threshold:g}%)")
    if budget.window_budget is not None:
        logger.info(f"  Window budget : {budget.window_budget:g}% of each 5-hour window "
                    f"for this task")
    if args.limits_file:
        logger.info(f"  Limits file   : {args.limits_file}")
    if args.max_windows == "auto":
        logger.info(f"  Window budget : auto, over a {args.horizon / 3600:.0f}h horizon")
    elif args.max_windows:
        used = f", {args.windows_used} used by earlier runs" if args.windows_used else ""
        logger.info(f"  Window budget : {args.max_windows} x 5h window(s){used}")
    if budget.predictive:
        estimate = "measured" if budget.cost_is_measured else "estimated, no samples yet"
        logger.info(
            f"  Window cost   : ~{budget.window_cost:.1f}% of weekly ({estimate})"
        )
    if args.min_window_left > 0:
        logger.info(
            f"  5-hour gate   : need {args.min_window_left:.0f}% of the "
            f"window left to start"
        )
    if args.resume_session:
        fresh = "the task" if args.task or args.claude_raw else "nothing"
        logger.info(f"  Resume session: {args.resume_session} (if it fails at "
                    f"once: start {fresh} afresh)")
    if args.session_file:
        logger.info(f"  Session file  : {args.session_file}")
    if args.status_file:
        logger.info(f"  Status file   : {args.status_file}")
    if args.events_file:
        logger.info(f"  Events file   : {args.events_file}")
    logger.info(f"  Max retries   : {args.max_retries}")
    logger.info(f"  Compress after: {args.compress_after} resumes")
    if args.effort:
        logger.info(f"  Effort        : {args.effort}")
    if args.max_turns:
        logger.info(f"  Max turns     : {args.max_turns} (resumable)")
    if args.hard_stop:
        every = args.spend_interval if args.run_id else args.interval
        logger.info(f"  Hard stop     : on, polling every {every}s")


def install_sigint_handler() -> None:
    def handle_sigint(_sig, _frame):
        logger.info("\nInterrupted by user.")
        control.set_stop("interrupted by user")
        control.terminate_process(control.get_current_process(), grace=5)
        sys.exit(int(Outcome.INTERRUPTED))

    signal.signal(signal.SIGINT, handle_sigint)


def main(argv=None) -> int:
    argv, claude_raw = split_raw_args(sys.argv[1:] if argv is None else list(argv))

    parser = build_parser()
    args = parser.parse_args(argv)
    args.claude_raw = claude_raw

    agents.set_agent(args.agent)

    if args.capabilities:
        print(json.dumps(capabilities()))
        return 0
    if args.usage_json:
        return print_usage_json(args)
    if args.runs_json:
        explicit = "--agent" in argv or any(a.startswith("--agent=") for a in argv)
        print(json.dumps(read_runs(agent=args.agent if explicit else None)))
        return 0

    if args.spend is not None and not args.run_id:
        parser.error("--spend needs --run-id")
    if args.window_budget is not None and not args.run_id:
        parser.error("--window-budget needs --run-id")
    if (args.task_budget is not None or args.use_leftover) and not args.run_id:
        parser.error("--task-budget and --use-leftover need --run-id")
    if args.use_leftover and args.task_budget is None and not args.limits_file:
        parser.error("--use-leftover needs --task-budget")
    if args.windows_used is not None and (
            not args.run_id or not isinstance(args.max_windows, int)):
        parser.error("--windows-used needs --run-id and -w N")
    if args.spend_share < 1:
        parser.error("--spend-share must be at least 1")
    if args.next_threshold is not None and args.week_of is None:
        parser.error("--next-threshold needs --week-of")
    if args.next_threshold is not None and args.hard_stop:
        parser.error("--next-threshold cannot be combined with --hard-stop")
    if args.resume_session is not None and args.resume:
        parser.error("give either --resume or --resume-session, not both")
    if args.resume_session is not None and not args.resume_session.strip():
        parser.error("--resume-session needs a session id")

    set_status_file(args.status_file)
    set_reminder_file(args.reminder_file)
    set_session_file(args.session_file)
    events.set_events_file(args.events_file)

    if args.task_file is not None:
        if args.task is not None:
            parser.error("give the task either as an argument or with -f, not both")
        try:
            args.task = load_task_file(args.task_file)
        except ValueError as exc:
            parser.error(str(exc))

    structured = not args.raw_output
    base_flags = build_base_flags(args, structured)
    claude_cmd = build_claude_command(args, base_flags, structured)
    resume_cmd = None
    if args.resume_session:
        resume_cmd = build_session_resume_command(args.resume_session, base_flags)

    if not claude_cmd and not resume_cmd:
        parser.print_help()
        return 1

    if args.dry_run:
        preview = agents.current().unattended(resume_cmd or claude_cmd)
        print(" ".join(preview))
        return 0

    log_path = resolve_log_path(args)
    setup_logging(log_path)
    if log_path:
        logger.info(f"Logging to {log_path}")

    ledger = Ledger(args.run_id, key=args.task_key) if args.run_id else None
    budget = Budget(
        args.threshold,
        max_windows=args.max_windows,
        horizon=args.horizon,
        predictive=args.no_overshoot,
        spend=args.spend,
        spend_share=args.spend_share,
        ledger=ledger,
        week_of=args.week_of,
        next_threshold=args.next_threshold,
        reserve=args.reserve,
        keep=args.keep,
        keep_since=args.keep_since,
        task_budget=args.task_budget,
        use_leftover=args.use_leftover,
        limits_file=args.limits_file,
        window_threshold=args.window_threshold,
        window_budget=args.window_budget,
        window_margin=args.window_margin,
        week_margin=args.week_margin,
        min_week_left=args.min_week_left,
        hard_stop=args.hard_stop,
        windows_used=args.windows_used,
    )
    budget.reload_limits()

    log_banner(args, budget, resume_cmd or claude_cmd)

    if args.hard_stop and not ledger:
        threading.Thread(
            target=watchdog_thread,
            args=(args.threshold, args.interval),
            daemon=True,
        ).start()

    if ledger:
        ledger.start(budget.spend_cap)
    if (ledger and (args.spend is not None or args.limits_file)) or (
            budget.watched if ledger else budget.window_limited):
        threading.Thread(
            target=spend_watch_thread,
            args=(budget, args.spend_interval),
            daemon=True,
        ).start()

    if args.agent != "claude":
        threading.Thread(target=window_clock_thread, args=(budget,),
                         daemon=True).start()

    install_sigint_handler()

    try:
        outcome = run(
            claude_cmd,
            budget,
            max_retries=args.max_retries,
            compress_after=args.compress_after,
            base_flags=base_flags,
            structured=structured,
            usage_max_age=args.usage_max_age,
            allow_unknown=args.allow_unknown_usage,
            min_window_left=args.min_window_left,
            resume_session=args.resume_session,
        )
    finally:
        if ledger:
            ledger.finish()
            logger.info(f"Spent by this run: {ledger.spent:.1f}% of the weekly pool")
    return int(outcome)


def run_cli() -> None:
    """Console-script entry point."""
    sys.exit(main())
