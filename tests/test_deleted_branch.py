"""A task still shows its work after its branch is deleted (design section 6, "A deleted
branch"): what is recorded of it, when, and what the API says without the branch."""

import logging
import shutil

import pytest

from claude_backlog import cli, conflicts, db, gitops, paths, tasks
from conftest import git
from test_keep_work import act, board, run  # noqa: F401 (board: a fixture)
from test_same_project import cards_by_title, finished
from test_server import client  # noqa: F401 (a fixture)

DONE = {"exit": 0, "summary": True, "commit": True}


def merge(repo, task):
    git(repo, "merge", "-q", "--no-ff", "--no-edit", f"backlog/{task['id']}")


def work_of(client, task):  # noqa: F811
    """What the panel shows of the task's work: commits, files and diff."""
    detail = client.get(f"/api/tasks/{task['id']}").json()
    diff = client.get(f"/api/tasks/{task['id']}/diff").json()
    return detail["commits"], detail["files"], diff


NOTHING = ([], [], {"text": "", "cut": False})


def detail_of(client, task):  # noqa: F811
    return client.get(f"/api/tasks/{task['id']}").json()


def kept(conn, task):
    now = tasks.get(conn, task["id"])
    return now["kept_base"], now["kept_tip"]


@pytest.mark.parametrize("archived", [False, True])
def test_a_merged_task_shows_its_work_without_its_branch(board, conn, repo, plan,  # noqa: F811
                                                         archived):
    t = tasks.create(conn, "one", repo)
    plan(DONE)
    run(board)
    assert act(board, t, "archive").status_code == 200  # removes the worktree
    if not archived:
        tasks.set_status(conn, t["id"], "done")
    merge(repo, t)
    before = work_of(board, t)
    assert all(before)
    git(repo, "branch", "-d", f"backlog/{t['id']}")
    assert work_of(board, t) == before
    detail = detail_of(board, t)
    assert detail["task"]["merged"] is True
    assert (detail["deleted_branch"], detail["merge"], detail["merge_command"]) == (
        "merged", None, None)
    if not archived:
        card = cards_by_title(board)["one"]
        assert (card["merged"], card["commits"], card["branch_deleted"]) == (True, 1, True)


def test_an_attempt_records_its_commits(board, conn, repo, plan):  # noqa: F811
    t = tasks.create(conn, "one", repo)
    plan(DONE)
    run(board)
    assert kept(conn, t) == (git(repo, "rev-parse", "main"),
                             git(repo, "rev-parse", f"backlog/{t['id']}"))


def test_delete_the_branch_keeps_the_work_of_a_merged_task(board, conn, repo,  # noqa: F811
                                                           plan):
    t = tasks.create(conn, "one", repo)
    plan(DONE, {**DONE, "file": "second.txt"})
    run(board)
    merge(repo, t)
    before = work_of(board, t)
    assert act(board, t, "delete-branch").status_code == 200
    assert gitops.branch_tips(repo).keys() == {"main"}
    now = tasks.get(conn, t["id"])
    assert (now["branch"], now["base_commit"], now["base_branch"], now["fixed"]) == (
        None, None, "main", False)
    assert work_of(board, t) == before
    assert detail_of(board, t)["deleted_branch"] == "merged"
    card = cards_by_title(board)["one"]
    assert (card["merged"], card["commits"], card["branch_deleted"]) == (True, 1, False)
    # On hold it is not in the merge check of the board, but still merged.
    act(board, t, "hold")
    assert detail_of(board, t)["deleted_branch"] == "merged"
    # Again from the beginning: only the new work.
    act(board, t, "queue")
    run(board)
    detail = detail_of(board, t)
    assert detail["task"]["base_commit"] == git(repo, "rev-parse", "main")
    assert [f["file"] for f in detail["files"]] == ["second.txt"]
    assert len(detail["commits"]) == 1 and detail["deleted_branch"] is None
    assert detail["task"]["merged"] is False


