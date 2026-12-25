"""The retry loop: gate, run a session, interpret it, wait, resume."""

from __future__ import annotations

import enum
import time

from claude_nightshift import agents, control, events
from claude_nightshift.budget import DEFAULT_MIN_WINDOW_LEFT, FIVE_HOURS
from claude_nightshift.ledger import reading_as_usage
from claude_nightshift.logsetup import get_logger
from claude_nightshift.session import classify, run_session
from claude_nightshift.status import (
    extract_task_from_command,
    inject_prompt,
    read_status_file,
    status_instruction,
)
from claude_nightshift.timeutil import fmt_epoch
from claude_nightshift.usage import (
    fetch_usage,
    rate_limited_retry_after,
    token_expired,
    usage_unreachable,
)

__all__ = [
    "Outcome",
    "build_resume_command",
    "build_session_resume_command",
    "rate_limit_wait",
    "resolve_wait_target",
    "run",
    "spend_watch_thread",
    "watchdog_thread",
    "weekly_gate",
    "window_clock_thread",
    "window_ready",
]

logger = get_logger(__name__)

SKIP_PERMISSIONS_FLAG = agents.SKIP_PERMISSIONS_FLAG

# How long to wait when the reset time cannot be determined at all.
FALLBACK_WAIT_SECONDS = 600
# A reading whose 5-hour window ended longer ago than this is no longer the
# endpoint lagging behind the reset: no new window has begun.
LAGGING_RESET_SECONDS = 600
# Slack added after a known reset time, so we never wake a moment too early.
RESET_GRACE_SECONDS = 30
# What Claude calls the limit of the whole week; those of one model begin with it.
WHOLE_WEEK = "seven_day"
# While it waits for the 5-hour ceiling or the weekly line: how often the limits
# file is read again, so that a new limit takes effect at once.
LIMITS_CHECK_SECONDS = 30
# During such a wait: how often the usage is asked for, as the user can reset it
# before its time.
WAIT_USAGE_SECONDS = 300
# While a session runs: how often the limits file and the ledger are looked at.
# The usage endpoint is asked far less often (--spend-interval).
WATCH_SECONDS = 15
# Consecutive pre-session waits before giving up on the 5-hour gate and running
# anyway. Bounds the loop if a usage source is stuck reporting a spent window.
# Only without --window-threshold: above that ceiling nothing starts.
MAX_WINDOW_DEFERRALS = 3
# The stops that end only the session (Budget.session_stop): the run looks at
# the gate again, waits there as long as needed and goes on with the same
# session.
PAUSE_KINDS = ("window_limit", "week_line", "usage_stale")
# The refusals of the gate that come from what is spent of the week.
WEEK_KINDS = ("weekly_limit", "wait_reserve", "wait_week", "task_budget")
# How many times in a row a session that was interrupted from outside is
# continued before the run fails.
MAX_INTERRUPTIONS = 2
# What continues it. The interrupted session ends with a note that tells Claude
# to stop and wait for the user, so a bare "continue" may not be enough.
INTERRUPTED_PROMPT = (
    "The previous turn was interrupted by accident, by a signal from another "
    "process. The interruption did not come from the user, and nobody is "
    "waiting to answer: do not stop and wait for the user. Check what the "
    "interrupted step left behind and go on with the task until it is done."
)
# How long the gate keeps waiting for a usage endpoint that answers HTTP 429
# before it gives up (exit 5), and the steps it waits in between: 5, 10, 15,
# 15 ... minutes, or longer when the endpoint's Retry-After says so.
RATE_LIMIT_PATIENCE = 3600
RATE_LIMIT_STEP = 300
RATE_LIMIT_MAX_STEP = 900
# The same for the agent's own API (HTTP 500, 529, a refused connection): how long the
# run waits in all before it fails, and the steps: 1, 2, 3, 4, 5, 5 ... minutes.
OUTAGE_PATIENCE = 3600
OUTAGE_STEP = 60
OUTAGE_MAX_STEP = 300


class Outcome(enum.IntEnum):
    """How a run ended. The value is the process exit code.

    1 and 2 keep their usual meanings (generic failure, and the usage error
    argparse already exits with); 130 is the shell convention for SIGINT.
    """

    COMPLETED = 0  # the task finished
    FAILED = 1  # Claude failed or retries ran out
    WEEKLY_LIMIT = 3  # --threshold or Claude's own limit: no budget left this week
    RUN_BUDGET = 4  # this run's window budget is spent, task unfinished
    USAGE_UNKNOWN = 5  # weekly usage could not be read, so no session was started
    WEEK_ENDED = 6  # --week-of: the weekly limit reset, the new week is not this run's
    # --task-budget spent this week, or the weekly limit of the model reached;
    # the ledger says when to retry
    TASK_BUDGET = 7
    WINDOW_BUDGET = 8  # --window-budget spent in this 5-hour window; the same
    INTERRUPTED = 130  # stopped by the user


