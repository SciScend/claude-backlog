# Review of the engine

The queue, git, budgets, the contract, processes and the API of claude-backlog and
claude-nightshift, as they were at commit `99179d9`. This is the first of three reviews;
the second is the code of the UI, the third the documents and one common list. Nothing was
changed: each finding is meant to become a task of its own.

## Summary

| Severity | Findings | |
|---|---|---|
| critical | 3 | E1 to E3 |
| high | 9 | E4 to E12 |
| medium | 17 | E13 to E29 |
| low | 6 | E30 to E35 |

34 are confirmed: a script or test shows them. One is plausible (E12: it needs a KDE
desktop).

The five that matter most:

1. **E3**: when git refuses the commit of what an attempt left (a signed commit without the
   key, a stale lock), the task is shown as done without a word, and Archive deletes the
   work.
2. **E1**: the API's `delete` on a running task deletes its worktree first and only then
   answers that a running task cannot be deleted.
3. **E2**: a second `claude-backlog serve` puts the running tasks of the first one back in
   the queue, and can start them again in the same worktree.
4. **E9**: one short outage of the Anthropic API sends every task of the queue to
   "Needs attention", one after another.
5. **E4**: a byte that is not UTF-8 ends nightshift but not the agent, which goes on
   without any limit, next to the attempt that comes after it.

What they have in common: the paths where all goes well are solid and well tested. The
problems are where something fails halfway (git, SQLite, the network, a process), and where
an action of mine meets a task that is just starting or stopping.

## How to run the reproductions

The findings E1 to E12 have a test each. It states what happens **now**, so a test that
passes confirms the finding; the fix turns the assertion around. Put the block below and the
tests in one file in `tests/` (not to be committed) and run it with `uv run pytest -q`. They
use the fakes of the test suite; `play` runs the real nightshift with a stand-in for `claude`
and fixed usage figures, in a home folder of its own.

```python
import json, os, subprocess, sys, time
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from claude_backlog import db, gitops, paths, presence, settings, tasks
from claude_backlog.runner import Runner
from claude_backlog.server import Service, create_app
from conftest import git


class NoInhibitor:
    available = True
    def start(self, why): return True
    def stop(self): pass


class NoUsage:
    read_at = 0
    def get(self, force=False): return {"usage": None, "error": None, "read_at": 0}
    def expire(self): pass


@pytest.fixture
def board(backlog_home):
    r = Runner(inhibitor=NoInhibitor(), notifier=lambda title, body: None)
    service = Service(runner_=r, usage=NoUsage(), port=8765)
    with TestClient(create_app(service), base_url="http://127.0.0.1:8765") as client:
        client.runner, client.service = r, service
        yield client
    r.stop(now=True); r.wait(5); service.close()


def act(board, task, action):
    return board.post(f"/api/tasks/{task['id']}/action", json={"action": action})


def until(condition, seconds=15):
    end = time.time() + seconds
    while time.time() < end and not condition():
        time.sleep(0.05)
    return condition()


def run(board):
    assert board.runner.start("run-now")
    board.runner.wait(30)
    assert board.runner.state == "idle"


def play(tmp_path, agent, wait=8):
    """The real nightshift with ``agent`` (Python) in the place of claude: its exit code
    (None: it still runs after ``wait`` seconds) and whether the agent still runs."""
    exe = tmp_path / "bin" / "claude"
    exe.parent.mkdir()
    exe.write_text(f"#!{sys.executable}\nimport json, os, subprocess, sys, time\n"
                   f"open({str(tmp_path / 'pid')!r}, 'w').write(str(os.getpid()))\n"
                   "say = lambda **event: print(json.dumps(event), flush=True)\n"
                   "say(type='system', subtype='init', session_id='s1')\n" + agent)
    exe.chmod(0o755)
    drive = ("import sys, time\nfrom claude_nightshift import cli, usage\n"
             "now = time.time()\nfigures = usage.Usage(20.0, now + 86400, 10.0, now + 9000)\n"
             "usage.fetch_usage_native = lambda *a, **k: figures\n"
             "usage.fetch_usage_cclimits = lambda *a, **k: None\n"
             "sys.exit(cli.main(sys.argv[1:]))\n")
    (tmp_path / "prompt.md").write_text("x")
    env = dict(os.environ, HOME=str(tmp_path), PATH=f"{exe.parent}:/usr/bin:/bin",
               NIGHTSHIFT_LEDGER_PATH=str(tmp_path / "ledger.json"),
               NIGHTSHIFT_STATE_PATH=str(tmp_path / "state.json"))
    proc = subprocess.Popen(
        [sys.executable, "-c", drive, "-f", str(tmp_path / "prompt.md"), "-t", "100",
         "--run-id", "r", "--hard-stop", "--window-threshold", "80", "-w", "6",
         "--log-file", str(tmp_path / "log")], env=env, cwd=tmp_path, start_new_session=True)
    try:
        code = proc.wait(wait)
    except subprocess.TimeoutExpired:
        code = None
    try:
        stat = Path("/proc", (tmp_path / "pid").read_text(), "stat").read_text()
        agent_runs = stat.rsplit(")", 1)[1].split()[0] != "Z"
    except OSError:
        agent_runs = False
    if code is None:
        proc.terminate(); proc.wait(20)
    if agent_runs:
        os.kill(int((tmp_path / "pid").read_text()), 9)
    return code, agent_runs
```

## Findings: critical

### E1. Deleting a running task through the API destroys its worktree, then refuses

- **Severity**: critical. **Status**: confirmed.
- **Where**: `src/claude_backlog/server.py:857` (`archive` has the check, line 841);
  `src/claude_backlog/gitops.py:360` (`git worktree remove --force`).
- **How to see it**: the action `delete` removes the worktree first; that the task runs is
  only checked afterwards, in `tasks.delete`. The answer is 400 "the task is running; stop it
  first", but the folder in which the agent works is gone, with everything that was not
  committed, and the attempt ends in "internal error". The page does not offer Delete on a
  running task, but it decides that from what it last read: a task that started a moment ago,
  a selection of several tasks in the List, or a second open page gets there. It should
  refuse and change nothing.

