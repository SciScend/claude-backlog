"""The common ceilings and the task budgets hold while a session runs
(design section 4, "Ceilings and budgets").

The first part runs the real loop, watcher thread and ledger against a
stand-in agent process and a usage "account" the test controls.
"""

import json
import os
import signal
import sys
import threading
import time

import pytest

from claude_nightshift import agents, cli, control, events, runner, share
from claude_nightshift.budget import STALE_SECONDS, Budget
from claude_nightshift.ledger import Ledger, ledger_path, read_runs
from claude_nightshift.runner import (
    INTERRUPTED_PROMPT,
    Outcome,
    run,
    spend_watch_thread,
    window_ready,
)
from claude_nightshift.status import status_instruction
from claude_nightshift.usage import Usage

HOUR = 3600
DAY = 86400
NOW = 1_800_000_000.0

# Notes its arguments, with the prompt from its input after them (after -p).
# Prints a session id and works until it is stopped, or, once the file named
# in $DONE_FILE exists, finishes the task.
AGENT = """
import json, os, sys, time
with open(os.environ["CALLS_FILE"], "a") as f:
    f.write(json.dumps(sys.argv[1:] + [sys.stdin.read()]) + "\\n")
print(json.dumps({"type": "system", "session_id": "sess-1"}), flush=True)
deadline = time.time() + 5
while not os.path.exists(os.environ["DONE_FILE"]):
    if time.time() > deadline:
        sys.exit("nobody stopped this session")
    time.sleep(0.01)
print(json.dumps({"type": "result", "subtype": "success", "session_id": "sess-1"}))
"""


class Account:
    """The usage Anthropic would report, and a log of the waits."""

    def __init__(self, week=50.0, five=20.0, week_left=0.5 * HOUR):
        self.week, self.five = week, five
        self.week_resets = time.time() + week_left
        self.five_resets = time.time() + 2 * HOUR
        self.asked = 0

    def __call__(self, *args, **kwargs):
        self.asked += 1
        if self.week is None:
            return None
        return Usage(weekly_pct=self.week, weekly_resets=self.week_resets,
                     five_hour_pct=self.five, five_hour_resets=self.five_resets,
                     source="test")


@pytest.fixture
def world(tmp_path, monkeypatch):
    """The stand-in agent, a fast watcher, and waits the test can see."""
    script = tmp_path / "agent.py"
    script.write_text(AGENT)
    monkeypatch.setenv("CALLS_FILE", str(tmp_path / "calls"))
    monkeypatch.setenv("DONE_FILE", str(tmp_path / "done"))

    class World:
        limits_file = tmp_path / "limits.json"
        later = 0.0  # seconds that went by since the test began
        # What happens when the run starts to wait (by the wait's number).
        on_wait = staticmethod(lambda number: None)

        def calls(self):
            path = tmp_path / "calls"
            if not path.exists():
                return []
            return [json.loads(line) for line in path.read_text().splitlines()]

        def finish(self):
            (tmp_path / "done").write_text("")

        def set_limits(self, **limits):
            self.limits_file.write_text(json.dumps(limits))
            stamp = time.time() + len(limits) + limits.get("threshold", 0)
            os.utime(self.limits_file, (stamp, stamp))

        def when_running(self, sessions, then):
            """Call ``then`` once the ``sessions``-th session runs."""
            def loop():
                deadline = time.time() + 10
                while time.time() < deadline:
                    if len(self.calls()) >= sessions and control.get_current_process():
                        then()
                        return
                    time.sleep(0.01)
            threading.Thread(target=loop, daemon=True).start()

        def clock(self):
            return time.time() + self.later

        def tasks_spent(self, week, week_left):
            """The week's usage so far is all another task's, none of it mine."""
            self.account = Account(week=0.0, five=None, week_left=week_left)
            other = Ledger("o-1", key="o", clock=self.clock)
            other.start()
            other.session(True)
            other.observe(self.account())
            self.account.week = week
            other.observe(self.account())
            other.finish()
            time.sleep(0.06)  # older than usage_max_age: the run asks itself

        def run(self, **options):
            ledger = Ledger("t-1", key="t", clock=self.clock)
            limits_file = str(self.limits_file) if self.limits_file.exists() else None
            budget = Budget(options.pop("threshold", 90), ledger=ledger, hard_stop=True,
                            week_margin=1, window_margin=3, min_week_left=2,
                            limits_file=limits_file, clock=self.clock, **options)
            budget.reload_limits()
            ledger.start()
            watcher = threading.Thread(target=spend_watch_thread, args=(budget, 0.05),
                                       daemon=True)
            watcher.start()
            try:
                return run(["claude", "-p", "x"], budget, min_window_left=2,
                           usage_max_age=0.05)
            finally:
                control.set_stop("the test is over")
                watcher.join(5)
                assert not watcher.is_alive()

    w = World()
    w.account = Account()
    w.waits = []
    w.wait_seconds = 0.3
    real_wait = runner._wait

    def wait(reason, seconds, message, sleep=None):
        w.waits.append((reason, seconds))
        w.on_wait(len(w.waits))
        # The sleep itself is cut short, but still notices changed limits.
        return real_wait(reason, w.wait_seconds, message, sleep)

    monkeypatch.setattr(runner, "_wait", wait)
    monkeypatch.setattr(runner, "WATCH_SECONDS", 0.02)
    monkeypatch.setattr(runner, "LIMITS_CHECK_SECONDS", 0.05)
    monkeypatch.setattr(runner, "fetch_usage", lambda *a, **k: w.account(*a, **k))
    monkeypatch.setattr(runner, "rate_limited_retry_after", lambda: 0)
    monkeypatch.setattr(control, "interruptible_sleep", fine_sleep)
    monkeypatch.setattr(agents.ClaudeAgent, "binary", sys.executable)
    for name in ("resume_command", "unattended"):
        original = getattr(agents.ClaudeAgent, name)

        def patched(self, *args, _original=original):
            cmd = _original(self, *args)
            return [sys.executable, str(script), *cmd[1:]]

        monkeypatch.setattr(agents.ClaudeAgent, name, patched)
    return w


