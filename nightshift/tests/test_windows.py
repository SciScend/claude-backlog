"""How many 5-hour windows a task has used (-w, --windows-used)."""

import json
import os

import pytest

from claude_nightshift import cli, control, runner
from claude_nightshift.budget import Budget
from claude_nightshift.ledger import Ledger, read_runs
from claude_nightshift.runner import Outcome, run
from claude_nightshift.session import SessionResult
from claude_nightshift.usage import Usage
from claude_nightshift.windows import FIVE_HOURS, WindowCount

HOUR = 3600
NOW = 1_800_000_000.0
RESET = NOW + FIVE_HOURS  # of the first window


class Clock:
    now = NOW

    def __call__(self):
        return self.now


@pytest.fixture
def clock():
    return Clock()


def count(clock, used=0, state=None, allowed=77.0):
    return WindowCount(used, state, allowed=lambda: allowed, clock=clock)


def work(c, clock, start, end, hours, resets=RESET):
    """A session that saw the usage rise from ``start`` to ``end``."""
    c.enter(start, resets)
    clock.now += hours * HOUR
    c.look(end, resets)
    c.leave()


# 1. A fair part of a window


@pytest.mark.parametrize(("entered", "used"), [
    (0, 1), (38, 1), (38.5, 1), (39, 0), (70, 0)])
def test_a_window_entered_with_less_than_half_left_does_not_count(clock, entered, used):
    """Half of the 77 points a ceiling of 80 allows, less the margin of 3."""
    c = count(clock)
    work(c, clock, entered, 77, 1)
    c.over(at_limit=True)
    assert c.used == used


def test_a_window_is_judged_once(clock):
    c = count(clock)
    work(c, clock, 0, 77, 1)
    c.over(at_limit=True)
    work(c, clock, 77, 90, 1)  # the ceiling was raised: the same window
    c.over(at_limit=True)
    c.turn(RESET + FIVE_HOURS)
    assert c.used == 1


def test_usage_that_rose_between_the_sessions_is_not_the_tasks_part(clock):
    c = count(clock)
    work(c, clock, 0, 10, 0.5)
    work(c, clock, 60, 77, 0.5)  # I used the rest meanwhile
    c.over(at_limit=True)
    assert c.used == 0


def test_a_slow_task_uses_up_its_windows_by_time(clock):
    c = count(clock)
    c.enter(0, RESET)
    for window in range(1, 4):
        clock.now += FIVE_HOURS
        c.look(1, RESET + window * FIVE_HOURS)
        assert c.used == window


def test_a_session_from_shortly_before_the_reset_is_not_charged(clock):
    c = count(clock)
    clock.now = RESET - 20 * 60
    c.enter(0, RESET)
    clock.now = RESET + 60
    c.look(2, RESET + FIVE_HOURS)
    assert c.used == 0
    clock.now = RESET + 4 * HOUR
    c.look(77, RESET + FIVE_HOURS)
    c.leave()
    c.over(at_limit=True)
    assert c.used == 1


def test_small_parts_add_up_so_the_task_stops_some_time(clock):
    c = count(clock)
    for number in range(1, 21):
        work(c, clock, 76, 77, 0.01, resets=clock.now + HOUR)  # as good as nothing
        c.over(at_limit=True)
        clock.now += 2 * HOUR
        assert c.used == number // 10


def test_an_unknown_figure_counts_a_window_that_ended_on_a_limit(clock):
    c = count(clock)
    c.enter(None, None)
    clock.now += HOUR
    c.leave()
    c.over(at_limit=True)
    assert c.used == 1


# 2. Several runs of one task


def test_a_pause_in_a_window_neither_loses_nor_doubles_it(clock):
    first = count(clock)
    work(first, clock, 0, 60, 2)
    assert first.used == 0, "the window is not over yet"
    second = count(clock, 0, first.state())
    work(second, clock, 60, 77, 0.5)
    second.over(at_limit=True)
    assert second.used == second.counted == 1


def test_a_window_left_by_a_pause_counts_when_the_task_goes_on_later(clock):
    for part, used in ((60, 3), (20, 2)):
        clock.now = NOW
        first = count(clock, 1)
        work(first, clock, 0, part, 0.5)
        clock.now = RESET + HOUR
        second = count(clock, 2, first.state())
        second.turn(RESET + 2 * FIVE_HOURS)
        assert second.used == used


def test_a_window_spent_by_me_during_a_pause_is_not_charged(clock):
    first = count(clock)
    work(first, clock, 0, 20, 0.5)
    second = count(clock, 0, first.state())
    second.turn(RESET)
    second.over()  # the gate finds no room
    assert second.used == 0


def test_the_ledger_hands_the_unfinished_window_on(clock):
    def budget(run_id, key="t", **options):
        return Budget(90, ledger=Ledger(run_id, key=key, clock=clock), clock=clock,
                      max_windows=3, **options)

    first = budget("t-1")
    first.session_begins(Usage(weekly_pct=1, five_hour_pct=0.0, five_hour_resets=RESET))
    clock.now += HOUR
    first.look_at_window(Usage(five_hour_pct=60.0, five_hour_resets=RESET))
    first.session_ended()
    clock.now = RESET + HOUR
    later = Usage(weekly_pct=5, five_hour_pct=0.0, five_hour_resets=RESET + 2 * FIVE_HOURS)
    goes_on = budget("t-2", windows_used=2)
    allowed, why = goes_on.check(later)
    assert not allowed and "3 of 3" in why and goes_on.stop_kind == "run_budget"
    assert read_runs()["t-2"]["windows"] == 1, "what this run counted"
    for fresh in (budget("t-3"), budget("u-1", key="u", windows_used=2)):
        assert fresh.check(later)[0], "a new count, or another task"


