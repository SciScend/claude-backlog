"""The states of a task: what a new round of attempts resets, and what stays fixed as long
as the task has a branch. With the real runner behind the API; the page's part with node."""

import json
import shutil
import subprocess
import threading

import pytest

from claude_backlog import db, paths, tasks
from conftest import git
from page import run_page
from test_keep_work import act, board, run, until  # noqa: F401 (board: a fixture)

DONE = {"exit": 0, "summary": True}
NO_REPORT = {"exit": 0}


def patch(board, task, **changes):  # noqa: F811
    return board.patch(f"/api/tasks/{task['id']}", json=changes)


def pause(board, conn, task, plan, **files):  # noqa: F811
    """Run ``task`` until it has written ``files`` (name: text), then pause it."""
    files = {"begun.txt": "", **files}
    plan({"write": files, "sleep": True, "sleep_seconds": 20})
    board.runner.start("run-now")
    last = paths.worktree_dir(task["id"]) / list(files)[-1]
    assert until(last.exists)
    assert act(board, task, "pause").status_code == 200
    board.runner.wait(20)
    return tasks.get(conn, task["id"])


@pytest.fixture
def other_repo(tmp_path):
    other = tmp_path / "other"
    subprocess.run(["git", "init", "-q", "-b", "main", str(other)], check=True)
    git(other, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q",
        "--allow-empty", "-m", "first")
    return other


# --- fixed as long as there is a branch ---------------------------------------------


def test_the_base_branch_stays_when_the_task_runs_again(board, conn, repo,  # noqa: F811
                                                        plan):
    git(repo, "branch", "release")
    before = tasks.create(conn, "before", repo, status="hold")
    t = tasks.create(conn, "x", repo)
    plan({"commit": True, **DONE})
    run(board)
    act(board, t, "queue")
    now = tasks.get(conn, t["id"])
    assert now["attempts"] == 0 and now["branch"], "a new round on the same branch"
    for change in ({"base_branch": "release"}, {"project_dir": str(repo.parent)},
                   {"after_task": before["id"]}):
        r = patch(board, t, **change)
        assert r.status_code == 400 and "fixed" in r.json()["error"], change
    assert tasks.get(conn, t["id"])["base_branch"] == "main"


def test_the_project_stays_when_the_task_was_paused(board, conn, repo, plan,  # noqa: F811
                                                    other_repo):
    t = tasks.create(conn, "x", repo)
    paused = pause(board, conn, t, plan)
    assert (paused["status"], paused["attempts"]) == ("hold", 0)
    r = patch(board, t, project_dir=str(other_repo))
    assert r.status_code == 400 and "fixed" in r.json()["error"]
    now = tasks.get(conn, t["id"])
    assert (now["project_dir"], now["repo_root"]) == (str(repo), str(repo))


def test_the_same_project_again_leaves_the_base_branch(conn, repo):
    """The branch that is checked out now is not the one the task started from."""
    t = tasks.create(conn, "x", repo)
    tasks.set_status(conn, t["id"], "hold", branch="backlog/x", base_commit="abc")
    git(repo, "checkout", "-q", "-b", "elsewhere")
    now = tasks.update(conn, t["id"], {"project_dir": str(repo), "title": "new"})
    assert (now["title"], now["base_branch"]) == ("new", "main")


def test_without_its_branch_a_task_can_begin_anew(board, conn, repo, plan,  # noqa: F811
                                                  other_repo):
    t = tasks.create(conn, "x", repo)
    plan({"commit": True, **DONE})
    run(board)
    assert act(board, t, "delete-branch").status_code == 200
    now = patch(board, t, project_dir=str(other_repo)).json()["task"]
    assert now["repo_root"] == str(other_repo) and now["fixed"] is False


# --- a new round ------------------------------------------------------------------------


@pytest.mark.parametrize("ended", ["done", "attention", "archived"])
@pytest.mark.parametrize("way", [["queued"], ["hold"], ["hold", "queued"]])
def test_a_finished_task_that_moves_begins_a_new_round(conn, plain_dir, ended, way):
    t = tasks.create(conn, "x", plain_dir)["id"]
    tasks.set_status(conn, t, ended, attempts=2, windows_used=6, finished_at=5.0,
                     note="Not finished after 6 five-hour windows.")
    for status in way:
        now = tasks.move(conn, t, status)
    assert (now["attempts"], now["windows_used"], now["finished_at"], now["note"]) == (
        0, None, None, None)


@pytest.mark.parametrize("way", [["queue"], ["hold", "queue"]])
def test_an_old_report_is_never_the_new_one(board, conn, repo, plan, way):  # noqa: F811
    t = tasks.create(conn, "x", repo)
    plan({"commit": True, **DONE}, NO_REPORT)
    run(board)
    assert tasks.get(conn, t["id"])["status"] == "done"
    for action in way:
        assert act(board, t, action).status_code == 200
    run(board)
    now = tasks.get(conn, t["id"])
    assert (now["status"], now["attempts"]) == ("attention", 1)
    assert not (paths.task_dir(t["id"]) / "SUMMARY.md").exists()


