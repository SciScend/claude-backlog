"""The statistics and the costs on the cards agree with the database (design
section 3, "Statistics")."""

import datetime
import time

import pytest
from starlette.testclient import TestClient

from claude_backlog import paths, stats, tasks
from claude_backlog.server import Service, create_app
from test_server import LOCAL, IdleRunner, NoUsage, post

NOW = datetime.datetime(2026, 12, 23, 15, 0).timestamp()  # a Wednesday
DAY = 86400


class Ledger:
    version = 0

    def __init__(self):
        self.runs = {}

    def get(self):
        return self.runs


@pytest.fixture
def client(backlog_home):
    service = Service(runner_=IdleRunner(), usage=NoUsage(), port=8765, runs=Ledger())
    with TestClient(create_app(service), base_url=LOCAL) as c:
        c.service = service
        yield c
    service.close()


@pytest.fixture
def add(conn, tmp_path):
    def make(name="a", status="done"):
        folder = tmp_path / name
        folder.mkdir(exist_ok=True)
        task = tasks.create(conn, "do it", str(folder))
        tasks.set_status(conn, task["id"], status)
        return task["id"]
    return make


@pytest.fixture
def run(conn):
    def make(task_id, ago=0.0, weight=1.0, worked=600.0, result="done", exit_code=0,
             agent="claude", model="opus", ended=True, now=NOW):
        end = now - ago * DAY
        conn.execute(
            "INSERT INTO runs (task_id, started_at, ended_at, exit_code, result, weight, "
            "worked, agent, model) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (task_id, end - 700, end if ended else None, exit_code if ended else None,
             result if ended else None, weight, worked, agent, model))
        return conn.execute("SELECT MAX(id) FROM runs").fetchone()[0]
    return make


@pytest.fixture
def filled(add, run):
    """Attempts of three projects over half a year, some without a figure."""
    a, b, c = add("a"), add("b", "attention"), add("c", "archived")
    run(a, 0.1, 1.25)
    run(a, 3, 2.5, result="limit", exit_code=3)
    run(b, 6, 0.75, 1200, result="attention", exit_code=4, model="sonnet")
    run(b, 20, None, None, result="attention", exit_code=1, agent="codex", model=None)
    run(c, 45, 4.0, 60)
    run(c, 170, 8.0, None)
    return a, b, c


def in_database(conn, where="1", *values):
    return tuple(conn.execute(
        "SELECT COALESCE(SUM(weight), 0), COALESCE(SUM(worked), 0), COUNT(*) FROM runs "
        f"JOIN tasks ON tasks.id = runs.task_id WHERE {where}", values).fetchone())


def sums(part):
    return part["cost"], part["worked"], part["attempts"]


@pytest.mark.parametrize("days", [1, 7, 30, 90, None])
def test_the_sums_are_those_of_the_database(conn, filled, days):
    found = stats.collect(conn, days, now=NOW)
    midnight = NOW - 15 * 3600
    since = midnight - (days - 1) * DAY if days else 0
    # Around a change of the clock a day is not 24 hours; no attempt is that close.
    expected = in_database(conn, "ended_at >= ?", since)
    assert sums(found["totals"]) == pytest.approx(expected)
    for part in ("series", "projects", "models", "agents", "outcomes"):
        added = [sum(x) for x in zip(*(sums(g) for g in found[part]), strict=True)]
        assert added == pytest.approx(expected), part
    assert sum(d["finished"] for d in found["series"]) == found["totals"]["finished"]


def test_one_project(conn, filled):
    folder = tasks.get(conn, filled[0])["project_dir"]
    found = stats.collect(conn, 30, folder, now=NOW)
    assert sums(found["totals"]) == in_database(conn, "project_dir = ?", folder)
    assert [p["name"] for p in found["projects"]] == ["a"]
    assert {t["task_id"] for t in found["tasks"]} == {filled[0]}


def test_what_is_not_known_is_counted_and_not_guessed(conn, filled):
    total = stats.collect(conn, None, now=NOW)["totals"]
    assert (total["cost_missing"], total["worked_missing"]) == (1, 2)
    # Only what Claude itself gives is exact: the sessions that were done.
    assert total["estimated"] == 2


def test_the_days_and_the_time_before(conn, filled):
    found = stats.collect(conn, 7, now=NOW)
    assert found["unit"] == "day"
    assert [d["date"] for d in found["series"]] == [f"2026-12-{d}" for d in range(17, 24)]
    assert [d["cost"] for d in found["series"]] == [0.75, 0, 0, 2.5, 0, 0, 1.25]
    assert found["before"] is None  # nothing ended in the 7 days before
    assert stats.collect(conn, 30, now=NOW)["before"]["cost"] == 4.0
    assert stats.collect(conn, None, now=NOW)["before"] is None


