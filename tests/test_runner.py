import json
import os
import sqlite3
import threading
import time
from pathlib import Path

import pytest

from claude_backlog import db, paths, report, runner, settings, tasks
from claude_backlog.runner import Runner, map_exit
from claude_backlog.usage import read_events, worked_seconds
from conftest import git


class FakeInhibitor:
    available = True

    def __init__(self):
        self.started = 0
        self.stopped = 0

    def start(self, why):
        self.started += 1
        return True

    def stop(self):
        self.stopped += 1


@pytest.fixture
def make_runner():
    notes = []

    def make():
        r = Runner(inhibitor=FakeInhibitor(), notifier=lambda t, b: notes.append(b))
        r.notes = notes
        return r
    return make


# An attempt that ends unfinished and is followed by another one in the same run:
# I raised the number of windows just as it ended.
UNFINISHED = {"exit": 4, "windows": 1}


def run_queue(r, trigger="run-now", until=None):
    assert r.start(trigger, until)
    r.wait(30)
    assert r.state == "idle"


@pytest.mark.parametrize("code, summary, windows, expected", [
    (0, True, 1, ("done", "done", True, False)),
    (0, False, 1, ("attention", "attention", True, False)),
    (1, False, 1, ("attention", "attention", True, False)),
    (2, False, 1, ("attention", "attention", True, False)),
    (3, False, 1, ("limit", "queued", False, True)),
    (4, False, 1, ("deferred", "queued", True, False)),
    (4, False, 3, ("attention", "attention", True, False)),
    (5, False, 1, ("usage-unknown", "queued", False, True)),
    (6, False, 1, ("week-ended", "queued", False, True)),
    (7, False, 1, ("budget", "queued", False, False)),
    (8, False, 1, ("attention", "attention", True, False)),  # a 5-hour budget: never set
    (130, False, 1, ("interrupted", "queued", False, True)),
    (runner.PAUSED, False, 1, ("paused", "hold", False, False)),
    (-9, False, 1, ("attention", "attention", True, False)),
])
def test_map_exit(code, summary, windows, expected):
    m = map_exit(code, summary, windows, 3)
    assert (m.result, m.status, m.counted, m.stop_queue) == expected


def test_a_task_runs_on_its_own_branch(conn, repo, plan, calls, make_runner):
    task = tasks.create(conn, "Add work", repo)
    plan({"exit": 0, "summary": True, "commit": True})
    r = make_runner()
    run_queue(r)

    done = tasks.get(conn, task["id"])
    assert done["status"] == "done"
    assert done["attempts"] == 1
    assert done["branch"] == f"backlog/{task['id']}"
    assert done["finished_at"]
    # The work is on the branch, not in my working copy.
    assert not (repo / "work.txt").exists()
    assert git(repo, "log", "--format=%s", "main..backlog/" + task["id"]) == "fake work"
    assert git(repo, "branch", "--show-current") == "main"

    call = calls()[0]
    assert call["cwd"] == str(paths.worktree_dir(task["id"]))
    args = call["args"]
    assert args[args.index("-t") + 1] == "100"
    assert args[args.index("-w") + 1] == "6"
    assert args[args.index("--status-file") + 1].endswith("nightshift-status.md")
    prompt = (paths.task_dir(task["id"]) / "prompt.md").read_text()
    assert "on the branch backlog/" in prompt
    assert r.inhibitor.started == 1 and r.inhibitor.stopped == 1
    assert r.last_stop["reason"] == "the queue is empty"
    assert "1 done" in r.notes[0]
    assert list(paths.reports_dir().glob("*.md"))


def test_leftover_changes_are_committed(conn, repo, plan, make_runner):
    task = tasks.create(conn, "x", repo)
    plan({**UNFINISHED, "dirty": True}, {"exit": 3})
    run_queue(make_runner())
    subjects = git(repo, "log", "--format=%s", "main..backlog/" + task["id"])
    assert "left uncommitted" in subjects
    t = tasks.get(conn, task["id"])
    assert t["status"] == "queued"
    assert t["attempts"] == 1


def test_scratch_and_big_files_stay_out_of_the_branch(conn, repo, plan, make_runner,
                                                     monkeypatch):
    # 2026-11-30: the leftover commit put 134 files (82 MB) of agents'
    # .tmp-* folders into a task's branch.
    monkeypatch.setattr(runner.gitops, "MAX_LEFTOVER_BYTES", 100)
    task = tasks.create(conn, "x", repo)
    plan({**UNFINISHED, "dirty": True, "write": {
        "ai/case/judge/.tmp-laws/npk.txt": "law\n",
        "notes/tmp/scratch.md": "scratch\n",
        "video.bin": "x" * 500,
    }}, {"exit": 3})
    run_queue(make_runner())
    branch = "backlog/" + task["id"]
    files = git(repo, "ls-tree", "-r", "--name-only", branch).splitlines()
    assert "left-over.txt" in files
    assert not [f for f in files if "tmp" in f or f == "video.bin"]
    t = tasks.get(conn, task["id"])
    assert (paths.worktree_dir(task["id"]) / "ai/case/judge/.tmp-laws/npk.txt").exists()
    assert "3 temporary or big new file(s) not committed" in t["note"]
    assert "ai/case/judge/.tmp-laws" in t["note"]


def test_only_scratch_left_makes_no_commit(conn, repo, plan, make_runner):
    task = tasks.create(conn, "x", repo)
    plan({**UNFINISHED, "commit": True, "write": {".tmp-agent/x.txt": "x\n"}}, {"exit": 3})
    run_queue(make_runner())
    subjects = git(repo, "log", "--format=%s", "main..backlog/" + task["id"])
    assert subjects == "fake work"
    assert "not committed" in tasks.get(conn, task["id"])["note"]


def test_a_later_attempt_reuses_the_branch(conn, repo, plan, make_runner):
    task = tasks.create(conn, "x", repo)
    plan({**UNFINISHED, "commit": True}, {"exit": 0, "summary": True, "commit": True})
    run_queue(make_runner())
    t = tasks.get(conn, task["id"])
    assert t["status"] == "done"
    assert t["attempts"] == 2
    log = git(repo, "log", "--format=%s", "main..backlog/" + task["id"]).splitlines()
    assert log == ["fake work", "fake work"]


def test_weekly_limit_stops_the_queue(conn, plain_dir, plan, calls, make_runner):
    first = tasks.create(conn, "first", plain_dir)
    second = tasks.create(conn, "second", plain_dir)
    plan({"exit": 3})
    r = make_runner()
    run_queue(r)
    assert len(calls()) == 1
    assert tasks.get(conn, first["id"])["status"] == "queued"
    assert tasks.get(conn, first["id"])["attempts"] == 0
    assert tasks.get(conn, second["id"])["status"] == "queued"
    assert r.last_stop["reason"] == "the week is used up"
    assert r.last_stop["used_up"] == ["claude"]


