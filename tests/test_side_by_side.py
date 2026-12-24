"""Which tasks run at the same time: Run now next to running tasks, and tasks
of one repository (design section 4)."""

import json
import threading
import time

import pytest

from claude_backlog import settings, tasks
from conftest import git
from test_runner import make_runner, overlap, run_queue, spans  # noqa: F401
from test_same_project import files_repo  # noqa: F401
from test_server import DONE, live, make_task, post, ran, run_now, wait_for  # noqa: F401

HOLD = {"sleep": True, "sleep_seconds": 30}  # runs until the test stops it


def lasts(seconds, **step):
    return {"sleep": True, "sleep_seconds": seconds, **DONE, **step}


@pytest.fixture
def make_repo(tmp_path):
    def make(name):
        path = tmp_path / name
        path.mkdir()
        git(path, "init", "-q", "-b", "main")
        git(path, "config", "user.name", "Test")
        git(path, "config", "user.email", "test@example.com")
        (path / "README.md").write_text("hello\n")
        git(path, "add", ".")
        git(path, "commit", "-q", "-m", "first")
        return path
    return make


def is_running(conn, *ids):
    return all(tasks.get(conn, i)["status"] == "running" for i in ids)


def started(live, calls, *ids):  # noqa: F811
    """Wait until nightshift runs for each of ``ids``."""
    wait_for(lambda: set(ids) <= set(ran(calls)))


def top_of_queue(conn):
    return tasks.queue(conn)[0]["id"]


def confirm(client, task_id, *others):
    return post(client, f"/api/tasks/{task_id}/action",
                {"action": "run-now", "confirmed": list(others)}).json()


# --- Run now next to running tasks --------------------------------------------------


def test_run_now_goes_above_parallel_tasks_and_the_queue_does_not(
        live, conn, make_repo, calls, task_plans, tmp_path):  # noqa: F811
    first = tasks.create(conn, "first", make_repo("one"))["id"]
    third = tasks.create(conn, "third", make_repo("three"), priority="high")["id"]
    tasks.move(conn, third, "hold")
    second = tasks.create(conn, "second", make_repo("two"))["id"]
    task_plans({first: [lasts(1.5)], second: [lasts(4)]})
    assert live.runner.start("run-now")
    started(live, calls, first)
    tasks.move(conn, third, "queued")
    assert run_now(live, second).json()["message"].startswith("The task starts in a moment")
    started(live, calls, second)
    assert is_running(conn, first, second)
    live.runner.wait(30)
    times = spans(tmp_path)
    assert overlap(times[first], times[second])
    # The third waited for both: one task running is all the setting allows.
    assert times[third][0] >= max(times[first][1], times[second][1]) - 0.05


def test_run_now_starts_at_most_two_above_the_setting(live, conn, make_task, calls,  # noqa: F811
                                                      task_plans):
    made = [make_task(n) for n in ("one", "two", "three", "four", "five")]
    task_plans({t: [HOLD] for t in made})
    assert live.runner.start("run-now")
    started(live, calls, made[0])
    for t in made[1:3]:  # at once, without waiting for the first of them to start
        assert "starts in a moment" in run_now(live, t).json()["message"]
    data = run_now(live, made[4]).json()
    assert "3 tasks run already" in data["message"]
    assert "top of the queue" in data["message"]
    started(live, calls, *made[:3])
    time.sleep(1.2)
    assert set(ran(calls)) == set(made[:3])
    assert top_of_queue(conn) == made[4]


def shared_wait(reason):
    return {"wait": {"reason": reason, "minutes": 60}, **HOLD}


@pytest.mark.parametrize("reason, words", [
    ("5-hour", "the 5-hour reset"), ("window-limit", "the 5-hour ceiling"),
    ("weekly", "the weekly reset"), ("reserve", "the tasks' weekly line")])
def test_run_now_does_not_join_a_wait_that_all_tasks_share(
        live, conn, make_task, calls, task_plans, reason, words):  # noqa: F811
    waits, other = make_task("waits"), make_task("other")
    codex = make_task("codex", agent="codex")
    task_plans({waits: [shared_wait(reason)], codex: [HOLD]})
    assert live.runner.start("run-now")
    wait_for(lambda: live.runner._shared_wait("claude"))
    message = run_now(live, other).json()["message"]
    assert f'"waits" waits for {words}' in message and "top of the queue" in message
    time.sleep(0.8)
    assert ran(calls) == [waits]
    assert top_of_queue(conn) == other
    # Another agent has limits of its own.
    assert "share" not in run_now(live, codex).json()["message"]
    started(live, calls, codex)


