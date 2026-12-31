"""Running one `claude` invocation and deciding what its outcome means."""

from __future__ import annotations

import codecs
import contextlib
import io
import json
import os
import re
import selectors
import signal
import subprocess
import sys
import tempfile
import time
import uuid

from claude_nightshift import activity, agents, guard
from claude_nightshift.control import set_current_process, terminate_process
from claude_nightshift.limits import looks_like_limit
from claude_nightshift.logsetup import get_logger, log_output
from claude_nightshift.timeutil import parse_iso_epoch
from claude_nightshift.usage import Usage

__all__ = [
    "SessionResult",
    "classify",
    "codex_event",
    "is_limit_message",
    "record_session_id",
    "refused_limit",
    "run_session",
    "set_session_file",
    "usage_from_rate_limit_event",
]

logger = get_logger(__name__)

TRANSIENT_PATTERNS = (
    "authentication_error",
    "token has expired",
    "econnrefused",
    "network error",
    "502 bad gateway",
    "503 service",
    "socket hang up",
)

# Errors of a Codex session that are worth a retry.
CODEX_TRANSIENT = ("stream disconnected", "connection reset", "timed out",
                   "error sending request", "500 internal server error")

# How a `claude` process ends that somebody else stopped with SIGINT or
# SIGTERM: killed by the signal, or its own exit code for it.
INTERRUPTED_CODES = (-signal.SIGINT, -signal.SIGTERM,
                     128 + signal.SIGINT, 128 + signal.SIGTERM)

# Claude Code's message for an error of the API that is no fault of the request
# (500, 529 "overloaded"), when its result has no status of its own.
_API_DOWN_RE = re.compile(r"\s*API Error: 5\d\d\b", re.IGNORECASE)

# How long the output is still read once the agent has ended. Something it
# started can hold the output open for ever.
LAST_OUTPUT_SECONDS = 3

_MAX_TURNS_RE = re.compile(r"reached max turns", re.IGNORECASE)

# Where the id of the current Claude session is written (--session-file), or None.
_session_file = None


def set_session_file(path=None):
    """Write each captured session id to ``path`` (``None``: write nowhere)."""
    global _session_file
    _session_file = path or None


def record_session_id(session_id):
    """Write ``session_id`` to the session file, if there is one.

    Just the id on one line, so a caller can read the last session of a run
    after it ended and continue it with ``--resume-session``.
    """
    if not _session_file or not session_id:
        return
    try:
        with open(_session_file, "w", encoding="utf-8") as f:
            f.write(session_id + "\n")
    except OSError as exc:
        logger.warning(f"Could not write the session id to {_session_file}: {exc}")


class SessionResult:
    """What happened during one `claude` invocation."""

    def __init__(self):
        self.returncode = None
        self.session_id = None
        self.result = None  # the final stream-json result object, if any
        self.usage = None  # Usage built from the last rate_limit_event
        self.output_text = ""
        self.text_limit_seen = False
        # Set for good once the stream reports a usage limit (a rejected
        # rate_limit_event, or Claude Code's own limit message). A session can
        # end with a "success" result after that, e.g. when background agents
        # report back, so the last result alone does not tell.
        self.limit_seen = False
        # Which limit refused the session last, as the stream names it
        # (``five_hour``, ``seven_day``, ``seven_day_opus`` ...), and when it
        # resets (epoch seconds); None when it did not say.
        self.refused_type = None
        self.refused_resets = None
        self.duration = 0.0  # wall-clock seconds the claude process ran
        # Did Claude answer at all? A resume that fails at start-up does not.
        self.assistant_seen = False
        # Did the model itself answer? Claude Code's own message about an error
        # is an answer for assistant_seen, but not here.
        self.answered = False
        # Codex: a turn that completed, and the message of the last
        # turn.failed or error event.
        self.turn_completed = False
        self.error_message = None
        self.open_items = set()  # the ids of its actions that have not ended


