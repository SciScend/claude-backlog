"""Command-line interface for claude-backlog."""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import sys
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path

from claude_backlog import (
    __version__,
    conflicts,
    db,
    gitops,
    owner,
    paths,
    report,
    settings,
    tasks,
)

__all__ = ["build_parser", "main", "run_cli"]

EPILOG = """Examples:
  claude-backlog add -p high "Migrate src/api to the v2 client and fix the tests"
  claude-backlog add -C ~/projects/site task.md
  claude-backlog list
  claude-backlog go --until 07:30
  claude-backlog open
"""


TASK_ID_HELP = "the task's id or only its number, for example 141"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="claude-backlog",
        description="A backlog board that Claude Code works through while you are away.",
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("-V", "--version", action="version",
                        version=f"claude-backlog {__version__}")
    sub = parser.add_subparsers(dest="command", metavar="COMMAND")

    p = sub.add_parser("serve", help="run the service in the foreground")
    p.add_argument("--port", type=int, default=None,
                   help="board port (default: from settings, 8765); the phone port "
                        "is the next one")

    p = sub.add_parser("install", help="install the service, the /backlog skill and "
                                       "a launcher")
    p.add_argument("--phone", action="store_true",
                   help="also make the board reachable from your phone through "
                        "tailscale serve")
    sub.add_parser("uninstall", help="remove what install added (keeps your tasks)")
    sub.add_parser("open", help="open the board in the browser")

    p = sub.add_parser("add", help="add a task")
    p.add_argument("source", help="the prompt, a task file (.md), or '-' for stdin")
    p.add_argument("-C", "--project", default=None,
                   help="project folder (default: the current folder, or the task "
                        "file's 'project')")
    p.add_argument("-t", "--title", default=None)
    p.add_argument("-p", "--priority", choices=["high", "normal", "low"], default=None)
    p.add_argument("--hold", action="store_true", help="put it on hold, not in the queue")
    p.add_argument("--after", metavar="ID", default=None,
                   help="start after this task of the same repository is done")
    p.add_argument("--base", dest="base_branch", metavar="BRANCH", default=None,
                   help="the branch to start from and to merge into (default: that of "
                        "the --after task, else the main branch)")
    p.add_argument("-m", "--model", default=None)
    p.add_argument("-e", "--effort", default=None,
                   choices=["low", "medium", "high", "xhigh", "max"])
    p.add_argument("-w", "--max-windows", default=None,
                   metavar="N",
                   help="how many 5-hour windows the task may use in all before it "
                        "needs your attention (default: the setting, 6)")
    p.add_argument("-b", "--budget", default=None, metavar="PCT",
                   help="how much of the week the task may spend, over all its "
                        "attempts (default: the setting, 25)")
    p.add_argument("--use-leftover", action=argparse.BooleanOptionalAction, default=None,
                   help="whether the task may go past its weekly budget with what you "
                        "leave unused (default: yes)")
    p.add_argument("--resume-session", choices=["yes", "no"], default=None,
                   help="whether a later attempt continues the previous attempt's "
                        "Claude session (default: the setting, yes)")
    p.add_argument("--agent", choices=["claude", "codex", "either"], default=None,
                   help="who does the task: Claude Code, OpenAI's Codex CLI, or "
                        "either, whichever has usage left (default: the setting, "
                        "claude)")
    p.add_argument("--decisions", dest="decision_mode", choices=["auto", "ask"],
                   default=None,
                   help="auto: the task decides everything itself and reports it; ask: "
                        "it stops and asks you when a decision is important (default: "
                        "the setting, auto)")
    p.add_argument("--written-by", default=None, metavar="MODEL",
                   help="the model that wrote the prompt, for example claude-opus-5-6; "
                        "the board shows it with the prompt (default: you wrote it)")
    p.add_argument("--written-effort", default=None, metavar="LEVEL",
                   help="the effort at which that model wrote it")

    p = sub.add_parser("list", help="show the queue and what needs attention")
    p.add_argument("-a", "--all", action="store_true", help="include done and archived")
    p.add_argument("-C", "--project", default=None, metavar="DIR",
                   help="only the tasks of this folder's repository that are not "
                        "merged yet, with the files their branches change")

    p = sub.add_parser("go", help="start working through the queue now")
    p.add_argument("--until", metavar="HH:MM", default=None,
                   help="start no new task after this time")
    p = sub.add_parser("stop", help="stop after the running tasks")
    p.add_argument("--now", action="store_true",
                   help="stop the running tasks too (they go back to the queue)")
    p = sub.add_parser("pause", help="stop one running task now and put it on hold")
    p.add_argument("task_id", metavar="ID", help=TASK_ID_HELP)
    p = sub.add_parser("resume", help="put a paused task back at the top of its priority "
                       "and start the queue if it is idle")
    p.add_argument("task_id", metavar="ID", help=TASK_ID_HELP)

    p = sub.add_parser("clean", help="remove the worktrees of merged tasks; the branches "
                       "and the tasks stay")
    p.add_argument("-C", "--project", default=None, metavar="DIR",
                   help="only the tasks of this folder's repository")
    p.add_argument("-y", "--yes", action="store_true",
                   help="remove them; without it, only show what would be removed")

    p = sub.add_parser("export", help="print a task as a task file")
    p.add_argument("task_id", metavar="ID", help=TASK_ID_HELP)
    sub.add_parser("report", help="print the latest run report")
    sub.add_parser("template", help="print the prompt template for new tasks")
    return parser


