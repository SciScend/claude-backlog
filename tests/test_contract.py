"""The contract between backlog and the nightshift of this repository
(design section 2, "The contract"): what the fake nightshift of the other
tests stands in for must hold for the real one."""

import sys

import pytest
from claude_nightshift import agents, cli, events

from claude_backlog import runner, tasks, usage
from claude_backlog.runner import Runner
from test_runner import FakeInhibitor


def test_both_speak_the_same_protocol():
    assert usage.PROTOCOL == events.PROTOCOL


def test_the_real_nightshift_belongs_with_this_board():
    assert usage.protocol_problem((sys.executable, "-m", "claude_nightshift")) is None


def test_the_wait_reasons_match():
    assert usage.WAIT_REASONS == events.WAIT_REASONS


def test_the_board_reads_the_real_events(tmp_path):
    log = tmp_path / "logs" / "3.log"
    log.parent.mkdir()
    events.set_events_file(str(usage.events_path(log)))
    try:
        events.emit("session")
        events.emit("resume-failed", session="s-1")
        events.emit("wait", reason="window-limit", until=1800000000, message="m")
        assert usage.read_wait(log) == {"until": 1800000000, "reason": "window-limit",
                                        "line": "m"}
        assert usage.resume_failed(log)
        events.emit("wait-end")
        assert usage.read_wait(log) is None
    finally:
        events.set_events_file(None)


def _attempt_args(conn, plain_dir, calls, **task_fields):
    task = tasks.create(conn, "do it", plain_dir, **task_fields)
    r = Runner(inhibitor=FakeInhibitor(), notifier=lambda t, b: None)
    assert r.start("run-now")
    r.wait(30)
    return task, [c["args"] for c in calls()]


@pytest.mark.parametrize("fields", [
    {},
    {"model": "opus", "effort": "high", "max_windows": "3", "budget": 20,
     "use_leftover": True, "window_budget": 60},
    {"agent": "codex", "model": "gpt-5.5", "effort": "max", "budget": 10},
    {"agent": "either"},
])
def test_the_real_nightshift_accepts_what_the_runner_passes(conn, plain_dir, plan,
                                                            calls, fields):
    # A first attempt that stops unfinished, and a second one that continues
    # its session: every option the runner passes appears in one of them.
    plan({"exit": 4, "session_id": "sess-1"}, {"exit": 0, "summary": True})
    _, args = _attempt_args(conn, plain_dir, calls, **fields)
    assert len(args) == 2
    assert "--resume-session" in args[1]
    try:
        for one in args:
            # nightshift checks its options (argparse, then main's own checks)
            # before --dry-run prints the command and exits 0.
            assert cli.main([*one, "--dry-run"]) == 0, one
    finally:
        agents.set_agent("claude")
    if fields.get("agent") == "codex":
        assert all(one[one.index("--agent") + 1] == "codex" for one in args)


def test_every_exit_code_the_runner_maps_is_nightshifts():
    from claude_nightshift.runner import Outcome
    codes = {int(o) for o in Outcome} | {runner.BAD_ARGS}
    assert codes == runner.KNOWN_EXITS
