"""The Codex agent (--agent codex): commands, its event stream, its usage
through cclimits, and its own pool."""

import json
import subprocess
import sys
import textwrap

import pytest

from claude_nightshift import agents, cli, events, usage
from claude_nightshift.budget import FIVE_HOURS, Budget
from claude_nightshift.ledger import Ledger, ledger_path, read_runs
from claude_nightshift.session import SessionResult, classify, codex_event, run_session
from claude_nightshift.status import extract_task_from_command, inject_prompt

# What cclimits 1.7.4 prints for `--codex --json` (abridged; the fields
# nightshift reads are kept as they are).
CCLIMITS_CODEX = {
    "codex": {
        "status": "ok",
        "source": "codex_app_server",
        "auth": "Codex app-server (native)",
        "plan": "plus",
        "primary_window": {
            "window": "5h", "used": "12%", "remaining": "88%",
            "used_percent": 12.0, "remaining_percent": 88.0,
            "window_duration_minutes": 300,
            "resets_at": "2026-12-12T03:00:00+00:00", "resets_in": "2h 10m",
        },
        "secondary_window": {
            "window": "7d", "used": "41%", "remaining": "59%",
            "used_percent": 41.0, "remaining_percent": 59.0,
            "window_duration_minutes": 10080,
            "resets_at": "2026-12-15T00:00:00+00:00", "resets_in": "3d",
        },
    }
}


@pytest.fixture
def codex():
    agents.set_agent("codex")
    yield agents.current()
    agents.set_agent("claude")


# --- commands ---


def test_fresh_command_puts_every_option_before_the_prompt(codex):
    flags = codex.base_flags(model="gpt-5.5", effort="max")
    cmd = codex.fresh_command(flags, "do the task")
    assert cmd[:2] == ["codex", "exec"]
    assert cmd[-1] == "do the task"
    assert "--json" in cmd and "--skip-git-repo-check" in cmd
    assert cmd[cmd.index("--sandbox") + 1] == "danger-full-access"
    assert 'approval_policy="never"' in cmd
    assert cmd[cmd.index("-m") + 1] == "gpt-5.5"
    assert 'model_reasoning_effort="xhigh"' in cmd  # Codex has no "max"


def test_resume_command_continues_the_thread(codex):
    cmd = codex.resume_command("0199-abc", codex.base_flags(), "continue")
    at = cmd.index("resume")
    assert cmd[at + 1:] == ["0199-abc", "continue"]
    assert "--sandbox" in cmd[:at] and "--json" in cmd[:at]
    last = codex.continue_last_command(codex.base_flags())
    assert last[last.index("resume"):] == ["resume", "--last", "continue"]


def test_prompt_that_looks_like_an_option_is_kept_a_prompt(codex):
    assert codex.fresh_command([], "-x")[-1] == "\n-x"


def test_status_helpers_find_the_codex_prompt(codex):
    cmd = codex.fresh_command(codex.base_flags(), "the task")
    assert extract_task_from_command(cmd) == "the task"
    assert inject_prompt(cmd, " more")[-1] == "the task more"
    assert extract_task_from_command(codex.continue_last_command([], "go")) == "go"


def test_claude_commands_are_unchanged():
    claude = agents.get("claude")
    assert claude.fresh_command(["--model", "opus"], "t") == ["claude", "--model", "opus", "-p", "t"]
    assert claude.unattended(["claude", "-p", "t"])[1] == "--dangerously-skip-permissions"
    assert extract_task_from_command(["claude", "-p", "t"]) == "t"


