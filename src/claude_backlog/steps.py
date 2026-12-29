"""The list of steps a task keeps in its STATE.md, and whether it keeps it
(design section 5, "The list of steps")."""

from __future__ import annotations

import json
import logging
import re
import threading
import time

from claude_backlog import paths
from claude_backlog.usage import worked_seconds

__all__ = ["Reader", "note", "parse", "record", "record_all", "saved", "unticked",
           "without"]

logger = logging.getLogger(__name__)

MAX_BYTES = 256 * 1024
FEWEST, MOST = 2, 20
NAME_LENGTH = 200
# How long the last good list of a running task stays when the file became bad:
# it may be half written.
KEEP_SECONDS = 10
# A list that is not kept is only worth a hint after this much work.
NOTE_SECONDS = 600
# The last minute of an attempt, and the fewest steps, for "only at the end".
END_SECONDS = 60
END_STEPS = 3
# Work without a tick after which the list of a running task may be behind.
STALE_SECONDS = 2 * 3600
NOT_WRITTEN = "This task has not written its list of steps."

_STEPS_HEADING = re.compile(r" {0,3}#{1,6}[ \t]+steps[ \t]*#*[ \t]*$", re.IGNORECASE)
_HEADING = re.compile(r" {0,3}#{1,6}(?:[ \t]|$)")
_STEP = re.compile(r"[-*][ \t]+\[([^\[\]])\](?:[ \t]+(.*))?$")
# A box anywhere in a line; not the index of "list[x]" or a link "[x](...)".
_BOX = re.compile(r"(?<![\w\])])\[[ xX~/!?>-]\](?!\()")

_recording = threading.Lock()


def _sections(text) -> tuple[list[str], int, int]:
    """The lines of ``text`` and where its "Steps" section begins (the heading)
    and ends; -1 when there is none."""
    lines = text.splitlines()
    start = next((i for i, line in enumerate(lines) if _STEPS_HEADING.match(line)), -1)
    if start < 0:
        return lines, -1, -1
    end = next((i for i in range(start + 1, len(lines)) if _HEADING.match(lines[i])),
               len(lines))
    return lines, start, end


def _step(line) -> dict | None:
    found = _STEP.match(line)
    if not found:
        return None
    return {"name": (found[2] or "").strip(), "done": found[1] in "xX"}


def parse(text) -> list[dict] | None:
    """The steps in the text of a STATE.md, ``[{"name", "done"}, ...]``, or None
    when it has no valid list."""
    lines, start, end = _sections(text)
    section = lines[start + 1:end] if start >= 0 else []
    if any(len(_BOX.findall(line)) > 1 for line in section):
        return None
    found = [step for line in section if (step := _step(line))]
    if not FEWEST <= len(found) <= MOST:
        return None
    for step in found:
        if len(step["name"]) > NAME_LENGTH:
            step["name"] = step["name"][:NAME_LENGTH - 3].rstrip() + "..."
    return found


def without(text) -> str | None:
    """The notes without the steps that the board shows as a list. What else
    stands in that section stays, under its heading. None when nothing is left."""
    lines, start, end = _sections(text)
    if start >= 0:
        kept = [line for line in lines[start + 1:end] if not _step(line)]
        if any(line.strip() for line in kept):
            kept = [lines[start], *kept]
        else:
            kept = []
            while end < len(lines) and not lines[end].strip():
                end += 1
        lines = [*lines[:start], *kept, *lines[end:]]
    return "\n".join(lines) + "\n" if any(line.strip() for line in lines) else None


def _open(task_id):
    """The size and time of a task's STATE.md and its path, or None."""
    path = paths.task_dir(task_id) / "STATE.md"
    try:
        stat = path.stat()
    except OSError:
        return None
    return path, stat


def _load(path, stat) -> list[dict] | None:
    if stat.st_size > MAX_BYTES:
        return None
    try:
        return parse(path.read_text(encoding="utf-8", errors="replace"))
    except OSError:
        return None


def _old(found, mtime, started) -> bool:
    """Is it the finished list of an earlier round? Then every step is ticked and
    the attempt that began at ``started`` has not touched the file."""
    return bool(found) and all(s["done"] for s in found) and mtime < started


def saved(task_id) -> list[dict] | None:
    """The list of a task that does not run, as it is in its file."""
    file = _open(task_id)
    return _load(*file) if file else None


