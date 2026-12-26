"""Reading rate-limit usage without spending tokens.

Three sources, in priority order:

1. ``rate_limit_event`` messages in Claude's own ``stream-json`` output - free,
   already part of the session, and carrying both windows plus the exact reset
   time (see :mod:`claude_nightshift.session`).
2. ``https://api.anthropic.com/api/oauth/usage`` - one HTTPS request authorised
   with the OAuth token Claude Code maintains in ``~/.claude/.credentials.json``.
   This is the endpoint ``/usage`` itself uses. Only Claude Code refreshes
   that token, so after hours with no session running (a long wait for a
   reset) it has expired and the endpoint answers 401 or 429; a short
   ``claude -p`` call refreshes it (:func:`refresh_token`).
3. ``cclimits --claude --json`` - fallback, only if the two above fail. When it
   cannot get the usage either, it gives the last figures it has and marks them
   (``stale_fallback``); those are not a reading (:func:`_refuse_old_figures`).

For Codex (``--agent codex``) the only source is ``cclimits --codex --json``,
which asks the installed Codex itself (its read-only app-server) and falls
back to the ChatGPT usage endpoint (:func:`fetch_usage_codex`).
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
import urllib.error
import urllib.request

from claude_nightshift.control import interruptible_sleep
from claude_nightshift.logsetup import get_logger
from claude_nightshift.timeutil import fmt_epoch, parse_iso_epoch

__all__ = [
    "CREDENTIALS_PATH",
    "USAGE_ENDPOINT",
    "Usage",
    "cclimits_command",
    "fetch_usage",
    "fetch_usage_cclimits",
    "fetch_usage_codex",
    "fetch_usage_native",
    "parse_7day_usage",
    "parse_codex_json",
    "rate_limited_retry_after",
    "refresh_token",
    "token_expired",
    "usage_unreachable",
]

logger = get_logger(__name__)

CREDENTIALS_PATH = os.path.expanduser("~/.claude/.credentials.json")
USAGE_ENDPOINT = "https://api.anthropic.com/api/oauth/usage"

RATE_LIMITED_MARKERS = ("429", "Rate limit", "Too Many Requests")

# Set by fetch_usage when its last lookup failed on HTTP 429: the seconds the
# endpoint asked to wait (Retry-After), or 0 when it did not say. None after a
# lookup that succeeded or failed for another reason.
_rate_limited_retry_after = None

# Set by fetch_usage when its last lookup failed because the endpoint could not
# be reached (no DNS, no route, a timeout, HTTP 5xx): a passing network
# problem, not a sign that the budget is spent.
_usage_unreachable = False

# How long to back off from an endpoint that answers HTTP 429: it does so when
# asked more often than about every two minutes.
RATE_LIMITED_BACKOFF = 120

# A token older than this is refreshed before the endpoint is asked.
TOKEN_MARGIN_SECONDS = 120
# At most one refresh in this many seconds, so a refresh that does not help
# does not run a claude call on every lookup.
TOKEN_REFRESH_INTERVAL = 600
TOKEN_REFRESH_TIMEOUT = 120
# How long to look whether there is a network before that call.
PROBE_TIMEOUT = 5
# The cheapest call that makes Claude Code refresh its token: no tools, no
# MCP servers, no saved session, the smallest model.
TOKEN_REFRESH_COMMAND = [
    "claude", "-p", "Reply with the single word OK.",
    "--model", "haiku", "--tools", "", "--strict-mcp-config",
    "--no-session-persistence", "--disable-slash-commands",
]
_last_refresh_at = 0.0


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


def _read_oauth_token() -> str:
    """Read the OAuth access token Claude Code keeps refreshed on disk."""
    with open(CREDENTIALS_PATH) as f:
        return json.load(f)["claudeAiOauth"]["accessToken"]


def token_expires_at():
    """When the access token on disk expires (epoch seconds), or None when
    that cannot be read."""
    try:
        with open(CREDENTIALS_PATH) as f:
            value = json.load(f)["claudeAiOauth"]["expiresAt"]
        return float(value) / 1000
    except (OSError, ValueError, KeyError, TypeError):
        return None


def token_expired(margin=TOKEN_MARGIN_SECONDS) -> bool:
    """Has the access token expired (or will it within ``margin`` seconds)?
    False when that cannot be told."""
    expires = token_expires_at()
    return expires is not None and expires - margin <= time.time()


def _endpoint_reachable() -> bool:
    """Does the host of the usage endpoint answer at all? Any HTTP status will
    do; no token is sent."""
    try:
        with urllib.request.urlopen(USAGE_ENDPOINT, timeout=PROBE_TIMEOUT):
            return True
    except urllib.error.HTTPError as e:
        e.close()
        return True
    except OSError:  # URLError and timeouts too
        return False


def refresh_token(force=False) -> bool:
    """Let Claude Code refresh the access token with one tiny ``claude -p``
    call (a few tokens of the smallest model). nightshift never writes the
    credentials itself: the refresh token rotates, and only Claude Code keeps
    it right. At most once per ``TOKEN_REFRESH_INTERVAL`` unless ``force``.
    Without a network there is no call: claude would try for minutes, and the
    call would count as the one of the interval.
    True when the token on disk is new afterwards."""
    global _last_refresh_at
    if not force and 0 <= time.time() - _last_refresh_at < TOKEN_REFRESH_INTERVAL:
        return False
    if not _endpoint_reachable():
        return False
    _last_refresh_at = time.time()
    before = token_expires_at()
    logger.info("[usage] the access token expired; refreshing it with a short "
                "claude call")
    try:
        subprocess.run(TOKEN_REFRESH_COMMAND, capture_output=True, text=True,
                       stdin=subprocess.DEVNULL, timeout=TOKEN_REFRESH_TIMEOUT,
                       cwd=os.path.expanduser("~"))
    except (OSError, subprocess.TimeoutExpired) as exc:
        logger.warning(f"[usage] could not refresh the access token: {exc}")
        return False
    after = token_expires_at()
    refreshed = after is not None and after != before and not token_expired()
    if refreshed:
        logger.info(f"[usage] access token refreshed, valid until {fmt_epoch(after)}")
    else:
        logger.warning("[usage] the access token is still expired after the "
                       "claude call")
    return refreshed


def fetch_usage_native(timeout=15):
    """Query the same endpoint ``/usage`` and cclimits use. Returns Usage or None.

    The endpoint reports ``utilization`` as a percentage (0-100).
    """
    token = _read_oauth_token()
    req = urllib.request.Request(
        USAGE_ENDPOINT,
        headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.load(resp)

    def window(name):
        w = (data or {}).get(name) or {}
        return _as_float(w.get("utilization")), parse_iso_epoch(w.get("resets_at"))

    weekly_pct, weekly_resets = window("seven_day")
    five_pct, five_resets = window("five_hour")

    if weekly_pct is None and five_pct is None:
        return None

    return Usage(
        weekly_pct=weekly_pct,
        weekly_resets=weekly_resets,
        five_hour_pct=five_pct,
        five_hour_resets=five_resets,
        source="oauth/usage",
    )


def parse_7day_usage(cclimits_output: str):
    """Extract the 7-day Used percentage from human-readable cclimits output.

    Looks for the block::

        7-Day Window:
          Used:      41.0%

    Returns float or None.
    """
    match = re.search(
        r"7-Day Window.*?Used:\s+([\d.]+)%",
        cclimits_output,
        re.DOTALL | re.IGNORECASE,
    )
    return _as_float(match.group(1)) if match else None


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


def _parse_cclimits_json(output: str):
    """Parse ``cclimits --claude --json``. Returns Usage or None."""
    claude = (json.loads(output) or {}).get("claude") or {}
    _refuse_old_figures(claude)
    if claude.get("status") not in (None, "ok"):
        raise RuntimeError(f"cclimits status: {claude.get('status')}")

    def window(name):
        w = claude.get(name) or {}
        return _as_float(w.get("used")), parse_iso_epoch(w.get("resets_at"))

    weekly_pct, weekly_resets = window("seven_day")
    five_pct, five_resets = window("five_hour")

    if weekly_pct is None and five_pct is None:
        return None

    return Usage(
        weekly_pct=weekly_pct,
        weekly_resets=weekly_resets,
        five_hour_pct=five_pct,
        five_hour_resets=five_resets,
        source="cclimits",
    )


def _raise_if_rate_limited(output: str) -> None:
    if any(marker in output for marker in RATE_LIMITED_MARKERS):
        raise RuntimeError("cclimits: usage API rate limited")


def fetch_usage_cclimits(timeout=60):
    """Fallback: shell out to cclimits.

    Prefers ``--json``, which carries reset times for both windows; falls back to
    scraping the human-readable output for a cclimits too old to support it.
    Returns Usage or None.
    """
    base = cclimits_command()

    result = subprocess.run(
        [*base, "--claude", "--json"], capture_output=True, text=True, timeout=timeout
    )
    _raise_if_rate_limited(result.stdout + result.stderr)

    try:
        usage = _parse_cclimits_json(result.stdout)
        if usage:
            return usage
    except ValueError:
        pass  # not JSON - old cclimits, fall through to text scraping

    result = subprocess.run(
        [*base, "--claude"], capture_output=True, text=True, timeout=timeout
    )
    output = result.stdout + result.stderr
    _raise_if_rate_limited(output)

    weekly = parse_7day_usage(output)
    if weekly is None:
        return None
    return Usage(weekly_pct=weekly, source="cclimits")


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


def _fetch_codex(attempts):
    global _rate_limited_retry_after, _usage_unreachable
    last_error = None
    for attempt in range(1, attempts + 1):
        rate_limited = unreachable = False
        try:
            usage = fetch_usage_codex()
            if usage is not None and usage.weekly_pct is not None:
                return usage
            if usage is not None:
                # Only a short window: still enough for the window gates, but
                # the weekly gate needs a weekly figure.
                last_error = "cclimits shows no weekly Codex window"
                return usage
            last_error = "cclimits shows no Codex usage windows"
        except ConnectionError as e:
            last_error = str(e)
            unreachable = True
        except (RuntimeError, OSError) as e:
            last_error = str(e)
            rate_limited = "rate limited" in last_error
        if attempt < attempts:
            logger.warning(f"[usage] Codex lookup failed ({last_error}) - "
                           f"retry {attempt}/{attempts - 1}")
            if interruptible_sleep(5 * attempt):
                return None
    logger.warning(f"[usage] could not determine Codex usage: {last_error}")
    _rate_limited_retry_after = 0 if rate_limited else None
    _usage_unreachable = unreachable
    return None


def fetch_usage(attempts=3):
    """Get a fresh usage snapshot of the current agent's pool.

    Claude: the native endpoint, then cclimits. Codex: cclimits.
    Returns Usage, or None if every source failed.
    """
    global _rate_limited_retry_after, _usage_unreachable
    _rate_limited_retry_after = None
    _usage_unreachable = False
    from claude_nightshift import agents

    if agents.current_name() == "codex":
        return _fetch_codex(attempts)
    last_error = None
    retry_after = None
    unreachable = False
    for attempt in range(1, attempts + 1):
        retry_after = None
        unreachable = False
        if token_expired():
            # An expired token gets 401 or 429, never a reading.
            refresh_token()
        try:
            usage = fetch_usage_native()
            if usage:
                return usage
        except FileNotFoundError:
            last_error = f"no credentials at {CREDENTIALS_PATH}"
        except urllib.error.HTTPError as e:
            last_error = f"usage endpoint HTTP {e.code}"
            if e.code == 401 and refresh_token():
                continue
            if e.code == 429:
                retry_after = _retry_after_seconds(e.headers)
                if attempt < attempts:
                    logger.warning(f"[usage] endpoint rate limited - backing off "
                                   f"{RATE_LIMITED_BACKOFF}s")
                    if interruptible_sleep(RATE_LIMITED_BACKOFF):
                        return None
                continue
            unreachable = e.code >= 500
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            last_error = f"usage endpoint error: {e}"
            unreachable = True
        except Exception as e:  # any failure falls through to cclimits
            last_error = f"usage endpoint error: {e}"

        try:
            usage = fetch_usage_cclimits()
            if usage:
                return usage
        except Exception as e:  # report and retry
            unreachable = unreachable or isinstance(e, ConnectionError)
            detail = f"cclimits error: {e}"
            last_error = f"{last_error}; {detail}" if last_error else detail

        if attempt < attempts:
            logger.warning(
                f"[usage] lookup failed ({last_error}) - retry {attempt}/{attempts - 1}"
            )
            if interruptible_sleep(5 * attempt):
                return None

    logger.warning(f"[usage] could not determine usage: {last_error}")
    _rate_limited_retry_after = retry_after
    _usage_unreachable = unreachable
    return None


def rate_limited_retry_after():
    """Did the last :func:`fetch_usage` fail because the endpoint rate limited
    it (HTTP 429)? Then the seconds it asked to wait (``Retry-After``), or 0
    when it did not say; None otherwise."""
    return _rate_limited_retry_after


def usage_unreachable() -> bool:
    """Did the last :func:`fetch_usage` fail because the usage endpoint could
    not be reached (network down, DNS, timeout, HTTP 5xx)?"""
    return _usage_unreachable


def _retry_after_seconds(headers) -> float:
    """``Retry-After`` in seconds: a number of seconds or an HTTP date. 0 when
    missing or unreadable."""
    value = (headers or {}).get("Retry-After")
    if not value:
        return 0.0
    try:
        return max(0.0, float(value))
    except ValueError:
        pass
    try:
        from email.utils import parsedate_to_datetime

        return max(0.0, parsedate_to_datetime(value).timestamp() - time.time())
    except (TypeError, ValueError):
        return 0.0