def test_another_end_of_the_run_is_not_a_used_up_week(conn, plain_dir, plan, make_runner):
    tasks.create(conn, "x", plain_dir)
    plan({"exit": 0, "summary": True})
    r = make_runner()
    run_queue(r)
    assert r.last_stop["used_up"] == []


@pytest.fixture
def quick_usage_retry(monkeypatch):
    monkeypatch.setattr(runner, "USAGE_RETRY_SECONDS", 0.2)


def test_usage_unknown_is_tried_again_later(conn, plain_dir, plan, calls, make_runner,
                                            quick_usage_retry):
    # 2026-11-27: no DNS for a while stopped the queue until started by hand.
    task = tasks.create(conn, "first", plain_dir)
    plan({"exit": 5}, {"exit": 0, "summary": True})
    r = make_runner()
    run_queue(r)
    assert len(calls()) == 2
    assert tasks.get(conn, task["id"])["status"] == "done"
    assert r.paused_until is None


def test_usage_unknown_stops_the_queue_after_the_retries(conn, plain_dir, plan, calls,
                                                         make_runner, quick_usage_retry):
    tasks.create(conn, "first", plain_dir)
    tasks.create(conn, "second", plain_dir)
    plan(*[{"exit": 5}] * (runner.USAGE_RETRIES + 1))
    r = make_runner()
    run_queue(r)
    assert len(calls()) == runner.USAGE_RETRIES + 1
    assert r.last_stop["reason"] == "weekly usage could not be read"


def test_the_first_wait_for_usage_is_told_at_once(conn, plain_dir, plan, make_runner,
                                                   quick_usage_retry):
    tasks.create(conn, "first", plain_dir)
    plan({"exit": 5}, {"exit": 0, "summary": True})
    r = make_runner()
    run_queue(r)
    waits = [n for n in r.notes if n.startswith("Weekly usage could not be read; trying")]
    assert len(waits) == 1


def _wait_until_running(r, task_id, timeout=10):
    deadline = time.time() + timeout
    while time.time() < deadline:
        slot = r.slots.get(task_id)
        if slot and slot.get("proc"):
            return
        time.sleep(0.05)
    raise AssertionError("the task did not start")


def last_log(conn, task_id) -> str:
    row = conn.execute("SELECT log_path FROM runs WHERE task_id = ? ORDER BY id DESC",
                       (task_id,)).fetchone()
    return Path(row["log_path"]).read_text()


def test_back_stops_a_task_that_only_waits(conn, plain_dir, plan, calls, make_runner,
                                           monkeypatch):
    # 2026-12-02: back at 15:34 with "finish the current task", and the task
    # waiting for the usage endpoint would have started a session at 16:07.
    monkeypatch.setattr(runner, "WAIT_CHECK_SECONDS", 0)
    task = tasks.create(conn, "waits", plain_dir)
    plan({"sleep": True, "sleep_seconds": 20, "exit": 0, "summary": True,
          "wait": {"reason": "usage-endpoint", "minutes": 47}})
    r = make_runner()
    assert r.start("away")
    _wait_until_running(r, task["id"])
    started = time.time()
    r.stop(now=False, cause="back")
    r.wait(15)
    assert r.state == "idle"
    assert time.time() - started < 10
    assert tasks.get(conn, task["id"])["status"] == "queued"
    assert tasks.get(conn, task["id"])["attempts"] == 0
    assert r.last_stop["reason"] == "you came back"
    log = last_log(conn, task["id"])
    assert log.splitlines()[-1].endswith(
        "claude-backlog stopped this task because you came back and it was only "
        "waiting (usage-endpoint); it is back in the queue.")


def test_back_lets_a_working_task_finish(conn, plain_dir, plan, make_runner, monkeypatch):
    monkeypatch.setattr(runner, "WAIT_CHECK_SECONDS", 0)
    task = tasks.create(conn, "works", plain_dir)
    plan({"sleep": True, "sleep_seconds": 1.5, "exit": 0, "summary": True})
    r = make_runner()
    assert r.start("away")
    _wait_until_running(r, task["id"])
    r.stop(now=False, cause="back")
    r.wait(15)
    assert tasks.get(conn, task["id"])["status"] == "done"


def test_stop_now_ends_the_wait_for_usage(conn, plain_dir, plan, calls, make_runner,
                                          monkeypatch):
    monkeypatch.setattr(runner, "USAGE_RETRY_SECONDS", 3600)
    tasks.create(conn, "first", plain_dir)
    plan({"exit": 5})
    r = make_runner()
    assert r.start("run-now")
    deadline = time.time() + 10
    while not r.paused_until and time.time() < deadline:
        time.sleep(0.05)
    assert r.status()["paused_until"]
    r.stop(now=True)
    r.wait(10)
    assert r.state == "idle"
    assert r.paused_until is None
    assert len(calls()) == 1


def test_an_unfinished_task_keeps_its_place(conn, plain_dir, plan, calls, make_runner):
    big = tasks.create(conn, "big", plain_dir, priority="high")
    small = tasks.create(conn, "small", plain_dir)
    plan(UNFINISHED, {"exit": 0, "summary": True}, {"exit": 0, "summary": True})
    run_queue(make_runner())
    order = [c["args"][c["args"].index("-f") + 1].split("/")[-2] for c in calls()]
    assert order == [big["id"], big["id"], small["id"]]


def test_failures_move_on_to_the_next_task(conn, plain_dir, plan, make_runner):
    bad = tasks.create(conn, "bad", plain_dir)
    good = tasks.create(conn, "good", plain_dir)
    plan({"exit": 1}, {"exit": 0, "summary": True})
    run_queue(make_runner())
    assert tasks.get(conn, bad["id"])["status"] == "attention"
    assert tasks.get(conn, good["id"])["status"] == "done"


def test_exit_0_without_summary_needs_attention(conn, plain_dir, plan, make_runner):
    t = tasks.create(conn, "x", plain_dir)
    plan({"exit": 0})
    run_queue(make_runner())
    t = tasks.get(conn, t["id"])
    assert t["status"] == "attention"
    assert "SUMMARY.md" in t["note"]


def test_rejected_options_keep_the_console_as_the_log(conn, plain_dir, plan,
                                                      make_runner):
    t = tasks.create(conn, "x", plain_dir)
    plan({"rejected": "unrecognized arguments: --task-budget 15"})
    run_queue(make_runner())
    assert tasks.get(conn, t["id"])["status"] == "attention"
    log_path = conn.execute("SELECT log_path FROM runs WHERE task_id = ?",
                            (t["id"],)).fetchone()["log_path"]
    assert log_path.endswith(".console.log")
    assert "unrecognized arguments: --task-budget" in Path(log_path).read_text()