class Reader:
    """The lists of the running tasks, for the board: a file is read again only
    when it changed, and a good list stays for KEEP_SECONDS."""

    def __init__(self, clock=time.time):
        self.clock = clock
        self._lock = threading.Lock()
        self._known = {}  # task id -> {"started", "stamp", "found", "good", "bad_since"}

    def running(self, task_id, started) -> list[dict] | None:
        """The list of the task whose attempt began at ``started``, or None."""
        file = _open(task_id)
        stamp = file and (file[1].st_mtime_ns, file[1].st_size, file[1].st_ino)
        with self._lock:
            known = self._known.get(task_id)
            if known is None or known["started"] != started:
                known = {"started": started, "stamp": None, "found": None,
                         "good": None, "bad_since": None}
                self._known[task_id] = known
            if stamp is None:
                known["found"] = None
            elif stamp != known["stamp"]:
                found = _load(*file)
                known["found"] = (None if _old(found, file[1].st_mtime, started or 0)
                                  else found)
            known["stamp"] = stamp
            if known["found"]:
                known["good"], known["bad_since"] = known["found"], None
            elif known["good"]:
                now = self.clock()
                if known["bad_since"] is None:
                    known["bad_since"] = now
                if now - known["bad_since"] >= KEEP_SECONDS:
                    known["good"] = None
            return known["good"]

    def forget_others(self, task_ids) -> None:
        """Only these tasks still run."""
        with self._lock:
            self._known = {t: k for t, k in self._known.items() if t in task_ids}


# --- is the list kept? ------------------------------------------------------------


def record(conn, run_id, now=None) -> None:
    """Look at the list of a running attempt and keep in ``runs.steps_log`` when
    it was first seen and when the number of ticked steps changed. Never raises."""
    now = now or time.time()
    try:
        with _recording:
            run = conn.execute("SELECT task_id, started_at, steps_log FROM runs WHERE "
                               "id = ? AND ended_at IS NULL AND steps_log IS NOT NULL",
                               (run_id,)).fetchone()
            file = run and _open(run["task_id"])
            if not file:
                return
            found, mtime = _load(*file), file[1].st_mtime
            if not found or _old(found, mtime, run["started_at"]):
                return
            log = json.loads(run["steps_log"])
            ticked = sum(s["done"] for s in found)
            if log and log[-1][1] == ticked:
                return
            # The looks are seconds apart; the file says when it was written.
            at = min(now, max(mtime, log[-1][0] if log else run["started_at"]))
            log.append([round(at, 1), ticked])
            conn.execute("UPDATE runs SET steps_log = ? WHERE id = ?",
                         (json.dumps(log), run_id))
    except Exception:
        logger.exception("could not record the steps of attempt %s", run_id)


def record_all(conn) -> None:
    """``record`` for every running attempt."""
    for row in conn.execute("SELECT id FROM runs WHERE ended_at IS NULL "
                            "AND steps_log IS NOT NULL").fetchall():
        record(conn, row["id"])


def unticked(runs, now) -> float:
    """How many seconds the running task worked since the number of its ticked
    steps last changed. ``runs`` are its attempts, the newest first."""
    total, ticked = 0.0, None
    for run in runs:
        log = run["steps_log"] and json.loads(run["steps_log"])
        if log == []:
            continue  # it ended before the list was seen, for example at a limit
        if not log or (ticked is not None and log[-1][1] != ticked):
            break
        ticked = log[-1][1]
        # The first entry is when the list was seen, not a tick.
        changed = len(log) > 1
        total += worked_seconds(run["log_path"],
                                log[-1][0] if changed else run["started_at"],
                                run["ended_at"] or now)
        if changed:
            break
    return total


def stale_note(found, seconds) -> str | None:
    """The hint that the list of a running task may be behind, or None."""
    if not found or all(s["done"] for s in found) or seconds < STALE_SECONDS:
        return None
    return (f"No step was ticked in the last {int(seconds // 3600)} hours of work, so "
            "the task may be further than this list shows.")


def note(status, run, found, worked) -> str | None:
    """The hint that a task does not keep its list, or None. ``run`` is its last
    attempt, ``found`` its list now and ``worked`` the seconds that attempt
    worked, None when that is not known."""
    if run is None or run["steps_log"] is None:
        return None  # from before the rule
    log = json.loads(run["steps_log"])
    long = worked is not None and worked >= NOTE_SECONDS
    running = run["ended_at"] is None
    if not log:
        if long and not (running and found):
            return NOT_WRITTEN
        if running:
            return None
    if status not in ("done", "archived") or run["result"] != "done" or not found:
        return None
    left = sum(not s["done"] for s in found)
    if left:
        return (f"The task is done, but {left} of {len(found)} steps "
                f"{'is' if left == 1 else 'are'} not ticked.")
    if (long and log and len(found) >= END_STEPS
            and not any(ticked for at, ticked in log
                        if at < run["ended_at"] - END_SECONDS)):
        return ("The steps were ticked only at the end, so the progress was not shown "
                "while it worked.")
    return None
