"""The work of a task is never deleted, or committed wrongly, without a word: the end of
an attempt, Archive, Delete and Delete the branch, with the real runner behind the API."""

import subprocess
import time

import pytest
from starlette.testclient import TestClient

from claude_backlog import db, gitops, paths, tasks
from claude_backlog.runner import Runner
from claude_backlog.server import Service, create_app
from conftest import git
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


# --- the commit at the end of an attempt ------------------------------------------


def lock_index(repo, task) -> dict:
    """A step of the fake that leaves the lock of a killed git in the worktree."""
    return {str(repo / ".git" / "worktrees" / task["id"] / "index.lock"): ""}


def files_on(repo, branch):
    return git(repo, "ls-tree", "-r", "--name-only", branch).splitlines()


def test_a_commit_that_fails_needs_attention(board, conn, repo, plan):
    t = tasks.create(conn, "x", repo)
    after = tasks.create(conn, "y", repo, after_task=t["id"])
    plan({"write": {"left.txt": "work", **lock_index(repo, t)}, "exit": 0, "summary": True})
    run(board)
    t = tasks.get(conn, t["id"])
    assert t["status"] == "attention"
    assert "not committed" in t["note"] and "index.lock" in t["note"]
    assert (paths.worktree_dir(t["id"]) / "left.txt").read_text() == "work"
    attempt = conn.execute("SELECT result FROM runs WHERE task_id = ?",
                           (t["id"],)).fetchone()
    assert attempt["result"] == "attention"
    assert tasks.get(conn, after["id"])["attempts"] == 0, "it would start without the work"


def test_a_task_goes_on_after_a_commit_that_failed(board, conn, repo, plan):
    # Unfinished: the next attempt works in the same worktree, so nothing is lost.
    t = tasks.create(conn, "x", repo)
    plan({"write": {"left.txt": "work", **lock_index(repo, t)}, "exit": 3})
    run(board)
    t = tasks.get(conn, t["id"])
    assert t["status"] == "queued" and "not committed" in t["note"]
    next(iter(map(type(repo), lock_index(repo, t)))).unlink()
    plan({"exit": 0, "summary": True})
    run(board)
    t = tasks.get(conn, t["id"])
    assert (t["status"], t["note"]) == ("done", None)
    assert "left.txt" in files_on(repo, t["branch"])


def test_a_worktree_that_is_gone_is_said(board, conn, repo, plan):
    t = tasks.create(conn, "x", repo)
    gitdir = paths.worktree_dir(t["id"]) / ".git"
    plan({"write": {str(gitdir): "gitdir: /no/such\n"}, "exit": 0, "summary": True})
    run(board)
    t = tasks.get(conn, t["id"])
    assert t["status"] == "attention"
    assert "not committed" in t["note"], "an error of git is not a clean worktree"


def test_the_commit_of_the_leftovers_is_not_signed(board, conn, repo, plan):
    # Nobody is there to type the passphrase of the key.
    git(repo, "config", "commit.gpgsign", "true")
    git(repo, "config", "gpg.program", "/bin/false")
    t = tasks.create(conn, "x", repo)
    plan({"write": {"left.txt": "work"}, "exit": 0, "summary": True})
    run(board)
    t = tasks.get(conn, t["id"])
    assert (t["status"], t["note"]) == ("done", None)
    assert "left.txt" in files_on(repo, t["branch"])


def test_new_files_count_when_git_is_set_to_hide_them(board, conn, repo, plan):
    git(repo, "config", "status.showUntrackedFiles", "no")
    t = tasks.create(conn, "x", repo)
    plan({"write": {"left.txt": "work"}, "exit": 0, "summary": True})
    run(board)
    assert "left.txt" in files_on(repo, tasks.get(conn, t["id"])["branch"])


def test_an_error_of_git_is_not_a_clean_folder(board, repo):
    (repo / ".git" / "index").write_bytes(b"broken")
    with pytest.raises(gitops.GitError):
        gitops.is_dirty(repo)
    with pytest.raises(gitops.GitError):
        gitops.unsaved(repo)
    info = board.get("/api/project-info", params={"path": str(repo)}).json()
    assert info["dirty"] is True and info["branches"] == ["main"]


def test_a_paused_task_can_be_resumed_when_its_commit_failed(board, conn, repo, plan):
    t = tasks.create(conn, "x", repo)
    plan({"write": {"left.txt": "work", **lock_index(repo, t)}, "sleep": True,
          "sleep_seconds": 20, "exit": 130})
    board.runner.start("run-now")
    assert until((paths.worktree_dir(t["id"]) / "left.txt").exists)
    act(board, t, "pause")
    board.runner.wait(20)
    card = board.get(f"/api/tasks/{t['id']}").json()["task"]
    assert card["paused"] is True and "not committed" in card["note"]
    assert act(board, t, "hold").json()["task"]["note"] == card["note"]
    queued = tasks.move(conn, t["id"], "queued")
    assert queued["note"].startswith("what it left is not committed")


# --- an unfinished merge ----------------------------------------------------------