def test_a_task_that_goes_on_keeps_its_round(conn, plain_dir):
    t = tasks.create(conn, "x", plain_dir)["id"]
    tasks.set_status(conn, t, "queued", attempts=1, windows_used=2, note="the week")
    for status in ("hold", "queued"):
        now = tasks.move(conn, t, status)
        assert (now["attempts"], now["windows_used"], now["note"]) == (1, 2, "the week")


# --- paused ---------------------------------------------------------------------------


def test_a_paused_task_with_a_file_that_is_left_out_is_paused(board, conn,  # noqa: F811
                                                              repo, plan):
    t = tasks.create(conn, "x", repo)
    now = pause(board, conn, t, plan, **{"tmp/scratch.txt": "x"})
    assert now["paused"] == 1 and "not committed" in now["note"]
    # The note is only text: another wording changes nothing.
    tasks.set_status(conn, t["id"], "hold", note="Stopped; 1 temporary file")
    assert board.get(f"/api/tasks/{t['id']}").json()["task"]["paused"] is True
    assert act(board, t, "hold").json()["task"]["paused"] == 1, "it is still on hold"
    queued = tasks.move(conn, t["id"], "queued")
    assert (queued["paused"], queued["note"]) == (0, "Stopped; 1 temporary file")
    assert act(board, t, "hold").status_code == 200
    assert board.get(f"/api/tasks/{t['id']}").json()["task"]["paused"] is False


def test_only_a_pause_makes_a_task_paused(board, conn, repo, plan):  # noqa: F811
    t = tasks.create(conn, "x", repo)
    tasks.set_status(conn, t["id"], "hold", note="paused by you, said a note")
    assert board.get(f"/api/tasks/{t['id']}").json()["task"]["paused"] is False
    paused = pause(board, conn, tasks.move(conn, t["id"], "queued"), plan)
    assert tasks.is_paused(paused)
    tasks.archive(conn, t["id"])
    assert not tasks.is_paused(tasks.move(conn, t["id"], "hold"))


# --- start after ------------------------------------------------------------------------


@pytest.mark.parametrize("ended", ["attention", "hold", "queued"])
def test_a_task_archived_unfinished_does_not_start_the_next(board, conn,  # noqa: F811
                                                            repo, calls, ended):
    a = tasks.create(conn, "a", repo, title="First")
    b = tasks.create(conn, "b", repo, after_task=a["id"])
    tasks.set_status(conn, a["id"], ended, attempts=1)
    for _ in range(2):  # archiving it again changes nothing
        assert act(board, a, "archive").status_code == 200
    run(board)
    assert calls() == [] and tasks.runnable(conn) == []
    card = next(c for c in board.get("/api/state").json()["tasks"] if c["id"] == b["id"])
    assert card["waiting"] and card["waits_in_vain"]
    r = act(board, b, "run-now")
    assert r.status_code == 400 and "archived before it was done" in r.json()["error"]
    # It goes on when I say so: without the other one.
    assert patch(board, b, after_task="").status_code == 200
    run(board)
    assert tasks.get(conn, b["id"])["status"] == "done"


def test_a_task_archived_when_it_was_done_starts_the_next(board, conn,  # noqa: F811
                                                          repo, plan):
    a = tasks.create(conn, "a", repo)
    b = tasks.create(conn, "b", repo, after_task=a["id"], status="hold")
    plan({"commit": True, **DONE})
    run(board)
    for action in ("archive", "archive", "delete-branch"):
        assert act(board, a, action).status_code == 200
        assert tasks.waits_for(conn, b) is None, action
    # Run again and then given up: this time it was not done.
    tasks.move(conn, a["id"], "queued")
    tasks.archive(conn, a["id"])
    assert tasks.waits_for(conn, b)["id"] == a["id"]


def test_a_started_task_can_stop_waiting_in_vain(conn, repo):
    """What it starts after is fixed, but here it could never go on."""
    a, c = (tasks.create(conn, name, repo, status="hold")["id"] for name in "ac")
    b = tasks.create(conn, "b", repo, after_task=a)["id"]
    tasks.set_status(conn, b, "queued", branch="backlog/b", base_commit="abc")
    with pytest.raises(tasks.TaskError, match="fixed"):
        tasks.update(conn, b, {"after_task": ""})
    tasks.archive(conn, a)
    with pytest.raises(tasks.TaskError, match="fixed"):
        tasks.update(conn, b, {"after_task": c})
    with pytest.raises(tasks.TaskError, match="fixed"):
        tasks.update(conn, b, {"after_task": "", "base_branch": "other"})
    assert tasks.update(conn, b, {"after_task": ""})["after_task"] is None


