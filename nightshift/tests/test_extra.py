"""May one more task start near the end of a 5-hour window (extra.py)?"""

import json
import time

import pytest

from claude_nightshift import cli
from claude_nightshift.extra import figures, measured_rate
from claude_nightshift.ledger import Ledger, ledger_path
from claude_nightshift.usage import Usage

NOW = 1_800_000_000.0
MINUTE = 60
HOUR = 3600


def rising(rate, now=NOW, pct=50.0):
    """Readings every 2 minutes of the last half hour, up to ``pct``."""
    return [[now - m * MINUTE, pct - rate * m] for m in range(30, -1, -2)]


def ask(pct, left, rate, *, ceiling=80.0, margin=3.0, week=40.0, week_left=10 * HOUR,
        age=60, **more):
    resets = NOW + left * MINUTE
    usage = Usage(weekly_pct=week, weekly_resets=resets + week_left,
                  five_hour_pct=pct, five_hour_resets=resets, source="test")
    given = {"readings": rising(rate), "busy_since": NOW - 2 * HOUR,
             "ceiling": ceiling, "margin": margin, "week_stop": 99.0, "window_cost": 8.0}
    return figures(usage, NOW - age, NOW, **{**given, **more})


# Two windows of 8% follow this one: 77% of them is 12.3% of the week. With 40%
# used of 99% the week is loose.


@pytest.mark.parametrize("pct, left, rate, spare, code", [
    (58, 40, 1.2, -29, "no-spare"),
    (30, 40, 1.2, -1, "no-spare"),
    (10, 40, 1.2, 19, None),
    (30, 40, 0.5, 27, None),
    (10, 90, 0.5, 22, "too-early"),
    (10, 9, 0.5, 62.5, "too-late"),
    (10, 45, 0.5, 44.5, None),
    (10, 10, 0.5, 62, None),
    (47, 40, 0.5, 10, None),
])
def test_the_rule_in_a_loose_week(pct, left, rate, spare, code):
    found = ask(pct, left, rate)
    assert found["spare"] == pytest.approx(spare)
    assert found["rate"] == pytest.approx(rate) and found["rate_measured"]
    assert found["minutes_left"] == left and found["loose"] is True
    assert (found["allowed"], found["code"]) == (code is None, code)
    assert (found["allowed_any_week"], found["code_any_week"]) == (code is None, code)


def test_a_week_that_is_not_loose():
    # 8 windows after this one use 8 x 8 x 0.77 = 49.3; 99 - 50 is less.
    found = ask(10, 40, 1.2, week=50.0, week_left=40 * HOUR)
    assert (found["loose"], found["allowed"], found["code"]) == (False, False, "not-loose")
    assert found["allowed_any_week"] and found["code_any_week"] is None
    assert ask(10, 40, 1.2, week=49.0, week_left=40 * HOUR)["allowed"]
    # Spare comes first in the rule.
    assert ask(58, 40, 1.2, week=50.0, week_left=40 * HOUR)["code"] == "no-spare"


def test_the_windows_after_this_one_are_a_fraction_and_never_negative():
    # A quarter of a window needs 1.5 points of the week.
    assert ask(10, 40, 1.2, week=97.4, week_left=1.25 * HOUR)["loose"] is True
    assert ask(10, 40, 1.2, week=97.6, week_left=1.25 * HOUR)["loose"] is False
    assert ask(10, 40, 1.2, week=98.9, week_left=-1 * HOUR)["loose"] is True


def test_a_week_that_is_not_known_is_not_loose():
    usage = Usage(five_hour_pct=10.0, five_hour_resets=NOW + 40 * MINUTE, source="stream")
    found = figures(usage, NOW, NOW, readings=[], busy_since=None, ceiling=80, margin=3,
                    week_stop=None, window_cost=8.0)
    assert (found["loose"], found["code"]) == (None, "not-loose")
    assert found["allowed_any_week"]


def test_an_old_reading():
    assert ask(10, 40, 1.2, age=299)["allowed"]
    found = ask(10, 40, 1.2, age=300)
    assert (found["allowed"], found["code"]) == (False, "old-reading")
    assert found["code_any_week"] == "old-reading"


def test_a_ceiling_of_100_has_no_margin():
    found = ask(30, 40, 1.2, ceiling=100.0)
    assert found["spare"] == pytest.approx(100 - 30 - 48) and found["allowed"]


@pytest.mark.parametrize("pct, resets", [(None, None), (None, NOW + 2400), (10.0, None),
                                         (10.0, NOW - 1)])
def test_without_a_5_hour_window(pct, resets):
    usage = Usage(weekly_pct=40.0, weekly_resets=NOW + 86400, five_hour_pct=pct,
                  five_hour_resets=resets, source="test")
    found = figures(usage, NOW, NOW, readings=[], busy_since=None, ceiling=80, margin=3,
                    week_stop=99.0, window_cost=8.0)
    assert (found["allowed"], found["code"]) == (False, "no-window")
    assert found["code_any_week"] == "no-window" and found["spare"] is None


# --- the rate -------------------------------------------------------------------------