def fine_sleep(seconds):
    """control.interruptible_sleep, which wakes at most ten times a second."""
    end = time.time() + seconds
    while time.time() < end:
        if control.should_stop():
            return True
        time.sleep(0.005)
    return control.should_stop()


def resumed(call):
    return "--resume" in call and call[call.index("--resume") + 1] == "sess-1"


# 1. The weekly ceiling


def test_the_weekly_ceiling_stops_a_running_session(world):
    world.when_running(1, lambda: setattr(world.account, "week", 89.0))
    assert world.run() == Outcome.WEEKLY_LIMIT
    assert len(world.calls()) == 1
    assert world.waits == [], "no room is left this week: the run ends, exit 3"


def test_below_the_early_stop_the_session_goes_on(world):
    def rise():
        world.account.week = 88.0
        time.sleep(0.3)
        world.finish()
    world.when_running(1, rise)
    assert world.run() == Outcome.COMPLETED
    assert len(world.calls()) == 1


def test_what_is_kept_for_me_stops_a_running_session_until_2_points_are_free(world):
    # Half a week left of a 50% share: 25% kept, so tasks stop at 64%.
    world.tasks_spent(60.0, 3.5 * DAY)
    world.when_running(1, lambda: setattr(world.account, "week", 64.1))

    def later(number):
        # The kept part shrinks by 1 point in 0.14 days: 1 point is free after
        # the first wait, more than 2 after the second.
        world.later += 0.15 * DAY
        if number == 2:
            world.finish()

    world.on_wait = later
    assert world.run(reserve=50) == Outcome.COMPLETED
    assert [reason for reason, _ in world.waits] == ["reserve", "reserve"]
    first, second = world.calls()
    assert not resumed(first) and resumed(second), "the same session goes on"


def test_a_stop_at_the_line_is_no_retry(world, monkeypatch):
    """However often it stops there, the run goes on with the same session:
    neither --max-retries nor --compress-after counts these stops."""
    world.tasks_spent(60.0, 3.5 * DAY)
    stops = 5

    def session(number):
        if number <= stops:
            # Tasks stop at 64%, and 3 points higher after each wait.
            world.when_running(number, lambda: setattr(
                world.account, "week", 64.1 + 3 * (number - 1)))
        else:
            world.when_running(number, world.finish)

    def later(number):
        world.later += 0.42 * DAY
        session(number + 1)

    session(1)
    world.on_wait = later
    assert world.run(reserve=50) == Outcome.COMPLETED
    assert len(world.calls()) == stops + 1
    assert all(resumed(c) for c in world.calls()[1:])