def _render_stream_event(event):
    """Turn one stream-json event into a human-readable line, or None to skip."""
    etype = event.get("type")

    if etype == "assistant":
        out = []
        for block in event.get("message", {}).get("content", []) or []:
            btype = block.get("type")
            if btype == "text":
                text = (block.get("text") or "").strip()
                if text:
                    out.append(text)
            elif btype == "tool_use":
                name = block.get("name", "tool")
                args = block.get("input", {}) or {}
                detail = (
                    args.get("command")
                    or args.get("file_path")
                    or args.get("pattern")
                    or args.get("path")
                    or ""
                )
                detail = str(detail).replace("\n", " ")
                if len(detail) > 100:
                    detail = detail[:97] + "..."
                out.append(f"* {name}({detail})")
        return "\n".join(out) if out else None

    if etype == "result":
        subtype = event.get("subtype")
        turns = event.get("num_turns")
        secs = (event.get("duration_ms") or 0) / 1000.0
        return f"- session ended: {subtype} ({turns} turns, {secs:.0f}s)"

    return None


def _reset_epoch(value):
    """Normalise a stream reset marker to unix epoch seconds.

    The stream has used both a raw epoch number and an ISO-8601 string for
    ``resetsAt`` across Claude Code versions; accept either.
    """
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return float(value)
    except (TypeError, ValueError):
        return parse_iso_epoch(value)


def usage_from_rate_limit_event(event):
    """Build a :class:`Usage` from a stream ``rate_limit_event``.

    Note the scale difference: ``unifiedWindows`` utilization is a FRACTION
    (0-1), whereas the figures that Claude Code saves are a PERCENTAGE (0-100).
    """
    info = event.get("rate_limit_info") or {}
    windows = info.get("unifiedWindows") or {}

    def window(name):
        w = windows.get(name) or {}
        util = w.get("utilization")
        pct = float(util) * 100.0 if util is not None else None
        return pct, _reset_epoch(w.get("resetsAt"))

    weekly_pct, weekly_resets = window("seven_day")
    five_pct, five_resets = window("five_hour")

    if five_resets is None and info.get("rateLimitType") == "five_hour":
        five_resets = _reset_epoch(info.get("resetsAt"))

    if weekly_pct is None and five_pct is None:
        return None

    return Usage(
        weekly_pct=weekly_pct,
        weekly_resets=weekly_resets,
        five_hour_pct=five_pct,
        five_hour_resets=five_resets,
        status=info.get("status"),
        source="stream",
    )


def refused_limit(event):
    """The limit that a rejected ``rate_limit_event`` names, and when it
    resets: ``(type, epoch seconds)``, each None when it does not say."""
    info = event.get("rate_limit_info") or {}
    kind = info.get("rateLimitType")
    if not isinstance(kind, str):
        kind = None
    window = (info.get("unifiedWindows") or {}).get(kind) or {}
    return kind, _reset_epoch(info.get("resetsAt")) or _reset_epoch(window.get("resetsAt"))


def is_limit_message(event) -> bool:
    """Is this assistant event Claude Code's own usage-limit notice?

    Claude Code reports a usage limit as a synthetic assistant message
    ("You've hit your 5-hour limit ..."), not as a non-JSON line. Only
    synthetic or error messages are checked, so Claude's own text that
    merely talks about limits does not count.
    """
    message = event.get("message") or {}
    if event.get("error") == "rate_limit":
        return True
    if message.get("model") != "<synthetic>" and not event.get("error"):
        return False
    for block in message.get("content") or []:
        if block.get("type") == "text" and looks_like_limit(block.get("text") or ""):
            return True
    return False


def _codex_limit(message) -> bool:
    low = (message or "").lower()
    return looks_like_limit(low) or "usage_limit" in low or "usage limit" in low


