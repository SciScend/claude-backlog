"""An attempt starts and ends in one piece: what I press while a task is being started,
and what is left of an attempt when its end cannot be written or the service dies."""

import json
import sqlite3
import threading
import time

import pytest

from claude_backlog import db, gitops, history, paths, runner, settings, stats, tasks
from conftest import git
from test_keep_work import act, board, run, until  # noqa: F401
from test_runner import make_runner, run_queue  # noqa: F401

DONE = {"exit": 0, "summary": True}


def attempts(conn, task):
    return conn.execute("SELECT * FROM runs WHERE task_id = ? ORDER BY id",
                        (task["id"],)).fetchall()


# --- the start ---------------------------------------------------------------------


@pytest.fixture
def slow_worktree(monkeypatch):
    """git takes long to make the worktree, as in a large repository."""
    class Slow:
        begun, go_on = threading.Event(), threading.Event()

    real = gitops.ensure_worktree

    def ensure_worktree(*args):
        Slow.begun.set()
        assert Slow.go_on.wait(20)
        return real(*args)

    monkeypatch.setattr(gitops, "ensure_worktree", ensure_worktree)
    yield Slow
    Slow.go_on.set()


@pytest.mark.parametrize("action", ["hold", "archive", "delete"])
def test_a_task_that_is_being_started_is_running(board, conn, repo, slow_worktree,  # noqa: F811
                                                 action):
    t = tasks.create(conn, "x", repo)
    board.runner.start("run-now")
    assert slow_worktree.begun.wait(10)
    assert tasks.get(conn, t["id"])["status"] == "running"
    r = act(board, t, action)
    assert (r.status_code, r.json()) == (400, {"error": tasks.RUNNING})
    assert board.patch(f"/api/tasks/{t['id']}", json={"prompt": "y"}).status_code == 400
    slow_worktree.go_on.set()
    board.runner.wait(30)
    # It was refused, so it did not come too late: the task ran as before.
    assert tasks.get(conn, t["id"])["status"] == "done"


@pytest.mark.parametrize("stop, status, says", [
    ("pause", "hold", "because you paused it"), ("stop", "queued", "you pressed Stop now")])
def test_a_task_that_is_being_started_can_be_stopped(board, conn, repo, calls,  # noqa: F811
                                                     slow_worktree, stop, status, says):
    t = tasks.create(conn, "x", repo)
    board.runner.start("run-now")
    assert slow_worktree.begun.wait(10)
    if stop == "pause":
        assert act(board, t, "pause").status_code == 200
    else:
        assert board.post("/api/stop", json={"now": True}).json()["stopped"]
    slow_worktree.go_on.set()
    board.runner.wait(30)
    assert calls() == [], "nightshift was started only to be stopped"
    now = tasks.get(conn, t["id"])
    assert (now["status"], now["attempts"]) == (status, 0)
    assert tasks.is_paused(now) == (stop == "pause")
    assert says in board.get(f"/api/tasks/{t['id']}/log").json()["text"]


@pytest.mark.parametrize("moment", ["the worktree", "just before the limits"])
def test_new_limits_reach_a_task_that_is_being_started(board, conn, repo, calls,  # noqa: F811
                                                       slow_worktree, monkeypatch, moment):
    t = tasks.create(conn, "x", repo)

    def change():
        r = board.put("/api/settings", json={"window_limit": 42})
        assert r.status_code == 200
        r = board.patch(f"/api/tasks/{t['id']}", json={"budget": 7})
        assert r.status_code == 200

    if moment != "the worktree":
        monkeypatch.setattr(runner.forecast, "store", lambda *args: change())
    board.runner.start("run-now")
    assert slow_worktree.begun.wait(10)
    if moment == "the worktree":
        change()
    slow_worktree.go_on.set()
    board.runner.wait(30)
    args = calls()[0]["args"]
    limits = json.loads((paths.task_dir(t["id"]) / "limits.json").read_text())
    assert (limits["window_threshold"], limits["task_budget"]) == (42, 7)
    assert args[args.index("--window-threshold") + 1] == "42"
    assert args[args.index("--task-budget") + 1] == "7"


@pytest.mark.parametrize("change, left", [
    (lambda conn, t: tasks.move(conn, t["id"], "hold"), "hold"),
    (lambda conn, t: tasks.archive(conn, t["id"]), "archived"),
    (lambda conn, t: tasks.delete(conn, t["id"]), None),
    # Another runner, which should not exist, was faster.
    (lambda conn, t: tasks.set_status(conn, t["id"], "running"), "running"),
])
def test_a_task_that_left_the_queue_is_not_started(conn, repo, tmp_path, calls,
                                                   make_runner, monkeypatch,  # noqa: F811
                                                   change, left):
    """The loop has picked it, and its thread has not begun yet."""
    t = tasks.create(conn, "first", repo)
    (tmp_path / "other").mkdir()
    after = tasks.create(conn, "second", tmp_path / "other")
    real = runner.Runner._work

    def work(self, task, finished):
        if task["id"] == t["id"]:
            own = db.connect()
            change(own, t)
            own.close()
        real(self, task, finished)

    monkeypatch.setattr(runner.Runner, "_work", work)
    r = make_runner()
    run_queue(r)
    if left:
        assert tasks.get(conn, t["id"])["status"] == left
    assert not attempts(conn, t) and not paths.worktree_dir(t["id"]).exists()
    # The queue goes on with the others.
    assert tasks.get(conn, after["id"])["status"] == "done"
    assert r.last_stop["reason"] == "the queue is empty"
    assert (r.last_stop["tasks"], len(calls())) == (1, 1)