```python
def test_e1(board, conn, repo, plan):
    t = tasks.create(conn, "x", repo)
    plan({"write": {"half.txt": "an hour of work"}, "sleep": True, "sleep_seconds": 6, "exit": 0})
    board.runner.start("run-now")
    worktree = paths.worktree_dir(t["id"])
    assert until((worktree / "half.txt").exists)
    assert act(board, t, "delete").status_code == 400
    assert not worktree.exists()
```

- **Suggested fix**: check the status before anything is removed, and do check and change
  under one lock with the runner (see E18). Test: the one above, with the file still there.
- **Size of the fix**: small.

### E2. A second `claude-backlog serve` takes the running tasks of the first one

- **Severity**: critical. **Status**: confirmed.
- **Where**: `src/claude_backlog/server.py:1323` (`recover` runs before the ports are opened
  in line 1349), `src/claude_backlog/runner.py:286`.
- **How to see it**: `recover` takes every `running` task for one whose service died. Nothing
  says that another service lives with the same data folder.
  - The same port (a second start in a terminal while the systemd service runs): the new one
    ends with "address already in use", but the task that runs in the first one is `queued`
    by then and its attempt is closed as interrupted. The board shows it as waiting while it
    works; Pause does not find it as running, and an edit, Archive or Delete is let through.
  - Another port (`serve --port N` is documented): the second one stays, and its Run now, or
    its own away detection, starts the same task again. Two agents then work in one worktree
    and spend twice.

  A second service should refuse to start, and change nothing.

```python
def test_e2(conn, repo, plan, calls):
    settings.update(conn, {"away_enabled": False})
    t = tasks.create(conn, "x", repo)
    step = {"sleep": True, "sleep_seconds": 12, "exit": 0, "summary": True}
    plan(step, step)
    env = dict(os.environ, CLAUDE_BACKLOG_CLAUDE=f"{sys.executable} -c pass")
    started = []

    def serve(port):
        started.append(subprocess.Popen([sys.executable, "-m", "claude_backlog", "serve",
                                         "--port", str(port)], env=env))
        return started[-1]

    def run_now(port):
        return subprocess.run(["curl", "-sf", "-H", "Content-Type: application/json", "-d", "{}",
                               f"http://127.0.0.1:{port}/api/run"]).returncode == 0

    try:
        serve(18771)
        assert until(lambda: run_now(18771))
        assert until(lambda: tasks.get(conn, t["id"])["status"] == "running")
        assert serve(18771).wait(15) != 0
        assert tasks.get(conn, t["id"])["status"] == "queued"  # but it runs
        serve(18781)
        assert until(lambda: run_now(18781)) and until(lambda: len(calls()) == 2)
        assert calls()[0]["cwd"] == calls()[1]["cwd"]
        assert started[0].poll() is None
    finally:
        for proc in started:
            if proc.poll() is None:
                proc.terminate(); proc.wait(20)
```

- **Suggested fix**: hold an exclusive `flock` on a file in the data folder for the life of
  the service, taken before `recover`; without it, say which service runs and exit. Test:
  a second `serve` exits and the task stays `running`.
- **Size of the fix**: small.

### E3. When the leftover commit fails, the task is done without a word and Archive deletes the work

