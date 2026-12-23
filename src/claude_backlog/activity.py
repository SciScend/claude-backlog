"""What an attempt did, from the events nightshift writes (design section 5,
"What an attempt did"). Never from its log."""

from __future__ import annotations

import json
from pathlib import Path

from claude_backlog.usage import events_path, tail_events

__all__ = ["KINDS", "files", "last_action", "opened_at", "read", "shorten"]

# The events that the page shows.
KINDS = ("action", "action-end", "say", "session", "resume-failed", "wait", "wait-end")
# How much of the file one answer reads, and where it begins in a long file.
CHUNK = 400_000
# The tools that work on a file which their target names.
READS = frozenset({"Read", "NotebookRead"})
CHANGES = frozenset({"Edit", "MultiEdit", "NotebookEdit", "Write"})


def shorten(target, folders) -> str:
    """``target`` with the paths inside ``folders`` (the worktree, the project,
    the task's folder) relative to them."""
    for folder in folders:
        if not folder:
            continue
        folder = str(folder).rstrip("/")
        for start in (f"cd {folder} && ", f"cd {folder}; "):
            target = target.removeprefix(start)
        target = target.replace(folder + "/", "")
        target = target.replace(folder, ".")
    return target


def _row(event, folders) -> dict | None:
    if event.get("event") not in KINDS or not isinstance(event.get("time"), int | float):
        return None
    row = {k: event[k] for k in ("time", "event", "id", "tool", "text", "agent", "failed",
                                 "reason", "until") if k in event}
    if "target" in event:
        row["target"] = shorten(str(event["target"]), folders)
    return row


def read(log_path, offset=0, folders=()) -> dict:
    """The events of the attempt whose log is ``log_path`` from ``offset`` on, at
    most ``CHUNK`` bytes of them: ``rows``, the next ``offset``, and ``more`` when
    the file goes on. Offset 0 of a long file begins near its end, and ``cut``
    says so; -1 begins at its start. ``known`` is False without a file."""
    result = {"rows": [], "offset": 0, "more": False, "cut": False, "known": False}
    if not log_path:
        return result
    try:
        with open(events_path(log_path), "rb") as f:
            size = f.seek(0, 2)
            start = max(0, offset)
            if offset == 0 and size > CHUNK:
                start = size - CHUNK
                f.seek(start)
                start += len(f.readline())  # the rest of a cut line
                result["cut"] = True
            f.seek(start)
            data = f.read(CHUNK)
    except OSError:
        return result
    end = data.rfind(b"\n") + 1  # a line that is being written comes next time
    result.update(known=True, offset=start + end, more=end > 0 and start + len(data) < size)
    for line in data[:end].decode("utf-8", errors="replace").splitlines():
        try:
            row = _row(json.loads(line), folders)
        except (ValueError, AttributeError):
            continue
        if row:
            result["rows"].append(row)
    return result


def last_action(log_path, folders=()) -> dict | None:
    """The last action of the attempt: ``{"time", "tool", "target", "ended",
    "failed"}``; None when its session has not done anything yet, or it waits."""
    ended = {}
    for event in reversed(tail_events(log_path)):
        kind = event.get("event")
        if kind in ("wait", "session"):
            return None
        if kind == "action-end":
            ended[event.get("id")] = bool(event.get("failed"))
        elif kind == "action":
            row = _row(event, folders)
            if row is None:
                continue
            return {"time": row["time"], "tool": str(row.get("tool") or "tool"),
                    "target": row.get("target", ""), "ended": row.get("id") in ended,
                    "failed": ended.get(row.get("id"), False)}
    return None


def _actions(log_path):
    """All actions of the attempt."""
    if not log_path or not Path(events_path(log_path)).exists():
        return
    with open(events_path(log_path), encoding="utf-8", errors="replace") as f:
        for line in f:
            if '"action"' not in line:
                continue
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if event.get("event") == "action":
                yield event


def opened_at(log_path, name) -> float | None:
    """When the attempt last did something with the file ``name``."""
    found = None
    for event in _actions(log_path):
        if name in str(event.get("target")):
            found = event.get("time")
    return found


def files(log_path, folders=()) -> dict[str, list[str]]:
    """The files that the attempt read and those it changed with its tools, in the
    order of the first time. What its commands did with files is not known."""
    changed, read_ = {}, {}
    for event in _actions(log_path):
        found = changed if event.get("tool") in CHANGES else read_
        if event.get("tool") not in READS | CHANGES or not event.get("target"):
            continue
        # Codex changes several files in one action.
        for name in str(event["target"]).split(", "):
            found[shorten(name, folders)] = True
    return {"changed": list(changed), "read": [f for f in read_ if f not in changed]}