@pytest.mark.parametrize("change, status, prompt", [
    (lambda conn, t: tasks.move(conn, t["id"], "hold"), "hold", "x"),
    (lambda conn, t: tasks.update(conn, t["id"], {"prompt": "new"}), "running", "new"),
])
def test_a_change_does_not_overwrite_a_start_at_the_same_moment(
        conn, plain_dir, monkeypatch, change, status, prompt):
    """The runner claims the task just after the change has read it: it has to wait, and
    then sees the task as it is after the change."""
    t = tasks.create(conn, "x", plain_dir)
    real, claims, threads = tasks.get, [], []

    def claim():
        own = db.connect()
        claims.append(tasks.claim(own, t["id"]))
        own.close()

    def get(conn, task_id):
        found = real(conn, task_id)
        monkeypatch.setattr(tasks, "get", real)
        threads.append(threading.Thread(target=claim))
        threads[0].start()
        threads[0].join(0.5)
        assert not claims, "it was started between the reading and the writing"
        return found

    monkeypatch.setattr(tasks, "get", get)
    change(conn, t)
    threads[0].join(20)
    now = tasks.get(conn, t["id"])
    assert (now["status"], now["prompt"]) == (status, prompt)
    assert [c and c["prompt"] for c in claims] == [prompt if status == "running" else None]


def test_the_worktrees_of_one_repository_are_made_one_after_another(
        conn, tmp_path, repo, make_runner, monkeypatch):  # noqa: F811
    """git commands on one repository get in each other's way."""
    settings.update(conn, {"parallel": 2})
    for name in ("a.txt", "b.txt"):
        (repo / name).write_text("old\n")
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "files")
    made = [tasks.create(conn, f"Change {name}.", repo) for name in ("a.txt", "b.txt")]
    real, inside, most = gitops.ensure_worktree, [], []

    def ensure_worktree(*args):
        inside.append(1)
        most.append(len(inside))
        time.sleep(0.5)
        inside.pop()
        return real(*args)

    monkeypatch.setattr(gitops, "ensure_worktree", ensure_worktree)
    began = {}
    real_prepare = runner.Runner._run_task

    def run_task(self, conn, task):
        began[task["id"]] = time.monotonic()
        return real_prepare(self, conn, task)

    monkeypatch.setattr(runner.Runner, "_run_task", run_task)
    run_queue(make_runner())
    first, second = (began[t["id"]] for t in made)
    assert abs(first - second) < 0.5, "they did not start together, so this shows nothing"
    assert most == [1, 1]
    assert [tasks.get(conn, t["id"])["status"] for t in made] == ["done", "done"]


# --- the end ------------------------------------------------------------------------


def test_the_end_of_an_attempt_is_written_at_once(conn, plain_dir, plan, make_runner,  # noqa: F811
                                                  monkeypatch):
    """A service that dies at any moment must not leave a finished attempt of a task that
    still counts as running: the next start would run it again."""
    t = tasks.create(conn, "x", plain_dir)
    plan({**DONE, "windows": 2, "ledger": {"weight": 1.5, "spent": 4.0}})
    real, seen, others = db.connect, set(), []

    def connect(path=None):
        """Before each statement, look at the database as another process sees it."""
        watched = real(path)
        other = sqlite3.connect(paths.db_path(), check_same_thread=False)
        others.append(other)

        def look(_sql):
            row = other.execute(
                "SELECT r.ended_at IS NOT NULL, r.exit_code, r.result, r.weight, r.spent, "
                "t.status, t.windows_used, t.attempts "
                "FROM runs r JOIN tasks t ON t.id = r.task_id").fetchone()
            if row:
                seen.add(row)

        watched.set_trace_callback(look)
        return watched

    with monkeypatch.context() as patch:
        patch.setattr(runner.db, "connect", connect)
        run_queue(make_runner())
    for other in others:
        other.close()
    assert tasks.get(conn, t["id"])["status"] == "done"
    assert seen == {(0, None, None, None, None, "running", None, 0),
                    (1, 0, "done", 1.5, 4.0, "done", 2, 1)}


def broken(*args, **kwargs):
    raise sqlite3.OperationalError("database or disk is full")


