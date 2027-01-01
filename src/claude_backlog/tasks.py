"""Tasks: creating, editing, ordering, and the task file format."""

from __future__ import annotations

import datetime
import json
import os
import re
import sqlite3
import time
import unicodedata
from pathlib import Path

from claude_backlog import asking, db, gitops, models, settings

__all__ = [
    "AGENTS",
    "STATUSES",
    "PAUSED_NOTE",
    "is_paused",
    "agent_of",
    "working_agent",
    "other_agent",
    "end_position",
    "PRIORITIES",
    "TaskError",
    "create",
    "get",
    "list_tasks",
    "queue",
    "runnable",
    "next_queued",
    "waits_for",
    "branch_name",
    "start_point",
    "starts_from",
    "written_line",
    "run_now_problem",
    "update",
    "move",
    "set_status",
    "start_draft",
    "finish_draft",
    "fail_draft",
    "due_drafts",
    "answer",
    "open_blocking",
    "with_answers",
    "archive",
    "delete",
    "parse_task_file",
    "format_task_file",
    "slugify",
]

# "drafting": Claude is writing the prompt; the task never runs in this state.
STATUSES = ("drafting", "hold", "queued", "running", "done", "attention", "archived")
PRIORITIES = {"high": 1, "normal": 2, "low": 3}
PRIORITY_NAMES = {v: k for k, v in PRIORITIES.items()}
# Who does a task (design section 15). "either": Claude or Codex, whichever
# pool has room; the agents that run sessions are RUN_AGENTS.
AGENTS = ("claude", "codex", "either")
RUN_AGENTS = ("claude", "codex")

# Fields that can be changed while a task is not running.
EDITABLE = {"title", "prompt", "priority", "model", "effort", "max_windows", "budget",
            "use_leftover", "resume_session", "project_dir",
            "base_branch", "after_task", "agent", "decision_mode"}
# Fields that can be changed while it runs too: nightshift reads them again
# from the task's limits file (design section 4, "Ceilings and budgets").
RUNNING_EDITABLE = {"budget", "use_leftover", "max_windows"}
# A change to one of these lets a resting task try again at once.
ENDS_REST = {"budget", "use_leftover", "model"}
# Fields fixed once the task has started, because its branch depends on them: as long
# as it has a branch, also when a new round of attempts begins (to_dict, "fixed").
FIXED_AFTER_START = {"project_dir", "base_branch", "after_task"}
# The states that end a round of attempts. A task that leaves one of them begins a new
# round, wherever it goes: with attempts at 0 the runner sets the old report aside.
ENDED = ("done", "attention", "archived")
NEW_ROUND = {"attempts": 0, "windows_used": None, "finished_at": None, "note": None,
             "paused": 0}
# The note of a task I paused while it ran. It is only text: the column "paused" says it.
PAUSED_NOTE = "paused by you"
RUNNING = "the task is running; stop it first"
# For _write: a task that runs is not changed.
NOT_RUNNING = "AND status != 'running'"
# The author of a prompt that the board made itself (create's merge_ref).
OWN_PROMPT = "claude-backlog"
# The author of a prompt from before the board recorded it (schema 29).
UNKNOWN_AUTHOR = "unknown"
# Where the user's answers to Claude's questions go in the prompt.
ANSWERS_HEADING = "## Answers from the user"

_CYRILLIC = dict(zip(
    "абвгдежзийклмнопрстуфхцчшщъьюяыэё",
    ["a", "b", "v", "g", "d", "e", "zh", "z", "i", "y", "k", "l", "m", "n", "o", "p",
     "r", "s", "t", "u", "f", "h", "ts", "ch", "sh", "sht", "a", "y", "yu", "ya", "y",
     "e", "yo"],
    strict=True,
))


class TaskError(ValueError):
    pass


class NoTask(TaskError):
    """There is no task with this id (any more)."""


def slugify(text: str, limit: int = 32) -> str:
    text = "".join(_CYRILLIC.get(c, c) for c in text.lower())
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    text = re.sub(r"[^a-z0-9]+", "-", text).strip("-")
    return text[:limit].rstrip("-") or "task"


def _priority(value) -> int:
    if isinstance(value, str):
        if value.lower() in PRIORITIES:
            return PRIORITIES[value.lower()]
        if value.isdigit():
            value = int(value)
    if value in (1, 2, 3):
        return value
    raise TaskError("priority must be high, normal or low")


def _clean_max_windows(value):
    if value in (None, ""):
        return None
    value = str(value).strip()
    if not (value.isdecimal() and int(value) > 0):
        raise TaskError("max windows must be a whole number above 0")
    return value


def _clean_budget(value):
    """A weekly budget in percent, or None for the default."""
    if value in (None, ""):
        return None
    try:
        pct = float(str(value).strip().rstrip("%").strip())
    except ValueError:
        pct = 0
    if not 0 < pct <= 100:
        raise TaskError("the weekly budget must be a percentage above 0 and at most 100")
    return pct


