"""The service: the board, its JSON API, the runner and the away watcher."""

from __future__ import annotations

import asyncio
import codecs
import contextlib
import datetime
import hashlib
import json
import logging
import os
import shutil
import socket
import subprocess
import threading
import time
from pathlib import Path

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import (
    HTMLResponse,
    JSONResponse,
    PlainTextResponse,
    Response,
    StreamingResponse,
)
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from claude_backlog import (
    __version__,
    activity,
    cleanup,
    conflicts,
    db,
    decisions,
    draft,
    gitops,
    merging,
    models,
    notes,
    owner,
    paths,
    projects,
    push,
    runner,
    settings,
    stats,
    steps,
    system,
    task_usage,
    tasks,
)
from claude_backlog.catalog import Catalog
from claude_backlog.history import Recorder
from claude_backlog.presence import Watcher
from claude_backlog.prompt import decisions_count
from claude_backlog.reached import Reached
from claude_backlog.runner import WEEK_LIMIT, Runner, current_limits, keep_args
from claude_backlog.usage import (
    RunsCache,
    UsageCache,
    agent_available,
    protocol_problem,
    protocol_warning,
    read_wait,
    worked_seconds,
)

__all__ = ["create_app", "serve", "Service"]

logger = logging.getLogger(__name__)

STATIC = Path(__file__).parent / "static"
LOG_CHUNK = 200_000
# How much of a question a card has, for the list in the Inbox.
DECISION_LENGTH = 200
# How long a settled decision stays in the Inbox.
SETTLED_DAYS = 14
# How often the service looks for drafts due to be tried again after a usage limit.
DRAFT_RETRY_CHECK = 30
# How often it looks whether the running tasks keep their lists of steps.
STEPS_CHECK = 15
UNSAFE = {"POST", "PUT", "PATCH", "DELETE"}


class Service:
    """Everything the API needs, created once per process."""

    def __init__(self, db_path=None, runner_=None, watcher=None, usage=None, port=8765,
                 runs=None):
        self.db_path = db_path
        self.port = port
        self.phone_port = port + 1
        self.runner = runner_ or Runner(db_path)
        self.watcher = watcher
        self.usage = usage or UsageCache(extra_args=self._share_args)
        # Codex's own pool (design section 15), read only where Codex is found.
        self.codex_usage = UsageCache(extra_args=self._codex_share_args)
        self.runs = runs or RunsCache()
        self.steps = steps.Reader()
        self.models = Catalog()  # start() reads the lists; until then the aliases
        self._local = threading.local()
        self._conns = []
        self._conns_lock = threading.Lock()
        self._drafts: list[threading.Thread] = []
        self._closing = threading.Event()
        self._retries = None
        self._steps_check = None
        self._recorder = None

    def _share_args(self) -> list[str]:
        conf = settings.get_all(self.conn())
        return ["-t", f"{WEEK_LIMIT:g}", *keep_args(conf, "claude")]

    def _codex_share_args(self) -> list[str]:
        conf = settings.get_all(self.conn())
        return ["--agent", "codex", "-t", f"{WEEK_LIMIT:g}",
                *keep_args(conf, "codex")]

    def _recorder_args(self, agent) -> list[str]:
        """The same with the limits at which the tasks stop: nightshift's
        figures for extra tasks need them."""
        conf = settings.get_all(self.conn())
        share = self._share_args if agent == "claude" else self._codex_share_args
        return [*share(), "--window-threshold", f"{settings.window_ceiling(conf):g}",
                "--window-margin", f"{conf['window_margin']:g}",
                "--week-margin", f"{conf['week_margin']:g}"]

    def usage_state(self) -> dict:
        """The usage for the board. When nightshift says that the week in which I
        set "keep for me" is over, my value goes: automatic holds again."""
        state = self.usage.get()
        shares = (state.get("usage") or {}).get("shares") or {}
        if shares.get("mode") == "auto" and not state["error"]:
            conn = self.conn()
            # Only from a reading that knew the value.
            if settings.end_keep(conn, set_before=state["read_at"]):
                _rewrite_limits(conn)
        return state

    def codex_usage_state(self) -> dict | None:
        """Codex's usage for the board, or None when Codex is not installed."""
        if not agent_available("codex"):
            return None
        return self.codex_usage.get()

    def look_at_usage(self) -> None:
        """Take over what the runs that go on have read of the usage. An open page
        calls it all the time; the caches look only now and then."""
        agents = {slot.get("agent") or "claude"
                  for slot in list(self.runner.slots.values())}
        if "claude" in agents:
            self.usage.look()
        if "codex" in agents:
            self.codex_usage.look()

    def conn(self):
        """A connection for the calling thread (API calls run in a thread pool)."""
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = db.connect(self.db_path)
            self._local.conn = conn
            with self._conns_lock:
                self._conns.append(conn)
        return conn

    def start_draft(self, task_id) -> None:
        """Have Claude write the task's prompt in the background."""
        try:
            conn = db.connect(self.db_path)
        except Exception as exc:
            logger.exception("the draft of %s could not start", task_id)
            # The connection of this thread is open already.
            tasks.fail_draft(self.conn(), task_id, db.why_not_open(exc))
            return
        thread = threading.Thread(target=self._draft, args=(task_id, conn),
                                  name=f"draft-{task_id}", daemon=True)
        with self._conns_lock:
            self._drafts = [t for t in self._drafts if t.is_alive()] + [thread]
        thread.start()

    def resume_drafts(self) -> None:
        """Draft again the tasks left drafting when the service stopped."""
        conn = self.conn()
        for row in conn.execute("SELECT id FROM tasks WHERE status = 'drafting'"
                                ).fetchall():
            self.start_draft(row["id"])

    def retry_drafts(self) -> list[str]:
        """Draft again the tasks whose draft waited for a usage limit to reset. With a
        newer database they wait on, for the service that knows it."""
        conn = self.conn()
        if db.is_newer(conn):
            return []
        started = []
        for task_id in tasks.due_drafts(conn):
            try:
                tasks.start_draft(conn, task_id)
            except tasks.TaskError:
                continue  # changed meanwhile
            self.start_draft(task_id)
            started.append(task_id)
        return started

    def start_draft_retries(self, every=DRAFT_RETRY_CHECK) -> None:
        """Look for drafts due to be tried again, in the background, until close()."""
        def loop():
            while not self._closing.wait(every):
                try:
                    self.retry_drafts()
                except Exception:
                    logger.exception("could not retry the drafts")

        self._retries = threading.Thread(target=loop, name="draft-retries", daemon=True)
        self._retries.start()

    def start_steps_check(self, every=STEPS_CHECK) -> None:
        """Note how the running tasks keep their lists of steps (design section
        5), in the background, until close()."""
        def loop():
            while not self._closing.wait(every):
                try:
                    steps.record_all(self.conn())
                except Exception:
                    logger.exception("could not look at the lists of steps")

        self._steps_check = threading.Thread(target=loop, name="steps-check", daemon=True)
        self._steps_check.start()

    def running_steps(self) -> dict[str, list | None]:
        """The lists of steps of the running tasks, as they are now."""
        slots = {task_id: slot["started_at"]
                 for task_id, slot in list(self.runner.slots.items())}
        self.steps.forget_others(slots)
        return {task_id: self.steps.running(task_id, started)
                for task_id, started in slots.items()}

    def start_recorder(self) -> None:
        """Keep the history of the usage (design section 5) in the background,
        until close()."""
        read = {"claude": self.usage, "codex": self.codex_usage}
        told = Reached(lambda: settings.get_all(self.conn()), self.runner.pusher.send)

        def cached(agent):
            conf = settings.get_all(self.conn())
            limits = {"window_near", "window", "week_near", "week"}
            if conf["push_url"] and limits & set(conf["push_events"]):
                self.look_at_usage()  # no open page may do it
            return getattr(read[agent], "value", None)

        self._recorder = Recorder(
            self.conn, self.runner, self._recorder_args, cached,
            came_back_at=lambda: getattr(self.watcher, "came_back_at", None), watch=True,
            on_reading=told.note)
        self.runner.on_change = self._recorder.wake
        self._recorder.start()

    def wait_drafts(self, timeout=60) -> None:
        with self._conns_lock:
            threads = list(self._drafts)
        for thread in threads:
            thread.join(timeout)

    def _draft(self, task_id, conn) -> None:
        try:
            task = tasks.get(conn, task_id)
            conf = settings.get_all(conn)
            try:
                result = draft.draft(task["description"] or "", task["project_dir"],
                                     conf["prompt_template"], conf["draft_model"],
                                     conf["draft_effort"])
            except draft.DraftError as exc:
                tasks.fail_draft(conn, task_id, str(exc), exc.retry_at)
            else:
                tasks.finish_draft(conn, task_id, result)
        except tasks.TaskError:
            pass  # deleted meanwhile
        except Exception as exc:
            logger.exception("drafting %s failed", task_id)
            tasks.fail_draft(conn, task_id, f"The draft failed: {exc}")
        finally:
            conn.close()

    def close(self) -> None:
        self._closing.set()
        self.models.stop()
        if self._retries:
            self._retries.join(5)
        if self._steps_check:
            self._steps_check.join(5)
        if self._recorder:
            self._recorder.stop()
        with self._conns_lock:
            for conn in self._conns:
                conn.close()
            self._conns.clear()


