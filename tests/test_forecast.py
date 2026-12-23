"""What a task will probably use (design section 5, "The forecast")."""

import math

import pytest

from claude_backlog import forecast, settings, task_usage, tasks
from test_runner import make_runner, run_queue  # noqa: F401

BIG = "claude-opus-5-5"


@pytest.fixture
def projects(tmp_path):
    folders = {n: tmp_path / n for n in ("shop", "blog", "new")}
    for folder in folders.values():
        folder.mkdir()
    return folders


def run(conn, task_id, at, weight, *, result="done", agent="claude", window=None,
        week=None, model=BIG, effort="high"):
    return conn.execute(
        "INSERT INTO runs (task_id, started_at, ended_at, result, agent, model, effort, "
        "weight, window_spent, spent) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (task_id, at, at + 1, result, agent, model, effort, weight, window, week)).lastrowid


def finished(conn, folder, *weights, at=1000.0, agent="claude", window=10.0, week=1.0,
             **more):
    """Done tasks with these weights; 1 is ``window`` percent and ``week`` percent."""
    ids = []
    for i, weight in enumerate(weights):
        t = tasks.create(conn, f"old {at} {i}", folder)["id"]
        run(conn, t, at + i, weight, agent=agent, week=weight * week,
            window=weight * window if window is not None else 0.0, **more)
        tasks.set_status(conn, t, "archived" if i % 2 else "done")
        ids.append(t)
    return ids


def make(conn, folder, agent="claude", **task):
    t = tasks.create(conn, "next", folder, **{"model": "opus", "effort": "high", **task})
    return forecast.make(conn, t, settings.get_all(conn), agent)


def test_too_little_history(conn, projects):
    finished(conn, projects["shop"], *[2.0] * 9)
    made = make(conn, projects["shop"])
    assert (made["tasks"], made["mean"], made["window_low"]) == (9, None, None)
    finished(conn, projects["shop"], 2.0, at=2000)
    made = make(conn, projects["shop"])
    assert made["tasks"] == made["own"] == 10
    assert made["mean"] == pytest.approx(math.log(2))
    assert made["window_low"] == pytest.approx(20) == made["window_high"]


def test_a_new_project_gets_the_mean_of_its_model_and_effort(conn, projects):
    finished(conn, projects["shop"], *[1.0] * 5)
    finished(conn, projects["shop"], *[8.0] * 5, at=2000, model="claude-sonnet-5",
             effort="low")
    made = make(conn, projects["new"])
    everything = math.log(8) / 2
    kind = (5 * 0 + 5 * everything) / 10
    # No task of the project: its group is its parent.
    assert made["mean"] == pytest.approx(kind)
    assert (made["tasks"], made["own"]) == (10, 0)
    # A model and effort nobody used: the mean of all.
    assert make(conn, projects["new"], effort="max")["mean"] == pytest.approx(everything)


def test_a_project_with_its_own_history_moves_away_from_the_rest(conn, projects):
    finished(conn, projects["shop"], *[1.0] * 10)
    finished(conn, projects["blog"], *[20.0] * 5, at=2000)
    everything = math.log(20) / 3
    blog, shop = make(conn, projects["blog"]), make(conn, projects["shop"])
    assert blog["mean"] == pytest.approx((5 * math.log(20) + 5 * everything) / 10)
    assert shop["mean"] == pytest.approx(5 * everything / 15)
    assert (blog["tasks"], blog["own"], shop["own"]) == (15, 5, 10)


def test_the_range_comes_from_the_errors_of_the_others(conn, projects):
    finished(conn, projects["shop"], *[1.0, 4.0] * 5)
    made = make(conn, projects["shop"])
    # Each task against the other nine: 1 was expected higher, 4 lower.
    others = (4 * 0 + 5 * math.log(4)) / 9
    assert made["mean"] == pytest.approx(math.log(2))
    assert made["weight_low"] == pytest.approx(math.exp(math.log(2) - others))
    assert made["weight_high"] == pytest.approx(2 / math.exp(-others))


def test_the_range_comes_from_ten_stored_forecasts(conn, projects):
    ids = finished(conn, projects["shop"], *[2.0] * 12)
    for t in ids[:9]:
        keep(conn, t, mean=0.0)
    assert make(conn, projects["shop"])["weight_high"] == pytest.approx(2)
    keep(conn, ids[9], mean=0.0)  # each was ln 2 above what was forecast
    made = make(conn, projects["shop"])
    assert made["weight_low"] == pytest.approx(4) == made["weight_high"]


def keep(conn, task_id, agent="claude", mean=0.0, **columns):
    values = {"task_id": task_id, "at": 1.0, "agent": agent, "mean": mean,
              "weight_low": 1.0, "weight_high": 2.0, "tasks": 12, "own": 3, **columns}
    conn.execute(f"INSERT INTO forecasts ({', '.join(values)}) VALUES "
                 f"({', '.join('?' * len(values))})", tuple(values.values()))


def test_unfinished_tasks_and_unknown_weights_are_left_out(conn, projects):
    finished(conn, projects["shop"], *[2.0] * 10)
    unfinished = tasks.create(conn, "long", projects["shop"])["id"]
    run(conn, unfinished, 1.0, 500.0, result="budget")
    gap = tasks.create(conn, "gap", projects["shop"])["id"]
    run(conn, gap, 1.0, None, result="interrupted")
    run(conn, gap, 2.0, 500.0)
    both = tasks.create(conn, "both", projects["shop"])["id"]
    run(conn, both, 1.0, 500.0, result="limit", agent="codex")
    run(conn, both, 2.0, 500.0)
    made = make(conn, projects["shop"])
    assert made["tasks"] == 10 and made["mean"] == pytest.approx(math.log(2))


def test_the_attempts_up_to_the_first_done_count_together(conn, projects):
    finished(conn, projects["shop"], *[8.0] * 9)
    t = tasks.create(conn, "in parts", projects["shop"])["id"]
    run(conn, t, 1.0, 3.0, result="budget")
    run(conn, t, 2.0, 5.0)
    run(conn, t, 3.0, 100.0)  # Run again: not a part of it
    made = make(conn, projects["shop"])
    assert made["tasks"] == 10 and made["mean"] == pytest.approx(math.log(8))


def test_percent_of_a_window_and_of_a_week(conn, projects):
    # The oldest attempts count no more: 1 was half as much of a window then.
    finished(conn, projects["shop"], *[2.0] * 5, window=5.0, week=0.5)
    finished(conn, projects["shop"], *[2.0] * 20, at=5000, window=12.0, week=1.5)
    made = make(conn, projects["shop"])
    assert made["window_low"] == pytest.approx(24) == made["window_high"]
    assert made["week_low"] == pytest.approx(3) == made["week_high"]


def test_a_plan_without_a_window_is_forecast_in_percent_of_a_week(conn, projects):
    finished(conn, projects["shop"], *[2.0] * 10, agent="codex", window=None, week=2.0,
             model="gpt-x")
    made = make(conn, projects["shop"], "codex", agent="codex", model="gpt-x")
    assert made["window_low"] is None
    assert forecast.shown_range(made, False) == {"unit": "week", "low": 4.0, "high": 4.0}
    assert forecast.shown_range(made, True) is None
    # Claude has no history of its own.
    assert make(conn, projects["shop"])["tasks"] == 0


def test_no_forecast_when_a_weight_cannot_be_turned_into_percent(conn, projects):
    finished(conn, projects["shop"], *[2.0] * 10, window=0.0, week=0.0)
    made = make(conn, projects["shop"])
    assert made["mean"] is not None and made["window_low"] is made["week_low"] is None


def test_model_and_effort_of_a_task_that_names_none(conn, projects):
    finished(conn, projects["shop"], *[2.0] * 10)
    made = make(conn, projects["shop"], model=None, effort=None)
    assert (made["model"], made["effort"], made["own"]) == ("opus", None, 0)
    settings.update(conn, {"effort": "high", "model": "sonnet"})
    made = make(conn, projects["shop"], model=None, effort=None)
    assert (made["model"], made["effort"]) == ("sonnet", "high")
    settings.update(conn, {"model": ""})
    assert make(conn, projects["shop"], model=None, effort=None)["own"] == 10


def test_the_forecast_is_stored_at_the_first_start_and_stays(conn, projects, plan,
                                                             make_runner):  # noqa: F811
    finished(conn, projects["shop"], *[2.0] * 10)
    t = tasks.create(conn, "x", projects["shop"], model="opus", effort="high")["id"]
    plan({"exit": 7, "ledger": {"weight": 9.0, "window_total": 90.0, "spent": 9.0}})
    run_queue(make_runner())
    first = forecast.stored(conn, t)
    assert (first["tasks"], first["own"], first["agent"]) == (10, 10, "claude")
    assert first["window_low"] == pytest.approx(20)
    assert first["mean"] == pytest.approx(math.log(2))
    finished(conn, projects["shop"], *[50.0] * 10, at=9000)
    tasks.update(conn, t, {"budget": 50})  # it may go on
    plan({"exit": 0, "summary": True})
    run_queue(make_runner())
    assert tasks.get(conn, t)["status"] == "done"
    assert forecast.stored(conn, t) == first


def test_a_task_that_started_without_a_forecast_gets_none(conn, projects, plan,
                                                          make_runner):  # noqa: F811
    t = tasks.create(conn, "x", projects["shop"], model="opus", effort="high")["id"]
    plan({"exit": 7})
    run_queue(make_runner())
    assert forecast.stored(conn, t) is None
    finished(conn, projects["shop"], *[2.0] * 10)
    tasks.update(conn, t, {"budget": 50})
    plan({"exit": 0, "summary": True})
    run_queue(make_runner())
    assert conn.execute("SELECT COUNT(*) FROM runs WHERE task_id = ?", (t,)).fetchone()[0] == 2
    assert forecast.stored(conn, t) is None


def test_a_broken_forecast_never_stops_a_task(conn, projects, plan, monkeypatch,
                                              make_runner):  # noqa: F811
    def broken(*_):
        raise RuntimeError("broken")
    monkeypatch.setattr(forecast, "make", broken)
    t = tasks.create(conn, "x", projects["shop"])["id"]
    plan({"exit": 0, "summary": True})
    run_queue(make_runner())
    assert tasks.get(conn, t)["status"] == "done"


# --- in the tab -----------------------------------------------------------------------


def describe(conn, task_id, conf=None):
    runs = [dict(r) for r in conn.execute(
        "SELECT * FROM runs WHERE task_id = ? ORDER BY started_at DESC", (task_id,))]
    return task_usage.describe(conn, tasks.get(conn, task_id), runs, {},
                               conf or settings.get_all(conn))


def test_the_tab_has_a_forecast_before_the_first_start(conn, projects):
    finished(conn, projects["shop"], *[2.0] * 10)
    t = tasks.create(conn, "x", projects["shop"], agent="either", model="opus",
                     effort="high")["id"]
    usage = describe(conn, t)
    assert usage["expected"] is None
    assert usage["forecast"] == {"agent": "claude", "tasks": 10, "own": 10, "needed": 10,
                                 "range": {"unit": "window", "low": 20, "high": 20}}
    tasks.set_status(conn, t, "archived")
    assert describe(conn, t)["forecast"] is None


@pytest.mark.parametrize(("used", "unfinished", "finished_"), [
    (9.4, "within", "less"), (9.5, "within", "within"), (25.4, "within", "within"),
    (25.5, "more", "more")])
def test_expected_compares_what_is_shown(conn, projects, used, unfinished, finished_):
    t = tasks.create(conn, "x", projects["shop"])["id"]
    keep(conn, t, window_low=10.2, window_high=24.8)
    run(conn, t, 1.0, 1.0, result="budget", window=used)
    expected = describe(conn, t)["expected"]
    assert (expected["low"], expected["high"], expected["unit"]) == (10, 25, "window")
    assert expected["result"] == unfinished and not expected["finished"]
    conn.execute("UPDATE runs SET result = 'done'")
    assert describe(conn, t)["expected"]["result"] == finished_


def test_expected_after_run_again_and_with_gaps(conn, projects):
    t = tasks.create(conn, "x", projects["shop"])["id"]
    keep(conn, t, window_low=60.0, window_high=180.0)
    run(conn, t, 1.0, 1.0, window=100.0)
    run(conn, t, 2.0, 1.0, window=300.0)
    expected = describe(conn, t)["expected"]
    assert (expected["unit"], expected["low"], expected["high"]) == ("windows", 0.6, 1.8)
    assert expected["result"] == "within" and expected["later"]
    # An attempt that is not known: it can only be known to be more.
    run(conn, t, 0.5, None, result="limit")
    assert describe(conn, t)["expected"]["result"] is None
    conn.execute("UPDATE runs SET window_spent = 200 WHERE started_at = 1")
    assert describe(conn, t)["expected"]["result"] == "more"


def test_nothing_is_compared_with_the_forecast_of_another_agent(conn, projects):
    t = tasks.create(conn, "x", projects["shop"], agent="either")["id"]
    keep(conn, t, window_low=10.0, window_high=20.0)
    run(conn, t, 1.0, 1.0, result="limit", window=15.0)
    assert describe(conn, t)["expected"]
    run(conn, t, 2.0, 1.0, agent="codex", window=0.0, week=1.0)
    assert describe(conn, t)["expected"] is None