def test_a_busy_usage_endpoint_is_no_shared_limit(live, conn, make_task, calls,  # noqa: F811
                                                  task_plans):
    waits, other = make_task("waits"), make_task("other")
    task_plans({waits: [shared_wait("usage-endpoint")], other: [HOLD]})
    assert live.runner.start("run-now")
    started(live, calls, waits)
    run_now(live, other)
    started(live, calls, other)


def test_run_now_while_stopping_or_with_a_blocked_pool_keeps_the_task_on_top(
        live, conn, make_task, calls, task_plans):  # noqa: F811
    slow = make_task("slow")
    other, last = make_task("other"), make_task("last")
    task_plans({slow: [lasts(2)]})
    assert live.runner.start("run-now")
    started(live, calls, slow)
    live.runner.pools["claude"] = {"blocked": "the week is used up", "until": None,
                                   "retries": 0}
    assert "the week is used up" in run_now(live, last).json()["message"]
    assert top_of_queue(conn) == last
    live.runner.pools.clear()
    live.runner.stop()
    assert "the queue is stopping" in run_now(live, other).json()["message"]
    assert top_of_queue(conn) == other
    live.runner.wait(30)
    assert ran(calls) == [slow]


def test_two_quick_clicks_start_the_task_once(live, conn, make_task, calls,  # noqa: F811
                                              task_plans):
    first, second = make_task("first"), make_task("second")
    task_plans({first: [lasts(2)], second: [lasts(1)]})
    assert live.runner.start("run-now")
    started(live, calls, first)
    clicks = [threading.Thread(target=run_now, args=(live, second)) for _ in range(4)]
    for c in clicks:
        c.start()
    for c in clicks:
        c.join()
    live.runner.wait(30)
    assert ran(calls) == [first, second]
    assert tasks.get(conn, second)["status"] == "done"


def test_a_task_started_by_hand_can_be_paused_and_stopped(live, conn, make_task,  # noqa: F811
                                                          calls, task_plans):
    first, second, third = (make_task(n) for n in ("first", "second", "third"))
    task_plans({t: [HOLD] for t in (first, second, third)})
    assert live.runner.start("run-now")
    started(live, calls, first)
    run_now(live, second)
    started(live, calls, second)
    wait_for(lambda: live.runner.slots[second].get("proc"))
    time.sleep(0.3)
    assert live.runner.pause(second)
    wait_for(lambda: tasks.get(conn, second)["status"] == "hold")
    run_now(live, third)
    started(live, calls, third)
    wait_for(lambda: live.runner.slots[third].get("proc"))
    time.sleep(0.3)
    live.runner.stop(now=True)
    live.runner.wait(20)
    assert [tasks.get(conn, t)["status"] for t in (first, third)] == ["queued"] * 2


def test_folders_outside_git_never_run_together_by_hand_either(
        live, conn, plain_dir, make_task, calls, task_plans, tmp_path):  # noqa: F811
    (plain_dir / "sub").mkdir()
    first = tasks.create(conn, "first", plain_dir)["id"]
    inner = tasks.create(conn, "inner", plain_dir / "sub")["id"]
    normal = make_task("normal")
    task_plans({first: [lasts(1.5)], normal: [lasts(4)], inner: [lasts(0.5)]})
    assert live.runner.start("run-now")
    started(live, calls, first)
    run_now(live, normal)
    message = run_now(live, inner).json()["message"]
    assert 'as soon as "first" has ended' in message
    live.runner.wait(30)
    times = spans(tmp_path)
    assert not overlap(times[first], times[inner])
    # It did not wait for the slot that the other task still held.
    assert overlap(times[normal], times[inner])


# --- tasks of one repository, picked by the queue --------------------------------------


def test_the_queue_leaves_out_tasks_with_the_same_or_unknown_files(
        live, conn, files_repo, calls, task_plans, tmp_path):  # noqa: F811
    settings.update(conn, {"parallel": 2})
    first, same, vague, fits = (
        tasks.create(conn, prompt, files_repo, title=title)["id"] for title, prompt in (
            ("first", "Change a.txt."), ("same", "Change a.txt and b.txt."),
            ("vague", "Make it better."), ("fits", "Change c.txt.")))
    task_plans({first: [lasts(3)], fits: [lasts(1)], same: [lasts(0.5)],
                vague: [lasts(0.5)]})
    assert live.runner.start("run-now")
    started(live, calls, first, fits)  # the later task that fits
    held = live.get("/api/state").json()["runner"]["held"]
    assert held[same] == [{"with": "first", "task_id": first, "files": ["a.txt"]}]
    assert {"with": "first", "task_id": first, "files": []} in held[vague]
    assert fits not in held
    # They keep their places in the queue.
    assert [t["id"] for t in tasks.queue(conn)] == [same, vague]
    live.runner.wait(40)
    times = spans(tmp_path)
    assert overlap(times[first], times[fits])
    for t in (same, vague):
        assert times[t][0] >= times[first][1] - 0.05
    assert not overlap(times[same], times[vague])
    assert all(tasks.get(conn, t)["status"] == "done" for t in (first, same, vague, fits))
    assert live.runner.last_stop["tasks"] == 4  # one run: it did not end in between