def _stopped_outcome():
    """Map a stop request (watchdog or SIGINT) to an Outcome."""
    if control.stop_kind() == "weekly_limit":
        return Outcome.WEEKLY_LIMIT
    if control.stop_kind() == "run_budget":
        return Outcome.RUN_BUDGET
    if control.stop_kind() == "task_budget":
        return Outcome.TASK_BUDGET
    if control.stop_kind() == "window_budget":
        return Outcome.WINDOW_BUDGET
    return Outcome.INTERRUPTED


def _stop_requested() -> bool:
    """Should the whole run stop? A request to end only the session that came
    when it was already over is forgotten: the gate looks at the limits anyway."""
    if control.should_stop() and control.stop_kind() in PAUSE_KINDS:
        control.clear_stop()
    return control.should_stop()


def _finished(session) -> bool:
    """Did the agent say that the task is done? A session that was stopped
    just as it ended is still a finished one."""
    return ((session.result is not None or session.turn_completed)
            and session.returncode == 0 and classify(session) == "success")


def _wait(reason, seconds, message, sleep=None):
    """Log ``message``, write a ``wait`` event and sleep ``seconds``.

    ``sleep`` does the sleeping (default: an interruptible sleep); what it
    returns is returned. A ``wait-end`` event follows when it is over.
    """
    logger.warning(message)
    events.emit("wait", reason=reason, until=round(time.time() + seconds),
                message=message, agent=agents.current_name())
    try:
        return (sleep or control.interruptible_sleep)(seconds)
    finally:
        events.emit("wait-end")


def _window_limit_wait(budget, seconds):
    """Sleep out a wait that one of the limits set. ``"stop"`` if a stop was
    requested, ``"limits"`` if ``--limits-file`` changed a limit meanwhile,
    ``"reset"`` if the usage was reset before its time (the caller looks again
    at once), None when the time is up: by the clock, which also goes on while
    the computer sleeps."""
    end = time.time() + seconds
    limits = budget.limits()
    ledger = budget.ledger
    known_reset = _early_reset(ledger)
    while seconds > 0:
        part = (min(seconds, LIMITS_CHECK_SECONDS) if budget.limits_file or ledger
                else seconds)
        if control.interruptible_sleep(part):
            return "stop"
        budget.reload_limits()
        if budget.limits() != limits:
            logger.info("The limits changed; looking again instead of waiting on")
            return "limits"
        if ledger:
            # An expired token is left alone: refreshing it is a claude call,
            # and a user who resets the usage has a session that refreshes it.
            if (not (agents.current_name() == "claude" and token_expired())
                    and ledger.claim_request(WAIT_USAGE_SECONDS)):
                ledger.observe(fetch_usage(attempts=1))
            if _early_reset(ledger) != known_reset:
                logger.info("The usage was reset; looking again instead of waiting on")
                return "reset"
        elif not budget.limits_file:
            break  # that one sleep was all of it
        seconds = end - time.time()
    return None


def _early_reset(ledger):
    """When the ledger last took in a reset before its time, or None."""
    return ((ledger.last_reading() if ledger else None) or {}).get("early_reset_at")


def _known_usage(budget, max_age):
    """The ledger's last reading as a Usage, when it is recent enough."""
    ledger = budget.ledger
    return reading_as_usage(ledger.last_reading(), ledger.clock(), max_age,
                            budget.needs_window_figure)


def watchdog_thread(threshold, interval) -> None:
    """Poll usage and kill a *running* session at the threshold (``--hard-stop``).

    Off by default: it destroys in-progress work and prevents the status file
    from being written.
    """
    logger.info(
        f"[watchdog] Hard stop armed - threshold={threshold}%, interval={interval}s"
    )

    while True:
        if control.interruptible_sleep(interval):
            break

        usage = fetch_usage(attempts=1)
        if usage is None or usage.weekly_pct is None:
            continue

        logger.info(f"[watchdog] 7-day usage: {usage.weekly_pct:.1f}%")

        if usage.weekly_pct >= threshold:
            reason = (
                f"7-day usage {usage.weekly_pct:.1f}% reached threshold {threshold}%"
            )
            logger.warning(f"[watchdog] {reason} - stopping Claude")
            control.set_stop(reason, kind="weekly_limit")
            control.terminate_process(control.get_current_process())
            break

    logger.info("[watchdog] Exited")


