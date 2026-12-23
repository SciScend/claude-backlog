"""--keep: the daily plan of the week, or a value the user set for this week
(share.py, and the gate in budget.py)."""

import json
import os

import pytest

from claude_nightshift import cli, share
from claude_nightshift.budget import Budget
from claude_nightshift.cli import main
from claude_nightshift.ledger import Ledger
from claude_nightshift.share import Keep
from claude_nightshift.usage import Usage

HOUR = 3600
DAY = 24 * HOUR
RESETS = 1_800_000_000.0
START = RESETS - 7 * DAY  # of the week
PLAN = [85.714, 71.429, 57.143, 42.857, 28.571, 14.286, 10.0]
AUTO = Keep()


def usage(pct, resets=RESETS):
    return Usage(weekly_pct=pct, weekly_resets=resets, five_hour_pct=0.0, source="test")


def gate(now, ledger=None, **options):
    options.setdefault("keep", "auto")
    return Budget(100, week_margin=1, min_week_left=2, ledger=ledger,
                  clock=lambda: now, **options)


# 1. The plan


@pytest.mark.parametrize("day, kept", list(enumerate(PLAN)))
def test_what_the_plan_keeps_on_each_day(day, kept):
    middle = START + (day + 0.5) * DAY
    assert AUTO.kept(RESETS, middle) == pytest.approx(kept, abs=0.001)
    assert AUTO.mode(RESETS, middle) == "auto"


@pytest.mark.parametrize("day", range(1, 7))
def test_the_plan_steps_when_a_day_begins(day):
    at = START + day * DAY
    assert AUTO.kept(RESETS, at - 1) == pytest.approx(PLAN[day - 1], abs=0.001)
    assert AUTO.kept(RESETS, at) == pytest.approx(PLAN[day], abs=0.001)
    assert AUTO.next_change(RESETS, at - 1) == at


def test_nothing_is_kept_in_the_last_10_hours():
    at = RESETS - 10 * HOUR
    assert AUTO.kept(RESETS, at - 1) == 10
    assert AUTO.next_change(RESETS, at - 1) == at
    assert AUTO.kept(RESETS, at) == AUTO.kept(RESETS, RESETS - 1) == 0
    assert AUTO.next_change(RESETS, at) == RESETS


@pytest.mark.parametrize("resets", [RESETS, RESETS + 7 * DAY, RESETS + 7 * DAY + 5, None, 0])
def test_after_the_reset_and_when_it_is_not_known_it_is_the_first_day(resets):
    assert AUTO.kept(resets, RESETS) == pytest.approx(PLAN[0], abs=0.001)


def test_who_used_the_week_does_not_change_what_is_kept():
    now = START + 3.5 * DAY
    all_mine = share.compute_keep(50, RESETS, now, AUTO, 100, tasks_spent=0)
    none_mine = share.compute_keep(50, RESETS, now, AUTO, 100, tasks_spent=50)
    more = share.compute_keep(90, RESETS, now, AUTO, 100, tasks_spent=0)
    assert all_mine.mine == 50 and none_mine.mine == 0
    assert all_mine.kept == none_mine.kept == more.kept == pytest.approx(42.857, abs=0.001)
    assert all_mine.ceiling == none_mine.ceiling == pytest.approx(57.143, abs=0.001)


# 2. Set by the user


@pytest.mark.parametrize("value", [90.0, 12.5, 0.0])
def test_a_value_set_by_hand_stays_until_the_reset(value):
    keep = Keep(value, START + 2.2 * DAY)
    for now in (START + 2.2 * DAY, START + 6.5 * DAY, RESETS - 9 * HOUR, RESETS - 1):
        assert (keep.mode(RESETS, now), keep.kept(RESETS, now)) == ("manual", value)
        assert keep.next_change(RESETS, now) == RESETS


@pytest.mark.parametrize("resets", [
    RESETS,  # the reading is still of the week before
    RESETS + 7 * DAY,
])
def test_the_plan_is_back_after_the_reset(resets):
    keep = Keep(20.0, START + 2 * DAY)
    assert keep.mode(resets, RESETS + 1) == "auto"
    assert keep.kept(resets, RESETS + 1) == pytest.approx(PLAN[0], abs=0.001)


def test_the_plan_is_back_when_the_week_is_reset_early():
    now = START + 3 * DAY
    assert Keep(20.0, now - HOUR).mode(now + 7 * DAY - 60, now) == "auto"


def test_a_value_set_while_the_reset_is_not_known():
    keep = Keep(20.0, START + 2 * DAY)
    assert keep.mode(None, START + 3 * DAY) == "manual"
    assert keep.mode(RESETS, START + 3 * DAY) == "manual"
    assert keep.mode(None, START + 9.1 * DAY) == "auto"


def test_without_the_time_it_was_set_it_holds_every_week():
    assert Keep(20.0).kept(RESETS + 7 * DAY, RESETS + 1) == 20


# 3. The gate


