"""Saves what the real API answers for the invented backlog of backlog.py.

build.py runs it as a process of its own, with a throwaway home folder: it makes the
repositories and the data folder there, and never looks at those of the builder. The
clock stands still at NOW, so the same sources give the same answers.

    python demo/sample.py HOME OUT.json
"""

from __future__ import annotations

import asyncio
import json
import os
import random
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

NOW = 1781103600.0  # Wed 10 Jun 2026, 15:00 UTC; the page moves all times to the visit
time.time = lambda: NOW  # before the modules of the board are used

from claude_nightshift import pace  # noqa: E402
from claude_nightshift.cli import usage_as_json  # noqa: E402
from claude_nightshift.share import Keep, compute_keep  # noqa: E402
from claude_nightshift.usage import Usage  # noqa: E402

import backlog as sample  # noqa: E402 (demo/backlog.py)
from claude_backlog import (  # noqa: E402
    db,
    forecast,
    gitops,
    merging,
    paths,
    server,
    settings,
    tasks,
)
from claude_backlog.runner import WEEK_LIMIT, Runner  # noqa: E402
from claude_backlog.usage import RunsCache, events_path  # noqa: E402

HOUR, DAY = 3600, 86400
FIVE_HOURS, WEEK = 5 * HOUR, 7 * DAY
# What one dollar of a task is of a 5-hour window and of the week, in percent.
WINDOW_PART, WEEK_PART = 2.6, 0.325
WINDOW_COST = 100 * WEEK_PART / WINDOW_PART  # percent of the week in a full window
WEEKLY_PCT, WINDOW_PCT = 38.0, 22.0
WEEKLY_RESETS, WINDOW_RESETS = NOW + 3 * DAY + 5 * HOUR, NOW + 2 * HOUR + 40 * 60
MODELS = {None: "claude-opus-5-6", "sonnet": "claude-sonnet-5-6",
          "haiku": "claude-haiku-5-5"}
BOARD_SETTINGS = {"parallel": 2, "model": "opus", "effort": "medium"}
STATS_DAYS = (7, 30, 90, None)


def git(folder, *args, at=NOW) -> None:
    date = f"{int(at)} +0000"
    subprocess.run(["git", *args], cwd=folder, check=True, capture_output=True,
                   env={**os.environ, "GIT_AUTHOR_DATE": date, "GIT_COMMITTER_DATE": date})


def write(folder: Path, files: dict) -> None:
    """New files, and edits: (old, new) pairs, each found exactly once."""
    for name, content in files.items():
        path = folder / name
        if not isinstance(content, str):
            text = path.read_text()
            for old, new in content:
                if text.count(old) != 1:
                    raise ValueError(f"{name} has {text.count(old)} times: {old!r}")
                text = text.replace(old, new)
            content = text
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)


def make_projects(folder: Path) -> None:
    for name, files in sample.PROJECTS.items():
        root = folder / name
        root.mkdir(parents=True)
        git(root, "init", "-q", "-b", "main")
        write(root, files)
        git(root, "add", ".")
        git(root, "commit", "-q", "-m", f"{name} so far", at=NOW - 60 * DAY)


# --- one task -------------------------------------------------------------------------