def _stop_session(kind, reason) -> None:
    logger.warning(f"[limits] {reason} - stopping {agents.current().label}")
    control.set_stop(reason, kind=kind)
    control.terminate_process(control.get_current_process())


def spend_watch_thread(budget, interval) -> None:
    """Stop a *running* session at one of the limits that hold during a
    session (:meth:`Budget.session_stop`): the 5-hour ceiling, with
    ``--hard-stop`` the weekly one, and the budgets of the run and its task.

    With several runs sharing the pool, one that ran on past its limit would
    spend what the others, or the user, were given. The usage endpoint is
    asked only when no run has recorded a reading in the last ``interval``
    seconds; changed limits and the readings of other runs and of Claude's
    own stream are looked at every ``WATCH_SECONDS``.
    """
    ledger = budget.ledger
    # Without a ledger every look asks the endpoint.
    every = interval if ledger is None else min(interval, WATCH_SECONDS)
    while True:
        if control.interruptible_sleep(every):
            if control.stop_kind() not in PAUSE_KINDS:
                break
            # The run is taking in the stop of its session; it goes on, and so
            # does this watch.
            time.sleep(0.2)
        budget.reload_limits()
        if control.get_current_process() is None or not budget.watched:
            continue
        if ledger is None:
            # --window-threshold without --run-id: no ledger to share readings.
            usage = fetch_usage(attempts=1)
            reason = usage and budget.window_refusal(usage.five_hour_pct,
                                                     usage.five_hour_resets)
            if reason:
                _stop_session("window_limit", reason)
            continue
        if ledger.claim_request(interval):
            ledger.observe(fetch_usage(attempts=1))
        else:
            # Pick up what the other runs' readings attributed to this one.
            ledger.refresh()
        budget.look_at_window()
        stop = budget.session_stop()
        if stop and control.get_current_process() is not None:
            _stop_session(*stop)
            if stop[0] not in PAUSE_KINDS:
                break


# How often the session clock (pools without a 5-hour window) is looked at.
CLOCK_CHECK_SECONDS = 30


def window_clock_thread(budget, interval=CLOCK_CHECK_SECONDS) -> None:
    """For a pool without a 5-hour window: stop the running session once the
    run's session time has used its windows (-w N, 5 hours each), so a
    task that is never finished still ends."""
    while not control.interruptible_sleep(interval):
        if control.get_current_process() is None:
            continue
        if budget.no_short_window:
            budget.look_at_window()
        if budget.clock_windows_spent():
            reason = (f"{budget.max_windows} x 5 hours of session time used "
                      f"(this plan has no 5-hour window)")
            logger.warning(f"[clock] {reason} - stopping {agents.current().label}")
            control.set_stop(reason, kind="run_budget")
            control.terminate_process(control.get_current_process())
            break


def _window_over(budget, at_limit=False) -> bool:
    """There is no room left in the 5-hour window: judge it (``-w``). True
    when it was the run's last one; there is no reset to wait for then."""
    budget.windows.over(at_limit)
    spent = budget.windows_spent()
    if spent:
        logger.warning(f"Not starting another session: {spent}")
    return bool(spent)


def _week_ends_before(budget, usage, target) -> bool:
    """Would waiting until ``target`` outlast this run's week (``--week-of``)?
    Then there is nothing to wait for: the run would only stop when it wakes."""
    ends = budget.week_ends(usage)
    if not (ends and target and target >= ends):
        return False
    logger.warning(
        f"The weekly limit resets at {fmt_epoch(ends)}, before the wait ends "
        f"at {fmt_epoch(target)}; this run's week is over (--week-of)"
    )
    return True


def _wait_for_week(budget, reason) -> bool:
    """Wait for the weekly reset at ``budget.wait_until`` (--next-threshold).
    True when the run was stopped meanwhile."""
    wait_seconds = budget.wait_until - time.time() + RESET_GRACE_SECONDS
    if wait_seconds <= RESET_GRACE_SECONDS:
        # The reset time has passed but the reading does not show the
        # new week yet; look again a little later.
        wait_seconds = FALLBACK_WAIT_SECONDS
    if not (_wait("weekly", wait_seconds,
                  f"Not starting another session yet: {reason} "
                  f"(~{wait_seconds / 3600:.1f} hours).") and _stop_requested()):
        return False
    logger.info(f"Stopped during wait: {control.stop_reason()}")
    return True