@pytest.fixture
def clash(conn, repo):
    """A task whose branch and main change the same line of a.txt."""
    (repo / "a.txt").write_text("base\n")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "a")
    base = git(repo, "rev-parse", "HEAD")
    t = tasks.create(conn, "x", repo)
    branch = f"backlog/{t['id']}"
    worktree = paths.worktree_dir(t["id"])
    gitops.ensure_worktree(str(repo), branch, worktree, base)
    (worktree / "a.txt").write_text("task\n")
    git(worktree, "commit", "-qam", "task side")
    (repo / "a.txt").write_text("main\n")
    git(repo, "commit", "-qam", "main side")
    with db.transaction(conn):
        conn.execute("UPDATE tasks SET branch = ?, worktree = ?, base_commit = ? "
                     "WHERE id = ?", (branch, str(worktree), base, t["id"]))
    return tasks.get(conn, t["id"])


def start_operation(worktree, *command):
    """A merge or the like that stops at the conflict."""
    result = subprocess.run(["git", *command], cwd=worktree, capture_output=True)
    assert result.returncode != 0


@pytest.mark.parametrize("command, what", [
    (("merge", "main"), "a merge"), (("rebase", "main"), "a rebase"),
    (("cherry-pick", "main"), "a cherry-pick")])
def test_a_task_paused_in_a_merge_does_not_commit_the_markers(board, conn, repo, plan,
                                                              clash, command, what):
    tip = git(repo, "rev-parse", clash["branch"])
    plan({"write": {"started": ""}, "sleep": True, "sleep_seconds": 20, "exit": 130})
    board.runner.start("run-now")
    worktree = paths.worktree_dir(clash["id"])
    assert until((worktree / "started").exists)
    start_operation(worktree, *command)
    act(board, clash, "pause")
    board.runner.wait(20)
    t = tasks.get(conn, clash["id"])
    assert t["status"] == "hold" and f"{what} is not finished" in t["note"]
    assert gitops.operation_in_progress(worktree) == what, "for the next attempt"
    assert "<<<<<<<" in (worktree / "a.txt").read_text()
    assert git(repo, "rev-parse", clash["branch"]) == tip
    assert gitops.merge_conflicts(repo, "main", clash["branch"]) == ["a.txt"]


def test_a_finished_task_with_an_open_merge_needs_attention(board, conn, repo, plan, clash):
    start_operation(clash["worktree"], "merge", "main")
    plan({"exit": 0, "summary": True})
    run(board)
    t = tasks.get(conn, clash["id"])
    assert t["status"] == "attention" and "a merge is not finished" in t["note"]


def test_conflicts_without_a_merge_are_not_committed(repo, clash):
    worktree = paths.worktree_dir(clash["id"])
    (worktree / "a.txt").write_text("changed\n")
    git(worktree, "stash")
    (worktree / "a.txt").write_text("changed too\n")
    git(worktree, "commit", "-qam", "more")
    start_operation(worktree, "stash", "pop")
    with pytest.raises(gitops.GitError, match="conflicts is not finished"):
        gitops.commit_all(worktree, "left")


# --- work beside the task's branch ------------------------------------------------


@pytest.mark.parametrize("commit", [
    [], [["commit", "-q", "--allow-empty", "-m", "beside"]]])
def test_work_on_a_detached_head_is_kept_and_said(board, conn, repo, plan, commit):
    t = tasks.create(conn, "x", repo)
    plan({"git": [["checkout", "-q", "--detach"], *commit], "write": {"left.txt": "work"},
          "exit": 0, "summary": True})
    run(board)
    t = tasks.get(conn, t["id"])
    kept = f"{t['branch']}-detached"
    assert t["status"] == "attention"
    assert kept in t["note"] and "detached HEAD" in t["note"]
    assert "left.txt" in files_on(repo, kept)
    assert "left.txt" not in files_on(repo, t["branch"])
    # The next attempt goes on there: the same branch keeps its work, and it is said again.
    act(board, t, "retry")
    plan({"write": {"next.txt": "more"}, "exit": 0, "summary": True})
    run(board)
    t = tasks.get(conn, t["id"])
    assert t["status"] == "attention" and kept in t["note"]
    assert "next.txt" in files_on(repo, kept)
    assert not gitops.branch_exists(repo, f"{kept}-2")


def test_work_on_another_branch_is_said(board, conn, repo, plan):
    t = tasks.create(conn, "x", repo)
    plan({"git": [["checkout", "-q", "-b", "mine"],
                  ["commit", "-q", "--allow-empty", "-m", "beside"]],
          "write": {"left.txt": "work"}, "exit": 0, "summary": True})
    run(board)
    t = tasks.get(conn, t["id"])
    assert t["status"] == "attention"
    assert "on the branch mine" in t["note"] and "1 commit is only there" in t["note"]
    # The branch may be one of mine: nothing is committed on it.
    assert "1 file is not committed" in t["note"]
    assert git(repo, "log", "-1", "--format=%s", "mine") == "beside"
    assert (paths.worktree_dir(t["id"]) / "left.txt").exists()


@pytest.mark.parametrize("to", [["checkout", "-q", "--detach"],
                                ["checkout", "-q", "-b", "same"]])
