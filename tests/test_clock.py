"""The clock of the 5 hours: on automatic, the next task waits until the time has caught up
with the usage (design section 4, "The clock of the 5 hours")."""
# ruff: noqa: F811

import json
import os
import time

import pytest
from claude_nightshift import pace
from claude_nightshift.usage import Usage

from claude_backlog import clock, runner, settings, tasks
from claude_backlog.clock import Clocks
from claude_backlog.runner import Runner
from test_runner import FakeInhibitor, run_queue
from test_server import make_task, ran, wait_for  # noqa: F401

MINUTE = 60
HOUR = 3600
DONE = {"exit": 0, "summary": True}
HOLD = {"sleep": True, "sleep_seconds": 30}  # runs until the test stops it


class Window:
    """The 5-hour windows of the account and the clock of the runner, for the test."""

    def __init__(self, folder):
        self.folder = folder
        self.began = self.now = 1_800_000_000.0
        self.figures = {}

    def clock(self):
        return self.now

    def used(self, percent, minutes=None, agent="claude", **fields):
        """``percent`` of the window is used, ``minutes`` after its begin."""
        if minutes is not None:
            self.now = self.began + minutes * MINUTE
        self.figures[agent] = {"weekly_pct": 12.0, "five_hour_pct": percent,
                               "five_hour_resets": self.began + 5 * HOUR, **fields}
        self.write()

    def unreadable(self):
        self.figures = {}
        self.write()

    def at(self, minutes):
        self.now = self.began + minutes * MINUTE
        self.write()

    def write(self):
        # The nightshift that is asked reads the time from its answer.
        names = {"claude": "shared", "codex": "codex-shared"}
        new = self.folder / "usage.json.new"
        new.write_text(json.dumps({names[agent]: {**found, "now": self.now}
                                   for agent, found in self.figures.items()}))
        os.replace(new, self.folder / "usage.json")

    def asked(self, agent="claude"):
        """How many times nightshift was asked."""
        path = self.folder / "usage-calls.jsonl"
        lines = path.read_text().splitlines() if path.exists() else []
        return sum(("codex" in json.loads(line)) == (agent == "codex") for line in lines)


@pytest.fixture
def window(tmp_path):
    w = Window(tmp_path)
    w.used(83, minutes=108)  # 36% of the time has passed
    return w


@pytest.fixture
def queue_of(window):
    """Runners on the clock of ``window``; stopped at the end of the test."""
    made = []

    def make():
        r = Runner(inhibitor=FakeInhibitor(), notifier=lambda t, b: r.notes.append(b),
                   clock=window.clock)
        r.notes = []
        made.append(r)
        return r
    yield make
    for r in made:
        r.stop(now=True)
        r.wait(15)


def held(r, agent="claude"):
    wait_for(lambda: agent in r.status()["clock_held"])
    return r.status()["clock_held"][agent]


def stays_held(r, calls, count=0, seconds=1.2):
    """The loop looks twice a second: nothing more started meanwhile."""
    time.sleep(seconds)
    assert len(calls()) == count
    assert r.state == "running" and r.status()["clock_held"]


# --- holding and releasing ----------------------------------------------------------------


def test_the_next_task_waits_until_the_clock_catches_up(conn, make_task, calls, window,
                                                        queue_of):
    task = make_task("next")
    r = queue_of()
    assert r.start("run-now")
    # 83% of the 300 minutes is 249 minutes after the begin.
    assert held(r) == {"code": "ahead", "starts_at": window.began + 249 * MINUTE,
                       "used": 83, "clock": 36}
    window.at(248)
    stays_held(r, calls)
    asked = window.asked()
    window.at(249)
    r.wait(20)
    assert ran(calls) == [task]
    assert tasks.get(conn, task)["status"] == "done"
    assert window.asked() > asked  # the start rests on a fresh reading
    assert r.last_stop["reason"] == "the queue is empty"
    assert r.status()["clock_held"] == {}


def test_nothing_is_held_below_20_percent_and_at_the_clock(conn, make_task, calls, window,
                                                           queue_of):
    first, second = make_task("first"), make_task("second")
    window.used(19, minutes=1)
    run_queue(queue_of())
    assert ran(calls) == [first, second]
    third = make_task("third")
    window.used(40, minutes=120)
    run_queue(queue_of())
    assert ran(calls)[2:] == [third]


def test_more_use_moves_the_time_later(make_task, calls, window, queue_of):
    make_task("next")
    window.used(50, minutes=60)
    r = queue_of()
    r.start("run-now")
    assert held(r)["starts_at"] == window.began + 150 * MINUTE
    window.used(80, minutes=150)  # at the time it was to start, I have used more
    wait_for(lambda: held(r)["starts_at"] == window.began + 240 * MINUTE)
    stays_held(r, calls)
    window.used(100, minutes=241)
    wait_for(lambda: held(r)["starts_at"] == window.began + 300 * MINUTE)  # the reset
    stays_held(r, calls)