@pytest.mark.parametrize("by_hand", [False, True])
def test_delete_the_branch_forgets_work_that_is_not_merged(client, conn, repo,  # noqa: F811
                                                           by_hand):
    t = finished(conn, repo, "one", {"one.txt": "x\n"})
    assert work_of(client, t) != NOTHING
    if by_hand:
        git(repo, "branch", "-D", t["branch"])
        assert detail_of(client, t)["deleted_branch"] == "unmerged"
    assert act(client, t, "delete-branch").status_code == 200
    assert work_of(client, t) == NOTHING
    assert kept(conn, t) == (None, None)
    assert detail_of(client, t)["deleted_branch"] is None


@pytest.mark.parametrize("on_board", [False, True])
def test_a_commit_by_hand_is_recorded(client, conn, repo, on_board):  # noqa: F811
    t = finished(conn, repo, "one", {"one.txt": "x\n"})
    conflicts.keep_all(conn)
    git(repo, "switch", "-q", t["branch"])
    git(repo, "commit", "-q", "--allow-empty", "-m", "by hand")
    git(repo, "switch", "-q", "main")
    if on_board:
        assert act(client, t, "merge").status_code == 200
    else:
        merge(repo, t)
        client.get("/api/state")
    git(repo, "branch", "-d", t["branch"])
    assert [c["subject"] for c in work_of(client, t)[0]] == [
        "by hand", f"work on {t['branch']}"]


def test_a_commit_in_the_branch_of_an_archived_task_is_recorded(client, conn, repo):  # noqa: F811
    t = finished(conn, repo, "one", {"one.txt": "x\n"})
    tasks.archive(conn, t["id"])
    client.get("/api/archived")
    assert kept(conn, t) == (t["base_commit"], git(repo, "rev-parse", t["branch"]))


def test_the_start_fills_in_the_older_tasks(client, conn, repo, tmp_path, caplog):  # noqa: F811
    lost = tasks.create(conn, "lost", repo)
    tasks.set_status(conn, lost["id"], "done", branch="b", base_commit="1" * 40,
                     repo_root=str(tmp_path / "gone"))
    broken = tmp_path / "broken"
    (broken / ".git").mkdir(parents=True)
    tasks.set_status(conn, tasks.create(conn, "broken", repo)["id"], "done", branch="b",
                     base_commit="1" * 40, repo_root=str(broken))
    old = [finished(conn, repo, name, {f"{name}.txt": "x\n"}) for name in ("a", "b", "c")]
    tasks.archive(conn, old[1]["id"])
    git(repo, "branch", "-D", old[2]["branch"])
    tasks.create(conn, "never ran", repo)
    with caplog.at_level(logging.INFO, "claude_backlog.conflicts"):
        conflicts.keep_all(conn)
        conflicts.keep_all(conn)
    for t in old[:2]:
        assert kept(conn, t) == (t["base_commit"], git(repo, "rev-parse", t["branch"]))
    assert kept(conn, lost) == kept(conn, old[2]) == (None, None)
    assert [r.getMessage() for r in caplog.records] == [
        f"the commits of 2 tasks are recorded, {new} of them now; the branches of 3 tasks "
        "were not found" for new in (2, 0)]
    assert detail_of(client, old[2])["deleted_branch"] == "unknown"
    assert detail_of(client, lost)["deleted_branch"] == "no-repository"


def test_an_error_of_one_repository_does_not_stop_the_start(conn, repo, monkeypatch):
    tasks.set_status(conn, tasks.create(conn, "a", repo)["id"], "done", branch="b",
                     base_commit="1" * 40, repo_root="/closed")
    t = finished(conn, repo, "b", {"b.txt": "x\n"})
    read = gitops.branch_tips

    def tips(root):
        if root == "/closed":
            raise PermissionError(root)
        return read(root)

    monkeypatch.setattr(gitops, "branch_tips", tips)
    conflicts.keep_all(conn)
    assert kept(conn, t)[1] == git(repo, "rev-parse", t["branch"])