def test_a_long_time_is_shown_by_week(conn, filled):
    found = stats.collect(conn, None, now=NOW)
    assert found["unit"] == "week"
    dates = [datetime.date.fromisoformat(d["date"]) for d in found["series"]]
    assert all(d.weekday() == 0 for d in dates)
    assert found["series"][-1]["date"] == "2026-12-21"


def test_what_a_finished_task_cost_is_the_median_of_all_its_attempts(conn, add, run):
    for costs in ((1, 2), (10,), (4, None)):  # the last one is not known
        task = add()
        for ago, cost in enumerate(costs):
            run(task, 40 * ago, cost)
    assert stats.collect(conn, 7, now=NOW)["totals"]["cost_per_task"] == 6.5


def test_a_task_that_was_done_twice_is_one_finished_task(conn, add, run):
    task = add()
    run(task, 0)
    run(task, 2)
    found = stats.collect(conn, 7, now=NOW)
    assert found["totals"]["finished"] == 1
    assert [d["finished"] for d in found["series"]] == [0, 0, 0, 0, 0, 0, 1]


def test_used_up_windows_are_not_a_failure(conn, filled):
    outcomes = {o["outcome"]: o["attempts"]
                for o in stats.collect(conn, None, now=NOW)["outcomes"]}
    assert outcomes == {"done": 3, "limit": 1, "windows": 1, "attention": 1}


def test_a_running_attempt_counts_today_with_what_it_used_so_far(conn, add, run):
    number = run(add("a", "running"), 2, None, None, ended=False)
    live = {number: {"cost": 0.5, "worked": 90.0}}
    found = stats.collect(conn, 7, live=live, now=NOW)
    assert found["series"][-1]["cost"] == 0.5 and found["totals"]["worked"] == 90
    assert found["outcomes"][0]["outcome"] == "running"
    assert stats.spend(conn, live, NOW) == {"today": 0.5, "week": 0.5}
    assert stats.collect(conn, 7, now=NOW)["totals"]["cost_missing"] == 1


@pytest.mark.parametrize("days", [7, None])
def test_an_attempt_from_when_the_clock_was_wrong_counts_today(conn, add, run, days):
    task = add()
    run(task, ago=1, weight=1.0)
    run(task, ago=-2, weight=4.0)  # it ended the day after tomorrow
    found = stats.collect(conn, days, now=NOW)
    assert found["totals"]["cost"] == 5
    assert [d["cost"] for d in found["series"]][-2:] == [1, 4]
    assert found["series"][-1]["date"] == "2026-12-23"
    assert stats.spend(conn, now=NOW) == {"today": 4, "week": 5}


def test_no_attempts(conn):
    for days in (7, None):
        found = stats.collect(conn, days, now=NOW)
        assert found["totals"]["attempts"] == 0
        assert found["totals"]["cost_per_task"] is None
        assert len(found["series"]) == (days or 1)


def test_a_change_of_the_clock_loses_no_day(conn, add, run, monkeypatch):
    monkeypatch.setenv("TZ", "Europe/Berlin")
    time.tzset()
    try:
        now = datetime.datetime(2026, 11, 3, 12).timestamp()  # it changed on Oct 25
        task = add()
        for ago in range(20):
            run(task, ago, 1.0, now=now)
        days = stats.collect(conn, 20, now=now)["series"]
        assert [d["cost"] for d in days] == [1.0] * 20
    finally:
        monkeypatch.undo()
        time.tzset()


def test_the_api(client, conn, add, run):
    task = add()
    run(task, 0, 1.5, now=time.time())
    run(task, 40, 2.0, now=time.time())
    found = client.get("/api/stats", params={"days": 7}).json()
    assert found["totals"]["cost"] == 1.5 and found["extra"][0]["agent"] == "claude"
    assert client.get("/api/stats").json()["totals"]["cost"] == 3.5
    folder = str(tasks.get(conn, task)["project_dir"])
    assert client.get("/api/stats", params={"project": folder}).json()["project"] == folder
    for wrong in ("0", "-1", "x", "99999"):
        assert client.get("/api/stats", params={"days": wrong}).status_code == 400


def test_the_windows_are_those_that_were_recorded(client, conn):
    now = time.time()
    for ago, closed in ((1, now), (2, now), (50, now), (0.01, None)):
        conn.execute("INSERT INTO windows (agent, resets_at, five_hour_pct, "
                     "minutes_worked, closed_at) VALUES ('claude', ?, 40, 100, ?)",
                     (now - ago * DAY, closed))
    windows = client.get("/api/stats", params={"days": 7}).json()["windows"]
    assert [round((now - w["resets_at"]) / DAY) for w in windows] == [2, 1]
    assert len(client.get("/api/stats").json()["windows"]) == 3


