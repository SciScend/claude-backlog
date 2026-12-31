import json
import subprocess
import sys
import threading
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


# --- what the runs have read ------------------------------------------------------


@pytest.fixture(params=["claude", "codex"])
def board(request, monkeypatch):
    """A cache of the board, and nightshift with what it answers: ``read`` when the
    board asks, ``last`` as the last reading of the runs. ``calls`` has the options."""
    class Board:
        now = 1_800_000_000.0
        read = last = None
        args = [] if request.param == "claude" else ["--agent", "codex"]

        def reading(self, at, weekly=93.0, five=40.0, **more):
            """A reading ``at`` seconds from now."""
            return {"weekly_pct": weekly, "weekly_resets": self.now + 86400,
                    "weekly_at": self.now + at, "five_hour_pct": five,
                    "five_hour_resets": self.now + 3600, "five_hour_at": self.now + at,
                    "next_task": {"clock_at": self.now + at}, "agent": request.param,
                    **more}

        def run(self, command, **kwargs):
            assert command[2:3 + len(self.args)] == ["--usage-json", *self.args]
            self.calls.append(command[3 + len(self.args):])
            answer = self.last if "never" in command else self.read
            code = 0 if "error" not in answer else 5
            return subprocess.CompletedProcess(command, code, json.dumps(answer), "")

        def look(self, after=30):
            self.now += after
            self.cache.look()
            return self.cache.get()

    b = Board()
    b.calls = []
    b.cache = UsageCache(extra_args=lambda: b.args)
    monkeypatch.setattr(usage, "nightshift_command", lambda: ["nightshift", "x"])
    monkeypatch.setattr(usage.subprocess, "run", b.run)
    monkeypatch.setattr(time, "time", lambda: b.now)
    b.read = b.reading(0)
    b.first = b.cache.get()
    b.calls.clear()
    return b


NEVER = ["--usage-request", "never"]


def test_a_newer_reading_of_a_run_is_shown_without_a_request(board):
    board.last = board.reading(25, weekly=93.8, shares={"kept": 5})
    version = board.cache.version
    state = board.look()
    assert (state["usage"], state["error"]) == (board.last, None)
    assert state["value_at"] == board.last["weekly_at"]
    assert board.calls == [NEVER]
    assert board.cache.version > version, "an open page hears of it"
    assert state["read_at"] == board.first["read_at"], "it was no request"


def test_the_runs_are_not_looked_at_all_the_time(board):
    board.last = board.reading(0)
    version = board.cache.version
    board.look(after=5)
    assert board.calls == [], "the board has just read"
    for _ in range(60):
        board.look(after=1)
    assert board.calls == [NEVER] * 3
    assert board.cache.version == version, "nothing new, nothing to tell"


def test_an_older_reading_of_a_run_is_ignored(board):
    board.last = board.reading(-60, weekly=99.0, five=99.0, shares={"kept": 5})
    state = board.look()
    assert board.calls == [NEVER]
    assert (state["usage"], state["value_at"]) == (board.read, board.first["value_at"])


def test_an_older_answer_does_not_replace_what_a_run_has_read(board):
    board.last = board.reading(290, weekly=94.0, five=45.0)
    board.look(after=295)
    board.read = {**board.reading(-20), "shares": {"kept": 5}}
    board.now += 10
    state = board.cache.get()
    assert board.calls == [NEVER, []]
    assert state["usage"] == {**board.last, "shares": {"kept": 5}}
    assert state["value_at"] == board.last["weekly_at"]


def test_a_lower_figure_after_a_reset_is_shown(board):
    board.last = board.reading(25, weekly=1.0, five=2.0)
    usage_ = board.look()["usage"]
    assert (usage_["weekly_pct"], usage_["five_hour_pct"]) == (1.0, 2.0)


def test_a_reading_of_the_5_hour_window_alone_leaves_the_week(board):
    """Also when the week of the last reading is over: nightshift leaves it out."""
    board.last = {**board.reading(25, five=41.0), "weekly_pct": None,
                  "weekly_resets": None, "weekly_at": None, "shares": None}
    state = board.look()
    assert state["usage"] == {**board.read, "five_hour_pct": 41.0,
                              "five_hour_at": board.last["five_hour_at"],
                              "next_task": board.last["next_task"]}
    assert state["value_at"] == board.read["weekly_at"], "the older of the two"


def test_what_is_said_of_a_next_task_stays_with_its_5_hour_figure(board):
    board.last = {**board.reading(25, weekly=94.0), "five_hour_pct": None,
                  "five_hour_resets": None, "five_hour_at": None,
                  "next_task": {"clock": None}}
    state = board.look()
    assert state["usage"]["weekly_pct"] == 94.0
    assert state["usage"]["next_task"] == board.read["next_task"]