# 2. The 5-hour ceiling


def test_the_5_hour_ceiling_stops_a_session_and_the_same_one_goes_on(world):
    world.when_running(1, lambda: setattr(world.account, "five", 77.0))

    def reset(number):
        world.account.five = 0.0
        world.account.five_resets = time.time() + 5 * HOUR
        world.finish()

    world.on_wait = reset
    assert world.run(window_threshold=80) == Outcome.COMPLETED
    assert [reason for reason, _ in world.waits] == ["window-limit"]
    assert world.waits[0][1] == pytest.approx(2 * HOUR + 30, abs=10)
    assert resumed(world.calls()[1])


def test_two_parallel_runs_stop_at_the_same_ceiling():
    """Each reads what the other recorded, so both stop at one figure and
    only one of them asks for it."""
    budgets = []
    for name in ("a", "b"):
        ledger = Ledger(name, key=name, clock=lambda: NOW)
        ledger.start()
        ledger.session(True)
        budgets.append(Budget(90, ledger=ledger, window_threshold=80, window_margin=3,
                              week_margin=1, hard_stop=True, clock=lambda: NOW))
    a, b = budgets
    a.ledger.observe(reading(five=76.0))
    assert a.session_stop() is None and b.session_stop() is None
    a.ledger.observe(reading(five=77.0))
    assert a.session_stop()[0] == b.session_stop()[0] == "window_limit"
    a.ledger.observe(reading(week=89.0, five=0.0, five_left=6 * HOUR))
    assert a.session_stop()[0] == b.session_stop()[0] == "week_line"
    assert not b.ledger.claim_request(120), "a has just asked"


# 3. Limits changed while the task runs


def test_a_lowered_weekly_ceiling_stops_the_running_session(world):
    world.set_limits(threshold=90)
    world.when_running(1, lambda: world.set_limits(threshold=50))
    assert world.run() == Outcome.WEEKLY_LIMIT


def test_a_lowered_and_raised_5_hour_ceiling_needs_no_restart(world):
    world.set_limits(window_threshold=80)
    world.when_running(1, lambda: world.set_limits(window_threshold=20, reserve=0))

    def raise_it(number):
        threading.Timer(0.1, lambda: world.set_limits(
            window_threshold=80, reserve=0, use_leftover=False)).start()
        world.finish()

    world.on_wait = raise_it
    assert world.run() == Outcome.COMPLETED
    assert len(world.waits) == 1, "the raised ceiling ends the wait"
    assert resumed(world.calls()[1])


def test_a_new_keep_for_me_ends_the_wait_at_the_line(world):
    world.tasks_spent(60.0, 6.9 * DAY)
    world.set_limits(reserve=50)

    def lower(number):
        threading.Timer(0.1, lambda: world.set_limits(reserve=5, threshold=90)).start()
        world.finish()

    world.on_wait = lower
    assert world.run() == Outcome.COMPLETED
    assert len(world.waits) == 1


def test_a_new_value_kept_for_me_stops_the_running_session(world):
    """The daily plan leaves room; a value set by hand through the limits file
    does not, and going back to the plan ends the wait."""
    world.tasks_spent(20.0, 3.5 * DAY)
    world.set_limits(keep="auto")
    world.when_running(1, lambda: world.set_limits(keep=90, keep_since=time.time()))

    def back(number):
        world.finish()
        threading.Timer(0.1, lambda: world.set_limits(
            keep="auto", keep_since=None, max_windows=9)).start()

    world.on_wait = back
    assert world.run() == Outcome.COMPLETED
    assert [reason for reason, _ in world.waits] == ["reserve"]
    assert world.waits[0][1] == pytest.approx(3.5 * DAY, abs=60), "until the reset"
    assert resumed(world.calls()[1]), "the same session goes on"


def test_a_lowered_budget_stops_the_running_session(world):
    world.set_limits(task_budget=15)

    def spend():
        world.account.week = 55.0
        time.sleep(0.2)
        world.set_limits(task_budget=4, threshold=90)

    world.when_running(1, spend)
    assert world.run() == Outcome.TASK_BUDGET