- **Severity**: critical. **Status**: confirmed.
- **Where**: `src/claude_backlog/runner.py:1158` (only a line in the service's log),
  `src/claude_backlog/gitops.py:86` and `:298` (`is_dirty` takes an error of git for "clean"),
  `src/claude_backlog/server.py:840` (Archive).
- **How to see it**: the commit of what an attempt left can fail: `commit.gpgsign` with a key
  that asks for a passphrase, a stale `index.lock` of a killed git, a file that cannot be
  read. The task is still `done`, its note is empty, and the board shows no commits and
  nothing to merge. Archive then removes the worktree with `--force`; the files are not on
  the branch, so they are gone. It should need attention, say why, and keep the worktree.

```python
def test_e3(board, conn, repo, plan):
    git(repo, "config", "commit.gpgsign", "true")
    git(repo, "config", "gpg.program", "/bin/false")
    t = tasks.create(conn, "x", repo)
    plan({"write": {"left.txt": "work"}, "exit": 0, "summary": True})
    run(board)
    t = tasks.get(conn, t["id"])
    assert (t["status"], t["note"]) == ("done", None)
    assert act(board, t, "archive").status_code == 200
    assert not paths.worktree_dir(t["id"]).exists()
    assert "left.txt" not in git(repo, "ls-tree", "-r", "--name-only", t["branch"])
```

- **Suggested fix**: turn the error into the task's note and `attention`; let `is_dirty`
  raise when git fails; let Archive and Delete look at `git status` first and refuse (or ask)
  while there is uncommitted work. The commit is backlog's own, so it can also turn signing
  off (`-c commit.gpgsign=false`). Test: as above, expecting `attention` and the file.
- **Size of the fix**: medium.

## Findings: high

### E4. A byte that is not UTF-8 ends nightshift, and the agent works on without limits

- **Severity**: high. **Status**: confirmed, with a stand-in for the agent. The real CLI may
  end by itself at its next line of output, because nobody reads it any more; until then it
  works on.
- **Where**: `nightshift/src/claude_nightshift/session.py:294` (`text=True` without `errors`,
  stderr in the same pipe) and `:313` (no clean-up when the loop raises).
- **How to see it**: one line of stderr in another encoding raises `UnicodeDecodeError`; half
  an emoji in the text of the agent (`"\ud83d"` in its JSON, from a text that was cut)
  raises `UnicodeEncodeError` when it is printed. nightshift ends with exit 1. The agent has
  a session of its own and is not stopped: no ceiling, no budget, no watcher. The task needs
  attention; Run again starts a second agent in the same worktree. The same happens when
  nightshift is killed (out of memory). The text should be read with replacements, and the
  agent must not outlive nightshift.

```python
@pytest.mark.parametrize("line", [
    r"sys.stderr.buffer.write(b'caf\xe9\n'); sys.stderr.flush()",
    r"say(type='assistant', message={'content': [{'type': 'text', 'text': 'cut \ud83d'}]})"])
def test_e4(tmp_path, line):
    assert play(tmp_path, line + "\ntime.sleep(20)\n") == (1, True)
```

- **Suggested fix**: `encoding="utf-8", errors="replace"` for the pipe and for nightshift's
  own output; a `try/finally` in `run_session` that terminates the process group. For a
  killed nightshift, `prctl(PR_SET_PDEATHSIG)` in the child on Linux, or let backlog note the
  agent's process group and stop it after an exit it did not expect. Test: the two lines
  above must give exit 0.
- **Size of the fix**: small; medium with the killed nightshift.

### E5. Changing the base branch after "Run again" merges other work into it

- **Severity**: high. **Status**: confirmed.
- **Where**: `src/claude_backlog/tasks.py:404` (fixed only while `attempts` is not 0),
  `src/claude_backlog/tasks.py:509` (Run again sets it to 0),
  `src/claude_backlog/runner.py:1232` (the old `base_commit` stays).
- **How to see it**: a task from `main` ran; Run again, then change its base branch to
  `release`. The change is accepted, but the branch still starts from `main`. The board
  offers "Merge into release" and shows only the task's own commits; the merge also brings
  everything that `main` had and `release` had not. The field should be fixed as long as the
  task has a branch, or the branch should start anew.

```python
def test_e5(board, conn, repo, plan):
    git(repo, "branch", "release")
    (repo / "unreleased.txt").write_text("not for the release\n")
    git(repo, "add", "."); git(repo, "commit", "-qm", "unreleased")
    t = tasks.create(conn, "x", repo)
    done = {"commit": True, "exit": 0, "summary": True}
    plan(done, done)
    run(board)
    act(board, t, "queue")
    answer = board.patch(f"/api/tasks/{t['id']}", json={"base_branch": "release"})
    assert answer.status_code == 200
    run(board)
    git(repo, "checkout", "-q", "release")
    shown = [c["subject"] for c in board.get(f"/api/tasks/{t['id']}").json()["commits"]]
    assert "unreleased" not in shown
    assert act(board, t, "merge").status_code == 200
    assert (repo / "unreleased.txt").exists()
```

- **Suggested fix**: let `tasks.update` look at `branch` (or `base_commit`) instead of
  `attempts`. "Delete the branch" already clears them, so it stays the way to begin anew.
  Test: the change is refused while the task has a branch, for all three fields.
- **Size of the fix**: small (together with E6).

### E6. A project changed after a pause: the task still works in the old repository

- **Severity**: high. **Status**: confirmed.
- **Where**: `src/claude_backlog/tasks.py:404`, `src/claude_backlog/runner.py:1238`.
- **How to see it**: an attempt that ends in a pause, Stop now or a usage limit does not
  count, so `attempts` is still 0 although the task has a branch and a worktree. Changing
  the folder is then accepted, but `branch`, `worktree` and `base_commit` stay. The next
  attempt works in the worktree of the old repository, while the board looks for the branch
  in the new one: done, no commits, nothing to merge.

```python
def test_e6(board, conn, repo, plan, tmp_path):
    other = tmp_path / "other"
    subprocess.run(["git", "init", "-q", "-b", "main", str(other)], check=True)
    git(other, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q",
        "--allow-empty", "-m", "first")
    t = tasks.create(conn, "x", repo)
    plan({"commit": True, "sleep": True, "sleep_seconds": 6},
         {"write": {"second.txt": "2"}, "exit": 0, "summary": True})
    board.runner.start("run-now")
    assert until(lambda: tasks.get(conn, t["id"])["status"] == "running")
    time.sleep(1)
    act(board, t, "pause")
    board.runner.wait(20)
    answer = board.patch(f"/api/tasks/{t['id']}", json={"project_dir": str(other)})
    assert answer.status_code == 200
    act(board, t, "queue")
    run(board)
    shown = board.get(f"/api/tasks/{t['id']}").json()
    assert shown["task"]["status"] == "done"
    assert shown["commits"] == [] and shown["merge"] is None
    assert git(repo, "log", "--oneline", f"main..backlog/{t['id']}")  # the work is here
```

- **Suggested fix**: as for E5. Test: the same steps, and the change is refused.
- **Size of the fix**: small.

### E7. A task stopped in the middle of a merge commits the conflict markers as a finished merge

- **Severity**: high. **Status**: confirmed.
- **Where**: `src/claude_backlog/gitops.py:300` and `:312` (`git add -A`, then `commit
  --no-verify`, without a look at `MERGE_HEAD` or unmerged files).
- **How to see it**: "Update with Claude" merges the base branch into the task's branch. When
  it is paused, or hits a limit, while conflicts are open, the leftover commit adds all files
  and so makes a merge commit whose files contain `<<<<<<<`. For git the merge is done: the
  board says that there is no conflict any more and offers the merge, and git shows the next
  attempt no conflicts either. The same goes for a rebase or a cherry-pick.

```python
def test_e7(board, conn, repo, plan):
    (repo / "a.txt").write_text("base\n")
    git(repo, "add", "."); git(repo, "commit", "-qm", "a")
    t = tasks.create(conn, "x", repo)
    plan({"write": {"a.txt": "task\n"}, "exit": 0, "summary": True})
    run(board)
    (repo / "a.txt").write_text("main\n")
    git(repo, "commit", "-qam", "main side")
    update = act(board, t, "resolve").json()["task"]
    plan({"sleep": True, "sleep_seconds": 6, "exit": 130})
    board.runner.start("run-now")
    assert until(lambda: tasks.get(conn, update["id"])["status"] == "running")
    time.sleep(0.5)
    subprocess.run(["git", "merge", "main"], cwd=paths.worktree_dir(update["id"]))
    act(board, update, "pause")
    board.runner.wait(20)
    branch = tasks.get(conn, update["id"])["branch"]
    assert "<<<<<<<" in git(repo, "show", f"{branch}:a.txt")
    assert gitops.merge_conflicts(repo, "main", branch) == []
    assert gitops.is_ancestor(repo, "main", branch)
```

- **Suggested fix**: when `operation_in_progress` says that something is unfinished or a file
  is unmerged, commit nothing and say so in the note; the worktree stays for the next
  attempt. Test: `MERGE_HEAD` is still there after the pause.
- **Size of the fix**: small.

### E8. After an update of the command line, the running service hangs for good

- **Severity**: high. **Status**: confirmed.
- **Where**: `src/claude_backlog/runner.py:967` and `:734` (`db.connect` outside the `try`),
  `src/claude_backlog/db.py:386`.
- **How to see it**: a newer version of the program migrates the database as soon as any
  command opens it, while the service of the old version still runs. Every new connection of
  the service then raises. In the worker of an attempt the exception ends the thread without
  a word to the loop: the slot stays taken, the queue waits for ever, and Stop now ends in
  the state "stopping" that never ends. In the loop itself the state stays "running" with no
  thread behind it. It should end the run with a note that the service has to be restarted.

```python
def test_e8(board, conn, plain_dir):
    tasks.create(conn, "x", plain_dir)
    conn.execute("UPDATE meta SET schema_version = schema_version + 1")
    try:
        assert board.runner.start("run-now")
        assert until(lambda: not board.runner._thread.is_alive())
        assert board.runner.state == "running"
    finally:
        conn.execute("UPDATE meta SET schema_version = schema_version - 1")
        board.runner.state = "idle"
```

- **Suggested fix**: open the connection inside the `try` in both places, always put an
  `Attempt` in the queue of finished ones and always set the state back. Test: the one above
  with the state `idle` and a reason in `last_stop`; the same with the schema raised while a
  task runs and a second one waits.
- **Size of the fix**: small.

### E9. A short outage of the API empties the queue into "Needs attention"

- **Severity**: high. **Status**: confirmed, with a stand-in for the agent that ends as
  Claude Code does after its own retries (`is_error`, `api_error_status` 529 or 500).
- **Where**: `nightshift/src/claude_nightshift/session.py:31` (`TRANSIENT_PATTERNS` has 502
  and 503, but not 500, 529 and "overloaded") and `:442`.
- **How to see it**: the session counts as `failed`, nightshift ends with exit 1 after 0.3
  seconds without a retry, backlog gives the task to me and starts the next one, which ends
  the same way. Four queued tasks were all in "Needs attention" after 0.8 seconds, so an
  outage of a few minutes in the night costs the whole night. It should wait and go on with
  the same session, as for 502 and 503.

```python
@pytest.mark.parametrize("status, error", [(529, "overloaded_error"), (500, "api_error")])
def test_e9(tmp_path, status, error):
    agent = (f"say(type='result', subtype='success', is_error=True, session_id='s1',\n"
             f"    api_error_status={status}, result='API Error: {status} {error}')\n"
             "sys.exit(1)\n")
    assert play(tmp_path, agent) == (1, False)
```

- **Suggested fix**: in `classify`, take every `api_error_status` from 500 on as `transient`,
  before any matching of text, and give these waits a patience by the clock (an hour, as for
  the usage endpoint) instead of 10 retries. Test: `classify` for 500, 502, 503 and 529.
- **Size of the fix**: small.

### E10. The phone port does not check the Host, so another web site can read the board

- **Severity**: high. **Status**: confirmed on the level of requests; not played with a real
  browser and DNS.
- **Where**: `src/claude_backlog/server.py:1232` to `1242`.
- **How to see it**: the local port refuses a foreign `Host`; the phone port trusts the
  header `Tailscale-User-Login` alone. That header is only safe when nobody but `tailscale
  serve` can reach the port, and a web page can: its name is made to point to 127.0.0.1 (DNS
  rebinding), after which `http://evil.example:8766` is its own origin and it may send any
  header. It needs my Tailscale login, which is an email address. It can then read the
  tasks, prompts, logs, diffs and folders. Changes are refused, because the browser sends an
  `Origin` with `http`. Browsers begin to ask before a public page may reach this computer,
  but not all do.

```python
def test_e10(board, conn):
    settings.update(conn, {"tailscale_login": "me@example.com"})
    evil = TestClient(board.app, base_url="http://evil.example:8766")
    login = {"Tailscale-User-Login": "me@example.com"}
    assert evil.get("/api/state", headers=login).status_code == 200
```

- **Suggested fix**: on the phone port accept only a `Host` that ends in `.ts.net` (or the
  name that `tailscale serve status` gives), also without an `Origin`. Test: the request
  above gives 403.
- **Size of the fix**: small.

### E11. The model of the settings, which is Claude's, is given to Codex too

- **Severity**: high for who uses both agents. **Status**: confirmed.
- **Where**: `src/claude_backlog/runner.py:1067` and `:1103`.
- **How to see it**: the board's Settings offer one model, from the list of the default
  agent. With `opus` there, a task for Codex without a model of its own is started with
  `--agent codex -m opus`. An "either" task offers Claude's list, so with `sonnet` it goes
  to Codex with `-m sonnet` when it changes over. Codex does not know these names, so the
  attempt fails and the task needs attention. It should start with Codex's default.

```python
def test_e11(board, conn, plain_dir, plan, calls, monkeypatch):
    monkeypatch.setenv("FAKE_NS_CODEX", "1")
    settings.update(conn, {"model": "opus"})
    tasks.create(conn, "a", plain_dir, agent="codex")
    tasks.create(conn, "b", plain_dir, agent="either", model="sonnet")
    done = {"exit": 0, "summary": True}
    plan(done, {"exit": 7}, done)
    run(board)
    given = [(c["args"][c["args"].index("--agent") + 1], c["args"][c["args"].index("-m") + 1])
             for c in calls()]
    assert given == [("codex", "opus"), ("claude", "sonnet"), ("codex", "sonnet")]
```

- **Suggested fix**: pass a model only to the agent whose list has it (`catalog.py` knows
  both), else leave `-m` out and say so in the attempt's note. Test: the calls above without
  `-m` for Codex.
- **Size of the fix**: small.

### E12. On KDE the queue starts about a second after the screen is locked

- **Severity**: high on KDE Plasma. **Status**: plausible. Read in the source of KDE
  (kscreenlocker): `Interface::GetActiveTime` returns `KSldApp::activeTime`, which is
  `m_lockedTimer.elapsed()`, in milliseconds. There is no KDE here; on one, the call below
  after a minute with the locked screen would confirm it.
- **Where**: `src/claude_backlog/presence.py:59` to `69`, and the detector
  `org.freedesktop.ScreenSaver` (the design's table in section 4 names it for KDE).
- **How to see it**: `gdbus call --session --dest org.freedesktop.ScreenSaver --object-path
  /org/freedesktop/ScreenSaver --method org.freedesktop.ScreenSaver.GetActiveTime`. The
  figure is taken for seconds, so "away for 15 minutes" is reached after 0.9 seconds: a look
  away with the screen locked starts the queue and spends usage. The test shows what the
  board makes of the answer of KDE after 15 minutes.

```python
def test_e12(monkeypatch):
    monkeypatch.setattr(presence.shutil, "which", lambda name: name)
    monkeypatch.setattr(presence, "_run", lambda cmd: "(uint32 900000,)")
    kde = [d for d in presence.DETECTORS if d.name == "freedesktop screensaver"][0]
    assert kde.away_seconds() == 900000  # 10 days, not 15 minutes
```

- **Suggested fix**: use this interface only to learn whether the screen is locked
  (`GetActive`) and count the time in the board, as `LogindDetector` does. Test: a detector
  with an answer in milliseconds is not away before the delay.
- **Size of the fix**: small.

## Findings: medium

### E13. A process of the agent that keeps the output open keeps a finished task running

- **Severity**: medium. **Status**: confirmed.
- **Where**: `nightshift/src/claude_nightshift/session.py:313` (reads until the pipe closes),
  `nightshift/src/claude_nightshift/control.py:102` (does nothing when the agent itself has
  ended).
- **How to see it**: with `play` above and the agent `subprocess.Popen(["sleep", "25"]);
  say(type="result", subtype="success", session_id="s1")`, nightshift logs "session ended:
  success" and then waits for `sleep`. A server or a watcher that inherited the output never
  ends, so the task never does: the queue stands still until I press Stop now, and the
  finished task goes back to the queue.
- **Suggested fix**: after the `result` event, or once the agent has ended, wait a few
  seconds for the rest of the output and then end the process group. Test: the agent above,
  exit 0 within the grace time.
- **Size of the fix**: medium.

### E14. A wait at a ceiling gets longer by the time the computer slept

- **Severity**: medium. **Status**: confirmed.
- **Where**: `nightshift/src/claude_nightshift/runner.py:142` to `157`.
- **How to see it**: the wait is cut into pieces of 30 seconds that are counted, not compared
  with the clock. A wait of 4 hours with a suspend of 3 hours in it (played with a false
  clock) took 7 hours, so the window that opened meanwhile goes unused. A single
  `interruptible_sleep` does look at the clock.
- **Suggested fix**: compute the end once and loop until the clock has passed it. Test: the
  false clock of the test suite, with a jump during the wait.
- **Size of the fix**: small.

### E15. The weekly limit of one model is taken for a 5-hour limit, again and again

- **Severity**: medium. **Status**: confirmed, with played sessions and a false clock.
- **Where**: `nightshift/src/claude_nightshift/runner.py:401` (`resolve_wait_target` returns
  the 5-hour reset whatever limit was hit), `session.py:173` (`rateLimitType` is only read
  for `five_hour`).
- **How to see it**: the week stands at 40%, but the limit of Opus is reached for three more
  days. nightshift waits for the next 5-hour reset, starts a session that is refused at
  once, and so on: 16 sessions in 72.5 hours, counted as one window, so `-w` does not end it
  either. With one parallel task the whole queue waits three days, although a task with
  another model could work.
- **Suggested fix**: read type and reset time of the refused limit; when it is a weekly one,
  end the attempt with a rest until then (exit 7 with `retry_at` does that already). Test: a
  rejected event of the type `seven_day_opus` gives one session, not many.
- **Size of the fix**: medium.

### E16. Changing the default agent gives a running task the limits of the other one

- **Severity**: medium. **Status**: confirmed.
- **Where**: `src/claude_backlog/server.py:758` (`_rewrite_limits` does not pass the agent),
  `src/claude_backlog/runner.py:1402`.
- **How to see it**: the default agent is Codex and a task without an agent of its own runs.
  Setting the default to Claude writes its `limits.json` again, with `keep: auto` (Claude's
  daily plan) in the place of `reserve: 50`. The Codex session then stops, or goes on, by
  the rule of the wrong pool.
- **Suggested fix**: use `current_agent` of a running task. Test: `limits.json` keeps
  `reserve` after the change.
- **Size of the fix**: small.

### E17. Migrations by script are not atomic: cut short, or run twice, they block the start

- **Severity**: medium. **Status**: confirmed.
- **Where**: `src/claude_backlog/db.py:395` (`executescript` commits first, so `with conn`
  protects nothing); `_migrate_once` above it is right.
- **How to see it**: (1) a process that dies between two statements of a migration leaves the
  first column behind; from then on every start ends with "duplicate column name", and only
  SQL by hand helps. (2) After an update the service, a command and a skill open the old
  database at the same moment: of 24 processes, 4 at a time on a database of schema 8, 18
  failed that way. The database itself was right afterwards.
- **Suggested fix**: run every migration through `_migrate_once`, with the statements of a
  script executed one by one in its transaction. Test: four processes open one old database,
  and none fails.
- **Size of the fix**: small.

### E18. Hold, Archive and Delete come too late while a task's worktree is being made

- **Severity**: medium. **Status**: confirmed.
- **Where**: `src/claude_backlog/runner.py:1044` to `1085` (the task is `queued` until the
  worktree stands), `src/claude_backlog/server.py:840` and `:857`.
- **How to see it**: in a large repository, or with a slow `post-checkout` hook (3 seconds
  here), press Hold on the task that is just starting. The answer is 200 and the card moves,
  but the task runs all the same and ends as done. Archive: the same. Delete: 200, then an
  internal error in the attempt, and a worktree and a branch without a task stay behind.
- **Suggested fix**: a status of its own from the moment the task is picked, or let these
  actions ask the runner for its slots under its lock and stop the start. Test: a slow hook
  and each of the three actions.
- **Size of the fix**: medium.

### E19. Run now says "started" while an away run is stopping, and nothing runs

- **Severity**: medium. **Status**: confirmed.
- **Where**: `src/claude_backlog/runner.py:386` to `393`.
- **How to see it**: I come back, the run that began while I was away is stopping, and I
  press Run now in the header. `start` sees only that the run was an away run: it takes it
  over and answers `started: true`, but the state is `stopping`. The queue then ends with
  "you came back" and the task is queued. Run now on one task handles this case.
- **Suggested fix**: in `start`, look at the state: when it is stopping, remember the wish
  and start again after the end, or answer false with the reason. Test: Run now between
  `stop(cause="back")` and the end.
- **Size of the fix**: small.

### E20. After "Stop after this task", coming back no longer stops an away run

- **Severity**: medium. **Status**: confirmed.
- **Where**: `src/claude_backlog/presence.py:171` (only when the state is `running`).
- **How to see it**: the queue runs because I am away; I press "Stop after this task" on the
  phone, then come back. With "stop now" as the setting for coming back, the task goes on
  until it is done, for hours perhaps. Without the button it would have been stopped, so
  asking for less gives more.
- **Suggested fix**: let the watcher also act on `stopping` with the mode `after`, and never
  soften "now". Test: the steps above with a detector of the test suite.
- **Size of the fix**: small.

### E21. Archiving an unfinished task starts the task that waits for it

- **Severity**: medium. **Status**: confirmed.
- **Where**: `src/claude_backlog/tasks.py:70` and `:229` (`FINISHED` includes `archived`).
- **How to see it**: B starts after A; A fails and needs attention; I archive A, because I
  give it up. B starts at once, from A's unfinished branch. Design, section 6: B waits until
  A is done, or archived after it was done.
- **Suggested fix**: count an archived task as finished only when its last attempt was
  `done`; show B as waiting for a task that will not come. Test: archive from `attention`
  and from `done`.
- **Size of the fix**: small.

### E22. Work on a detached HEAD, or on another branch, is not on the task's branch and nobody says so

- **Severity**: medium. **Status**: confirmed.
- **Where**: `src/claude_backlog/runner.py:1144` to `1157`; `gitops.commit_all` commits on
  whatever is checked out.
- **How to see it**: the agent runs `git checkout --detach` (for a bisect, say) or makes a
  branch of its own, and goes on there. The leftover commit lands there too. The task is
  done, without a note, with 0 commits; after Archive no branch holds the detached commit.
- **Suggested fix**: compare the worktree's branch with the task's before the commit; when it
  differs, say so in the note, set `attention`, and for a detached HEAD keep the commit with
  a branch `backlog/<id>-detached`. Test: a plan that detaches and writes a file.
- **Size of the fix**: small.

### E23. Archive deletes the files that the note calls "still in the worktree"

- **Severity**: medium. **Status**: confirmed.
- **Where**: `src/claude_backlog/server.py:840`, `src/claude_backlog/gitops.py:282`.
- **How to see it**: a new file under a folder named `temp` or `tmp`, or above 5 MB, is left
  out of the commit (decided, and mostly right). In a project whose source has such a folder
  this is real work. The note says that the files are not committed, but Archive removes the
  worktree and them without a question.
- **Suggested fix**: let the answer of Archive list the uncommitted files, and ask for a
  confirmation when there are any (with E3). Test: a new `temp/model.py`, then Archive.
- **Size of the fix**: small.

### E24. A merge that runs into the time limit says "nothing changed" but leaves staged changes

- **Severity**: medium. **Status**: confirmed.
- **Where**: `src/claude_backlog/gitops.py:422` to `430`.
- **How to see it**: a `pre-merge-commit` hook that takes longer than the 600 seconds (the
  test used a shorter limit). git is killed after the files were merged and before
  `MERGE_HEAD` was written, so there is "no merge" to abort. The board says "The merge
  failed and was undone; nothing changed", but in my checkout all changes of the task are
  staged. My next commit there takes them in as an ordinary change.
- **Suggested fix**: afterwards compare HEAD, index and files with the state before (the
  checkout had no tracked changes, so `git reset --merge <old HEAD>` is safe) and say what
  is true. Also stop the process group, since the hook runs on. Test: a hook that sleeps.
- **Size of the fix**: small.

### E25. Two tasks that change the same file with a non-ASCII name are not seen as overlapping

- **Severity**: medium. **Status**: confirmed.
- **Where**: `src/claude_backlog/gitops.py:231` and `:339` (without `-z`), against `:237`.
- **How to see it**: with git's default `core.quotePath`, `git diff --name-only` prints a
  Cyrillic or accented name in quotes with octal codes, while `ls-tree -z` gives it as it
  is. The names never match, so the hint about overlapping tasks is missing and two such
  tasks run side by side. The list of changed files shows the codes too.
- **Suggested fix**: `-z` in both calls. Test: a file with a non-ASCII name and
  `GIT_CONFIG_GLOBAL=/dev/null`.
- **Size of the fix**: small.

### E26. A prompt above 128 KB cannot start

- **Severity**: medium. **Status**: confirmed.
- **Where**: `nightshift/src/claude_nightshift/agents.py:57` and `:115`, `session.py:304`.
- **How to see it**: the prompt is one argument of the command, and Linux allows 128 KB for
  one. A task with a long log or a data sample in its text ends with a traceback ("Argument
  list too long", exit 1) and needs attention with a note that does not help. Design,
  section 15, has the prompt for Codex on stdin. As an argument it is also visible to every
  user of the computer in the list of processes.
- **Suggested fix**: give the prompt to both agents on stdin. Test: a prompt of 200 KB with
  the stand-in agent.
- **Size of the fix**: small.

### E27. The settings take a port on which the service cannot start

- **Severity**: medium. **Status**: confirmed.
- **Where**: `src/claude_backlog/settings.py:90` (no range), `src/claude_backlog/server.py:1349`.
- **How to see it**: `PUT /api/settings` with `{"port": 65535}` (the phone port is the next
  one) or `99999999` is answered with 200. The next start of the service ends with
  "OverflowError: bind(): port must be 0-65535", systemd tries again and again, and the page
  on which it could be corrected is gone.
- **Suggested fix**: accept 1024 to 65534. Test: both values give 400.
- **Size of the fix**: small.

### E28. One failed look at nightshift's version blocks the queue until the service restarts

- **Severity**: medium. **Status**: confirmed.
- **Where**: `src/claude_backlog/usage.py:40` (`functools.cache` keeps the `None` of a
  failure).
- **How to see it**: `--capabilities` is asked once. When that call fails or takes more than
  20 seconds (the service starts with the computer, while the disk is busy), the answer
  "claude-nightshift does not answer --capabilities, so it is older than this board" stays
  for the life of the service. Away runs do not start, and the board gives a wrong reason.
- **Suggested fix**: keep only an answer, and ask again after a failure. Test: a command that
  fails the first time and answers the second time.
- **Size of the fix**: small.

### E29. "Update with Claude" and "Combine with Claude" go to Codex when it is the default agent

- **Severity**: medium. **Status**: confirmed.
- **Where**: `src/claude_backlog/conflicts.py:323` (creates the task without an agent).
- **How to see it**: set the default agent to Codex and use "Update with Claude" on a done
  task: `tasks.agent_of` of the new task is `codex`, and it takes over the model of the
  first task, which may be Claude's (E11). Design, section 15: these tasks "keep using
  Claude".
- **Suggested fix**: `agent="claude"`, and the model of the first task only when Claude did
  it. Test: `follow_up` with `default_agent` set to `codex`.
- **Size of the fix**: small.

## Findings: low

### E30. A clock that was wrong once blocks the reading of the usage and the statistics

- **Severity**: low. **Status**: confirmed.
- **Where**: `nightshift/src/claude_nightshift/ledger.py:612` (`now - claimed_at < interval`);
  `src/claude_backlog/stats.py:111` (`KeyError` for a day after today).
- **How to see it**: a request is claimed while the clock is 3 days ahead; the clock is
  corrected. No run may ask the usage endpoint until those 3 days have passed (0 claims in
  the next 33 hours of the test). The figures of Claude's own stream still come in, so the
  ceilings work with fewer readings. In the same way an attempt that ended "in the future"
  makes the request for the statistics fail until that day has come.
- **Suggested fix**: ignore times in the future, here and in `last["at"]`, and count such an
  attempt for today. Test: a claim in the future does not count; statistics with an attempt
  of the day after tomorrow.
- **Size of the fix**: small.

### E31. A reading that is 6 points lower than the last one sets all task budgets to 0

- **Severity**: low. **Status**: confirmed on the level of the ledger; whether the sources
  ever differ that much was not seen.
- **Where**: `nightshift/src/claude_nightshift/ledger.py:272`.
- **How to see it**: readings of 40, 60, 54 and 60%, all with the same time of the reset. The
  task has spent 0, 20, 0 and 6: the drop counts as a new week although the reset time says
  otherwise, and the task may spend its budget a second time.
- **Suggested fix**: when both readings have a reset time and it is the same, it is the same
  week. Test: the four readings above end at 20.
- **Size of the fix**: small.

### E32. An error in the bookkeeping turns finished work into "internal error"

- **Severity**: low. **Status**: confirmed, with an injected "database or disk is full".
- **Where**: `src/claude_backlog/runner.py:970` to `977`.
- **How to see it**: the error comes after nightshift has ended with exit 0 and a summary.
  The task needs attention with "internal error: database or disk is full", and its attempt
  stays open (`ended_at` empty) until the service starts again, so the board counts it as
  running time.
- **Suggested fix**: close the attempt in the handler, with the exit code if there is one,
  and say in the note whether `SUMMARY.md` exists. Test: an error injected in
  `steps.record`.
- **Size of the fix**: small.

### E33. What the agent started in the background lives on after the task

- **Severity**: low. **Status**: confirmed.
- **Where**: `nightshift/src/claude_nightshift/session.py:378` to `385`.
- **How to see it**: the agent starts a process that does not hold its output (a development
  server) and ends normally. nightshift ends with exit 0 and the process stays, with its
  port and its memory, until the service stops. After a night of tasks these add up, and a
  later task finds the port taken.
- **Suggested fix**: end the process group after the session, also on success. Test: the
  stand-in agent with a child whose output goes to `/dev/null`.
- **Size of the fix**: small (together with E13).

### E34. The unit file cuts PATH at a space and changes a percent sign in it

- **Severity**: low. **Status**: confirmed with `systemd-analyze verify`.
- **Where**: `src/claude_backlog/install.py:51` and `:54`.
- **How to see it**: with `/mnt/c/Program Files/x` in PATH (every WSL), systemd says "Invalid
  environment assignment, ignoring", and all folders after the space are missing for the
  service, so `claude` may not be found. `%` begins a specifier of systemd. A path to Python
  with a space breaks `ExecStart` the same way.
- **Suggested fix**: quote the values and double every `%`. Test: `unit_text` with both.
- **Size of the fix**: small.

### E35. Some guards can be taken out and no test notices

- **Severity**: low. **Status**: confirmed: each was removed in a copy of the repository, and
  all tests that could notice were run.
- **Where and how to see it**: these changes left the tests green:
  - the process group of an attempt is killed when it does not stop within the grace time
    (`runner.py:1303`), and that of the agent in nightshift (`control.py:105`);
  - a database of a newer schema is refused (`db.py:386`);
  - a running task cannot be archived (`server.py:841`);
  - one repository gets its worktrees one after another (`runner.py:1043`);
  - the ledger is locked between processes (`ledger.py:144`).

  Nor does any test reach the commit that fails at the end of an attempt (E3).
- **Suggested fix**: one test each, the first three together with E1, E8 and E4, whose
  causes lie in the same places.
- **Size of the fix**: medium.

## Decisions worth another look

These work as decided. They are listed because of what they mean together.

- **Everything on this computer may use the API.** The local port asks for no login, so
  another user of the computer, and also the agent that does a task, can change settings,
  merge a branch or start tasks. The agent has the user's rights anyway, but a text that
  misleads it needs only one `curl` to merge its own work. The database (mode 0644) and the
  data folder can be read by other users as well. Mode 0700 for the data folder and a token
  for changes, which the page gets from the service, would close both.
- **The weekly budget is no safety net while "use what I leave unused" is on** (section 14,
  items 15 and 16). Item 16 wants it to stop a task that goes round in circles, but with the
  default setting a task may go past it as long as the week has room below "keep for me".
  What does stop such a task is the number of 5-hour windows.
- **Nothing slows the queue down when tasks fail at once.** E9 is one cause; a missing login
  or a broken project hook are others, and each takes the whole queue to "Needs attention"
  within seconds. Two attempts in a row that fail within a minute could pause the queue as
  an unreadable usage does.

## What was checked

**Task states and the queue.** Read `runner.py`, `tasks.py`, `db.py`, `asking.py`,
`steps.py` and `conflicts.py` in full. Played with the fakes: start, stop, pause, resume and
Run now at every stage of an attempt, two services, "start after", errors at each step of an
attempt. Every old schema (1 to 25) was built and opened: all give the same tables as a new
database. Found right: the order of the queue, resting tasks, "either" tasks that change
their agent, the count of windows over several attempts, transactions around each change,
`recover` after a crash.

**Git.** Read `gitops.py` and `merging.py` in full, and played worktrees, leftover commits,
follow-ups and merges in real repositories. Found right: a tag with the name of the base
branch, a branch that moved after it was looked at, a dirty checkout, an unfinished merge in
the user's checkout, a repository without an identity. Submodules, LFS and bare repositories
were not covered.

**Usage and budgets.** Read all of nightshift except the list of options of `cli.py`. By
hand and in the code alike:

- the daily plan keeps 85.7, 71.4, 57.1, 42.9, 28.6, 14.3 and 10 percent on the seven days,
  and 0 in the last 10 hours;
- Codex, 50% kept, half the week left, 40% used of which 30 by tasks: 10 are mine, 25 stay
  kept, 15 are released, tasks stop at 73%. One day left, 70% used, 25 by tasks: 5 kept,
  tasks stop at 93%;
- 5-hour windows with the limit at 78%: from 10 to 60% is 64% of a window and counts; four
  times 0 to 20% counts once, at the fourth; 2.5 hours with little use counts; 10 minutes
  count a tenth.

The end of a wait for the daily plan was right in 20,000 random cases. All times are unix
times, so the change of the clock and the time zone reach only texts and "until HH:MM",
which were read, not played. Codex was reviewed by reading and with the tests' samples.

**The contract.** Compared what each side writes and reads. `limits.json` that is missing,
empty, cut short or not an object: the last good limits stay. A value of a wrong type raises
in nightshift, but backlog only writes numbers. Events that are cut, not UTF-8 or without
fields are skipped. The protocol number is checked before each start (E28 is about how). The
findings here are E11, E16 and E28.

**Processes.** Played signals, killed processes, children that stay and a suspend. A board
on a port of its own with 1080 requests and 90 event streams kept its memory (51 MB), and
its threads and open files levelled off; SIGTERM ended it in 0.2 seconds. Found right: the
inhibitor is released at the end of a run, and `KillMode=mixed` with 60 seconds leaves time
for the stop. The logs of attempts are never deleted, also not with the task. A full disk
was only played as an error of SQLite; a suspend only with a false clock; GNOME, KDE and
logind only by reading.

**Security.** Raw requests to a board of its own. The local port refuses a foreign `Host`, a
foreign or `null` `Origin`, and changes that are not JSON; paths out of the static folder
and in task ids give 404. The phone port refuses a missing or wrong login (E10 is the gap).
Text of tasks and agents: Markdown is rendered without HTML and without `javascript:` or
`data:` links; an image in a summary is loaded from its address, and the pages send no
Content-Security-Policy. No command goes through a shell; titles reach git only in the
message of a commit. NaN, negative and huge numbers are refused; a number as the title gives
500 instead of 400. Tokens do not appear in the logs that were made; prompts do.

**The tests.** Read the names of all tests, but only a part of their bodies. Then broke 18
guards one at a time in copies of the repository and ran the tests: E35 has those
that nobody noticed. Timing: up to ten test runs side by side on 14 cores made no test
fail that should pass, so the fixed waits (`sleep`, up to 1.2 seconds) in
`test_side_by_side.py`, `test_windows.py` and `test_runner.py` have room.

**Not covered**: the page's scripts and styles (next review), the real Claude and Codex, a
real phone and Tailscale, macOS and Windows.

**Result of the checks** at `99179d9`: `uv run pytest -q`: 1189 passed in 379 seconds, and
again at the end, in ten parts side by side: 1189 passed, the longest in 60 seconds.
`uv run ruff check src tests nightshift`: "All checks passed!". The 14 tests of this report
pass, so E1 to E11 are as described; for E12 that shows only what the board makes of the
answer.