# --- helpers -------------------------------------------------------------------


def _json(request_body: bytes) -> dict:
    if not request_body:
        return {}
    try:
        data = json.loads(request_body)
    except ValueError:
        raise tasks.TaskError("the request is not valid JSON") from None
    if not isinstance(data, dict):
        raise tasks.TaskError("the request must be a JSON object")
    return data


def _until(value) -> float | None:
    """'HH:MM' -> the next time it is that o'clock, as epoch seconds."""
    if not value:
        return None
    try:
        hour, minute = (int(x) for x in str(value).split(":"))
        now = datetime.datetime.now()
        target = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    except ValueError:
        raise tasks.TaskError("until must be HH:MM") from None
    if target <= now:
        target += datetime.timedelta(days=1)
    return target.timestamp()


def _summary_path(task_id) -> Path:
    return paths.task_dir(task_id) / "SUMMARY.md"


def _read(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def _live(svc: Service) -> dict[int, dict]:
    """What each running attempt cost and worked so far, by its id."""
    rows = svc.conn().execute("SELECT id, task_id, started_at, log_path FROM runs "
                              "WHERE ended_at IS NULL").fetchall()
    if not rows:
        return {}
    used, now = svc.runs.get(), time.time()
    return {r["id"]: {"cost": (used.get(f"{r['task_id']}-{r['id']}") or {}).get("weight"),
                      "worked": worked_seconds(r["log_path"], r["started_at"], now)}
            for r in rows}


# What a task without attempts cost.
NOTHING_SPENT = {"cost": None, "cost_missing": 0, "cost_exact": True, "worked": None,
                 "worked_missing": 0, "last_model": None, "last_agent": None,
                 "last_effort": None,
                 "last_outcome": None}


def _needs(card) -> str | None:
    """What of the user the task waits for (design section 3, "Inbox"), or None."""
    if card["status"] == "attention":
        return "windows" if card["last_outcome"] == "windows" else "failed"
    if card["status"] == "hold" and card["blocking"]:
        return "question"
    if card["status"] == "hold" and card["draft_error"] and not card["draft_retry_at"]:
        return "draft"
    if card["status"] == "done" and card["decisions_tab"] and card["decisions"]:
        return "decision"
    return None


def _card(conn, task, spent, tips) -> dict:
    """The card of a task. ``tips``: a conflicts.Tips for all cards of one answer."""
    card = {**task, **NOTHING_SPENT, **(spent.get(task["id"]) or {})}
    card["decisions"] = 0
    card["decisions_tab"] = False  # whether the number leads to the tab Decisions
    card["decision"] = None  # the first open question, as plain text
    card["commits"] = 0
    if task["status"] in ("done", "attention", "queued") and task["attempts"]:
        summary = _read(_summary_path(task["id"]))
        if summary is not None:
            old = decisions.is_old(conn, task["id"])
            parts = decisions.split(summary, old)
            if parts is None:
                card["decisions"] = decisions_count(summary) if old else 0
            elif parts.questions:
                settled = decisions.settled(conn, task["id"])
                left = [q for q in parts.questions if q.key not in settled]
                card["decisions"] = len(left)
                card["decisions_tab"] = True
                card["decision"] = left[0].text[:DECISION_LENGTH] if left else None
    # After Delete the branch the attempts are counted anew.
    if ((task["status"] in ("done", "attention", "queued")
            and (task["attempts"] or not task["branch"]))
            or (task["status"] == "hold" and task["branch"])):
        card["commits"] = conflicts.commit_count(task, tips)
    # The branch was there, and is not any more.
    card["branch_deleted"] = bool(task["branch"] and task["repo_root"]
                                  and task["branch"] not in tips[task["repo_root"]])
    card["has_worktree"] = cleanup.has_worktree(task)
    card["new"] = bool(task["finished_at"] and (task["seen_at"] or 0) < task["finished_at"])
    card["blocking"] = len(tasks.open_blocking(task))
    card["paused"] = tasks.is_paused(task)
    card["needs"] = _needs(card)
    return card


def _start_after(conn, card, by_id) -> None:
    """Fill in what the card's task starts after, and whether it waits for that."""
    card.update(after_title=None, waiting=False, waits_in_vain=False)
    if not card["after_task"]:
        return
    before = by_id.get(card["after_task"])
    if before is None:  # archived
        with contextlib.suppress(tasks.TaskError):
            before = tasks.get(conn, card["after_task"])
    if before is not None:
        card["after_title"] = before["title"]
        card["waiting"] = (not tasks.is_finished(before)
                           and card["status"] in ("queued", "hold"))
        card["waits_in_vain"] = card["waiting"] and tasks.is_given_up(before)


def _cards(conn, spent) -> list[dict]:
    """All cards, with "start after" and the merge check filled in."""
    tips = conflicts.Tips()
    all_tasks = tasks.list_tasks(conn)
    conflicts.keep_work(conn, all_tasks, tips)
    cards = [_card(conn, t, spent, tips) for t in all_tasks]
    by_id = {c["id"]: c for c in cards}
    for card in cards:
        _start_after(conn, card, by_id)
    conflicts.annotate(cards, tips)
    return cards


def _without_texts(cards) -> list[dict]:
    """The cards for the page, which reads the long texts with the detail of a task."""
    return [{key: value for key, value in card.items()
             if key not in ("prompt", "description")} for card in cards]


def _one_card(conn, task_id, spent) -> dict:
    """The card of one task, as in _cards(). Of the others it needs only what the merge
    check compares: the tasks of the same repository as they are in the database."""
    tips = conflicts.Tips()
    all_tasks = tasks.list_tasks(conn)
    task = next((t for t in all_tasks if t["id"] == task_id), None)
    archived = task is None
    task = task or tasks.get(conn, task_id)
    conflicts.keep_work(conn, [task], tips)
    if archived:
        card = _card(conn, task, spent, tips)
        into = conflicts.merged_into(card, tips)
        card.update(after_title=None, waiting=False, waits_in_vain=False,
                    merged=into is not None, merged_into=into, conflicts=[],
                    included_in=None, unchecked=False, overlaps=[], followers=[])
        return card
    card = _card(conn, task, spent, tips)
    group = [card if t is task else t for t in all_tasks
             if t["repo_root"] == task["repo_root"]]
    _start_after(conn, card, {t["id"]: t for t in group})
    conflicts.annotate(group, tips)
    return card


def _gsetting(schema, key):
    if not shutil.which("gsettings"):
        return None
    try:
        out = subprocess.run(["gsettings", "get", schema, key], capture_output=True,
                             text=True, timeout=3)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if out.returncode != 0:
        return None
    return out.stdout.strip().split()[-1].strip("'")


def power_warnings(away_minutes) -> list[str]:
    """Warn when the machine would suspend before the away delay is reached."""
    warnings = []
    for desktop in ("cinnamon", "gnome"):
        idle = _gsetting(f"org.{desktop}.desktop.session", "idle-delay")
        if idle is None:
            continue
        delay = int(idle) + away_minutes * 60 if idle.isdigit() else away_minutes * 60
        for source in ("ac", "battery"):
            kind = _gsetting(f"org.{desktop}.settings-daemon.plugins.power",
                             f"sleep-inactive-{source}-type")
            timeout = _gsetting(f"org.{desktop}.settings-daemon.plugins.power",
                                f"sleep-inactive-{source}-timeout")
            if kind in (None, "nothing", "blank") or not (timeout or "").isdigit():
                continue
            if 0 < int(timeout) < delay:
                warnings.append(
                    f"On {source.upper()} power the computer suspends after "
                    f"{int(timeout) // 60} min without input, before the queue would "
                    f"start (about {delay // 60} min). Raise the suspend time or "
                    f"lower 'Away means the screensaver has been on for, "
                    f"minutes' in Settings."
                )
        break
    return warnings


def _folders(task) -> tuple:
    """The folders to which the paths in a task's actions are relative."""
    # Also when the worktree is removed: the log still has its paths.
    worktree = task["worktree"] or str(paths.worktree_dir(task["id"]))
    return worktree, paths.task_dir(task["id"]), task["project_dir"]


def _runner_status(svc: Service) -> dict:
    """The runner's status, with what each running task has spent and does."""
    status = svc.runner.status()
    if status["tasks"]:
        runs = svc.runs.get()
        for task in status["tasks"]:
            run = runs.get(task["run_key"] or "") or {}
            task["spent"] = run.get("spent")
            task["cost"] = run.get("weight")
            # What the task spent this week over all its runs, and its budget.
            # Only the runs of this run's pool: an "either" task has one
            # budget in each agent's week.
            pool = run.get("agent", "claude")
            own = [r for r in runs.values() if r.get("key") == task["task_id"]
                   and r.get("agent", "claude") == pool]
            task["week_spent"] = (round(sum(r.get("week_spent") or 0 for r in own), 2)
                                  if own else None)
            task["budget"] = run.get("budget")
            task["agent"] = run.get("agent")
    now = time.time()
    for task in status["tasks"]:
        # nightshift sleeping out a limit, from the attempt's events file;
        # the time worked so far leaves the waits out.
        log_path = task.pop("log_path", None)
        task["waiting"] = read_wait(log_path)
        task["worked"] = (worked_seconds(log_path, task["started_at"], now)
                          if task["started_at"] else None)
        task["worked_at"] = now
        with contextlib.suppress(tasks.TaskError):
            row = tasks.get(svc.conn(), task["task_id"])
            task["action"] = activity.last_action(log_path, _folders(row))
        task["steps"] = svc.steps.running(task["task_id"], task["started_at"])
    return status


def _claude_defaults(conf, cards) -> dict[str, dict]:
    """What Claude Code uses where the board's settings are empty (design section 3,
    "Model and effort"): in general as "", and for each project where it differs."""
    names = {conf["model"], *(c["model"] for c in cards)}
    found = {"": models.defaults(names=names)}
    for folder, root in {(c["project_dir"], c["repo_root"]) for c in cards}:
        own = models.defaults(folder, root, names)
        if own != found[""]:
            found[folder] = own
    return found


def _state(svc: Service) -> dict:
    conn = svc.conn()
    usage = svc.usage_state()  # first: it may end a "keep for me" set by hand
    conf = settings.get_all(conn)
    warnings = []
    if not runner.nightshift_available():
        warnings.append("claude-nightshift was not found, so tasks cannot run.")
    elif warning := protocol_warning():
        warnings.append(warning)
    if not svc.runner.inhibitor.available:
        warnings.append("systemd-inhibit was not found: the computer may go to sleep "
                        "during a run.")
    if conf["away_enabled"]:
        warnings += power_warnings(conf["away_minutes"])
        if svc.watcher and svc.watcher.detector is None and svc.watcher.read_at:
            warnings.append("Away detection does not work on this desktop; use Run now.")
    live = _live(svc)
    cards = _cards(conn, stats.of_tasks(conn, live))
    return {
        "version": __version__,
        "revision": db.revision(conn),
        "tasks": _without_texts(cards),
        "projects": projects.describe(conn),
        "spend": stats.spend(conn, live),
        "runner": _runner_status(svc),
        "usage": usage,
        "codex_usage": svc.codex_usage_state(),
        "presence": svc.watcher.status() if svc.watcher else None,
        "settings": conf,
        "settings_saved": settings.saved(conn),
        "setting_defaults": settings.DEFAULTS,
        "window_ceiling": settings.WINDOW_CEILING,  # on automatic
        "claude": _claude_defaults(conf, cards),
        "models": svc.models.get(),
        "default_prompt_template": settings.PROMPT_TEMPLATE,
        "warnings": warnings,
        "now": time.time(),
    }


def _run(svc: Service, row) -> dict:
    """An attempt; the one that runs has nightshift's figures so far."""
    run = dict(row)
    del run["steps_log"]  # for the hint in Overview, not for the page
    if run["ended_at"] is None:
        used = svc.runs.get().get(f"{run['task_id']}-{run['id']}") or {}
        run.update(weight=used.get("weight"), window_spent=used.get("window_total"),
                   spent=used.get("spent"), windows=used.get("windows"))
    return run


def _usage(svc: Service, task, runs) -> dict:
    """What the task used and may use, for its Usage tab."""
    conn = svc.conn()
    conf = settings.get_all(conn)
    default = conf["default_agent"]
    readings = {"claude": svc.usage.get()["usage"]}
    if "codex" in {tasks.working_agent(task, default), *(r["agent"] for r in runs)}:
        readings["codex"] = (svc.codex_usage_state() or {}).get("usage")
    return task_usage.describe(conn, task, runs, readings, conf)


def _steps(svc: Service, task, rows, worked) -> dict:
    """The task's list of steps for Overview, the hint that it is not kept, and
    the notes, without the steps when they are shown as a list. ``rows`` are the
    task's attempts, the newest first, ``worked`` how long the last one worked when
    it runs."""
    last = rows[0] if rows else None
    running = last is not None and last["ended_at"] is None
    if running:
        found = svc.steps.running(task["id"], last["started_at"])
    else:
        found = steps.saved(task["id"])
        worked = last["worked"] if last else None
    note = steps.note(task["status"], last, found, worked)
    if note == steps.NOT_WRITTEN:
        found = None  # an old finished list, which the attempt did not touch
    behind = None
    if running and not note:
        note = behind = steps.stale_note(found, steps.unticked(rows, time.time()))
    text = _read(paths.task_dir(task["id"]) / "STATE.md")
    # A half written file has no steps to leave out, although the last good list
    # is still shown.
    if found and text and steps.parse(text):
        text = steps.without(text)
    return {"steps": found, "steps_note": note, "steps_behind": bool(behind),
            "state_md": text}


def _report(conn, task_id) -> decisions.Report | None:
    """The parts of the task's report, or None when it is not split."""
    text = _read(_summary_path(task_id))
    return decisions.split(text, decisions.is_old(conn, task_id)) if text else None


def _summary(conn, task_id) -> dict:
    """The task's report for Overview, and its sections for the tab Choices when there
    is something in them."""
    text = _read(_summary_path(task_id))
    if not text:
        return {"summary_html": None, "decisions": None}
    parts = _report(conn, task_id)
    if parts is None:
        return {"summary_html": decisions.render(text), "decisions": None}
    settled = decisions.settled(conn, task_id)
    found = {"lead": parts.lead, "choices": parts.choices,
             "questions": [{**q._asdict(), "settled": q.key in settled}
                           for q in parts.questions]}
    return {"summary_html": parts.rest or None,
            "decisions": found if parts.questions or parts.choices else None}


def _notes(task_id, runs) -> list[dict]:
    """The user's notes to the task, and which it has read: those from before the
    last attempt that opened their file did so."""
    found = notes.read(task_id)
    opened = None
    if found:
        opened = next((at for run in runs
                       if (at := activity.opened_at(run["log_path"], notes.FILE))), None)
    # The time of a note has no fractions, so it may be up to a second later.
    return [{**note, "read": opened is not None and opened >= note["at"] + 1}
            for note in found]


def _detail(svc: Service, task_id) -> dict:
    conn = svc.conn()
    spent = stats.of_tasks(conn, _live(svc))
    task = _one_card(conn, task_id, spent)
    rows = conn.execute("SELECT * FROM runs WHERE task_id = ? ORDER BY started_at DESC",
                        (task_id,)).fetchall()
    runs = [_run(svc, r) for r in rows]
    detail = {
        "task": task,
        **_summary(conn, task_id),
        "state_md": None,
        "steps": None,  # the list of steps, and the hint that it is not kept
        "steps_note": None,
        "steps_behind": False,  # the hint is a warning: the list may be behind
        "runs": runs,
        "usage": _usage(svc, task, runs),
        "commits": [],
        "files": [],
        "deleted_branch": None,  # what became of the commits (conflicts.deleted_branch)
        "task_dir": str(paths.task_dir(task_id)),
        "starts_from": tasks.starts_from(conn, task),
        "written": tasks.written_line(task),  # who wrote the prompt
        "merge_command": None,
        "merge": None,
        "waiting": None,
        "worked": None,  # of the running attempt, without its waits
        "worked_at": None,
        # A session the next attempt would continue (design section 6,
        # "Continuing the session"); Start fresh forgets it.
        "session_kept": (paths.task_dir(task_id) / runner.SESSION_FILE).exists(),
        # Why Run now cannot start the task (its button is disabled), or None.
        "run_now_problem": tasks.run_now_problem(conn, task),
        "notes": _notes(task_id, runs),
        # What the last attempt read and changed, from its events.
        "files_used": activity.files(runs[0]["log_path"] if runs else None, _folders(task)),
    }
    if task["status"] == "running" and runs and runs[0]["ended_at"] is None:
        detail["waiting"] = read_wait(runs[0]["log_path"])
        detail["worked_at"] = time.time()
        detail["worked"] = worked_seconds(runs[0]["log_path"], runs[0]["started_at"],
                                          detail["worked_at"])
    detail.update(_steps(svc, task, rows, detail["worked"]))
    tips = conflicts.Tips()
    detail["deleted_branch"] = conflicts.deleted_branch(task, tips)
    found = conflicts.work(task, tips[task["repo_root"]]) if task["repo_root"] else None
    if found:
        detail["commits"] = gitops.commits(task["repo_root"], found.base, found.tip)
        detail["files"] = gitops.diff_stat(task["repo_root"], found.base, found.tip)
    if task["branch"] and task["repo_root"] and not detail["deleted_branch"]:
        detail["merge_command"] = f"git -C {task['repo_root']} merge {task['branch']}"
        try:
            detail["merge"] = merging.check(task)
        except gitops.GitError:
            detail["merge"] = None
    return detail


# --- endpoints -----------------------------------------------------------------


def _newer(exc: db.NewerDatabase) -> JSONResponse:
    """The answer of a service that is older than its database."""
    return JSONResponse({"error": db.why_not_open(exc)}, status_code=503)


def _handler(fn):
    async def endpoint(request: Request):
        try:
            body = await request.body() if request.method in UNSAFE else b""
            result = await asyncio.to_thread(fn, request, _json(body))
        except tasks.NoTask as exc:  # the page closes what it shows of the task
            return JSONResponse({"error": str(exc)}, status_code=404)
        except tasks.TaskError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        except gitops.GitError as exc:
            return JSONResponse({"error": str(exc)}, status_code=409)
        except WouldLose as exc:
            return JSONResponse({"error": "The worktree has work that would be lost. "
                                          f"{exc}", "unsaved": str(exc)}, status_code=409)
        except db.NewerDatabase as exc:
            return _newer(exc)
        if isinstance(result, Response):
            return result
        return JSONResponse(result)
    return endpoint


def _svc(request) -> Service:
    return request.app.state.service


def get_state(request, _):
    return _state(_svc(request))


def get_live(request, _):
    """The running tasks as they are now: what the page asks for every few seconds,
    without everything else in the state."""
    svc = _svc(request)
    return {"runner": _runner_status(svc), "now": time.time()}


def archived_tasks(request, _):
    svc = _svc(request)
    conn = svc.conn()
    spent = stats.of_tasks(conn)
    rows = conn.execute("SELECT * FROM tasks WHERE status = 'archived' "
                        "ORDER BY updated_at DESC").fetchall()
    tips = conflicts.Tips()
    archived = [tasks.to_dict(r) for r in rows]
    conflicts.keep_work(conn, archived, tips)
    return {"tasks": _without_texts([_card(conn, t, spent, tips) for t in archived])}


def list_worktrees(request, _):
    """What "Remove merged worktrees" would remove, and what it keeps and why."""
    svc = _svc(request)
    return {"tasks": cleanup.listing(svc.conn(), svc.runner.slots)}


def settled_decisions(request, _):
    """The decisions settled lately that are still in their task's summary."""
    conn = _svc(request).conn()
    rows = conn.execute(
        "SELECT s.task_id, s.key, s.at, t.title, t.project_dir FROM settled_decisions s "
        "JOIN tasks t ON t.id = s.task_id WHERE s.at >= ? AND t.status != 'archived' "
        "ORDER BY s.at DESC", (time.time() - SETTLED_DAYS * 86400,)).fetchall()
    found = []
    for row in rows:
        parts = _report(conn, row["task_id"])
        question = next((q for q in (parts.questions if parts else ())
                         if q.key == row["key"]), None)
        if question:
            found.append({**dict(row), "text": question.text[:DECISION_LENGTH]})
    return {"settled": found}


def get_stats(request, _):
    svc = _svc(request)
    days = request.query_params.get("days") or None
    if days is not None and not (days.isdigit() and 0 < int(days) <= 3660):
        raise tasks.TaskError("days must be a whole number from 1 to 3660")
    return stats.collect(svc.conn(), int(days) if days else None,
                         request.query_params.get("project") or None, _live(svc))


def add_note(request, data):
    """A note to a task that runs now or will run again."""
    task = tasks.get(_svc(request).conn(), request.path_params["task_id"])
    if task["status"] in ("drafting", "archived"):
        raise tasks.TaskError("a note is for a task that runs or can run")
    notes.add(task["id"], data.get("text"))
    return {"notes": notes.read(task["id"])}


def create_task(request, data):
    svc = _svc(request)
    allowed = {"prompt", "project_dir", "title", "priority", "status", "model", "effort",
               "max_windows", "budget", "use_leftover",
               "resume_session", "base_branch", "after_task",
               "description", "agent", "decision_mode"}
    task = tasks.create(svc.conn(), **{k: v for k, v in data.items() if k in allowed})
    if task["status"] == "drafting":
        svc.start_draft(task["id"])
    return {"task": task}


def get_task(request, _):
    return _detail(_svc(request), request.path_params["task_id"])


def _rewrite_limits(conn) -> None:
    """Write the limits files of the running tasks again, so nightshift picks
    up a changed budget or setting (design section 4, "Ceilings and budgets")."""
    for row in conn.execute("SELECT id FROM tasks WHERE status = 'running'").fetchall():
        with contextlib.suppress(tasks.NoTask):  # it has just ended and was deleted
            current_limits(conn, row["id"])


def patch_task(request, data):
    task_id = request.path_params["task_id"]
    conn = _svc(request).conn()
    task = tasks.update(conn, task_id, data)
    if task["status"] == "running":
        _rewrite_limits(conn)
    return {"task": task}


def move_task(request, data):
    task = tasks.move(_svc(request).conn(), request.path_params["task_id"],
                      data.get("status", "queued"), data.get("priority"), data.get("index"))
    return {"task": task}


class WouldLose(Exception):
    """The worktree has work that no branch has: in words, for the question whether
    it may go."""


def _ask_before_loss(task, agreed) -> None:
    """Raise WouldLose, unless I ``agreed`` to lose just what is there now."""
    try:
        lost = str(gitops.unsaved(task["worktree"]))
    except gitops.GitError as exc:
        lost = f"Git cannot tell what is not committed there: {exc}"
    if lost and agreed != lost:
        raise WouldLose(lost)


def _remove_folder(folder) -> None:
    """Remove the folder of a task that is deleted: its prompt, notes, report and logs."""
    try:
        shutil.rmtree(folder)
    except FileNotFoundError:
        pass  # it never ran
    except OSError as exc:
        raise tasks.TaskError(f"the task is deleted, but not all of its folder {folder}: "
                              f"{exc.strerror or exc}") from None


def _remove(svc: Service, task, action, agreed) -> dict:
    """Archive, Delete the branch and Delete: what removes the task's worktree. The
    folder goes last, so whatever refuses leaves it as it was."""
    conn, task_id = svc.conn(), task["id"]
    # The runner has a task before it is marked as running.
    if task["status"] == "running" or task_id in svc.runner.slots:
        raise tasks.TaskError(tasks.RUNNING)
    if action == "delete-branch" and task["status"] not in ("archived", "done",
                                                            "attention", "hold"):
        raise tasks.TaskError("only a finished, held or archived task's branch "
                              "can be deleted")
    if task["worktree"]:
        _ask_before_loss(task, agreed)
    if action == "archive":
        tasks.archive(conn, task_id)
    elif action == "delete":
        tasks.delete(conn, task_id)
    if task["worktree"] and task["repo_root"]:
        gitops.remove_worktree(task["repo_root"], task["worktree"])
    if action == "delete":
        _remove_folder(paths.task_dir(task_id))
        return {"deleted": task_id}
    if action == "delete-branch":
        kept = {"kept_base": None, "kept_tip": None}
        if task["repo_root"]:
            tips = conflicts.Tips()
            conflicts.keep_work(conn, [task], tips)
            if conflicts.is_merged(task, tips):
                found = conflicts.work(task, tips[task["repo_root"]])
                kept = {"kept_base": found.base, "kept_tip": found.tip}
            if task["branch"]:
                gitops.delete_branch(task["repo_root"], task["branch"])
        tasks.set_status(conn, task_id, task["status"], worktree=None, branch=None,
                         base_commit=None, base_ref=None, attempts=0,
                         windows_used=None, **kept)
    return {"task": tasks.get(conn, task_id)}


def task_action(request, data):
    svc = _svc(request)
    conn = svc.conn()
    task_id = request.path_params["task_id"]
    action = data.get("action")
    task = tasks.get(conn, task_id)
    if action == "run-next":
        tasks.move(conn, task_id, "queued", 1, 0)
    elif action == "run-now":
        # Like Run next, also for a task on hold, and the queue starts with it, or it
        # starts next to the running tasks. "confirmed": the ids of the running
        # tasks that I agreed to run it next to, although they may change the same
        # files.
        problem = tasks.run_now_problem(conn, task) or protocol_problem()
        if problem:
            raise tasks.TaskError(problem)
        confirmed = data.get("confirmed") or []
        if not isinstance(confirmed, list):
            raise tasks.TaskError("confirmed must be a list of task ids")
        result = svc.runner.run_now(conn, task_id, [str(c) for c in confirmed])
        return {"task": tasks.get(conn, task_id), **result}
    elif action == "hold":
        tasks.move(conn, task_id, "hold")
    elif action == "pause":
        if task["status"] != "running" or not svc.runner.pause(task_id):
            raise tasks.TaskError("the task is not running")
    elif action == "resume":
        # Back to the top of its priority group; the queue starts if it is idle.
        tasks.move(conn, task_id, "queued", None, 0)
        started = svc.runner.resume(task_id)
        return {"task": tasks.get(conn, task_id), "started": started}
    elif action == "fresh":
        # The next attempt starts a new Claude session instead of continuing
        # the one the previous attempt left.
        if task["status"] == "running":
            raise tasks.TaskError("the task is running; pause it first")
        (paths.task_dir(task_id) / runner.SESSION_FILE).unlink(missing_ok=True)
    elif action in ("queue", "retry"):
        tasks.move(conn, task_id, "queued")
        if str(data.get("note") or "").strip():
            notes.add(task_id, data["note"])
    elif action == "settle":
        # A question in the task's summary is settled, or open again.
        key = str(data.get("key"))
        parts = _report(conn, task_id)
        if parts is None or key not in {q.key for q in parts.questions}:
            raise tasks.TaskError("this question is not in the task's summary any more")
        decisions.settle(conn, task_id, key, data.get("settled") is not False)
    elif action == "seen":
        tasks.mark_seen(conn, task_id)
    elif action == "resolve":
        # "Update with Claude" (no "with") or "Combine with Claude".
        return {"task": conflicts.follow_up(conn, task_id, data.get("with") or None)}
    elif action == "merge":
        # "Merge into <base branch>": only when the checks pass (merging.py).
        result = merging.merge(conn, task_id, data.get("tip") or None)
        return {"task": tasks.get(conn, task_id), **result}
    elif action == "redraft":
        tasks.start_draft(conn, task_id)
        svc.start_draft(task_id)
    elif action == "remove-worktree":
        # Only of a merged task, and only when nothing is lost (cleanup.py).
        return {"freed": cleanup.remove(conn, svc.runner, task_id)}
    elif action in ("archive", "delete-branch", "delete"):
        # "discard": the "unsaved" of the answer that refused.
        return _remove(svc, task, action, data.get("discard"))
    else:
        raise tasks.TaskError(f"unknown action {action!r}")
    return {"task": tasks.get(conn, task_id)}


def answer_questions(request, data):
    answers = data.get("answers")
    if not isinstance(answers, dict):
        raise tasks.TaskError("answers must be an object: question number -> answer")
    return {"task": tasks.answer(_svc(request).conn(), request.path_params["task_id"],
                                 answers)}


def task_diff(request, _):
    task = tasks.get(_svc(request).conn(), request.path_params["task_id"])
    text, cut = "", False
    root = task["repo_root"]
    found = conflicts.work(task, gitops.branch_tips(root)) if root else None
    if found:
        text, cut = gitops.diff(root, found.base, found.tip)
    return {"text": text, "cut": cut}


def _asked_run(request):
    """The attempt that the request names, or the task's last one."""
    conn = _svc(request).conn()
    task_id = request.path_params["task_id"]
    run_id = request.query_params.get("run")
    if run_id:
        return conn.execute("SELECT * FROM runs WHERE id = ? AND task_id = ?",
                            (run_id, task_id)).fetchone()
    return conn.execute("SELECT * FROM runs WHERE task_id = ? ORDER BY started_at "
                        "DESC LIMIT 1", (task_id,)).fetchone()


def task_activity(request, _):
    """What an attempt did, from a place in its events file on."""
    task = tasks.get(_svc(request).conn(), request.path_params["task_id"])
    row = _asked_run(request)
    try:
        offset = int(request.query_params.get("offset") or 0)
    except ValueError:
        raise tasks.TaskError("offset must be a whole number") from None
    found = activity.read(row["log_path"] if row else None, offset, _folders(task))
    return {"run": row["id"] if row else None,
            "running": row is not None and row["ended_at"] is None, **found}


def task_log(request, _):
    """A piece of an attempt's log from ``offset`` on, and whether there is ``more``.
    Without an offset it is the end of the log, and ``cut`` says whether something is
    before it; -1 reads from the start."""
    row = _asked_run(request)
    if row is None or not row["log_path"]:
        return {"run": None, "text": "", "offset": 0, "cut": False, "more": False}
    offset = int(request.query_params.get("offset", 0) or 0)
    path = Path(row["log_path"])
    text, cut, more = "", False, False
    try:
        size = path.stat().st_size
        if offset == 0 and size > LOG_CHUNK:
            offset, cut = size - LOG_CHUNK, True
        with open(path, "rb") as f:
            f.seek(max(0, offset))
            if cut:
                f.readline(LOG_CHUNK // 2)  # the rest of a line
            data = f.read(LOG_CHUNK)
            offset = f.tell()
        more = offset < size
        # A character on the border of two pieces comes whole with the next one.
        decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        text = decoder.decode(data, final=not more)
        offset -= len(decoder.getstate()[0])
    except OSError:
        pass
    running = row["ended_at"] is None
    now = time.time()
    return {"run": row["id"], "text": text, "offset": offset, "running": running,
            "cut": cut, "more": more,
            "waiting": read_wait(path) if running else None,
            # The time the attempt worked, without its waits, at worked_at.
            "worked": (worked_seconds(path, row["started_at"], now) if running
                       else row["worked"]),
            "worked_at": now}


def start_run(request, data):
    svc = _svc(request)
    result = svc.runner.begin("run-now", _until(data.get("until")), go_on=True)
    return {**result, "runner": svc.runner.status()}


def stop_run(request, data):
    svc = _svc(request)
    stopped = svc.runner.stop(now=bool(data.get("now")))
    return {"stopped": stopped, "runner": svc.runner.status()}


def put_settings(request, data):
    svc = _svc(request)
    conn = svc.conn()
    before = settings.get_all(conn)
    try:
        result = settings.update(conn, data)
    except ValueError as exc:
        raise tasks.TaskError(str(exc)) from None
    if {"keep", "budget", "window_limit", "week_margin", "window_margin",
            "max_windows", "codex_reserve", "default_agent"} & set(data):
        _rewrite_limits(conn)
    if result["keep"] != before["keep"]:
        # The board shows what is kept now: read the shares again.
        svc.usage.expire()
    if result["budget"] != before["budget"]:
        tasks.wake_resting(conn)
    return {"settings": result}


# A folder holding one of these is offered as a project.
PROJECT_MARKERS = (".git", "pyproject.toml", "setup.py", "package.json", "Cargo.toml",
                   "go.mod", "Makefile", "CMakeLists.txt", "pom.xml", "build.gradle",
                   "Gemfile", "composer.json", "CLAUDE.md", "AGENTS.md")
SKIP_FOLDERS = {"node_modules", "__pycache__", "venv", "site-packages"}


def _is_project(path: Path) -> bool:
    return any((path / marker).exists() for marker in PROJECT_MARKERS)


def _subfolders(path: Path) -> list[Path]:
    try:
        return sorted((p for p in path.iterdir() if not p.name.startswith(".")
                       and p.name not in SKIP_FOLDERS and p.is_dir()),
                      key=lambda p: p.name.lower())
    except OSError:
        return []


def _once(paths, seen=None) -> list:
    """Each real folder once, under the first path it was given as.

    A folder reached through a symlink (say ~/projects -> /srv/projects) has
    several paths; `seen` holds the real paths already listed elsewhere."""
    seen = set() if seen is None else seen
    unique = []
    for path in paths:
        real = os.path.realpath(path)
        if real not in seen:
            seen.add(real)
            unique.append(path)
    return unique


def find_projects(roots, seen=None) -> list[str]:
    """Project folders up to two levels below each root, each real folder once."""
    found = []
    for root in _once(roots):
        for child in _subfolders(root):
            if _is_project(child):
                found.append(str(child))
                continue
            found += [str(p) for p in _subfolders(child) if _is_project(p)]
    return _once(found, seen)


def list_projects(request, _):
    conn = _svc(request).conn()
    conf = settings.get_all(conn)
    seen = set()
    recent = _once([r["project_dir"] for r in conn.execute(
        "SELECT project_dir, MAX(created_at) AS last FROM tasks GROUP BY project_dir "
        "ORDER BY last DESC LIMIT 10")], seen)
    roots = [Path(os.path.expanduser(r)) for r in conf["project_roots"]]
    roots += [Path(r).parent for r in recent]
    return {"recent": recent, "folders": find_projects(roots, seen),
            "home": str(Path.home())}


def list_folders(request, _):
    """The subfolders of one folder, for typing a path in the folder picker."""
    folder = request.query_params.get("path", "")
    path = Path(os.path.expanduser(folder or "~"))
    if not path.is_dir():
        return {"path": str(path), "folders": []}
    return {"path": str(path),
            "folders": [{"path": str(p), "project": _is_project(p)}
                        for p in _subfolders(path)[:500]]}


def project_info(request, _):
    conf = settings.get_all(_svc(request).conn())
    folder = request.query_params.get("path", "")
    path = Path(os.path.expanduser(folder))
    if not folder or not path.is_dir():
        return {"exists": False}
    info = gitops.repo_info(path)
    branches, dirty, base = [], False, None
    if info:
        base = gitops.main_branch(info.root, gitops.branch_tips(info.root)) or info.branch
        try:
            dirty = gitops.is_dirty(path)
        except gitops.GitError:
            dirty = True  # "Commit now" of the form then shows what git says
        out = gitops.git("for-each-ref", "--format=%(refname:short)", "refs/heads",
                         cwd=info.root, check=False)
        branches = [b for b in out.splitlines() if not b.startswith("backlog/")]
    return {
        "exists": True,
        "git": bool(info),
        "root": info.root if info else str(path.resolve()),
        "branch": info.branch if info else None,
        "base": base,  # where a new task starts from when nothing else is chosen
        "branches": branches,
        "dirty": dirty,
        "claude": models.defaults(path.resolve(), info.root if info else None,
                                  [conf["model"]]),
    }


# How many changed files the new task form lists before "and N more".
MAX_CHANGED_FILES = 50


def _project_repo(folder) -> gitops.RepoInfo:
    path = Path(os.path.expanduser(folder or ""))
    if not folder or not path.is_dir():
        raise tasks.TaskError("This folder does not exist.")
    info = gitops.repo_info(path)
    if info is None:
        raise tasks.TaskError("This folder is not a git repository.")
    return info


def project_changes(request, _):
    """The uncommitted changes of a project's repository, for "Commit now"."""
    info = _project_repo(request.query_params.get("path", ""))
    files = gitops.changed_files(info.root)
    return {"root": info.root, "branch": info.branch,
            "files": files[:MAX_CHANGED_FILES], "total": len(files)}


def project_commit(request, data):
    """Commit all changes of a project's repository on its current branch."""
    message = str(data.get("message") or "").strip()
    if not message:
        raise tasks.TaskError("Write a commit message first.")
    info = _project_repo(str(data.get("path") or ""))
    commit = gitops.commit_changes(info.root, message)
    return {"commit": commit, "branch": info.branch}


def phone_info(request, _):
    svc = _svc(request)
    data = system.tailscale_status()
    if data is None:
        return {"url": None, "login": None, "backend": None, "port": svc.phone_port}
    uid = str((data.get("Self") or {}).get("UserID", ""))
    login = ((data.get("User") or {}).get(uid) or {}).get("LoginName")
    return {"url": system.phone_url(data), "login": login,
            "backend": data.get("BackendState"), "port": svc.phone_port}


def push_info(request, _):
    """The ntfy topic for the phone: its name, and the link and QR code that open it."""
    url = settings.get(_svc(request).conn(), "push_url")
    if not url:
        return {"topic": None, "link": None, "qr": None}
    link = push.phone_link(url)
    return {"topic": push.topic_of(url), "link": link, "qr": _qr(link).decode()}


def push_setup(request, _):
    """Make a topic with a new random name and use it from now on."""
    conn = _svc(request).conn()
    settings.update(conn, {"push_url": push.new_url(settings.get(conn, "push_url"))})
    return push_info(request, None)


def push_test(request, data):
    """Send a message to the ntfy address in the form, which may not be saved yet."""
    try:
        url = push.clean_url(str(data.get("url") or ""))
        if not url:
            raise ValueError("Enter the ntfy address first.")
        push.deliver(url, "test", "Example task (a test)",
                     "Waits for the 5-hour reset. It goes on at about "
                     f"{push.at_time(time.time() + 3600)}.")
    except (ValueError, push.PushError) as exc:
        raise tasks.TaskError(str(exc)) from None
    return {"sent": True}


def _qr(text) -> bytes:
    """The QR code of ``text``, as SVG."""
    import io

    import qrcode
    import qrcode.image.svg

    out = io.BytesIO()
    qrcode.make(text, image_factory=qrcode.image.svg.SvgPathImage, border=1).save(out)
    return out.getvalue()


def phone_qr(request, _):
    info = phone_info(request, None)
    if not info["url"]:
        return Response(status_code=404)
    return Response(_qr(info["url"]), media_type="image/svg+xml")


async def events(request: Request):
    svc = _svc(request)

    def signature():
        conn = svc.conn()
        presence = svc.watcher.status() if svc.watcher else {}
        away = presence.get("away_seconds")
        if svc.runner.slots:
            svc.runs.get()  # what the running tasks spent, refreshed now and then
            svc.look_at_usage()
        lists = json.dumps(svc.running_steps())
        return (db.revision(conn), lists, svc.runner.version, svc.usage.version,
                svc.codex_usage.version, svc.runs.version, presence.get("detector"),
                bool(away), json.dumps(svc.models.get()))

    async def stream():
        last = None
        idle = 0
        while True:
            if await request.is_disconnected():
                break
            current = await asyncio.to_thread(signature)
            if current != last:
                last = current
                idle = 0
                yield "event: change\ndata: {}\n\n"
            else:
                idle += 1
                if idle >= 15:
                    idle = 0
                    yield ": keep-alive\n\n"
            await asyncio.sleep(1)

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-store"})


def _versioned(html: str) -> str:
    """Add a content hash to the links to scripts and style sheets, so a browser that
    cached the old files loads the new ones after an update."""
    for path in (*STATIC.glob("*.js"), *STATIC.glob("*.css")):
        digest = hashlib.sha256(path.read_bytes()).hexdigest()[:12]
        html = html.replace(f'"/static/{path.name}"', f'"/static/{path.name}?v={digest}"')
    return html


async def index(request):
    html = _versioned((STATIC / "index.html").read_text(encoding="utf-8"))
    return HTMLResponse(html, headers={"Cache-Control": "no-store"})


# --- access control ------------------------------------------------------------


class AccessGuard:
    """Who may use the board, depending on which port the request came in on.

    The local port serves this computer only: the Host header must name
    localhost (against DNS rebinding) and a browser request that changes
    something must come from the board itself (against other web pages).
    The phone port is meant for ``tailscale serve``, which keeps the Host, the
    computer's name in the tailnet, and adds the caller's login; it must be the
    one set in Settings. A web page in a browser on this computer reaches the
    port too and can send any login, but its Host is its own name, and nobody
    can point a name in ts.net to this computer.
    """

    def __init__(self, app, service: Service):
        self.app = app
        self.service = service

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        headers = {k.decode("latin-1").lower(): v.decode("latin-1")
                   for k, v in scope["headers"]}
        server_port = (scope.get("server") or (None, None))[1]
        try:
            error = await asyncio.to_thread(self.check, scope, headers, server_port)
        except db.NewerDatabase as exc:  # the phone port reads a setting
            return await _newer(exc)(scope, receive, send)
        if error:
            response = PlainTextResponse(error, status_code=403)
            return await response(scope, receive, send)
        return await self.app(scope, receive, send)

    def check(self, scope, headers, server_port) -> str | None:
        host = headers.get("host", "")
        origin = headers.get("origin")
        method = scope["method"]
        hostname = host.rsplit(":", 1)[0] if not host.startswith("[") else host
        if server_port == self.service.phone_port:
            if not hostname.lower().endswith(".ts.net"):
                return ("Phone access answers only at this computer's Tailscale address, "
                        "https://<machine>.<tailnet>.ts.net. Open the one that the "
                        "board's Settings show on the computer.")
            login = settings.get(self.service.conn(), "tailscale_login")
            caller = headers.get("tailscale-user-login", "")
            if not login:
                return ("Phone access is not set up: enter your Tailscale login in the "
                        "board's Settings on the computer.")
            if caller.lower() != login.lower():
                return "This Tailscale login is not allowed to use this board."
            if method in UNSAFE and origin and origin != f"https://{host}":
                return "Cross-site request refused."
            return None
        if hostname not in ("127.0.0.1", "localhost", "[::1]"):
            return "The board answers only on localhost."
        if method in UNSAFE:
            if origin and origin != f"http://{host}":
                return "Cross-site request refused."
            if "application/json" not in headers.get("content-type", ""):
                return "Requests that change something must send JSON."
        return None


# --- app and service -----------------------------------------------------------


def create_app(service: Service, on_shutdown=None) -> Starlette:
    h = _handler
    routes = [
        Route("/", index),
        Route("/api/state", h(get_state)),
        Route("/api/events", events),
        Route("/api/live", h(get_live)),
        Route("/api/stats", h(get_stats)),
        Route("/api/settled", h(settled_decisions)),
        Route("/api/archived", h(archived_tasks)),
        Route("/api/worktrees", h(list_worktrees)),
        Route("/api/tasks", h(create_task), methods=["POST"]),
        Route("/api/tasks/{task_id}", h(get_task)),
        Route("/api/tasks/{task_id}", h(patch_task), methods=["PATCH"]),
        Route("/api/tasks/{task_id}/move", h(move_task), methods=["POST"]),
        Route("/api/tasks/{task_id}/action", h(task_action), methods=["POST"]),
        Route("/api/tasks/{task_id}/answers", h(answer_questions), methods=["POST"]),
        Route("/api/tasks/{task_id}/diff", h(task_diff)),
        Route("/api/tasks/{task_id}/log", h(task_log)),
        Route("/api/tasks/{task_id}/activity", h(task_activity)),
        Route("/api/tasks/{task_id}/note", h(add_note), methods=["POST"]),
        Route("/api/run", h(start_run), methods=["POST"]),
        Route("/api/stop", h(stop_run), methods=["POST"]),
        Route("/api/settings", h(put_settings), methods=["PUT"]),
        Route("/api/projects", h(list_projects)),
        Route("/api/folders", h(list_folders)),
        Route("/api/project-info", h(project_info)),
        Route("/api/project-changes", h(project_changes)),
        Route("/api/project-commit", h(project_commit), methods=["POST"]),
        Route("/api/phone", h(phone_info)),
        Route("/api/push", h(push_info)),
        Route("/api/push/setup", h(push_setup), methods=["POST"]),
        Route("/api/push/test", h(push_test), methods=["POST"]),
        Route("/api/phone/qr.svg", h(phone_qr)),
        Mount("/static", StaticFiles(directory=STATIC), name="static"),
    ]
    @contextlib.asynccontextmanager
    async def lifespan(_app):
        yield
        if on_shutdown:
            # uvicorn re-raises SIGTERM after this, so cleanup cannot wait for
            # server.run() to return.
            await asyncio.to_thread(on_shutdown)

    app = Starlette(routes=routes, lifespan=lifespan)
    app.state.service = service
    guarded = AccessGuard(app, service)
    guarded.state = app.state  # for tests that reach in
    return guarded


def _socket(port) -> socket.socket:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(("127.0.0.1", port))
    sock.set_inheritable(True)
    return sock


def serve(port=None, db_path=None) -> None:
    """Run the service until it is stopped (what the systemd unit runs)."""
    import uvicorn

    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    try:
        lock = owner.take()  # before anything else: another service may be at work
    except owner.AlreadyRuns as exc:
        raise SystemExit(f"claude-backlog: {exc}") from None
    conn = db.connect(db_path)
    port = port or settings.get(conn, "port")
    # A service that cannot listen changes nothing, and the commands never read a port
    # that is somebody else's.
    sockets = [_socket(port), _socket(port + 1)]
    lock.set_port(port)
    recovered = runner.recover(conn)
    if recovered:
        logger.info("put back in the queue after a crash: %s", ", ".join(recovered))
    conflicts.keep_all(conn)
    conn.close()

    service = Service(db_path=db_path, port=port)
    service.resume_drafts()
    service.retry_drafts()
    service.start_draft_retries()
    service.start_recorder()
    service.start_steps_check()
    service.models.start()
    service.watcher = Watcher(service.runner, db_path)
    service.watcher.start()
    def shutdown():
        service.watcher.stop()
        if service.runner.state != "idle":
            logger.info("stopping the running tasks; they go back to the queue")
        service.runner.shutdown()
        service.close()
        logger.info("stopped")

    app = create_app(service, on_shutdown=shutdown)
    config = uvicorn.Config(app, log_level="warning", lifespan="on",
                            timeout_graceful_shutdown=3)
    server = uvicorn.Server(config)
    logger.info("claude-backlog %s: board at http://127.0.0.1:%s (phone port %s)",
                __version__, port, port + 1)
    try:
        server.run(sockets=sockets)
    finally:
        lock.release()
