"""The runner: works through the queue, one or more tasks at a time, through nightshift."""

from __future__ import annotations

import contextlib
import datetime
import json
import logging
import os
import queue
import shutil
import signal
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from claude_backlog import (
    asking,
    catalog,
    conflicts,
    db,
    forecast,
    gitops,
    history,
    packages,
    paths,
    report,
    settings,
    steps,
    tasks,
)
from claude_backlog.clock import AHEAD, Clocks
from claude_backlog.prompt import build_prompt, reminder
from claude_backlog.push import Pusher
from claude_backlog.system import Inhibitor, notify
from claude_backlog.usage import (
    ask_usage,
    events_path,
    nightshift_command,
    protocol_problem,
    read_runs,
    read_wait,
    resume_failed,
    tail_events,
    worked_seconds,
)

__all__ = ["Runner", "Attempt", "recover", "map_exit", "limits_of", "write_limits",
           "current_limits", "session_plan"]

logger = logging.getLogger(__name__)

# nightshift exit codes
COMPLETED, FAILED, BAD_ARGS, WEEKLY_LIMIT, RUN_BUDGET, USAGE_UNKNOWN = 0, 1, 2, 3, 4, 5
WEEK_ENDED = 6
TASK_BUDGET = 7
# A task's 5-hour budget: backlog never sets one, so this exit is unexpected.
WINDOW_BUDGET = 8
INTERRUPTED = 130
# Not a nightshift exit code: nightshift exited 130 because I paused this
# one task (Runner.pause).
PAUSED = -130
KNOWN_EXITS = {COMPLETED, FAILED, BAD_ARGS, WEEKLY_LIMIT, RUN_BUDGET, USAGE_UNKNOWN,
               WEEK_ENDED, TASK_BUDGET, WINDOW_BUDGET, INTERRUPTED}
# The results of an attempt that ended unfinished: the next attempt
# continues its Claude session (design section 6, "Continuing the session").
# "window-budget" is only in the history, from when a task could have a
# 5-hour budget.
UNFINISHED = {"limit", "deferred", "usage-unknown", "week-ended", "budget",
              "window-budget", "interrupted", "paused", "asked"}
# The results that move an "either" task to the other agent: that pool
# is used up for the week (exit 3), its usage could not be read (exit 5), or
# the task's weekly budget in it is spent or its model is at its weekly limit
# (exit 7). Design section 15.
SWITCH_RESULTS = {"limit", "usage-unknown", "budget"}
# nightshift's weekly ceiling (-t): the whole week. What the tasks leave free
# is what is kept for me (--keep, --reserve) and the margin (design section 4).
WEEK_LIMIT = 100.0
# The points that must be free below where the tasks stop, in the week and in
# the 5-hour window, for a session to start (design section 4).
ROOM_TO_START = 2
# The result of a task that was not started: its thread could not use the database, or
# the task had left the queue. Nothing was tried or changed, and there is no attempt.
NOT_STARTED = "not-started"
# The result of an attempt that an error of claude-backlog itself ended.
ERROR = "error"
# Where nightshift writes the id of the task's last Claude session.
SESSION_FILE = "session-id"

# How much of git's message a task's note has.
MAX_WHY = 300

# How long a task whose budget is spent rests when nightshift gave no
# time to try again.
REST_FALLBACK_SECONDS = 2 * 3600

# How long nightshift gets to wind down after SIGINT before it is killed.
STOP_GRACE_SECONDS = 30
# When an attempt cannot read the weekly usage (nightshift exit 5, after it
# waited up to an hour itself), the run waits this long and tries again, this
# many times in a row, before it stops.
USAGE_RETRY_SECONDS = 30 * 60
USAGE_RETRIES = 3
# After I came back to a run that finishes its current tasks: how often the
# log of a running task is read to see whether it only waits.
WAIT_CHECK_SECONDS = 10
# How often the log of a running task is read for the messages on the phone.
TELL_CHECK_SECONDS = 10
# The results after which a task is back in the queue because of a limit.
LIMIT_RESULTS = {"limit", "week-ended", "budget"}
# How many tasks Run now starts above "Parallel tasks" (design section 4).
EXTRA_BY_HAND = 2
# How long what is known of the running tasks' files is used again, while it
# keeps other tasks of their repository from starting. Before a start it is
# always read anew.
FILES_SECONDS = 10
# The waits of nightshift (its events file) at a limit that all tasks of an
# agent share, in words.
SHARED_WAITS = {"5-hour": "the 5-hour reset", "window-limit": "the 5-hour ceiling",
                "weekly": "the weekly reset", "reserve": "the tasks' weekly line"}


@dataclass
class Attempt:
    """What one attempt came to."""

    task_id: str
    title: str
    exit_code: int | None
    # done, asked, deferred, attention, interrupted, limit, usage-unknown, budget,
    # error, not-started
    result: str
    status: str  # the task's status afterwards
    counted: bool  # whether it used up one of the task's attempts
    stop_queue: bool
    note: str = ""
    started_at: float = 0.0
    ended_at: float = 0.0
    log_path: str = ""
    commits: int = 0
    spent: float | None = None  # weekly percent, from nightshift's ledger
    agent: str = "claude"  # who did it (design section 15)
    waited: float = 0.0  # seconds nightshift waited out limits (events file)
    switched: bool = False  # an "either" task that goes on with the other agent
    rest_until: float | None = None  # when it may go on, if that is known

    @property
    def worked(self) -> float:
        """Seconds the attempt worked: its time without the waits."""
        return max(0.0, self.ended_at - self.started_at - self.waited)


@dataclass
class Mapping:
    result: str
    status: str
    counted: bool
    stop_queue: bool
    note: str = ""
    extra: dict = field(default_factory=dict)


def windows_note(count) -> str:
    """The note of a task that used up its 5-hour windows."""
    return (f"Not finished after {count} five-hour window{'' if count == 1 else 's'}. "
            "Run again to continue.")


def map_exit(code, summary_exists, windows_used, max_windows) -> Mapping:
    """Decide what an attempt's nightshift exit code means for the task and queue.

    ``windows_used`` are the task's 5-hour windows with those of this attempt,
    ``max_windows`` how many it may use now.
    """
    if code == COMPLETED and summary_exists:
        return Mapping("done", "done", True, False)
    if code == COMPLETED:
        return Mapping("attention", "attention", True, False,
                       "Claude finished without writing SUMMARY.md")
    if code == FAILED:
        return Mapping("attention", "attention", True, False,
                       "nightshift failed (exit 1): see the log")
    if code == BAD_ARGS:
        return Mapping("attention", "attention", True, False,
                       "nightshift rejected its arguments (exit 2): see the log")
    if code == WEEKLY_LIMIT:
        return Mapping("limit", "queued", False, True,
                       "the week is used up")
    if code == RUN_BUDGET:
        if windows_used >= max_windows:
            return Mapping("attention", "attention", True, False,
                           windows_note(windows_used))
        # I raised the number just as the run ended.
        return Mapping("deferred", "queued", True, False)
    if code == USAGE_UNKNOWN:
        return Mapping("usage-unknown", "queued", False, True,
                       "weekly usage could not be read")
    if code == WEEK_ENDED:
        return Mapping("week-ended", "queued", False, True,
                       "the weekly limit reset, the new week is left alone")
    if code == TASK_BUDGET:
        return Mapping("budget", "queued", False, False,
                       "weekly budget or model limit reached")
    if code == INTERRUPTED:
        return Mapping("interrupted", "queued", False, True, "stopped")
    if code == PAUSED:
        return Mapping("paused", "hold", False, False, tasks.PAUSED_NOTE)
    return Mapping("attention", "attention", True, False,
                   f"nightshift ended unexpectedly (exit {code}): see the log")


def map_questions(tdir, mode, code, now) -> tuple[Mapping | None, list]:
    """What it means that the attempt left a questions file (design section 6, "Deciding
    or asking"): the mapping, and the questions; (None, []) when it did not ask."""
    if mode != asking.ASK or code != COMPLETED:
        return None, []
    try:
        questions = asking.read(tdir, now)
    except asking.QuestionsError as exc:
        return Mapping("attention", "attention", True, False,
                       f"the task wanted to ask you, but its {asking.QUESTIONS_FILE} "
                       f"cannot be used: {exc}"), []
    return (Mapping("asked", "hold", False, False) if questions else None), questions


def set_aside(path) -> None:
    """Rename a file of an earlier attempt, so that it does not count for this one."""
    if path.exists():
        stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
        path.rename(path.with_name(f"{path.stem}-{stamp}{path.suffix}"))


