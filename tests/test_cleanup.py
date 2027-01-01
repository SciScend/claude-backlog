"""Remove merged worktrees (design section 6): what goes, what is kept and why, and that
nothing but the worktree goes."""

import logging
import shutil
import subprocess

import pytest

from claude_backlog import cleanup, cli, gitops, packages, paths, tasks
from conftest import git
from test_deleted_branch import merge, work_of
from test_keep_work import act, board, run  # noqa: F401 (board: a fixture)
from test_same_project import cards_by_title, finished

SUMMARY = "# Done\n\n## Questions for you\n\n1. Which color?\n"


def ended(conn, repo, title="one"):
    """A done task with a commit, its worktree and its folder with logs."""
    task = finished(conn, repo, title, {f"{title}.txt": "x\n"})
    folder = paths.worktree_dir(task["id"])
    gitops.ensure_worktree(repo, task["branch"], folder, task["base_commit"])
    (paths.task_dir(task["id"]) / "logs").mkdir(parents=True)
    (paths.task_dir(task["id"]) / "logs" / "1.log").write_text("log\n")
    (paths.task_dir(task["id"]) / "SUMMARY.md").write_text(SUMMARY)
    return tasks.set_status(conn, task["id"], "done", worktree=str(folder))


@pytest.fixture
def task(conn, repo):
    """A task merged in a terminal, in a repository that ignores some files."""
    (repo / ".gitignore").write_text("*.env\ndata/\n.venv/\nnode_modules/\n__pycache__/\n"
                                     ".pytest_cache/\n.ruff_cache/\n")
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "ignore")
    t = ended(conn, repo)
    merge(repo, t)
    return t


def folder_of(task):
    return paths.worktree_dir(task["id"])


def why(board, task):  # noqa: F811
    """Why the worktree is kept: the list and the removal must agree."""
    found = {t["id"]: t["keep"] for t in board.get("/api/worktrees").json()["tasks"]}
    answer = act(board, task, "remove-worktree")
    keep = found[task["id"]]
    if keep is None:
        assert answer.status_code == 200, answer.text
    else:
        assert answer.status_code == 400 and keep in answer.json()["error"]
    return keep


def everything(folder):
    return {str(p.relative_to(folder)): p.read_bytes() for p in folder.rglob("*")
            if p.is_file()}


def test_only_the_worktree_goes(board, conn, repo, task, caplog):  # noqa: F811
    before, tip = work_of(board, task), git(repo, "rev-parse", task["branch"])
    files, card = everything(paths.task_dir(task["id"])), cards_by_title(board)["one"]
    now = tasks.get(conn, task["id"])
    with caplog.at_level(logging.INFO):
        assert why(board, task) is None
    assert not folder_of(task).exists()
    assert str(folder_of(task)) not in git(repo, "worktree", "list")
    assert git(repo, "rev-parse", task["branch"]) == tip and tip in caplog.text
    assert everything(paths.task_dir(task["id"])) == files
    assert all(before) and work_of(board, task) == before
    after = tasks.get(conn, task["id"])
    assert after["worktree"] is None
    changed = {k for k in after if after[k] != now[k]}
    assert changed <= {"worktree", "kept_base", "kept_tip"}
    again = cards_by_title(board)["one"]
    for key in ("merged", "decisions", "commits", "needs", "updated_at"):
        assert again[key] == card[key]
    assert board.get("/api/worktrees").json()["tasks"] == []
    assert act(board, task, "remove-worktree").status_code == 400


def test_it_runs_again_on_its_branch(board, conn, repo, task, plan):  # noqa: F811
    assert why(board, task) is None
    act(board, task, "queue")
    plan({"exit": 0, "summary": True, "commit": True, "file": "second.txt"})
    run(board)
    assert (folder_of(task) / "one.txt").exists()
    assert [f["file"] for f in work_of(board, task)[1]] == ["one.txt", "second.txt"]