def test_commits_that_git_removed_are_said_to_be_lost(client, conn, repo):  # noqa: F811
    t = finished(conn, repo, "one", {"one.txt": "x\n"})
    client.get("/api/state")
    git(repo, "merge", "-q", "--squash", t["branch"])
    git(repo, "commit", "-q", "-m", "squashed")
    git(repo, "branch", "-D", t["branch"])
    assert detail_of(client, t)["deleted_branch"] == "unmerged"
    git(repo, "reflog", "expire", "--expire=now", "--all")
    git(repo, "gc", "-q", "--prune=now")
    assert detail_of(client, t)["deleted_branch"] == "lost"
    assert work_of(client, t) == NOTHING
    assert client.get("/api/state").status_code == 200


def test_run_again_after_git_deleted_the_branch(board, conn, repo, plan):  # noqa: F811
    t = tasks.create(conn, "one", repo)
    plan(DONE, {"exit": 0, "summary": True}, {**DONE, "file": "second.txt"})
    run(board)
    merge(repo, t)
    act(board, t, "archive")
    git(repo, "branch", "-d", f"backlog/{t['id']}")
    act(board, t, "queue")
    run(board)  # it commits nothing
    assert work_of(board, t) == NOTHING
    base, tip = kept(conn, t)
    assert base == tip
    act(board, t, "queue")
    run(board)
    assert [f["file"] for f in work_of(board, t)[1]] == ["second.txt"]
    # A deleted branch without commits says just that.
    gitops.remove_worktree(repo, paths.worktree_dir(t["id"]))
    git(repo, "branch", "-f", f"backlog/{t['id']}", base)
    client_state = cards_by_title(board)["one"]
    assert client_state["commits"] == 0
    git(repo, "branch", "-D", f"backlog/{t['id']}")
    assert detail_of(board, t)["deleted_branch"] == "empty"


def test_reading_the_board_again_writes_nothing(client, conn, repo):  # noqa: F811
    t = finished(conn, repo, "one", {"one.txt": "x\n"})
    gone = finished(conn, repo, "two", {"two.txt": "x\n"})
    client.get("/api/state")
    git(repo, "branch", "-D", gone["branch"])

    def version():  # changes with every write of another connection
        return conn.execute("PRAGMA data_version").fetchone()[0]

    def read():
        client.get("/api/state")
        client.get("/api/archived")
        detail_of(client, t)
        detail_of(client, gone)

    read()
    before = version()
    read()
    assert version() == before
    git(repo, "branch", "-f", t["branch"], "main")
    revision, updated = db.revision(conn), tasks.get(conn, t["id"])["updated_at"]
    read()
    assert version() != before, "the branch moved"
    assert (db.revision(conn), tasks.get(conn, t["id"])["updated_at"]) == (
        revision, updated), "the page does not refresh for it"


def test_what_changed_meanwhile_is_not_overwritten(conn, repo):
    t = finished(conn, repo, "one", {"one.txt": "x\n"})
    tasks.set_status(conn, t["id"], "done", branch=None, base_commit=None)
    assert conflicts.keep_work(conn, [t], conflicts.Tips()) == 0
    assert kept(conn, t) == (None, None)


def test_another_project_does_not_get_the_old_work(client, conn, repo, tmp_path):  # noqa: F811
    t = finished(conn, repo, "one", {"one.txt": "x\n"})
    merge(repo, t)
    act(client, t, "delete-branch")
    tasks.update(conn, t["id"], {"project_dir": str(repo), "title": "same"})
    assert all(kept(conn, t))
    other = tmp_path / "other"
    shutil.copytree(repo, other)
    tasks.update(conn, t["id"], {"project_dir": str(other)})
    assert kept(conn, t) == (None, None)