def session_plan(conn, task, prompt, conf, agent=None) -> tuple[str | None, str]:
    """Does the next attempt of ``task``, with the newly built ``prompt``,
    continue the previous attempt's Claude session? Returns the session id
    to continue (None: start fresh) and the id or why it starts fresh."""
    tdir = paths.task_dir(task["id"])
    own = task.get("resume_session")
    if own is not None and not own:
        return None, "continuing sessions is off for this task"
    if own is None and not conf["resume_session"]:
        return None, "continuing sessions is off in Settings"
    last = _last_attempt(conn, task["id"])
    if last is None:
        return None, "first attempt"
    if agent and (last["agent"] or "claude") != agent:
        # A session cannot be continued by another agent.
        return None, "agent changed"
    if not _unfinished(last):
        return None, f"the previous attempt's result was {last['result'] or 'none'}"
    try:
        before = (tdir / "prompt.md").read_text(encoding="utf-8")
    except OSError:
        before = None
    if before != prompt:
        return None, "the prompt changed"
    session = _kept_session(task["id"])
    if not session:
        return None, "no session kept"
    return session, session


def _last_attempt(conn, task_id):
    return conn.execute("SELECT result, exit_code, agent FROM runs WHERE task_id = ? "
                        "ORDER BY started_at DESC, id DESC LIMIT 1",
                        (task_id,)).fetchone()


def _unfinished(attempt) -> bool:
    """Does the next attempt go on after this one? Also a task that used up its windows
    is unfinished: Run again goes on with the same session."""
    out_of_windows = (attempt["result"] == "attention"
                      and attempt["exit_code"] == RUN_BUDGET)
    return attempt["result"] in UNFINISHED or out_of_windows


def _kept_session(task_id) -> str:
    """The last session of the task, or "" when its last attempt began none."""
    try:
        path = paths.task_dir(task_id) / SESSION_FILE
        return path.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def goes_on(conn, task) -> bool:
    """Was the work at ``task`` begun and not finished? An attempt that ended before
    its first session has begun nothing."""
    last = _last_attempt(conn, task["id"])
    return last is not None and _unfinished(last) and bool(_kept_session(task["id"]))


def keep_leftovers(task) -> tuple[list[str], str]:
    """Commit what an attempt left in the task's worktree. Returns the new files that
    were left out of the commit, and in words what is not on the task's branch."""
    worktree, branch = task["worktree"], task["branch"]
    committed, left_out = False, []
    try:
        # Another branch that is checked out there may be one of mine: beside() says
        # what is not committed, and nothing is.
        if gitops.current_branch(worktree) in (branch, ""):
            committed, left_out = gitops.commit_all(
                worktree, f"backlog: commit what attempt {task['attempts'] + 1} "
                "left uncommitted")
        if committed:
            logger.info("committed leftover changes for %s", task["id"])
        if left_out:
            logger.info("left %d temporary or big new file(s) of %s out of the commit: %s",
                        len(left_out), task["id"], ", ".join(left_out[:5]))
        return left_out, gitops.beside(worktree, branch)
    except (gitops.GitError, OSError) as exc:
        logger.warning("could not commit leftovers for %s: %s", task["id"], exc)
        why = " ".join(str(exc).split())
        return left_out, ("what it left is not committed, it is still in the worktree: "
                          + (why if len(why) <= MAX_WHY else why[:MAX_WHY] + "..."))


def left_out_note(paths) -> str:
    """The task note for new files the leftover commit did not take."""
    if not paths:
        return ""
    places = sorted({_scratch_place(p) for p in paths})
    shown = ", ".join(places[:3]) + (" ..." if len(places) > 3 else "")
    return (f"{len(paths)} temporary or big new file(s) not committed, still in "
            f"the worktree ({shown})")


def _scratch_place(path) -> str:
    """The scratch folder a path is in (up to its first scratch part), or the
    path itself for a big file."""
    parts = path.split("/")
    for i, part in enumerate(parts):
        if gitops.is_scratch(part):
            return "/".join(parts[:i + 1])
    return path


def _clock(at) -> str:
    """The unix time ``at`` as HH:MM."""
    return f"{datetime.datetime.fromtimestamp(at):%H:%M}"


def _goes_on_at(at) -> str:
    """The same in a sentence for the phone, with the day when it is not today."""
    then = datetime.datetime.fromtimestamp(at)
    day = "" if then.date() == datetime.date.today() else f"{then:%a %d %b} "
    return f"It goes on at about {day}{then:%H:%M}."


def _inside(a, b) -> bool:
    """Is folder ``a`` the folder ``b`` or inside it?"""
    return a == b or a.startswith(b.rstrip(os.sep) + os.sep)


def _clash(task, other) -> bool:
    """May ``task`` not run while ``other`` does? The same task, or folders
    outside git that overlap: those have no worktrees to keep them apart."""
    if task["id"] == other["id"]:
        return True
    if task["repo_root"] or other["repo_root"]:
        return False
    a, b = task["project_dir"], other["project_dir"]
    return _inside(a, b) or _inside(b, a)


def recover(conn) -> list[str]:
    """Put back tasks left running when the service died, and end their attempts when
    they were last seen to work. Returns the tasks' ids."""
    ids = [r["id"] for r in conn.execute("SELECT id FROM tasks WHERE status = 'running'")]
    open_runs = conn.execute("SELECT * FROM runs WHERE ended_at IS NULL").fetchall()
    # What those attempts used, their windows too, stays counted.
    ledger = read_runs() if open_runs else {}
    steps.record_all(conn)
    with db.transaction(conn):
        for run in open_runs:
            used = ledger.get(f"{run['task_id']}-{run['id']}") or {}
            ended, slept = history.last_seen(conn, run)
            _set(conn, "runs", run["id"], {
                **_ending(run, used, ended, slept), "result": "interrupted"})
            conn.execute("UPDATE tasks SET windows_used = COALESCE(windows_used, 0) + ? "
                         "WHERE id = ?", (used.get("windows") or 0, run["task_id"]))
        for task_id in ids:
            _set(conn, "tasks", task_id, {
                "status": "queued", "updated_at": db.now(),
                "note": "the service stopped while this task was running"})
    return ids


def _set(conn, table, row_id, fields) -> None:
    sets = ", ".join(f"{name} = ?" for name in fields)
    conn.execute(f"UPDATE {table} SET {sets} WHERE id = ?", (*fields.values(), row_id))


def _ending(run, used, ended, slept) -> dict:
    """The columns of an attempt that ended at ``ended``, whatever its result: ``used``
    is its run in nightshift's --runs-json."""
    log_path, started = run["log_path"], run["started_at"]
    return {"ended_at": ended, "waited": _waited(log_path, started, ended),
            **history.figures(used, log_path, started, None if slept else ended)}


def _waited(log_path, started, ended) -> float:
    """Seconds of ``started`` .. ``ended`` the attempt waited out limits."""
    return round(ended - started - worked_seconds(log_path, started, ended), 3)