def _clean_agent(value):
    """claude, codex or either; None for the setting."""
    if value is None:
        return None
    word = str(value).strip().lower()
    if word in ("", "default"):
        return None
    if word not in AGENTS:
        raise TaskError(f"the agent must be one of {', '.join(AGENTS)}")
    return word


def _clean_decision_mode(value):
    """auto or ask; None for the setting."""
    word = str(value or "").strip().lower()
    if word in ("", "default"):
        return None
    if word not in asking.MODES:
        raise TaskError(f"decisions must be one of {', '.join(asking.MODES)}")
    return word


def other_agent(agent: str) -> str:
    """The agent that is not ``agent``."""
    return "codex" if agent == "claude" else "claude"


def is_paused(task) -> bool:
    """Did I pause this task while it ran?"""
    return task["status"] == "hold" and bool(task["paused"])


def is_finished(task) -> bool:
    """May a task that starts after this one start? It is done, or was when I archived
    it."""
    return task["status"] == "done" or (task["status"] == "archived"
                                        and task["archived_from"] == "done")


def is_given_up(task) -> bool:
    """Was it archived before it was done? Then what starts after it waits in vain."""
    return task["status"] == "archived" and not is_finished(task)


def agent_of(task: dict, default_agent: str = "claude") -> str:
    """The agent that does ``task``'s next attempt: its own agent, else the
    setting; for "either", the agent it uses now (that of its last attempt,
    or the setting's when that names one, else Claude)."""
    chosen = task.get("agent") or default_agent or "claude"
    if chosen in RUN_AGENTS:
        return chosen
    current = task.get("current_agent")
    if current in RUN_AGENTS:
        return current
    return default_agent if default_agent in RUN_AGENTS else "claude"


def working_agent(task: dict, default_agent: str = "claude") -> str:
    """The agent whose limits hold for ``task``: of a running one the agent that does
    it, whatever the setting says now, else that of its next attempt."""
    if task["status"] == "running" and task["current_agent"] in RUN_AGENTS:
        return task["current_agent"]
    return agent_of(task, default_agent)


def _flag(value) -> int:
    if isinstance(value, str):
        return int(value.strip().lower() in ("1", "true", "yes", "on"))
    return int(bool(value))


def _choice(value) -> int | None:
    """A yes/no that may be left to the setting: None (empty, "default"),
    1 or 0."""
    if value is None:
        return None
    if isinstance(value, str):
        word = value.strip().lower()
        if word in ("", "default"):
            return None
        if word in ("1", "true", "yes", "on"):
            return 1
        if word in ("0", "false", "no", "off"):
            return 0
        raise TaskError(f"{value!r} is not yes, no or default")
    return int(bool(value))


def to_dict(row: sqlite3.Row) -> dict:
    task = dict(row)
    task["questions"] = json.loads(task["questions"]) if task["questions"] else []
    task["priority_name"] = PRIORITY_NAMES[task["priority"]]
    task["in_git"] = bool(task["repo_root"])
    task["fixed"] = bool(task["attempts"] or task["branch"])  # see FIXED_AFTER_START
    return task


def get(conn, task_id) -> dict:
    row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
    if row is None:
        raise NoTask(f"no task {task_id!r}")
    return to_dict(row)


def list_tasks(conn, include_archived=False) -> list[dict]:
    sql = "SELECT * FROM tasks"
    if not include_archived:
        sql += " WHERE status != 'archived'"
    sql += " ORDER BY priority, position, created_at"
    return [to_dict(r) for r in conn.execute(sql)]


def queue(conn) -> list[dict]:
    rows = conn.execute(
        "SELECT * FROM tasks WHERE status = 'queued' "
        "ORDER BY priority, position, created_at"
    )
    return [to_dict(r) for r in rows]


def waits_for(conn, task) -> dict | None:
    """The unfinished task that ``task`` starts after, or None if it may start."""
    if not task.get("after_task"):
        return None
    row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task["after_task"],)).fetchone()
    if row is None or is_finished(row):
        return None
    return to_dict(row)


def branch_name(task) -> str:
    """The task's branch, also before its first attempt makes it."""
    return task["branch"] or f"backlog/{task['id']}"


def start_point(conn, task) -> tuple[str, str | None]:
    """Where a new branch starts: the base branch, or the branch of the task
    this one starts after, unless that is merged into the base branch already.

    Returns the commit, and the other task's branch when it starts from
    that (None when it starts from the base branch).
    """
    root = task["repo_root"]
    base = gitops.resolve_commit(root, task["base_branch"] or "HEAD")
    if not task["after_task"]:
        return base, None
    try:
        before = get(conn, task["after_task"])
    except TaskError:
        return base, None
    if not (before["branch"] and gitops.branch_exists(root, before["branch"])):
        return base, None
    tip = gitops.resolve_commit(root, before["branch"])
    if gitops.is_ancestor(root, tip, base):
        return base, None
    return tip, before["branch"]