# 4. The 5-hour budget of a task


def test_a_task_stops_at_its_5_hour_budget_and_says_when_to_retry(world):
    world.when_running(1, lambda: setattr(world.account, "five", 61.0))
    assert world.run(window_budget=40, window_threshold=80) == Outcome.WINDOW_BUDGET
    entry = read_runs()["t-1"]
    assert entry["window_spent"] == 41
    assert entry["retry_at"] == pytest.approx(world.account.five_resets + 30, abs=1)
    assert world.waits == [], "it does not hold its slot until the reset"


def test_the_5_hour_budget_counts_from_0_after_the_reset(world):
    now = [NOW]
    first = Ledger("t-1", key="t", clock=lambda: now[0])
    first.start()
    first.session(True)
    first.observe(reading(five=10.0))
    first.observe(reading(five=50.0))
    first.finish()
    second = Ledger("t-2", key="t", clock=lambda: now[0])
    second.start()
    budget = Budget(90, ledger=second, window_budget=40, clock=lambda: now[0])
    assert not budget.check(reading(five=50.0))[0], "every run of the task counts"
    assert budget.stop_kind == "window_budget"
    now[0] = NOW + 2 * HOUR + 1
    assert budget.task_window_spent() == 0, "also before the first new reading"
    fresh = reading(five=5.0, five_left=7 * HOUR)
    second.observe(fresh)
    assert budget.check(fresh)[0]
    second.session(True)
    second.observe(reading(five=8.0, five_left=7 * HOUR))
    assert budget.task_window_spent() == 3


# 5. "Use what I leave unused"


@pytest.mark.parametrize("week, five, kind", [
    (30.0, 20.0, None),  # past its own budget, with released usage
    (30.0, 77.0, "window_limit"),
    (82.0, 20.0, "week_line"),  # what is kept: 7.1% of a 50% share
])
def test_leftover_does_not_go_past_the_ceilings_or_what_is_kept(week, five, kind):
    ledger = Ledger("t-1", key="t", clock=lambda: NOW)
    ledger.start()
    ledger.session(True)
    budget = Budget(90, ledger=ledger, reserve=50, task_budget=15, use_leftover=True,
                    window_threshold=80, window_margin=3, week_margin=1, hard_stop=True,
                    min_week_left=2, clock=lambda: NOW)
    ledger.observe(reading(week=0.0, five=0.0, week_left=DAY))
    ledger.observe(reading(week=week, five=five, week_left=DAY))
    assert budget.task_spent() == week > 15
    stop = budget.session_stop()
    assert (stop and stop[0]) == kind


def test_leftover_starts_no_session_above_what_is_kept():
    other = Ledger("o-1", key="o", clock=lambda: NOW)
    other.start()
    other.session(True)
    other.observe(reading(week=0.0, five=0.0, week_left=DAY))
    other.observe(reading(week=45.0, five=5.0, week_left=DAY))
    other.finish()
    ledger = Ledger("t-1", key="t", clock=lambda: NOW)
    ledger.start()
    ledger.session(True)
    budget = Budget(90, ledger=ledger, reserve=50, task_budget=15, use_leftover=True,
                    window_threshold=80, week_margin=1, min_week_left=2,
                    clock=lambda: NOW)
    below = reading(week=78.0, five=10.0, week_left=DAY)
    ledger.observe(below)
    assert budget.task_spent() == 33 > 15
    assert budget.check(below)[0], "released usage is left for it"
    above = reading(week=81.0, five=10.0, week_left=DAY)
    ledger.observe(above)
    assert not budget.check(above)[0], "the line is 82.9, less 1 to stop early"
    assert budget.stop_kind == "wait_reserve"


def test_leftover_does_not_go_past_the_tasks_own_5_hour_budget():
    ledger = Ledger("t-1", key="t", clock=lambda: NOW)
    ledger.start()
    ledger.session(True)
    budget = Budget(90, ledger=ledger, reserve=50, task_budget=15, use_leftover=True,
                    window_budget=40, clock=lambda: NOW)
    ledger.observe(reading(week=0.0, five=0.0, week_left=DAY))
    ledger.observe(reading(week=20.0, five=41.0, week_left=DAY))
    assert budget.session_stop()[0] == "window_budget"


