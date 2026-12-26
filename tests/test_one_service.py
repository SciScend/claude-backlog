"""One service for each data folder: the lock, the commands that find it, and who may
read the folder. The services here are real processes with the fake nightshift."""

import fcntl
import json
import os
import shutil
import socket
import stat
import subprocess
import sys
import threading
import time
import urllib.request

import pytest

from claude_backlog import cli, db, owner, paths, settings, tasks
from conftest import git


def free_port():
    """A port whose next one, for the phone, is free too."""
    while True:
        with socket.socket() as first, socket.socket() as second:
            first.bind(("127.0.0.1", 0))
            port = first.getsockname()[1]
            try:
                second.bind(("127.0.0.1", port + 1))
            except (OSError, OverflowError):
                continue
            return port


def until(condition, seconds=20):
    deadline = time.time() + seconds
    while not (found := condition()):
        assert time.time() < deadline, "timed out"
        time.sleep(0.05)
    return found


def post(port, path, data=None):
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}", data=json.dumps(data or {}).encode(),
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=10) as answer:
        return json.load(answer)


@pytest.fixture
def serve(tmp_path, conn):
    """Start ``claude-backlog serve``; with ``home`` on another data folder."""
    settings.update(conn, {"away_enabled": False})
    tools = tmp_path / "tools"  # git only: no notifications and nothing of the desktop
    tools.mkdir()
    (tools / "git").symlink_to(shutil.which("git"))
    started = []

    def start(port, home=None):
        env = dict(os.environ, PATH=str(tools),
                   CLAUDE_BACKLOG_CLAUDE=f"{sys.executable} -c pass")
        if home:
            env["CLAUDE_BACKLOG_HOME"] = str(home)
        log = tmp_path / f"serve-{len(started)}.log"
        with open(log, "w") as out:
            proc = subprocess.Popen(
                [sys.executable, "-m", "claude_backlog", "serve", "--port", str(port)],
                env=env, stdout=out, stderr=out)
        proc.log = log
        started.append(proc)
        return proc

    def ready(port, home=None):
        proc = start(port, home)

        def answers():
            assert proc.poll() is None, proc.log.read_text()
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=5).close()
            except OSError:
                return False
            return True

        until(answers)
        return proc

    start.ready = ready
    yield start
    for proc in started:
        if proc.poll() is None:
            proc.terminate()
            proc.wait(30)


def everything(conn):
    """What a service may not change behind the back of another one."""
    return [tuple(row) for table in ("tasks", "runs", "settings", "forecasts")
            for row in conn.execute(f"SELECT * FROM {table} ORDER BY 1")]


def test_the_start_records_the_commits_of_the_older_tasks(serve, conn, repo):
    task = tasks.create(conn, "x", repo)
    base = git(repo, "rev-parse", "main")
    git(repo, "branch", "b")
    tasks.set_status(conn, task["id"], "archived", branch="b", base_commit=base)
    service = serve.ready(free_port())
    now = tasks.get(conn, task["id"])
    assert (now["kept_base"], now["kept_tip"]) == (base, base)
    assert "the commits of 1 tasks are recorded, 1 of them now" in service.log.read_text()


def test_a_second_service_refuses_and_changes_nothing(serve, conn, repo, plan, calls):
    task = tasks.create(conn, "x", repo)
    step = {"sleep": True, "sleep_seconds": 30, "exit": 0, "summary": True}
    plan(step, step)
    port, other = free_port(), free_port()
    first = serve.ready(port)
    post(port, "/api/run")
    until(calls)
    before = everything(conn)
    assert tasks.get(conn, task["id"])["status"] == "running"

    for second in (serve(port), serve(other)):
        assert second.wait(20) == 1
        text = second.log.read_text()
        assert "already runs" in text and "Traceback" not in text
        assert f"process {first.pid}" in text and f"http://127.0.0.1:{port}/" in text
    assert everything(conn) == before
    assert first.poll() is None and len(calls()) == 1


def test_a_service_can_start_after_one_that_was_killed(serve, conn, plain_dir):
    task = tasks.create(conn, "x", plain_dir)
    port = free_port()
    first = serve.ready(port)
    assert owner.running() == {"pid": first.pid, "port": port}
    first.kill()
    first.wait(10)
    assert owner.running() is None
    tasks.set_status(conn, task["id"], "running")
    second = serve.ready(free_port())
    assert owner.running()["pid"] == second.pid
    assert tasks.get(conn, task["id"])["status"] == "queued"