def starts_from(conn, task) -> str | None:
    """The name of the branch that the task's branch started from, or will start from
    as things are now ("HEAD" for a detached one). None in a folder without git."""
    root = task["repo_root"]
    if not root:
        return None
    base = task["base_branch"] or "HEAD"
    if task["base_commit"]:  # it has started
        return task["base_ref"] or base
    if not task["after_task"]:
        return base
    try:
        before = waits_for(conn, task)
        # The next attempt of the other task makes its branch, or its first commits.
        if before and not (before["branch"] and gitops.branch_exists(root, before["branch"])
                           and gitops.resolve_commit(root, before["branch"])
                           != before["base_commit"]):
            return branch_name(before)
        return start_point(conn, task)[1] or base
    except gitops.GitError:  # the repository or the base branch is gone
        return base


def _author(written_by, effort=None, edited=False) -> dict:
    """The columns that say who wrote a prompt. Without a model it is the user, and
    then there is no effort and nothing to edit."""
    name = " ".join(str(written_by or "").split()) or None
    return {"written_by": name,
            "written_effort": " ".join(str(effort or "").split()) or None
            if name else None,
            "prompt_edited": int(bool(name and edited))}


def written_line(task) -> str | None:
    """Who wrote the prompt, in words for the panel; None while there is none."""
    if task["status"] == "drafting" or not task["prompt"].strip():
        return None
    if not task["written_by"]:
        return "Written by you"
    if task["written_by"] == UNKNOWN_AUTHOR:
        line = "Author not recorded"
    else:
        line = f"Written by {models.display_name(task['written_by'])}"
    if task["written_effort"]:
        line += f", {task['written_effort']} effort"
    return line + (", edited by you" if task["prompt_edited"] else "")


def _same_text(one: str, other: str) -> bool:
    """Do the texts differ at most in the ends of the lines and the space around?"""
    def lines(text):
        return [line.rstrip() for line in text.strip().splitlines()]
    return lines(one) == lines(other)


def resting(task, now=None) -> bool:
    """Does the task rest until its weekly budget, or the weekly limit of its
    model, allows it again?"""
    return bool(task.get("rest_until")) and task["rest_until"] > (now or time.time())


def _not_ready(task) -> str | None:
    """Why a task on hold cannot go to the queue, or None."""
    if not task["prompt"].strip():
        return "the task has no prompt yet: retry the draft or write it"
    if open_blocking(task):
        return "answer the questions that block this task first"
    return None


def run_now_problem(conn, task) -> str | None:
    """Why Run now cannot start this task (design section 4, "Run now on a
    task"), or None when it can."""
    if task["status"] == "running":
        return "the task is running already"
    if task["status"] not in ("queued", "hold"):
        return "the task is not in the queue or on hold"
    if task["status"] == "hold" and _not_ready(task):
        return _not_ready(task)
    before = waits_for(conn, task)
    if before and is_given_up(before):
        return (f"the task waits for \"{before['title']}\", which was archived before it "
                "was done")
    if before:
        return f"the task waits for \"{before['title']}\" to finish first"
    if resting(task):
        ends = datetime.datetime.fromtimestamp(task["rest_until"])
        return ("the task has reached its weekly budget or the weekly limit of its "
                f"model and rests until {ends:%a %d %b %H:%M}; raise its budget or "
                "change its model to run it now")
    return None


def runnable(conn) -> list[dict]:
    """The queue without the tasks that wait for another task or rest."""
    now = time.time()
    return [t for t in queue(conn) if waits_for(conn, t) is None and not resting(t, now)]


def wake_resting(conn) -> None:
    """Let the resting tasks without a budget of their own try again: the
    default budget has changed."""
    with db.transaction(conn):
        conn.execute("UPDATE tasks SET rest_until = NULL "
                     "WHERE budget IS NULL AND rest_until IS NOT NULL")


def rest_ends(conn) -> float | None:
    """When the first resting task of the queue may try again, or None."""
    now = time.time()
    ends = [t["rest_until"] for t in queue(conn)
            if resting(t, now) and waits_for(conn, t) is None]
    return min(ends) if ends else None


def next_queued(conn) -> dict | None:
    q = runnable(conn)
    return q[0] if q else None


def _clean_after(conn, after_id, task_id, repo_root, project_dir):
    """Check the task to start after: it exists, is in the same repository
    (or folder) and does not lead back to this task."""
    if not after_id:
        return None
    after_id = str(after_id).strip()
    if after_id == task_id:
        raise TaskError("a task cannot start after itself")
    row = conn.execute("SELECT * FROM tasks WHERE id = ?", (after_id,)).fetchone()
    if row is None:
        raise TaskError(f"no task {after_id!r} to start after")
    same = (row["repo_root"] == repo_root) if repo_root else (
        not row["repo_root"] and row["project_dir"] == project_dir)
    if not same:
        raise TaskError("a task can only start after a task of the same repository")
    seen = {after_id}
    while row["after_task"]:
        if row["after_task"] == task_id:
            raise TaskError("these tasks would wait for each other")
        if row["after_task"] in seen:
            break
        seen.add(row["after_task"])
        row = conn.execute("SELECT * FROM tasks WHERE id = ?",
                           (row["after_task"],)).fetchone()
        if row is None:
            break
    return after_id