class Runner:
    """Runs the queue in a background thread. One instance per service.

    Up to the "parallel" setting, tasks run at the same time, each in a
    worker thread of its own with its own nightshift. Run now on a task goes
    up to EXTRA_BY_HAND above it. Only the thread of the loop starts tasks.
    """

    def __init__(self, db_path=None, inhibitor=None, notifier=notify, on_change=None,
                 ask=ask_usage, clock=time.time, pusher=None):
        self.db_path = db_path
        self.inhibitor = inhibitor or Inhibitor()
        self.notifier = notifier
        self.pusher = pusher or Pusher()
        self.on_change = on_change or (lambda: None)
        self._lock = threading.RLock()
        self._thread = None
        self._finished = queue.Queue()  # attempts handed back by the workers
        self._repo_locks = {}
        # task id -> {"proc", "started_at", "run_key", "paused_at"}
        self.slots = {}
        self.state = "idle"  # idle, running, stopping
        self.trigger = None  # run-now, away
        self.until = None
        self.started_at = None
        self.stop_mode = None  # None, after, now
        self.stop_cause = None  # "you", "back", "service"
        self.stop_requested_at = None
        # {"reason", "at", "trigger", "tasks", "used_up": the agents whose week was
        # used up, when nothing else ended the run}
        self.last_stop = None
        self._halted = None  # why this run starts no new task any more
        # Set while no new task starts because the weekly usage could not be
        # read: when to try again.
        self.paused_until = None
        self.pause_reason = None  # "usage" or "budget"
        # Per agent's pool, within this run (design section 15): why no
        # new task of that agent starts ("blocked"), until when its tasks
        # wait because its usage could not be read ("until"), and how many
        # such waits came in a row ("retries").
        self.pools = {}
        self._used_up = set()  # the agents whose week is used up (exit 3)
        # "either" tasks: the agents that gave a SWITCH_RESULTS exit this run.
        self._either_tried = {}
        # Run now on a task while others run: the loop starts these next,
        # above "parallel" too. Task id -> {"confirmed": the running tasks
        # I agreed to run it next to, "folder": whether it waits for its folder}.
        self._wishes = {}
        # Queued task id -> the running tasks of its repository that it waits
        # for (conflicts.Running.overlaps).
        self._held = {}
        self._files = None  # (ids, read at, conflicts.Running)
        # The clock of the 5 hours (design section 4). ``ask`` and ``clock`` are for it.
        self._clocks = Clocks(ask, clock, on_answer=lambda: self._finished.put(None))
        self._clock_seen = set()  # the pools that kept a task from starting just now
        self.clock_held = {}  # agent -> why its next task waits (Clocks.held)
        self.version = 0

    # --- control ----------------------------------------------------------

    def _changed(self) -> None:
        self.version += 1
        self.on_change()

    def start(self, trigger="run-now", until=None) -> bool:
        """Start working through the queue, or take over a run that started
        because I was away. False when neither happened; ``begin`` says why."""
        return self.begin(trigger, until)["started"]

    def begin(self, trigger="run-now", until=None, go_on=False) -> dict:
        """``start``, and what happened in words, for the page and the command
        line: ``started``, ``running`` (the queue runs and takes new tasks) and
        ``message``. ``go_on``: the start also takes back "Stop after this
        task" of a run that started because I was away."""
        def answer(started, message, running=True):
            return {"started": started, "running": running, "message": message}

        problem = protocol_problem()
        if problem:
            logger.warning("not starting the queue: %s", problem)
            return answer(False, f"The queue cannot start: {problem}.", running=False)
        with self._lock:
            if self.state != "idle":
                return answer(*self._begin_again(trigger, until, go_on))
            self.state = "running"
            self.trigger = trigger
            self.until = until
            self.started_at = time.time()
            self.stop_mode = None
            self.stop_cause = None
            self.stop_requested_at = None
            self._halted = None
            self.paused_until = None
            self.pools = {}
            self._used_up = set()
            self._either_tried = {}
            self._wishes = {}
            self._held = {}
            self._files = None
            self._clocks.forget()
            self._finished = queue.Queue()
            self._thread = threading.Thread(target=self._loop, name="backlog-runner",
                                            daemon=True)
            self._thread.start()
            self._changed()
            message = "The queue is started."
            if until:
                message += f" No new task after {_clock(until)}."
            return answer(True, message)

    def _begin_again(self, trigger, until, go_on) -> tuple[bool, str, bool]:
        """``begin`` while a run goes on: started, message, running."""
        if self.stop_mode == "now" or (self._halted and not self.slots):
            return False, ("The queue is stopping. Start it again when it has "
                           "stopped."), False
        mine = trigger == "run-now" and self.trigger == "away"
        if self.stop_mode and not (mine and go_on):
            return False, ("The queue stops after what runs now. Start it again when "
                           "it has stopped."), False
        ends = "" if self.stop_mode or not self._halted else (
            f" No new task starts in this run: {self._halted}.")
        if not mine:
            return False, f"The queue runs already; nothing is changed.{ends}", not ends
        # I pressed Run now while an away run was going: it is mine now, so
        # coming back no longer stops it.
        self.trigger = "run-now"
        self.until = until
        if self.stop_mode:
            self.state = "running"
            self.stop_mode = self.stop_cause = self._halted = None
        self._finished.put(None)  # wakes the loop
        self._changed()
        message = "The queue runs already. It keeps running when you come back."
        if until:
            message += f" No new task after {_clock(until)}."
        return True, message + ends, not ends

    def stop(self, now=False, cause="you") -> bool:
        with self._lock:
            if self.state == "idle":
                return False
            self.stop_mode = "now" if now else (self.stop_mode or "after")
            self.stop_cause = cause
            self.state = "stopping"
            if now:
                self.stop_requested_at = time.time()
                for slot in self.slots.values():
                    self._interrupt(slot.get("proc"))
            self._changed()
            return True

    def pause(self, task_id) -> bool:
        """Stop one running task now; it goes on hold, the others go on.
        False when the task is not running."""
        with self._lock:
            slot = self.slots.get(task_id)
            if slot is None:
                return False
            if not slot.get("paused_at"):
                slot["paused_at"] = time.time()
                self._interrupt(slot.get("proc"))
            self._changed()
            return True

    def resume(self, task_id) -> bool:
        """A paused task is back in the queue, at the top of its priority group:
        start the queue when it is idle. True when the queue was started."""
        return self.start("run-now")

    def run_now(self, conn, task_id, confirmed=()) -> dict:
        """Run now on one task: start the queue with it, or start it next to
        the running tasks (design section 4, "Run now on a task"). The loop
        does the starting; this decides, moves the task, also one on hold, to
        the top of the queue and records the wish.

        Returns ``started`` (whether the queue was started) and ``message``,
        what happens to the task. With ``overlap`` nothing has changed: these
        running tasks (conflicts.Running.overlaps) may change the same files,
        and ``confirmed`` must name them for the task to start.
        """
        with self._lock:
            task = tasks.get(conn, task_id)
            problem = tasks.run_now_problem(conn, task)
            if problem:
                raise tasks.TaskError(problem)
            if task_id in self.slots:
                return {"started": False, "message": "The task is starting already."}
            if self.state == "idle":
                tasks.move(conn, task_id, "queued", 1, 0)
                if self.start("run-now"):
                    # The loop waits for the lock, so the wish is there when it looks.
                    self._wishes[task_id] = {"confirmed": set(confirmed), "folder": False}
                    return {"started": True, "message": "The queue started with this task."}
                return {"started": False, "message": "The task is at the top of the "
                        "queue, but the queue could not start."}
            self.start("run-now")  # a run that started while I was away is mine now
            wish = {"confirmed": set(confirmed) | self._wishes.get(task_id, {}).get(
                "confirmed", set()), "folder": False}
            message, overlap = self._cannot_start(conn, task, wish)
            if overlap:
                return {"started": False, "overlap": overlap}
            tasks.move(conn, task_id, "queued", 1, 0)
            if message is None or wish["folder"]:
                self._wishes[task_id] = wish
                self._finished.put(None)  # wakes the loop
            return {"started": False,
                    "message": message or self._start_message(conn, task)}

    def _cannot_start(self, conn, task, wish) -> tuple[str | None, list]:
        """Why Run now does not start ``task`` next to the running tasks, in
        words, or the overlaps I must confirm first; (None, []) when it starts.
        Sets ``wish["folder"]`` when the task waits for its folder."""
        top = "The task is at the top of the queue"
        ids = self.busy_ids(task["id"])
        code, about = self._obstacle(conn, task, ids, wish["confirmed"])
        if code == "stopping":
            return (f"{top}, but the queue is stopping: press Run now again when it "
                    "has stopped."), []
        if code == "no-pool":
            return self._no_pool_message(conn, task), []
        if code == "folder":
            wish["folder"] = True
            return (f"{top}: it starts as soon as \"{about['title']}\" has ended, "
                    "which runs in the same folder."), []
        if code == "limit-wait":
            other = tasks.get(conn, about["task_id"])
            until = datetime.datetime.fromtimestamp(about["until"])
            return (f"{top}. It does not start now, because it would only wait too: "
                    f"\"{other['title']}\" waits for {SHARED_WAITS[about['reason']]} "
                    f"until {until:%a %H:%M}."), []
        if code == "too-many":
            before = ""
            if self.until:
                until = datetime.datetime.fromtimestamp(self.until)
                before = f", if that is before {until:%H:%M}"
            return (f"{top}: it starts when the queue has room{before}. "
                    f"{len(ids)} tasks run already, the most that Run now allows "
                    f"({EXTRA_BY_HAND} above \"Parallel tasks\")."), []
        return None, about or []

    def busy_ids(self, but=None) -> list[str]:
        """The running tasks and those that the loop is about to start."""
        with self._lock:
            return [*self.slots, *(other for other, w in self._wishes.items()
                                   if other != but and not w["folder"])]

    def _obstacle(self, conn, task, ids, confirmed=(), running=None):
        """What keeps ``task`` from starting next to the tasks ``ids``, as a code
        (design section 5, "The history of the usage") and what it is about: the
        task in the same folder, the wait, or the overlaps not ``confirmed``.
        (None, None) when it can start. ``running``: a conflicts.Running of
        ``ids``, to use it for several tasks."""
        if self._halted or self._halt_reason():
            return "stopping", None
        agent = self._agent_for(conn, task)
        if agent is None:
            return "no-pool", None
        running = running or conflicts.Running(self._tasks(conn, ids))
        clash = next((t for t in running.busy if _clash(task, t)), None)
        if clash:
            return "folder", clash
        overlaps = running.overlaps(task)
        parallel = settings.get(conn, "parallel")
        if overlaps or len(ids) >= parallel:  # the queue itself would not start it now
            wait = self._shared_wait(agent)
            if wait:
                return "limit-wait", wait
            if len(ids) >= parallel + EXTRA_BY_HAND:
                return "too-many", None
        left = [o for o in overlaps if o["task_id"] not in confirmed]
        if left:
            known = any(o["files"] for o in left)
            return ("same-files" if known else "files-unknown"), left
        return None, None

    def activity(self, conn) -> dict[str, str]:
        """What the queue does for each agent, for the history of the usage:
        ``work`` (at least one task works), ``wait`` (its tasks run, but all wait
        out a limit) or ``none`` (it only has tasks in the queue). Without an
        agent that the queue holds no task of; empty when the queue is off."""
        with self._lock:
            if self.state == "idle":
                return {}
            slots = [(slot["agent"], slot.get("log_path"))
                     for slot in self.slots.values()]
        default = settings.get(conn, "default_agent")
        found = {tasks.agent_of(task, default): "none" for task in tasks.queue(conn)}
        for agent, log_path in slots:
            agent = agent or "claude"
            if found.get(agent) != "work":
                found[agent] = "wait" if read_wait(log_path) else "work"
        return found

    def could_start(self, conn, agent) -> tuple[bool, str | None]:
        """Is there a task of ``agent`` in the queue that could run next to the
        running ones now, by the check of Run now? If not, a code says why
        (design section 5, "The history of the usage"). Changes nothing, and
        holds no lock while git runs."""
        task, code = self._next_beside(conn, agent, self.busy_ids())
        return task is not None, code

    def extra_task(self, conn, agent, logged=()) -> tuple[dict | None, str | None]:
        """The task of ``agent`` that would run as an extra one, above "Parallel
        tasks", next to the running ones and the tasks ``logged``, or None and
        a code (design section 5, "Extra tasks near the end of a window").
        Changes nothing."""
        busy = self.busy_ids()
        ids = [*busy, *(task_id for task_id in logged if task_id not in busy)]
        task, code = self._next_beside(conn, agent, ids)
        if task and len(busy) < settings.get(conn, "parallel"):
            # There is a free place: the queue starts it by itself, or the clock holds it.
            return None, "clock" if agent in self.clock_held else "queue-starts"
        return task, code

    def running_of(self, agent) -> int:
        """How many tasks of ``agent`` run."""
        with self._lock:
            return sum((slot["agent"] or "claude") == agent for slot in self.slots.values())

    def waits_at_limit(self, agent) -> bool:
        """Does a running task of ``agent`` wait at a limit that all share?"""
        return self._shared_wait(agent) is not None

    def _next_beside(self, conn, agent, ids) -> tuple[dict | None, str | None]:
        """The first task of ``agent`` in the queue that could run next to the
        tasks ``ids``, or None and a code."""
        idle = self.state == "idle"
        conf = settings.get_all(conn)

        def agent_of(task):
            # The pools are those of the last run while the queue is off.
            now = None if idle else self._agent_for(conn, task, conf)
            return now or tasks.agent_of(task, conf["default_agent"])

        def mine(found):
            return [t for t in found if t["id"] not in ids and agent_of(t) == agent]

        if not mine(tasks.queue(conn)):
            return None, "queue-empty"
        if idle:
            return None, "not-running"
        running = conflicts.Running(self._tasks(conn, ids))
        first = None
        for task in mine(tasks.runnable(conn)):
            code, _ = self._obstacle(conn, task, ids, running=running)
            if code is None:
                return task, None
            first = first or code
        return None, first or "resting"

    def _no_pool_message(self, conn, task) -> str:
        """Why no pool that ``task`` may use can start it now."""
        conf = settings.get_all(conn)
        agents = [tasks.agent_of(task, conf["default_agent"])]
        if (task["agent"] or conf["default_agent"]) == "either":
            agents.append(tasks.other_agent(agents[0]))
        pools = [self.pools[agent] for agent in agents]
        waits = [p["until"] for p in pools if not p["blocked"]]
        if not waits:
            return ("The task is at the top of the queue, but it cannot start in this "
                    f"run: {pools[0]['blocked']}.")
        again = datetime.datetime.fromtimestamp(min(waits))
        return ("The task is at the top of the queue. The usage could not be read; it "
                f"is tried again at {again:%H:%M}.")

    def _start_message(self, conn, task) -> str:
        others = [t for t in self._tasks(conn, self.slots) if t["id"] != task["id"]]
        if not others:
            return "The task starts in a moment."
        beside = (f"\"{others[0]['title']}\"" if len(others) == 1
                  else f"{len(others)} running tasks")
        message = f"The task starts in a moment, next to {beside}."
        agent = self._agent_for(conn, task)
        if any(slot.get("agent") == agent for slot in self.slots.values()):
            message += " They share the same 5-hour window, so it fills faster."
        return message

    def _shared_wait(self, agent) -> dict | None:
        """The wait of a running task of ``agent`` at a limit that holds for
        all its tasks, as nightshift reports it: its events file."""
        for task_id, slot in list(self.slots.items()):
            if slot.get("agent") != agent:
                continue
            wait = read_wait(slot.get("log_path"))
            if wait and wait["reason"] in SHARED_WAITS:
                return dict(wait, task_id=task_id)
        return None

    @staticmethod
    def _tasks(conn, ids) -> list[dict]:
        found = []
        for task_id in list(ids):
            with contextlib.suppress(tasks.TaskError):
                found.append(tasks.get(conn, task_id))
        return found

    @staticmethod
    def _interrupt(proc) -> None:
        if proc and proc.poll() is None:
            with contextlib.suppress(ProcessLookupError):
                os.kill(proc.pid, signal.SIGINT)

    def shutdown(self, timeout=STOP_GRACE_SECONDS) -> None:
        """Stop now and wait for the thread (service shutdown)."""
        self.stop(now=True, cause="service")
        thread = self._thread
        if thread:
            thread.join(timeout)

    def wait(self, timeout=None) -> None:
        thread = self._thread
        if thread:
            thread.join(timeout)

    def running(self) -> list[dict]:
        """The tasks running now: task id, start time and nightshift run id."""
        with self._lock:
            return [{"task_id": task_id, "started_at": slot["started_at"],
                     "run_key": slot.get("run_key"), "log_path": slot.get("log_path"),
                     "pausing": bool(slot.get("paused_at"))}
                    for task_id, slot in self.slots.items()]

    def status(self) -> dict:
        with self._lock:
            running = self.running()
            return {
                "state": self.state,
                "trigger": self.trigger,
                "until": self.until,
                "started_at": self.started_at,
                "tasks": running,
                "stop_mode": self.stop_mode,
                "stop_cause": self.stop_cause,
                "last_stop": self.last_stop,
                "paused_until": self.paused_until,
                "pause_reason": self.pause_reason,
                "pools": {agent: dict(pool) for agent, pool in self.pools.items()},
                # Queued tasks left out because of a running task of their
                # repository: {task id: [{"with", "task_id", "files"}]}.
                "held": {task_id: still for task_id, found in self._held.items()
                         if (still := [o for o in found if o["task_id"] in self.slots])},
                # Agents whose next task waits for the clock of the 5 hours.
                "clock_held": dict(self.clock_held),
                "inhibit": self.inhibitor.available,
            }

    # --- the loop ---------------------------------------------------------

    def _halt_reason(self):
        """Why no new task may start now, or None."""
        if self.stop_mode:
            return "you came back" if self.stop_cause == "back" else "stopped by you"
        if self.until and time.time() >= self.until:
            return "the 'until' time has passed"
        return None

    def _loop(self) -> None:
        attempts = []
        ended = None  # why the run takes no new task any more, for good
        started = time.time()
        trigger = self.trigger
        try:
            conn = db.connect(self.db_path)
        except Exception as exc:
            logger.exception("the runner could not open the database")
            self._finish(None, attempts, started, db.why_not_open(exc), trigger)
            return
        try:
            self.inhibitor.start("working through the claude-backlog queue")
            while True:
                # My stop holds only until I take it back (begin).
                halt = ended or self._halt_reason()
                if halt:
                    self._note_clock(set())
                else:
                    for agent in self._clocks.given_up():
                        self._clocks.forget(agent)
                        self._usage_unknown(conn, agent, "the usage could not be read")
                if self.paused_until and self._pickable(conn):
                    # A task was added, a budget changed, or a task of
                    # another agent's pool may start: no need to wait.
                    self.paused_until = time.time()
                if self.paused_until and (halt or time.time() >= self.paused_until):
                    with self._lock:
                        self.paused_until = None
                        self._changed()
                if halt is None and self.paused_until and not self.slots:
                    time.sleep(0.5)
                    continue
                if halt is None and not self.paused_until:
                    self._fill(conn)
                    if not self.slots and not self._clock_seen:
                        ended = self._rest_or_halt(conn)
                        with self._lock:
                            if ended is None or self._wishes:
                                ended = None  # Run now came in just before the end
                                continue
                            self._halted = ended
                with self._lock:  # from the break on, begin() starts nothing
                    halt = self._halted = ended or self._halt_reason()
                    if halt and not self.slots:
                        break
                try:
                    attempt = self._finished.get(timeout=0.5)
                except queue.Empty:
                    continue
                if attempt is None:
                    continue  # Run now on a task woke the loop
                slot = self._take_back(attempt, attempts)
                halt = ended or self._halt_reason()
                if attempt.result == NOT_STARTED:
                    if attempt.stop_queue:  # the next one could not start either
                        ended = ended or attempt.note
                    continue
                pool = self._pool(attempt.agent)
                if attempt.result == "usage-unknown" and not halt:
                    self._usage_unknown(conn, attempt.agent, attempt.note)
                    continue
                if attempt.result not in ("usage-unknown", "interrupted"):
                    pool["retries"] = 0
                if attempt.result == "limit" and not halt:
                    # The week is used up in this agent's pool: no new task
                    # of that agent starts; the other agent's tasks go on.
                    pool["blocked"] = attempt.note
                    self._used_up.add(attempt.agent)
                    continue
                if attempt.stop_queue and not halt:
                    if attempt.result != "interrupted":
                        ended = attempt.note
                    elif not slot.get("stopped_waiting_at"):
                        ended = "stopped by you"
                    # else: it only waited when I came back, and since then I
                    # took back that the queue stops.
        except Exception as exc:  # the service must survive anything a run does
            logger.exception("the runner failed")
            ended = f"internal error: {exc}"
            self.stop(now=True, cause=self.stop_cause or "you")
            self._drain(attempts)
        finally:
            self._finish(conn, attempts, started, ended or self._halt_reason(), trigger)

    def _pool(self, agent) -> dict:
        return self.pools.setdefault(agent, {"blocked": None, "until": None, "retries": 0})

    def _usage_unknown(self, conn, agent, note) -> None:
        """The usage of ``agent`` could not be read. nightshift, or the clock, already
        waited out a short outage; wait some more here before giving up on this agent's
        pool. Only its tasks wait; the other agent's may go on."""
        pool = self._pool(agent)
        if pool["retries"] >= USAGE_RETRIES:
            pool["blocked"] = note
            return
        pool["retries"] += 1
        logger.warning("%s usage could not be read; trying again in %d minutes (%d/%d)",
                       agent, USAGE_RETRY_SECONDS // 60, pool["retries"], USAGE_RETRIES)
        with self._lock:
            pool["until"] = time.time() + USAGE_RETRY_SECONDS
            if not self._pickable(conn):
                self.paused_until = pool["until"]
                self.pause_reason = "usage"
            self._changed()
        if pool["retries"] == 1:
            # Say so at once, not hours later when the run stops.
            self._notify_usage_wait(conn, agent, pool["until"])

    def _drain(self, attempts, timeout=STOP_GRACE_SECONDS + 10) -> None:
        """Wait for the workers still running after the loop failed."""
        deadline = time.time() + timeout
        while self.slots and time.time() < deadline:
            with contextlib.suppress(queue.Empty):
                attempt = self._finished.get(timeout=0.5)
                if attempt is None:
                    continue
                self._take_back(attempt, attempts)

    def _take_back(self, attempt, attempts) -> dict:
        """A worker is done: its place is free, and what it did counts. Returns
        what its slot held."""
        if attempt.result != NOT_STARTED:
            attempts.append(attempt)
        with self._lock:
            slot = self.slots.pop(attempt.task_id, None)
            self._changed()
        return slot or {}

    def _finish(self, conn, attempts, started, reason, trigger) -> None:
        self._halted = reason  # nothing takes this run over any more
        self.inhibitor.stop()
        ended = time.time()
        quiet = (not attempts and self.last_stop
                 and self.last_stop.get("reason") == reason)
        try:
            if attempts:
                report.write(conn, started, ended, reason, trigger, attempts)
            if not quiet and self.stop_cause != "service":
                line = report.summary_line(reason, attempts)
                self._push(conn, "stopped", "claude-backlog stopped", line)
                self.notifier("claude-backlog stopped", line)
        except Exception:
            logger.exception("could not write the report")
        if conn:  # None: it could not be opened
            conn.close()
        with self._lock:
            self.state = "idle"
            self.slots = {}
            self._wishes = {}
            self._held = {}
            self.clock_held = {}
            self.paused_until = None
            used_up = [] if self._halt_reason() else sorted(self._used_up)
            self.last_stop = {"reason": reason, "at": ended, "trigger": trigger,
                              "tasks": len(attempts), "used_up": used_up}
            self._changed()

    def _push(self, conn, event, title, message, task_id=None) -> None:
        """A message on the phone, if Settings wants one. Never an error, and it is sent
        in the background. Not for a transaction that is open."""
        if conn is None:  # without the database the address is not known
            return
        try:
            self.pusher.send(settings.get_all(conn), event, title, message, task_id)
        except Exception:
            logger.exception("could not prepare a message for the phone")

    def _push_start(self, conn, task, last, agent) -> None:
        """An attempt at ``task`` begins; ``last`` is the one before it."""
        if last is not None and _unfinished(last):
            changed = (last["agent"] or "claude") != agent
            with_agent = f" with {agent.capitalize()}" if changed else ""
            self._push(conn, "resumed", task["title"], f"Goes on{with_agent}.", task["id"])
        else:
            self._push(conn, "started", task["title"], "Started.", task["id"])

    def _push_end(self, conn, attempt) -> None:
        """What an attempt came to. Nothing when I stopped or paused it."""
        event = message = None
        if attempt.status == "done":
            event, message = "done", "Finished."
        elif attempt.status == "attention":
            event = "attention"
            message = f"Needs attention: {attempt.note or 'see the log'}"
        elif attempt.result == "asked":
            event = "asked"
            message = "Stopped to ask you something. It waits for your answer."
        elif attempt.result in LIMIT_RESULTS and not attempt.switched:
            event, message = "waits", f"Waits in the queue: {attempt.note}."
            if attempt.rest_until:
                message += f" {_goes_on_at(attempt.rest_until)}"
        if event:
            self._push(conn, event, attempt.title, message, attempt.task_id)

    def _push_wait(self, conn, slot, task_id, title) -> None:
        """Has a running task begun to wait for a limit, or gone on after it? Said once:
        between two waits nightshift only looks at the usage again."""
        now = time.time()
        if now - slot.get("told_at", 0) < TELL_CHECK_SECONDS:
            return
        slot["told_at"] = now
        wait = read_wait(slot.get("log_path"))
        if not slot.get("told_wait"):
            if wait and wait["reason"] in SHARED_WAITS:
                slot["told_wait"] = True
                self._push(conn, "waits", title,
                           f"Waits for {SHARED_WAITS[wait['reason']]}. "
                           f"{_goes_on_at(wait['until'])}", task_id)
        elif wait is None:
            last = tail_events(slot.get("log_path"))
            if last and last[-1]["event"] != "wait-end":  # it works again
                slot["told_wait"] = False
                self._push(conn, "resumed", title, "Goes on after the limit.", task_id)

    def _notify_usage_wait(self, conn, agent, until) -> None:
        again = datetime.datetime.fromtimestamp(until).strftime("%H:%M")
        who = "" if agent == "claude" else f" ({agent.capitalize()})"
        body = (f"Weekly usage{who} could not be read; trying again at {again} "
                f"(up to {USAGE_RETRIES} times).")
        self._push(conn, "usage", "claude-backlog is waiting", body)
        try:
            self.notifier("claude-backlog is waiting", body)
        except Exception:
            logger.exception("could not send the notification")

    def _pool_ready(self, agent, now=None) -> bool:
        """May a new task of ``agent`` start in this run?"""
        pool = self.pools.get(agent)
        if not pool:
            return True
        if pool["blocked"]:
            return False
        return not pool["until"] or (now or time.time()) >= pool["until"]

    def _agent_for(self, conn, task, conf=None):
        """The agent ``task`` would start with now, or None when no pool it
        may use has room in this run. An "either" task moves to the other
        agent when its own pool has none (design section 15)."""
        return next(iter(self._agents_for(task, conf or settings.get_all(conn))), None)

    def _agents_for(self, task, conf) -> list[str]:
        """The agents whose pool has room in this run, of those that ``task`` may use,
        its own first."""
        agent = tasks.agent_of(task, conf["default_agent"])
        agents = [agent]
        if (task.get("agent") or conf["default_agent"]) == "either":
            agents.append(tasks.other_agent(agent))
        return [agent for agent in agents if self._pool_ready(agent)]

    def _agent_by_clock(self, conn, task, conf):
        """The agent with which the queue itself would start ``task`` now, or None: as
        _agent_for, but on automatic a task that has not begun also waits for the clock
        of the 5 hours (design section 4). And whether that is known already. Only the
        loop asks: it reads the usage."""
        if conf["window_limit"] is not None or goes_on(conn, task):
            return self._agent_for(conn, task, conf), True
        for agent in self._agents_for(task, conf):
            allowed = self._clocks.allows(agent)
            if allowed:
                return agent, True
            self._clock_seen.add(agent)
            if allowed is None:
                return None, False  # only a pool that is held sends it to the other one
            # An answer may have come in just now.
            if (self._clocks.held(agent) or {}).get("code") == AHEAD:
                self._pool(agent)["retries"] = 0  # the usage can be read
        return None, True

    def _note_clock(self, seen) -> None:
        """``seen``: the pools that keep a task from starting now."""
        self._clock_seen = seen
        held = {agent: found for agent in sorted(seen)
                if (found := self._clocks.held(agent))}
        if held != self.clock_held:
            with self._lock:
                self.clock_held = held
                self._changed()

    def _pickable(self, conn) -> bool:
        """Is there a runnable task whose agent's pool may start one now?"""
        conf = settings.get_all(conn)
        self._clock_seen = set()
        found = any(self._agent_by_clock(conn, t, conf)[0] for t in tasks.runnable(conn))
        self._note_clock(set() if found else self._clock_seen)
        return found

    def _rest_or_halt(self, conn):
        """Nothing can start: wait for the first task that rests until its
        budget allows it again, or say why the run ends."""
        if not tasks.queue(conn):
            return "the queue is empty"
        if tasks.runnable(conn):
            # There are tasks, but their agents' pools have no room now.
            now = time.time()
            waits = [p["until"] for p in self.pools.values()
                     if not p["blocked"] and p["until"] and p["until"] > now]
            if waits:
                with self._lock:
                    self.paused_until = min(waits)
                    self.pause_reason = "usage"
                    self._changed()
                return None
            notes = [p["blocked"] for p in self.pools.values() if p["blocked"]]
            if notes:
                return "; ".join(dict.fromkeys(notes))
        ends = tasks.rest_ends(conn)
        if ends is None:
            return "the tasks left in the queue wait for other tasks"
        if self.until and ends > self.until:
            return "the tasks left in the queue rest until their budgets allow them again"
        with self._lock:
            self.paused_until = ends
            self.pause_reason = "budget"
            self._changed()
        return None

    def _fill(self, conn) -> None:
        """Start the tasks I pressed Run now on, then others from the queue
        until every parallel slot is taken or none can start."""
        conf = settings.get_all(conn)
        if conf["window_limit"] is not None:
            self._clocks.forget()  # back on automatic, the usage is read anew
        parallel = conf["parallel"]
        self._start_wishes(conn, parallel + EXTRA_BY_HAND)
        self._clock_seen = set()
        while len(self.slots) < parallel:
            task, agent = self._pick(conn, self._tasks(conn, self.slots), conf)
            if task is None:
                break
            self._start_task(conn, task, agent)
        # Without a free place it is not the clock that a task waits for.
        self._note_clock(self._clock_seen if len(self.slots) < parallel else set())

    def _start_wishes(self, conn, most) -> None:
        with self._lock:
            wishes = list(self._wishes.items())
        for task_id, wish in wishes:
            task = next((t for t in tasks.runnable(conn) if t["id"] == task_id), None)
            agent = task and self._agent_for(conn, task)
            if agent is None:
                # Put on hold since, or its pool has no room any more: from
                # here on it is a queued task like the others.
                with self._lock:
                    self._wishes.pop(task_id, None)
                continue
            busy = self._tasks(conn, self.slots)
            if (len(busy) < most and not any(_clash(task, t) for t in busy)
                    and not self._shared_wait(agent)
                    and all(o["task_id"] in wish["confirmed"]
                            for o in self._overlaps(task, busy))):
                self._start_task(conn, task, agent)

    def _start_task(self, conn, task, agent) -> None:
        with self._lock:
            self._wishes.pop(task["id"], None)
            self._held.pop(task["id"], None)
            self.slots[task["id"]] = {"proc": None, "started_at": time.time(),
                                      "run_key": None, "agent": agent}
            self._changed()
        threading.Thread(target=self._work, args=(task, self._finished),
                         name=f"backlog-{task['id']}", daemon=True).start()

    def _work(self, task, finished) -> None:
        """One attempt, in a worker thread with its own database connection. The
        loop always gets an Attempt back, or the task's place would stay taken."""
        def not_started(note):
            return Attempt(task["id"], task["title"], None, NOT_STARTED, "queued", False,
                           bool(note), note, time.time(), time.time())

        conn = None
        try:
            conn = db.connect(self.db_path)
            claimed = tasks.claim(conn, task["id"])
        except Exception as exc:
            logger.exception("%s could not start", task["id"])
            if conn:
                conn.close()
            finished.put(not_started(db.why_not_open(exc)))
            return
        try:
            try:
                # Without a claim I put it on hold or deleted it just now.
                attempt = self._run_task(conn, claimed) if claimed else not_started("")
                if attempt.status == "done":
                    self._tidy(conn, task["id"])
            except Exception as exc:
                logger.exception("the attempt at %s failed", task["id"])
                attempt = self._end_with_error(conn, claimed, exc)
            self._push_end(conn, attempt)
        finally:
            conn.close()
        finished.put(attempt)

    @staticmethod
    def _tidy(conn, task_id) -> None:
        """Remove what a task that is done installed. It still has its slot, so nothing
        starts in the worktree meanwhile. An error here changes nothing for the task."""
        try:
            packages.remove_installed(tasks.get(conn, task_id))
        except Exception:
            logger.exception("could not remove the installed packages of %s", task_id)

    def _end_with_error(self, conn, task, exc) -> Attempt:
        """An error of claude-backlog itself, before, during or after the work: the task
        needs attention, and its attempt does not stay open."""
        with self._lock:
            slot = dict(self.slots.get(task["id"]) or {})
        code, ended = slot.get("exit_code"), slot.get("ended_at") or time.time()
        written = (paths.task_dir(task["id"]) / "SUMMARY.md").exists()
        note = f"internal error: {exc}"
        if code is not None:
            note += (f"; the work had ended before it (exit {code}), "
                     + ("and SUMMARY.md is written" if written else "without SUMMARY.md"))
        counted = code == COMPLETED and written
        try:
            run = conn.execute("SELECT * FROM runs WHERE task_id = ? AND ended_at IS NULL",
                               (task["id"],)).fetchone()
            used = (read_runs().get(slot.get("run_key")) or {}) if run else {}
            fields = {"status": "attention", "note": note, "finished_at": ended,
                      "updated_at": db.now(), "attempts": task["attempts"] + counted}
            if used.get("windows"):
                fields["windows_used"] = (task["windows_used"] or 0) + used["windows"]
            with db.transaction(conn):
                if run:
                    _set(conn, "runs", run["id"], {
                        **_ending(run, used, ended, slot.get("slept")),
                        "exit_code": code, "result": ERROR})
                _set(conn, "tasks", task["id"], fields)
        except Exception:
            logger.exception("could not write the end of the attempt at %s", task["id"])
        return Attempt(task["id"], task["title"], code, ERROR, "attention", counted, False,
                       note, slot.get("started_at") or ended, ended,
                       slot.get("log_path") or "")

    def _pick(self, conn, busy, conf):
        """The next task, the first in the queue that can start now, and its agent. An
        unfinished task keeps its place, so there are no turns (design section
        5). Left out are tasks that are running (``busy``), tasks in a folder
        outside git that a running task works in, tasks that may change
        the same files as a running task of their repository, and those that wait for
        the clock of the 5 hours.
        """
        held = dict(self._held)
        chosen = agent = None
        for task in tasks.runnable(conn):
            held.pop(task["id"], None)
            if (any(_clash(task, other) for other in busy)
                    or not self._agent_for(conn, task, conf)):
                continue
            overlaps = self._overlaps(task, busy)
            if overlaps:
                held[task["id"]] = overlaps
                continue
            agent, known = self._agent_by_clock(conn, task, conf)
            if agent:
                chosen = task
            if agent or not known:  # it does not lose its place to a later one meanwhile
                break
        with self._lock:
            if held != self._held:
                self._held = held
                self._changed()
        return chosen, agent

    def _overlaps(self, task, busy) -> list[dict]:
        """conflicts.Running.overlaps, for the loop, which asks twice a second:
        what is known of the running tasks' files is used again for a while,
        but a task only starts on a new look."""
        if not any(task["repo_root"] and t["repo_root"] == task["repo_root"] for t in busy):
            return []
        ids = {t["id"] for t in busy}
        if (self._files and self._files[0] == ids
                and time.time() - self._files[1] < FILES_SECONDS):
            overlaps = self._files[2].overlaps(task)
            if overlaps:
                return overlaps
        self._files = (ids, time.time(), conflicts.Running(busy))
        return self._files[2].overlaps(task)

    def _repo_lock(self, repo_root):
        """Serializes git commands on one repository between the workers."""
        with self._lock:
            return self._repo_locks.setdefault(repo_root, threading.Lock())

    def _run_task(self, conn, task) -> Attempt:
        """One attempt at ``task``, which is claimed: it counts as running already."""
        conf = settings.get_all(conn)
        task_id = task["id"]
        tdir = paths.task_dir(task_id)
        (tdir / "logs").mkdir(parents=True, exist_ok=True)
        (tdir / "tmp").mkdir(exist_ok=True)
        summary = tdir / "SUMMARY.md"
        if task["attempts"] == 0:
            # Left from an earlier round; this round must write its own.
            set_aside(summary)
        set_aside(tdir / asking.QUESTIONS_FILE)
        mode = task["decision_mode"] or conf["decision_mode"]
        asking.write_answers(tdir, task["questions"])

        started, clock = time.time(), time.monotonic()
        try:
            with self._repo_lock(task["repo_root"]):
                cwd = self._prepare(conn, task)
        except (gitops.GitError, OSError) as exc:
            note = f"could not prepare the git worktree: {exc}"
            tasks.set_status(conn, task_id, "attention", note=note, finished_at=started)
            return Attempt(task_id, task["title"], None, "attention", "attention", False,
                           False, note, started, time.time())
        task = tasks.get(conn, task_id)

        prompt_file = tdir / "prompt.md"
        after_title = None
        if task["base_ref"] and task["after_task"]:
            with contextlib.suppress(tasks.TaskError):
                after_title = tasks.get(conn, task["after_task"])["title"]
        prompt = build_prompt(task, tdir, after_title, mode)
        agent = self._agent_of_attempt(conn, task, conf)
        resume, session_note = session_plan(conn, task, prompt, conf, agent)
        session_file = tdir / SESSION_FILE
        if resume is None:
            # A fresh start: an attempt that ends before its first session
            # must not hand an older session on.
            session_file.unlink(missing_ok=True)
        prompt_file.write_text(prompt, encoding="utf-8")
        model, left_out = catalog.model_for(task, conf, agent)
        if left_out:
            session_note += (f"; without the model {' or '.join(left_out)}, "
                             f"which is not one of {agent.capitalize()}'s")
        effort = task["effort"] or conf["effort"]
        last = _last_attempt(conn, task_id)

        with db.transaction(conn):
            cur = conn.execute(
                "INSERT INTO runs (task_id, started_at, trigger, session, session_note, "
                "agent, model, effort, decision_mode, steps_log) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, '[]')",
                (task_id, started, self.trigger, "continued" if resume else "fresh",
                 session_note, agent, model or None, effort or None, mode),
            )
            run_id = cur.lastrowid
            log_path = tdir / "logs" / f"{run_id}.log"
            conn.execute("UPDATE runs SET log_path = ? WHERE id = ?",
                         (str(log_path), run_id))
            _set(conn, "tasks", task_id, {"current_agent": agent, "updated_at": started})
        forecast.store(conn, task, conf, agent, started)

        run_key = f"{task_id}-{run_id}"
        # I may have changed them since the task was claimed.
        conf, task, limits_file = current_limits(conn, task_id, agent)
        limits = limits_of(conf, task, agent)
        cmd = [*nightshift_command(), "-f", str(prompt_file),
               "--agent", agent,
               "-t", f"{limits['threshold']:g}",
               "--status-file", str(tdir / "nightshift-status.md"),
               "--log-file", str(log_path),
               "--events-file", str(events_path(log_path)),
               "--session-file", str(session_file), "--run-id", run_key]
        # The windows of all the task's attempts together. A task goes on with
        # the same session in each of them, however many there are.
        cmd += ["-w", str(limits["max_windows"]), "--compress-after", "1000"]
        if task["windows_used"] is not None:
            cmd += ["--windows-used", str(task["windows_used"])]
        if model:
            cmd += ["-m", model]
        if effort:
            cmd += ["-e", effort]
        cmd += budget_args(conf, task, limits_file, agent)
        if resume:
            cmd += ["--resume-session", resume]
        if agent == "claude":
            reminder_file = tdir / "reminder.md"
            reminder_file.write_text(reminder(tdir), encoding="utf-8")
            cmd += ["--reminder-file", str(reminder_file)]

        env = dict(os.environ)
        if task["worktree"]:
            env.update(gitops.identity_env(cwd))
        with self._lock:
            self.slots[task_id].update(started_at=started, run_key=run_key, agent=agent,
                                       log_path=str(log_path))
            self._changed()
        console = tdir / "logs" / f"{run_id}.console.log"
        self._push_start(conn, task, last, agent)
        code = self._run_nightshift(conn, task, cmd, cwd, env, console)
        ended = time.time()
        slept = history.slept_between(ended - started, time.monotonic() - clock)
        with self._lock:  # for _end_with_error
            self.slots[task_id].update(exit_code=code, ended_at=ended, slept=slept)
        steps.record(conn, run_id, ended)
        events_log = log_path
        if code in KNOWN_EXITS and log_path.exists():
            # nightshift logged everything to the log file as well; the console
            # copy only matters when it crashed or stopped before it opened its
            # log (a rejected option, exit 2, is only on the console).
            console.unlink(missing_ok=True)
        elif console.exists() and not log_path.exists():
            log_path = console
            with db.transaction(conn):
                conn.execute("UPDATE runs SET log_path = ? WHERE id = ?",
                             (str(log_path), run_id))

        if resume and resume_failed(tdir / "logs" / f"{run_id}.log"):
            with db.transaction(conn):
                conn.execute("UPDATE runs SET session = 'fresh', session_note = ? "
                             "WHERE id = ?",
                             (f"the session {resume} could not be continued", run_id))

        commit_count, left_out, problem = 0, [], ""
        if task["worktree"]:
            with self._repo_lock(task["repo_root"]):
                left_out, problem = keep_leftovers(task)
                commit_count = len(gitops.commits(task["repo_root"],
                                                  task["base_commit"], task["branch"]))
                conflicts.keep_work(conn, [tasks.get(conn, task_id)], conflicts.Tips())

        ledger_run = read_runs().get(run_key) or {}
        windows = ledger_run.get("windows")
        # As it is now: I may have changed it during the run.
        max_windows = limits_of(settings.get_all(conn), tasks.get(conn, task_id),
                                agent)["max_windows"]
        windows_used = (task["windows_used"] or 0) + (windows or 0)
        if code == RUN_BUDGET and windows is None:  # the ledger could not be read
            windows_used = max(windows_used, max_windows)
        mapping, questions = map_questions(tdir, mode, code, ended)
        if mapping is None:
            mapping = map_exit(code, summary.exists(), windows_used, max_windows)
        if problem:
            # An unfinished task goes on in the same worktree, so it keeps its state.
            mapping.note = "; ".join(filter(None, [mapping.note, problem]))
            if mapping.status == "done":
                mapping.result = mapping.status = "attention"
        note = "; ".join(filter(None, [mapping.note, left_out_note(left_out)]))
        fields = {"windows_used": windows_used, "note": note or None}
        if mapping.counted:
            fields["attempts"] = task["attempts"] + 1
        if mapping.status in ("done", "attention"):
            fields["finished_at"] = ended
        if questions:
            set_aside(summary)  # the task is not done
            fields["questions"] = json.dumps(task["questions"] + questions)
        if mapping.result == "paused":
            fields["paused"] = 1
        if mapping.status == "hold":  # paused, or it asks: at the end of On hold
            fields["position"] = tasks.end_position(conn, "hold", task["priority"])
        switch = self._switch_either(conn, task, agent, mapping.result)
        if switch:
            # The other agent may take it: no rest, and a note that says so.
            fields["current_agent"] = switch
            fields["rest_until"] = None
            fields["note"] = "; ".join(filter(None, [
                fields["note"], f"goes on with {switch.capitalize()}"]))
        elif mapping.result == "budget":
            fields["rest_until"] = (ledger_run.get("retry_at")
                                    or ended + REST_FALLBACK_SECONDS)
        else:
            fields["rest_until"] = None
        ending = _ending({"log_path": events_log, "started_at": started}, ledger_run,
                         ended, slept)
        # In one piece: a finished attempt of a task that still counts as running would
        # be repeated after a crash.
        with db.transaction(conn):
            _set(conn, "runs", run_id, {**ending, "exit_code": code,
                                        "result": mapping.result})
            _set(conn, "tasks", task_id, {"status": mapping.status, "updated_at": db.now(),
                                          **fields})
        return Attempt(task_id, task["title"], code, mapping.result, mapping.status,
                       mapping.counted, mapping.stop_queue, mapping.note, started, ended,
                       str(log_path), commit_count, ending.get("spent"), agent,
                       ending["waited"], bool(switch), fields["rest_until"])

    def _agent_of_attempt(self, conn, task, conf) -> str:
        """The agent that was chosen at the start, unless I changed the task's agent or
        its pool closed since."""
        chosen = (self.slots.get(task["id"]) or {}).get("agent")
        if chosen in self._agents_for(task, conf):
            return chosen
        return (self._agent_for(conn, task, conf)
                or tasks.agent_of(task, conf["default_agent"]))

    def _switch_either(self, conn, task, agent, result):
        """The agent an "either" task goes on with after an attempt that
        ended with ``result``, or None when it stays with ``agent``. It moves
        on exit 3, 5 or 7 to the other agent, unless that one gave such an
        exit for it in this run too (design section 15)."""
        if result not in SWITCH_RESULTS:
            return None
        chosen = task.get("agent") or settings.get(conn, "default_agent")
        if chosen != "either":
            return None
        with self._lock:
            tried = self._either_tried.setdefault(task["id"], set())
            tried.add(agent)
            other = tasks.other_agent(agent)
            if other in tried or not self._pool_ready(other):
                return None
        return other

    def _prepare(self, conn, task) -> Path:
        """Set up where the task runs; returns the working directory."""
        if not task["repo_root"]:
            return Path(task["project_dir"])
        fields = {}
        base_commit = task["base_commit"]
        if not base_commit:
            base_commit, base_ref = tasks.start_point(conn, task)
            fields["base_commit"] = base_commit
            fields["base_ref"] = base_ref
        branch = tasks.branch_name(task)
        worktree = task["worktree"] or str(paths.worktree_dir(task["id"]))
        if not gitops.branch_exists(task["repo_root"], branch):
            # New work: what is recorded of a deleted branch is not a part of it.
            fields["kept_base"] = fields["kept_tip"] = base_commit
        gitops.ensure_worktree(task["repo_root"], branch, worktree, base_commit)
        if branch != task["branch"]:
            fields["branch"] = branch
        if worktree != task["worktree"]:
            fields["worktree"] = worktree
        if fields:
            sets = ", ".join(f"{k} = ?" for k in fields)
            with db.transaction(conn):
                conn.execute(f"UPDATE tasks SET {sets} WHERE id = ?",
                             (*fields.values(), task["id"]))
        cwd = Path(worktree) / (task["subdir"] or "")
        cwd.mkdir(parents=True, exist_ok=True)
        return cwd

    def _run_nightshift(self, conn, task, cmd, cwd, env, console_log) -> int:
        with open(console_log, "ab") as out:
            slot = self.slots[task["id"]]
            with self._lock:  # Pause and Stop now come before it or find the process
                if self.stop_mode == "now" or slot.get("paused_at"):
                    # It was only being prepared: there is nothing to stop.
                    why = stop_note(slot, self.stop_mode, self.stop_cause)
                    out.write(f"{why}\n".encode())
                    return INTERRUPTED if self.stop_mode == "now" else PAUSED
                try:
                    proc = subprocess.Popen(cmd, cwd=cwd, env=env,
                                            stdin=subprocess.DEVNULL,
                                            stdout=out, stderr=subprocess.STDOUT,
                                            start_new_session=True)
                except OSError as exc:
                    out.write(f"could not start nightshift: {exc}\n".encode())
                    return FAILED
                slot["proc"] = proc
            while True:
                try:
                    code = proc.wait(timeout=1)
                    break
                except subprocess.TimeoutExpired:
                    pass
                self._stop_if_waiting(slot, proc)
                self._push_wait(conn, slot, task["id"], task["title"])
                # When I asked it to stop (Stop now, Pause of this task, or I
                # came back while it only waited).
                now_at = self.stop_mode == "now" and self.stop_requested_at
                asked = min(filter(None, [now_at, slot.get("paused_at"),
                                          slot.get("stopped_waiting_at")]), default=None)
                if asked and time.time() - asked > STOP_GRACE_SECONDS:
                    self._kill(proc)
            with self._lock:
                slot["proc"] = None
            if code != COMPLETED:
                why = stop_note(slot, self.stop_mode, self.stop_cause)
                if why:
                    append_log_line(slot.get("log_path"), why)
            if code != COMPLETED and slot.get("paused_at") and self.stop_mode != "now":
                return PAUSED
            if code != COMPLETED and (self.stop_mode == "now"
                                      or slot.get("stopped_waiting_at")):
                return INTERRUPTED
            return code

    def _stop_if_waiting(self, slot, proc) -> None:
        """I came back to a run that lets its current tasks finish. A task
        whose nightshift only waits (for a reset, for the usage endpoint) has
        no session to finish: it would start one later, while I am here. Stop
        it now; it goes back to the queue like after Stop now."""
        if (self.stop_mode != "after" or self.stop_cause != "back"
                or slot.get("stopped_waiting_at")):
            return
        now = time.time()
        if now - slot.get("wait_checked_at", 0) < WAIT_CHECK_SECONDS:
            return
        slot["wait_checked_at"] = now
        wait = read_wait(slot.get("log_path"))
        if wait is None:
            return
        logger.info("you are back and %s only waits (%s); stopping it now",
                    slot.get("run_key"), wait["reason"])
        with self._lock:
            slot["stopped_waiting_at"] = now
            slot["stopped_waiting_for"] = wait["reason"]
            self._interrupt(proc)
            self._changed()

    def _kill(self, proc) -> None:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(proc.pid, signal.SIGKILL)


def stop_note(slot, stop_mode, stop_cause) -> str | None:
    """Why claude-backlog stopped the nightshift of ``slot``, for its log, or
    None when it did not stop it. nightshift logs only "Interrupted by user."
    for any SIGINT, so the log says nothing of who sent it, or why."""
    if slot.get("stopped_waiting_at"):
        waiting = slot.get("stopped_waiting_for")
        what = f"it was only waiting ({waiting})" if waiting else "it was only waiting"
        return (f"claude-backlog stopped this task because you came back and {what}; "
                "it is back in the queue.")
    if stop_mode == "now":
        why = {"back": "you came back",
               "service": "the claude-backlog service was stopping"}.get(
                   stop_cause, "you pressed Stop now")
        return f"claude-backlog stopped this task because {why}; it is back in the queue."
    if slot.get("paused_at"):
        return "claude-backlog stopped this task because you paused it; it is on hold."
    return None


def append_log_line(log_path, text) -> None:
    """Add a line to the end of an attempt's log, in nightshift's format, so
    whoever reads the log sees it after nightshift's own last line. Only to a
    log nightshift opened: a missing one means the console log stands in."""
    if not log_path or not Path(log_path).exists():
        return
    now = datetime.datetime.now()
    stamp = f"{now:%Y-%m-%d %H:%M:%S},{now.microsecond // 1000:03d}"
    with contextlib.suppress(OSError), open(log_path, "a", encoding="utf-8") as f:
        f.write(f"{stamp} - INFO - {text}\n")


def kept_for_me(conf, agent) -> dict:
    """What nightshift keeps of the week of ``agent``, by the names of the
    limits file."""
    if agent != "claude":
        return {"reserve": float(conf[f"{agent}_reserve"])}
    if conf["keep"] is None:
        return {"keep": "auto", "keep_since": None}
    return {"keep": float(conf["keep"]), "keep_since": conf["keep_since"]}


def keep_args(conf, agent) -> list[str]:
    """The same as options."""
    kept = kept_for_me(conf, agent)
    if "reserve" in kept:
        return ["--reserve", f"{kept['reserve']:g}"]
    if kept["keep"] == "auto":
        return ["--keep", "auto"]
    return ["--keep", f"{kept['keep']:g}", "--keep-since", f"{kept['keep_since']:.3f}"]


def limits_of(conf, task, agent=None) -> dict:
    """The limits nightshift reads from a task's limits file (design
    section 4, "Ceilings and budgets"). "Keep for me" is that of the pool of
    the agent that does the task: a permanent share for Codex (design section
    15), the daily plan or the value I set for Claude."""
    agent = agent or tasks.agent_of(task, conf.get("default_agent", "claude"))
    budget = task.get("budget")
    return {
        "threshold": WEEK_LIMIT,
        **kept_for_me(conf, agent),
        "task_budget": float(budget if budget is not None else conf["budget"]),
        "use_leftover": bool(task.get("use_leftover")),
        "window_threshold": settings.window_ceiling(conf),
        "week_margin": float(conf["week_margin"]),
        "window_margin": float(conf["window_margin"]),
        "max_windows": int(task.get("max_windows") or conf["max_windows"]),
    }


def write_limits(conf, task, agent=None) -> Path:
    """Write the task's limits file; nightshift reads it again before every
    session and during one, so a change reaches a running task."""
    path = paths.task_dir(task["id"]) / "limits.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(limits_of(conf, task, agent)))
    tmp.replace(path)
    return path


# The runner writes the limits of a task that it starts, and the API those of the running
# ones when I change them. Reading and writing go together, or older limits could be
# written over newer ones.
_limits_lock = threading.Lock()


def current_limits(conn, task_id, agent=None) -> tuple[dict, dict, Path]:
    """Write the limits file of a task from what is saved now. Returns the settings and
    the task that it was written from, and the file."""
    with _limits_lock:
        conf, task = settings.get_all(conn), tasks.get(conn, task_id)
        agent = agent or tasks.working_agent(task, conf["default_agent"])
        return conf, task, write_limits(conf, task, agent)


def budget_args(conf, task, limits_file, agent=None) -> list[str]:
    """nightshift's options for the limits of all tasks, which hold during a
    session too, and the task's weekly budget."""
    agent = agent or tasks.agent_of(task, conf.get("default_agent", "claude"))
    limits = limits_of(conf, task, agent)
    args = [*keep_args(conf, agent), "--task-key", task["id"],
            "--task-budget", f"{limits['task_budget']:g}",
            "--hard-stop", "--week-margin", f"{limits['week_margin']:g}",
            "--min-week-left", str(ROOM_TO_START),
            "--window-threshold", f"{limits['window_threshold']:g}",
            "--window-margin", f"{limits['window_margin']:g}",
            "--min-window-left", str(ROOM_TO_START),
            "--limits-file", str(limits_file)]
    if limits["use_leftover"]:
        args.append("--use-leftover")
    return args


def nightshift_available() -> bool:
    cmd = nightshift_command()
    return bool(cmd) and (shutil.which(cmd[0]) is not None or Path(cmd[0]).exists())