def test_a_deleted_branch_is_not_in_the_merge_check(client, conn, repo, capsys):  # noqa: F811
    gone = finished(conn, repo, "gone", {"README.md": "one\n"})
    merged = finished(conn, repo, "merged", {"m.txt": "x\n"})
    finished(conn, repo, "there", {"README.md": "two\n"})
    merge(repo, merged)
    cards_by_title(client)
    for t in (gone, merged):
        git(repo, "branch", "-D", t["branch"])
    cards = cards_by_title(client)
    assert [cards[n]["conflicts"] for n in ("gone", "there")] == [[], []]
    assert cards["gone"]["merged"] is False and cards["gone"]["branch_deleted"] is True
    assert act(client, gone, "merge").status_code == 400
    assert act(client, gone, "resolve").status_code == 400
    after = tasks.create(conn, "after", repo, after_task=gone["id"])
    assert tasks.start_point(conn, after) == (git(repo, "rev-parse", "main"), None)
    capsys.readouterr()
    cli.main(["list", "-C", str(repo)])
    said = capsys.readouterr().out
    assert gone["id"] in said and merged["id"] not in said
    assert said.count("changes: README.md") == 1  # of the one that has its branch


def on_a_deleted_base(conn, repo, title="one", merged=True):
    """A finished task whose base branch, "feature", was deleted: after a merge into the
    main branch, or without one."""
    main = gitops.current_branch(repo)
    git(repo, "switch", "-q", "-c", "feature")
    t = finished(conn, repo, title, {f"{title}.txt": "x\n"})
    t = tasks.set_status(conn, t["id"], "done", base_branch="feature")
    if merged:
        merge(repo, t)
    git(repo, "switch", "-q", main)
    if merged:
        git(repo, "merge", "-q", "feature")
    git(repo, "branch", "-D", "feature")
    return t


@pytest.mark.parametrize("without_branch", [False, True])
def test_merged_into_main_when_the_base_branch_is_gone(client, conn, repo,  # noqa: F811
                                                       capsys, without_branch):
    t = on_a_deleted_base(conn, repo)
    client.get("/api/state")  # records the commits
    if without_branch:
        git(repo, "branch", "-D", t["branch"])
    card = cards_by_title(client)["one"]
    assert (card["merged"], card["merged_into"], card["conflicts"]) == (True, "main", [])
    detail = detail_of(client, t)
    assert (detail["task"]["merged_into"], detail["merge"]) == ("main", None)
    assert detail["deleted_branch"] == ("merged" if without_branch else None)
    assert cli.main(["list", "-C", str(repo)]) == 0
    assert "one" not in capsys.readouterr().out
    tasks.set_status(conn, t["id"], "archived")
    archived = detail_of(client, t)["task"]
    assert (archived["merged"], archived["merged_into"]) == (True, "main")


def test_not_merged_when_neither_branch_has_the_work(client, conn, repo):  # noqa: F811
    t = on_a_deleted_base(conn, repo, merged=False)
    card = cards_by_title(client)["one"]
    assert (card["merged"], card["merged_into"], card["conflicts"]) == (False, None, [])
    state = detail_of(client, t)["merge"]
    assert state["ok"] is False and "feature does not exist any more" in state["reason"]


def test_the_base_branch_counts_as_long_as_it_exists(client, conn, repo):  # noqa: F811
    git(repo, "branch", "other")
    t = finished(conn, repo, "one", {"one.txt": "x\n"})
    tasks.set_status(conn, t["id"], "done", base_branch="other")
    merge(repo, t)  # into main, not into "other"
    assert cards_by_title(client)["one"]["merged"] is False


def test_the_main_branch(repo):
    assert gitops.main_branch(repo, {"main": "1", "master": "2", "trunk": "3"}) == "main"
    assert gitops.main_branch(repo, {"master": "2", "trunk": "3"}) == "master"
    assert gitops.main_branch(repo, {"trunk": "3"}) is None
    git(repo, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/trunk")
    assert gitops.main_branch(repo, {"main": "1", "trunk": "3"}) == "trunk"
    assert gitops.main_branch(repo, {"main": "1"}) == "main"  # not there as a local one