class Play:
    """A task of backlog.py and how far its script is."""

    def __init__(self, conn, spec, folder: Path):
        self.conn, self.spec = conn, spec
        self.length = spec["minutes"] * 60
        self.rows, self.ticks, self.stop = [], [], 0.0
        own = [line for line in spec["script"] if line not in "+@"]
        for line in spec["script"]:
            at = len(self.rows) / (len(own) + 1)  # of the last action, from 0 to 1
            if line == "+":
                self.ticks.append(at)
            elif line == "@":
                self.stop = at
            else:
                self.rows.append((len(self.rows) + 1, line))
        self.rows = [(n / (len(own) + 1), line) for n, line in self.rows]
        if len(self.ticks) != len(spec["steps"]):
            raise ValueError(f"{spec['key']}: a tick for each step")
        self.commits_done = 0
        mode = spec.get("mode")
        self.id = tasks.create(
            conn, spec["prompt"], str(folder / spec["project"]), title=spec["title"],
            priority=spec.get("priority", 2), effort=spec.get("effort"),
            model=spec.get("model"), decision_mode=mode, after_task=spec.get("after_id"),
            status="hold" if spec["state"] == "hold" else "queued",
            written_by="claude-opus-5-6", written_effort="medium")["id"]
        self.set(created_at=NOW - spec["hours"] * HOUR,
                 updated_at=NOW - spec["hours"] * HOUR)

    def set(self, **fields) -> None:
        sets = ", ".join(f"{key} = ?" for key in fields)
        self.conn.execute(f"UPDATE tasks SET {sets} WHERE id = ?",
                          (*fields.values(), self.id))

    @property
    def folder(self) -> Path:
        return paths.task_dir(self.id)

    def branch(self) -> None:
        task = tasks.get(self.conn, self.id)
        if task["branch"]:
            return
        base, base_ref = tasks.start_point(self.conn, task)
        branch, worktree = tasks.branch_name(task), paths.worktree_dir(self.id)
        gitops.ensure_worktree(task["repo_root"], branch, worktree, base)
        self.set(branch=branch, worktree=str(worktree), base_commit=base,
                 base_ref=base_ref, kept_base=base, kept_tip=base)

    def run(self, start, end, began, result=None) -> int:
        """An attempt that does the part of the script from ``start`` to ``end`` (0 to
        1) and began at ``began``; without a ``result`` it still runs."""
        self.branch()

        def when(part):
            return began + (part - start) * self.length

        spec, ended = self.spec, when(end)
        model = MODELS[spec.get("model")]
        weight = spec["weight"] * (end - start)
        ticks = [part for part in self.ticks if start < part <= end]
        steps_log = [[round(when(start) + 20, 1), len(self.ticks) - len(
            [t for t in self.ticks if t > start])]]
        steps_log += [[round(when(part), 1), self.ticks.index(part) + 1] for part in ticks]
        run_id = self.conn.execute(
            "INSERT INTO runs (task_id, started_at, trigger, session, session_note, agent, "
            "model, effort, decision_mode, steps_log) VALUES (?, ?, 'run-now', ?, ?, "
            "'claude', ?, ?, ?, ?)",
            (self.id, began, "continued" if start else "fresh",
             "of the attempt before" if start else "the first attempt", model,
             spec.get("effort") or BOARD_SETTINGS["effort"], spec.get("mode", "auto"),
             json.dumps(steps_log))).lastrowid
        log = self.folder / "logs" / f"{run_id}.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        self.conn.execute("UPDATE runs SET log_path = ? WHERE id = ?", (str(log), run_id))
        forecast.store(self.conn, tasks.get(self.conn, self.id),
                       settings.get_all(self.conn), "claude", began)
        self.act(start, end, when, log)
        if result:
            self.conn.execute(
                "UPDATE runs SET ended_at = ?, exit_code = ?, result = ?, waited = 0, "
                "worked = ?, weight = ?, window_spent = ?, spent = ? WHERE id = ?",
                (ended, int(result == "attention"), result, ended - began, weight,
                 weight * WINDOW_PART, weight * WEEK_PART, run_id))
            self.set(windows_used=(tasks.get(self.conn, self.id)["windows_used"] or 0) + 1)
        self.set(current_agent="claude", updated_at=min(ended, NOW))
        return run_id

    def act(self, start, end, when, log: Path) -> None:
        """The events, the log, the commits and the notes of an attempt."""
        events = [{"time": when(start) + 1, "event": "session"}]
        lines = [(when(start) + 1, "Running: claude -p")]
        rows = [(part, line) for part, line in self.rows if start < part <= end]
        for number, (part, line) in enumerate(rows):
            at = round(when(part), 1)
            if line.startswith("> "):
                events.append({"time": at, "event": "say", "text": line[2:]})
                lines.append((at, line[2:]))
                continue
            failed = line.startswith("!")
            tool, target = line.removeprefix("!").split(" ", 1)
            events.append({"time": at, "event": "action", "id": f"a{number}",
                           "tool": tool, "target": target})
            events.append({"time": round(at + (9 if tool == "Bash" else 0.4), 1),
                           "event": "action-end", "id": f"a{number}", "failed": failed})
            lines.append((at, f"[{tool}] {target}{' (failed)' if failed else ''}"))
            if line.startswith("Bash git commit"):
                self.commit(at)
        events_path(log).write_text("".join(json.dumps(e) + "\n" for e in events))
        log.write_text("".join(
            f"{time.strftime('%Y-%m-%d %H:%M:%S', time.gmtime(at))} - INFO - {text}\n"
            for at, text in lines))
        done = sum(part <= end for part in self.ticks)
        said = [line[2:] for part, line in self.rows
                if part <= end and line.startswith("> ")]
        notes = "".join(f"- [{'x' if n < done else ' '}] {name}\n"
                        for n, name in enumerate(self.spec["steps"]))
        state = self.folder / "STATE.md"
        state.write_text(f"# {self.spec['title']}\n\n## Steps\n{notes}"
                         + ("\n## Notes\n" + "".join(f"- {s}\n" for s in said)
                            if said else ""))
        os.utime(state, (when(end), when(end)))

    def commit(self, at) -> None:
        subject, files = self.spec["commits"][self.commits_done]
        self.commits_done += 1
        worktree = paths.worktree_dir(self.id)
        write(worktree, files)
        git(worktree, "add", ".")
        git(worktree, "commit", "-q", "-m", subject, at=at)

    def done(self, ended) -> None:
        """The state of a task whose last attempt was done."""
        (self.folder / "SUMMARY.md").write_text(self.spec["summary"])
        attempts = tasks.get(self.conn, self.id)["attempts"]
        self.set(status="done", attempts=attempts + 1, finished_at=ended, note=None,
                 seen_at=ended + 60 if self.spec.get("seen") else None)

    def finish(self) -> None:
        """What is left of the script, now."""
        self.run(self.stop, 1.0, NOW, "done")
        self.done(NOW)


