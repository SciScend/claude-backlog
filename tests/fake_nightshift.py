"""A stand-in for claude-nightshift in tests.

Each call takes the next step from the JSON plan in $FAKE_NS_PLAN and records
its arguments and working directory in $FAKE_NS_CALLS. A plan that is an
object keeps a list of steps per task id, for tasks that run at the same time.
``--capabilities`` reports protocol $FAKE_NS_PROTOCOL (default: the one the
board needs); ``none`` plays a nightshift too old to know the option.
``summary`` of a step writes SUMMARY.md: true, or its text; ``questions`` writes
QUESTIONS.json: a list, or the text of the file.
Waits and failed resumes go to the events file, like the real one's, and so do
the ``actions`` of a step: [tool, target] or [tool, target, "failed"] each. The
5-hour windows a run counted go to its entry in --runs-json: ``windows`` of the
step, or, with exit 4, all that -w left; so do the fields of its ``ledger``.
A step with ``sleep`` or ``wait`` notes its process id in $FAKE_NS_CALLS.ready once
it is there: from then on a test can stop it.
--usage-json with --usage-request answers from usage.json next to the plan
({"never": ..., "shared": ..., and "codex-shared" for Codex}) and notes the call in
usage-calls.jsonl. What it says of a next task is worked out by the real nightshift, at the
time "now" of the answer. Without usage.json the 5-hour window has not begun.
"""

import fcntl
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

from claude_nightshift import pace
from claude_nightshift.usage import Usage

from claude_backlog.usage import PROTOCOL


def event(args, name, **fields):
    """Append an event to the events file, as nightshift does."""
    with open(args[args.index("--events-file") + 1], "a") as f:
        f.write(json.dumps({"time": time.time(), "event": name, **fields}) + "\n")


def ready():
    """Say that this process is at its sleep or wait, with all before it done."""
    with open(os.environ["FAKE_NS_CALLS"] + ".ready", "a") as f:
        f.write(f"{os.getpid()}\n")


