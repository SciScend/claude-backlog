"""Notes to a task while it runs, or for its next attempt (design section 6,
"Notes to a running task"): ``NOTES.md`` in the task's folder."""

from __future__ import annotations

import datetime
import re

from claude_backlog import paths, tasks

__all__ = ["FILE", "add", "read"]

FILE = "NOTES.md"
MAX_LENGTH = 10_000
_HEADING = re.compile(r"^## Note of (\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)$", re.MULTILINE)


def add(task_id, text) -> None:
    text = str(text or "").strip()
    if not text:
        raise tasks.TaskError("the note is empty")
    if len(text) > MAX_LENGTH:
        raise tasks.TaskError(f"the note is longer than {MAX_LENGTH} characters")
    path = paths.task_dir(task_id) / FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with path.open("a", encoding="utf-8") as f:
        f.write(f"## Note of {now}\n\n{text}\n\n")


def read(task_id) -> list[dict]:
    """The notes, oldest first: ``{"at", "text"}``, ``at`` in epoch seconds."""
    try:
        text = (paths.task_dir(task_id) / FILE).read_text(encoding="utf-8",
                                                          errors="replace")
    except OSError:
        return []
    parts = _HEADING.split(text)
    return [{"at": datetime.datetime.strptime(at, "%Y-%m-%d %H:%M:%S").timestamp(),
             "text": body.strip()}
            for at, body in zip(parts[1::2], parts[2::2], strict=True)]