def test_non_git_task_runs_in_place(conn, plain_dir, plan, calls, make_runner):
    t = tasks.create(conn, "x", plain_dir)
    plan({"exit": 0, "summary": True})
    run_queue(make_runner())
    assert calls()[0]["cwd"] == str(plain_dir)
    assert tasks.get(conn, t["id"])["branch"] is None


def test_running_again_keeps_the_old_summary_aside(conn, plain_dir, plan, make_runner):
    t = tasks.create(conn, "x", plain_dir)
    plan({"exit": 0, "summary": True}, {"exit": 0})
    run_queue(make_runner())
    tasks.move(conn, t["id"], "queued")
    run_queue(make_runner())
    assert tasks.get(conn, t["id"])["status"] == "attention"
    assert list(paths.task_dir(t["id"]).glob("SUMMARY-*.md"))


def test_stop_now_puts_the_task_back(conn, plain_dir, plan, make_runner):
    t = tasks.create(conn, "x", plain_dir)
    tasks.create(conn, "y", plain_dir)
    plan({"sleep": True})
    r = make_runner()
    assert r.start("run-now")
    wait_for_proc(r, t["id"])
    assert r.stop(now=True)
    r.wait(20)
    assert r.state == "idle"
    task = tasks.get(conn, t["id"])
    assert task["status"] == "queued"
    assert task["attempts"] == 0
    assert last_log(conn, t["id"]).splitlines()[-1].endswith(
        "claude-backlog stopped this task because you pressed Stop now; "
        "it is back in the queue.")
    assert r.last_stop["reason"] == "stopped by you"


def test_stop_after_the_task(conn, plain_dir, plan, calls, make_runner):
    tasks.create(conn, "x", plain_dir)
    tasks.create(conn, "y", plain_dir)
    plan({"sleep": True})
    r = make_runner()
    r.start("run-now")
    deadline = time.time() + 10
    while not any(s["proc"] for s in r.slots.values()) and time.time() < deadline:
        time.sleep(0.05)
    r.stop(now=False)
    r.wait(30)
    assert len(calls()) == 1


def test_until_in_the_past_starts_nothing(conn, plain_dir, calls, make_runner):
    tasks.create(conn, "x", plain_dir)
    r = make_runner()
    run_queue(r, until=time.time() - 1)
    assert calls() == []
    assert "until" in r.last_stop["reason"]


def test_run_now_takes_over_an_away_run(make_runner, conn, plain_dir, plan):
    tasks.create(conn, "x", plain_dir)
    plan({"sleep": True})
    r = make_runner()
    r.start("away")
    assert not r.start("away")
    assert r.start("run-now")
    assert r.trigger == "run-now"
    r.stop(now=True)
    r.wait(20)


@pytest.mark.parametrize("trigger, cause", [("away", "back"), ("run-now", "you")])
def test_run_now_while_the_queue_is_stopping_starts_nothing(conn, plain_dir, plan,
                                                            make_runner, trigger, cause):
    task = tasks.create(conn, "x", plain_dir)
    plan({"sleep": True, "sleep_seconds": 20})
    r = make_runner()
    assert r.start(trigger)
    _wait_until_running(r, task["id"])
    r.stop(now=True, cause=cause)
    assert not r.start("run-now")
    said = r.begin("run-now", go_on=True)
    assert not said["started"] and not said["running"]
    assert "stopping" in said["message"]
    assert r.trigger == trigger and r.stop_mode == "now"
    r.wait(20)
    assert r.last_stop["reason"] == ("you came back" if cause == "back"
                                     else "stopped by you")


def test_run_now_at_the_very_end_of_a_run_starts_nothing(conn, make_runner):
    """The run has ended, but its report and notification are still on their way."""
    r = make_runner()
    said = []
    r.notifier = lambda title, body: said.append(r.begin("run-now", go_on=True))
    assert r.start("away")
    r.wait(10)
    assert [(s["started"], s["running"]) for s in said] == [(False, False)]
    assert r.state == "idle"


@pytest.mark.parametrize("cause", ["you", "back"])
def test_keep_running_takes_back_stop_after_this_task(conn, plain_dir, plan, calls,
                                                      make_runner, cause):
    first = tasks.create(conn, "x", plain_dir)
    second = tasks.create(conn, "y", plain_dir)
    plan({"sleep": True, "sleep_seconds": 2, "exit": 0, "summary": True},
         {"exit": 0, "summary": True})
    r = make_runner()
    assert r.start("away")
    _wait_until_running(r, first["id"])
    r.stop(cause=cause)
    time.sleep(0.7)  # the loop has seen the stop
    said = r.begin("run-now", go_on=True)
    assert said["started"] and said["running"] and "keeps running" in said["message"]
    status = r.status()
    assert (status["state"], status["trigger"], status["stop_mode"]) == (
        "running", "run-now", None)
    r.wait(30)
    assert len(calls()) == 2
    assert tasks.get(conn, second["id"])["status"] == "done"
    assert r.last_stop["reason"] == "the queue is empty"


def test_keep_running_also_when_a_waiting_task_was_just_stopped(
        conn, plain_dir, plan, calls, make_runner, monkeypatch):
    """Coming back stopped the task that only waited; I took that back before its
    nightshift had ended."""
    monkeypatch.setattr(runner, "WAIT_CHECK_SECONDS", 0)
    task = tasks.create(conn, "waits", plain_dir)
    plan({"sleep": True, "sleep_seconds": 20, "exit": 0, "summary": True,
          "wait": {"reason": "usage-endpoint", "minutes": 47}},
         {"exit": 0, "summary": True})
    r = make_runner()
    interrupt = r._interrupt

    def take_back_first(proc):
        assert r.begin("run-now", go_on=True)["started"]
        interrupt(proc)

    monkeypatch.setattr(r, "_interrupt", take_back_first)
    assert r.start("away")
    _wait_until_running(r, task["id"])
    r.stop(cause="back")
    r.wait(30)
    assert len(calls()) == 2
    assert tasks.get(conn, task["id"])["status"] == "done"


def test_only_run_now_of_the_queue_takes_back_a_stop(conn, plain_dir, plan, make_runner):
    """Resume, or Run now on one task, leaves "Stop after this task" as it is."""
    task = tasks.create(conn, "x", plain_dir)
    plan({"sleep": True, "sleep_seconds": 20})
    r = make_runner()
    assert r.start("away")
    _wait_until_running(r, task["id"])
    r.stop()
    assert not r.resume(task["id"])
    status = r.status()
    assert (status["trigger"], status["stop_mode"]) == ("away", "after")
    said = r.begin("away")
    assert not said["started"] and "stops after" in said["message"]
    r.stop(now=True)
    r.wait(20)