# --- the backlog ----------------------------------------------------------------------


def make_archived(conn, folder: Path) -> None:
    for project, title, days, minutes, weight, model in sample.ARCHIVED:
        ended = NOW - days * DAY
        task_id = tasks.create(conn, sample.prompt(
            f"{title}.", "See `README.md`.", "- The tests pass."), str(folder / project),
            title=title, written_by=model, written_effort="medium")["id"]
        conn.execute(
            "INSERT INTO runs (task_id, started_at, ended_at, exit_code, result, trigger, "
            "agent, model, effort, waited, worked, weight, window_spent, spent) VALUES "
            "(?, ?, ?, 0, 'done', 'away', 'claude', ?, 'medium', 0, ?, ?, ?, ?)",
            (task_id, ended - minutes * 60, ended, model, minutes * 60, weight,
             weight * WINDOW_PART, weight * WEEK_PART))
        paths.task_dir(task_id).mkdir(parents=True)
        (paths.task_dir(task_id) / "SUMMARY.md").write_text(
            f"{title}: done, tested and merged.\n\n## Left open\n\nNone\n\n"
            "## Choices made\n\nNone\n")
        conn.execute(
            "UPDATE tasks SET status = 'archived', archived_from = 'done', attempts = 1, "
            "windows_used = 1, created_at = ?, finished_at = ?, seen_at = ?, updated_at = ?"
            " WHERE id = ?", (ended - 9 * HOUR, ended, ended + HOUR, ended + 5 * HOUR,
                              task_id))


def make_windows(conn) -> None:
    """The 5-hour windows of the last eight weeks, for Statistics."""
    dice = random.Random(5)
    for week in range(8, -1, -1):
        resets = WEEKLY_RESETS - week * WEEK
        ends = [resets - WEEK + (n + 1) * FIVE_HOURS + n * 5.4 * HOUR for n in range(16)]
        if not week:
            ends = [at for at in ends if at < WINDOW_RESETS - FIVE_HOURS] + [WINDOW_RESETS]
        else:
            ends = sorted(dice.sample(ends, dice.randint(9, 13)))
        pcts = [dice.uniform(24, 76) for _ in ends]
        if not week:  # they add up to the usage of now
            part = (WEEKLY_PCT * 100 / WINDOW_COST - WINDOW_PCT) / sum(pcts[:-1])
            pcts = [min(77.0, pct * part) for pct in pcts[:-1]] + [WINDOW_PCT]
        weekly = 0.0
        for at, pct in zip(ends, pcts, strict=True):
            first = weekly
            weekly += pct * WINDOW_COST / 100
            if at == WINDOW_RESETS:
                weekly = WEEKLY_PCT
            conn.execute(
                "INSERT INTO used_windows (agent, resets_at, five_hour_pct, read_at, "
                "weekly_resets, weekly_first, weekly_pct, window_cost) "
                "VALUES ('claude', ?, ?, ?, ?, ?, ?, ?)",
                (at, round(pct, 1), min(at - 60, NOW), resets, first, round(weekly, 1),
                 WINDOW_COST))
            if at > NOW or dice.random() < 0.4:
                continue  # it goes on, or only I used it
            worked = round(dice.uniform(60, 230), 1)
            conn.execute(
                "INSERT INTO windows (agent, resets_at, five_hour_pct, read_at, "
                "weekly_pct, weekly_read_at, weekly_resets, window_cost, "
                "window_limit, window_margin, "
                "could_start, could_start_code, minutes_worked, minutes_waited, "
                "minutes_idle, minutes_unknown, closed_at) VALUES ('claude', ?, ?, ?, ?, "
                "?, ?, ?, 80, 3, 0, 'queue-empty', ?, 0, ?, 0, ?)",
                (at, round(pct, 1), at - 60, round(weekly, 1), at - 60, resets, WINDOW_COST,
                 worked, round(300 - worked, 1), at))
    conn.execute("UPDATE meta SET extra_since = ?", (NOW - 28 * DAY,))


