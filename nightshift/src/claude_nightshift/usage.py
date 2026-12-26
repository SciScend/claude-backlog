"""Reading rate-limit usage without spending tokens.

Two sources for Claude:

1. ``rate_limit_event`` messages in Claude's own ``stream-json`` output - free,
   already part of the session, and carrying both windows plus the exact reset
   time (see :mod:`claude_nightshift.session`). They come only while a session
   runs, and not at fixed times.
2. ``claude -p "/usage"`` - Claude Code asks for its usage itself, with its own
   login, which it also refreshes. The figures are not taken from the text that it
   prints: without a network that shows old ones and still reports success. They
   come from the entry that Claude Code saves in its state file
   (``cachedUsageUtilization`` in ``~/.claude.json``), which says when they were
   fetched. nightshift never reads or sends the login (:func:`fetch_usage_claude`).

For Codex (``--agent codex``) the only source is ``cclimits --codex --json``,
which asks the installed Codex itself (its read-only app-server) and falls
back to the ChatGPT usage endpoint (:func:`fetch_usage_codex`). When it cannot
get the usage, it gives the last figures it has and marks them
(``stale_fallback``); those are not a reading (:func:`_refuse_old_figures`).
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time

from claude_nightshift.control import interruptible_sleep
from claude_nightshift.logsetup import get_logger
from claude_nightshift.timeutil import fmt_epoch, parse_iso_epoch

__all__ = [
    "USAGE_COMMAND",
    "Usage",
    "cclimits_command",
    "fetch_usage",
    "fetch_usage_claude",
    "fetch_usage_codex",
    "parse_codex_json",
    "parse_saved_usage",
    "rate_limited_retry_after",
    "state_path",
    "usage_error",
    "usage_unreachable",
]

logger = get_logger(__name__)

# Makes Claude Code fetch its usage: no model call, so no tokens. Without the
# user's hooks, plugins and MCP servers, and without a saved session.
USAGE_COMMAND = [
    "claude", "-p", "/usage", "--output-format", "json",
    "--safe-mode", "--strict-mcp-config", "--no-session-persistence",
]
USAGE_TIMEOUT = 45

# Claude Code answers from its saved figures for about a minute before it fetches
# new ones (seen with 2.1.358). Older ones than this mean that it got no answer.
SAVED_MAX_AGE = 120
SAVED_REUSED_FOR = 65
# A fetch time this far ahead of the clock is the clock, not an old figure.
CLOCK_SLACK = 5

RATE_LIMITED_MARKERS = ("429", "Rate limit", "Too Many Requests")

# Set by fetch_usage when its last lookup failed on HTTP 429 (only cclimits says
# so): the seconds to wait, or 0 when that is not known. None after a lookup that
# succeeded or failed for another reason.
_rate_limited_retry_after = None

# Set by fetch_usage when its last lookup failed because there was no answer (no
# network, the service is down or busy): a passing problem, not a sign that the
# budget is spent.
_usage_unreachable = False

# Why the last lookup of fetch_usage failed, or None.
_usage_error = None


class _WindowOver(ConnectionError):
    """The saved figures are from before a reset; Claude Code fetches new ones in
    ``wait`` seconds."""

    def __init__(self, wait):
        super().__init__("Claude Code still gives the figures from before the reset")
        self.wait = wait


class Usage:
    """A snapshot of both rate-limit windows. Percentages are 0-100."""

    def __init__(
        self,
        weekly_pct=None,
        weekly_resets=None,
        five_hour_pct=None,
        five_hour_resets=None,
        status=None,
        source="unknown",
        observed_at=None,
    ):
        self.weekly_pct = weekly_pct
        self.weekly_resets = weekly_resets  # unix epoch seconds, or None
        self.five_hour_pct = five_hour_pct
        self.five_hour_resets = five_hour_resets  # unix epoch seconds, or None
        self.status = status  # allowed|allowed_warning|rejected
        self.source = source
        self.observed_at = observed_at if observed_at is not None else time.time()

    @property
    def age(self) -> float:
        return time.time() - self.observed_at

    def describe(self) -> str:
        parts = []
        if self.five_hour_pct is not None:
            parts.append(f"5h {self.five_hour_pct:.0f}%")
        if self.weekly_pct is not None:
            parts.append(f"7d {self.weekly_pct:.0f}%")
        if self.five_hour_resets:
            parts.append("5h resets " + fmt_epoch(self.five_hour_resets))
        prefix = ", ".join(parts)
        return f"{prefix} (via {self.source})" if prefix else f"no data (via {self.source})"

    def __repr__(self):  # pragma: no cover - debugging aid
        return f"<Usage {self.describe()}>"


def _as_float(value):
    """Coerce '15.0%', '15.0' or 15.0 to a float, or None."""
    if value is None:
        return None
    try:
        return float(str(value).strip().rstrip("%"))
    except (ValueError, TypeError):
        return None


def state_path() -> str:
    """The state file of Claude Code: in ``$CLAUDE_CONFIG_DIR`` when that is set,
    else ``~/.claude.json``."""
    return os.path.join(os.environ.get("CLAUDE_CONFIG_DIR") or os.path.expanduser("~"),
                        ".claude.json")


def parse_saved_usage(state, now=None):
    """The Usage in Claude Code's state (``cachedUsageUtilization``).

    Its format is not documented, so anything unexpected is a RuntimeError that
    says so, never a guess. Raises ConnectionError when the figures are old:
    Claude Code keeps the last ones when it gets no answer.
    """
    now = time.time() if now is None else now
    entry = state.get("cachedUsageUtilization") if isinstance(state, dict) else None
    if entry is None:
        raise RuntimeError("Claude Code saved no usage figures (is it up to date, and "
                           "logged in with a subscription?)")
    unknown = RuntimeError("Claude Code saves its usage in a format that this version "
                           "of nightshift does not know")
    fetched = _as_float(entry.get("fetchedAtMs")) if isinstance(entry, dict) else None
    windows = entry.get("utilization") if isinstance(entry, dict) else None
    if fetched is None or not isinstance(windows, dict):
        raise unknown
    fetched /= 1000
    if not -CLOCK_SLACK <= now - fetched <= SAVED_MAX_AGE:
        raise ConnectionError(f"Claude Code got no new usage figures; its last ones are "
                              f"from {fmt_epoch(fetched)}")

    def window(name):
        w = windows.get(name)
        if w is None:
            return None, None
        if not isinstance(w, dict):
            raise unknown
        # The plain figure is rounded up to a whole percent.
        pct = _as_float(w.get("utilization_precise"))
        if pct is None:
            pct = _as_float(w.get("utilization"))
        resets = parse_iso_epoch(w.get("resets_at"))
        if pct is None or not 0 <= pct < 1000 or (w.get("resets_at") and resets is None):
            raise unknown
        if resets is not None and fetched < resets <= now:
            raise _WindowOver(max(1.0, fetched + SAVED_REUSED_FOR - now))
        return pct, resets

    weekly_pct, weekly_resets = window("seven_day")
    five_pct, five_resets = window("five_hour")
    if weekly_pct is None and five_pct is None:
        raise unknown
    return Usage(
        weekly_pct=weekly_pct,
        weekly_resets=weekly_resets,
        five_hour_pct=five_pct,
        five_hour_resets=five_resets,
        source="claude /usage",
        observed_at=min(fetched, now),
    )


def fetch_usage_claude(timeout=USAGE_TIMEOUT):
    """Let Claude Code fetch its usage, and read what it saved. Returns a Usage;
    raises ConnectionError when there was no answer, RuntimeError with the reason
    for anything else.

    The exit code and the text of the command do not count: both look fine
    without a network. Only the time of the saved figures tells."""
    try:
        subprocess.run(USAGE_COMMAND, capture_output=True, text=True,
                       stdin=subprocess.DEVNULL, timeout=timeout,
                       cwd=os.path.expanduser("~"))
    except FileNotFoundError:
        raise RuntimeError("the claude command is not installed") from None
    except subprocess.TimeoutExpired:
        raise ConnectionError("Claude Code did not answer in time") from None
    try:
        with open(state_path(), encoding="utf-8") as f:
            state = json.load(f)
    except FileNotFoundError:
        state = {}
    except (OSError, ValueError) as e:
        raise RuntimeError(f"the state file of Claude Code cannot be read: {e}") from None
    return parse_saved_usage(state)


def cclimits_command():
    """How to invoke cclimits: the binary on PATH if installed, else via npx."""
    binary = shutil.which("cclimits")
    return [binary] if binary else ["npx", "cclimits"]


def _refuse_old_figures(entry) -> None:
    """Raise ConnectionError when cclimits could not get the usage and gives the
    last figures from its cache instead, with ``status: ok`` and
    ``stale_fallback``. How old they are is not known: every call of cclimits
    renews the time of its whole cache, so ``stale_age_seconds`` can say 14
    seconds for figures that are hours old."""
    if entry.get("stale_fallback"):
        raise ConnectionError("cclimits has only old figures")


def _raise_if_rate_limited(output: str) -> None:
    if any(marker in output for marker in RATE_LIMITED_MARKERS):
        raise RuntimeError("cclimits: usage API rate limited")


# A window of at most this many minutes is the short (5-hour) window; a
# longer one is the weekly window.
SHORT_WINDOW_MAX_MINUTES = 24 * 60


def parse_codex_json(output: str):
    """Parse ``cclimits --codex --json``. Returns Usage, or None when it has
    no weekly window. Raises RuntimeError when cclimits reports an error, and
    ConnectionError when it has only old figures.

    Windows are told apart by ``window_duration_minutes``, not by their slot:
    OpenAI does not keep the 5-hour window in the first slot, and some plans
    (free ones among them) have only one window, sometimes in either slot. A
    window without a duration counts by its slot (primary short, secondary
    weekly). A plan without a short window gives a Usage without one.
    """
    codex = (json.loads(output) or {}).get("codex") or {}
    _refuse_old_figures(codex)
    if codex.get("error") or codex.get("status") not in (None, "ok"):
        detail = codex.get("error") or codex.get("status")
        raise RuntimeError(f"cclimits: {detail}")

    short = weekly = None
    for slot in ("primary_window", "secondary_window"):
        window = codex.get(slot)
        if not isinstance(window, dict):
            continue
        minutes = _as_float(window.get("window_duration_minutes"))
        is_short = (minutes <= SHORT_WINDOW_MAX_MINUTES if minutes is not None
                    else slot == "primary_window")
        used = _as_float(window.get("used_percent"))
        if used is None:
            used = _as_float(window.get("used"))
        if used is None:
            continue
        reading = (used, parse_iso_epoch(window.get("resets_at")))
        if is_short and short is None:
            short = reading
        elif not is_short and weekly is None:
            weekly = reading
    if weekly is None:
        if short is None:
            return None
        weekly_pct = weekly_resets = None
    else:
        weekly_pct, weekly_resets = weekly
    status = "rejected" if codex.get("limit_reached") else "allowed"
    return Usage(
        weekly_pct=weekly_pct,
        weekly_resets=weekly_resets,
        five_hour_pct=short[0] if short else None,
        five_hour_resets=short[1] if short else None,
        status=status,
        source="cclimits/codex",
    )


def fetch_usage_codex(timeout=60):
    """Codex usage through cclimits. Returns Usage or None; raises
    RuntimeError with the reason when cclimits fails, ConnectionError when it
    could not get an answer.

    Without ``--cached``: a figure from the cache of cclimits can be hours old
    and looks new (:func:`_refuse_old_figures`). Parallel runs and the board
    share their readings in the ledger."""
    try:
        result = subprocess.run(
            [*cclimits_command(), "--codex", "--json"],
            capture_output=True, text=True, timeout=timeout,
        )
    except FileNotFoundError:
        raise RuntimeError("cclimits is not installed (npm install -g cclimits)") from None
    except subprocess.TimeoutExpired:
        raise ConnectionError("cclimits did not answer in time") from None
    _raise_if_rate_limited(result.stdout + result.stderr)
    try:
        return parse_codex_json(result.stdout)
    except ValueError:
        detail = (result.stderr or result.stdout).strip()[-200:]
        raise RuntimeError(f"cclimits gave no JSON: {detail}") from None


def _codex_usage():
    usage = fetch_usage_codex()
    if usage is None:
        raise RuntimeError("cclimits shows no Codex usage windows")
    # One with only a short window is still enough for the window gates; the
    # weekly gate needs a weekly figure.
    return usage


def fetch_usage(attempts=3):
    """Get a fresh usage snapshot of the current agent's pool: from Claude Code
    itself, for Codex from cclimits.
    Returns Usage, or None when it cannot be read; then :func:`usage_error`,
    :func:`usage_unreachable` and :func:`rate_limited_retry_after` say why.
    """
    global _rate_limited_retry_after, _usage_unreachable, _usage_error
    _rate_limited_retry_after = None
    _usage_unreachable = False
    _usage_error = None
    from claude_nightshift import agents

    codex = agents.current_name() == "codex"
    error = None
    for attempt in range(1, attempts + 1):
        wait = 5 * attempt
        try:
            return _codex_usage() if codex else fetch_usage_claude()
        except Exception as e:  # whatever it is, the usage is unknown
            error = e
            wait = getattr(e, "wait", wait)
        if attempt < attempts:
            logger.warning(f"[usage] lookup failed ({error}) - "
                           f"retry {attempt}/{attempts - 1}")
            if interruptible_sleep(wait):
                return None

    logger.warning(f"[usage] could not determine usage: {error}")
    _usage_error = str(error)
    _usage_unreachable = isinstance(error, ConnectionError)
    _rate_limited_retry_after = 0 if "rate limited" in _usage_error else None
    return None


def usage_error():
    """Why the last :func:`fetch_usage` failed, or None."""
    return _usage_error


def rate_limited_retry_after():
    """Did the last :func:`fetch_usage` fail because it was rate limited (HTTP
    429, for Codex)? Then the seconds to wait, or 0 when that is not known; None
    otherwise."""
    return _rate_limited_retry_after


def usage_unreachable() -> bool:
    """Did the last :func:`fetch_usage` fail because there was no answer (network
    down, a timeout, the service down or busy)?"""
    return _usage_unreachable