def _codex_item_line(item):
    """A human-readable line for a finished Codex item, or None."""
    itype = item.get("type")
    if itype == "agent_message":
        return (item.get("text") or "").strip() or None
    if itype == "command_execution":
        command = str(item.get("command") or "").replace("\n", " ")
        if len(command) > 100:
            command = command[:97] + "..."
        return f"\u23fa Bash({command})"
    if itype == "file_change":
        paths = ", ".join(str(c.get("path")) for c in item.get("changes") or [])
        return f"\u23fa Edit({paths})" if paths else None
    if itype == "mcp_tool_call":
        return f"\u23fa {item.get('server', 'mcp')}.{item.get('tool', 'tool')}()"
    if itype == "web_search":
        return f"\u23fa WebSearch({item.get('query', '')})"
    if itype == "error":
        return f"error: {item.get('message', '')}"
    return None


def codex_event(event, session, ledger=None):
    """Take one ``codex exec --json`` event into ``session``. Returns the
    line to show for it, or None."""
    etype = event.get("type") or ""
    if etype == "thread.started":
        thread_id = event.get("thread_id")
        if thread_id:
            if thread_id != session.session_id:
                record_session_id(thread_id)
            session.session_id = thread_id
        return None
    if etype.startswith("item."):
        session.assistant_seen = True
        if (event.get("item") or {}).get("type") != "error":
            session.answered = True
        activity.codex_activity(event, session.open_items)
        if etype == "item.completed":
            return _codex_item_line(event.get("item") or {})
        return None
    if etype == "turn.completed":
        session.assistant_seen = session.answered = True
        session.turn_completed = True
        usage = event.get("usage") or {}
        if ledger and usage:
            def tokens(key):
                try:
                    return float(usage.get(key) or 0)
                except (TypeError, ValueError):
                    return 0.0
            cached = tokens("cached_input_tokens")
            session.codex_turns = getattr(session, "codex_turns", 0) + 1
            ledger.message({
                "id": f"turn-{session.codex_turns}",
                "model": "codex",
                "usage": {
                    "input_tokens": max(0.0, tokens("input_tokens") - cached),
                    "cache_read_input_tokens": cached,
                    "output_tokens": tokens("output_tokens")
                    + tokens("reasoning_output_tokens"),
                },
            })
        return "\u2014 turn completed"
    if etype in ("turn.failed", "error"):
        error = event.get("error") if etype == "turn.failed" else event
        message = str((error or {}).get("message") or "")
        session.error_message = message
        if _codex_limit(message):
            session.limit_seen = True
        return f"\u2014 {etype}: {message}" if message else f"\u2014 {etype}"
    return None


def _parse_event(line):
    """The JSON object on ``line``, or None.

    JSON can hold half of a surrogate pair (an emoji that was cut in two), which
    no file, pipe or other program takes: a question mark replaces it.
    """
    try:
        event = json.loads(line)
        if "\\ud" in line.lower():
            whole = json.dumps(event, ensure_ascii=False).encode("utf-8", "replace")
            event = json.loads(whole)
    except ValueError:
        return None
    return event


@contextlib.contextmanager
def _input(prompt):
    """The agent's standard input: a file with ``prompt``, or nothing. A file,
    not a pipe, so an agent that does not read it holds nothing up."""
    if prompt is None:
        yield subprocess.DEVNULL
        return
    with tempfile.TemporaryFile() as f:
        # An argument can have bytes that are not UTF-8; they go on as they came.
        f.write(prompt.encode("utf-8", "surrogateescape"))
        f.seek(0)
        yield f


def _start_guard():
    """The process that ends the agent when nightshift is gone, or None."""
    try:
        return subprocess.Popen(
            [sys.executable, "-I", guard.__file__], stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            start_new_session=True)  # what ends nightshift's group spares it
    except OSError as exc:
        logger.warning(f"Nothing will end the agent if nightshift is killed: {exc}")
        return None