def test_tasks_stop_at_the_line_of_the_day():
    now = START + 3.5 * DAY  # kept 42.9: the line is 57.1, less 1, and 2 to start
    assert gate(now).check(usage(54.1))[0]
    b = gate(now)
    allowed, reason = b.check(usage(54.2))
    assert not allowed and b.stop_kind == "wait_reserve"
    assert "42.9% is kept for you, by the daily plan" in reason


@pytest.mark.parametrize("pct, until", [
    (54.2, START + 4 * DAY),  # the next day is enough
    (69.0, START + 5 * DAY),  # the next day's line, 71.4, is not
    (90.0, RESETS - 10 * HOUR),
])
def test_a_task_stopped_by_the_plan_waits_until_there_is_room(pct, until):
    now = START + 3.5 * DAY
    b = gate(now)
    assert not b.check(usage(pct))[0]
    assert b.wait_seconds == pytest.approx(until - now)
    then = gate(now + b.wait_seconds)
    assert then.check(usage(pct))[0]


def test_a_task_stopped_by_a_value_set_by_hand_waits_until_the_reset():
    now = START + 3.5 * DAY
    b = gate(now, keep=60.0, keep_since=now - HOUR)
    allowed, reason = b.check(usage(50))
    assert not allowed and b.stop_kind == "wait_reserve"
    assert "60.0% is kept for you, as you set it" in reason
    assert b.wait_seconds == RESETS - now


def test_when_the_reset_is_not_known_the_gate_looks_again_in_an_hour():
    b = gate(START + 3 * DAY)
    assert not b.check(usage(30, resets=None))[0]
    assert b.wait_seconds == share.MAX_WAIT


def test_a_used_up_week_ends_the_run():
    b = gate(START + 3.5 * DAY)
    assert not b.check(usage(97.5))[0]
    assert b.stop_kind == "weekly_limit"


def test_keep_wins_over_the_reserve():
    b = gate(START + 6.5 * DAY, reserve=50)
    b.check(usage(50))
    assert (b.shares.mode, b.shares.kept) == ("auto", 10)


@pytest.mark.parametrize("use_leftover", [True, False])
def test_a_task_past_its_budget_goes_on_below_the_line(use_leftover):
    now = START + 3.5 * DAY
    ledger = Ledger("t-1", key="t", clock=lambda: now)
    ledger.start()
    ledger.session(True)
    b = gate(now, ledger, task_budget=15, use_leftover=use_leftover, hard_stop=True)
    ledger.observe(usage(0.0))
    ledger.observe(usage(30.0))
    assert b.task_spent() == 30
    stop = b.session_stop()
    if use_leftover:
        assert stop is None and b.check(usage(30.0))[0]
        assert b.shares.leftover == pytest.approx(27.143, abs=0.001)
        ledger.observe(usage(56.5))
        assert b.session_stop()[0] == "week_line"
        assert not b.check(usage(56.5))[0] and b.stop_kind == "wait_reserve"
    else:
        assert stop[0] == "task_budget"


def test_the_limits_file_sets_it_and_goes_back(tmp_path):
    limits, now = tmp_path / "limits.json", START + 3.5 * DAY
    b = gate(now, limits_file=str(limits))
    stamps = iter(range(1, 10))

    def write(**values):
        limits.write_text(json.dumps(values))
        os.utime(limits, (now + next(stamps),) * 2)
        b.reload_limits()
        b.check(usage(20))
        return b.shares.mode, b.shares.kept

    assert write(keep=30, keep_since=now - 5) == ("manual", 30)
    assert write(keep=0, keep_since=now - 4) == ("manual", 0)
    assert write(keep="auto", keep_since=None) == ("auto", pytest.approx(42.857, abs=0.001))
    assert write(keep=None, reserve=70) == ("reserve", pytest.approx(35))


# 4. The options


def test_usage_json_says_what_is_kept_and_why(monkeypatch, capsys):
    import time
    resets = time.time() + 3.5 * DAY
    monkeypatch.setattr(cli, "fetch_usage", lambda attempts=3: usage(20.0, resets))
    assert main(["--usage-json", "-t", "100", "--keep", "auto"]) == 0
    shares = json.loads(capsys.readouterr().out)["shares"]
    assert (shares["mode"], shares["kept"], shares["ceiling"]) == ("auto", 42.86, 57.14)
    assert shares["changes_at"] == pytest.approx(resets - 3 * DAY, abs=0.01)
    assert main(["--usage-json", "-t", "100", "--keep", "0",
                 "--keep-since", str(time.time())]) == 0
    shares = json.loads(capsys.readouterr().out)["shares"]
    assert (shares["mode"], shares["kept"], shares["ceiling"]) == ("manual", 0, 100)
    assert main(["--usage-json", "-t", "100", "--keep", "30",
                 "--keep-since", str(resets - 8 * DAY)]) == 0
    assert json.loads(capsys.readouterr().out)["shares"]["mode"] == "auto"


@pytest.mark.parametrize("value", ["101", "-1", "some"])
def test_the_cli_rejects(value):
    with pytest.raises(SystemExit):
        main(["--keep", value, "x"])
