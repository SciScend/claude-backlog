"""nightshift watches the agent it started and always ends it: the real
command line in a process of its own, with a stand-in for ``claude``."""

import contextlib
import json
import os
import signal
import subprocess
import sys
import time

import pytest

from claude_nightshift import agents, control
from claude_nightshift.budget import STATE_PATH_ENV
from claude_nightshift.guard import MARK_ENV
from claude_nightshift.ledger import LEDGER_PATH_ENV
from claude_nightshift.session import run_session

# Before the code of each stand-in: it notes its process id and says who it is.
AGENT = """#!{python}
import json, os, signal, subprocess, sys, time
def note(name, text):
    with open({folder!r} + "/new", "w") as f:
        f.write(str(text))
    os.rename({folder!r} + "/new", {folder!r} + "/" + name)
def say(**event):
    print(json.dumps(event), flush=True)
def done():
    say(type="result", subtype="success", session_id="s1")
note("agent", os.getpid())
say(type="system", subtype="init", session_id="s1")
"""

# nightshift with fixed usage figures.
DRIVE = """
import sys, time
from claude_nightshift import cli, usage
now = time.time()
figures = usage.Usage(20.0, now + 86400, 10.0, now + 9000)
usage.fetch_usage_native = lambda *a, **k: figures
usage.fetch_usage_cclimits = lambda *a, **k: None
sys.exit(cli.main(sys.argv[1:]))
"""


def until(condition, seconds=10.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end and not condition():
        time.sleep(0.02)
    return condition()


def runs(pid):
    """Does the process ``pid`` run? One that has ended and only waits for its
    parent to look does not."""
    state = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)],
                           capture_output=True, text=True).stdout.strip()
    return bool(state) and not state.startswith("Z")


class Night:
    """One run of nightshift; ``notes`` are the files its agent wrote."""

    def __init__(self, folder):
        self.folder = folder
        self.proc = None

    def start(self, agent, prompt="x"):
        exe = self.folder / "bin" / "claude"
        exe.parent.mkdir()
        exe.write_text(AGENT.format(python=sys.executable, folder=str(self.folder)) + agent)
        exe.chmod(0o755)
        (self.folder / "prompt.md").write_text(prompt)
        env = dict(os.environ, HOME=str(self.folder), PATH=f"{exe.parent}:/usr/bin:/bin")
        env[LEDGER_PATH_ENV] = str(self.folder / "ledger.json")
        env[STATE_PATH_ENV] = str(self.folder / "state.json")
        with open(self.folder / "console", "wb") as console:
            self.proc = subprocess.Popen(
                [sys.executable, "-c", DRIVE, "-f", str(self.folder / "prompt.md"),
                 "-t", "100", "--run-id", "r", "--log-file", str(self.folder / "log"),
                 "--events-file", str(self.folder / "events")],
                env=env, cwd=self.folder, stdin=subprocess.DEVNULL, stdout=console,
                stderr=subprocess.STDOUT, start_new_session=True)
        return self

    def pid(self, name="agent"):
        path = self.folder / name
        assert until(path.exists), (self.folder / "console").read_text(errors="replace")
        return int(path.read_text())

    def code(self, seconds=15):
        return self.proc.wait(seconds)

    @property
    def log(self):
        return (self.folder / "log").read_text(encoding="utf-8")

    def end(self):
        if self.proc and self.proc.poll() is None:
            self.proc.kill()
            self.proc.wait()
        for name in ("agent", "child"):
            with contextlib.suppress(OSError, ValueError):
                os.kill(int((self.folder / name).read_text()), signal.SIGKILL)


@pytest.fixture
def night(tmp_path):
    started = Night(tmp_path)
    yield started
    started.end()


# --- a byte that is not UTF-8 (E4) ---


@pytest.mark.parametrize("line, shown", [
    (r"sys.stderr.buffer.write(b'caf\xe9\n'); sys.stderr.flush()", "caf\ufffd"),
    (r"say(type='assistant', message={'content': [{'type': 'text', 'text': 'cut \ud83d'}]})",
     "cut ?"),
])
def test_text_that_is_not_utf8_does_not_end_the_run(night, line, shown):
    night.start(line + "\ndone()\n")
    assert night.code() == 0
    assert shown in night.log
    # A wrapper reads the events as JSON; half a character is not for it either.
    assert "ud83d" not in (night.folder / "events").read_text()


def test_an_error_in_nightshift_ends_the_agent(night):
    """Whatever goes wrong while it reads: here a message that is no message."""
    night.start("say(type='assistant', message='text')\ntime.sleep(60)\n")
    assert night.code() == 1
    assert not runs(night.pid())


@pytest.mark.parametrize("sig", [signal.SIGKILL, signal.SIGTERM])
def test_the_agent_does_not_outlive_a_killed_nightshift(night, sig):
    night.start("time.sleep(60)\n")
    agent = night.pid()
    os.killpg(night.proc.pid, sig)  # as claude-backlog does with one that hangs
    night.proc.wait()
    assert until(lambda: not runs(agent))