def test_run_now_on_a_queue_that_i_started_changes_nothing(conn, plain_dir, plan,
                                                           make_runner):
    task = tasks.create(conn, "x", plain_dir)
    plan({"sleep": True, "sleep_seconds": 20})
    r = make_runner()
    assert r.start("run-now")
    _wait_until_running(r, task["id"])
    said = r.begin("run-now", until=time.time() + 60, go_on=True)
    assert not said["started"] and said["running"]
    assert "runs already" in said["message"] and r.until is None
    r.stop(now=True)
    r.wait(20)


def test_recover_puts_running_tasks_back(conn, plain_dir):
    t = tasks.create(conn, "x", plain_dir)
    tasks.set_status(conn, t["id"], "running")
    conn.execute("INSERT INTO runs (task_id, started_at) VALUES (?, 1)", (t["id"],))
    assert runner.recover(conn) == [t["id"]]
    task = tasks.get(conn, t["id"])
    assert task["status"] == "queued"
    assert "service stopped" in task["note"]
    row = conn.execute("SELECT result, ended_at FROM runs").fetchone()
    assert row["result"] == "interrupted" and row["ended_at"]


def test_a_worktree_that_cannot_be_made_needs_attention(conn, repo, make_runner):
    t = tasks.create(conn, "x", repo)
    tasks.update(conn, t["id"], {"base_branch": "no-such-branch"})
    run_queue(make_runner())
    task = tasks.get(conn, t["id"])
    assert task["status"] == "attention"
    assert "worktree" in task["note"]


def test_a_drafting_task_never_runs(conn, plain_dir, calls, make_runner):
    tasks.create(conn, None, plain_dir, description="Claude writes this one")
    r = make_runner()
    run_queue(r)
    assert calls() == []


# Several tasks at once


def task_of(call):
    return call["args"][call["args"].index("-f") + 1].split("/")[-2]


def spans(tmp_path):
    """When each fake nightshift started and ended, by task id."""
    starts, ends = {}, {}
    for line in (tmp_path / "calls.jsonl").read_text().splitlines():
        call = json.loads(line)
        starts[task_of(call)] = call["start"]
    for line in (tmp_path / "calls.jsonl.ends").read_text().splitlines():
        end = json.loads(line)
        ends[end["task"]] = end["end"]
    return {t: (starts[t], ends[t]) for t in starts}


def overlap(a, b):
    return a[0] < b[1] and b[0] < a[1]


SLOW_DONE = {"sleep": True, "sleep_seconds": 1, "exit": 0, "summary": True}


def test_tasks_run_at_the_same_time(conn, tmp_path, task_plans, make_runner):
    settings.update(conn, {"parallel": 2})
    folders = [tmp_path / n for n in ("one", "two", "three")]
    for f in folders:
        f.mkdir()
    made = [tasks.create(conn, f.name, f) for f in folders]
    task_plans({t["id"]: [SLOW_DONE] for t in made})
    r = make_runner()
    run_queue(r)
    assert all(tasks.get(conn, t["id"])["status"] == "done" for t in made)
    times = spans(tmp_path)
    a, b, c = (times[t["id"]] for t in made)
    assert overlap(a, b)
    # The third waited for a free slot.
    assert c[0] >= min(a[1], b[1]) - 0.05
    assert r.last_stop["tasks"] == 3


def test_tasks_in_the_same_plain_folder_never_overlap(conn, tmp_path, plain_dir,
                                                      task_plans,
                                                      make_runner):
    settings.update(conn, {"parallel": 2})
    inner = plain_dir / "sub"
    inner.mkdir()
    first = tasks.create(conn, "first", plain_dir)
    second = tasks.create(conn, "second", inner)
    task_plans({first["id"]: [SLOW_DONE], second["id"]: [SLOW_DONE]})
    run_queue(make_runner())
    times = spans(tmp_path)
    assert not overlap(times[first["id"]], times[second["id"]])


def test_tasks_of_one_repository_run_together_on_their_own_branches(
        conn, tmp_path, repo, task_plans, make_runner):
    settings.update(conn, {"parallel": 2})
    for name in ("a.txt", "b.txt"):
        (repo / name).write_text("old\n")
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "files")
    a = tasks.create(conn, "Change a.txt.", repo)
    b = tasks.create(conn, "Change b.txt.", repo)
    step = dict(SLOW_DONE, commit=True, dirty=True)
    task_plans({a["id"]: [dict(step, file="a.txt")], b["id"]: [dict(step, file="b.txt")]})
    run_queue(make_runner())
    times = spans(tmp_path)
    assert overlap(times[a["id"]], times[b["id"]])
    for t, name in ((a, "a.txt"), (b, "b.txt")):
        assert tasks.get(conn, t["id"])["status"] == "done"
        files = git(repo, "diff", "--name-only", "main", "backlog/" + t["id"])
        assert sorted(files.splitlines()) == sorted(["left-over.txt", name])


def test_stop_now_puts_every_running_task_back(conn, tmp_path, task_plans, make_runner):
    settings.update(conn, {"parallel": 2})
    made = []
    for name in ("one", "two"):
        (tmp_path / name).mkdir()
        made.append(tasks.create(conn, name, tmp_path / name))
    task_plans({t["id"]: [{"sleep": True, "sleep_seconds": 5}] for t in made})
    r = make_runner()
    r.start("run-now")
    for t in made:
        wait_for_proc(r, t["id"])
    assert len(r.status()["tasks"]) == 2
    r.stop(now=True)
    r.wait(20)
    assert r.state == "idle"
    for t in made:
        task = tasks.get(conn, t["id"])
        assert task["status"] == "queued"
        assert task["attempts"] == 0
    assert r.last_stop["reason"] == "stopped by you"


def test_the_weekly_limit_starts_no_new_task(conn, tmp_path, task_plans, calls,
                                            make_runner):
    settings.update(conn, {"parallel": 2})
    made = []
    for name in ("one", "two", "three"):
        (tmp_path / name).mkdir()
        made.append(tasks.create(conn, name, tmp_path / name))
    task_plans({made[0]["id"]: [{"exit": 3}], made[1]["id"]: [SLOW_DONE]})
    r = make_runner()
    run_queue(r)
    assert len(calls()) == 2
    assert tasks.get(conn, made[1]["id"])["status"] == "done"
    assert tasks.get(conn, made[2]["id"])["status"] == "queued"
    assert r.last_stop["reason"] == "the week is used up"


