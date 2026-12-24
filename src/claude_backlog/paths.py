"""Where claude-backlog keeps its data."""

from __future__ import annotations

import contextlib
import os
import stat
from pathlib import Path

__all__ = ["HOME_ENV", "data_dir", "make_data_dir", "db_path", "task_dir",
           "worktree_dir", "reports_dir"]

HOME_ENV = "CLAUDE_BACKLOG_HOME"


def data_dir() -> Path:
    """``$CLAUDE_BACKLOG_HOME``, else ``$XDG_DATA_HOME/claude-backlog``."""
    explicit = os.environ.get(HOME_ENV)
    if explicit:
        return Path(explicit).expanduser()
    xdg = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    return Path(xdg) / "claude-backlog"


def make_data_dir() -> Path:
    """The data folder, for this user only (mode 0700): the prompts, the logs and the
    worktrees are nobody else's business. One from an older version is closed too."""
    folder = data_dir()
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    if stat.S_IMODE(folder.stat().st_mode) != 0o700:
        with contextlib.suppress(OSError):  # not mine, or the file system has no modes
            folder.chmod(0o700)
    return folder


def db_path() -> Path:
    return data_dir() / "backlog.db"


def task_dir(task_id: str) -> Path:
    """The task's own files: prompt, STATE.md, SUMMARY.md, logs."""
    return data_dir() / "tasks" / task_id


def worktree_dir(task_id: str) -> Path:
    return data_dir() / "worktrees" / task_id


def reports_dir() -> Path:
    return data_dir() / "reports"
