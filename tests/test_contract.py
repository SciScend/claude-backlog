"""The contract between backlog and the nightshift of this repository
(design section 2, "The contract"): what the fake nightshift of the other
tests stands in for must hold for the real one."""

import sys
import time

import pytest
from claude_nightshift import agents, budget, cli, events, ledger
from claude_nightshift.usage import Usage

from claude_backlog import extra, runner, settings, tasks, usage
from claude_backlog.runner import Runner
from claude_backlog.server import Service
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


def test_the_board_reads_the_windows_a_run_counted(monkeypatch, tmp_path):
    """--runs-json of the real nightshift gives ``windows`` per run."""
    monkeypatch.setenv("NIGHTSHIFT_LEDGER_PATH", str(tmp_path / "ledger.json"))
    monkeypatch.setenv("CLAUDE_BACKLOG_NIGHTSHIFT",
                       f"{sys.executable} -m claude_nightshift")
    run = ledger.Ledger("t-1", key="t")
    run.start()
    run.set_windows(2, {"parts": 0.4})
    assert usage.read_runs()["t-1"]["windows"] == 2


def test_the_board_reads_what_a_run_used(monkeypatch, tmp_path):
    """--runs-json of the real nightshift gives what the history keeps, and
    --usage-request never its last reading, with the time it was read."""
    monkeypatch.setenv("NIGHTSHIFT_LEDGER_PATH", str(tmp_path / "ledger.json"))
    monkeypatch.setenv("CLAUDE_BACKLOG_NIGHTSHIFT",
                       f"{sys.executable} -m claude_nightshift")
    now = time.time()
    clock = [now - 4000]
    run = ledger.Ledger("t-1", key="t", clock=lambda: clock[0])
    run.start()
    run.set_model("claude-x")
    run.session(True)

    def read(five, resets):
        run.observe(Usage(weekly_pct=20.0, weekly_resets=now + 86400,
                          five_hour_pct=five, five_hour_resets=resets, source="test"))

    read(40, now - 3000)
    read(60, now - 3000)
    clock[0] = now - 100
    read(1, now + 200)
    read(16, now + 200)
    run.result({"total_cost_usd": 2.5})
    run.session(False)
    run.finish()
    used = usage.read_runs()["t-1"]
    assert (used["weight"], used["window_total"], used["model"]) == (2.5, 35.0, "claude-x")
    last = usage.ask_usage(["-t", "100", "--reserve", "50", "--usage-request", "never"])
    assert last["requested"] is False
    assert last["five_hour_pct"] == 16 and last["five_hour_resets"] == now + 200
    assert last["five_hour_at"] == last["weekly_at"] == pytest.approx(now - 100)
    assert last["shares"]["ceiling"] < 100 and last["window_cost"] > 0


def test_the_figures_for_an_extra_task_come_from_the_real_nightshift(
        conn, tmp_path, monkeypatch):
    """With the options the service passes, and with every field that the log
    of extra tasks keeps (design section 5)."""
    monkeypatch.setenv("NIGHTSHIFT_LEDGER_PATH", str(tmp_path / "ledger.json"))
    monkeypatch.setenv("NIGHTSHIFT_STATE_PATH", str(tmp_path / "state.json"))
    monkeypatch.setenv("CLAUDE_BACKLOG_NIGHTSHIFT",
                       f"{sys.executable} -m claude_nightshift")
    now = time.time()
    clock, resets = [now], now + 30 * 60
    run = ledger.Ledger("t-1", key="t", clock=lambda: clock[0])
    clock[0] = now - 1500
    run.start()
    run.session(True)
    for back, five in ((1500, 20), (1260, 20), (60, 30)):
        clock[0] = now - back
        run.observe(Usage(weekly_pct=20.0, weekly_resets=resets + 3600, five_hour_pct=five,
                          five_hour_resets=resets, source="test"))
    settings.update(conn, {"window_limit": 70, "window_margin": 5, "week_margin": 2})
    service = Service(usage=object())
    try:
        args = service._recorder_args("claude")
        codex = service._recorder_args("codex")
    finally:
        service.close()
    assert codex[:2] == ["--agent", "codex"] and codex[-6:] == args[-6:]
    data = usage.ask_usage([*args, "--usage-request", "never"])
    figures = data["extra_task"]
    assert set(figures) == {"minutes_left", "rate", "rate_measured", "spare", "loose",
                            "allowed", "code", "allowed_any_week", "code_any_week"}
    assert figures["rate"] == pytest.approx(0.5) and figures["rate_measured"]
    assert figures["spare"] == pytest.approx(70 - 5 - 30 - 15, abs=0.2)
    assert figures["allowed"] and figures["loose"] is True and figures["code"] is None

    class Queue:
        running_of = staticmethod(lambda agent: 1)
        waits_at_limit = staticmethod(lambda agent: False)
        busy_ids = staticmethod(lambda: ["t"])
        extra_task = staticmethod(lambda conn, agent, logged: ({"id": "next"}, None))

    conn.execute("INSERT INTO windows (id, agent, resets_at) VALUES (1, 'claude', ?)",
                 (resets,))
    window = conn.execute("SELECT * FROM windows").fetchone()
    extra.evaluate(conn, Queue(), window, data, None, now)
    row = conn.execute("SELECT * FROM extra_tasks").fetchone()
    assert (row["code"], row["code_loose"], row["task_id"]) == (None, None, "next")
    assert (row["five_hour_pct"], row["loose"], row["running"]) == (30, 1, 1)