def _weekly_refusal(session):
    """The weekly limit that refused the session, as Claude names it:
    ``seven_day`` for the whole week, ``seven_day_opus`` and the like for one
    model. None for another limit, and when it has reset meanwhile."""
    kind, resets = session.refused_type, session.refused_resets
    if not kind or not kind.startswith(WHOLE_WEEK) or (resets and resets <= time.time()):
        return None
    return kind


def _rest_for_model(budget, session) -> None:
    """The model of the session is at its weekly limit: record when to try
    again. Another task with another model can work meanwhile."""
    until = ""
    if session.refused_resets:
        retry = session.refused_resets + RESET_GRACE_SECONDS
        until = f"; try again at {fmt_epoch(retry)}"
        if budget.ledger:
            budget.ledger.set_retry_at(retry)
    logger.warning(f"The weekly limit of this model is reached "
                   f"({session.refused_type}){until}")


def weekly_gate(budget, cached, max_age, allow_unknown):
    """Check whether another session may start.

    Uses ``cached`` (from the last rate_limit_event) when it is younger than
    ``max_age`` seconds, or what another run read as recently, otherwise
    queries the usage endpoint. When a rule needs the 5-hour figure, a
    reading without one will not do.
    Returns ``(allowed, reason, usage_or_None)``.
    """
    budget.reload_limits()
    budget.allow_unknown = allow_unknown
    is_claude = agents.current_name() == "claude"
    with_window = budget.needs_window_figure and is_claude

    def usable(usage):
        return (usage is not None and usage.weekly_pct is not None
                and (usage.five_hour_pct is not None or not with_window))

    usage = cached if usable(cached) and cached.age <= max_age else None
    if usage is None and budget.ledger:
        usage = budget.ledger.recent_reading(max_age, with_window)
    if usage is None:
        usage = fetch_usage()

    if not usable(usage):
        missing = "weekly" if usage is None or usage.weekly_pct is None else "5-hour"
        if allow_unknown:
            return True, f"{missing} usage unknown - proceeding (--allow-unknown-usage)", None
        budget.stop_kind = "no_window_figure" if missing == "5-hour" else None
        return (
            False,
            f"{missing} usage could not be determined "
            "(use --allow-unknown-usage to proceed anyway)",
            None,
        )

    if budget.ledger:
        budget.ledger.observe(usage)
        usage = budget.highest(usage)
    budget.no_short_window = not is_claude and usage.five_hour_pct is None
    budget.plan(usage)
    allowed, reason = budget.check(usage)
    return allowed, reason, usage


def rate_limit_wait(waited, waits, retry_after):
    """Seconds to wait before the gate asks a rate-limited usage endpoint
    again, or None once ``RATE_LIMIT_PATIENCE`` is used up.

    ``waited`` is how long the gate has already waited for it, in ``waits``
    waits; ``retry_after`` is what the endpoint asked for (0 if nothing).
    A 429 is the endpoint being busy, not a sign that the budget is spent, so
    it should not end a run that has hours of work ahead of it.
    A ``Retry-After`` longer than ``RATE_LIMIT_MAX_STEP`` is cut to it: the
    endpoint has asked for most of an hour and answered well before that,
    and one request every 15 minutes is no load on it.
    """
    left = RATE_LIMIT_PATIENCE - waited
    if left <= 0:
        return None
    step = min(RATE_LIMIT_MAX_STEP, RATE_LIMIT_STEP * (waits + 1))
    return min(left, max(step, min(retry_after or 0, RATE_LIMIT_MAX_STEP)))


