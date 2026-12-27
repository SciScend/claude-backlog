"""May a next task start, by the clock of the 5-hour window (pace.py)?"""

import json
import time

import pytest

from claude_nightshift import cli
from claude_nightshift.ledger import Ledger
from claude_nightshift.pace import figures
from claude_nightshift.usage import Usage

NOW = 1_800_000_000.0
MINUTE = 60
HOUR = 3600


def ask(pct, passed, **more):
    """The figures with ``pct`` used when ``passed`` minutes of the window are over."""
    resets = None if passed is None else NOW + (300 - passed) * MINUTE
    return figures(Usage(weekly_pct=10.0, five_hour_pct=pct, five_hour_resets=resets), NOW,
                   **more)


def test_the_usage_is_ahead_of_the_clock():
    found = ask(83.0, 108)  # the case that led to this: 36% of the time
    assert found == {"allowed": False, "code": "ahead", "clock": 36.0, "clock_at": NOW,
                     "starts_at": pytest.approx(NOW + (0.83 * 300 - 108) * MINUTE)}


@pytest.mark.parametrize("pct, passed, allowed", [
    (50.0, 150, True),  # exactly at the clock
    (49.9, 150, True), (50.1, 150, False), (97.0, 285, False),
    (0.0, 0, True), (19.9, 1, True), (20.0, 1, False), (20.0, 60, True),
    (100.0, 299, False), (100.0, 300, True),
])
def test_it_allows_a_task_up_to_the_clock_and_under_20(pct, passed, allowed):
    found = ask(pct, passed)
    assert found["allowed"] is allowed
    assert found["code"] == (None if allowed else "ahead")
    assert (found["starts_at"] is None) is allowed


@pytest.mark.parametrize("pct", [20.0, 33.3, 58.7, 83.0, 99.9, 100.0, 104.0])
def test_at_the_calculated_time_the_same_usage_gets_a_yes(pct):
    resets = NOW + 299 * MINUTE + 0.123
    usage = Usage(five_hour_pct=pct, five_hour_resets=resets)
    at = figures(usage, NOW)["starts_at"]
    assert NOW < at <= resets, "never past the reset"
    assert not figures(usage, at - 1)["allowed"]
    assert figures(usage, at)["allowed"]


def test_more_use_moves_the_time_later():
    times = [ask(pct, 60)["starts_at"] for pct in (30.0, 45.0, 90.0, 100.0, 130.0)]
    assert times[:4] == sorted(set(times[:4]))
    assert times[3] == times[4] == NOW + 240 * MINUTE, "at the latest the reset"


@pytest.mark.parametrize("pct, passed", [(0.0, None), (12.0, None), (95.0, 300),
                                         (95.0, 400)])
def test_no_open_window_holds_nothing(pct, passed):
    found = ask(pct, passed)
    assert (found["allowed"], found["code"], found["clock"]) == (True, None, None)


def test_a_pool_without_a_5_hour_window_holds_nothing():
    found = ask(None, None, has_window=False)
    assert (found["allowed"], found["code"], found["clock"]) == (True, None, None)


def test_a_missing_figure_is_no_yes():
    for found in (ask(None, None), ask(60.0, None)):  # it is not known since when
        assert (found["allowed"], found["code"]) == (False, "no-figure")
        assert found["clock"] is None and found["starts_at"] is None


# --- --usage-json ------------------------------------------------------------------------


@pytest.fixture
def asked(monkeypatch, capsys):
    """Ask with these options; the usage service answers ``pct`` and ``left`` minutes."""
    requests = []

    def ask_json(*options, pct=None, left=None, weekly=20.0):
        now = time.time()

        def fetch(**kwargs):
            requests.append(1)
            return Usage(weekly_pct=weekly, weekly_resets=now + 3 * 86400,
                         five_hour_pct=pct, source="test",
                         five_hour_resets=None if left is None else now + left * MINUTE)

        monkeypatch.setattr(cli, "fetch_usage", fetch)
        code = cli.main(["--usage-json", *options])
        return code, json.loads(capsys.readouterr().out)

    ask_json.requests = requests
    return ask_json


def test_usage_json_says_whether_a_next_task_may_start(asked):
    code, data = asked("--usage-request", "shared", pct=83.0, left=192)
    found = data["next_task"]
    assert code == 0 and (found["allowed"], found["code"]) == (False, "ahead")
    assert found["clock"] == pytest.approx(36, abs=0.1)
    assert found["clock_at"] == pytest.approx(time.time(), abs=5)
    assert found["starts_at"] == pytest.approx(time.time() + 141 * MINUTE, abs=5)
    assert asked("--usage-request", "never")[1]["next_task"]["code"] == "ahead"


def test_the_higher_figure_of_the_ledger_decides(asked):
    now = time.time()
    run = Ledger("a", clock=lambda: now - 200)
    run.observe(Usage(weekly_pct=20.0, weekly_resets=now + 3 * 86400, five_hour_pct=60.0,
                      five_hour_resets=now + 2.5 * HOUR, source="claude /usage"))
    _, data = asked("--usage-request", "shared", pct=57.0, left=150)
    assert asked.requests and data["five_hour_pct"] == 60
    assert data["next_task"]["code"] == "ahead"


def test_claude_without_a_5_hour_figure_is_no_yes_and_codex_is(asked):
    assert asked()[1]["next_task"]["code"] == "no-figure"
    assert asked("--agent", "codex")[1]["next_task"]["allowed"]


def test_the_last_window_that_is_over_is_no_missing_figure(asked):
    now = time.time()
    run = Ledger("a", clock=lambda: now - HOUR)
    run.observe(Usage(weekly_pct=20.0, weekly_resets=now + 3 * 86400, five_hour_pct=90.0,
                      five_hour_resets=now - 60, source="claude /usage"))
    _, data = asked("--usage-request", "never")
    assert data["five_hour_pct"] is None and data["next_task"]["allowed"]


def test_codex_without_a_5_hour_window_is_not_asked_again_at_once(asked):
    for _ in range(2):
        code, data = asked("--agent", "codex", "--usage-request", "shared")
        assert code == 0 and data["next_task"]["allowed"]
    assert len(asked.requests) == 1
    # Claude's reading without a figure will not do: there is one to ask for.
    asked("--usage-request", "shared")
    assert asked("--usage-request", "shared")[0] == 5


def test_a_run_is_not_held_by_the_clock():
    from claude_nightshift.budget import Budget
    usage = Usage(weekly_pct=10.0, weekly_resets=NOW + 86400, five_hour_pct=70.0,
                  five_hour_resets=time.time() + 4 * HOUR)
    assert Budget(90, window_threshold=80, window_margin=3).check(usage)[0]