# --- talking to the service ------------------------------------------------------


def _port() -> int:
    """The port of the service that runs on this data folder. Not the one of the
    settings: another board may listen there."""
    found = owner.running()
    if found is None:
        raise SystemExit(
            f"claude-backlog: no service runs on the data in {paths.data_dir()}. Start it "
            "with 'claude-backlog install' (or 'claude-backlog serve' in a terminal).")
    if not found["port"]:
        raise SystemExit("claude-backlog: the service is just starting; try again in a "
                         "moment.")
    return found["port"]


def _api(method, path, data=None, timeout=10) -> dict:
    port = _port()
    url = f"http://127.0.0.1:{port}{path}"
    body = json.dumps(data or {}).encode()
    req = urllib.request.Request(url, data=body if method != "GET" else None,
                                 method=method,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.load(resp)
    except urllib.error.HTTPError as exc:
        with exc:
            detail = exc.read().decode(errors="replace")
        with contextlib.suppress(ValueError):
            detail = json.loads(detail).get("error", detail)
        raise SystemExit(f"claude-backlog: {detail}") from None
    except OSError:
        raise SystemExit(
            f"claude-backlog: the service does not answer on port {port}; it may be "
            "starting or stopping. Try again in a moment."
        ) from None


def _task_id(conn, given) -> str:
    """The id of the task the user named: a number, as the board shows it, becomes
    the id that ends with it. Anything else is an id already."""
    if not re.fullmatch("[0-9]+", given):
        return given
    row = conn.execute("SELECT id FROM tasks WHERE id LIKE '%-' || ?", (given,)).fetchone()
    if row is None:
        raise tasks.NoTask(f"no task with number {given}")
    return row["id"]


# --- commands ----------------------------------------------------------------------


def cmd_add(args, conn) -> int:
    source = args.source
    default_project = args.project
    if source == "-":
        text = sys.stdin.read()
        kwargs = tasks.parse_task_file(text, default_project or str(Path.cwd()))
    elif source.endswith(".md") and Path(source).is_file():
        path = Path(source).resolve()
        info = gitops.repo_info(path.parent)
        fallback = default_project or (info.root if info else str(path.parent))
        kwargs = tasks.parse_task_file(path.read_text(encoding="utf-8"), fallback)
        if args.project:
            kwargs["project_dir"] = args.project
    else:
        kwargs = {"prompt": source, "project_dir": default_project or str(Path.cwd())}
    if (args.written_by or "").strip():  # not the author that the file names
        for key in ("written_effort", "prompt_edited"):
            kwargs.pop(key, None)
    for key in ("title", "priority", "model", "effort", "max_windows", "budget",
                "use_leftover", "resume_session", "agent", "decision_mode",
                "written_by", "written_effort"):
        value = getattr(args, key)
        if value not in (None, ""):
            kwargs[key] = value
    if args.hold:
        kwargs["status"] = "hold"
    if args.after:
        kwargs["after_task"] = args.after
    if args.base_branch:
        info = gitops.repo_info(os.path.expanduser(kwargs["project_dir"]))
        if not (info and gitops.branch_exists(info.root, args.base_branch)):
            raise tasks.TaskError(f"there is no branch {args.base_branch!r} in "
                                  f"{kwargs['project_dir']}")
        kwargs["base_branch"] = args.base_branch
    task = tasks.create(conn, **kwargs)
    where = "on hold" if task["status"] == "hold" else f"queued, {task['priority_name']}"
    print(f"Added {task['id']}: {task['title']} ({where})")
    if task["agent"]:
        print(f"  agent: {task['agent']}")
    print(f"  project: {task['project_dir']}"
          + ("" if task["in_git"] else "  (not a git repository: runs in place)"))
    if task["after_task"]:
        print(f"  starts after: {task['after_task']}")
    if task["in_git"]:
        print(f"  base branch: {task['base_branch']}")
        current = gitops.current_branch(task["repo_root"])
        if current and current != task["base_branch"]:
            print(f"claude-backlog: note: {current} is checked out in "
                  f"{task['repo_root']}; its commits are not part of the task unless "
                  f"you add it with --base {current}.", file=sys.stderr)
    try:
        dirty = task["in_git"] and gitops.is_dirty(task["repo_root"])
    except gitops.GitError as exc:
        dirty = False
        print(f"claude-backlog: note: cannot tell whether {task['repo_root']} has "
              f"uncommitted changes: {exc}", file=sys.stderr)
    if dirty:
        print(f"claude-backlog: note: {task['repo_root']} has uncommitted changes; they "
              "are not part of the task's starting point (commit them first if the "
              "task needs them).", file=sys.stderr)
    return 0


# How many changed files `list -C` shows per task.
LIST_FILES = 15


def _list_unmerged(folder, conn) -> int:
    """The tasks of a repository that are not merged yet (the /backlog skill
    checks these before it adds a task)."""
    path = Path(folder).expanduser()
    info = gitops.repo_info(path) if path.is_dir() else None
    if info is None:
        print(f"{folder} is not a git repository, so its tasks have no branches.")
        return 0
    cards = [t for t in tasks.list_tasks(conn) if t["repo_root"] == info.root]
    conflicts.annotate(cards)
    cards = [c for c in cards if not c["merged"]]
    if not cards:
        print(f"No tasks of {info.root} are waiting to be merged.")
        return 0
    print(f"Not merged yet in {info.root}:")
    for c in cards:
        extra = f"  (after {c['after_task']})" if c["after_task"] else ""
        print(f"  {c['id']:<36} {c['status']:<9} {c['title']}{extra}")
        if not (c["branch"] and c["base_commit"]
                and gitops.branch_exists(info.root, c["branch"])):
            continue
        files = gitops.changed_names(info.root, c["base_commit"], c["branch"])
        if files:
            more = len(files) - LIST_FILES
            print(f"      changes: {', '.join(files[:LIST_FILES])}"
                  + (f" and {more} more" if more > 0 else ""))
    print("Read a task's prompt with: claude-backlog export ID")
    return 0


def cmd_list(args, conn) -> int:
    if args.project:
        return _list_unmerged(args.project, conn)
    rows = tasks.list_tasks(conn, include_archived=args.all)
    groups = [("Running", ["running"]), ("Queue", ["queued"]), ("On hold", ["hold"]),
              ("Claude is writing the prompt", ["drafting"]),
              ("Needs attention", ["attention"])]
    if args.all:
        groups += [("Done", ["done"]), ("Archived", ["archived"])]
    for name, statuses in groups:
        items = [t for t in rows if t["status"] in statuses]
        if not items:
            continue
        print(f"{name}:")
        for t in items:
            extra = f"  [{t['note']}]" if t["note"] else ""
            if t["status"] == "hold" and tasks.open_blocking(t):
                extra = "  [waits for your answer]" + extra
            if t["agent"] and t["agent"] != "claude":
                extra = f"  ({t['agent']})" + extra
            prio = f"{t['priority_name']:<6} " if t["status"] == "queued" else ""
            print(f"  {prio}{t['id']:<36} {t['title']}{extra}")
    if not rows:
        print("The backlog is empty. Add a task with: claude-backlog add \"...\"")
    return 0


def cmd_export(args, conn) -> int:
    print(tasks.format_task_file(tasks.get(conn, _task_id(conn, args.task_id))), end="")
    return 0


def cmd_report(args, conn) -> int:
    path = report.latest()
    if not path:
        print("No reports yet.")
        return 0
    print(path.read_text(encoding="utf-8"), end="")
    return 0


def cmd_template(args, conn) -> int:
    template = settings.get(conn, "prompt_template").strip()
    print(template or "No prompt template is set (Settings on the board).")
    return 0


def cmd_go(args, conn) -> int:
    result = _api("POST", "/api/run", {"until": args.until})
    if result["running"]:
        print(result["message"])
        return 0
    print(f"claude-backlog: {result['message']}", file=sys.stderr)
    return 1


def cmd_stop(args, conn) -> int:
    result = _api("POST", "/api/stop", {"now": args.now})
    if not result["stopped"]:
        print("Nothing is running.")
    else:
        print("Stopping now." if args.now else "Stopping after the current task.")
    return 0


def cmd_pause(args, conn) -> int:
    task_id = _task_id(conn, args.task_id)
    _api("POST", f"/api/tasks/{task_id}/action", {"action": "pause"})
    print("Pausing: the task goes on hold in a few seconds.")
    return 0


def cmd_resume(args, conn) -> int:
    task_id = _task_id(conn, args.task_id)
    result = _api("POST", f"/api/tasks/{task_id}/action", {"action": "resume"})
    print("Resumed: the queue started." if result.get("started")
          else "Back at the top of its priority.")
    return 0


# Seconds for reading or removing worktrees, which can have very many files.
CLEAN_TIMEOUT = 600


def _size(count) -> str:
    return f"{count / 1e9:.1f} GB" if count >= 1e9 else f"{count / 1e6:.0f} MB"


def cmd_clean(args, conn) -> int:
    root = None
    if args.project:
        path = Path(args.project).expanduser()
        info = gitops.repo_info(path) if path.is_dir() else None
        if info is None:
            raise tasks.TaskError(f"{args.project} is not a git repository")
        root = info.root
    found = [t for t in _api("GET", "/api/worktrees", timeout=CLEAN_TIMEOUT)["tasks"]
             if root in (None, t["repo_root"])]
    kept = [t for t in found if t["keep"]]
    going = [t for t in found if not t["keep"]]
    if kept:
        print("Kept:")
        for t in kept:
            print(f"  {t['id']}: " + t["keep"].replace("\n", "\n      "))
    if not going:
        print("No worktrees of merged tasks to remove.")
        return 0
    if not args.yes:
        print("Would be removed (the branches and the tasks stay):")
        for t in going:
            print(f"  {t['id']}  {_size(t['size'])}")
        print(f"{len(going)} in all, {_size(sum(t['size'] for t in going))}. Remove them "
              "with --yes.")
        return 0
    freed, failed = 0, 0
    for t in going:
        try:
            freed += _api("POST", f"/api/tasks/{t['id']}/action",
                          {"action": "remove-worktree"}, timeout=CLEAN_TIMEOUT)["freed"]
            print(f"Removed the worktree of {t['id']}")
        except SystemExit as exc:  # the others can still go
            failed += 1
            print(f"Not removed: {t['id']}: {exc}", file=sys.stderr)
    print(f"Removed {len(going) - failed} of {len(going)}, {_size(freed)}.")
    return 1 if failed else 0


def cmd_open(args, conn) -> int:
    url = f"http://127.0.0.1:{_port()}/"
    if not webbrowser.open(url):
        print(url)
    return 0


def main(argv=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not args.command:
        parser.print_help()
        return 1
    if args.command == "serve":
        from claude_backlog.server import serve

        serve(port=args.port)
        return 0
    if args.command in ("install", "uninstall"):
        from claude_backlog import install

        if args.command == "uninstall":
            return install.uninstall()
        conn = db.connect()
        port = settings.get(conn, "port")
        conn.close()
        return install.install(port, phone=args.phone)
    conn = db.connect()
    handlers = {"add": cmd_add, "list": cmd_list, "export": cmd_export,
                "report": cmd_report, "template": cmd_template, "go": cmd_go,
                "stop": cmd_stop, "pause": cmd_pause, "resume": cmd_resume,
                "open": cmd_open, "clean": cmd_clean}
    try:
        return handlers[args.command](args, conn)
    except tasks.TaskError as exc:
        print(f"claude-backlog: {exc}", file=sys.stderr)
        return 2
    finally:
        conn.close()


def run_cli() -> None:
    sys.exit(main())