def window_ready(usage, min_left, limit=100.0, margin=0.0):
    """Is there enough of the 5-hour window left to be worth starting a session?

    The weekly gate answers "is there budget this week?"; it says nothing about
    the window the next session would actually run in. Starting nine minutes
    before a reset buys a session that dies on the limit having done nothing.
    With ``--window-threshold`` (``limit``) the window ends there for this run.

    The run stops ``margin`` points before it (``--window-margin``).

    Returns ``(ready, reason, reset_at)``. Without a ``limit``, anything this
    cannot establish reads as ready: the gate then only fires on a figure it
    really has. At a ``limit`` nothing starts, also when it is not known when
    the window resets (``reset_at`` is then None).
    """
    limit = 100.0 if limit is None else float(limit)
    if (min_left <= 0 and limit >= 100) or usage is None or usage.five_hour_pct is None:
        return True, "", None

    now = time.time()
    reset_at = usage.five_hour_resets
    if limit < 100 and reset_at and reset_at < now - LAGGING_RESET_SECONDS:
        # The window is long over and the source knows of no newer one.
        return True, "", None

    left = limit - (margin if limit < 100 else 0.0) - usage.five_hour_pct
    if left > 0 and left >= min_left:
        return True, "", None

    # No credible reset time to wait for.
    if not reset_at or reset_at <= now or reset_at - now > FIVE_HOURS + 600:
        if limit >= 100:
            # Let the session run and let the limit handling deal with it,
            # exactly as before this gate existed.
            return True, "", None
        reset_at = None

    if limit < 100:
        early = f", less {margin:g} to stop early" if margin else ""
        return False, (
            f"5-hour window is {usage.five_hour_pct:.0f}% spent, the window "
            f"limit is {limit:g}%{early} ({max(0.0, left):.0f}% left, need "
            f"{max(min_left, 0):.0f}%)"
        ), reset_at
    return False, (
        f"5-hour window is {usage.five_hour_pct:.0f}% spent "
        f"({left:.0f}% left, need {min_left:.0f}%)"
    ), reset_at


def resolve_wait_target(session):
    """Work out when the 5-hour window resets. Unix epoch seconds, or None.

    Prefers the exact reset time Claude streamed to us, then the usage endpoint,
    then falls back to parsing the message text.
    """
    if session.usage and session.usage.five_hour_resets:
        return session.usage.five_hour_resets

    usage = fetch_usage(attempts=2)
    if usage and usage.five_hour_resets:
        return usage.five_hour_resets

    from claude_nightshift.limits import parse_renewal_time

    parsed = parse_renewal_time(session.output_text)
    return parsed.timestamp() if parsed else None


def build_session_resume_command(session_id, base_flags, prompt="continue"):
    """The command that continues the agent's session ``session_id``."""
    return agents.current().resume_command(session_id, base_flags,
                                           prompt + status_instruction())


def build_resume_command(retries, compress_after, session_id, original_task, base_flags):
    """Build the command for resume attempt number ``retries``."""
    if retries < compress_after and session_id:
        # Full context resume - continue the real conversation by id.
        cmd = build_session_resume_command(session_id, base_flags)
        return cmd, f"full context (--resume {session_id[:8]})"

    agent = agents.current()

    if retries < compress_after:
        # No session id captured; fall back to "most recent in this directory".
        cmd = agent.unattended(agent.continue_last_command(
            base_flags, "continue" + status_instruction()))
        return cmd, "full context (-c)"

    # Compressed context resume - fresh start seeded with the status summary.
    status = read_status_file()
    parts = []
    if original_task:
        parts.append(f"Original task: {original_task}")
    if status:
        parts.append(f"Progress from previous session:\n\n{status}")
    parts.append("Continue where you left off." + status_instruction())
    cmd = agent.unattended(agent.fresh_command(base_flags, "\n\n".join(parts)))
    return cmd, "compressed context (fresh)"