def test_an_error_after_the_work_closes_the_attempt(board, conn, plain_dir, plan,  # noqa: F811
                                                    monkeypatch):
    t = tasks.create(conn, "x", plain_dir)
    plan({**DONE, "windows": 2, "ledger": {"weight": 1.5, "spent": 4.0}})
    with monkeypatch.context() as patch:
        patch.setattr(runner.steps, "record", broken)
        run(board)
    now = tasks.get(conn, t["id"])
    assert now["status"] == "attention"
    assert now["note"] == ("internal error: database or disk is full; the work had ended "
                           "before it (exit 0), and SUMMARY.md is written")
    [row] = attempts(conn, t)
    assert row["ended_at"] == now["finished_at"]
    assert (row["exit_code"], row["result"]) == (0, "error")
    # What it used counts, and the task shows its report.
    assert (row["weight"], row["spent"], now["windows_used"]) == (1.5, 4.0, 2)
    [card] = board.get("/api/state").json()["tasks"]
    assert card["needs"] == "failed"
    assert board.get(f"/api/tasks/{t['id']}").json()["summary_html"]
    # Nothing counts as running any more, and the task can run again.
    assert stats.collect(conn, 30)["outcomes"][0]["outcome"] == "error"
    assert act(board, t, "retry").status_code == 200
    run(board)
    assert tasks.get(conn, t["id"])["status"] == "done"
    assert [r["result"] for r in attempts(conn, t)] == ["error", "done"]


def test_an_error_before_the_work_closes_the_attempt(conn, plain_dir, calls,
                                                     make_runner, monkeypatch):  # noqa: F811
    t = tasks.create(conn, "x", plain_dir)
    monkeypatch.setattr(runner, "write_limits", broken)
    r = make_runner()
    run_queue(r)
    now = tasks.get(conn, t["id"])
    assert (now["status"], now["note"], now["attempts"]) == (
        "attention", "internal error: database or disk is full", 0)
    [row] = attempts(conn, t)
    assert row["ended_at"] and (row["exit_code"], row["result"]) == (None, "error")
    assert calls() == [] and r.last_stop["reason"] == "the queue is empty"


def test_a_database_that_takes_no_start_stops_the_queue(conn, plain_dir, make_runner,  # noqa: F811
                                                        monkeypatch):
    t = tasks.create(conn, "x", plain_dir)
    monkeypatch.setattr(tasks, "claim", broken)
    r = make_runner()
    run_queue(r)
    assert "disk is full" in r.last_stop["reason"]
    assert tasks.get(conn, t["id"])["status"] == "queued"


# --- after a crash -------------------------------------------------------------------


def cut_short(conn, plain_dir, started, seen, events=()):
    """An attempt that ran when the service died."""
    t = tasks.create(conn, "x", plain_dir)
    tasks.set_status(conn, t["id"], "running")
    log = paths.task_dir(t["id"]) / "logs" / "1.log"
    log.parent.mkdir(parents=True)
    log.with_name("1.events.jsonl").write_text(
        "".join(json.dumps(event) + "\n" for event in events))
    conn.execute("INSERT INTO runs (id, task_id, started_at, log_path, agent) "
                 "VALUES (1, ?, ?, ?, 'claude')", (t["id"], started, str(log)))
    for agent, start, end, state in seen:
        conn.execute("INSERT INTO activity (agent, started_at, ended_at, state) "
                     "VALUES (?, ?, ?, ?)", (agent, start, end, state))
    return t


def test_an_attempt_cut_short_ends_when_it_was_last_seen(conn, plain_dir, tmp_path):
    """The computer was off for three days: its cost belongs to the day it worked."""
    now = time.time()
    died = now - 3 * 86400
    t = cut_short(conn, plain_dir, died - 3600, [
        ("claude", died - 7200, died - 3600.5, "none"),
        ("claude", died - 3600, died - 60, "work"), ("claude", died - 60, died, "wait"),
        ("codex", died, died + 500, "work")],
        [{"time": died - 3500, "event": "session"}])
    (tmp_path / "runs.json").write_text(json.dumps({f"{t['id']}-1": {"weight": 5.0}}))
    assert runner.recover(conn) == [t["id"]]
    [row] = attempts(conn, t)
    assert row["ended_at"] == pytest.approx(died)
    assert (row["result"], row["weight"]) == ("interrupted", 5.0)
    assert row["worked"] == pytest.approx(3600, abs=1)
    assert stats.spend(conn, {})["today"] == 0


@pytest.mark.parametrize("events, end", [
    ([{"time": 1500, "event": "session"}, {"time": 1700, "event": "action"}], 1700),
    ([], 1000)])
def test_without_a_look_at_it_the_last_event_is_its_end(conn, plain_dir, events, end):
    t = cut_short(conn, plain_dir, 1000, [("claude", 100, 900, "work")], events)
    runner.recover(conn)
    assert attempts(conn, t)[0]["ended_at"] == end


def test_the_restart_after_a_crash_is_one_step_too(conn, plain_dir, monkeypatch):
    t = cut_short(conn, plain_dir, 1000, [("claude", 1000, 1800, "work")])
    with monkeypatch.context() as patch:
        patch.setattr(history, "figures", broken)
        with pytest.raises(sqlite3.OperationalError):
            runner.recover(conn)
    assert tasks.get(conn, t["id"])["status"] == "running"
    assert attempts(conn, t)[0]["ended_at"] is None
    assert runner.recover(conn) == [t["id"]]