def test_dry_run_prints_the_codex_command(capsys):
    assert cli.main(["--agent", "codex", "--dry-run", "-m", "gpt-5.5", "task"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("codex exec --sandbox danger-full-access")
    assert out.rstrip().endswith("task")


# --- the event stream ---


def test_events_record_the_session_and_its_tokens(codex, tmp_path):
    from claude_nightshift import session as session_mod

    session_file = tmp_path / "session-id"
    session_mod.set_session_file(str(session_file))
    ledger = Ledger("r1", path=str(tmp_path / "ledger.json"))
    session = SessionResult()
    codex_event({"type": "thread.started", "thread_id": "0199-t"}, session, ledger)
    assert session.session_id == "0199-t"
    assert session_file.read_text().strip() == "0199-t"
    line = codex_event({"type": "item.completed",
                        "item": {"type": "command_execution", "command": "pytest -q"}},
                       session, ledger)
    assert "pytest -q" in line and session.assistant_seen
    codex_event({"type": "turn.completed",
                 "usage": {"input_tokens": 1000, "cached_input_tokens": 800,
                           "output_tokens": 50}}, session, ledger)
    assert session.turn_completed and ledger.weight > 0


@pytest.mark.parametrize("event", [
    {"type": "turn.failed", "error": {"message": "You've hit your usage limit. "
                                                 "Try again in 3 hours."}},
    {"type": "error", "message": "usage_limit_reached"},
])
def test_a_usage_limit_is_a_limit(codex, event):
    session = SessionResult()
    codex_event(event, session)
    session.returncode = 1
    assert classify(session) == "limit"


def test_classify_codex(codex):
    done = SessionResult()
    done.returncode, done.turn_completed = 0, True
    assert classify(done) == "success"
    broken = SessionResult()
    codex_event({"type": "turn.failed", "error": {"message": "stream disconnected"}}, broken)
    broken.returncode = 1
    assert classify(broken) == "transient"
    failed = SessionResult()
    failed.returncode, failed.output_text = 1, "Error: no session found"
    assert classify(failed) == "failed"


def test_run_session_reads_a_codex_stream(codex, tmp_path):
    script = tmp_path / "fake_codex.py"
    script.write_text(textwrap.dedent("""
        import json
        for event in [
            {"type": "thread.started", "thread_id": "th-1"},
            {"type": "turn.started"},
            {"type": "item.completed", "item": {"type": "agent_message", "text": "Done."}},
            {"type": "turn.completed", "usage": {"input_tokens": 10, "output_tokens": 5}},
        ]:
            print(json.dumps(event), flush=True)
    """))
    session = run_session([sys.executable, str(script)])
    assert session.session_id == "th-1"
    assert session.returncode == 0
    assert classify(session) == "success"


# --- usage through cclimits ---


def test_parse_codex_json_both_windows():
    reading = usage.parse_codex_json(json.dumps(CCLIMITS_CODEX))
    assert reading.weekly_pct == 41.0 and reading.five_hour_pct == 12.0
    assert reading.weekly_resets > reading.five_hour_resets
    assert reading.source == "cclimits/codex"


def test_windows_are_told_apart_by_duration_not_slot():
    data = json.loads(json.dumps(CCLIMITS_CODEX))
    codex = data["codex"]
    codex["primary_window"], codex["secondary_window"] = (codex["secondary_window"],
                                                          codex["primary_window"])
    reading = usage.parse_codex_json(json.dumps(data))
    assert reading.weekly_pct == 41.0 and reading.five_hour_pct == 12.0


def test_a_plan_with_only_a_weekly_window():
    # Free plans (and Pro at times) report one window, sometimes in the
    # primary slot.
    data = json.loads(json.dumps(CCLIMITS_CODEX))
    data["codex"]["primary_window"] = data["codex"].pop("secondary_window")
    reading = usage.parse_codex_json(json.dumps(data))
    assert reading.weekly_pct == 41.0
    assert reading.five_hour_pct is None and reading.five_hour_resets is None


def test_a_reached_limit_is_rejected():
    data = json.loads(json.dumps(CCLIMITS_CODEX))
    data["codex"]["limit_reached"] = True
    assert usage.parse_codex_json(json.dumps(data)).status == "rejected"


def test_a_cclimits_error_raises():
    with pytest.raises(RuntimeError):
        usage.parse_codex_json(json.dumps({"codex": {"error": "No credentials found"}}))


def test_fetch_usage_asks_cclimits_for_codex(codex, monkeypatch):
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)

        class Result:
            stdout = json.dumps(CCLIMITS_CODEX)
            stderr = ""
            returncode = 0
        return Result()

    monkeypatch.setattr(usage, "cclimits_command", lambda: ["cclimits"])
    monkeypatch.setattr(usage.subprocess, "run", fake_run)
    reading = usage.fetch_usage(attempts=1)
    assert reading.weekly_pct == 41.0
    assert calls[0][:3] == ["cclimits", "--codex", "--json"]
    assert "--cached" not in calls[0]  # its cache can be hours old and look new


def test_old_codex_figures_are_not_a_reading(codex, monkeypatch):
    data = json.loads(json.dumps(CCLIMITS_CODEX))
    data["codex"].update(stale_fallback=True, stale_age_seconds=14)
    monkeypatch.setattr(usage.subprocess, "run", lambda cmd, **kwargs:
                        subprocess.CompletedProcess(cmd, 0, json.dumps(data), ""))
    assert usage.fetch_usage(attempts=1) is None
    assert usage.usage_unreachable()


def test_fetch_usage_without_cclimits_is_unreadable(codex, monkeypatch):
    def missing(*a, **k):
        raise FileNotFoundError("cclimits")

    monkeypatch.setattr(usage.subprocess, "run", missing)
    assert usage.fetch_usage(attempts=1) is None
    assert usage.rate_limited_retry_after() is None and not usage.usage_unreachable()


def test_usage_json_names_the_agent(monkeypatch, capsys):
    monkeypatch.setattr(cli, "fetch_usage", lambda attempts=3: None)
    assert cli.main(["--agent", "codex", "--usage-json"]) == 5
    data = json.loads(capsys.readouterr().out)
    assert data["agent"] == "codex" and "cclimits" in data["error"]


# --- one pool per agent ---


def test_each_agent_has_its_own_ledger(tmp_path):
    claude_path = ledger_path()
    assert ledger_path("codex").endswith("nightshift-ledger-codex.json")
    assert claude_path != ledger_path("codex")
    Ledger("c-1").start()
    agents.set_agent("codex")
    try:
        Ledger("x-1").start()
    finally:
        agents.set_agent("claude")
    runs = read_runs()
    assert runs["c-1"]["agent"] == "claude" and runs["x-1"]["agent"] == "codex"
    assert set(read_runs(agent="codex")) == {"x-1"}


def test_capabilities_list_the_agents():
    caps = cli.capabilities()
    assert caps["protocol"] == events.PROTOCOL == 12
    assert set(caps["agents"]) == {"claude", "codex"}
    assert set(caps["agents"]["codex"]) == {"cli", "usage"}


def test_wait_events_name_the_agent(codex, tmp_path):
    from claude_nightshift import runner

    path = tmp_path / "events.jsonl"
    events.set_events_file(str(path))
    runner._wait("weekly", 0, "waiting", sleep=lambda s: None)
    first = json.loads(path.read_text().splitlines()[0])
    assert first["event"] == "wait" and first["agent"] == "codex"


def test_windows_are_session_time_without_a_short_window():
    clock = [1000.0]
    budget = Budget(95, max_windows=2, clock=lambda: clock[0])
    budget.session_started_at = 1000.0
    clock[0] += 3 * FIVE_HOURS
    assert not budget.clock_windows_spent()  # the pool has a 5-hour window
    budget.no_short_window = True
    assert budget.clock_windows_spent()
    budget.session_started_at = None
    budget.session_seconds = FIVE_HOURS
    assert not budget.clock_windows_spent()
