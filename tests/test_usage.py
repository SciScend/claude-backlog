import json
import subprocess
import sys
import time

import pytest

from claude_backlog import usage
from claude_backlog.usage import (
    PROTOCOL,
    RunsCache,
    UsageCache,
    events_path,
    protocol_problem,
    read_events,
    read_wait,
    resume_failed,
)


def events(tmp_path, *items, raw=""):
    """Write an attempt's events file; returns the attempt's log path."""
    log = tmp_path / "1.log"
    lines = [json.dumps({"time": 1, **item}) for item in items]
    events_path(log).write_text("\n".join(lines) + "\n" + raw, encoding="utf-8")
    return log


def test_the_events_file_sits_next_to_the_log(tmp_path):
    logs = tmp_path / "logs"
    assert events_path(logs / "12.log") == logs / "12.events.jsonl"


def test_waiting(tmp_path):
    until = time.time() + 3600
    log = events(tmp_path, {"event": "session"},
                 {"event": "wait", "reason": "weekly", "until": until,
                  "message": "waiting for the weekly reset"})
    assert read_wait(log) == {"until": until, "reason": "weekly",
                              "line": "waiting for the weekly reset"}


@pytest.mark.parametrize("reason", ["5-hour", "window-limit", "weekly", "reserve",
                                    "usage-endpoint"])
def test_every_reason(tmp_path, reason):
    log = events(tmp_path, {"event": "wait", "reason": reason, "until": 5})
    assert read_wait(log)["reason"] == reason


def test_an_unknown_reason_reads_as_a_5_hour_wait(tmp_path):
    log = events(tmp_path, {"event": "wait", "reason": "lunch", "until": 5})
    assert read_wait(log)["reason"] == "5-hour"


def test_not_waiting(tmp_path):
    log = events(tmp_path, {"event": "wait", "reason": "5-hour", "until": 5},
                 {"event": "wait-end"})
    assert read_wait(log) is None
    log = events(tmp_path, {"event": "wait", "reason": "5-hour", "until": 5},
                 {"event": "session"})
    assert read_wait(log) is None
    assert read_wait(events(tmp_path)) is None
    assert read_wait(events(tmp_path, {"event": "wait", "reason": "weekly"})) is None
    assert read_wait(tmp_path / "missing.log") is None
    assert read_wait(None) is None


def test_a_line_being_written_is_skipped(tmp_path):
    log = events(tmp_path, {"event": "wait", "reason": "reserve", "until": 5},
                 raw='{"time": 2, "event": "wai')
    assert read_wait(log)["reason"] == "reserve"
    assert [e["event"] for e in read_events(log)] == ["wait"]


def test_resume_failed(tmp_path):
    assert resume_failed(events(tmp_path, {"event": "session"},
                                {"event": "resume-failed", "session": "s"},
                                {"event": "session"}))
    assert not resume_failed(events(tmp_path, {"event": "session"}))
    assert not resume_failed(tmp_path / "missing.log")


def fake_ns(tmp_path, out, code=0):
    script = tmp_path / "ns.py"
    script.write_text(f"import sys\nprint({out!r})\nsys.exit({code})\n")
    return (sys.executable, str(script))


def test_the_protocol_of_this_board_is_fine(tmp_path):
    out = json.dumps({"name": "claude-nightshift", "version": "1.1.0",
                      "protocol": PROTOCOL})
    assert protocol_problem(fake_ns(tmp_path, out)) is None


def test_another_protocol_is_a_problem(tmp_path):
    out = json.dumps({"name": "claude-nightshift", "version": "7.0.0",
                      "protocol": PROTOCOL + 1})
    problem = protocol_problem(fake_ns(tmp_path, out))
    assert "7.0.0" in problem and f"protocol {PROTOCOL}" in problem


def test_a_nightshift_without_capabilities_is_older(tmp_path):
    assert "older" in protocol_problem(fake_ns(tmp_path, "usage: ...", code=2))
    (tmp_path / "junk").mkdir()
    assert "older" in protocol_problem(fake_ns(tmp_path / "junk", "not json"))