def main():
    args = sys.argv[1:]
    if "--capabilities" in args:
        protocol = os.environ.get("FAKE_NS_PROTOCOL", str(PROTOCOL))
        if protocol == "none":
            print("claude-nightshift: error: unrecognized arguments: --capabilities",
                  file=sys.stderr)
            return 2
        codex = os.environ.get("FAKE_NS_CODEX") == "1"
        print(json.dumps({"name": "claude-nightshift", "version": "9.9",
                          "protocol": int(protocol),
                          "agents": {"claude": {"cli": True, "usage": "claude /usage"},
                                     "codex": {"cli": codex, "usage": "cclimits"}}}))
        return 0
    if "--usage-request" in args:
        mode = args[args.index("--usage-request") + 1]
        folder = Path(os.environ["FAKE_NS_PLAN"]).parent
        with (folder / "usage-calls.jsonl").open("a") as f:
            f.write(json.dumps(args) + "\n")
        answers = folder / "usage.json"
        codex = "codex" in args
        if answers.exists():
            key = "codex-shared" if codex and mode == "shared" else mode
            found = json.loads(answers.read_text()).get(key)
        else:
            found = {"weekly_pct": 12.0, "five_hour_pct": 0.0} if mode == "shared" else None
        if found:
            found["next_task"] = pace.figures(
                Usage(five_hour_pct=found.get("five_hour_pct"),
                      five_hour_resets=found.get("five_hour_resets")),
                found.get("now", time.time()), has_window=not codex)
        print(json.dumps(found or {"error": "none", "requested": mode == "shared"}))
        return 0 if found else 5
    if "--usage-json" in args:
        agent = args[args.index("--agent") + 1] if "--agent" in args else "claude"
        if agent == "codex":
            print(json.dumps({"weekly_pct": 41.0, "weekly_resets": 1792400400.0,
                              "five_hour_pct": None, "five_hour_resets": None,
                              "source": "fake", "observed_at": 1.0, "agent": "codex"}))
            return 0
        print(json.dumps({"weekly_pct": 12.0, "weekly_resets": 1792400400.0,
                          "five_hour_pct": 3.0, "five_hour_resets": 1792243200.0,
                          "source": "fake", "observed_at": 1.0}))
        return 0
    if "--runs-json" in args:
        runs = Path(os.environ["FAKE_NS_PLAN"]).with_name("runs.json")
        print(runs.read_text() if runs.exists() else "{}")
        return 0
    task_dir = Path(args[args.index("-f") + 1]).parent
    plan_path = Path(os.environ["FAKE_NS_PLAN"])
    with open(str(plan_path) + ".lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        calls = Path(os.environ["FAKE_NS_CALLS"])
        with calls.open("a") as f:
            f.write(json.dumps({"args": args, "cwd": os.getcwd(),
                                "start": time.time()}) + "\n")
        plan = json.loads(plan_path.read_text())
        steps = plan.get(task_dir.name, []) if isinstance(plan, dict) else plan
        step = steps.pop(0) if steps else {"exit": 0, "summary": True}
        plan_path.write_text(json.dumps(plan))

    def option(name, default=None):
        return args[args.index(name) + 1] if name in args else default

    windows = step.get("windows")
    if windows is None and step.get("exit") == 4:
        windows = int(option("-w")) - int(option("--windows-used", 0))
    used = dict(step.get("ledger", {}))
    if windows is not None:
        used["windows"] = windows
    if used and not step.get("no_ledger"):
        with open(str(plan_path) + ".lock", "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            runs_path = plan_path.with_name("runs.json")
            runs = json.loads(runs_path.read_text()) if runs_path.exists() else {}
            runs.setdefault(option("--run-id"), {}).update(used)
            runs_path.write_text(json.dumps(runs))
    if step.get("rejected"):
        # argparse's way: the error goes to stderr before any log is opened.
        print(f"claude-nightshift: error: {step['rejected']}", file=sys.stderr)
        return 2
    log = Path(args[args.index("--log-file") + 1])
    log.write_text("".join(f"2026-10-18 02:{i:02d}:00 - INFO - step {i} of the fake run\n"
                           for i in range(12)))
    event(args, "session")
    if "--resume-session" in args and step.get("resume_fails"):
        event(args, "resume-failed", session=args[args.index("--resume-session") + 1])
        event(args, "session")
    if "--session-file" in args and step.get("session_id", "auto") is not None:
        # The id of the session this run had (written as soon as it is known).
        number = len(calls.read_text().splitlines())
        session = step.get("session_id", "auto")
        Path(args[args.index("--session-file") + 1]).write_text(
            (f"session-{number}" if session == "auto" else session) + "\n")
    for number, (tool, target, *how) in enumerate(step.get("actions", [])):
        event(args, "action", id=f"a{number}", tool=tool, target=target)
        event(args, "action-end", id=f"a{number}", failed=how == ["failed"])
    if step.get("wait"):
        # nightshift sleeps on a limit: {"reason", "minutes"}, and with
        # "seconds" it wakes up after that long.
        wait = step["wait"]
        event(args, "wait", reason=wait["reason"],
              until=time.time() + wait.get("minutes", 47) * 60,
              message=wait.get("message", "waiting"))
        ready()
        if "seconds" in wait:
            # A wait that ends: sleep it out, then say so.
            time.sleep(wait["seconds"])
            event(args, "wait-end")
    if step.get("commit"):
        name = step.get("file", "work.txt")
        Path(name).write_text(step.get("text", f"work at {time.time()}\n"))
        subprocess.run(["git", "add", name], check=True)
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit",
                        "-q", "-m", "fake work"], check=True)
    for args in step.get("git", []):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args],
                       check=True, capture_output=True)
    if step.get("dirty"):
        Path("left-over.txt").write_text("not committed\n")
    for name, content in step.get("write", {}).items():
        Path(name).parent.mkdir(parents=True, exist_ok=True)
        Path(name).write_text(content)
    if step.get("summary"):
        (task_dir / "SUMMARY.md").write_text(
            step["summary"] if isinstance(step["summary"], str) else
            "# Summary\n\nDone.\n\n## Decisions for me\n\n- one\n- two\n\n"
            "## Choices made\n\n- three\n")
    if "questions" in step:
        asked = step["questions"]
        (task_dir / "QUESTIONS.json").write_text(
            asked if isinstance(asked, str) else json.dumps(asked))
    if step.get("sleep"):
        signal.signal(signal.SIGINT, lambda *_: sys.exit(130))
        ready()
        for _ in range(int(step.get("sleep_seconds", 3) * 20)):
            time.sleep(0.05)
        if "exit" not in step:
            return 1
    with open(str(calls) + ".ends", "a") as f:
        f.write(json.dumps({"task": task_dir.name, "end": time.time()}) + "\n")
    return step.get("exit", 0)


if __name__ == "__main__":
    sys.exit(main())