def test_a_file_changed_during_the_run_keeps_the_next_task_out(
        conn, files_repo, task_plans, make_runner, tmp_path):  # noqa: F811
    settings.update(conn, {"parallel": 2})
    first = tasks.create(conn, "Change a.txt.", files_repo)["id"]
    second = tasks.create(conn, "Change b.txt.", files_repo, status="hold")["id"]
    task_plans({first: [lasts(1.5, write={"b.txt": "not in the prompt\n"})]})
    r = make_runner()
    assert r.start("run-now")
    wait_for(lambda: is_running(conn, first))
    time.sleep(0.6)
    tasks.move(conn, second, "queued")
    r.wait(30)
    times = spans(tmp_path)
    assert not overlap(times[first], times[second])


# --- tasks of one repository, by hand -----------------------------------------------


@pytest.fixture
def busy_repo(live, conn, files_repo, calls, task_plans):  # noqa: F811
    """A running task that changes a.txt, and queued ones."""
    def make(**prompts):
        first = tasks.create(conn, "Change a.txt.", files_repo, title="first")["id"]
        ids = {name: tasks.create(conn, prompt, files_repo, title=name)["id"]
               for name, prompt in prompts.items()}
        task_plans({t: [HOLD] for t in (first, *ids.values())})
        assert live.runner.start("run-now")
        started(live, calls, first)
        return first, ids
    return make


def test_run_now_asks_before_it_starts_a_task_with_the_same_files(
        live, conn, calls, busy_repo):  # noqa: F811
    first, ids = busy_repo(other="Change c.txt.", same="Change a.txt and b.txt.")
    data = run_now(live, ids["same"]).json()
    assert data["overlap"] == [{"with": "first", "task_id": first, "files": ["a.txt"]}]
    assert "message" not in data
    time.sleep(0.8)
    assert ran(calls) == [first]
    assert top_of_queue(conn) == ids["other"]  # nothing moved
    # A confirmation for another task does not count.
    assert "overlap" in confirm(live, ids["same"], ids["other"])
    assert "starts in a moment" in confirm(live, ids["same"], first)["message"]
    started(live, calls, ids["same"])


def test_run_now_leaves_a_held_task_on_hold_until_i_say(
        live, conn, calls, busy_repo):  # noqa: F811
    first, ids = busy_repo(same="Change a.txt.")
    tasks.move(conn, ids["same"], "hold")
    before = tasks.get(conn, ids["same"])
    assert "overlap" in run_now(live, ids["same"]).json()
    # What the dialog's Cancel leaves: the task as it was.
    assert tasks.get(conn, ids["same"]) == before
    assert "starts in a moment" in confirm(live, ids["same"], first)["message"]
    started(live, calls, ids["same"])


def test_run_now_asks_when_no_files_are_known(live, calls, busy_repo):  # noqa: F811
    first, ids = busy_repo(vague="Make it better.")
    assert run_now(live, ids["vague"]).json()["overlap"] == [
        {"with": "first", "task_id": first, "files": []}]
    confirm(live, ids["vague"], first)
    started(live, calls, ids["vague"])


def test_run_now_asks_nothing_for_other_files(live, calls, busy_repo):  # noqa: F811
    _, ids = busy_repo(other="Change b.txt.")
    assert "starts in a moment" in run_now(live, ids["other"]).json()["message"]
    started(live, calls, ids["other"])


def test_run_now_asks_nothing_when_the_task_would_not_start(live, conn, busy_repo):  # noqa: F811
    _, ids = busy_repo(same="Change a.txt.")
    live.runner.stop()
    data = run_now(live, ids["same"]).json()
    assert "overlap" not in data and "the queue is stopping" in data["message"]


def test_start_after_it_waits_for_the_running_task(live, conn, calls, busy_repo):  # noqa: F811
    first, ids = busy_repo(same="Change a.txt.")
    assert "overlap" in run_now(live, ids["same"]).json()
    r = live.patch(f"/api/tasks/{ids['same']}", json={"after_task": first})
    assert r.status_code == 200, r.text
    assert tasks.waits_for(conn, tasks.get(conn, ids["same"]))["id"] == first
    assert run_now(live, ids["same"]).status_code == 400
    assert ran(calls) == [first]


def test_the_confirmation_must_be_a_list(live, conn, make_task):  # noqa: F811
    r = post(live, f"/api/tasks/{make_task('one')}/action",
             {"action": "run-now", "confirmed": True})
    assert r.status_code == 400 and "list" in json.loads(r.text)["error"]