def test_the_codes_outside_the_time_of_the_rule_are_nightshifts():
    from claude_nightshift.extra import LEAST_MINUTES, MOST_MINUTES, figures
    given = {"readings": [], "busy_since": None, "ceiling": 80, "margin": 3,
             "week_stop": 99, "window_cost": 8}
    codes = [figures(Usage(weekly_pct=5, weekly_resets=1e6, five_hour_pct=5,
                           five_hour_resets=resets, source="test"), 0, 0, **given)["code"]
             for resets in (None, (MOST_MINUTES + 1) * 60, (LEAST_MINUTES - 1) * 60)]
    assert tuple(codes) == extra.OUTSIDE
    assert (LEAST_MINUTES, MOST_MINUTES) == extra.MINUTES


def test_the_real_nightshift_reads_every_limit(conn, plain_dir, tmp_path):
    limits = runner.limits_of(settings.get_all(conn), tasks.create(conn, "x", plain_dir))
    assert set(limits) <= set(budget.Budget.LIMITS)


def _attempt_args(conn, plain_dir, calls, **task_fields):
    task = tasks.create(conn, "do it", plain_dir, **task_fields)
    r = Runner(inhibitor=FakeInhibitor(), notifier=lambda t, b: None)
    assert r.start("run-now")
    r.wait(30)
    return task, [c["args"] for c in calls()]


@pytest.mark.parametrize("fields", [
    {},
    {"model": "opus", "effort": "high", "max_windows": "3", "budget": 20,
     "use_leftover": True},
    {"agent": "codex", "model": "gpt-5.5", "effort": "max", "budget": 10},
    {"agent": "either"},
])
def test_the_real_nightshift_accepts_what_the_runner_passes(conn, plain_dir, plan,
                                                            calls, fields):
    # A first attempt that stops unfinished, and a second one that continues
    # its session: every option the runner passes appears in one of them.
    plan({"exit": 4, "windows": 1, "session_id": "sess-1"}, {"exit": 0, "summary": True})
    _, args = _attempt_args(conn, plain_dir, calls, **fields)
    assert len(args) == 2
    assert "--resume-session" in args[1]
    assert "--windows-used" not in args[0], "a new count"
    assert args[1][args[1].index("--windows-used") + 1] == "1"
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


DAY = 24 * 3600


def _budget(conn, plain_dir, tmp_path, monkeypatch, tasks_spent, reserve=50):
    """nightshift's budget with the limits file that backlog writes."""
    monkeypatch.setenv("NIGHTSHIFT_LEDGER_PATH", str(tmp_path / "ledger.json"))
    settings.update(conn, {"reserve": reserve})
    task = tasks.create(conn, "x", plain_dir)
    limits = runner.write_limits(settings.get_all(conn), task)
    book = ledger.Ledger("t-1", key="t")
    monkeypatch.setattr(book, "week", lambda: {"tasks": tasks_spent, "overspent": 0.0,
                                               "keys": {}})
    # As backlog passes them, with other numbers than the file has.
    b = budget.Budget(50, reserve=1, ledger=book, hard_stop=True, limits_file=str(limits),
                      min_week_left=runner.ROOM_TO_START)
    b.reload_limits()
    return b


def _reading(week, days_left):
    return Usage(weekly_pct=week, weekly_resets=time.time() + days_left * DAY,
                 five_hour_pct=5.0, five_hour_resets=time.time() + 3600, source="test")


def test_the_tasks_stop_at_what_is_not_kept_for_me(conn, plain_dir, tmp_path,
                                                   monkeypatch):
    """6.3 of 7 days left and 5% used by me: 45% is kept, the line is 55%."""
    b = _budget(conn, plain_dir, tmp_path, monkeypatch, tasks_spent=0.0)
    b.ledger.week = lambda: {"tasks": b.week_now - 5, "overspent": 0.0, "keys": {}}
    b.week_now = 51.9
    assert b.check(_reading(51.9, 6.3))[0]
    assert round(b.shares.ceiling - b.week_margin, 1) == 54.0
    b.week_now = 52.1  # fewer than 2 points below 54
    assert not b.check(_reading(52.1, 6.3))[0]
    assert b.stop_kind == "wait_reserve"
    for week, stops in ((53.9, False), (54.1, True)):  # a running session
        b.week_now = week
        reading = _reading(week, 6.3)
        monkeypatch.setattr(b.ledger, "last_reading", lambda r=reading: {
            "at": time.time(), "weekly_pct": r.weekly_pct,
            "weekly_resets": r.weekly_resets, "five_hour_pct": r.five_hour_pct,
            "five_hour_resets": r.five_hour_resets})
        assert (b.session_stop() or (None,))[0] == ("week_line" if stops else None)


@pytest.mark.parametrize("reserve, mine", [(50, 50), (0, 0)])
def test_with_nothing_kept_the_tasks_use_the_week_almost_to_the_end(
        conn, plain_dir, tmp_path, monkeypatch, reserve, mine):
    b = _budget(conn, plain_dir, tmp_path, monkeypatch, tasks_spent=0.0, reserve=reserve)
    b.ledger.week = lambda: {"tasks": b.week_now - mine, "overspent": 0.0, "keys": {}}
    for week in (90.0, 97.0):
        b.week_now = week
        assert b.check(_reading(week, 3))[0], week
        assert b.compute_shares(week, time.time() + 3 * DAY).kept == 0
    b.week_now = 97.5  # fewer than 2 points below 99
    assert not b.check(_reading(97.5, 3))[0]
    assert b.stop_kind == "weekly_limit", "exit 3: the queue stops"