def _watch_agent(watcher, proc) -> None:
    if watcher is None:
        return
    try:
        watcher.stdin.write(f"{proc.pid} {proc.mark}\n".encode())
        watcher.stdin.flush()
    except OSError as exc:
        logger.warning(f"Nothing will end the agent if nightshift is killed: {exc}")


def _end_guard(watcher) -> None:
    if watcher:
        watcher.kill()  # first: the end of its input would set it to work
        watcher.wait()
        with contextlib.suppress(OSError):
            watcher.stdin.close()


def run_session(cmd, structured=True, ledger=None) -> SessionResult:
    """Launch one claude process, stream its output, and collect what we need.

    With a ``ledger``, the tokens of the session are counted towards this run.
    The process and all that it started have ended when this returns, and also
    when it raises.
    """
    session = SessionResult()
    started_at = time.time()
    collected = []
    proc = None
    mark = uuid.uuid4().hex
    marks = ":".join(filter(None, [os.environ.get(guard.MARK_ENV), mark]))
    cmd, prompt = agents.current().on_stdin(cmd)
    watcher = _start_guard()
    try:
        with _input(prompt) as stdin:
            proc = subprocess.Popen(
                cmd,
                stdin=stdin,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                env=dict(os.environ, **{guard.MARK_ENV: marks}),
                start_new_session=True,  # own process group, so we can kill children
            )
        proc.mark = mark
        _watch_agent(watcher, proc)
        set_current_process(proc)
        _read_output(proc, session, collected, structured, ledger)
        proc.wait()
    except OSError as e:
        if proc is not None:
            raise
        logger.error(f"Could not start process: {e}")
        session.returncode = 127
        return session
    finally:
        if proc is not None:
            # The agent itself still runs only when something went wrong.
            terminate_process(proc)
            proc.stdout.close()
            set_current_process(None)
        _end_guard(watcher)

    session.returncode = proc.returncode
    session.output_text = "".join(collected)
    session.duration = time.time() - started_at
    return session


def _lines(proc):
    """The lines the agent prints, as they land: until its output ends, or
    ``LAST_OUTPUT_SECONDS`` after the agent itself has ended."""
    # What a command prints can be in any encoding.
    decoder = io.IncrementalNewlineDecoder(
        codecs.getincrementaldecoder("utf-8")("replace"), translate=True)
    begun = []  # the parts of a line that has not ended yet
    last_look = None
    with selectors.DefaultSelector() as selector:
        selector.register(proc.stdout, selectors.EVENT_READ)
        while last_look is None or time.monotonic() < last_look:
            ready = selector.select(0.2)
            if last_look is None and proc.poll() is not None:
                last_look = time.monotonic() + LAST_OUTPUT_SECONDS
            if not ready:
                continue
            data = os.read(proc.stdout.fileno(), 65536)
            if not data:
                break
            *whole, rest = decoder.decode(data).split("\n")
            for line in whole:
                yield "".join(begun) + line + "\n"
                begun = []
            begun.append(rest)
    rest = "".join(begun) + decoder.decode(b"", final=True)
    if rest:
        yield rest


