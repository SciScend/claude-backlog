"""One limit for a task's length, "Max 5-hour windows" (design section 4, "How
long a task may work"). nightshift counts the windows (its tests/test_windows.py);
here the fake one says how many each attempt used."""

import json
import time

import pytest

from claude_backlog import runner, settings, tasks
from test_runner import (  # noqa: F401 (a fixture)
    last_log,
    make_runner,
    resumed,
    run_queue,
    task_of,
    wait_for_proc,
)

DONE = {"exit": 0, "summary": True}


def option(call, name):
    args = call["args"]
    return args[args.index(name) + 1] if name in args else None


def windows_of(call):
    return option(call, "-w"), option(call, "--windows-used")


def test_a_task_works_through_its_windows_then_the_next_one_starts(
        conn, plain_dir, plan, calls, make_runner):  # noqa: F811
    task = tasks.create(conn, "long", plain_dir, max_windows=2)
    other = tasks.create(conn, "other", plain_dir)
    # One nightshift run: it waits for the reset itself, between the windows.
    plan({"exit": 4, "wait": {"reason": "window-limit", "seconds": 1.5}}, DONE)
    r = make_runner()
    assert r.start("run-now")
    wait_for_proc(r, task["id"])
    time.sleep(1)
    assert [t["task_id"] for t in r.running()] == [task["id"]], "the other one waits"
    assert tasks.get(conn, other["id"])["status"] == "queued"
    r.wait(30)
    assert [task_of(c) for c in calls()] == [task["id"], other["id"]]
    assert windows_of(calls()[0]) == ("2", None)
    ended = tasks.get(conn, task["id"])
    assert (ended["status"], ended["windows_used"]) == ("attention", 2)
    assert ended["note"] == "Not finished after 2 five-hour windows. Run again to continue."
    assert tasks.get(conn, other["id"])["status"] == "done"


def test_the_note_for_one_window(conn, plain_dir, plan, make_runner):  # noqa: F811
    task = tasks.create(conn, "x", plain_dir, max_windows=1)
    plan({"exit": 4})
    run_queue(make_runner())
    assert tasks.get(conn, task["id"])["note"] == (
        "Not finished after 1 five-hour window. Run again to continue.")


def test_windows_are_added_up_over_a_pause_and_a_stop(conn, plain_dir, plan, calls,
                                                      make_runner):  # noqa: F811
    task = tasks.create(conn, "x", plain_dir, max_windows=4)
    works = {"sleep": True, "sleep_seconds": 10}
    plan({**works, "windows": 1}, {**works, "windows": 2}, {"exit": 4, "windows": 1})
    r = make_runner()
    assert r.start("run-now")
    wait_for_proc(r, task["id"])
    time.sleep(0.5)
    r.pause(task["id"])
    r.wait(30)
    paused = tasks.get(conn, task["id"])
    assert (paused["status"], paused["windows_used"]) == ("hold", 1)
    tasks.move(conn, task["id"], "queued")
    r.resume(task["id"])
    wait_for_proc(r, task["id"])
    time.sleep(0.5)
    r.stop(now=True)
    r.wait(30)
    stopped = tasks.get(conn, task["id"])
    assert (stopped["status"], stopped["windows_used"]) == ("queued", 3)
    run_queue(make_runner())
    assert [windows_of(c) for c in calls()] == [("4", None), ("4", "1"), ("4", "3")]
    ended = tasks.get(conn, task["id"])
    assert (ended["status"], ended["windows_used"]) == ("attention", 4)


@pytest.mark.parametrize("code", [3, 5, 7])
def test_the_weekly_limits_keep_the_windows_used(conn, plain_dir, plan, code,
                                                 make_runner):  # noqa: F811
    task = tasks.create(conn, "x", plain_dir)
    plan({"exit": code, "windows": 2})
    run_queue(make_runner(), until=time.time() + 1)
    t = tasks.get(conn, task["id"])
    assert (t["status"], t["windows_used"], t["attempts"]) == ("queued", 2, 0)


def test_run_again_starts_a_new_count_in_the_same_session(conn, plain_dir, plan, calls,
                                                          make_runner):  # noqa: F811
    task = tasks.create(conn, "x", plain_dir, max_windows=2)
    plan({"exit": 4, "session_id": "s-1"}, {"exit": 4})
    run_queue(make_runner())
    tasks.move(conn, task["id"], "queued")  # Run again
    run_queue(make_runner())
    assert [windows_of(c) for c in calls()] == [("2", None), ("2", None)]
    assert resumed(calls()[1]) == "s-1"
    assert tasks.get(conn, task["id"])["windows_used"] == 2


def test_a_raised_number_takes_effect_for_a_waiting_task(conn, plain_dir, plan, calls,
                                                         make_runner):  # noqa: F811
    task = tasks.create(conn, "x", plain_dir, max_windows=2)
    plan({"exit": 3, "windows": 2}, DONE)
    run_queue(make_runner())
    tasks.update(conn, task["id"], {"max_windows": 5})
    run_queue(make_runner())
    assert windows_of(calls()[1]) == ("5", "2")


def test_a_number_raised_as_the_run_ends_lets_the_task_go_on(conn, plain_dir, plan,
                                                             calls, make_runner):  # noqa: F811
    task = tasks.create(conn, "x", plain_dir, max_windows=2)
    plan({"exit": 4, "sleep": True, "sleep_seconds": 2}, DONE)
    r = make_runner()
    assert r.start("run-now")
    wait_for_proc(r, task["id"])
    tasks.update(conn, task["id"], {"max_windows": 3})
    r.wait(30)
    assert windows_of(calls()[1]) == ("3", "2")
    assert tasks.get(conn, task["id"])["status"] == "done"


def test_without_a_count_exit_4_still_ends_the_task(conn, plain_dir, plan,
                                                    make_runner):  # noqa: F811
    task = tasks.create(conn, "x", plain_dir)
    plan({"exit": 4, "no_ledger": True})
    run_queue(make_runner())
    t = tasks.get(conn, task["id"])
    assert (t["status"], t["windows_used"]) == ("attention", 6)


def test_an_attempt_cut_short_by_the_service_keeps_its_windows(conn, plain_dir, tmp_path):
    task = tasks.create(conn, "x", plain_dir)
    tasks.set_status(conn, task["id"], "running", windows_used=1)
    conn.execute("INSERT INTO runs (task_id, started_at) VALUES (?, 100)", (task["id"],))
    (tmp_path / "runs.json").write_text(json.dumps({f"{task['id']}-1": {"windows": 2}}))
    assert runner.recover(conn) == [task["id"]]
    t = tasks.get(conn, task["id"])
    assert (t["status"], t["windows_used"]) == ("queued", 3)


def test_the_limits_file_has_the_total(conn, plain_dir):
    conf = settings.get_all(conn)
    assert conf["max_windows"] == 6
    task = tasks.create(conn, "x", plain_dir)
    assert runner.limits_of(conf, task)["max_windows"] == 6
    task = tasks.update(conn, task["id"], {"max_windows": "3"})
    assert runner.limits_of(conf, task)["max_windows"] == 3