def test_a_reset_frees_it(make_task, calls, window, queue_of):
    task = make_task("next")
    window.used(100, minutes=290)
    r = queue_of()
    r.start("run-now")
    assert held(r)["starts_at"] == window.began + 300 * MINUTE
    window.at(300)
    r.wait(20)
    assert ran(calls) == [task]


@pytest.mark.parametrize("figures", [
    {"five_hour_resets": None, "percent": 0},  # it has not begun
    {"percent": None, "five_hour_resets": None, "agent": "codex"},  # it has none
])
def test_without_an_open_window_nothing_is_held(conn, make_task, calls, window, queue_of,
                                                figures):
    agent = figures.pop("agent", "claude")
    task = make_task("next", agent=agent)
    window.used(figures.pop("percent"), agent=agent, **figures)
    run_queue(queue_of())
    assert ran(calls) == [task]


def test_a_running_task_is_not_stopped_and_the_next_one_waits(conn, make_task, calls, plan,
                                                              window, queue_of):
    window.used(10, minutes=10)
    first = make_task("first", priority="high")
    second = make_task("second")
    plan({"sleep": True, "sleep_seconds": 3, **DONE})
    r = queue_of()
    r.start("run-now")
    wait_for(lambda: len(calls()) == 1)
    window.used(83, minutes=108)  # the clock is far behind while it runs
    # Without a free place nobody waits for the clock.
    assert r.status()["clock_held"] == {}
    wait_for(lambda: tasks.get(conn, first)["status"] == "done")
    held(r)
    stays_held(r, calls, count=1)
    assert tasks.get(conn, second)["status"] == "queued"


def test_the_wait_keeps_the_run_and_the_computer_awake(make_task, window, queue_of):
    make_task("next")
    r = queue_of()
    r.start("away")
    held(r)
    status = r.status()
    assert (status["state"], status["paused_until"]) == ("running", None)
    assert (r.inhibitor.started, r.inhibitor.stopped) == (1, 0)
    assert r.notes == []  # it is no trouble that I must know of


# --- what it does not hold ----------------------------------------------------------------


def test_an_unfinished_task_goes_on(conn, make_task, calls, plan, window, queue_of):
    window.used(10, minutes=10)
    first = make_task("first", priority="high")
    second = make_task("second")
    # Its windows are raised while it runs, so it goes on in the same run.
    plan({"sleep": True, "sleep_seconds": 1.5, "exit": 4, "windows": 1})
    r = queue_of()
    r.start("run-now")
    wait_for(lambda: len(calls()) == 1)
    window.used(83, minutes=108)
    wait_for(lambda: tasks.get(conn, first)["status"] == "done")
    assert ran(calls) == [first, first]
    held(r)
    assert tasks.get(conn, second)["status"] == "queued"


def test_an_unfinished_task_goes_on_from_the_queue_past_a_new_one(conn, make_task, calls,
                                                                  plan, window, queue_of):
    old = make_task("old")
    window.used(10, minutes=10)
    plan(HOLD)
    r = queue_of()
    r.start("run-now")
    wait_for(lambda: len(calls()) == 1)
    wait_for(lambda: runner._kept_session(old))
    r.stop(now=True)
    r.wait(15)
    new = make_task("new", priority="high")
    window.used(83, minutes=108)
    r.start("run-now")
    wait_for(lambda: tasks.get(conn, old)["status"] == "done")
    assert ran(calls) == [old, old]
    held(r)
    assert tasks.get(conn, new)["status"] == "queued"


def test_an_attempt_that_ended_before_a_session_has_begun_nothing(
        conn, make_task, calls, plan, window, queue_of):
    task = make_task("next")
    window.used(10, minutes=10)
    plan({**HOLD, "session_id": None})
    r = queue_of()
    r.start("run-now")
    wait_for(lambda: len(calls()) == 1)
    r.stop(now=True)
    r.wait(15)
    assert not runner.goes_on(conn, tasks.get(conn, task))
    window.used(83, minutes=108)
    r.start("run-now")
    held(r)
    stays_held(r, calls, count=1)


def test_run_now_on_a_task_starts_it_from_an_idle_queue(conn, make_task, calls, window,
                                                        queue_of):
    other = make_task("other", priority="high")
    mine = make_task("mine")
    r = queue_of()
    assert r.run_now(conn, mine)["started"]
    wait_for(lambda: tasks.get(conn, mine)["status"] == "done")
    assert ran(calls) == [mine]
    held(r)  # the queue goes on after it, and obeys the clock
    assert tasks.get(conn, other)["status"] == "queued"