def make_board(conn, folder: Path) -> dict[str, Play]:
    plays = {}
    for spec in sample.TASKS:
        if "after" in spec:
            spec = {**spec, "after_id": plays[spec["after"]].id}
        play = plays[spec["key"]] = Play(conn, spec, folder)
        state, ended = spec["state"], NOW - spec.get("ended", 0) * HOUR
        if state in ("done", "merged"):
            play.run(0, 1, ended - play.length, "done")
            play.done(ended)
        elif state in ("failed", "asked", "running"):
            result = {"failed": "attention", "asked": "asked"}.get(state)
            play.last_run = play.run(0, play.stop, ended - play.stop * play.length, result)
        if state == "merged":
            merging.merge(conn, play.id)
        elif state == "failed":
            play.set(status="attention", note=spec["note"], attempts=1, finished_at=ended)
        elif state == "asked":
            questions = [{**q, "blocking": True, "answer": "", "asked": ended}
                         for q in spec["questions"]]
            play.set(status="hold", questions=json.dumps(questions))
        elif state == "running":
            play.set(status="running")
    return plays


# --- the service ----------------------------------------------------------------------


def make_service(conn, plays, running) -> server.Service:
    """The service with the tasks ``running`` in its runner, which is not started."""
    runner = Runner(inhibitor=SimpleNamespace(available=True))
    ledger = {}
    for key in running:
        play = plays[key]
        run = conn.execute("SELECT * FROM runs WHERE id = ?", (play.last_run,)).fetchone()
        run_key, weight = f"{play.id}-{run['id']}", play.spec["weight"] * play.stop
        runner.slots[play.id] = {"proc": None, "started_at": run["started_at"],
                                 "run_key": run_key, "log_path": run["log_path"],
                                 "agent": "claude"}
        ledger[run_key] = {
            "key": play.id, "agent": "claude", "model": run["model"], "active": True,
            "weight": weight, "spent": weight * WEEK_PART, "week_spent": weight * WEEK_PART,
            "window_total": weight * WINDOW_PART, "windows": 1,
            "budget": settings.get(conn, "budget")}
    if running:
        runner.state, runner.trigger = "running", "run-now"
        runner.started_at = NOW - 4 * HOUR
    svc = server.Service(runner_=runner, runs=RunsCache(reader=lambda: ledger))
    shares = compute_keep(WEEKLY_PCT, WEEKLY_RESETS, NOW, Keep(), WEEK_LIMIT, 17.0,
                          window_cost=WINDOW_COST)
    reading = Usage(WEEKLY_PCT, WEEKLY_RESETS, WINDOW_PCT, WINDOW_RESETS, source="demo",
                    observed_at=NOW)
    svc.usage.value = json.loads(usage_as_json(reading, shares=shares,
                                               window_cost=WINDOW_COST,
                                               next_task=pace.figures(reading, NOW)))
    svc.usage.read_at = svc.usage.value_at = NOW
    return svc


async def _get(app, path) -> dict:
    """The answer of the app to a request of the page."""
    path, _, query = path.partition("?")
    sent = []

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        sent.append(message)

    await app({"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
               "method": "GET", "scheme": "http", "path": path, "raw_path": path.encode(),
               "query_string": query.encode(), "root_path": "",
               "headers": [(b"host", b"localhost:8765")],
               "client": ("127.0.0.1", 1), "server": ("127.0.0.1", 8765)}, receive, send)
    body = b"".join(m.get("body", b"") for m in sent)
    if sent[0]["status"] != 200:
        raise RuntimeError(f"{path}: {sent[0]['status']} {body.decode()}")
    return json.loads(body)


