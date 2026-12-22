"""Tasks done by Codex, or by either agent (design section 15)."""

import time

import pytest

from claude_backlog import runner, settings, tasks
from claude_backlog.runner import Runner
from test_runner import FakeInhibitor, run_queue


@pytest.fixture
def make_runner():
    notes = []

    def make():
        r = Runner(inhibitor=FakeInhibitor(), notifier=lambda t, b: notes.append(b))
        r.notes = notes
        return r
    return make


def agent_of_call(call):
    args = call["args"]
    return args[args.index("--agent") + 1]


def option(call, name):
    args = call["args"]
    return args[args.index(name) + 1]


def run_rows(conn, task_id):
    return [tuple(r) for r in conn.execute(
        "SELECT agent, result, session_note FROM runs WHERE task_id = ? ORDER BY id",
        (task_id,))]


# --- the task's agent ---


def test_a_task_has_no_agent_of_its_own_by_default(conn, plain_dir):
    task = tasks.create(conn, "x", plain_dir)
    assert task["agent"] is None
    assert tasks.agent_of(task) == "claude"
    assert tasks.agent_of(task, "codex") == "codex"


def test_the_agent_is_checked(conn, plain_dir):
    with pytest.raises(tasks.TaskError):
        tasks.create(conn, "x", plain_dir, agent="gemini")
    task = tasks.create(conn, "x", plain_dir, agent="Codex")
    assert task["agent"] == "codex"
    assert tasks.update(conn, task["id"], {"agent": "either"})["agent"] == "either"
    assert tasks.update(conn, task["id"], {"agent": ""})["agent"] is None


def test_either_starts_with_the_setting_or_claude():
    assert tasks.agent_of({"agent": "either"}, "claude") == "claude"
    assert tasks.agent_of({"agent": "either"}, "codex") == "codex"
    assert tasks.agent_of({"agent": "either"}, "either") == "claude"
    assert tasks.agent_of({"agent": "either", "current_agent": "codex"}) == "codex"
    # A chosen agent is kept, whatever the task used before.
    assert tasks.agent_of({"agent": "claude", "current_agent": "codex"}) == "claude"


def test_task_files_carry_the_agent(conn, plain_dir):
    kwargs = tasks.parse_task_file(f"---\nproject: {plain_dir}\nagent: codex\n---\ngo\n")
    assert kwargs["agent"] == "codex"
    task = tasks.create(conn, **kwargs)
    assert "agent: codex" in tasks.format_task_file(task)
    with pytest.raises(tasks.TaskError):
        tasks.parse_task_file(f"---\nproject: {plain_dir}\nagent: robot\n---\ngo\n")


def test_settings_for_the_codex_pool(conn):
    conf = settings.update(conn, {"default_agent": "either", "codex_threshold": 80,
                                  "codex_reserve": 30})
    assert conf["default_agent"] == "either" and conf["codex_threshold"] == 80.0
    with pytest.raises(ValueError):
        settings.update(conn, {"default_agent": "robot"})
    with pytest.raises(ValueError):
        settings.update(conn, {"codex_threshold": 0})


# --- running ---


def test_a_codex_task_runs_with_codex_and_its_pool(conn, plain_dir, plan, calls,
                                                   make_runner):
    settings.update(conn, {"codex_threshold": 80, "codex_reserve": 30})
    task = tasks.create(conn, "x", plain_dir, agent="codex")
    plan({"exit": 0, "summary": True})
    run_queue(make_runner())
    (call,) = calls()
    assert agent_of_call(call) == "codex"
    assert option(call, "-t") == "80" and option(call, "--reserve") == "30"
    assert run_rows(conn, task["id"])[0][0] == "codex"
    assert tasks.get(conn, task["id"])["status"] == "done"


def test_a_claude_task_keeps_the_claude_pool(conn, plain_dir, plan, calls, make_runner):
    tasks.create(conn, "x", plain_dir)
    plan({"exit": 0, "summary": True})
    run_queue(make_runner())
    (call,) = calls()
    assert agent_of_call(call) == "claude"
    assert option(call, "-t") == "90" and option(call, "--reserve") == "50"


def test_never_above_in_one_pool_lets_the_other_go_on(conn, plain_dir, plan, calls,
                                                      make_runner):
    first = tasks.create(conn, "claude one", plain_dir, priority="high")
    second = tasks.create(conn, "claude two", plain_dir)
    third = tasks.create(conn, "codex one", plain_dir, agent="codex", priority="low")
    plan({"exit": 3}, {"exit": 0, "summary": True})
    r = make_runner()
    run_queue(r)
    assert [agent_of_call(c) for c in calls()] == ["claude", "codex"]
    assert tasks.get(conn, first["id"])["status"] == "queued"
    assert tasks.get(conn, second["id"])["status"] == "queued"
    assert tasks.get(conn, third["id"])["status"] == "done"
    assert r.last_stop["reason"] == "weekly ceiling reached"