# --- what the agent started (E13, E33, E35) ---

# Claude Code runs every shell command in a session of its own, so the process
# group of the agent does not have it; only Linux tells whose it is.
LINUX = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="needs /proc")
IN_ITS_GROUP = pytest.param("", id="in its group")
DETACHED = pytest.param(", start_new_session=True", id="detached", marks=LINUX)


def child(options="", code="time.sleep(60)"):
    """Code for the agent: a process that it starts and leaves behind."""
    return (f"left = subprocess.Popen([sys.executable, '-c', {'import time; ' + code!r}]"
            f"{options})\nnote('child', left.pid)\n")


@pytest.mark.parametrize("options", [IN_ITS_GROUP, DETACHED])
def test_a_process_that_keeps_the_output_open_does_not_keep_the_task(night, options):
    night.start(child(options) + "done()\n")
    assert night.code() == 0
    assert not runs(night.pid("child"))


def test_a_process_that_never_stops_printing_does_not_keep_the_task(night):
    code = "[(print('tick', flush=True), time.sleep(0.01)) for _ in range(6000)]"
    night.start(child(code=code) + "done()\n")
    assert night.code() == 0
    assert not runs(night.pid("child"))


def test_the_rest_of_the_output_is_still_read(night):
    night.start(child(code="time.sleep(0.5); print('the last line')") + "done()\n")
    assert night.code() == 0
    assert "the last line" in night.log


@pytest.mark.parametrize("options", [IN_ITS_GROUP, DETACHED])
def test_a_server_the_agent_left_running_ends_with_the_session(night, options):
    quiet = ", stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL" + options
    night.start(child(quiet) + "done()\n")
    assert night.code() == 0
    assert not runs(night.pid("child"))


@pytest.mark.parametrize("options", [IN_ITS_GROUP, DETACHED])
def test_a_killed_nightshift_leaves_nothing_of_the_agent(night, options):
    night.start(child(options) + "time.sleep(60)\n")
    agent, left = night.pid(), night.pid("child")
    night.proc.kill()
    night.proc.wait()
    assert until(lambda: not runs(agent) and not runs(left))


def test_the_group_of_an_agent_that_does_not_stop_is_killed(tmp_path):
    stubborn = ("import signal, subprocess, sys, time\n"
                "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
                "if sys.argv[1:]:\n"
                "    left = subprocess.Popen([sys.executable, __file__])\n"
                "    time.sleep(0.5)\n"
                "    print(left.pid, flush=True)\n"
                "time.sleep(60)\n")
    script = tmp_path / "stubborn.py"
    script.write_text(stubborn)
    proc = subprocess.Popen([sys.executable, str(script), "agent"], text=True,
                            stdout=subprocess.PIPE, start_new_session=True)
    left = int(proc.stdout.readline())
    try:
        control.terminate_process(proc, grace=0.3)
        assert proc.poll() == -signal.SIGKILL
        assert not runs(left)
    finally:
        proc.stdout.close()
        for pid in (proc.pid, left):
            with contextlib.suppress(OSError):
                os.kill(pid, signal.SIGKILL)
        proc.wait()


def test_a_session_inside_a_session_belongs_to_both(monkeypatch):
    monkeypatch.setenv(MARK_ENV, "outer")
    seen = run_session([sys.executable, "-c",
                        f"import os; print(os.environ[{MARK_ENV!r}])"]).output_text
    outer, own = seen.strip().split(":")
    assert outer == "outer" and len(own) == 32


# --- a long prompt (E26) ---

LISTENER = """#!{python}
import json, sys
print(json.dumps([sys.argv[1:], sys.stdin.read()]))
"""


@pytest.mark.parametrize("agent, rest", [("claude", ["--model", "m", "-p"]),
                                         ("codex", ["resume", "sess-1", "-"])])
def test_a_long_prompt_reaches_the_agent_on_its_input(tmp_path, monkeypatch, agent, rest):
    """Linux allows 128 KB for one argument, and every user can read those."""
    exe = tmp_path / agent
    exe.write_text(LISTENER.format(python=sys.executable))
    exe.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path), prepend=os.pathsep)
    agents.set_agent(agent)
    prompt = "\u0434\u044a\u043b\u044a\u0433 text\n" * 20_000
    adapter = agents.current()
    cmd = (adapter.fresh_command(["--model", "m"], prompt) if agent == "claude"
           else adapter.resume_command("sess-1", [], prompt))
    args, got = json.loads(run_session(cmd).output_text)
    assert got == prompt
    assert args[-3:] == rest


def test_a_task_with_a_long_prompt_runs(night):
    night.start("note('prompt', len(sys.stdin.read()))\ndone()\n", prompt="x" * 200_000)
    assert night.code() == 0
    assert night.pid("prompt") > 200_000  # and the note about the status file


def test_an_agent_that_cannot_start_is_a_failed_session(tmp_path):
    broken = tmp_path / "claude"
    broken.write_text("no program")
    broken.chmod(0o755)
    session = run_session([str(broken), "-p", "x"])
    assert session.returncode == 127