# --- two changes at the same moment, and the order ------------------------------------


def meanwhile(monkeypatch, name, change):
    """While the function ``name`` of tasks works, another process does ``change``. It
    gets half a second: a change that waits for the lock goes on after that."""
    plain, others = getattr(tasks, name), []

    def other():
        own = db.connect()
        try:
            change(own)
        finally:
            own.close()

    def slow(*args, **kwargs):
        if not others:
            others.append(threading.Thread(target=other))
            others[0].start()
            others[0].join(0.5)
        return plain(*args, **kwargs)
    monkeypatch.setattr(tasks, name, slow)
    return lambda: others[0].join(20)


def test_an_edit_of_the_prompt_survives_an_answer(conn, plain_dir, monkeypatch):
    t = tasks.create(conn, "old prompt", plain_dir)["id"]
    tasks.set_status(conn, t, "hold", questions=json.dumps(
        [{"question": "Which?", "assumption": "A", "blocking": False, "answer": ""}]))
    wait = meanwhile(monkeypatch, "with_answers",
                     lambda own: tasks.update(own, t, {"prompt": "my edit"}))
    tasks.answer(conn, t, {"0": "B"})
    wait()
    now = tasks.get(conn, t)
    assert "my edit" in now["prompt"] and now["questions"][0]["answer"] == "B"


def test_a_move_decides_by_what_the_task_is_now(conn, plain_dir, monkeypatch):
    """A task that ends while it is moved: the move comes after the end or before it,
    but does not leave a finished task's round in the queue."""
    t = tasks.create(conn, "x", plain_dir)["id"]
    tasks.set_status(conn, t, "hold")
    wait = meanwhile(monkeypatch, "_not_ready", lambda own: tasks.set_status(
        own, t, "done", attempts=1, finished_at=5.0))
    tasks.move(conn, t, "queued")
    wait()
    now = tasks.get(conn, t)
    assert (now["status"], now["attempts"]) in (("done", 1), ("queued", 0))


def test_200_drops_at_the_same_place(conn, plain_dir):
    ids = [tasks.create(conn, str(n), plain_dir)["id"] for n in range(4)]
    for _ in range(200):
        moved = ids.pop()
        tasks.move(conn, moved, "queued", None, 1)
        ids.insert(1, moved)
        assert [t["id"] for t in tasks.queue(conn)] == ids


def test_tasks_with_the_same_position_can_be_told_apart(conn, plain_dir):
    a, b, c = (tasks.create(conn, n, plain_dir)["id"] for n in "abc")
    conn.execute("UPDATE tasks SET position = 7")
    tasks.move(conn, c, "queued", None, 1)
    assert [t["id"] for t in tasks.queue(conn)] == [a, c, b]


# --- the page -------------------------------------------------------------------------


@pytest.fixture
def shown(board, conn, repo):  # noqa: F811
    """The answers of the service for the page: a task that has a branch, but no counted
    attempt, and another one."""
    if not shutil.which("node"):
        pytest.skip("needs node")
    ids = [tasks.create(conn, "Change README.md", repo, title=title)["id"]
           for title in ("First", "Second")]
    tasks.set_status(conn, ids[0], "queued", branch="backlog/x", base_commit="abc")

    def answers():
        return {"state": board.get("/api/state").json(), "ids": ids,
                "details": {i: board.get(f"/api/tasks/{i}").json() for i in ids}}
    answers.ids = ids
    return answers


def test_the_page_offers_no_change_of_what_is_fixed(shown):
    got = run_page(shown(), """
const off = () => ["project_dir", "after_task"].map((n) => $("#edit-form")[n].disabled);
const seen = [];
for (const id of board.ids) { await open(id, "settings"); seen.push(off()); }
const overlap = [{ with: "Second", task_id: board.ids[1], files: ["README.md"] }];
for (const id of board.ids) {
  answers.push("");
  const chosen = askOverlap(taskById(id), overlap);
  seen.push($$("#overlap-after button").length);
  await chosen;
}
return seen;""")
    assert got == [[True, True], [False, False], 0, 1]


def test_the_page_says_that_a_task_waits_in_vain(shown, conn, repo):
    first = shown.ids[0]
    a = tasks.create(conn, "x", repo, title="Given up", status="hold")["id"]
    tasks.set_status(conn, first, "queued", after_task=a)
    tasks.archive(conn, a)
    got = run_page(shown(), """
const [one] = board.ids;
const mark = marksOf(taskById(one)).find((m) => m.icon === "lock").text;
await open(one);
const line = $("#panel-body").textContent;
await open(one, "settings");
const form = $("#edit-form");
return [mark, line, form.after_task.disabled, form.project_dir.disabled,
  form.after_task.options.length];""")
    assert got[0].startswith("Waits for") and got[0].endswith("archived before it was done")
    assert "archived before it was done. Run that one again" in got[1]
    assert got[2:] == [False, True, 2]