def scene(svc, ids, also=()) -> dict:
    """What the page can ask: the state, the tasks ``ids`` with all that belongs to
    them, and the other paths ``also``."""
    app = server.create_app(svc)

    def get(path):
        return asyncio.run(_get(app, path))

    found = {"state": get("/api/state"), "tasks": {}, "paths": {p: get(p) for p in also}}
    if found["state"]["warnings"]:
        raise RuntimeError(f"the board warns: {found['state']['warnings']}")
    for task_id in ids:
        own = f"/api/tasks/{task_id}"
        detail = get(own)
        runs = {r["id"]: {"activity": get(f"{own}/activity?run={r['id']}&offset=-1"),
                          "log": get(f"{own}/log?run={r['id']}")} for r in detail["runs"]}
        found["tasks"][task_id] = {"detail": detail, "runs": runs,
                                   "diff": get(f"{own}/diff")}
    svc.close()
    return found


def capture(home: Path) -> dict:
    # Nothing of the builder's computer.
    server.power_warnings = lambda minutes: []
    folder = home / "projects"
    make_projects(folder)
    conn = db.connect()
    settings.update(conn, BOARD_SETTINGS)
    make_archived(conn, folder)
    make_windows(conn)
    plays = make_board(conn, folder)
    dirs = [str(folder / name) for name in sample.PROJECTS]
    everything = [r["id"] for r in conn.execute("SELECT id FROM tasks ORDER BY created_at")]
    stats = [f"/api/stats?{'&'.join(filter(None, parts))}" for parts in (
        (f"days={days}" if days else "", f"project={project}" if project else "")
        for days in STATS_DAYS for project in (None, *dirs))]
    now = scene(make_service(conn, plays, ["import-page", "elevation"]), everything, [
        "/api/live", "/api/archived", "/api/settled", "/api/projects",
        f"/api/folders?path={folder}/", *(f"/api/project-info?path={d}" for d in dirs),
        *stats])

    # As they are when all of it is done.
    added = plays["added"] = Play(conn, sample.ADDED, folder)
    fresh = scene(make_service(conn, plays, []), [added.id])["tasks"][added.id]
    conn.execute("DELETE FROM runs WHERE ended_at IS NULL")
    asked = plays["one-settings-file"]
    questions = tasks.get(conn, asked.id)["questions"]
    tasks.answer(conn, asked.id, {n: q["answers"][q["recommended"] - 1]
                                  for n, q in enumerate(questions)})
    for play in plays.values():
        state = play.spec["state"]
        if state == "running":  # one attempt from its start to its end, not two
            play.commits_done = 0
            task = tasks.get(conn, play.id)
            git(task["worktree"], "reset", "-q", "--hard", task["base_commit"])
            play.run(0, 1, NOW - play.stop * play.length, "done")
            play.done(NOW)
        elif state not in ("done", "merged"):
            play.finish()
    finished = scene(make_service(conn, plays, []), [p.id for p in plays.values()])

    merged = {}
    for play in plays.values():
        if play.spec["state"] != "merged" and play.spec["commits"]:
            merged[play.id] = merging.merge(conn, play.id)
    conn.close()
    return {
        "now": NOW, "start": now, "fresh": fresh, "finished": finished["tasks"],
        "merged": merged, "added": added.id,
        "plays": {p.id: {
            # The part of the script that is done when the demo begins, where the last
            # attempt begins, when each step is ticked, and the seconds for all of it.
            "at": 1 if p.spec["state"] in ("done", "merged") else p.stop,
            "from": 0 if p.spec["state"] in ("running", "done", "merged") else p.stop,
            "ticks": p.ticks, "seconds": p.spec["seconds"], "weight": p.spec["weight"],
        } for p in plays.values()},
        "rates": {"window": WINDOW_PART, "week": WEEK_PART},
    }


def main() -> None:
    home, out = Path(sys.argv[1]), Path(sys.argv[2])
    found = json.dumps(capture(home), separators=(",", ":"))
    # The home folder is home/demo in a temporary one.
    out.write_text(found.replace(str(home.parent.parent), ""))


if __name__ == "__main__":
    main()