# 6. Without a figure


def reading(week=50.0, five=20.0, week_left=0.5 * HOUR, five_left=2 * HOUR):
    return Usage(weekly_pct=week, weekly_resets=NOW + week_left, five_hour_pct=five,
                 five_hour_resets=NOW + five_left, source="test")


def test_without_a_5_hour_percentage_no_session_starts(world):
    world.account.five = None

    def appear(number):
        if number == 2:
            world.account.five = 10.0
            world.finish()

    world.on_wait = appear
    assert world.run(window_threshold=80) == Outcome.COMPLETED
    assert [reason for reason, _ in world.waits] == ["usage-endpoint"] * 2
    assert len(world.calls()) == 1


def test_the_run_ends_when_the_5_hour_percentage_stays_away(world):
    world.account.five = None
    assert world.run(window_threshold=80) == Outcome.USAGE_UNKNOWN
    assert world.calls() == []


def test_nothing_starts_anyway_above_the_ceiling(world):
    """It used to start after three waits (MAX_WINDOW_DEFERRALS)."""
    world.account.five = 90.0
    world.account.five_resets = None  # not even a time to wait for

    def drop(number):
        assert world.calls() == []
        if number == 6:
            world.account.five = 1.0
            world.account.five_resets = time.time() + 5 * HOUR
            with open(ledger_path()) as f:
                data = json.load(f)
            data["last"].pop("five_hour_pct")
            with open(ledger_path(), "w") as f:
                json.dump(data, f)
            world.finish()

    world.on_wait = drop
    assert world.run(window_threshold=80) == Outcome.COMPLETED
    assert len(world.waits) == 6


def test_a_codex_pool_without_a_5_hour_window_still_runs(monkeypatch):
    agents.set_agent("codex")
    monkeypatch.setattr(runner, "fetch_usage", lambda *a, **k: Usage(
        weekly_pct=10.0, weekly_resets=time.time() + DAY, source="test"))
    budget = Budget(90, window_threshold=80, window_budget=10, ledger=Ledger("a"))
    allowed, _, usage = runner.weekly_gate(budget, None, 120, False)
    assert allowed and budget.no_short_window
    assert window_ready(usage, 2, 80, 3)[0]


@pytest.mark.parametrize("week, five, minutes, stopped", [
    (50.0, 70.0, 11, True),
    (50.0, 70.0, 9, False),
    (80.0, 20.0, 11, True),
    (80.0, 20.0, 9, False),
    (1.0, 1.0, 11, True),  # also far from the ceilings
])
def test_an_old_reading_stops_the_session(week, five, minutes, stopped):
    now = [NOW]
    ledger = Ledger("t-1", key="t", clock=lambda: now[0])
    ledger.start()
    budget = Budget(90, ledger=ledger, window_threshold=80, window_margin=3,
                    week_margin=1, hard_stop=True, clock=lambda: now[0])
    ledger.observe(reading(week=week, five=five))
    now[0] += minutes * 60
    stop = budget.session_stop()
    assert bool(stop) == stopped
    if stopped:
        assert stop[0] == "usage_stale"


@pytest.mark.parametrize("options", [{}, {"window_threshold": 80}])
def test_without_an_answer_after_the_reset_the_session_stops(options):
    """The old figure says nothing about the new week, but nor does anything else."""
    now = [NOW]
    ledger = Ledger("t-1", key="t", clock=lambda: now[0])
    ledger.start()
    budget = Budget(90, ledger=ledger, week_margin=1, hard_stop=True,
                    clock=lambda: now[0], **options)
    ledger.observe(reading(week=50.0, five=20.0, week_left=60, five_left=60))
    now[0] += 9 * 60
    assert budget.session_stop() is None
    now[0] += 2 * 60
    assert budget.session_stop()[0] == "usage_stale"


def test_a_run_that_may_go_without_figures_is_not_stopped_for_an_old_one():
    now = [NOW]
    ledger = Ledger("t-1", key="t", clock=lambda: now[0])
    ledger.start()
    budget = Budget(90, ledger=ledger, hard_stop=True, clock=lambda: now[0])
    ledger.observe(reading())
    now[0] += 3600
    runner.weekly_gate(budget, reading(), 1e12, True)
    now[0] += 3600
    assert budget.session_stop() is None