def test_without_its_port_a_service_takes_nothing_over(serve, conn, plain_dir):
    """The port is taken by something else: the tasks stay as they were."""
    task = tasks.create(conn, "x", plain_dir)
    tasks.set_status(conn, task["id"], "running")
    port = free_port()
    with socket.socket() as taken:
        taken.bind(("127.0.0.1", port))
        taken.listen()
        assert serve(port).wait(20) != 0
    assert tasks.get(conn, task["id"])["status"] == "running"


def test_a_look_at_the_lock_does_not_keep_a_service_from_starting(backlog_home):
    owner.take().release()
    with open(backlog_home / owner.LOCK_FILE) as look:
        fcntl.flock(look, fcntl.LOCK_SH)
        threading.Timer(0.3, fcntl.flock, (look, fcntl.LOCK_UN)).start()
        lock = owner.take()
    with pytest.raises(owner.AlreadyRuns):
        owner.take(patience=0)
    lock.release()
    owner.take().release()


# --- the commands ----------------------------------------------------------------


def test_the_commands_reach_the_service_of_their_data_folder(
        serve, conn, tmp_path, monkeypatch, plain_dir):
    """Two boards at once; the setting names the port of the other one."""
    mine, other = free_port(), free_port()
    settings.update(conn, {"port": other})
    serve.ready(mine)
    serve.ready(other, home=tmp_path / "other-home")
    asked = []
    real = urllib.request.urlopen

    def urlopen(request, **kwargs):
        asked.append(request.full_url)
        return real(request, **kwargs)

    monkeypatch.setattr(cli.urllib.request, "urlopen", urlopen)
    opened = []
    monkeypatch.setattr(cli.webbrowser, "open", lambda url: opened.append(url) or True)
    paused = tasks.create(conn, "x", plain_dir, status="hold")["id"]
    assert cli.main(["go"]) == 0
    assert cli.main(["stop"]) == 0
    assert cli.main(["resume", paused]) == 0
    with pytest.raises(SystemExit):
        cli.main(["pause", "no-such-task"])
    assert cli.main(["open"]) == 0
    assert len(asked) == 4
    assert all(url.startswith(f"http://127.0.0.1:{mine}/") for url in [*asked, *opened])


@pytest.mark.parametrize("command", [["go"], ["stop"], ["pause", "x"], ["resume", "x"],
                                     ["open"]])
def test_without_a_service_of_its_own_a_command_asks_nobody(command, monkeypatch, conn):
    """Another board may listen on the port of the settings, or on the one that a
    service of this folder had before it was killed."""
    owner.take().release()
    (paths.data_dir() / owner.LOCK_FILE).write_text('{"pid": 1, "port": 8765}')
    monkeypatch.setattr(cli.urllib.request, "urlopen", lambda *a, **k: pytest.fail("asked"))
    monkeypatch.setattr(cli.webbrowser, "open", lambda url: pytest.fail("opened"))
    with pytest.raises(SystemExit) as said:
        cli.main(command)
    assert "no service runs" in str(said.value) and str(paths.data_dir()) in str(said.value)


def test_a_service_that_is_just_starting_is_not_asked(monkeypatch, conn):
    monkeypatch.setattr(cli.urllib.request, "urlopen", lambda *a, **k: pytest.fail("asked"))
    lock = owner.take()
    with pytest.raises(SystemExit, match="starting"):
        cli.main(["go"])
    lock.release()


# --- who may read the folder ------------------------------------------------------


def test_only_the_user_can_read_the_data_folder(backlog_home):
    def mode():
        return stat.S_IMODE(backlog_home.stat().st_mode)

    db.connect().close()
    assert mode() == 0o700
    backlog_home.chmod(0o755)  # from before
    db.connect().close()
    assert mode() == 0o700


def test_the_folder_of_another_database_keeps_its_mode(tmp_path):
    folder = tmp_path / "shared"
    folder.mkdir(mode=0o755)
    db.connect(folder / "backlog.db").close()
    assert stat.S_IMODE(folder.stat().st_mode) == 0o755