# --- cards ------------------------------------------------------------------------


def cards(client):
    return {t["id"]: t for t in client.get("/api/state").json()["tasks"]}


def test_a_card_has_the_cost_and_the_time_of_all_attempts(client, conn, add, run):
    exact, part, none, new = add(), add(), add(), add()
    run(exact, 1, 1.25, 100)
    run(exact, 0, 2.0, 200, model="haiku")
    run(part, 1, 3.0, 50, result="limit")
    run(part, 0, None, None)
    run(none, 0, None, None)
    found = cards(client)
    keys = ("cost", "cost_missing", "cost_exact", "worked", "last_model")
    assert [found[exact][k] for k in keys] == [3.25, 0, True, 300, "haiku"]
    assert [found[part][k] for k in keys[:4]] == [3.0, 1, False, 50]
    assert found[none]["cost"] is None and found[none]["cost_missing"] == 1
    assert [found[new][k] for k in keys] == [None, 0, True, None, None]
    assert client.get(f"/api/tasks/{exact}").json()["task"]["cost"] == 3.25


def test_a_running_card_has_what_nightshift_reports(client, conn, add, run):
    task = add("a", "running")
    number = run(task, 0, None, None, ended=False, now=time.time())
    client.service.runs.runs = {f"{task}-{number}": {"weight": 0.42}}
    assert cards(client)[task]["cost"] == 0.42
    assert client.get("/api/state").json()["spend"]["today"] == 0.42


def test_the_state_names_the_projects(client, add):
    add("a", "queued")
    add("b")
    found = client.get("/api/state").json()["projects"]
    assert [(p["name"], p["color"], p["open"]) for p in found] == [
        ("a", 0, 1), ("b", 1, 0)]


REPORT = ("# Report\n\n## Decisions for me\n\n1. **Drop** the `old`\n   table?\n\n"
          "## Choices made\n\nNone\n")


def test_what_waits_for_the_user(client, conn, add, run):
    failed, windows, asked, quiet = (add("a", s) for s in ("attention", "attention",
                                                           "done", "done"))
    run(failed, 0, result="attention", exit_code=1)
    run(windows, 0, result="attention", exit_code=4)
    for task in (asked, quiet):
        conn.execute("UPDATE tasks SET attempts = 1 WHERE id = ?", (task,))
        paths.task_dir(task).mkdir(parents=True, exist_ok=True)
    (paths.task_dir(asked) / "SUMMARY.md").write_text(REPORT)
    # A report of the old kind has nothing that can be settled.
    (paths.task_dir(quiet) / "SUMMARY.md").write_text("## Decisions for me\n\n- one\n")
    draft, later, held = (add("a", "hold") for _ in range(3))
    conn.execute("UPDATE tasks SET draft_error = 'x' WHERE id IN (?, ?)", (draft, later))
    conn.execute("UPDATE tasks SET draft_retry_at = ? WHERE id = ?", (time.time(), later))
    question = add("a", "hold")
    conn.execute("UPDATE tasks SET questions = ? WHERE id = ?",
                 ('[{"question": "Which?", "blocking": true}]', question))
    found = cards(client)
    assert {t: found[t]["needs"] for t in found} == {
        failed: "failed", windows: "windows", asked: "decision", quiet: None,
        draft: "draft", later: None, held: None, question: "question"}
    assert found[asked]["decision"] == "Drop the old table?"


def test_the_settled_decisions(client, conn, add):
    task = add()
    conn.execute("UPDATE tasks SET attempts = 1 WHERE id = ?", (task,))
    paths.task_dir(task).mkdir(parents=True, exist_ok=True)
    (paths.task_dir(task) / "SUMMARY.md").write_text(REPORT)
    assert client.get("/api/settled").json() == {"settled": []}
    [question] = client.get(f"/api/tasks/{task}").json()["decisions"]["questions"]
    post(client, f"/api/tasks/{task}/action", {"action": "settle", "key": question["key"]})
    [entry] = client.get("/api/settled").json()["settled"]
    assert (entry["task_id"], entry["key"]) == (task, question["key"])
    assert entry["text"] == "Drop the old table?"
    assert cards(client)[task]["needs"] is None
    # It leaves the list when the report no longer has it, or after two weeks.
    conn.execute("UPDATE settled_decisions SET at = at - ?", (15 * DAY,))
    assert client.get("/api/settled").json() == {"settled": []}


def test_the_archived_tasks(client, add, run):
    add()
    old = add("b", "archived")
    run(old, 9, 2.0)
    [card] = client.get("/api/archived").json()["tasks"]
    assert card["id"] == old and card["cost"] == 2.0
    assert old not in cards(client)