@pytest.mark.parametrize("five", [20.0, 72.0])  # far from the ceiling and near it
def test_a_refusing_endpoint_stops_the_task_until_it_answers(world, monkeypatch, five):
    world.account.five = five
    monkeypatch.setattr("claude_nightshift.budget.STALE_SECONDS", 0.2)
    world.when_running(1, lambda: setattr(world.account, "week", None))

    def answer(number):
        world.account.week = 50.0
        world.finish()

    world.on_wait = answer
    assert world.run(window_threshold=80) == Outcome.COMPLETED
    assert [reason for reason, _ in world.waits] == ["usage-endpoint"]
    assert resumed(world.calls()[1])
    assert STALE_SECONDS == 600


# The usage is reset before its time


@pytest.fixture
def quick_confirm(monkeypatch):
    monkeypatch.setattr("claude_nightshift.ledger.CONFIRM_SECONDS", 0.2)
    monkeypatch.setattr(runner, "WAIT_USAGE_SECONDS", 0.05)


def test_a_reset_ends_the_wait_for_the_weekly_line(world, quick_confirm):
    world.tasks_spent(88.0, 3 * DAY)

    def reset(number):
        world.account.week = 1.0
        world.finish()

    world.on_wait = reset
    world.wait_seconds = 5
    began = time.time()
    assert world.run(threshold=100, keep="auto") == Outcome.COMPLETED
    assert time.time() - began < 4, "it did not wait for the plan"
    assert world.waits[0][0] == "reserve"
    assert len(world.calls()) == 1


def test_one_wrong_low_figure_does_not_start_a_task(world, quick_confirm):
    world.tasks_spent(88.0, 3 * DAY)
    world.account.week = 1.0  # what the first request of the gate gets

    def right_again(number):
        world.account.week = 88.0
        if number == 3:
            control.set_stop("seen enough", kind="interrupted")

    world.on_wait = right_again
    assert world.run(threshold=100, keep="auto") == Outcome.INTERRUPTED
    assert world.calls() == []
    assert [reason for reason, _ in world.waits][:2] == ["usage-endpoint", "reserve"]


def test_a_start_right_after_a_reset_waits_for_the_second_answer(world, quick_confirm):
    """The week was used up: without the wait the run would end with exit 3."""
    world.tasks_spent(99.0, 3 * DAY)
    world.account.week = 1.0
    world.on_wait = lambda number: world.finish()
    assert world.run(threshold=100, keep="auto") == Outcome.COMPLETED
    assert {reason for reason, _ in world.waits} == {"usage-endpoint"}


def test_after_a_reset_what_is_kept_still_stops_the_task(world, quick_confirm):
    world.tasks_spent(88.0, 3 * DAY)
    world.account.week = 1.0
    world.when_running(1, lambda: setattr(world.account, "week", 75.0))

    def stop_at_the_line(number):
        if world.calls():
            control.set_stop("seen enough", kind="interrupted")

    world.on_wait = stop_at_the_line
    # The plan keeps 28.6% now: the line is at 71.4%.
    assert world.run(threshold=100, keep="auto") == Outcome.INTERRUPTED
    assert len(world.calls()) == 1
    assert world.waits[-1][0] == "reserve"


# 7. Readings


def test_within_a_window_the_highest_reading_counts():
    ledger = Ledger("a", clock=lambda: NOW)
    ledger.start()
    ledger.observe(reading(week=50.0, five=91.0))
    lagging = reading(week=49.0, five=60.0)
    lagging.source = "stream"
    ledger.observe(lagging)
    last = ledger.last_reading()
    assert (last["weekly_pct"], last["five_hour_pct"]) == (50.0, 91.0)
    budget = Budget(90, ledger=ledger, clock=lambda: NOW)
    top = budget.highest(lagging)
    assert (top.weekly_pct, top.five_hour_pct) == (50.0, 91.0)
    ledger.observe(reading(five=2.0, five_left=6.9 * HOUR))
    assert ledger.last_reading()["five_hour_pct"] == 2.0, "a new window"


