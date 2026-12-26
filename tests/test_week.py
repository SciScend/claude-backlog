"""The 5-hour windows of the week (design section 5, "The windows of the week")."""

import pytest

from claude_backlog import history, week

HOUR = 3600
NOW = 1_800_000_000.0
RESETS = NOW + 100 * HOUR  # of the week


def reading(at, resets, pct, weekly, weekly_resets=RESETS, **more):
    return {"five_hour_pct": pct, "five_hour_resets": resets, "five_hour_at": at,
            "weekly_pct": weekly, "weekly_resets": weekly_resets, "weekly_at": at,
            "window_cost": 8.0, **more}


def test_the_windows_of_a_week_and_how_many_fit(conn):
    first, second = NOW - HOUR, NOW + 4 * HOUR
    assert week.note(conn, "claude", reading(first - 4 * HOUR, first, 10, 1))
    assert week.note(conn, "claude", reading(first - 60, first + 5, 50, 4))
    assert not week.note(conn, "claude", reading(first - 90, first, 40, 3)), "an older one"
    assert week.note(conn, "claude", reading(NOW - 60, second, 25, 6))
    [this] = week.summary(conn, NOW)
    assert (this["count"], this["average"], this["weekly_pct"]) == (2, 50, 6)
    assert this["full"] == pytest.approx(0.75)
    assert (this["fit_full"], this["fit_average"]) == (12.5, 25)
    assert [w["open"] for w in this["windows"]] == [False, True]
    assert this["since"] is None and this["earlier"] == []


def test_a_record_that_begins_during_the_week_says_so(conn):
    week.note(conn, "claude", reading(NOW - 60, NOW + HOUR, 5, 40))
    [this] = week.summary(conn, NOW)
    assert this["since"] == NOW - 4 * HOUR
    assert this["average"] is None and this["fit_average"] is None


def test_a_window_stays_in_the_week_it_began_in(conn):
    ends = NOW + 2 * HOUR
    week.note(conn, "claude", reading(NOW, ends, 30, 90, weekly_resets=NOW + HOUR))
    week.note(conn, "claude", reading(NOW + 1.5 * HOUR, ends, 60, 1, NOW + 169 * HOUR))
    row = week.last_read(conn, "claude")
    assert (row["five_hour_pct"], row["weekly_pct"], row["weekly_resets"]) == (
        60, 90, NOW + HOUR)
    later = NOW + 8 * HOUR
    week.note(conn, "claude", reading(later, later + HOUR, 20, 3, NOW + 169 * HOUR))
    [this] = week.summary(conn, later)
    assert this["count"] == 1
    assert [(w["count"], w["weekly_pct"]) for w in this["earlier"]] == [(1, 90)]


def test_the_page_gets_the_windows_of_7_days_also_in_a_new_week(conn):
    for ago in (200, 100, 2):
        ends = NOW - ago * HOUR
        week_ends = NOW + 160 * HOUR if ago == 2 else NOW - 8 * HOUR
        week.note(conn, "claude", reading(ends - HOUR, ends, ago / 4, 5, week_ends))
    [this] = week.summary(conn, NOW)
    assert (this["count"], this["average"]) == (1, 0.5), "the figures are of this week"
    assert [w["five_hour_pct"] for w in this["windows"]] == [25, 0.5]


@pytest.mark.parametrize("data", [None, {}, reading(NOW, NOW + HOUR, 0, 5),
                                  reading(NOW, None, 5, 5), reading(NOW, NOW - 1, 5, 5),
                                  reading(NOW, NOW + HOUR, None, 5)])
def test_no_window_is_used(conn, data):
    assert not week.note(conn, "claude", data)
    assert week.summary(conn, NOW) == []


class Idle:
    def activity(self, _conn):
        return {}


def test_the_usage_is_read_also_without_tasks(conn, monkeypatch):
    monkeypatch.setattr(history, "agent_available", lambda agent: agent == "claude")
    clock, asked = [NOW], []
    resets = NOW + 2 * HOUR

    def ask(args, **_):
        asked.append(clock[0] - NOW)
        return reading(clock[0], resets, 10 + len(asked), 5) if clock[0] < resets else None

    recorder = history.Recorder(lambda: conn, Idle(), lambda agent: [], ask=ask,
                                clock=lambda: clock[0], monotonic=lambda: clock[0],
                                watch=True)
    while clock[0] < resets + 1500:
        recorder.tick()
        clock[0] += 30
    # Every 20 minutes, 2 minutes before the reset, and again in the next window.
    assert asked == [0, 1200, 2400, 3600, 4800, 6000, 7080, 8280]
    assert week.last_read(conn, "claude")["five_hour_pct"] == 17
    assert not conn.execute("SELECT 1 FROM windows").fetchone(), "the queue did not run"


def test_a_fresh_reading_of_the_board_needs_no_request(conn):
    cached = reading(NOW - 60, NOW + HOUR, 12, 5)
    recorder = history.Recorder(lambda: conn, Idle(), lambda agent: [],
                                cached=lambda agent: cached if agent == "claude" else None,
                                ask=lambda *_, **__: pytest.fail("asked"),
                                clock=lambda: NOW, monotonic=lambda: NOW)
    recorder.tick()
    recorder.watch = True
    recorder._watch_week("claude", NOW)
    assert week.last_read(conn, "claude")["five_hour_pct"] == 12