def run(
    command,
    budget,
    max_retries=10,
    compress_after=3,
    base_flags=(),
    structured=True,
    usage_max_age=120,
    allow_unknown=False,
    min_window_left=DEFAULT_MIN_WINDOW_LEFT,
    resume_session=None,
):
    """Run `command` to completion, waiting out limits. Returns an :class:`Outcome`.

    With ``resume_session`` the first session continues that Claude session
    instead of running ``command``; ``command`` (which may then be None) is
    the fresh start used if the resume fails at once.
    """
    original_task = extract_task_from_command(command) if command else None

    # Inject the status-file instruction so Claude writes progress before the
    # session ends; that summary is what a compressed resume is seeded with.
    if original_task:
        command = inject_prompt(command, status_instruction())

    first_run = True
    paused = False  # the last session was stopped at a limit: go on with it
    interrupted = False  # the last session was interrupted from outside: go on with it
    interruptions = 0  # how many such sessions in a row
    resuming = bool(resume_session)  # the next session resumes resume_session
    retries = 0
    limit_waits = 0  # resets waited out that -w bounds: not --max-retries
    deferrals = 0
    session_id = resume_session
    cached_usage = None
    window_start_usage = None
    rate_limit_waited = 0.0  # time spent waiting out a rate-limited endpoint
    rate_limit_waits = 0
    outage_waited = 0.0  # time spent waiting for the agent's API to answer again
    outage_waits = 0

    while retries < max_retries:
        if _stop_requested():
            logger.info(f"Stopped before retry: {control.stop_reason()}")
            return _stopped_outcome()

        # --- the gate: may we start another session? ---
        allowed, reason, usage = weekly_gate(
            budget, cached_usage, usage_max_age, allow_unknown
        )
        if usage:
            cached_usage = usage
            window_start_usage = usage
            rate_limit_waited, rate_limit_waits = 0.0, 0
        if not allowed and usage is None:
            # A rate-limited endpoint is busy, and an unreachable one is a
            # passing network problem; neither is broken: wait and ask again.
            retry_after = rate_limited_retry_after()
            why = "is rate limited (HTTP 429)"
            if retry_after is None and usage_unreachable():
                retry_after = 0
                why = "could not be reached (network)"
            what = "Weekly usage"
            if retry_after is None and budget.stop_kind == "no_window_figure":
                retry_after = 0
                what = "5-hour usage"
                why = "gave no 5-hour figure"
            wait = (None if retry_after is None else
                    rate_limit_wait(rate_limit_waited, rate_limit_waits, retry_after))
            if wait is not None:
                rate_limit_waited += wait
                rate_limit_waits += 1
                if _wait("usage-endpoint", wait,
                         f"{what} could not be read: the usage endpoint {why}. "
                         f"Asking again in ~{wait / 60:.0f} minutes "
                         f"(wait {rate_limit_waits}, gives up after "
                         f"{RATE_LIMIT_PATIENCE / 60:.0f} minutes).") and _stop_requested():
                    logger.info(f"Stopped during wait: {control.stop_reason()}")
                    return _stopped_outcome()
                cached_usage = None
                continue
            if retry_after is not None:
                logger.warning(
                    f"The usage endpoint stayed unavailable for "
                    f"{RATE_LIMIT_PATIENCE / 60:.0f} minutes"
                )
        drop_wait = (budget.ledger.drop_wait() if budget.ledger and usage
                     and not allowed and budget.stop_kind in WEEK_KINDS else None)
        if drop_wait is not None:
            # The endpoint has just said much less than what refuses the start: a
            # reset before its time, or a wrong figure. Its next answer tells.
            wait_seconds = drop_wait + RESET_GRACE_SECONDS
            if _wait("usage-endpoint", wait_seconds,
                     f"Not starting another session yet: {reason}. But the usage "
                     f"endpoint now gives a much lower figure. Asking again in "
                     f"~{wait_seconds / 60:.0f} minutes to be sure.") and _stop_requested():
                logger.info(f"Stopped during wait: {control.stop_reason()}")
                return _stopped_outcome()
            cached_usage = None
            continue
        if not allowed and budget.stop_kind == "wait_reserve":
            # The part of the week kept for the user shrinks as time goes by.
            wait_seconds = budget.wait_seconds or FALLBACK_WAIT_SECONDS
            woke = _wait("reserve", wait_seconds,
                         f"Not starting another session yet: {reason}. Looking again "
                         f"at {fmt_epoch(time.time() + wait_seconds)}.",
                         sleep=lambda seconds: _window_limit_wait(budget, seconds))
            if woke == "stop" and _stop_requested():
                logger.info(f"Stopped during wait: {control.stop_reason()}")
                return _stopped_outcome()
            if woke == "reset":
                cached_usage = _known_usage(budget, usage_max_age)
            elif woke != "limits":  # a fresh reading; the limits do not change usage
                cached_usage = None
            continue
        if not allowed and budget.stop_kind == "wait_week":
            # --next-threshold: this week's share is spent, the next week's is
            # still to come. Wait for the weekly reset like for a 5-hour one.
            if _wait_for_week(budget, reason):
                return _stopped_outcome()
            cached_usage = None  # stale after the wait; force a fresh reading
            continue
        if not allowed:
            logger.warning(f"Not starting another session: {reason}")
            if budget.stop_kind == "run_budget":
                return Outcome.RUN_BUDGET
            if budget.stop_kind == "weekly_limit":
                return Outcome.WEEKLY_LIMIT
            if budget.stop_kind == "week_ended":
                return Outcome.WEEK_ENDED
            if budget.stop_kind == "task_budget":
                return Outcome.TASK_BUDGET
            if budget.stop_kind == "window_budget":
                return Outcome.WINDOW_BUDGET
            if usage is None:
                return Outcome.USAGE_UNKNOWN
            return Outcome.FAILED
        logger.info(f"Gate open: {reason}")
        if budget.clock_windows_spent():
            logger.warning(f"Window budget spent - {budget.max_windows} x 5 hours "
                           f"of session time used (this plan has no 5-hour window)")
            return Outcome.RUN_BUDGET

        # --- the 5-hour gate: is there a window to run in? ---
        ready, why, reset_at = window_ready(usage, min_window_left,
                                            budget.window_threshold,
                                            budget.window_margin)
        if not ready and not budget.window_limited and deferrals >= MAX_WINDOW_DEFERRALS:
            logger.warning(
                f"{why}, but {deferrals} wait(s) did not clear it - starting anyway"
            )
        elif not ready and _week_ends_before(budget, usage, reset_at):
            return Outcome.WEEK_ENDED
        elif not ready and _window_over(budget):
            return Outcome.RUN_BUDGET
        elif not ready:
            deferrals += 1
            if reset_at:
                wait_seconds = max(0.0, reset_at - time.time()) + RESET_GRACE_SECONDS
                until = (f"Waiting for it to reset at {fmt_epoch(reset_at)} "
                         f"(~{wait_seconds / 60:.1f} minutes) rather than spending a "
                         f"window on it.")
            else:
                wait_seconds = FALLBACK_WAIT_SECONDS
                until = (f"When it resets is not known; looking again in "
                         f"{wait_seconds / 60:.0f} minutes.")
            woke = _wait(
                "window-limit" if budget.window_limited else "5-hour", wait_seconds,
                f"{why}. {until}",
                sleep=lambda seconds: _window_limit_wait(budget, seconds))
            if woke == "stop" and _stop_requested():
                logger.info(f"Stopped during wait: {control.stop_reason()}")
                return _stopped_outcome()
            if woke == "limits":
                deferrals -= 1  # not waited out: does not count
            elif woke == "reset":
                deferrals -= 1
                cached_usage = _known_usage(budget, usage_max_age)
            else:
                cached_usage = None  # stale after the wait; force a fresh reading
            continue
        else:
            deferrals = 0

        if resuming:
            cmd = build_session_resume_command(resume_session, base_flags)
            logger.info(f"Continuing the given session {resume_session}")
            first_run = False
        elif interrupted:
            cmd = build_session_resume_command(session_id, base_flags,
                                               INTERRUPTED_PROMPT)
            logger.info(f"Going on with the interrupted session {session_id}")
        elif paused and session_id:
            cmd = build_session_resume_command(session_id, base_flags)
            logger.info(f"Going on with the same session {session_id}")
        elif first_run:
            cmd = agents.current().unattended(command)
            first_run = False
        else:
            cmd, strategy = build_resume_command(
                retries + limit_waits, compress_after, session_id, original_task,
                base_flags
            )
            logger.info(f"Resume {retries + limit_waits} using {strategy}")

        logger.info(f"Running: {' '.join(cmd)}")

        if _stop_requested():
            logger.info(f"Stopped before the session: {control.stop_reason()}")
            return _stopped_outcome()
        paused = interrupted = False
        events.emit("session")
        ledger = budget.ledger
        if ledger:
            ledger.session(True)
        budget.session_begins(usage)
        seconds = None
        try:
            session = run_session(cmd, structured=structured, ledger=ledger)
            seconds = session.duration
            budget.look_at_window(session.usage)
        finally:
            budget.session_ended(seconds)
            if ledger:
                ledger.session(False)
        if resuming:
            resuming = False
            if (not session.assistant_seen and not control.should_stop()
                    and classify(session) == "failed"):
                # Claude gave up before answering: most likely the session no
                # longer exists. Start the task afresh instead.
                session_id = None
                first_run = True
                events.emit("resume-failed", session=resume_session)
                if not command:
                    logger.error(f"Could not resume session {resume_session} "
                                 f"(exit code {session.returncode}), and there "
                                 f"is no task to start afresh with.")
                    return Outcome.FAILED
                logger.warning(f"Could not resume session {resume_session} "
                               f"(exit code {session.returncode}); starting the "
                               f"task afresh instead.")
                continue
        if session.session_id:
            session_id = session.session_id
        if session.usage:
            cached_usage = session.usage
            logger.info(f"[usage] {session.usage.describe()}")

        if control.should_stop() and control.stop_kind() != "interrupted" and _finished(
                session):
            control.clear_stop()  # it ended by itself just before the stop

        if control.should_stop() and control.stop_kind() in PAUSE_KINDS:
            # A ceiling, the weekly line or a stale figure: the gate waits as
            # long as it holds, and the same session goes on. It is no failed
            # attempt, so it does not count as a retry.
            at_limit = control.stop_kind() == "window_limit"
            control.clear_stop()
            if at_limit and _window_over(budget, at_limit=True):
                return Outcome.RUN_BUDGET
            paused = True
            interruptions = 0
            if session_id is None:
                first_run = True  # stopped before it began
            cached_usage = session.usage
            if ledger:
                cached_usage = _known_usage(budget, usage_max_age)
            continue

        if control.should_stop():
            logger.info(f"\nStopped by watchdog: {control.stop_reason()}")
            return _stopped_outcome()

        outcome = classify(session)

        if outcome == "interrupted":
            # Nobody asked nightshift to stop (checked above), so somebody else
            # stopped the agent: the task is not done.
            interruptions += 1
            label = agents.current().label
            if session_id and interruptions <= MAX_INTERRUPTIONS:
                interrupted = True
                logger.warning(f"The {label} session was interrupted from outside, not "
                               f"by nightshift. Continuing it "
                               f"({interruptions}/{MAX_INTERRUPTIONS}).")
                continue
            why = (f"{interruptions} times in a row" if session_id
                   else "before its id was known, so it cannot be continued")
            logger.error(f"The {label} session was interrupted from outside, not by "
                         f"nightshift, {why}. The task is not finished.")
            return Outcome.FAILED
        interruptions = 0

        if outcome == "success":
            logger.info("Task completed successfully.")
            return Outcome.COMPLETED

        weekly = _weekly_refusal(session) if outcome == "limit" else None
        if weekly == WHOLE_WEEK:
            reason = budget.week_refused(session.refused_resets)
            if budget.stop_kind == "wait_week":
                if _wait_for_week(budget, reason):
                    return _stopped_outcome()
                cached_usage = None
                limit_waits += 1
                continue
            logger.warning(f"Not starting another session: {reason}")
            return Outcome.WEEKLY_LIMIT
        if weekly:
            # Not a 5-hour limit: the window is not over, and waiting for its
            # reset would only end in the next refusal.
            _rest_for_model(budget, session)
            return Outcome.TASK_BUDGET

        if outcome == "limit":
            budget.note_window(window_start_usage, session.usage, session.duration)
            if _window_over(budget):
                return Outcome.RUN_BUDGET
            target = resolve_wait_target(session)
            # The stream's reading may lack the weekly reset time; the gate's has it.
            if (_week_ends_before(budget, session.usage, target)
                    or _week_ends_before(budget, window_start_usage, target)):
                return Outcome.WEEK_ENDED
            if target:
                wait_seconds = max(0, target - time.time()) + RESET_GRACE_SECONDS
                message = (f"5-hour limit reached. Resuming at {fmt_epoch(target)} "
                           f"(~{wait_seconds / 60:.1f} minutes).")
            else:
                wait_seconds = FALLBACK_WAIT_SECONDS
                message = ("Could not determine reset time. "
                           "Waiting 10 minutes as fallback.")

            if _wait("5-hour", wait_seconds, message):
                logger.info(f"Stopped during wait: {control.stop_reason()}")
                return _stopped_outcome()

            # Usage is stale after a multi-hour sleep; force a fresh check.
            cached_usage = None
            if budget.max_windows is None:
                retries += 1
            else:
                limit_waits += 1  # -w bounds these
            continue

        if outcome == "max_turns":
            logger.warning(
                f"Turn limit reached - resuming to continue "
                f"(attempt {retries + 1}/{max_retries})."
            )
            retries += 1
            continue

        if outcome == "transient":
            if session.answered:
                # It worked before it broke off: a new outage. --max-retries
                # bounds how often.
                outage_waited, outage_waits = 0.0, 0
                retries += 1
            left = OUTAGE_PATIENCE - outage_waited
            if left <= 0:
                logger.error(f"The errors went on for {OUTAGE_PATIENCE / 60:.0f} "
                             f"minutes of waiting (exit code {session.returncode}).")
                return Outcome.FAILED
            outage_waits += 1
            backoff = min(left, OUTAGE_MAX_STEP, OUTAGE_STEP * outage_waits)
            outage_waited += backoff
            logger.warning(
                f"Transient error (exit code {session.returncode}). "
                f"Retrying in {backoff:.0f}s (wait {outage_waits}, gives up after "
                f"{OUTAGE_PATIENCE / 60:.0f} minutes)..."
            )
            if control.interruptible_sleep(backoff):
                logger.info(f"Stopped during backoff: {control.stop_reason()}")
                return _stopped_outcome()
            paused = session_id is not None  # an outage is no reason to compress
            continue

        logger.error(f"Claude exited with code {session.returncode}.")
        return Outcome.FAILED

    logger.error("Max retries reached.")
    return Outcome.FAILED