def test_unreadable_usage_waits_only_for_that_pool(conn, plain_dir, plan, calls,
                                                   make_runner, monkeypatch):
    monkeypatch.setattr(runner, "USAGE_RETRY_SECONDS", 0.3)
    codex = tasks.create(conn, "codex", plain_dir, agent="codex", priority="high")
    claude = tasks.create(conn, "claude", plain_dir)
    plan({"exit": 5}, {"exit": 0, "summary": True}, {"exit": 0, "summary": True})
    r = make_runner()
    run_queue(r)
    assert [agent_of_call(c) for c in calls()] == ["codex", "claude", "codex"]
    assert tasks.get(conn, codex["id"])["status"] == "done"
    assert tasks.get(conn, claude["id"])["status"] == "done"
    assert any("(Codex) could not be read" in n for n in r.notes)


# --- either agent ---


def test_either_moves_to_the_other_agent_when_its_budget_is_spent(conn, plain_dir, plan,
                                                                  calls, make_runner):
    task = tasks.create(conn, "x", plain_dir, agent="either")
    plan({"exit": 7, "session_id": "claude-1"}, {"exit": 0, "summary": True})
    run_queue(make_runner())
    assert [agent_of_call(c) for c in calls()] == ["claude", "codex"]
    assert "--resume-session" not in calls()[1]["args"]
    rows = run_rows(conn, task["id"])
    assert rows[0][:2] == ("claude", "budget")
    assert rows[1] == ("codex", "done", "agent changed")
    done = tasks.get(conn, task["id"])
    assert done["status"] == "done" and done["current_agent"] == "codex"


def test_either_moves_when_its_pool_reached_never_above(conn, plain_dir, plan, calls,
                                                        make_runner):
    task = tasks.create(conn, "x", plain_dir, agent="either")
    plan({"exit": 3}, {"exit": 0, "summary": True})
    run_queue(make_runner())
    assert [agent_of_call(c) for c in calls()] == ["claude", "codex"]
    assert tasks.get(conn, task["id"])["status"] == "done"


def test_either_starts_with_the_other_agent_once_a_pool_is_spent(conn, plain_dir, plan,
                                                                 calls, make_runner):
    tasks.create(conn, "claude", plain_dir, agent="claude", priority="high")
    later = tasks.create(conn, "either", plain_dir, agent="either")
    plan({"exit": 3}, {"exit": 0, "summary": True})
    run_queue(make_runner())
    assert [agent_of_call(c) for c in calls()] == ["claude", "codex"]
    assert tasks.get(conn, later["id"])["status"] == "done"


def test_either_rests_when_both_budgets_are_spent(conn, plain_dir, plan, calls,
                                                  make_runner):
    task = tasks.create(conn, "x", plain_dir, agent="either")
    plan({"exit": 7}, {"exit": 7})
    run_queue(make_runner(), until=time.time() + 60)
    assert [agent_of_call(c) for c in calls()] == ["claude", "codex"]
    rests = tasks.get(conn, task["id"])
    assert rests["status"] == "queued" and rests["rest_until"]


def test_a_chosen_agent_is_kept_when_its_budget_is_spent(conn, plain_dir, plan, calls,
                                                         make_runner):
    task = tasks.create(conn, "x", plain_dir, agent="claude")
    plan({"exit": 7})
    run_queue(make_runner(), until=time.time() + 60)
    assert [agent_of_call(c) for c in calls()] == ["claude"]
    assert tasks.get(conn, task["id"])["rest_until"]


def test_changing_the_agent_starts_a_fresh_session(conn, plain_dir, plan, calls,
                                                   make_runner):
    task = tasks.create(conn, "x", plain_dir, max_attempts=1)
    plan({"exit": 4, "session_id": "s-1"})
    run_queue(make_runner())
    assert tasks.get(conn, task["id"])["status"] == "attention"
    tasks.update(conn, task["id"], {"agent": "codex"})
    tasks.move(conn, task["id"], "queued")
    plan({"exit": 0, "summary": True})
    run_queue(make_runner())
    assert "--resume-session" not in calls()[1]["args"]
    assert run_rows(conn, task["id"])[1] == ("codex", "done", "agent changed")
