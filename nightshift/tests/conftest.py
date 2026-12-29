import pytest

from claude_nightshift import agents, control, events, session, status, usage
from claude_nightshift.budget import STATE_PATH_ENV
from claude_nightshift.ledger import LEDGER_PATH_ENV


@pytest.fixture(autouse=True)
def isolated_state(tmp_path, monkeypatch):
    """Keep every test away from the real ~/.claude/nightshift-state.json."""
    path = tmp_path / "nightshift-state.json"
    monkeypatch.setenv(STATE_PATH_ENV, str(path))
    monkeypatch.setenv(LEDGER_PATH_ENV, str(tmp_path / "nightshift-ledger.json"))
    monkeypatch.setattr(usage, "_rate_limited_retry_after", None)
    monkeypatch.setattr(usage, "_usage_unreachable", False)
    monkeypatch.setattr(usage, "_usage_error", None)
    # Never the real state of Claude Code, and never a real claude call.
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude-config"))
    monkeypatch.setattr(usage, "USAGE_COMMAND", ["true"])
    control.reset()
    agents.set_agent("claude")
    status.set_status_file(None)
    status.set_reminder_file(None)
    session.set_session_file(None)
    events.set_events_file(None)
    yield path
    agents.set_agent("claude")
    control.reset()
    status.set_status_file(None)
    status.set_reminder_file(None)
    session.set_session_file(None)
    events.set_events_file(None)