def _read_output(proc, session, collected, structured, ledger) -> None:
    """Take in what the agent prints, line by line, until its output ends."""
    for line in _lines(proc):
        collected.append(line)

        event = None
        if structured:
            stripped = line.strip()
            if stripped.startswith("{"):
                event = _parse_event(stripped)

        if event is None:
            # Non-JSON line (or raw text mode): pass through untouched.
            print(line, end="", flush=True)
            log_output(line)
            if looks_like_limit(line):
                session.text_limit_seen = True
            continue

        if agents.current_name() == "codex":
            rendered = codex_event(event, session, ledger)
            if rendered:
                print(rendered + "\n", end="", flush=True)
                log_output(rendered + "\n")
            continue

        etype = event.get("type")
        if event.get("session_id"):
            if event["session_id"] != session.session_id:
                record_session_id(event["session_id"])
            session.session_id = event["session_id"]

        if etype == "rate_limit_event":
            if (event.get("rate_limit_info") or {}).get("status") == "rejected":
                session.limit_seen = True
                session.refused_type, session.refused_resets = refused_limit(event)
            usage = usage_from_rate_limit_event(event)
            if usage:
                session.usage = usage
                if ledger:
                    ledger.observe(usage)
            continue

        if etype == "system" and event.get("subtype") == "init" and ledger:
            ledger.set_model(event.get("model"))
            ledger.begin(event.get("session_id"))

        if etype == "result":
            session.result = event
            if ledger:
                ledger.result(event)

        if etype == "assistant":
            session.assistant_seen = True
            message = event.get("message") or {}
            if message.get("model") != "<synthetic>" and not event.get("error"):
                session.answered = True
            if is_limit_message(event):
                session.limit_seen = True
            if ledger:
                ledger.message(message)

        activity.claude_activity(event)
        rendered = _render_stream_event(event)
        if rendered:
            out = rendered + "\n"
            print(out, end="", flush=True)
            log_output(out)


def _api_down(result) -> bool:
    """Did the session end with an error of the API itself (HTTP 5xx)?"""
    status = result.get("api_error_status")
    if isinstance(status, int):
        return status >= 500
    return bool(result.get("is_error")
                and _API_DOWN_RE.match(str(result.get("result") or "")))


def classify(session: SessionResult) -> str:
    """Decide what a finished session means.

    Returns one of ``success``, ``limit``, ``max_turns``, ``interrupted``,
    ``transient``, ``failed``. ``interrupted`` does not tell who did it: the
    caller knows whether nightshift itself stopped the session.
    """
    result = session.result

    if agents.current_name() == "codex":
        return _classify_codex(session)

    if session.limit_seen:
        # Before the result: a limit hit mid-session can still be followed by
        # a "success" result, and that is not a finished task.
        return "limit"

    if result is not None:
        # Structured result available - trust it over any text matching.
        if result.get("subtype") == "success" and not result.get("is_error"):
            return "success"
        if result.get("subtype") == "error_max_turns":
            return "max_turns"
        if result.get("api_error_status") == 429:
            # Transient 429s unrelated to your plan limit are already retried
            # internally for subscribers, so a 429 surfacing here is the real one.
            return "limit"
        if _api_down(result):
            return "transient"
        errors = " ".join(str(e) for e in (result.get("errors") or []))
        if errors and looks_like_limit(errors):
            return "limit"

    if session.usage and session.usage.status == "rejected":
        return "limit"

    if session.text_limit_seen:
        return "limit"

    if session.returncode in INTERRUPTED_CODES or (
            session.returncode == 0 and result is not None
            and result.get("subtype") == "error_during_execution"):
        # An interrupted claude ends its stream with this result and exits 0.
        return "interrupted"

    if session.returncode == 0 and result is None:
        return "success"

    # "Error: Reached max turns (N)" in raw text mode
    if _MAX_TURNS_RE.search(session.output_text):
        return "max_turns"

    lowered = session.output_text.lower()
    if (result is None and _API_DOWN_RE.match(session.output_text)) or any(
            pattern in lowered for pattern in TRANSIENT_PATTERNS):
        return "transient"

    return "failed"


def _classify_codex(session: SessionResult) -> str:
    """:func:`classify` for a ``codex exec --json`` session."""
    if session.limit_seen or session.text_limit_seen:
        return "limit"
    if session.returncode == 0 and session.error_message is None:
        return "success"
    if session.returncode == 0 and session.turn_completed:
        return "success"
    lowered = ((session.error_message or "") + " " + session.output_text).lower()
    if any(pattern in lowered for pattern in TRANSIENT_PATTERNS + CODEX_TRANSIENT):
        return "transient"
    return "failed"