@pytest.mark.parametrize("own, leftover, expected_budget, old_window_budget", [
    (None, False, "25", None),
    (30, True, "30", None),
    (None, True, "25", 40),  # from when a task could have a 5-hour budget
])
def test_the_budget_is_passed_to_nightshift(conn, plain_dir, calls, make_runner, own,
                                            leftover, expected_budget,
                                            old_window_budget):
    t = tasks.create(conn, "x", plain_dir, budget=own, use_leftover=leftover)
    if old_window_budget:
        conn.execute("INSERT INTO settings VALUES ('window_budget', ?)",
                     (json.dumps(old_window_budget),))
    run_queue(make_runner())
    args = calls()[0]["args"]
    assert args[args.index("--run-id") + 1].startswith(t["id"] + "-")
    assert args[args.index("--task-key") + 1] == t["id"]
    assert args[args.index("--task-budget") + 1] == expected_budget
    assert args[args.index("--keep") + 1] == "auto"
    assert "--reserve" not in args and "--keep-since" not in args
    assert ("--use-leftover" in args) == leftover
    # The common ceilings, which hold during a session, and a little early.
    assert args[args.index("--window-threshold") + 1] == "80"
    assert args[args.index("--window-margin") + 1] == "3"
    assert args[args.index("--week-margin") + 1] == "1"
    assert args[args.index("--min-week-left") + 1] == "2"
    assert "--hard-stop" in args
    assert "--window-budget" not in args
    assert "--spend" not in args and "--week-of" not in args
    limits = json.loads(Path(args[args.index("--limits-file") + 1]).read_text())
    assert limits == {"threshold": 100.0, "keep": "auto", "keep_since": None,
                      "task_budget": float(expected_budget), "use_leftover": leftover,
                      "window_threshold": 80.0,
                      "max_windows": 6, "window_margin": 3.0, "week_margin": 1.0}


@pytest.mark.parametrize("agent", ["claude", "codex"])
def test_a_saved_never_above_for_the_week_has_no_effect(conn, plain_dir, calls,
                                                        make_runner, agent):
    """The tasks may use all of the week that is not kept for me."""
    conn.executemany("INSERT INTO settings VALUES (?, '60.0')",
                     [("threshold",), ("codex_threshold",)])
    tasks.create(conn, "x", plain_dir, agent=agent)
    run_queue(make_runner())
    args = calls()[0]["args"]
    assert args[args.index("--agent") + 1] == agent
    assert args[args.index("-t") + 1] == "100"
    limits = json.loads(Path(args[args.index("--limits-file") + 1]).read_text())
    assert limits["threshold"] == 100
    if agent == "claude":
        assert args[args.index("--keep") + 1] == limits["keep"] == "auto"
        assert "reserve" not in limits, "one of before that still runs keeps its share"
    else:
        assert args[args.index("--reserve") + 1] == "50"
        assert limits["reserve"] == 50 and "keep" not in limits


def test_what_i_keep_by_hand_is_passed_with_the_time_i_set_it(conn, plain_dir, calls,
                                                              make_runner):
    since = settings.update(conn, {"keep": 32.5})["keep_since"]
    tasks.create(conn, "x", plain_dir)
    run_queue(make_runner())
    args = calls()[0]["args"]
    assert args[args.index("--keep") + 1] == "32.5"
    assert float(args[args.index("--keep-since") + 1]) == pytest.approx(since, abs=0.001)
    limits = json.loads(Path(args[args.index("--limits-file") + 1]).read_text())
    assert (limits["keep"], limits["keep_since"]) == (32.5, since)


def test_a_spent_budget_rests_the_task_and_the_queue_goes_on(conn, tmp_path, task_plans,
                                                             calls, make_runner):
    made = []
    for name in ("one", "two"):
        (tmp_path / name).mkdir()
        made.append(tasks.create(conn, name, tmp_path / name))
    task_plans({made[0]["id"]: [{"exit": 7}]})
    r = make_runner()
    before = time.time()
    run_queue(r, until=time.time() + 60)
    assert len(calls()) == 2
    first = tasks.get(conn, made[0]["id"])
    assert (first["status"], first["attempts"]) == ("queued", 0)
    assert first["rest_until"] >= before + runner.REST_FALLBACK_SECONDS
    assert tasks.get(conn, made[1]["id"])["status"] == "done"
    assert "rest" in r.last_stop["reason"]


def test_a_spent_budget_frees_the_slot_until_nightshifts_time(conn, tmp_path, plan,
                                                              calls, make_runner):
    made = []
    for name in ("one", "two"):
        (tmp_path / name).mkdir()
        made.append(tasks.create(conn, name, tmp_path / name))
    reset = time.time() + 2.5
    (tmp_path / "runs.json").write_text(json.dumps(
        {f"{made[0]['id']}-1": {"spent": 3.0, "retry_at": reset}}))
    plan({"exit": 7, "session_id": "s-1"}, {"exit": 0, "summary": True},
         {"exit": 0, "summary": True})
    r = make_runner()
    assert r.start("run-now")
    deadline = time.time() + 10
    while tasks.get(conn, made[1]["id"])["status"] != "done" and time.time() < deadline:
        time.sleep(0.02)
    first = tasks.get(conn, made[0]["id"])
    assert (first["status"], first["attempts"]) == ("queued", 0)
    assert first["rest_until"] == reset
    assert first["note"] == "weekly budget or model limit reached"
    r.wait(30)
    assert [Path(c["cwd"]).name for c in calls()] == ["one", "two", "one"]
    assert calls()[2]["start"] >= reset
    assert resumed(calls()[2]) == "s-1", "the same session goes on after the rest"
    first = tasks.get(conn, made[0]["id"])
    assert first["status"] == "done" and first["rest_until"] is None


def test_the_run_waits_for_a_resting_task(conn, plain_dir, plan, calls, make_runner):
    task = tasks.create(conn, "x", plain_dir)
    tasks.set_status(conn, task["id"], "queued", rest_until=time.time() + 0.5)
    plan({"exit": 0, "summary": True})
    r = make_runner()
    run_queue(r)
    assert len(calls()) == 1
    assert tasks.get(conn, task["id"])["status"] == "done"


@pytest.mark.parametrize("change", [{"budget": 40}, {"model": "sonnet"}])
def test_a_new_budget_or_model_ends_the_rest(conn, plain_dir, change):
    task = tasks.create(conn, "x", plain_dir)
    tasks.set_status(conn, task["id"], "queued", rest_until=time.time() + 3600)
    assert tasks.runnable(conn) == []
    tasks.update(conn, task["id"], change)
    assert [t["id"] for t in tasks.runnable(conn)] == [task["id"]]