def test_leaving_the_branch_without_work_is_no_problem(board, conn, repo, plan, to):
    t = tasks.create(conn, "x", repo)
    plan({"commit": True, "git": [to], "exit": 0, "summary": True})
    run(board)
    t = tasks.get(conn, t["id"])
    assert (t["status"], t["note"]) == ("done", None)


def test_another_detached_head_does_not_replace_the_kept_branch(repo, clash):
    worktree = paths.worktree_dir(clash["id"])
    for n, name in enumerate(["detached", "detached-2"]):
        git(worktree, "checkout", "-q", "--detach", clash["branch"])
        git(worktree, "commit", "-q", "--allow-empty", "-m", f"beside {n}")
        assert f"{clash['branch']}-{name}" in gitops.beside(worktree, clash["branch"])
    kept = f"{clash['branch']}-detached"
    assert git(repo, "log", "-1", "--format=%s", kept) == "beside 0"
    assert git(repo, "log", "-1", "--format=%s", f"{kept}-2") == "beside 1"


# --- what removes the worktree ----------------------------------------------------


def left_behind(board, conn, repo, plan, name="temp/model.py"):
    """A done task with a new file that the commit left out."""
    t = tasks.create(conn, "x", repo)
    plan({"commit": True, "write": {name: "real work"}, "exit": 0, "summary": True})
    run(board)
    t = tasks.get(conn, t["id"])
    assert t["status"] == "done" and "not committed" in t["note"]
    return t


@pytest.mark.parametrize("action", REMOVING)
def test_the_worktree_goes_only_when_i_agreed_to_what_is_lost(board, conn, repo, plan,
                                                              action):
    t = left_behind(board, conn, repo, plan)
    file = paths.worktree_dir(t["id"]) / "temp" / "model.py"
    r = act(board, t, action)
    assert r.status_code == 409
    lost = r.json()["unsaved"]
    assert lost == "1 file is not committed:\ntemp/model.py"
    assert "temp/model.py" in r.json()["error"]
    # Something else is there now: what I agreed to is not what would be lost.
    (file.parent / "new.py").write_text("more")
    r = act(board, t, action, discard=lost)
    assert r.status_code == 409 and "2 files are not committed" in r.json()["unsaved"]
    assert act(board, t, action, discard=True).status_code == 409
    assert file.read_text() == "real work"
    assert tasks.get(conn, t["id"]) == t
    assert gitops.branch_exists(repo, t["branch"])

    assert act(board, t, action, discard=r.json()["unsaved"]).status_code == 200
    assert not paths.worktree_dir(t["id"]).exists()
    assert gitops.branch_exists(repo, t["branch"]) == (action != "delete-branch")


@pytest.mark.parametrize("action", REMOVING)
def test_nothing_is_asked_when_all_is_committed(board, conn, repo, plan, action):
    (repo / ".gitignore").write_text("cache/\n")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "ignore")
    t = tasks.create(conn, "x", repo)
    plan({"commit": True, "write": {"cache/x": "made again any time"}, "exit": 0,
          "summary": True})
    run(board)
    assert act(board, t, action).status_code == 200
    assert not paths.worktree_dir(t["id"]).exists()


def test_what_a_worktree_has_that_no_branch_has(repo, clash, tmp_path):
    worktree = paths.worktree_dir(clash["id"])
    assert not gitops.unsaved(worktree)
    assert not gitops.unsaved(tmp_path / "gone")
    git(worktree, "checkout", "-q", "--detach")
    git(worktree, "commit", "-q", "--allow-empty", "-m", "beside")
    assert str(gitops.unsaved(worktree)) == "1 commit is on no branch."
    git(worktree, "branch", "kept")
    assert not gitops.unsaved(worktree)
    start_operation(worktree, "merge", "main")
    for n in range(12):
        (worktree / f"n{n:02}.txt").write_text("x")
    text = str(gitops.unsaved(worktree))
    assert text.startswith("A merge is not finished.\n13 files are not committed:\na.txt\n")
    assert text.endswith("n08.txt\nand 3 more")


def test_archive_asks_when_git_cannot_tell(board, conn, repo, clash):
    tasks.set_status(conn, clash["id"], "done")
    (paths.worktree_dir(clash["id"]) / ".git").write_text("gitdir: /no/such\n")
    r = act(board, clash, "archive")
    assert r.status_code == 409 and "Git cannot tell" in r.json()["unsaved"]
    assert tasks.get(conn, clash["id"])["status"] == "done"
    assert act(board, clash, "archive", discard=r.json()["unsaved"]).status_code == 200


def test_archive_keeps_the_work_of_a_commit_that_failed(board, conn, repo, plan):
    t = tasks.create(conn, "x", repo)
    plan({"write": {"left.txt": "work", **lock_index(repo, t)}, "exit": 0, "summary": True})
    run(board)
    r = act(board, t, "archive")
    assert r.status_code == 409 and "left.txt" in r.json()["unsaved"]
    assert (paths.worktree_dir(t["id"]) / "left.txt").exists()
