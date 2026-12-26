"""A task that is done does not keep the packages it installed (design section 6,
"Installed packages")."""

from types import SimpleNamespace

import pytest

from claude_backlog import packages, paths, tasks
from conftest import git
from test_runner import make_runner, run_queue  # noqa: F401


@pytest.fixture
def ignoring(repo):
    """A repository that ignores what is installed, and data."""
    (repo / ".gitignore").write_text(".venv/\nnode_modules/\ndata/\n")
    (repo / "package.json").write_text("{}")
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "ignore")
    return repo


INSTALLED = {
    ".venv/pyvenv.cfg": "home = /usr/bin\n",
    ".venv/lib/python3/site-packages/x.py": "",
    "node_modules/x/index.js": "",
}


def write(folder, names):
    for name in names:
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x")


@pytest.fixture
def tree(conn, ignoring):
    """The worktree of a task, and what is removed from it."""
    task = tasks.create(conn, "x", ignoring)
    folder = paths.worktree_dir(task["id"])
    git(ignoring, "worktree", "add", "-q", "-b", "work", str(folder))
    task["worktree"] = str(folder)

    def removed():
        return sorted(p.removeprefix(f"{folder}/")
                      for p in packages.remove_installed(task))
    return SimpleNamespace(path=folder, removed=removed, task=task)


def test_a_done_task_keeps_its_work_and_not_its_packages(
        conn, ignoring, plan, make_runner):  # noqa: F811
    task = tasks.create(conn, "x", ignoring)
    scratch = paths.task_dir(task["id"]) / "tmp"
    plan({"exit": 0, "summary": True, "commit": True, "write": {
        **INSTALLED, "data/a.db": "mine", str(scratch / "pw/pyvenv.cfg"): "",
        str(scratch / "shot.png"): "a picture"}})
    run_queue(make_runner())
    worktree = paths.worktree_dir(task["id"])
    assert tasks.get(conn, task["id"])["status"] == "done"
    assert not (worktree / ".venv").exists()
    assert not (worktree / "node_modules").exists()
    assert not (scratch / "pw").exists()
    assert (worktree / "work.txt").exists()
    assert (worktree / "data/a.db").read_text() == "mine"
    assert (scratch / "shot.png").exists()


@pytest.mark.parametrize("end, status", [({"exit": 0}, "attention"),
                                         ({"exit": 3}, "queued")])
def test_a_task_that_is_not_done_keeps_its_packages(
        conn, ignoring, plan, make_runner, end, status):  # noqa: F811
    task = tasks.create(conn, "x", ignoring)
    plan({**end, "write": INSTALLED})
    run_queue(make_runner())
    assert tasks.get(conn, task["id"])["status"] == status
    assert all((paths.worktree_dir(task["id"]) / name).exists() for name in INSTALLED)


def test_nothing_is_removed_from_my_own_folder(
        conn, plain_dir, plan, make_runner):  # noqa: F811
    (plain_dir / "package.json").write_text("{}")
    task = tasks.create(conn, "x", plain_dir)
    plan({"exit": 0, "summary": True, "write": INSTALLED})
    run_queue(make_runner())
    assert tasks.get(conn, task["id"])["status"] == "done"
    assert all((plain_dir / name).exists() for name in INSTALLED)


def test_an_error_leaves_the_task_done(
        conn, ignoring, make_runner, monkeypatch):  # noqa: F811
    def broken(task):
        raise RuntimeError("no")
    monkeypatch.setattr(packages, "remove_installed", broken)
    task = tasks.create(conn, "x", ignoring)
    run_queue(make_runner())
    assert tasks.get(conn, task["id"])["status"] == "done"


def test_a_folder_that_cannot_be_removed_is_no_error(tree, monkeypatch):
    def refuse(folder):
        raise PermissionError("no")
    write(tree.path, INSTALLED)
    monkeypatch.setattr(packages.shutil, "rmtree", refuse)
    assert tree.removed() == []


def test_packages_of_subfolders_are_found(tree):
    write(tree.path, ["web/package.json", "web/node_modules/x/node_modules/y/a.js",
                      "api/.venv/pyvenv.cfg"])
    assert tree.removed() == ["api/.venv", "web/node_modules"]


def test_a_venv_that_ignores_itself_is_removed(tree):
    # uv writes a .gitignore with "*" into it, so the repository need not ignore it.
    write(tree.path, ["env/pyvenv.cfg", "env/bin/python"])
    (tree.path / "env/.gitignore").write_text("*")
    assert tree.removed() == ["env"]


@pytest.mark.parametrize("names", [
    ["env/pyvenv.cfg"],  # not ignored
    [".venv/pyvenv.cfg", ".venv/src/lib/mine.py"],  # more than an environment
    [".venv/notes.txt"],  # not an environment
    ["sub/node_modules/x.js"],  # no package.json: nothing says how to install it
])
def test_what_may_be_work_is_kept(tree, names):
    write(tree.path, names)
    assert tree.removed() == []
    assert all((tree.path / name).exists() for name in names)


def test_a_folder_with_a_tracked_file_is_kept(tree):
    write(tree.path, INSTALLED)
    git(tree.path, "add", "-f", "node_modules/x/index.js")
    assert tree.removed() == [".venv"]


def test_links_are_neither_followed_nor_removed(tree, tmp_path):
    write(tmp_path / "mine", ["package.json", *INSTALLED])
    (tree.path / "node_modules").symlink_to(tmp_path / "mine/node_modules")
    (tree.path / "data").symlink_to(tmp_path / "mine")
    assert tree.removed() == []
    assert all((tmp_path / "mine" / name).exists() for name in INSTALLED)


def test_nothing_is_removed_when_git_cannot_tell(tree):
    write(tree.path, INSTALLED)
    (tree.path / ".git").write_text("gitdir: /no/such\n")
    assert tree.removed() == []


def test_a_repository_in_the_scratch_folder_keeps_what_it_tracks(tree):
    clone = paths.task_dir(tree.task["id"]) / "tmp/clone"
    write(clone, ["package.json", "node_modules/x.js"])
    git(clone, "init", "-q")
    git(clone, "add", ".")
    assert tree.removed() == []