def test_the_end_of_the_week_stops_the_queue(conn, tmp_path, task_plans, calls,
                                            make_runner):
    made = []
    for name in ("one", "two"):
        (tmp_path / name).mkdir()
        made.append(tasks.create(conn, name, tmp_path / name))
    task_plans({made[0]["id"]: [{"exit": 6}]})
    r = make_runner()
    run_queue(r)
    assert len(calls()) == 1
    task = tasks.get(conn, made[0]["id"])
    assert (task["status"], task["attempts"]) == ("queued", 0)
    assert tasks.get(conn, made[1]["id"])["status"] == "queued"
    assert r.last_stop["reason"] == "the weekly limit reset, the new week is left alone"


UPDATED = "claude-backlog was updated: restart the service"


def update_the_program(conn):
    """A command of a newer version migrated the database under the running service."""
    conn.execute("UPDATE meta SET schema_version = schema_version + 1")


def test_a_newer_database_ends_the_run_and_says_why(conn, plain_dir, calls, make_runner):
    task = tasks.create(conn, "x", plain_dir)
    update_the_program(conn)
    r = make_runner()
    run_queue(r)
    assert r.last_stop["reason"] == UPDATED
    assert r.notes == [f"Stopped: {UPDATED}."]
    assert calls() == []
    assert tasks.get(conn, task["id"])["status"] == "queued"
    # Nor does it hang the next time, and it does not say it twice.
    run_queue(r, trigger="away")
    assert not r.stop(now=True)
    assert len(r.notes) == 1


def test_a_database_that_gets_newer_during_a_run_stops_the_queue(
        conn, tmp_path, task_plans, calls, make_runner):
    settings.update(conn, {"parallel": 2})
    (tmp_path / "one").mkdir()
    (tmp_path / "two").mkdir()
    running = tasks.create(conn, "one", tmp_path / "one")
    task_plans({running["id"]: [{"sleep": True, "sleep_seconds": 2, "exit": 0,
                                 "summary": True}]})
    r = make_runner()
    assert r.start("run-now")
    wait_for_proc(r, running["id"])
    update_the_program(conn)
    waiting = tasks.create(conn, "two", tmp_path / "two")
    r.wait(20)
    assert r.state == "idle" and r.slots == {}
    # The task that ran finished; the other one was not touched.
    assert tasks.get(conn, running["id"])["status"] == "done"
    left = tasks.get(conn, waiting["id"])
    assert (left["status"], left["attempts"], left["note"]) == ("queued", 0, None)
    assert [task_of(call) for call in calls()] == [running["id"]]
    assert r.last_stop["reason"] == UPDATED
    assert r.last_stop["tasks"] == 1
    text = report.latest().read_text()
    assert f"Stopped: {UPDATED}." in text
    assert f"- two (`{waiting['id']}`" in text


def test_a_database_that_cannot_be_opened_stops_the_queue(conn, plain_dir, calls,
                                                          make_runner, monkeypatch):
    task = tasks.create(conn, "x", plain_dir)
    real = db.connect

    def connect(path=None):
        if threading.current_thread().name.startswith("backlog-" + task["id"]):
            raise sqlite3.OperationalError("disk I/O error")
        return real(path)

    monkeypatch.setattr(db, "connect", connect)
    r = make_runner()
    run_queue(r)
    assert r.last_stop["reason"] == "the database could not be opened: disk I/O error"
    assert calls() == []
    assert tasks.get(conn, task["id"])["status"] == "queued"


def test_what_an_attempt_spent_is_recorded(conn, tmp_path, plain_dir, calls,
                                           make_runner):
    t = tasks.create(conn, "x", plain_dir)
    (tmp_path / "runs.json").write_text(json.dumps(
        {f"{t['id']}-1": {"spent": 3.5, "cap": None, "active": False,
                          "finished": True}}))
    run_queue(make_runner())
    row = conn.execute("SELECT spent FROM runs WHERE task_id = ?", (t["id"],)).fetchone()
    assert row["spent"] == 3.5
    report_text = sorted(paths.reports_dir().glob("*.md"))[-1].read_text()
    assert "| ~3.5% |" in report_text


def wait_for_proc(r, task_id):
    """Wait until the fake nightshift of a task is at its ``sleep`` or ``wait``. Stopped
    before that, it has not recorded its call or the session: Python is still starting."""
    ready = Path(os.environ["FAKE_NS_CALLS"] + ".ready")
    deadline = time.time() + 30
    while time.time() < deadline:
        proc = (r.slots.get(task_id) or {}).get("proc")
        if proc and ready.exists() and str(proc.pid) in ready.read_text().split():
            return
        time.sleep(0.05)
    pytest.fail(f"the process of {task_id} did not get to its sleep")


def test_pause_puts_one_task_on_hold_and_the_queue_goes_on(conn, tmp_path, task_plans,
                                                           make_runner):
    (tmp_path / "one").mkdir()
    (tmp_path / "two").mkdir()
    paused = tasks.create(conn, "one", tmp_path / "one")
    other = tasks.create(conn, "two", tmp_path / "two")
    task_plans({paused["id"]: [{"sleep": True, "sleep_seconds": 10}],
                other["id"]: [{"exit": 0, "summary": True}]})
    r = make_runner()
    assert r.start("run-now")
    wait_for_proc(r, paused["id"])
    assert not r.pause("no-such-task")
    assert r.pause(paused["id"])
    assert r.status()["tasks"][0]["pausing"]
    r.wait(30)
    assert r.state == "idle"
    task = tasks.get(conn, paused["id"])
    assert task["status"] == "hold"
    assert task["note"] == tasks.PAUSED_NOTE
    assert task["attempts"] == 0
    assert tasks.get(conn, other["id"])["status"] == "done"
    assert last_log(conn, paused["id"]).splitlines()[-1].endswith(
        "claude-backlog stopped this task because you paused it; it is on hold.")
    assert r.last_stop["reason"] == "the queue is empty"


def test_a_resumed_task_goes_to_the_top(conn, tmp_path,
                                                              task_plans, calls,
                                                              make_runner):
    made = []
    for name in ("one", "two", "three"):
        (tmp_path / name).mkdir()
        made.append(tasks.create(conn, name, tmp_path / name))
    a, b, c = made
    done = {"exit": 0, "summary": True}
    task_plans({a["id"]: [{"sleep": True, "sleep_seconds": 10}, done],
                b["id"]: [{"sleep": True, "sleep_seconds": 2, "exit": 0, "summary": True}],
                c["id"]: [done]})
    r = make_runner()
    assert r.start("run-now")
    wait_for_proc(r, a["id"])
    r.pause(a["id"])
    deadline = time.time() + 10
    while tasks.get(conn, a["id"])["status"] != "hold" and time.time() < deadline:
        time.sleep(0.05)
    tasks.move(conn, a["id"], "queued", None, 0)
    assert not r.resume(a["id"])  # the queue is running already
    r.wait(30)
    assert [task_of(call) for call in calls()] == [a["id"], b["id"], a["id"], c["id"]]


