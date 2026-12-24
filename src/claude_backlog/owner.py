"""Which service owns the data folder (design section 2, "One service for each data
folder").

The service holds an exclusive lock on a file of the folder for as long as it lives, so
a second one cannot take over the tasks that it runs. The system frees the lock when the
process ends, however that happens. The file says the port on which the service really
answers, for the commands; it means nothing while nobody holds the lock.
"""

from __future__ import annotations

import contextlib
import fcntl
import json
import os
import time

from claude_backlog import paths

__all__ = ["LOCK_FILE", "AlreadyRuns", "Lock", "running", "take"]

LOCK_FILE = "service.lock"
# How long a service waits for the lock: a command that looks holds it for a moment.
PATIENCE_SECONDS = 1.0


class AlreadyRuns(RuntimeError):
    """Another service works with this data folder."""


class Lock:
    """The lock of the service on its data folder, until ``release``."""

    def __init__(self, file):
        self._file = file
        self._write({"pid": os.getpid()})

    def _write(self, fields) -> None:
        self._file.seek(0)
        self._file.truncate()
        self._file.write(json.dumps(fields) + "\n")
        self._file.flush()

    def set_port(self, port) -> None:
        """The port is bound: from here on the commands may use it."""
        self._write({"pid": os.getpid(), "port": port})

    def release(self) -> None:
        self._file.close()


def take(patience=PATIENCE_SECONDS) -> Lock:
    """Make this process the service of the data folder. Raises AlreadyRuns."""
    file = open(paths.make_data_dir() / LOCK_FILE, "a+", encoding="utf-8")  # noqa: SIM115
    deadline = time.monotonic() + patience
    while True:
        try:
            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return Lock(file)
        except BlockingIOError:
            if time.monotonic() < deadline:
                time.sleep(0.05)
                continue
            found = _read(file)
            file.close()
            raise AlreadyRuns(_who(found)) from None


def running() -> dict | None:
    """The service of this data folder: its ``pid`` and ``port`` (None: it is just
    starting). None when no service runs."""
    try:
        file = open(paths.data_dir() / LOCK_FILE, encoding="utf-8")  # noqa: SIM115
    except FileNotFoundError:
        return None
    with file:
        try:
            fcntl.flock(file, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            return _read(file)
    return None


def _read(file) -> dict:
    found = {}
    with contextlib.suppress(ValueError):  # it is being written
        file.seek(0)
        found = json.loads(file.read())
    return {"pid": found.get("pid"), "port": found.get("port")}


def _who(found) -> str:
    process = f" (process {found['pid']})" if found["pid"] else ""
    board = (f", with the board at http://127.0.0.1:{found['port']}/"
             if found["port"] else "")
    return (f"a service already runs on the data in {paths.data_dir()}{process}{board}. "
            "To try another one, give it a data folder of its own: "
            f"{paths.HOME_ENV}=$(mktemp -d) claude-backlog serve --port N")