def test_run_now_on_a_held_task_starts_it(conn, make_task, calls, window, queue_of):
    make_task("other", priority="high")
    mine = make_task("mine")
    r = queue_of()
    r.start("run-now")
    held(r)
    r.run_now(conn, mine)
    wait_for(lambda: tasks.get(conn, mine)["status"] == "done")
    held(r)
    stays_held(r, calls, count=1)
    assert ran(calls) == [mine]


def test_run_now_for_the_queue_obeys_the_clock_also_while_it_waits(make_task, calls, window,
                                                                  queue_of):
    make_task("next")
    r = queue_of()
    r.start("away")
    held(r)
    assert "keeps running when you come back" in r.begin("run-now")["message"]
    stays_held(r, calls)


# --- the setting --------------------------------------------------------------------------


@pytest.mark.parametrize("value", [80, 100, 5])
def test_turning_automatic_off_starts_a_held_task(conn, make_task, calls, window, queue_of,
                                                  value):
    task = make_task("next")
    r = queue_of()
    r.start("run-now")
    held(r)
    settings.update(conn, {"window_limit": value})
    r.wait(20)
    assert ran(calls) == [task]
    args = calls()[0]["args"]
    assert float(args[args.index("--window-threshold") + 1]) == value


def test_by_hand_nightshift_is_not_asked(conn, make_task, calls, window, queue_of):
    settings.update(conn, {"window_limit": 80})
    first, second = make_task("first"), make_task("second")
    run_queue(queue_of())
    assert ran(calls) == [first, second]
    assert window.asked() == 0


def test_back_on_automatic_the_next_task_is_held(conn, make_task, calls, plan, window,
                                                 queue_of):
    settings.update(conn, {"window_limit": 90})
    first = make_task("first", priority="high")
    make_task("second")
    plan({"sleep": True, "sleep_seconds": 2, **DONE})
    r = queue_of()
    r.start("run-now")
    wait_for(lambda: len(calls()) == 1)
    settings.update(conn, {"window_limit": None})
    wait_for(lambda: tasks.get(conn, first)["status"] == "done")  # it was not stopped
    held(r)
    stays_held(r, calls, count=1)


# --- the two pools ------------------------------------------------------------------------


def test_a_held_pool_does_not_hold_the_other_one(conn, make_task, calls, window, queue_of):
    make_task("claude", priority="high")
    codex = make_task("codex", agent="codex")
    window.used(30, agent="codex")
    r = queue_of()
    r.start("run-now")
    wait_for(lambda: tasks.get(conn, codex)["status"] == "done")
    held(r)
    stays_held(r, calls, count=1)
    assert set(r.status()["clock_held"]) == {"claude"}


def test_codex_is_held_by_its_own_window(conn, make_task, calls, window, queue_of):
    make_task("codex", priority="high", agent="codex")
    claude = make_task("claude")
    window.used(10)
    window.used(60, agent="codex")
    r = queue_of()
    r.start("run-now")
    wait_for(lambda: tasks.get(conn, claude)["status"] == "done")
    assert held(r, "codex")["starts_at"] == window.began + 180 * MINUTE
    stays_held(r, calls, count=1)


def test_an_either_task_uses_the_free_pool(conn, make_task, calls, window, queue_of):
    task = make_task("either", agent="either")
    window.used(30, agent="codex")
    run_queue(queue_of())
    [call] = calls()
    assert call["args"][call["args"].index("--agent") + 1] == "codex"
    assert conn.execute("SELECT agent FROM runs WHERE task_id = ?",
                        (task,)).fetchone()[0] == "codex"


def test_an_either_task_waits_when_both_are_held(make_task, calls, window, queue_of):
    make_task("either", agent="either")
    window.used(60, agent="codex")
    r = queue_of()
    r.start("run-now")
    held(r, "claude")
    held(r, "codex")
    stays_held(r, calls)


# --- the ends of the wait -----------------------------------------------------------------


@pytest.mark.parametrize("now", [False, True])
def test_stop_ends_the_wait(make_task, calls, window, queue_of, now):
    make_task("next")
    r = queue_of()
    r.start("run-now")
    held(r)
    r.stop(now=now)
    r.wait(5)
    assert r.state == "idle" and calls() == []
    assert r.last_stop["reason"] == "stopped by you"
    assert r.status()["clock_held"] == {}


def test_until_ends_the_wait(make_task, calls, window, queue_of):
    make_task("next")
    r = queue_of()
    r.start("run-now", until=time.time() + 2)
    held(r)
    r.wait(10)
    assert r.state == "idle" and calls() == []
    assert "until" in r.last_stop["reason"]