def test_a_low_week_that_resets_is_a_new_week():
    ledger = Ledger("a", clock=lambda: NOW)
    ledger.start()
    ledger.session(True)
    ledger.observe(reading(week=1.0))
    ledger.observe(reading(week=4.0))
    ledger.observe(reading(week=1.0, week_left=7 * DAY))
    assert ledger.last_reading()["weekly_pct"] == 1.0
    assert ledger.last_reading()["weekly_resets"] == NOW + 7 * DAY
    assert ledger.week()["tasks"] == 0


def test_only_one_run_asks_per_interval():
    now = [NOW]
    a, b = (Ledger(name, clock=lambda: now[0]) for name in "ab")
    a.start()
    b.start()
    assert a.claim_request(120)
    assert not b.claim_request(120), "a is asking"
    now[0] += 121
    assert b.claim_request(120), "a got no answer"
    b.observe(reading())
    now[0] += 60
    stream = reading()
    stream.source = "stream"
    b.observe(stream)
    now[0] += 61
    assert a.claim_request(120), "a reading of the stream alone may lag"


def test_a_run_that_starts_uses_what_another_one_just_read(monkeypatch):
    monkeypatch.setattr(runner, "fetch_usage", lambda *a, **k: pytest.fail("asked"))
    now = time.time()
    first, second = Ledger("a"), Ledger("b")
    first.start()
    second.start()
    first.observe(Usage(weekly_pct=30.0, weekly_resets=now + DAY, five_hour_pct=10.0,
                        five_hour_resets=now + HOUR, source="test"))
    budget = Budget(90, ledger=second, window_threshold=80)
    allowed, _, usage = runner.weekly_gate(budget, None, 120, False)
    assert allowed and usage.source == "ledger" and usage.five_hour_pct == 10.0


# 8. The start needs room, and no more than that


def test_the_start_needs_2_points_and_no_window_in_reserve():
    budget = Budget(90, max_windows=2, week_margin=1, min_week_left=2)
    assert budget.check(Usage(weekly_pct=87.0))[0]
    assert not budget.check(Usage(weekly_pct=87.5))[0]
    assert budget.stop_kind == "weekly_limit"


def test_the_5_hour_gate_keeps_the_margin():
    near = time.time() + HOUR
    assert window_ready(Usage(five_hour_pct=75.0, five_hour_resets=near), 2, 80, 3)[0]
    assert not window_ready(Usage(five_hour_pct=76.0, five_hour_resets=near), 2, 80, 3)[0]


def test_the_reserve_wait_counts_the_margin_and_the_room():
    budget = Budget(90, reserve=50, week_margin=1, min_week_left=2, clock=lambda: NOW)
    # Kept 25 (I spent less): the line is 65, tasks stop at 64 and start at 62.
    ledger = Ledger("x", key="x", clock=lambda: NOW)
    ledger.start()
    ledger.session(True)
    budget.ledger = ledger
    ledger.observe(reading(week=0.0, week_left=3.5 * DAY))
    ledger.observe(reading(week=63.0, week_left=3.5 * DAY))
    assert not budget.check(reading(week=63.0, week_left=3.5 * DAY))[0]
    assert budget.stop_kind == "wait_reserve"
    assert budget.wait_seconds == share.MAX_WAIT


# 9. The options


@pytest.mark.parametrize("args", [
    ["--window-budget", "40", "x"],  # needs --run-id
    ["--run-id", "a", "--window-budget", "0", "x"],
    ["--week-margin", "-1", "x"],
    ["--window-margin", "lots", "x"],
])
def test_the_cli_rejects(args):
    with pytest.raises(SystemExit):
        cli.main([*args, "--dry-run"])