# --- continuing the previous attempt's session (design section 6) -----------

def resumed(call):
    """The session id an attempt was told to continue, or None."""
    args = call["args"]
    return args[args.index("--resume-session") + 1] if "--resume-session" in args else None


def session_rows(conn, task_id):
    return [(r["session"], r["session_note"]) for r in conn.execute(
        "SELECT session, session_note FROM runs WHERE task_id = ? ORDER BY id",
        (task_id,))]


@pytest.mark.parametrize("first", [
    {"exit": 4, "windows": 1},  # windows used up (-w), and raised meanwhile
    {"exit": 7},  # weekly budget spent
    {"exit": 3},  # weekly limit
    {"exit": 130},  # stopped
])
def test_the_next_attempt_continues_an_unfinished_session(conn, plain_dir, plan, calls,
                                                          make_runner, first):
    task = tasks.create(conn, "x", plain_dir)
    plan({**first, "session_id": "abc-1"}, {"exit": 0, "summary": True})
    run_queue(make_runner(), until=time.time() + 60)
    if len(calls()) == 1:  # the queue stopped, or the task rests
        tasks.set_status(conn, task["id"], "queued", rest_until=None)
        run_queue(make_runner())
    one, two = calls()
    tdir = paths.task_dir(task["id"])
    assert one["args"][one["args"].index("--session-file") + 1] == str(tdir / "session-id")
    assert resumed(one) is None
    assert resumed(two) == "abc-1"
    # The prompt is still passed: for compressed resumes and the fallback.
    assert two["args"][two["args"].index("-f") + 1] == str(tdir / "prompt.md")
    assert session_rows(conn, task["id"]) == [("fresh", "first attempt"),
                                              ("continued", "abc-1")]


def test_claude_is_reminded_of_the_steps_after_a_compaction(conn, plain_dir, plan, calls,
                                                            make_runner):
    task = tasks.create(conn, "x", plain_dir)
    plan({"exit": 0, "summary": True})
    run_queue(make_runner())
    args, tdir = calls()[0]["args"], paths.task_dir(task["id"])
    reminder = Path(args[args.index("--after-compact") + 1])
    assert reminder.parent == tdir
    assert f"{tdir}/STATE.md" in reminder.read_text() and "## Steps" in reminder.read_text()


def test_an_old_attempt_that_spent_a_5_hour_budget_is_continued(conn, plain_dir, plan,
                                                                calls, make_runner):
    task = tasks.create(conn, "x", plain_dir)
    plan({"exit": 7, "session_id": "abc-1"}, {"exit": 0, "summary": True})
    run_queue(make_runner(), until=time.time() + 60)
    # As the history has it from when a task could have a 5-hour budget.
    conn.execute("UPDATE runs SET result = 'window-budget', exit_code = 8")
    tasks.set_status(conn, task["id"], "queued", rest_until=None)
    run_queue(make_runner())
    assert resumed(calls()[1]) == "abc-1"


def test_a_paused_task_continues_its_session(conn, plain_dir, plan, calls, make_runner):
    task = tasks.create(conn, "x", plain_dir)
    plan({"sleep": True, "sleep_seconds": 10, "session_id": "paused-1"},
         {"exit": 0, "summary": True})
    r = make_runner()
    assert r.start("run-now")
    wait_for_proc(r, task["id"])
    assert r.pause(task["id"])
    r.wait(30)
    assert tasks.get(conn, task["id"])["status"] == "hold"
    tasks.move(conn, task["id"], "queued", None, 0)
    r.resume(task["id"])
    r.wait(30)
    assert [resumed(c) for c in calls()] == [None, "paused-1"]
    assert tasks.get(conn, task["id"])["status"] == "done"


@pytest.mark.parametrize("first, status", [
    ({"exit": 0, "summary": True}, "done"),
    ({"exit": 0}, "attention"),
    ({"exit": 1}, "attention"),
])
def test_a_finished_attempt_is_not_continued(conn, plain_dir, plan, calls, make_runner,
                                             first, status):
    task = tasks.create(conn, "x", plain_dir)
    plan(first, {"exit": 0, "summary": True})
    run_queue(make_runner())
    assert tasks.get(conn, task["id"])["status"] == status
    tasks.move(conn, task["id"], "queued")  # Run again
    run_queue(make_runner())
    assert [resumed(c) for c in calls()] == [None, None]
    assert session_rows(conn, task["id"])[1] == (
        "fresh", f"the previous attempt's result was {status}")


def test_run_again_after_the_last_window_continues(conn, plain_dir, plan, calls,
                                                  make_runner):
    task = tasks.create(conn, "x", plain_dir)
    plan({"exit": 4, "session_id": "long-1"}, {"exit": 0, "summary": True})
    run_queue(make_runner())
    assert tasks.get(conn, task["id"])["status"] == "attention"
    tasks.move(conn, task["id"], "queued")  # Run again
    run_queue(make_runner())
    assert [resumed(c) for c in calls()] == [None, "long-1"]
    assert session_rows(conn, task["id"])[1] == ("continued", "long-1")


def test_an_edited_prompt_starts_fresh(conn, plain_dir, plan, calls, make_runner):
    task = tasks.create(conn, "x", plain_dir)
    plan({"exit": 3}, {"exit": 0, "summary": True})  # the weekly limit stops the queue
    run_queue(make_runner())
    tasks.update(conn, task["id"], {"prompt": "x, and y too"})
    run_queue(make_runner())
    assert [resumed(c) for c in calls()] == [None, None]
    assert session_rows(conn, task["id"])[1] == ("fresh", "the prompt changed")


def test_the_setting_off_starts_fresh(conn, plain_dir, plan, calls, make_runner):
    settings.update(conn, {"resume_session": False})
    task = tasks.create(conn, "x", plain_dir)
    plan(UNFINISHED, {"exit": 0, "summary": True})
    run_queue(make_runner())
    assert [resumed(c) for c in calls()] == [None, None]
    assert session_rows(conn, task["id"])[1][0] == "fresh"


def test_a_task_set_to_no_starts_fresh(conn, plain_dir, plan, calls, make_runner):
    task = tasks.create(conn, "x", plain_dir, resume_session="no")
    plan(UNFINISHED, {"exit": 0, "summary": True})
    run_queue(make_runner())
    assert [resumed(c) for c in calls()] == [None, None]
    assert session_rows(conn, task["id"])[1] == (
        "fresh", "continuing sessions is off for this task")


