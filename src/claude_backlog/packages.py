"""The packages that a finished task installed (design section 6, "Installed packages")."""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
from pathlib import Path

from claude_backlog import paths

__all__ = ["installed", "remove_installed"]

logger = logging.getLogger(__name__)

# What venv, virtualenv, uv and the packages themselves put at the top of a virtual
# environment. One with anything else there (src/ of an editable install from git, my
# files) is kept.
VENV_NAMES = {"bin", "include", "lib", "lib64", "share", "etc", "man", "pyvenv.cfg",
              ".gitignore", ".lock", "CACHEDIR.TAG"}


def remove_installed(task) -> list[str]:
    """Remove the virtual environments and node_modules from the worktree of a task that
    is done, and from its scratch folder. Returns the folders that are gone. Never
    raises OSError: what cannot be removed stays."""
    removed = []
    # Without a worktree the task ran in my own folder, where nothing is removed.
    places = [(task["worktree"], False)] if task["worktree"] else []
    places.append((paths.task_dir(task["id"]) / "tmp", True))
    for place, scratch in places:
        for folder in installed(place, scratch):
            try:
                shutil.rmtree(folder)
                removed.append(str(folder))
            except OSError as exc:
                logger.warning("could not remove %s: %s", folder, exc)
    if removed:
        logger.info("removed the installed packages of %s: %s", task["id"],
                    ", ".join(removed))
    return removed


def installed(place, scratch=False) -> list[Path]:
    """The folders of installed packages under ``place`` that can be made again: git
    ignores all that is in them. ``scratch``: ``place`` may be outside a repository."""
    return [folder for folder in _installed(place) if _only_ignored(folder, scratch)]


def _installed(place) -> list[Path]:
    """The folders of installed packages under ``place``, without going into them or
    through links."""
    found = []
    for parent, names, _ in os.walk(place):
        inside = []
        for name in names:
            folder = Path(parent, name)
            if name == ".git" or folder.is_symlink():
                continue
            if name == "node_modules":
                if Path(parent, "package.json").is_file():
                    found.append(folder)
            elif (folder / "pyvenv.cfg").is_file():
                if _is_plain_venv(folder):
                    found.append(folder)
            else:
                inside.append(name)
        names[:] = inside
    return found


def _is_plain_venv(folder) -> bool:
    try:
        return set(os.listdir(folder)) <= VENV_NAMES
    except OSError:
        return False


def _only_ignored(folder, scratch) -> bool:
    """Does git ignore every file in ``folder``, and track none? When git cannot tell,
    the answer is no; outside a repository it is ``scratch``."""
    # From inside the folder: as an argument its name could be read as a pattern.
    result = subprocess.run(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"],
        cwd=folder, capture_output=True, text=True, errors="replace",
        env={**os.environ, "LC_ALL": "C"})
    if result.returncode == 0:
        return not result.stdout
    return scratch and "not a git repository" in result.stderr