def test_the_rate_is_the_rise_over_the_last_20_minutes():
    assert measured_rate(rising(0.5), NOW - HOUR) == pytest.approx(0.5)
    # Between the readings before and after the start it is taken as even.
    readings = [[NOW - 30 * MINUTE, 10.0], [NOW - 10 * MINUTE, 20.0], [NOW, 24.0]]
    assert measured_rate(readings, NOW - HOUR) == pytest.approx(9 / 20)
    flat = [[NOW - 20 * MINUTE, 10.0], [NOW, 10.0]]
    assert measured_rate(flat, NOW - HOUR) == 0


def test_no_rate_until_a_task_has_worked_for_20_minutes():
    assert measured_rate(rising(0.5), NOW - 19 * MINUTE) is None
    assert measured_rate(rising(0.5), None) is None
    assert measured_rate(rising(0.5)[-5:], NOW - HOUR) is None
    assert measured_rate([], NOW - HOUR) is None
    found = ask(10, 40, 0.5, busy_since=NOW - 19 * MINUTE)
    assert found["rate"] == 1.2 and not found["rate_measured"]


class Clock:
    def __init__(self, now=NOW):
        self.now = now

    def __call__(self):
        return self.now


def observe(ledger, pct, resets):
    ledger.observe(Usage(weekly_pct=20.0, weekly_resets=NOW + 5 * 86400,
                         five_hour_pct=pct, five_hour_resets=resets, source="test"))


def rate_of(ledger):
    return measured_rate(*ledger.window_readings())


def test_the_ledger_keeps_the_readings_the_rate_needs():
    clock, resets = Clock(), NOW + 4 * HOUR
    a = Ledger("a", clock=clock)
    a.session(True)
    for minute in range(0, 181, 2):
        clock.now = NOW + minute * MINUTE
        observe(a, 10 + minute // 10, resets)
        observe(a, 5, resets)  # one source lags: the highest counts
    readings, busy_since = a.window_readings()
    assert busy_since == NOW
    assert readings[0][0] <= clock.now - 20 * MINUTE < readings[1][0]
    assert len(readings) <= 8
    assert rate_of(a) == pytest.approx(0.1, abs=0.05)


def test_the_readings_of_the_old_window_do_not_count():
    clock = Clock()
    a = Ledger("a", clock=clock)
    a.session(True)
    for minute in range(0, 61, 5):
        clock.now = NOW + minute * MINUTE
        observe(a, 10 + minute, NOW + 62 * MINUTE)
    assert rate_of(a) == pytest.approx(1)
    clock.now = NOW + 70 * MINUTE
    observe(a, 2, NOW + 362 * MINUTE)
    assert a.window_readings()[0] == [[clock.now, 2]]
    assert rate_of(a) is None
    clock.now += 20 * MINUTE
    observe(a, 12, NOW + 362 * MINUTE)
    assert rate_of(a) == pytest.approx(0.5)


def test_work_goes_on_from_one_task_to_the_next_but_not_over_a_break():
    clock = Clock()
    a, b, c = (Ledger(name, clock=clock) for name in "abc")
    a.session(True)
    clock.now += 10 * MINUTE
    b.session(True)  # next to it
    a.session(False)
    a.finish()
    assert b.window_readings()[1] == NOW
    clock.now += 10 * MINUTE
    b.session(False)
    clock.now += 60
    c.session(True)
    assert c.window_readings()[1] == NOW, "a short break"
    c.finish()  # without the end of its session
    clock.now += 5 * MINUTE
    a.session(True)
    assert a.window_readings()[1] == clock.now


def test_after_a_run_that_died_the_work_begins_anew():
    clock = Clock()
    a, b = Ledger("a", clock=clock), Ledger("b", clock=clock)
    a.session(True)
    with open(ledger_path()) as f:
        data = json.load(f)
    data["runs"]["a"]["pid"] = 2 ** 30
    with open(ledger_path(), "w") as f:
        json.dump(data, f)
    clock.now += 60
    b.session(True)
    assert b.window_readings()[1] == clock.now


# --- --usage-json ------------------------------------------------------------------------


def test_usage_json_has_the_figures_with_the_limits_it_is_given(monkeypatch, capsys):
    monkeypatch.setattr(cli, "fetch_usage", lambda **k: pytest.fail("no request"))
    now = time.time()
    clock, resets = Clock(now - 25 * MINUTE), now + 30 * MINUTE
    a = Ledger("a", clock=clock)
    a.start()
    a.session(True)
    for back in (25, 20, 10, 1):
        clock.now = now - back * MINUTE
        a.observe(Usage(weekly_pct=20.0, weekly_resets=resets + HOUR,
                        five_hour_pct=30.0 - back / 2, five_hour_resets=resets,
                        source="test"))
    args = ["--usage-json", "--usage-request", "never", "-t", "100"]
    assert cli.main([*args, "--window-threshold", "80", "--window-margin", "3",
                     "--week-margin", "1"]) == 0
    found = json.loads(capsys.readouterr().out)["extra_task"]
    assert found["rate"] == pytest.approx(0.5, abs=0.01) and found["rate_measured"]
    assert found["minutes_left"] == pytest.approx(30, abs=0.1)
    assert found["spare"] == pytest.approx(80 - 3 - 29.5 - 15, abs=0.2)
    assert found["allowed"] and found["loose"] is True and found["code"] is None
    assert cli.main(args) == 0  # no ceiling
    found = json.loads(capsys.readouterr().out)["extra_task"]
    assert found["spare"] == pytest.approx(100 - 29.5 - 15, abs=0.2)