def test_a_task_set_to_yes_continues_with_the_setting_off(conn, plain_dir, plan,
                                                         calls, make_runner):
    settings.update(conn, {"resume_session": False})
    task = tasks.create(conn, "x", plain_dir, resume_session="yes")
    plan({**UNFINISHED, "session_id": "own-1"}, {"exit": 0, "summary": True})
    run_queue(make_runner())
    assert [resumed(c) for c in calls()] == [None, "own-1"]
    assert session_rows(conn, task["id"])[1] == ("continued", "own-1")


@pytest.mark.parametrize("protocol", ["none", "2", "3"])
def test_a_nightshift_of_another_protocol_runs_nothing(conn, plain_dir, plan, calls,
                                                       make_runner, monkeypatch,
                                                       protocol):
    monkeypatch.setenv("FAKE_NS_PROTOCOL", protocol)
    task = tasks.create(conn, "x", plain_dir)
    r = make_runner()
    assert not r.start("run-now")
    assert r.state == "idle"
    assert calls() == []
    assert tasks.get(conn, task["id"])["status"] == "queued"


def test_a_missing_session_file_starts_fresh(conn, plain_dir, plan, calls, make_runner):
    task = tasks.create(conn, "x", plain_dir)
    plan({"exit": 3}, {"exit": 0, "summary": True})  # the weekly limit stops the queue
    run_queue(make_runner())
    (paths.task_dir(task["id"]) / "session-id").unlink()  # Start fresh
    run_queue(make_runner())
    assert [resumed(c) for c in calls()] == [None, None]
    assert session_rows(conn, task["id"])[1] == ("fresh", "no session kept")


def test_a_fresh_start_forgets_the_old_session(conn, plain_dir, plan, calls,
                                               make_runner):
    """A fresh attempt that ends before its first session does not hand the
    session of an earlier attempt on."""
    task = tasks.create(conn, "x", plain_dir)
    plan({"exit": 0, "summary": True, "session_id": "old"},
         {"exit": 5, "session_id": None}, {"exit": 0, "summary": True})
    run_queue(make_runner())
    tasks.move(conn, task["id"], "queued")
    run_queue(make_runner(), until=time.time() + 0.5)  # usage unreadable
    tasks.set_status(conn, task["id"], "queued")
    run_queue(make_runner())
    assert [resumed(c) for c in calls()] == [None, None, None]
    assert session_rows(conn, task["id"])[2] == ("fresh", "no session kept")


def test_a_session_nightshift_could_not_resume_is_recorded(conn, plain_dir, plan, calls,
                                                           make_runner):
    task = tasks.create(conn, "x", plain_dir)
    plan({**UNFINISHED, "session_id": "gone"},
         {"exit": 0, "summary": True, "resume_fails": True})
    run_queue(make_runner())
    assert [resumed(c) for c in calls()] == [None, "gone"]
    assert session_rows(conn, task["id"])[1] == (
        "fresh", "the session gone could not be continued")


def write_events(log_path, *events):
    Path(log_path).with_suffix(".events.jsonl").write_text(
        "".join(json.dumps(e) + "\n" for e in events) + "not json\n", encoding="utf-8")


def test_the_time_worked_leaves_the_waits_out(tmp_path):
    log = tmp_path / "1.log"
    assert worked_seconds(log, 100, 1000) == 900  # no events file: nothing taken off
    write_events(log, {"time": 110, "event": "session"},
                 {"time": 200, "event": "wait", "reason": "5-hour", "until": 999},
                 {"time": 500, "event": "wait-end"})
    assert worked_seconds(log, 100, 1000) == 900 - 300
    # An open wait stops the time at its start, and counts only up to the end.
    write_events(log, {"time": 200, "event": "wait", "reason": "weekly", "until": 5000})
    assert worked_seconds(log, 100, 1000) == 100
    assert worked_seconds(log, 100, 3000) == 100
    write_events(log, {"time": 200, "event": "wait", "reason": "weekly", "until": 5000},
                 {"time": 400, "event": "wait-end"},
                 {"time": 700, "event": "wait", "reason": "reserve", "until": 800},
                 {"time": 800, "event": "wait-end"},
                 {"event": "wait"}, {"time": "x", "event": "wait-end"})
    assert worked_seconds(log, 100, 1000) == 900 - 200 - 100


def test_an_attempt_records_the_time_it_worked(conn, plain_dir, plan, make_runner):
    t = tasks.create(conn, "x", plain_dir)
    plan({"exit": 0, "summary": True,
          "wait": {"reason": "5-hour", "minutes": 1, "seconds": 1.5}})
    run_queue(make_runner())
    row = conn.execute("SELECT * FROM runs WHERE task_id = ?", (t["id"],)).fetchone()
    found = read_events(row["log_path"])
    wait = next(e["time"] for e in found if e["event"] == "wait")
    wait_end = next(e["time"] for e in found if e["event"] == "wait-end")
    assert row["waited"] == pytest.approx(wait_end - wait, abs=0.001)
    assert row["waited"] >= 1.5
    attempt = runner.Attempt(t["id"], "x", 0, "done", "done", True, False,
                             started_at=row["started_at"], ended_at=row["ended_at"],
                             waited=row["waited"])
    assert attempt.worked == pytest.approx(
        row["ended_at"] - row["started_at"] - (wait_end - wait), abs=0.001)


def test_the_report_gives_the_time_worked(conn):
    attempt = runner.Attempt("t1", "x", 0, "done", "done", True, False,
                             started_at=1000, ended_at=1000 + 3 * 3600,
                             waited=2 * 3600 + 30 * 60)
    text = report.write(conn, 1000, 1000 + 3 * 3600, "done", "run-now",
                        [attempt]).read_text()
    assert "| 30m |" in text and "3h00m" not in text


def test_recover_records_the_waits_of_an_attempt_cut_short(conn, plain_dir, tmp_path):
    t = tasks.create(conn, "x", plain_dir)
    tasks.set_status(conn, t["id"], "running")
    log = tmp_path / "1.log"
    write_events(log, {"time": 200, "event": "wait", "reason": "5-hour",
                       "until": 900})
    conn.execute("INSERT INTO runs (task_id, started_at, log_path) VALUES (?, 100, ?)",
                 (t["id"], str(log)))
    runner.recover(conn)
    row = conn.execute("SELECT * FROM runs").fetchone()
    worked = row["ended_at"] - row["started_at"] - row["waited"]
    assert worked == pytest.approx(100, abs=0.01)