def test_caches_and_installed_packages_go(board, task):  # noqa: F811
    folder = folder_of(task)
    for name in ("__pycache__", ".pytest_cache", "src/.ruff_cache", ".venv/lib",
                 "node_modules/x"):
        (folder / name).mkdir(parents=True)
        (folder / name / "file").write_text("x")
    (folder / ".venv" / "pyvenv.cfg").write_text("")
    (folder / "package.json").write_text("{}")
    git(folder, "add", "package.json")
    git(folder, "commit", "-q", "-m", "package")
    merge(task["repo_root"], task)
    assert why(board, task) is None
    assert not folder.exists()


# What was made in the worktree, and what the reason says.
KEPT = {
    "a new file": (lambda f: (f / "new.txt").write_text("x"), "new.txt"),
    "a changed file": (lambda f: (f / "one.txt").write_text("y"), "one.txt"),
    "an ignored file": (lambda f: (f / "secret.env").write_text("x"), "secret.env"),
    "an ignored folder": (lambda f: ((f / "data").mkdir(),
                                     (f / "data" / "a.csv").write_text("x")), "data/"),
    "my file in .venv": (lambda f: ((f / ".venv" / "src").mkdir(parents=True),
                                    (f / ".venv" / "pyvenv.cfg").write_text(""),
                                    (f / ".venv" / "src" / "a.py").write_text("x")),
                         ".venv/"),
    "node_modules without a package.json": (
        lambda f: ((f / "node_modules").mkdir(),
                   (f / "node_modules" / "a.js").write_text("x")), "node_modules/"),
    "a detached commit": (lambda f: (git(f, "switch", "-q", "--detach"),
                                     git(f, "commit", "-q", "--allow-empty", "-m", "d")),
                          "on no branch"),
    "a commit only in the history": (
        lambda f: (git(f, "switch", "-q", "--detach"),
                   git(f, "commit", "-q", "--allow-empty", "-m", "d"),
                   git(f, "switch", "-q", f"backlog/{f.name}")), "only in the history"),
    "a lock": (lambda f: git(f, "worktree", "lock", str(f)), "locked"),
    "no git any more": (lambda f: (f / ".git").unlink(), "cannot be checked"),
}


@pytest.mark.parametrize("what", KEPT)
def test_what_would_be_lost_is_kept(board, conn, task, what):  # noqa: F811
    make, said = KEPT[what]
    make(folder_of(task))
    files = everything(folder_of(task))
    assert said in why(board, task)
    assert everything(folder_of(task)) == files
    assert tasks.get(conn, task["id"])["worktree"]


def test_a_draft_of_a_commit_stays_in_the_history_of_the_branch(board, repo, task):  # noqa: F811
    folder = folder_of(task)
    git(folder, "commit", "-q", "--allow-empty", "-m", "draft")
    draft = git(folder, "rev-parse", "HEAD")
    git(folder, "commit", "-q", "--allow-empty", "--amend", "-m", "final")
    merge(repo, task)
    assert why(board, task) is None
    assert draft in git(repo, "reflog", "show", "--format=%H", task["branch"])


def test_a_submodule_is_kept(board, repo, task, tmp_path):  # noqa: F811
    folder = folder_of(task)
    head = git(repo, "rev-parse", "HEAD")
    git(folder, "update-index", "--add", "--cacheinfo", f"160000,{head},sub")
    (folder / "sub").mkdir()
    git(folder, "commit", "-q", "-m", "sub")
    merge(repo, task)
    assert "submodules" in why(board, task)


def test_work_that_is_not_merged_is_kept(board, conn, repo):  # noqa: F811
    assert "not merged into main" in why(board, ended(conn, repo))


def test_a_squash_merge_is_kept(board, conn, repo):  # noqa: F811
    t = ended(conn, repo)
    git(repo, "merge", "-q", "--squash", t["branch"])
    git(repo, "commit", "-q", "-m", "squashed")
    assert "not merged into main" in why(board, t)


@pytest.mark.parametrize("status", ["running", "queued", "hold", "attention"])
def test_a_task_that_can_go_on_is_kept(board, conn, task, status):  # noqa: F811
    tasks.set_status(conn, task["id"], status)
    assert why(board, task) == cleanup.WHY_NOT_ENDED[status]
    tasks.set_status(conn, task["id"], "done")


