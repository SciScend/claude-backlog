"""--events-file and --capabilities: what a wrapper reads instead of the log."""

import json
import time

import pytest

from claude_nightshift import cli, control, events, runner
from claude_nightshift.budget import FIVE_HOURS, Budget
from claude_nightshift.runner import RESET_GRACE_SECONDS, Outcome, run
from claude_nightshift.session import SessionResult
from claude_nightshift.usage import Usage


def usage(weekly=24.0, five=0.0, five_resets_in=FIVE_HOURS):
    return Usage(weekly_pct=weekly, five_hour_pct=five,
                 five_hour_resets=time.time() + five_resets_in, source="test")


def done():
    s = SessionResult()
    s.returncode = 0
    s.session_id = "sess-1"
    s.assistant_seen = True
    s.result = {"type": "result", "subtype": "success", "is_error": False}
    s.duration = 1800
    return s


def limited(resets_in=600):
    s = done()
    s.result = None
    s.limit_seen = True
    s.usage = Usage(weekly_pct=30.0, five_hour_pct=100.0,
                    five_hour_resets=time.time() + resets_in, status="rejected",
                    source="stream")
    s.duration = 4 * 3600
    return s


def resume_not_found():
    s = SessionResult()
    s.returncode = 1
    s.session_id = "gone-1"
    s.result = {"type": "result", "subtype": "error_during_execution",
                "is_error": True, "num_turns": 0}
    s.duration = 1
    return s


@pytest.fixture
def events_file(tmp_path):
    path = tmp_path / "run.events.jsonl"
    events.set_events_file(str(path))

    def read():
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text().splitlines()]

    return read


@pytest.fixture
def script(monkeypatch):
    """Feed run() fixed gate readings and session results; sleeps take no time."""
    def setup(usages, sessions):
        gate, turns = iter(usages), iter(sessions)
        monkeypatch.setattr(control, "interruptible_sleep", lambda secs: False)
        monkeypatch.setattr(runner, "fetch_usage", lambda *a, **k: next(gate))
        monkeypatch.setattr(runner, "run_session",
                            lambda cmd, structured=True, ledger=None: next(turns))
    return setup


def test_no_events_file_writes_nothing(tmp_path):
    events.emit("session")
    assert list(tmp_path.iterdir()) == []


def test_an_event_is_one_json_line(events_file):
    events.emit("wait", reason="5-hour", until=123, message="m")
    events.emit("wait-end")
    first, second = events_file()
    assert first["event"] == "wait" and first["reason"] == "5-hour"
    assert first["until"] == 123 and first["message"] == "m"
    assert first["time"] == pytest.approx(time.time(), abs=5)
    assert second["event"] == "wait-end"


def test_an_unwritable_events_file_is_not_fatal(tmp_path, caplog):
    events.set_events_file(str(tmp_path / "missing" / "events.jsonl"))
    events.emit("session")
    assert "Could not write to the events file" in caplog.text


def test_a_limit_writes_a_wait_with_the_reset_time(events_file, script):
    script([usage(), usage()], [limited(resets_in=600), done()])
    assert run(["claude", "-p", "do it"], Budget(70.0)) == Outcome.COMPLETED
    kinds = [e["event"] for e in events_file()]
    assert kinds == ["session", "wait", "wait-end", "session"]
    wait = events_file()[1]
    assert wait["reason"] == "5-hour"
    assert wait["until"] == pytest.approx(time.time() + 600 + RESET_GRACE_SECONDS,
                                          abs=5)
    assert "5-hour limit reached" in wait["message"]


def test_a_spent_window_before_a_session_is_a_5_hour_wait(events_file, script):
    script([usage(five=100.0, five_resets_in=900), usage()], [done()])
    run(["claude", "-p", "do it"], Budget(70.0))
    wait = events_file()[0]
    assert wait["event"] == "wait" and wait["reason"] == "5-hour"


def test_the_window_limit_is_a_window_limit_wait(events_file, script):
    script([usage(five=60.0, five_resets_in=900), usage()], [done()])
    run(["claude", "-p", "do it"], Budget(70.0, window_threshold=50.0))
    wait = events_file()[0]
    assert wait["event"] == "wait" and wait["reason"] == "window-limit"
    assert events_file()[1]["event"] == "wait-end"


def test_a_failed_resume_is_an_event(events_file, script):
    script([usage(), usage()], [resume_not_found(), done()])
    run(["claude", "-p", "do it"], Budget(70.0), resume_session="gone-1")
    kinds = [e["event"] for e in events_file()]
    assert kinds == ["session", "resume-failed", "session"]
    assert events_file()[1]["session"] == "gone-1"


def test_every_wait_reason_is_known():
    assert set(events.WAIT_REASONS) == {"5-hour", "window-limit", "weekly", "reserve",
                                        "usage-endpoint"}


def test_capabilities(capsys):
    assert cli.main(["--capabilities"]) == 0
    printed = json.loads(capsys.readouterr().out)
    assert printed["name"] == "claude-nightshift"
    assert printed["protocol"] == events.PROTOCOL
    assert printed["version"]


def test_events_file_option(tmp_path, capsys):
    path = tmp_path / "e.jsonl"
    assert cli.main(["--events-file", str(path), "--dry-run", "do it"]) == 0
    assert events._events_file == str(path)
