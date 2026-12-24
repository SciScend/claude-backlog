"""Which limit refused a session: only the 5-hour one is worth waiting for."""

import json
import sys
import time

import pytest

from claude_nightshift import control, runner
from claude_nightshift.budget import FIVE_HOURS, Budget
from claude_nightshift.ledger import Ledger, read_runs
from claude_nightshift.runner import RESET_GRACE_SECONDS, Outcome, run
from claude_nightshift.session import classify, run_session
from claude_nightshift.usage import Usage

HOUR = 3600
DAY = 24 * HOUR
NOW = 1_800_000_000.0


def refused(kind, resets, weekly=0.4, five=0.1, **more):
    """What Claude Code prints when a limit refuses the session at once."""
    info = {"status": "rejected", "unifiedWindows": {
        "five_hour": {"utilization": five}, "seven_day": {"utilization": weekly}}, **more}
    if kind:
        info["rateLimitType"] = kind
    if resets:
        info["resetsAt"] = resets
    return [
        {"type": "system", "subtype": "init", "session_id": "s-1"},
        {"type": "rate_limit_event", "session_id": "s-1", "rate_limit_info": info},
        {"type": "assistant", "error": "rate_limit", "message": {
            "model": "<synthetic>", "content": [{"type": "text", "text": "You've hit it"}]}},
        {"type": "result", "subtype": "success", "is_error": True, "session_id": "s-1"}]


DONE = [{"type": "system", "subtype": "init", "session_id": "s-1"},
        {"type": "result", "subtype": "success", "is_error": False, "session_id": "s-1"}]


def printing(events):
    lines = "\n".join(json.dumps(e) for e in events) + "\n"
    return [sys.executable, "-c", f"import sys; sys.stdout.write({lines!r})"]


class World:
    """Sessions that print what they are told to, on a false clock that only the
    waits move."""

    def __init__(self, monkeypatch):
        self.now = NOW
        self.waits = []
        self.sessions = 0
        self.script = lambda: DONE
        monkeypatch.setattr(time, "time", lambda: self.now)
        monkeypatch.setattr(control, "interruptible_sleep", self.sleep)
        monkeypatch.setattr(runner, "fetch_usage", lambda *a, **k: self.usage())
        monkeypatch.setattr(runner, "run_session", self.session)
        self.weekly, self.week_resets = 40.0, NOW + 3 * DAY

    def sleep(self, seconds):
        self.waits.append(seconds)
        self.now += seconds
        return False

    def usage(self):
        window = self.now - self.now % FIVE_HOURS + FIVE_HOURS
        return Usage(weekly_pct=self.weekly, weekly_resets=self.week_resets,
                     five_hour_pct=10.0, five_hour_resets=window, source="test")

    def session(self, cmd, structured=True, ledger=None):
        self.sessions += 1
        assert self.sessions < 30, "it starts session after session"
        return run_session(printing(self.script()), ledger=ledger)


@pytest.fixture
def world(monkeypatch):
    return World(monkeypatch)


def budget_with_ledger(**options):
    ledger = Ledger("t-1", key="t")
    ledger.start()
    return Budget(100, ledger=ledger, **options)


@pytest.mark.parametrize("kind", ["seven_day_opus", "seven_day_sonnet",
                                  "seven_day_overage_included"])
def test_the_weekly_limit_of_one_model_ends_the_run_with_a_rest(world, kind):
    resets = NOW + 3 * DAY
    world.script = lambda: refused(kind, resets) if world.now < resets else DONE
    budget = budget_with_ledger(max_windows=6)
    assert run(["claude", "-p", "x"], budget) == Outcome.TASK_BUDGET
    assert (world.sessions, world.waits) == (1, [])
    assert read_runs()["t-1"]["retry_at"] == resets + RESET_GRACE_SECONDS
    assert budget.windows_used == 0, "the 5-hour window is not over"
    assert budget.windows.window and not budget.windows.window["settled"]


def test_without_a_ledger_it_ends_the_run_too(world, caplog):
    world.script = lambda: refused("seven_day_opus", NOW + DAY)
    assert run(["claude", "-p", "x"], Budget(100)) == Outcome.TASK_BUDGET
    assert world.sessions == 1
    assert "weekly limit of this model" in caplog.text


def test_a_limit_of_one_model_without_a_reset_time_gives_none(world):
    world.script = lambda: refused("seven_day_opus", None)
    assert run(["claude", "-p", "x"], budget_with_ledger()) == Outcome.TASK_BUDGET
    assert read_runs()["t-1"]["retry_at"] is None


def test_the_limit_of_the_whole_week_ends_the_run(world):
    """Also when the usage does not say 100% yet."""
    world.script = lambda: refused("seven_day", NOW + 3 * DAY, weekly=0.99)
    assert run(["claude", "-p", "x"], budget_with_ledger()) == Outcome.WEEKLY_LIMIT
    assert (world.sessions, world.waits) == (1, [])


def test_with_a_next_threshold_the_whole_week_is_waited_out(world):
    resets = world.week_resets
    world.script = lambda: refused("seven_day", resets) if world.now < resets else DONE

    def usage():
        later = world.now >= resets
        return Usage(weekly_pct=0.0 if later else 99.0,
                     weekly_resets=resets + (7 * DAY if later else 0), source="test")

    world.usage = usage
    budget = Budget(100, week_of=NOW, next_threshold=50)
    assert run(["claude", "-p", "x"], budget) == Outcome.COMPLETED
    assert world.waits == [3 * DAY + RESET_GRACE_SECONDS]
    assert world.sessions == 2


@pytest.mark.parametrize("kind", ["five_hour", "overage", None])
def test_the_5_hour_limit_is_waited_out_as_before(world, kind):
    resets = NOW + HOUR
    windows = {"five_hour": {"utilization": 1.0, "resetsAt": resets}}
    world.script = lambda: (refused(kind, resets, unifiedWindows=windows)
                            if world.now < resets else DONE)
    assert run(["claude", "-p", "x"], budget_with_ledger()) == Outcome.COMPLETED
    assert world.waits == [HOUR + RESET_GRACE_SECONDS]


def test_a_weekly_limit_that_has_reset_meanwhile_is_no_reason_to_rest(world):
    world.script = lambda: DONE if world.sessions > 1 else refused("seven_day_opus", NOW - 1)
    assert run(["claude", "-p", "x"], budget_with_ledger()) == Outcome.COMPLETED


def test_a_refusal_counts_without_the_figures_of_the_windows():
    session = run_session(printing([
        {"type": "rate_limit_event", "rate_limit_info": {
            "status": "rejected", "rateLimitType": "seven_day_opus",
            "resetsAt": "2027-01-20T10:00:00Z"}}, DONE[1]]))
    assert classify(session) == "limit"
    assert session.refused_type == "seven_day_opus"
    assert session.refused_resets == 1_800_439_200


def test_the_reset_time_can_come_with_the_window():
    event = {"rate_limit_info": {"status": "rejected", "rateLimitType": "seven_day_opus",
                                 "unifiedWindows": {"seven_day_opus": {"resetsAt": 5}}}}
    from claude_nightshift.session import refused_limit
    assert refused_limit(event) == ("seven_day_opus", 5.0)