def test_a_pool_without_a_window_counts_session_time(clock):
    first = count(clock)
    first.session_time(FIVE_HOURS + 2 * HOUR)
    assert first.used == 1
    second = count(clock, 1, first.state())
    assert second.time_used(3 * HOUR) == 2 * FIVE_HOURS
    second.session_time(3 * HOUR)
    assert second.counted == 1


# 3. The run


def gate(five=0.0, resets_in=FIVE_HOURS, weekly=20.0):
    import time
    return Usage(weekly_pct=weekly, weekly_resets=time.time() + 90 * HOUR,
                 five_hour_pct=five, five_hour_resets=time.time() + resets_in,
                 source="test")


@pytest.fixture
def world(monkeypatch):
    """Sessions that each take their part of a window: (hours, ends how)."""
    class World:
        sleeps, commands, gates, sessions = [], [], [], []

    w = World()
    w.sleeps, w.commands, w.gates, w.sessions = [], [], [], []
    monkeypatch.setattr(control, "interruptible_sleep",
                        lambda secs: w.sleeps.append(secs) or False)
    monkeypatch.setattr(runner, "fetch_usage",
                        lambda *a, **k: w.gates.pop(0) if w.gates else gate())

    def session(cmd, structured=True, ledger=None):
        w.commands.append(cmd)
        hours, end = w.sessions.pop(0)
        s = SessionResult()
        s.session_id, s.duration, s.returncode = "s-1", hours * HOUR, 1
        if end == "ceiling":
            control.set_stop("the ceiling", kind="window_limit")
        elif end == "limit":
            s.limit_seen = True
            s.output_text = "You've hit your session limit"
        elif end == "done":
            s.returncode, s.result = 0, {"subtype": "success", "is_error": False}
        elif end == "sigint":
            raise SystemExit(130)
        return s

    monkeypatch.setattr(runner, "run_session", session)
    return w


def test_two_windows_are_worked_through_and_then_the_run_ends(world):
    world.sessions = [(3, "ceiling"), (3, "ceiling"), (3, "done")]
    budget = Budget(90, max_windows=2, window_threshold=80, window_margin=3)
    # The second gate reads the next window.
    world.gates = [gate(resets_in=HOUR), gate(resets_in=6 * HOUR)]
    assert run(["claude", "-p", "x"], budget) == Outcome.RUN_BUDGET
    assert len(world.commands) == 2 and "--resume" in world.commands[1]
    assert budget.windows_used == 2


def test_the_last_window_ends_the_run_without_a_wait(world):
    world.sessions = [(3, "limit")]
    budget = Budget(90, max_windows=1)
    assert run(["claude", "-p", "x"], budget) == Outcome.RUN_BUDGET
    assert world.sleeps == []


def test_waits_that_the_windows_bound_are_no_retries(world):
    world.sessions = [(3, "limit")] * 12 + [(1, "done")]
    world.gates = [gate(resets_in=i * 5 * HOUR + HOUR) for i in range(13)]
    budget = Budget(90, max_windows=20)
    assert run(["claude", "-p", "x"], budget, max_retries=10,
               compress_after=1000) == Outcome.COMPLETED
    assert all("--resume" in c for c in world.commands[1:])
    world.sessions = [(3, "limit")] * 12
    assert run(["claude", "-p", "x"], Budget(90), max_retries=10) == Outcome.FAILED


def test_an_interrupted_run_keeps_its_window(world):
    world.sessions = [(3, "sigint")]
    ledger = Ledger("t-1", key="t")
    with pytest.raises(SystemExit):
        run(["claude", "-p", "x"], Budget(90, max_windows=2, ledger=ledger))
    state = Ledger("t-2", key="t").last_windows()
    assert state["window"] and not state["window"]["settled"]


def test_a_changed_number_reaches_the_run(tmp_path):
    path = tmp_path / "limits.json"

    def write(number, stamp):
        path.write_text(json.dumps({"max_windows": number}))
        os.utime(path, (stamp, stamp))

    write(3, 1000)
    budget = Budget(90, max_windows=2, windows_used=2, limits_file=str(path))
    assert budget.session_stop()[0] == "run_budget"
    budget.reload_limits()
    assert budget.session_stop() is None
    write(2, 2000)
    budget.reload_limits()
    assert not budget.check(gate())[0]


# 4. The options


@pytest.mark.parametrize("args", [
    ["--windows-used", "1", "x"],
    ["--run-id", "a", "--windows-used", "1", "x"],
    ["--run-id", "a", "-w", "auto", "--windows-used", "1", "x"],
    ["--run-id", "a", "-w", "2", "--windows-used", "-1", "x"],
])
def test_windows_used_needs_a_count_to_go_on_with(args):
    with pytest.raises(SystemExit):
        cli.main(args)


def test_the_cli_passes_the_windows_used(monkeypatch):
    monkeypatch.setattr(cli, "install_sigint_handler", lambda: None)
    seen = []
    monkeypatch.setattr(cli, "run", lambda cmd, budget, **kw: seen.append(
        (budget.windows_used, budget.max_windows)) or Outcome.COMPLETED)
    assert cli.main(["--run-id", "a", "-w", "6", "--windows-used", "2", "x"]) == 0
    assert seen == [(2, 6)]