def test_a_failed_read_is_told_until_a_run_has_read_the_usage(board):
    good = board.read
    board.last, board.read = good, {"error": "no answer"}
    board.now += 301
    assert board.cache.get()["error"] == "no answer"
    state = board.look()
    assert (state["usage"], state["error"]) == (good, "no answer")
    assert state["value_at"] == good["weekly_at"]
    # Newer than the figures, but from before the failure.
    board.last = board.reading(-40, weekly=93.5)
    state = board.look()
    assert (state["usage"]["weekly_pct"], state["error"]) == (93.5, "no answer")
    assert state["value_at"] == board.last["weekly_at"]
    board.last = board.reading(20, weekly=94.0)
    state = board.look()
    assert (state["usage"]["weekly_pct"], state["error"]) == (94.0, None)


def test_a_look_without_an_answer_changes_nothing(board):
    board.last = {"error": "the ledger has no reading of the current windows"}
    assert board.look() == board.first


def test_a_reading_from_a_wrong_clock_does_not_stay(board):
    board.last = board.reading(3 * 86400, weekly=99.0)
    assert board.look()["usage"] == board.read, "not from the time to come"
    board.cache.value = {**board.read, "weekly_at": board.now + 86400}
    board.last = board.reading(25, weekly=94.0)
    assert board.look()["usage"]["weekly_pct"] == 94.0


# --- without a network ------------------------------------------------------------


NO_ANSWER = {"error": "no answer", "requested": True, "unreachable": True}


def wait_for_retry(cache):
    end = time.monotonic() + 5
    while cache._retrying and time.monotonic() < end:
        time.sleep(0.01)
    assert not cache._retrying


def go_offline(board):
    board.read = NO_ANSWER
    board.now += 301
    assert board.cache.get()["error"] == "no answer"
    board.calls.clear()


def test_without_an_answer_it_is_asked_again_every_minute(board):
    go_offline(board)
    board.now += 30
    board.cache.get()
    assert board.calls == []
    for _ in range(2):  # it goes on for as long as there is no answer
        board.now += 60
        board.cache.get()
        wait_for_retry(board.cache)
    assert len(board.calls) == 2
    board.now += 60
    board.read = board.reading(0, weekly=94.0)
    version = board.cache.version
    board.cache.get()
    wait_for_retry(board.cache)
    assert board.cache.version > version, "an open page hears of it"
    state = board.cache.get()
    assert (state["usage"]["weekly_pct"], state["error"]) == (94.0, None)
    board.calls.clear()
    board.now += 60
    board.cache.get()
    assert board.calls == [], "and then as seldom as before"


def test_another_error_is_not_asked_again_sooner(board):
    board.read = {"error": "rate limited", "requested": True, "unreachable": False}
    board.now += 301
    board.cache.get()
    board.calls.clear()
    board.now += 60
    board.cache.get()
    assert board.calls == []


@pytest.fixture
def slow(board, monkeypatch):
    """The next request waits for ``slow.answer``."""
    go_offline(board)
    board.asked, board.answer = threading.Event(), threading.Event()
    run = board.run

    def wait(command, **kwargs):
        if "never" not in command and not board.asked.is_set():
            answer = board.read
            board.asked.set()
            assert board.answer.wait(5)
            return subprocess.CompletedProcess(command, 5, json.dumps(answer), "")
        return run(command, **kwargs)

    monkeypatch.setattr(usage.subprocess, "run", wait)
    board.now += 60
    yield board
    board.answer.set()


def test_the_page_does_not_wait_for_the_retry(slow):
    state = slow.cache.get()
    assert slow.asked.wait(5)
    assert (state["usage"]["weekly_pct"], state["error"]) == (93.0, "no answer")
    slow.now += 60
    slow.cache.get()
    assert slow.calls == [], "one at a time"
    slow.answer.set()
    wait_for_retry(slow.cache)


def test_a_late_retry_does_not_replace_what_was_read_since(slow):
    slow.cache.get()
    assert slow.asked.wait(5)
    slow.read = slow.reading(1, weekly=95.0)
    slow.now += 1
    slow.cache.expire()  # as when "keep for me" changes: this one waits
    assert slow.cache.get()["error"] is None
    slow.answer.set()
    wait_for_retry(slow.cache)
    state = slow.cache.get()
    assert (state["usage"]["weekly_pct"], state["error"]) == (95.0, None)


def test_a_late_retry_does_not_hide_what_a_run_has_read(slow):
    slow.cache.get()
    assert slow.asked.wait(5)
    slow.last = slow.reading(25, weekly=95.0)
    assert slow.look()["error"] is None
    slow.answer.set()
    wait_for_retry(slow.cache)
    assert slow.cache.get()["error"] is None