def test_the_cli_hands_the_limits_to_the_budget(monkeypatch):
    seen = {}
    monkeypatch.setattr(cli, "install_sigint_handler", lambda: None)
    monkeypatch.setattr(cli, "run", lambda cmd, budget, **kw: seen.update(
        budget=budget, **kw) or Outcome.COMPLETED)
    threads = []
    monkeypatch.setattr(cli.threading, "Thread", lambda **kw: type(
        "T", (), {"start": lambda self: threads.append(kw["target"])})())
    assert cli.main(["-t", "90", "--hard-stop", "--week-margin", "1", "--window-margin",
                     "3", "--min-week-left", "2", "--window-threshold", "80",
                     "--window-budget", "40", "--run-id", "r", "x"]) == 0
    b = seen["budget"]
    assert (b.hard_stop, b.week_margin, b.window_margin, b.min_week_left,
            b.window_threshold, b.window_budget) == (True, 1, 3, 2, 80, 40)
    assert threads == [cli.spend_watch_thread], "one watcher, sharing the readings"
    assert read_runs()["r"]["window_budget"] == 40


def test_the_waits_are_in_the_events_file(world, tmp_path):
    path = tmp_path / "events.jsonl"
    events.set_events_file(str(path))
    world.account.five = 78.0

    def reset(number):
        world.account.five, world.account.five_resets = 0.0, time.time() + 5 * HOUR
        world.finish()

    world.on_wait = reset
    assert world.run(window_threshold=80) == Outcome.COMPLETED
    kinds = [json.loads(line)["event"] for line in path.read_text().splitlines()]
    assert kinds == ["wait", "wait-end", "session"]


# An agent that ends an interrupted session as Claude does: the result
# error_during_execution and exit code 0.


def prompt_of(call):
    return call[call.index("-p") + 1]


POLITE_AGENT = """
import signal
def on_stop(*_):
    print(json.dumps({"type": "result", "subtype": "error_during_execution",
                      "is_error": True, "session_id": "sess-1"}), flush=True)
    os._exit(0)
signal.signal(signal.SIGTERM, on_stop)
signal.signal(signal.SIGINT, on_stop)
"""


@pytest.fixture
def polite(world, tmp_path):
    imports, rest = AGENT.lstrip().split("\n", 1)
    (tmp_path / "agent.py").write_text(imports + POLITE_AGENT + rest)
    return world


def test_an_outside_signal_to_a_real_process(polite):
    def interrupt():
        polite.when_running(2, polite.finish)
        control.get_current_process().send_signal(signal.SIGINT)

    # The agent's handlers are in place once it has recorded its call.
    polite.when_running(1, interrupt)
    assert polite.run() == Outcome.COMPLETED
    first, second = polite.calls()
    assert not resumed(first) and resumed(second)
    assert prompt_of(second).startswith(INTERRUPTED_PROMPT)


def test_with_that_result_stop_and_pause_end_the_run(polite):
    """Both are a SIGINT to nightshift."""
    before = signal.getsignal(signal.SIGINT)
    cli.install_sigint_handler()
    agent = []

    def stop():
        agent.append(control.get_current_process())
        signal.pthread_kill(threading.main_thread().ident, signal.SIGINT)

    try:
        polite.when_running(1, stop)
        with pytest.raises(SystemExit) as stopped:
            polite.run()
    finally:
        signal.signal(signal.SIGINT, before)
    agent[0].stdout.close()  # the real nightshift is gone by now
    assert agent[0].returncode == 0, "it ended with the result, not by the signal"
    assert stopped.value.code == Outcome.INTERRUPTED
    assert len(polite.calls()) == 1


def test_with_that_result_the_weekly_ceiling_ends_the_run(polite):
    polite.when_running(1, lambda: setattr(polite.account, "week", 89.0))
    assert polite.run() == Outcome.WEEKLY_LIMIT
    assert len(polite.calls()) == 1


def test_with_that_result_the_5_hour_ceiling_waits_and_goes_on(polite):
    polite.when_running(1, lambda: setattr(polite.account, "five", 77.0))

    def reset(number):
        polite.account.five = 0.0
        polite.account.five_resets = time.time() + 5 * HOUR
        polite.finish()

    polite.on_wait = reset
    assert polite.run(window_threshold=80) == Outcome.COMPLETED
    assert [reason for reason, _ in polite.waits] == ["window-limit"]
    second = polite.calls()[1]
    assert resumed(second)
    assert prompt_of(second) == "continue" + status_instruction()


def test_with_that_result_a_spent_budget_ends_the_run(polite):
    polite.when_running(1, lambda: setattr(polite.account, "five", 31.0))
    assert polite.run(window_budget=10) == Outcome.WINDOW_BUDGET
    assert len(polite.calls()) == 1
