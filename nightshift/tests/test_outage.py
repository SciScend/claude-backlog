"""The API of the agent is down for a while (HTTP 500, 529): the run waits and
goes on with the same session, for an hour by the clock."""

import pytest

from claude_nightshift import control, runner
from claude_nightshift.budget import Budget
from claude_nightshift.runner import OUTAGE_PATIENCE, Outcome, run
from claude_nightshift.session import SessionResult
from claude_nightshift.usage import Usage


def down(answered=False, status=529):
    """How Claude Code ends when its own retries did not help."""
    s = SessionResult()
    s.returncode = 1
    s.session_id = "sess-1"
    s.assistant_seen = True  # its message about the error
    s.answered = answered
    s.result = {"type": "result", "subtype": "success", "is_error": True,
                "api_error_status": status}
    return s


def done():
    s = SessionResult()
    s.returncode = 0
    s.session_id = "sess-1"
    s.assistant_seen = s.answered = True
    s.result = {"type": "result", "subtype": "success", "is_error": False}
    return s


@pytest.fixture
def api(monkeypatch):
    """``api(sessions)`` runs a task whose sessions end like these."""

    class Api:
        def __init__(self):
            self.sleeps, self.commands = [], []

        def __call__(self, sessions, **options):
            left = iter(sessions)

            def session(cmd, structured=True, ledger=None):
                self.commands.append(cmd)
                return next(left)

            monkeypatch.setattr(runner, "run_session", session)
            return run(["claude", "-p", "do it"], Budget(70.0), **options)

    found = Api()
    monkeypatch.setattr(control, "interruptible_sleep",
                        lambda secs: found.sleeps.append(secs) or False)
    monkeypatch.setattr(runner, "fetch_usage",
                        lambda *a, **k: Usage(weekly_pct=20.0, five_hour_pct=0.0,
                                              source="test"))
    return found


def test_a_short_outage_goes_on_with_the_same_session(api):
    # More often than --compress-after: an outage is no reason to start afresh.
    assert api([down() for _ in range(5)] + [done()]) == Outcome.COMPLETED
    assert api.sleeps == [60, 120, 180, 240, 300]
    assert all(cmd[cmd.index("--resume") + 1] == "sess-1" for cmd in api.commands[1:])


def test_the_patience_goes_by_the_clock_not_by_max_retries(api):
    assert api((down() for _ in range(100)), max_retries=2) == Outcome.FAILED
    assert sum(api.sleeps) == OUTAGE_PATIENCE
    assert len(api.commands) > 10


def test_a_session_that_worked_ends_the_outage(api):
    nearly = [down() for _ in range(12)]
    assert api([*nearly, down(answered=True), *nearly, done()]) == Outcome.COMPLETED
    assert api.sleeps[12:14] == [60, 120]  # it counts from the start again


def test_sessions_that_work_and_break_off_are_bounded_by_max_retries(api):
    assert api((down(answered=True) for _ in range(100)), max_retries=4) == Outcome.FAILED
    assert len(api.commands) == 4


def test_a_resumed_session_is_not_given_up_for_an_outage(api):
    lost = down()
    lost.assistant_seen = False
    assert api([lost, done()], resume_session="sess-1") == Outcome.COMPLETED
    assert "--resume" in api.commands[1]


def test_a_stop_ends_the_wait(api, monkeypatch):
    monkeypatch.setattr(control, "interruptible_sleep",
                        lambda secs: control.set_stop("test") or True)
    assert api([down()]) == Outcome.INTERRUPTED
