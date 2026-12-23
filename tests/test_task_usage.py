"""The data of a task's Usage tab (design section 3, "The task's Usage tab")."""

import time

import pytest
from starlette.testclient import TestClient

from claude_backlog import task_usage, tasks
from claude_backlog.server import STATIC, Service, create_app
from test_server import LOCAL, IdleRunner

DAY = 86400


class Readings:
    """What the board last read of an agent's usage."""

    def __init__(self, **usage):
        self.usage = usage

    def get(self, force=False):
        return {"usage": self.usage or None, "error": None, "read_at": 0}

    def expire(self):
        pass


class Ledger:
    """nightshift's --runs-json."""

    def __init__(self):
        self.runs = {}

    def get(self):
        return self.runs


@pytest.fixture
def client(backlog_home):
    service = Service(runner_=IdleRunner(), port=8765, runs=Ledger(), usage=Readings(
        weekly_pct=20.0, five_hour_pct=5.0, weekly_resets=time.time() + 5 * DAY))
    with TestClient(create_app(service), base_url=LOCAL) as c:
        c.service = service
        yield c
    service.close()


def attempt(conn, task_id, *, ago=1.0, result="done", ended=True, **used):
    """An attempt that began ``ago`` days ago; what is not given is not known."""
    start = time.time() - ago * DAY
    columns = {"task_id": task_id, "started_at": start, "agent": "claude",
               "ended_at": start + 3600 if ended else None,
               "result": result if ended else None, "exit_code": 0 if ended else None,
               **used}
    return conn.execute(
        f"INSERT INTO runs ({', '.join(columns)}) VALUES "
        f"({', '.join('?' * len(columns))})", tuple(columns.values())).lastrowid


def detail(client, task_id):
    response = client.get(f"/api/tasks/{task_id}")
    assert response.status_code == 200, response.text
    return response.json()


def known(value):
    return {"value": value, "missing": False}


def test_a_task_that_never_ran(client, plain_dir):
    t = tasks.create(client.service.conn(), "x", plain_dir)["id"]
    usage = detail(client, t)["usage"]
    assert usage["agents"] == [] and usage["windows"] == 0
    assert usage["worked"]["value"] is None
    assert usage["agent"] == "claude" and usage["has_window"]


def test_one_attempt(client, plain_dir):
    conn = client.service.conn()
    t = tasks.create(conn, "x", plain_dir)["id"]
    attempt(conn, t, weight=3.0, window_spent=34.0, spent=3.0, worked=7800.0)
    tasks.set_status(conn, t, "done", windows_used=1)
    usage = detail(client, t)["usage"]
    assert usage["worked"] == known(7800.0) and usage["windows"] == 1
    assert usage["agents"] == [{"agent": "claude", "window": known(34.0),
                                "week": known(3.0), "has_window": True,
                                "this_week": True}]


def test_several_attempts_over_two_weeks(client, plain_dir):
    conn = client.service.conn()
    t = tasks.create(conn, "x", plain_dir)["id"]
    attempt(conn, t, ago=4, result="budget", window_spent=200.0, spent=15.0, worked=9000.0)
    attempt(conn, t, ago=1, window_spent=110.5, spent=8.5, worked=1000.0)
    data = detail(client, t)
    (claude,) = data["usage"]["agents"]
    assert claude["window"] == known(310.5) and claude["week"] == known(23.5)
    assert not claude["this_week"], "the week in Limits is only a part of it"
    assert data["usage"]["worked"] == known(10000.0)
    assert [r["result"] for r in data["runs"]] == ["done", "budget"], "newest first"


def test_an_old_attempt_has_gaps(client, plain_dir):
    conn = client.service.conn()
    t = tasks.create(conn, "x", plain_dir)["id"]
    attempt(conn, t, ago=40, result="deferred", spent=2.0)
    data = detail(client, t)
    assert data["runs"][0]["worked"] is None, "not the time between start and end"
    assert data["usage"]["worked"] == {"value": None, "missing": True}
    assert data["usage"]["agents"][0]["window"] == {"value": None, "missing": True}
    assert data["usage"]["agents"][0]["week"] == known(2.0)
    # Next to one whose figures are known, the total is a least amount.
    attempt(conn, t, window_spent=34.0, spent=3.0, worked=60.0)
    data = detail(client, t)
    assert data["usage"]["worked"] == {"value": 60.0, "missing": True}
    assert data["usage"]["agents"][0]["window"] == {"value": 34.0, "missing": True}


