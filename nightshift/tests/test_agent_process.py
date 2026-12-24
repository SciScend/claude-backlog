"""nightshift watches the agent it started and always ends it: the real
command line in a process of its own, with a stand-in for ``claude``."""

import contextlib
import os
import signal
import subprocess
import sys
import time

import pytest

from claude_nightshift.budget import STATE_PATH_ENV
from claude_nightshift.ledger import LEDGER_PATH_ENV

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
