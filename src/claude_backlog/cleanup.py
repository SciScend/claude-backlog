"""Remove the worktrees of merged tasks (design section 6, "Remove merged worktrees").

Only the worktree goes. The branch, the task, its folder with the logs and the reports,
and Claude's sessions stay. A worktree with anything that is nowhere else is kept, and
so is one about which git cannot tell. No model is involved.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path

from claude_backlog import conflicts, gitops, packages, tasks

__all__ = ["has_worktree", "listing", "remove"]

logger = logging.getLogger(__name__)

# Ignored folders that tools make again by themselves. Installed packages have their
# own, stricter check (packages.installed).
CACHES = {"__pycache__", ".pytest_cache", ".ruff_cache"}

# Tasks in the other states may go on in their worktree.
WHY_NOT_ENDED = {
    "running": "it is running",
    "queued": "it is in the queue",
    "hold": "it is on hold",
    "drafting": "its prompt is being written",
    "attention": "it needs attention",
}
SHOWN = 5  # how many ignored files a reason names


def listing(conn, slots=()) -> list[dict]:
    """Every task with a worktree: what removing that would free (``size``, in bytes),
    or why it is kept (``keep``). ``slots``: the ids of the tasks that the runner has."""
    tips = conflicts.Tips()
    found = []
    for task in tasks.list_tasks(conn, include_archived=True):
        if not has_worktree(task):
            continue
        keep, size = _check(task, tips, slots)
        found.append({**{key: task[key] for key in ("id", "title", "project_dir",
                                                    "repo_root", "branch")},
                      "keep": keep, "size": size})
    return found


def has_worktree(task) -> bool:
    """Also one removed by hand has its record still."""
    return bool(task["repo_root"] and task["worktree"]
                and os.path.isdir(task["worktree"]))


def remove(conn, runner, task_id) -> int:
    """Remove the worktree of a merged task, after checking everything again. Returns
    the bytes it freed; raises TaskError with the reason when the worktree is kept."""
    root = tasks.get(conn, task_id)["repo_root"]
    if not root:
        raise tasks.TaskError("this task has no worktree")
    # A task that starts makes its worktree under the same lock.
    with runner.repo_lock(root):
        task = tasks.get(conn, task_id)
        if not has_worktree(task):
            raise tasks.TaskError("this task has no worktree")
        tips = conflicts.Tips()
        keep, size = _check(task, tips, runner.slots)
        if keep:
            raise tasks.TaskError(f"the worktree is kept: {keep}")
        conflicts.keep_work(conn, [task], tips)
        gitops.remove_clean_worktree(root, task["worktree"])
        tasks.forget_worktree(conn, task)
    logger.info("removed the worktree %s of %s; its branch %s stays at %s",
                task["worktree"], task_id, task["branch"],
                tips[root].get(task["branch"]))
    return size


def _check(task, tips, slots) -> tuple[str | None, int]:
    """Why the worktree is kept, or None and its size."""
    try:
        keep = _why_kept(task, tips, slots)
        return keep, 0 if keep else _size(task["worktree"])
    except (gitops.GitError, OSError) as exc:
        return f"it cannot be checked: {exc}", 0


def _why_kept(task, tips, slots) -> str | None:
    if task["id"] in slots:  # the runner has it before it is marked as running
        return WHY_NOT_ENDED["running"]
    if task["status"] not in ("done", "archived"):
        return WHY_NOT_ENDED.get(task["status"], f"it is {task['status']}")
    root, worktree = task["repo_root"], Path(task["worktree"])
    if task["branch"] not in tips[root]:
        return "its branch is not there any more"
    if not conflicts.is_merged(task, tips):
        if not conflicts.commit_count(task, tips):
            return "it has no commits, so nothing of it is merged"
        return f"it is not merged into {task['base_branch'] or 'its base branch'}"
    unsaved = gitops.unsaved(worktree)
    if unsaved:
        return f"it has unsaved work. {unsaved}"
    lost = gitops.only_in_history(worktree, task["branch"])
    if lost:
        return f"{lost} commit(s) are only in the history of this worktree, on no branch"
    if gitops.has_submodules(worktree):
        return "it has git submodules"
    if gitops.is_locked(worktree):
        return "it is locked (git worktree lock)"
    files = _ignored_files(worktree)
    if files:
        more = ", ..." if len(files) > SHOWN else ""
        return f"it has files that git ignores: {', '.join(files[:SHOWN])}{more}"
    return None


def _fail(error):
    raise error


def _ignored_files(worktree) -> list[str]:
    """What git ignores in the worktree, except caches and installed packages: files,
    or the top folder that has them; only as many as a reason needs."""
    installed = None
    found = []
    for name in gitops.ignored(worktree):
        if len(found) > SHOWN:
            break
        path = worktree / name
        if not name.endswith("/") or path.is_symlink():
            found.append(name)
            continue
        if path.name in CACHES:
            continue
        if installed is None:
            installed = set(packages.installed(worktree))
        if path not in installed and _has_files(path, installed):
            found.append(name)
    return found


def _has_files(folder, installed) -> bool:
    """Is there anything in an ignored folder but caches and installed packages?"""
    for parent, names, files in os.walk(folder, onerror=_fail):
        if files or any(Path(parent, name).is_symlink() for name in names):
            return True
        names[:] = [name for name in names
                    if name not in CACHES and Path(parent, name) not in installed]
    return False


def _size(folder) -> int:
    """The bytes on the disk that go with the folder. A file with other hard links (the
    cache of uv or pnpm) frees nothing."""
    total = 0
    for parent, _, files in os.walk(folder):
        for name in files:
            stat = os.lstat(os.path.join(parent, name))
            if stat.st_nlink == 1:
                total += stat.st_blocks * 512
    return total