def test_both_agents_are_not_added_up(client, plain_dir, monkeypatch):
    monkeypatch.setenv("FAKE_NS_CODEX", "1")
    client.service.codex_usage = Readings(weekly_pct=41.0, five_hour_pct=None)
    conn = client.service.conn()
    t = tasks.create(conn, "x", plain_dir, agent="either")["id"]
    attempt(conn, t, ago=2, result="limit", window_spent=30.0, spent=2.0, worked=100.0)
    attempt(conn, t, ago=1, agent="codex", window_spent=0.0, spent=6.0, worked=50.0)
    tasks.set_status(conn, t, "done", current_agent="codex")
    usage = detail(client, t)["usage"]
    assert [a["agent"] for a in usage["agents"]] == ["claude", "codex"]
    assert [a["week"]["value"] for a in usage["agents"]] == [2.0, 6.0]
    assert [a["has_window"] for a in usage["agents"]] == [True, False]
    assert usage["worked"] == known(150.0), "only the time is added up"
    assert usage["agent"] == "codex" and not usage["has_window"]


def test_run_again_after_done_starts_a_new_count_of_windows(client, plain_dir):
    conn = client.service.conn()
    t = tasks.create(conn, "x", plain_dir)["id"]
    attempt(conn, t, window_spent=90.0, spent=7.0, worked=100.0)
    tasks.set_status(conn, t, "done", windows_used=2, attempts=1)
    assert detail(client, t)["usage"]["windows"] == 2
    client.post(f"/api/tasks/{t}/action", json={"action": "retry"})
    usage = detail(client, t)["usage"]
    assert usage["windows"] == 0
    assert usage["agents"][0]["window"] == known(90.0), "what it used stays"


def test_the_running_attempt_has_the_figures_so_far(client, plain_dir):
    conn = client.service.conn()
    t = tasks.create(conn, "x", plain_dir)["id"]
    attempt(conn, t, ago=2, result="paused", window_spent=20.0, spent=2.0, worked=100.0)
    run = attempt(conn, t, ago=0.1, ended=False)
    tasks.set_status(conn, t, "running", windows_used=1)
    data = detail(client, t)  # nightshift has not reported anything yet
    assert data["runs"][0]["window_spent"] is None
    assert data["usage"]["agents"][0]["window"] == {"value": 20.0, "missing": True}
    client.service.runs.runs[f"{t}-{run}"] = {
        "weight": 1.5, "window_total": 12.0, "spent": 1.0, "windows": 2}
    data = detail(client, t)
    assert data["usage"]["windows"] == 3
    assert data["usage"]["agents"][0]["window"] == known(32.0)
    assert data["usage"]["worked"] == known(100.0), "the board adds the running time"


def test_a_plan_without_a_window_is_known_without_a_reading(conn, plain_dir):
    t = tasks.create(conn, "x", plain_dir)["id"]
    assert task_usage.has_window(conn, "codex")
    attempt(conn, t, agent="codex", window_spent=0.0, spent=4.0)
    assert not task_usage.has_window(conn, "codex")
    assert task_usage.has_window(conn, "codex", {"weekly_pct": 1.0, "five_hour_pct": 0.0})
    assert task_usage.has_window(conn, "claude", {"weekly_pct": 1.0})


def test_the_limits_are_edited_only_in_the_settings_tab():
    script = (STATIC / "panel.js").read_text()
    usage = (STATIC / "task-usage.js").read_text()

    def between(start, end):
        return script[script.index(f"function {start}("):script.index(f"function {end}(")]

    prompt = between("promptFieldsHtml", "settingsFieldsHtml")
    edit = between("settingsFieldsHtml", "showLimits")
    overview = between("overviewHtml", "usageLink")
    for name in ("budget", "max_windows", "use_leftover"):
        assert f'name="{name}"' in edit
        assert name not in prompt and name not in overview
    assert "<form" not in usage and "<input" not in usage
    for name in ("detail.usage", "detail.runs", "week_spent", "Attempt"):
        assert name not in overview