def end_position(conn, status, priority) -> float:
    row = conn.execute(
        "SELECT MAX(position) FROM tasks WHERE status = ? AND priority = ?",
        (status, priority),
    ).fetchone()
    return (row[0] if row[0] is not None else 0.0) + 1.0


def _new_id(conn, title) -> str:
    number = conn.execute("SELECT next_task_number FROM meta").fetchone()[0]
    conn.execute("UPDATE meta SET next_task_number = next_task_number + 1")
    return f"{slugify(title)}-{number}"


def _headings(text: str) -> set[str]:
    return {line.strip() for line in text.splitlines() if line.strip().startswith("#")}


def _title_from_prompt(prompt: str, skip=frozenset()) -> str:
    """The first line of the prompt, leaving out the template's own headings."""
    for line in prompt.splitlines():
        if line.strip() in skip:
            continue
        line = line.strip().lstrip("#").strip()
        if line:
            return line[:80]
    return "Untitled task"


def create(conn, prompt=None, project_dir=None, title=None, priority="normal",
           status="queued", model=None, effort=None, max_windows=None, budget=None,
           use_leftover=True, base_branch=None, after_task=None,
           description=None, merge_ref=None,
           resume_session=None, agent=None, decision_mode=None,
           written_by=None, written_effort=None, prompt_edited=False) -> dict:
    """A new task. Without a prompt but with a description, the task is
    "drafting" until Claude has written its prompt (see start_draft), and
    ``status`` is where it goes then. ``merge_ref`` is set for a task that
    resolves a merge conflict: the branch it merges into its own. ``written_by``:
    the model that wrote the prompt, None for the user."""
    prompt = (prompt or "").strip()
    description = (description or "").strip() or None
    if not prompt and not description:
        raise TaskError("the prompt is empty")
    if status not in ("queued", "hold"):
        raise TaskError("a new task goes to the queue or on hold")
    project = Path(os.path.expanduser(str(project_dir or ""))).resolve()
    if not project_dir or not project.is_dir():
        raise TaskError(f"project folder {project_dir!r} does not exist")
    skip = _headings(settings.get(conn, "prompt_template"))
    title = (title or "").strip() or _title_from_prompt(prompt or description, skip)
    draft_target = None
    if not prompt:
        draft_target, status = status, "drafting"
    prio = _priority(priority)
    info = gitops.repo_info(project)
    if info and not base_branch:
        base_branch = _usual_base(conn, info.root, after_task) or info.branch or "HEAD"
    after_task = _clean_after(conn, after_task, None, info.root if info else None,
                              str(project))
    # The draft names its own author.
    author = _author((written_by or (OWN_PROMPT if merge_ref else None))
                     if prompt else None, written_effort, prompt_edited)
    now = db.now()
    with db.transaction(conn):
        task_id = _new_id(conn, title)
        conn.execute(
            """INSERT INTO tasks (id, title, prompt, project_dir, repo_root, subdir,
                   base_branch, after_task, status, priority, position, model, effort,
                   max_windows, budget, use_leftover,
                   resume_session, description, draft_target, merge_ref, created_at,
                   updated_at, agent, decision_mode, written_by, written_effort,
                   prompt_edited)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                       ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (task_id, title, prompt, str(project),
             info.root if info else None, info.subdir if info else None,
             base_branch if info else None, after_task, status, prio,
             end_position(conn, status, prio), models.clean(model), effort or None,
             _clean_max_windows(max_windows), _clean_budget(budget), _flag(use_leftover),
             _choice(resume_session), description, draft_target,
             merge_ref if info else None, now, now, _clean_agent(agent),
             _clean_decision_mode(decision_mode), author["written_by"],
             author["written_effort"], author["prompt_edited"]),
        )
    return get(conn, task_id)


def update(conn, task_id, changes: dict) -> dict:
    unknown = set(changes) - EDITABLE
    if unknown:
        raise TaskError(f"cannot change {', '.join(sorted(unknown))}")
    # Git is asked before the transaction, which keeps the others from writing.
    project = _project_fields(changes["project_dir"]) if "project_dir" in changes else {}
    if {"project_dir", "after_task"} & set(changes) and "base_branch" not in changes:
        changes = {**changes, **_base_after(conn, get(conn, task_id), changes, project)}
    with db.transaction(conn):
        _update(conn, get(conn, task_id), changes, project)
    return get(conn, task_id)


def _usual_base(conn, repo_root, after_task) -> str | None:
    """The base branch of a task for which none was chosen: that of the task it starts
    after, so that both are merged into one place, else the main branch. None when
    neither is there."""
    tips = gitops.branch_tips(repo_root)
    if not tips:
        return None
    before = conn.execute("SELECT base_branch FROM tasks WHERE id = ? AND repo_root = ?",
                          (after_task, repo_root)).fetchone()
    if before and before["base_branch"] in tips:
        return before["base_branch"]
    return gitops.main_branch(repo_root, tips)


def _base_after(conn, task, changes, project) -> dict:
    """The base branch that follows from ``changes``, which do not name one: another
    repository or another task to start after has its own. Empty when it stays."""
    root = project["repo_root"] if project else task["repo_root"]
    after = changes.get("after_task", task["after_task"])
    if not root:
        return {}
    if root != task["repo_root"]:
        return {"base_branch": _usual_base(conn, root, after) or project["base_branch"]}
    if after and after != task["after_task"]:
        return {"base_branch": _usual_base(conn, root, after) or task["base_branch"]}
    return {"base_branch": task["base_branch"]} if project else {}


def _project_fields(folder) -> dict:
    """The columns of a task that works in ``folder``."""
    project = Path(os.path.expanduser(folder)).resolve()
    if not project.is_dir():
        raise TaskError(f"project folder {folder!r} does not exist")
    info = gitops.repo_info(project)
    return {"project_dir": str(project), "repo_root": info.root if info else None,
            "subdir": info.subdir if info else None,
            "base_branch": (info.branch or "HEAD") if info else None}


def _update(conn, task, changes, project) -> None:
    """Change ``task``, which was read in the transaction of the caller. ``project``:
    the columns of a new project folder."""
    if task["status"] == "running" and set(changes) - RUNNING_EDITABLE:
        raise TaskError("the task is running; stop it before editing (only its "
                        "weekly budget, 5-hour windows and 'Use what I leave unused' "
                        "can change while it runs)")
    if task["status"] == "drafting" and {"title", "prompt"} & set(changes):
        raise TaskError("Claude is still writing the prompt; edit it once the draft "
                        "is done")
    if task["fixed"]:
        fixed = FIXED_AFTER_START & set(changes)
        before = waits_for(conn, task)
        if before and is_given_up(before) and not changes.get("after_task"):
            fixed.discard("after_task")  # or the task could never go on
        if any((changes[key] or None) != task[key] for key in fixed):
            raise TaskError("the project, base branch and 'start after' are fixed once "
                            "a task has run"
                            + (", as long as it has a branch" if task["branch"] else ""))
        # The same values: nothing that follows from them is worked out anew.
        changes = {key: value for key, value in changes.items() if key not in fixed}
    clean = {}
    for key, value in changes.items():
        if key == "priority":
            value = _priority(value)
        elif key == "max_windows":
            value = _clean_max_windows(value)
        elif key == "budget":
            value = _clean_budget(value)
        elif key == "use_leftover":
            value = _flag(value)
        elif key == "resume_session":
            value = _choice(value)
        elif key == "model":
            value = models.clean(value)
        elif key == "agent":
            value = _clean_agent(value)
            if value != task["agent"]:
                clean["current_agent"] = None
        elif key == "decision_mode":
            value = _clean_decision_mode(value)
        elif key in ("title", "prompt"):
            value = (value or "").strip()
            if not value:
                raise TaskError(f"the {key} is empty")
        elif key == "project_dir":
            clean.update({column: found for column, found in project.items()
                          if column not in changes})
            value = project["project_dir"]
            if project["repo_root"] != task["repo_root"]:
                clean.update(kept_base=None, kept_tip=None)  # they are not in this one
        elif key == "after_task":
            continue  # checked below, once the project is known
        elif value == "":
            value = None
        clean[key] = value
    if "after_task" in changes or ("project_dir" in clean and task["after_task"]):
        clean["after_task"] = _clean_after(
            conn, changes.get("after_task", task["after_task"]), task["id"],
            clean.get("repo_root", task["repo_root"]),
            clean.get("project_dir", task["project_dir"]))
    if "priority" in clean and clean["priority"] != task["priority"]:
        clean["position"] = end_position(conn, task["status"], clean["priority"])
    if task["written_by"] and "prompt" in clean \
            and not _same_text(clean["prompt"], task["prompt"]):
        clean["prompt_edited"] = 1
    if task["draft_error"] and clean.get("prompt"):
        clean["draft_error"] = None  # written by hand instead
        clean["draft_retry_at"] = None
    if task["rest_until"] and ENDS_REST & set(clean):
        # A new budget or model: try again at once.
        clean["rest_until"] = None
    if clean:
        _set(conn, task["id"], clean)


def move(conn, task_id, status, priority=None, index=None) -> dict:
    """Put a task into ``status`` (and priority group) at ``index`` (None: the end).

    This is what dragging a card does. Only the moved task's position changes:
    it gets a value between its new neighbours (but see _place).
    """
    with db.transaction(conn):
        _move(conn, get(conn, task_id), status, priority, index)
    return get(conn, task_id)


def _move(conn, task, status, priority=None, index=None) -> None:
    """Move ``task``, which was read in the transaction of the caller."""
    if status not in ("hold", "queued"):
        raise TaskError("tasks can only be moved to the queue or on hold")
    if task["status"] == "running":
        raise TaskError(RUNNING)
    if task["status"] == "drafting":
        raise TaskError("Claude is still writing the prompt; wait for the draft")
    problem = status == "queued" and _not_ready(task)
    if problem:
        raise TaskError(problem)
    prio = task["priority"] if priority is None else _priority(priority)
    fields = {"status": status, "priority": prio,
              "position": _place(conn, task["id"], status, prio, index)}
    if task["status"] in ENDED:
        fields.update(NEW_ROUND)
    if is_paused(task) and status == "queued":
        # It is not paused any more; the rest of the note still holds.
        fields["paused"] = 0
        fields["note"] = (task["note"] or "").removeprefix(PAUSED_NOTE).lstrip("; ") or None
    _set(conn, task["id"], fields)


def _place(conn, task_id, status, priority, index) -> float:
    """The position for ``task_id`` at ``index`` of a group (None: the end). When there
    is no number left between two neighbours, the group is numbered again from 1."""
    rows = conn.execute(
        "SELECT id, position FROM tasks WHERE status = ? AND priority = ? AND id != ? "
        "ORDER BY position, created_at", (status, priority, task_id)).fetchall()
    if not rows:
        return 1.0
    if index is None or index >= len(rows):
        return rows[-1]["position"] + 1.0
    if index <= 0:
        return rows[0]["position"] - 1.0
    before, after = rows[index - 1]["position"], rows[index]["position"]
    middle = (before + after) / 2.0
    if before < middle < after:
        return middle
    for place, row in enumerate(rows):
        conn.execute("UPDATE tasks SET position = ? WHERE id = ?",
                     (place + (1.0 if place < index else 2.0), row["id"]))
    return index + 1.0


def claim(conn, task_id) -> dict | None:
    """The runner starts this task: from here on it is running, and Hold, Archive,
    Delete and edits are refused. Returns the task as it is now, or None when it is not
    in the queue any more."""
    if not _write(conn, task_id, {"status": "running", "note": None},
                  "AND status = 'queued'"):
        return None
    return get(conn, task_id)


def set_status(conn, task_id, status, **fields) -> dict:
    if status not in STATUSES:
        raise TaskError(f"unknown status {status!r}")
    _write(conn, task_id, {"status": status, **fields})
    return get(conn, task_id)


def _write(conn, task_id, fields, where="") -> bool:
    """Set ``fields`` on the task; False when ``where`` did not match."""
    with db.transaction(conn):
        return _set(conn, task_id, fields, where)


def _set(conn, task_id, fields, where="") -> bool:
    """The same in a transaction of the caller."""
    fields = {**fields, "updated_at": db.now()}
    sets = ", ".join(f"{k} = ?" for k in fields)
    if fields.get("status") == "archived":  # what it was, but for one archived already
        sets += (", archived_from = CASE status WHEN 'archived' THEN archived_from "
                 "ELSE status END")
    cur = conn.execute(f"UPDATE tasks SET {sets} WHERE id = ? {where}",
                       (*fields.values(), task_id))
    return cur.rowcount > 0


def keep_work(conn, task, base, tip) -> bool:
    """Record the first and the last commit of the task's branch (design section 6, "A
    deleted branch"). Only when they differ from those in ``task``, which gets them too,
    and when the task is still as it was read. The board does not refresh for it: neither
    ``revision`` nor ``updated_at`` changes. Returns whether it was written."""
    if (task["kept_base"], task["kept_tip"]) == (base, tip):
        return False
    cur = conn.execute(
        "UPDATE tasks SET kept_base = ?, kept_tip = ? WHERE id = ? AND branch IS ? "
        "AND base_commit IS ? AND kept_base IS ? AND kept_tip IS ?",
        (base, tip, task["id"], task["branch"], task["base_commit"], task["kept_base"],
         task["kept_tip"]))
    if cur.rowcount:
        task.update(kept_base=base, kept_tip=tip)
    return bool(cur.rowcount)


def forget_worktree(conn, task) -> bool:
    """Record that the worktree of ``task`` is gone. ``updated_at`` stays: nothing of the
    task itself has changed. Only while the task is as it was read: one that was queued
    meanwhile makes its worktree again at the same place."""
    with db.transaction(conn):
        cur = conn.execute("UPDATE tasks SET worktree = NULL WHERE id = ? AND status = ? "
                           "AND worktree = ?", (task["id"], task["status"],
                                                task["worktree"]))
    return cur.rowcount > 0


def start_draft(conn, task_id) -> dict:
    """Have Claude write the prompt again after a draft failed."""
    task = get(conn, task_id)
    if not task["description"]:
        raise TaskError("the task has no description to write the prompt from")
    if task["status"] != "hold" or not task["draft_error"]:
        raise TaskError("only a task whose draft failed can be drafted again")
    _write(conn, task_id, {"status": "drafting", "draft_error": None,
                           "draft_retry_at": None,
                           "draft_target": task["draft_target"] or "queued"})
    return get(conn, task_id)


def finish_draft(conn, task_id, result: dict) -> dict | None:
    """Fill in Claude's draft. The task goes on hold when a question blocks
    it, and where the user chose otherwise. None when the task was no longer
    drafting (deleted or archived meanwhile)."""
    row = conn.execute("SELECT * FROM tasks WHERE id = ? AND status = 'drafting'",
                       (task_id,)).fetchone()
    if row is None:
        return None
    task = to_dict(row)
    questions = [{**q, "answer": ""} for q in result.get("questions") or []]
    status = task["draft_target"] if task["draft_target"] in ("queued", "hold") \
        else "queued"
    if any(q["blocking"] for q in questions):
        status = "hold"
    fields = {"prompt": result["prompt"].strip(), "questions": json.dumps(questions),
              "status": status, "draft_error": None,
              "position": end_position(conn, status, task["priority"]),
              **_author(result.get("written_by") or "claude",
                        result.get("written_effort"))}
    if (result.get("title") or "").strip():
        fields["title"] = result["title"].strip()[:80]
    if not _write(conn, task_id, fields, "AND status = 'drafting'"):
        return None
    return get(conn, task_id)


def fail_draft(conn, task_id, error: str, retry_at: float | None = None) -> dict | None:
    """The draft failed: the task goes on hold with the error. With
    ``retry_at`` (a usage limit stopped it) it is drafted again by itself then."""
    row = conn.execute("SELECT priority FROM tasks WHERE id = ?", (task_id,)).fetchone()
    if row is None:
        return None
    fields = {"status": "hold", "draft_error": error or "the draft failed",
              "draft_retry_at": retry_at,
              "position": end_position(conn, "hold", row["priority"])}
    if not _write(conn, task_id, fields, "AND status = 'drafting'"):
        return None
    return get(conn, task_id)


def due_drafts(conn, now: float | None = None) -> list[str]:
    """The tasks whose failed draft is due to be tried again by itself."""
    now = db.now() if now is None else now
    return [r["id"] for r in conn.execute(
        "SELECT id FROM tasks WHERE status = 'hold' AND draft_error IS NOT NULL "
        "AND draft_retry_at IS NOT NULL AND draft_retry_at <= ? ORDER BY draft_retry_at",
        (now,))]


def open_blocking(task) -> list[dict]:
    """The blocking questions that have no answer yet."""
    return [q for q in task["questions"]
            if q.get("blocking") and not (q.get("answer") or "").strip()]


def with_answers(prompt: str, questions: list[dict]) -> str:
    """The prompt with an "Answers from the user" section for the answered
    questions, in place of an earlier one (none when nothing is answered)."""
    lines = prompt.strip().splitlines()
    if ANSWERS_HEADING in (line.strip() for line in lines):
        start = next(i for i, line in enumerate(lines) if line.strip() == ANSWERS_HEADING)
        end = next((i for i in range(start + 1, len(lines))
                    if lines[i].startswith("## ")), len(lines))
        lines = lines[:start] + lines[end:]
    text = "\n".join(lines).strip()
    answered = asking.answer_lines(questions)
    if not answered:
        return text
    section = [ANSWERS_HEADING, "",
               "These answers replace what the prompt above assumes about the same "
               "questions.", "", *answered]
    return text + "\n\n" + "\n".join(section)


def answer(conn, task_id, answers: dict) -> dict:
    """Record answers to the task's questions (by number; empty clears one). Those to
    the questions of the draft go into the prompt, without a new call to Claude; one of
    them left without an answer is accepted with its assumption, unless it blocks. With
    the last answer to what the task itself stopped to ask, it goes back to the queue,
    to the top of its priority group (design section 6, "Deciding or asking")."""
    with db.transaction(conn):
        _answer(conn, get(conn, task_id), answers)
    return get(conn, task_id)


def _answer(conn, task, answers) -> None:
    """The same for ``task``, which was read in the transaction of the caller."""
    if task["status"] in ("running", "drafting"):
        raise TaskError(RUNNING if task["status"] == "running"
                        else "Claude is still writing the prompt")
    questions = task["questions"]
    now_open = asking.open_round(questions)
    for key, value in answers.items():
        try:
            index = int(key)
        except (TypeError, ValueError):
            raise TaskError(f"no question {key!r}") from None
        if not 0 <= index < len(questions):
            raise TaskError(f"no question {key!r}")
        if questions[index].get("asked") and questions[index]["asked"] != now_open:
            raise TaskError("this question is answered already")
        questions[index]["answer"] = str(value or "").strip()
    drafted = [q for q in questions if not q.get("asked")]
    if not now_open:  # else the questions of the draft were not in the form
        for q in drafted:
            q["accepted"] = not q.get("answer") and not q.get("blocking")
    fields = {"questions": json.dumps(questions)}
    if drafted:
        fields["prompt"] = with_answers(task["prompt"], drafted)
    _set(conn, task["id"], fields)
    if now_open and task["status"] == "hold" and not open_blocking(task):
        _move(conn, get(conn, task["id"]), "queued", None, 0)


def mark_seen(conn, task_id) -> None:
    with db.transaction(conn):
        conn.execute("UPDATE tasks SET seen_at = ? WHERE id = ?", (db.now(), task_id))


def archive(conn, task_id) -> None:
    """The task goes out of the board, and no longer has a worktree. Its folder is
    removed after this, which refuses a task that runs."""
    get(conn, task_id)
    if not _write(conn, task_id, {"status": "archived", "worktree": None},
                  NOT_RUNNING):
        raise TaskError(RUNNING)


def delete(conn, task_id) -> None:
    with db.transaction(conn):
        if get(conn, task_id)["status"] == "running":
            raise TaskError(RUNNING)
        conn.execute("DELETE FROM tasks WHERE id = ?", (task_id,))
        # Tasks that waited for this one start from their base branch instead.
        conn.execute("UPDATE tasks SET after_task = NULL WHERE after_task = ?",
                     (task_id,))


# --- task files ---------------------------------------------------------------

FILE_FIELDS = ("title", "project", "priority", "status", "model", "effort",
               "max-windows", "budget", "use-leftover", "resume-session",
               "base-branch", "after", "agent", "decisions", "written-by",
               "written-effort", "prompt-edited")
# Of older task files, when max-windows was per attempt: see _total_windows.
ATTEMPTS_FIELD = "max-attempts"
# Fields of older task files: read and ignored.
OLD_FILE_FIELDS = ("spend", "threshold", "next-threshold", "window-limit",
                   "window-budget")


def _total_windows(windows, attempts):
    """``max-windows`` of a task file. In an older one with ``max-attempts`` it
    is per attempt, 2 when missing, and the product is the total. "auto", from
    then too, is the default."""
    if windows == "auto":
        return None
    if not attempts:
        return windows
    windows, attempts = _clean_max_windows(windows or 2), attempts.strip()
    if not (attempts.isdecimal() and int(attempts) > 0):
        raise TaskError("max-attempts must be a whole number above 0")
    return str(int(windows) * int(attempts))


def parse_task_file(text: str, default_project=None) -> dict:
    """Parse a task file: optional ``---`` front matter, then the prompt.

    Returns keyword arguments for :func:`create`.
    """
    meta = {}
    body = text
    if text.startswith("---"):
        lines = text.splitlines()
        try:
            end = next(i for i, line in enumerate(lines[1:], 1) if line.strip() == "---")
        except StopIteration:
            raise TaskError("the front matter has no closing '---'") from None
        for line in lines[1:end]:
            if not line.strip() or line.lstrip().startswith("#"):
                continue
            if ":" not in line:
                raise TaskError(f"cannot read front matter line {line!r}")
            key, value = line.split(":", 1)
            key = key.strip().lower()
            if key == "workdir":  # the name used by the first design
                key = "project"
            if key in OLD_FILE_FIELDS:
                continue
            if key not in FILE_FIELDS and key != ATTEMPTS_FIELD:
                raise TaskError(f"unknown field {key!r} in the front matter")
            meta[key] = value.strip().strip("'\"")
        body = "\n".join(lines[end + 1:])
    kwargs = {"prompt": body.strip(), "project_dir": meta.get("project") or default_project}
    if "title" in meta:
        kwargs["title"] = meta["title"]
    if "priority" in meta:
        kwargs["priority"] = meta["priority"]
    if meta.get("status") == "hold":
        kwargs["status"] = "hold"
    for src, dst in (("model", "model"), ("effort", "effort"),
                     ("budget", "budget"),
                     ("base-branch", "base_branch"), ("after", "after_task"),
                     ("written-by", "written_by"),
                     ("written-effort", "written_effort")):
        if meta.get(src):
            kwargs[dst] = meta[src]
    if meta.get("use-leftover"):
        kwargs["use_leftover"] = _flag(meta["use-leftover"])
    if meta.get("prompt-edited"):
        kwargs["prompt_edited"] = _flag(meta["prompt-edited"])
    windows = _total_windows(meta.get("max-windows"), meta.get(ATTEMPTS_FIELD))
    if windows:
        kwargs["max_windows"] = windows
    if meta.get("resume-session"):
        kwargs["resume_session"] = _choice(meta["resume-session"])
    if meta.get("agent"):
        kwargs["agent"] = _clean_agent(meta["agent"])
    if meta.get("decisions"):
        kwargs["decision_mode"] = _clean_decision_mode(meta["decisions"])
    return kwargs


def format_task_file(task: dict) -> str:
    home = os.path.expanduser("~")
    project = task["project_dir"]
    if project == home or project.startswith(home + os.sep):
        project = "~" + project[len(home):]
    lines = ["---", f"title: {task['title']}", f"project: {project}",
             f"priority: {PRIORITY_NAMES[task['priority']]}"]
    if task["status"] == "hold":
        lines.append("status: hold")
    for key, field in (("agent", "agent"), ("model", "model"), ("effort", "effort"),
                       ("max-windows", "max_windows"), ("budget", "budget"),
                       ("decisions", "decision_mode"), ("base-branch", "base_branch"),
                       ("after", "after_task"), ("written-by", "written_by"),
                       ("written-effort", "written_effort")):
        if task.get(field) not in (None, ""):
            value = task[field]
            lines.append(f"{key}: {value:g}" if isinstance(value, float) else
                         f"{key}: {value}")
    lines.append(f"use-leftover: {'yes' if task.get('use_leftover') else 'no'}")
    if task.get("resume_session") is not None:
        lines.append(f"resume-session: {'yes' if task['resume_session'] else 'no'}")
    if task.get("prompt_edited"):
        lines.append("prompt-edited: yes")
    lines += ["---", task["prompt"], ""]
    return "\n".join(lines)