def test_a_failed_look_at_the_version_is_repeated(tmp_path, monkeypatch):
    """The service starts with the computer, while the disk is busy."""
    now = [100.0]
    look = usage._Capabilities(clock=lambda: now[0])
    monkeypatch.setattr(usage, "_capabilities", look)
    out = json.dumps({"version": "1.1.0", "protocol": PROTOCOL})
    calls = tmp_path / "calls"
    script = tmp_path / "ns.py"
    script.write_text(
        "import pathlib, sys\n"
        f"calls = pathlib.Path({str(calls)!r})\n"
        "n = len(calls.read_text()) if calls.exists() else 0\n"
        "calls.write_text('x' * (n + 1))\n"
        "if n == 0: sys.exit(1)\n"
        f"print({out!r})\n")
    monkeypatch.setenv(usage.NIGHTSHIFT_ENV, f"{sys.executable} {script}")
    problem = protocol_problem()
    assert "could not be asked" in problem and "older" not in problem
    assert "install" not in usage.protocol_warning()
    assert len(calls.read_text()) == 1, "not asked again at once"
    now[0] += look.AGAIN_SECONDS
    assert protocol_problem() is None and usage.protocol_warning() is None
    now[0] += 3600
    assert protocol_problem() is None
    assert len(calls.read_text()) == 2, "the answer is kept"


def test_a_nightshift_that_hangs_or_is_missing_is_not_called_old(monkeypatch):
    def hang(cmd, timeout, **kwargs):
        raise subprocess.TimeoutExpired(cmd, timeout)

    monkeypatch.setattr(usage.subprocess, "run", hang)
    assert "no answer in 20 seconds" in protocol_problem(("hangs",))
    monkeypatch.undo()
    assert "could not be asked" in protocol_problem(("/no/such/nightshift",))
    assert not usage.agent_available("codex", ("/no/such/nightshift",))


def test_the_usage_is_read_again_when_another_part_of_the_week_is_kept(monkeypatch):
    now = time.time()
    cache = UsageCache()
    reads = []

    def read():
        reads.append(1)
        cache.read_at = time.time()
        # The day of the plan ends in a moment, and then not for a day.
        at = now + 100 if len(reads) == 1 else now + 86400
        cache.value = {"weekly_pct": 5.0, "shares": {"changes_at": at}}

    monkeypatch.setattr(cache, "_read", read)
    cache.get()
    cache.get()
    assert len(reads) == 1
    monkeypatch.setattr(time, "time", lambda: now + 101)
    cache.get()
    cache.get()
    assert len(reads) == 2


def test_after_an_error_the_figures_say_when_they_were_read(tmp_path, monkeypatch):
    command = fake_ns(tmp_path, json.dumps({"weekly_pct": 20.0}))
    monkeypatch.setattr(usage, "nightshift_command", lambda: command)
    cache = UsageCache()
    good = cache.get()
    assert good["value_at"] == good["read_at"] and good["error"] is None
    fake_ns(tmp_path, json.dumps({"error": "no answer"}), code=1)
    cache.expire()
    bad = cache.get()
    assert (bad["usage"], bad["error"]) == ({"weekly_pct": 20.0}, "no answer")
    assert bad["value_at"] == good["read_at"] < bad["read_at"]


def test_figures_read_while_the_clock_was_wrong_are_read_again(monkeypatch):
    usage, runs = UsageCache(), RunsCache(reader=lambda: reads.append("runs") or {})
    reads = []
    monkeypatch.setattr(usage, "_read", lambda: reads.append("usage"))
    usage.read_at = runs.read_at = time.time() + 3 * 86400
    usage.get()
    runs.get()
    assert reads == ["usage", "runs"]
    runs.get()
    assert reads == ["usage", "runs"], "and then as seldom as before"
