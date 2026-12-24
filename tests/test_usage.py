import json
import sys
import time

import pytest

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