def test_coming_back_ends_the_wait(make_task, calls, window, queue_of):
    make_task("next")
    r = queue_of()
    r.start("away")
    held(r)
    r.stop(now=False, cause="back")
    r.wait(5)
    assert r.state == "idle" and calls() == []


# --- usage that cannot be read ------------------------------------------------------------


def test_unreadable_usage_starts_nothing_until_it_can_be_read(make_task, calls, window,
                                                              queue_of):
    task = make_task("next")
    window.unreadable()
    r = queue_of()
    r.start("run-now")
    assert held(r)["code"] == "unreadable"
    stays_held(r, calls)
    window.used(10, minutes=110)
    r.wait(20)
    assert ran(calls) == [task]


def test_usage_unreadable_for_an_hour_ends_as_exit_5_does(make_task, calls, window,
                                                          queue_of, monkeypatch):
    monkeypatch.setattr(runner, "USAGE_RETRY_SECONDS", 0.2)
    monkeypatch.setattr(clock, "PATIENCE_SECONDS", 0)
    make_task("next")
    window.unreadable()
    r = queue_of()
    r.start("run-now")
    r.wait(30)
    assert r.state == "idle" and calls() == []
    assert r.last_stop["reason"] == "the usage could not be read"
    assert "could not be read; trying again" in r.notes[0]
    assert r.pools["claude"]["retries"] == runner.USAGE_RETRIES


# --- the log of the extra tasks -----------------------------------------------------------


def test_a_held_task_is_no_extra_task(conn, make_task, window, queue_of):
    make_task("next")
    r = queue_of()
    r.start("run-now")
    held(r)
    assert r.extra_task(conn, "claude") == (None, "clock")


# --- when nightshift is asked -------------------------------------------------------------


class Asked:
    """Answers at once, in the thread of the reading, and counts."""

    def __init__(self, percent):
        self.now, self.percent = 1_800_000_000.0 + 60 * MINUTE, percent
        self.resets = 1_800_000_000.0 + 5 * HOUR
        self.calls = []

    def __call__(self, args, timeout):
        self.calls.append((self.now, args))
        if self.percent is None:
            return {"error": "none"}
        found = pace.figures(Usage(five_hour_pct=self.percent,
                                   five_hour_resets=self.resets), self.now)
        return {"five_hour_pct": self.percent, "next_task": found}


@pytest.fixture
def ask():
    return Asked(83)


@pytest.fixture
def look(ask):
    clocks = Clocks(ask, lambda: ask.now)

    def once(after=0, agent="claude"):
        """What the runner is told ``after`` seconds, with a reading that is due done."""
        ask.now += after
        said = clocks.allows(agent)
        wait_for(lambda: not clocks._pools[agent].reading)
        return said
    once.clocks = clocks
    return once


def test_a_held_pool_is_read_every_5_minutes(ask, look):
    begin = ask.now
    for _ in range(60):
        look(after=10)
    assert [at - begin for at, _ in ask.calls] == [10, 310]
    # A reading of a run or the board will do.
    assert ask.calls[0][1] == ["--usage-request", "shared", "--usage-max-age", "120"]


def test_and_once_more_at_the_calculated_time(ask, look):
    ask.percent = 21  # 63 minutes after the begin
    look()
    look(after=179)
    assert len(ask.calls) == 1
    look(after=1)
    assert len(ask.calls) == 2
    assert look.clocks.allows("claude") is True


def test_the_answer_is_not_known_until_the_first_reading(ask, look):
    assert look() is None
    assert look() is False


def test_one_yes_serves_the_starts_of_30_seconds(ask, look):
    ask.percent = 5
    assert look() is None
    assert look() is True and look(after=29) is True
    assert len(ask.calls) == 1
    assert look(after=1) is None  # asked again
    assert len(ask.calls) == 2


def test_unreadable_usage_is_asked_for_every_minute_for_an_hour(ask, look):
    ask.percent = None
    for _ in range(60):
        look(after=60)
        assert look.clocks.given_up() == []
    assert len(ask.calls) == 60
    look(after=60)
    assert look.clocks.given_up() == ["claude"]


def test_a_time_without_questions_is_no_outage(ask, look):
    ask.percent = None
    look()
    look(after=2 * HOUR)  # meanwhile no place was free
    assert look.clocks.given_up() == []


def test_a_reading_that_fails_counts_as_unreadable(ask, look, caplog):
    look.clocks.ask = lambda *args, **kwargs: 1 / 0
    look()
    assert look() is False
    assert look.clocks.held("claude")["code"] == "unreadable"


def test_the_other_agent_is_asked_by_name(ask, look):
    look(agent="codex")
    assert ask.calls[0][1][:2] == ["--agent", "codex"]