def test_a_task_that_the_runner_has_is_kept(board, task):  # noqa: F811
    board.runner.slots[task["id"]] = {}
    try:
        assert why(board, task) == "it is running"
    finally:
        del board.runner.slots[task["id"]]


def test_it_is_checked_again_at_the_removal(board, task):  # noqa: F811
    assert board.get("/api/worktrees").json()["tasks"][0]["keep"] is None
    (folder_of(task) / "late.txt").write_text("x")
    answer = act(board, task, "remove-worktree")
    assert answer.status_code == 400 and "late.txt" in answer.json()["error"]
    assert (folder_of(task) / "late.txt").exists()


def test_git_refuses_what_came_after_the_check(board, conn, task, monkeypatch):  # noqa: F811
    monkeypatch.setattr(cleanup, "_why_kept", lambda *args: None)
    (folder_of(task) / "late.txt").write_text("x")
    assert act(board, task, "remove-worktree").status_code == 409
    assert (folder_of(task) / "late.txt").exists()
    assert tasks.get(conn, task["id"])["worktree"]


def test_a_folder_removed_by_hand_is_not_listed(board, task):  # noqa: F811
    assert cards_by_title(board)["one"]["has_worktree"] is True
    shutil.rmtree(folder_of(task))
    assert cards_by_title(board)["one"]["has_worktree"] is False
    assert board.get("/api/worktrees").json()["tasks"] == []
    assert act(board, task, "remove-worktree").status_code == 400


def test_a_hard_link_frees_nothing(task, tmp_path):
    before = cleanup._size(folder_of(task))
    cached = tmp_path / "cached"
    cached.write_bytes(b"x" * 100_000)
    (folder_of(task) / "linked").hardlink_to(cached)
    assert cleanup._size(folder_of(task)) == before


def test_installed_is_only_what_git_ignores(repo):
    (repo / "node_modules").mkdir()
    (repo / "package.json").write_text("{}")
    (repo / "node_modules" / "a.js").write_text("x")
    assert packages.installed(repo) == []


# --- the command line -------------------------------------------------------------

@pytest.fixture
def service(board, monkeypatch):  # noqa: F811
    def api(method, path, data=None, timeout=10):
        answer = board.request(method, path, json=data)
        if answer.status_code != 200:
            raise SystemExit(answer.json()["error"])
        return answer.json()
    monkeypatch.setattr(cli, "_api", api)


def test_clean_shows_first_and_removes_with_yes(service, conn, repo, task, capsys):
    other = ended(conn, repo, "two")
    assert cli.main(["clean"]) == 0
    out = capsys.readouterr().out
    assert task["id"] in out.split("Would be removed")[1]
    assert f"{other['id']}: it is not merged" in out
    assert folder_of(task).exists()
    assert cli.main(["clean", "--yes", "-C", str(repo)]) == 0
    assert not folder_of(task).exists() and folder_of(other).exists()


def test_clean_goes_on_after_a_failure(service, conn, repo, task, capsys, monkeypatch):
    other = ended(conn, repo, "two")
    merge(repo, other)
    real = gitops.remove_clean_worktree

    def remove(root, path):
        if str(path) == str(folder_of(task)):
            raise gitops.GitError("no")
        real(root, path)
    monkeypatch.setattr(gitops, "remove_clean_worktree", remove)
    assert cli.main(["clean", "--yes"]) == 1
    got = capsys.readouterr()
    assert task["id"] in got.err and "Removed 1 of 2" in got.out
    assert folder_of(task).exists() and not folder_of(other).exists()


def test_clean_only_in_one_repository(service, task, plain_dir, tmp_path, capsys):
    assert cli.main(["clean", "-C", str(plain_dir)]) == 2
    other = tmp_path / "other"
    subprocess.run(["git", "init", "-q", str(other)], check=True)
    assert cli.main(["clean", "--yes", "-C", str(other)]) == 0
    assert folder_of(task).exists()
