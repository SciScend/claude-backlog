"""The states of a task: what a new round of attempts resets, and what stays fixed as long
as the task has a branch. With the real runner behind the API; the page's part with node."""

import shutil
import subprocess

import pytest

from claude_backlog import paths, tasks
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
