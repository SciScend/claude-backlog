"""The work of a task is never deleted, or committed wrongly, without a word: the end of
an attempt, Archive, Delete and Delete the branch, with the real runner behind the API."""

import time

import pytest
from starlette.testclient import TestClient

from claude_backlog import paths, tasks
from claude_backlog.runner import Runner
from claude_backlog.server import Service, create_app
from test_runner import FakeInhibitor
from test_server import LOCAL, NoUsage


@pytest.fixture
def board(backlog_home):
    r = Runner(inhibitor=FakeInhibitor(), notifier=lambda title, body: None)
    service = Service(runner_=r, usage=NoUsage(), port=8765)
    with TestClient(create_app(service), base_url=LOCAL) as client:
        client.runner = r
        yield client
    r.stop(now=True)
    r.wait(10)
    service.close()


def act(board, task, action, **more):
    return board.post(f"/api/tasks/{task['id']}/action", json={"action": action, **more})


def until(condition, seconds=15):
    end = time.time() + seconds
    while time.time() < end and not condition():
        time.sleep(0.02)
    return condition()


def run(board):
    assert board.runner.start("run-now")
    board.runner.wait(30)
    assert board.runner.state == "idle"


# --- a running task ---------------------------------------------------------------

REMOVING = ["delete", "archive", "delete-branch"]


@pytest.mark.parametrize("action", REMOVING)
def test_a_running_task_keeps_its_worktree(board, conn, repo, plan, action):
    t = tasks.create(conn, "x", repo)
    plan({"write": {"half.txt": "an hour of work"}, "sleep": True, "sleep_seconds": 20,
          "exit": 0})
    board.runner.start("run-now")
    worktree = paths.worktree_dir(t["id"])
    assert until((worktree / "half.txt").exists)
    r = act(board, t, action)
    assert r.status_code == 400
    assert (worktree / "half.txt").read_text() == "an hour of work"
    now = tasks.get(conn, t["id"])
    assert (now["status"], now["worktree"]) == ("running", str(worktree))


@pytest.mark.parametrize("action", REMOVING)
def test_a_task_that_is_being_started_keeps_its_worktree(board, conn, repo, action):
    # The runner has taken it, but it is not marked as running yet.
    t = tasks.create(conn, "x", repo)
    board.runner.slots[t["id"]] = {"proc": None, "started_at": time.time(),
                                   "run_key": None, "agent": "claude"}
    try:
        r = act(board, t, action)
    finally:
        board.runner.slots.clear()
    assert r.status_code == 400
    assert tasks.get(conn, t["id"])["status"] == "queued"


def test_a_task_that_starts_during_the_request_is_not_removed(conn, repo):
    t = tasks.set_status(conn, tasks.create(conn, "x", repo)["id"], "running")
    for change in (tasks.delete, tasks.archive):
        with pytest.raises(tasks.TaskError, match="running"):
            change(conn, t["id"])
    assert tasks.get(conn, t["id"])["status"] == "running"
