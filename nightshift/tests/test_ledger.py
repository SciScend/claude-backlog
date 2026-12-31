import argparse
import json
import multiprocessing
import os
import time

import pytest

from claude_nightshift import agents, cli, control, runner
from claude_nightshift import ledger as ledger_module
from claude_nightshift.budget import Budget, spend_arg
from claude_nightshift.ledger import (
    CONFIRM_SECONDS,
    Ledger,
    ledger_path,
    message_cost,
    read_runs,
)
from claude_nightshift.runner import Outcome, run, spend_watch_thread
from claude_nightshift.session import SessionResult
from claude_nightshift.usage import Usage

RESETS = 1_900_000_000


def reading(pct, resets=RESETS):
    return Usage(weekly_pct=pct, weekly_resets=resets, five_hour_pct=10.0, source="test")


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def load():
    with open(ledger_path()) as f:
        return json.load(f)


def message(msg_id, output, model="claude-sonnet-5-5"):
    return {"id": msg_id, "model": model,
            "usage": {"input_tokens": 0, "output_tokens": output}}


def test_spend_arg():
    assert spend_arg("auto") == "auto"
    assert spend_arg("5") == 5.0
    for bad in ("0", "-1", "101", "lots"):
        with pytest.raises(argparse.ArgumentTypeError):
            spend_arg(bad)


M = 1_000_000


@pytest.mark.parametrize("model, prices", [
    ("claude-opus-5-6", (4, 5, 8, 0.20, 20)),
    ("claude-opus-5-5", (4, 5, 8, 0.20, 20)),
    ("claude-opus-5-20260101", (5, 6.25, 10, 0.50, 25)),
    ("claude-opus-4-5-20251101", (5, 6.25, 10, 0.50, 25)),
    ("claude-sonnet-5-6", (2, 2.50, 4, 0.10, 10)),
    ("claude-sonnet-5", (2, 2.50, 4, 0.20, 10)),
    ("claude-sonnet-4-6", (3, 3.75, 6, 0.30, 15)),
    ("claude-fable-5-2", (8, 10, 16, 0.20, 40)),
    ("claude-fable-5-1", (10, 12.50, 20, 0.25, 50)),
    ("claude-fable-5", (10, 12.50, 20, 1, 50)),
    ("claude-haiku-4-5-20251001", (1, 1.25, 2, 0.10, 5)),
    # The newest version prices the bare name, and versions that are not listed.
    ("opus", (4, 5, 8, 0.20, 20)),
    ("claude-opus-9-1", (4, 5, 8, 0.20, 20)),
    ("claude-opus-5-6[1m]", (4, 5, 8, 0.20, 20)),
    ("something-new", (2, 2.50, 4, 0.10, 10)),
    (None, (2, 2.50, 4, 0.10, 10)),
    ("codex", (3, 3.75, 6, 0.30, 15)),
])
def test_a_message_is_priced_by_its_model(model, prices):
    usages = (
        {"input_tokens": M},
        {"cache_creation_input_tokens": M,
         "cache_creation": {"ephemeral_5m_input_tokens": M}},
        {"cache_creation_input_tokens": M,
         "cache_creation": {"ephemeral_1h_input_tokens": M}},
        {"cache_read_input_tokens": M},
        {"output_tokens": M},
    )
    assert tuple(message_cost(model, u) for u in usages) == pytest.approx(prices)


def test_cache_writes_are_for_five_minutes_unless_it_is_said():
    total = {"cache_creation_input_tokens": M}
    assert message_cost("opus", total) == pytest.approx(5)
    assert message_cost("opus", {**total, "cache_creation": None}) == pytest.approx(5)
    both = {**total, "cache_creation": {"ephemeral_1h_input_tokens": M / 2,
                                        "ephemeral_5m_input_tokens": M / 2}}
    assert message_cost("opus", both) == pytest.approx(4 + 2.5)
    part = {**total, "cache_creation": {"ephemeral_1h_input_tokens": M / 2}}
    assert message_cost("opus", part) == pytest.approx(4 + 2.5)


def test_a_long_prompt_costs_haiku_more():
    usage = {"input_tokens": 40_000, "cache_read_input_tokens": 30_000,
             "cache_creation_input_tokens": 30_000, "output_tokens": 1000}
    short = (40_000 * 0.10 + 30_000 * 0.01 + 30_000 * 0.125 + 1000 * 0.50) / M
    assert message_cost("claude-haiku-5-5", usage) == pytest.approx(short)
    usage["input_tokens"] += 1
    long = (40_001 * 0.50 + 30_000 * 0.05 + 30_000 * 0.625 + 1000 * 2.50) / M
    assert message_cost("claude-haiku-5-5", usage) == pytest.approx(long)


def test_a_message_without_usable_figures_costs_nothing():
    assert message_cost("opus", None) == 0
    assert message_cost("opus", {"input_tokens": "x", "cache_creation": 3}) == 0


def test_a_rise_is_split_by_the_weight_each_run_gained():
    a, b = Ledger("a"), Ledger("b")
    for ledger in (a, b):
        ledger.start(cap=10)
        ledger.session(True)
    a.observe(reading(40))  # first reading: nothing to split yet
    a.message(message("m1", 300_000))
    b.message(message("m2", 100_000))
    a._safe_update(lambda d, r: None)
    b._safe_update(lambda d, r: None)
    a.observe(reading(44))
    assert a.spent == pytest.approx(3)
    assert b.refresh() == pytest.approx(1)


def test_repeated_message_ids_are_counted_once():
    a = Ledger("a")
    a.start()
    a.message(message("m1", 100))
    a.message(message("m1", 300))
    assert a.weight == pytest.approx(message_cost("sonnet", {"output_tokens": 300}))


def test_the_result_cost_replaces_the_estimates():
    a = Ledger("a")
    a.start()
    a.session(True)
    a.message(message("m1", 100))
    a.result({"total_cost_usd": 2.5})
    a.session(False)
    assert a.weight == 2.5


# --- the cost of a conversation that is resumed ---


def save_cost(cost, session_id="s-1"):
    """What Claude Code adds to a conversation's file when a session ends."""
    folder = os.path.join(os.environ["CLAUDE_CONFIG_DIR"], "projects", "-work")
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, session_id + ".jsonl"), "a") as f:
        for line in ({"type": "cost-state", "sessionId": session_id, "totalCostUSD": cost},
                     # Only a text about such a line.
                     {"type": "user", "text": '{"type":"cost-state","totalCostUSD":9999}'}):
            f.write(json.dumps(line, separators=(",", ":")) + "\n")


def work(ledger, resumed, result=None, saved=None, output=100_000, session_id="s-1"):
    """One session: a message, then its result and what Claude saves, if any."""
    ledger.session(True, resumed=resumed)
    ledger.begin(session_id)
    ledger.message(message(f"m{time.monotonic()}", output))
    if result is not None:
        ledger.result({"total_cost_usd": result, "session_id": session_id})
    if saved is not None:
        save_cost(saved, session_id)
    ledger.session(False)


ESTIMATE = message_cost("claude-sonnet-5-5", {"output_tokens": 100_000})


def test_a_resumed_session_adds_only_what_the_cost_rose_by():
    save_cost(24.0)
    save_cost(169.43)
    a = Ledger("a")
    a.start()
    work(a, resumed=True, result=172.70, saved=172.70)
    assert a.weight == pytest.approx(3.27)
    work(a, resumed=True, result=191.49, saved=191.49)
    assert a.weight == pytest.approx(22.06)
    assert read_runs()["a"]["weight"] == pytest.approx(22.06)


def test_a_session_that_was_stopped_counts_with_the_cost_claude_saved():
    a = Ledger("a")
    a.start()
    work(a, resumed=False, saved=5.0)
    assert a.weight == pytest.approx(5)
    work(a, resumed=True, saved=7.5)
    assert a.weight == pytest.approx(7.5)


def test_a_killed_session_keeps_its_estimate_and_is_not_counted_twice():
    save_cost(10.0)
    a = Ledger("a")
    a.start()
    work(a, resumed=True)  # killed: nothing was saved, so Claude goes on from 10
    assert a.weight == pytest.approx(ESTIMATE)
    work(a, resumed=True, result=12.0, saved=12.0)
    assert a.weight == pytest.approx(ESTIMATE + 2)


def test_the_restored_cost_at_the_start_of_a_session_is_not_this_runs():
    """Claude can begin a resumed session with a result of 0 turns."""
    save_cost(50.0)
    a = Ledger("a")
    a.start()
    a.session(True, resumed=True)
    a.begin("s-1")
    a.result({"total_cost_usd": 50.0, "session_id": "s-1"})
    assert a.weight == 0
    a.message(message("m1", 100_000))
    assert a.weight == pytest.approx(ESTIMATE)
    a.result({"total_cost_usd": 53.0, "session_id": "s-1"})
    a.session(False)
    assert a.weight == pytest.approx(3)


def test_without_a_saved_cost_the_count_this_run_saw_last_is_used():
    a = Ledger("a")
    a.start()
    work(a, resumed=False, result=4.0)
    work(a, resumed=True, result=6.0)
    assert a.weight == pytest.approx(6)
    work(a, resumed=True)  # stopped: from here on the count is not known
    work(a, resumed=True, result=9.0)
    assert a.weight == pytest.approx(6 + 2 * ESTIMATE)


def test_when_the_earlier_cost_is_not_known_the_estimate_stays():
    a = Ledger("a")
    a.start()
    a.session(True, resumed=True)
    a.message(message("m1", 100_000))
    a.result({"total_cost_usd": 100.0, "session_id": "s-1"})
    assert a.weight == pytest.approx(ESTIMATE)
    a.message(message("m2", 100_000))
    a.result({"total_cost_usd": 102.5, "session_id": "s-1"})  # known from here on
    a.session(False)
    assert a.weight == pytest.approx(ESTIMATE + 2.5)


def test_a_fresh_session_after_a_resumed_one_counts_in_full():
    """As after a resume that fails, or with a compressed context."""
    save_cost(100.0, "old")
    a = Ledger("a")
    a.start()
    a.session(True, resumed=True)
    a.result({"total_cost_usd": 0, "session_id": "old"})  # no such conversation
    a.session(False)
    assert a.weight == 0
    work(a, resumed=False, result=3.0, saved=3.0, session_id="new")
    assert a.weight == pytest.approx(3)


@pytest.mark.parametrize("text", [
    "", '{"type":"cost-state","totalCos', '{"type":"cost-state"}\n',
    '{"type":"cost-state","totalCostUSD":"x"}\n', '{"type":"user"}\n'])
def test_a_saved_cost_that_cannot_be_read_is_not_known(text):
    folder = os.path.join(os.environ["CLAUDE_CONFIG_DIR"], "projects", "-work")
    os.makedirs(folder)
    with open(os.path.join(folder, "s-1.jsonl"), "w") as f:
        f.write(text)
    assert agents.get("claude").saved_cost("s-1") is None
    assert agents.get("claude").saved_cost("other") is None


def test_without_weight_the_rise_goes_to_the_runs_in_a_session():
    a, b, c = Ledger("a"), Ledger("b"), Ledger("c")
    for ledger in (a, b, c):
        ledger.start()
    a.session(True)
    b.session(True)
    a.observe(reading(40))
    a.observe(reading(42))
    assert a.spent == pytest.approx(1)
    assert b.refresh() == pytest.approx(1)
    assert c.refresh() == 0


def test_a_rise_while_no_run_is_in_a_session_is_nobodys():
    a = Ledger("a")
    a.start()
    a.observe(reading(40))
    a.observe(reading(50))  # the user's own use, between sessions
    assert a.spent == 0


def test_a_small_drop_is_ignored_and_a_weekly_reset_is_not_charged():
    a = Ledger("a")
    a.start()
    a.session(True)
    a.observe(reading(40))
    a.observe(reading(39))  # another source, a point lower
    a.observe(reading(41))
    assert a.spent == pytest.approx(1)
    a.observe(reading(2, resets=RESETS + 7 * 86400))
    a.observe(reading(3, resets=RESETS + 7 * 86400))
    assert a.spent == pytest.approx(2)


def test_a_lower_reading_of_the_same_week_does_not_give_the_budget_back():
    a = Ledger("a")
    a.start()
    a.session(True)
    spent = []
    for pct in (40, 60, 54, 60):
        a.observe(reading(pct))
        spent.append(a.week()["keys"]["a"]["spent"])
    assert spent == [0, 20, 20, 20]
    assert a.last_reading()["weekly_pct"] == 60


@pytest.mark.parametrize("before, after", [(None, RESETS), (RESETS, None), (None, None)])
def test_without_a_reset_time_a_large_drop_is_a_new_week_once_confirmed(before, after):
    clock = Clock()
    a = Ledger("a", clock=clock)
    a.start()
    a.session(True)
    a.observe(reading(40, before))
    a.observe(reading(60, before))
    a.observe(reading(54, after))
    assert a.week()["keys"]["a"]["spent"] == 20
    clock.now += CONFIRM_SECONDS
    a.observe(reading(54, after))
    assert a.week()["keys"]["a"]["spent"] == 0


def test_a_figure_without_a_reset_time_after_the_reset_is_a_new_week():
    clock = Clock()
    a = Ledger("a", clock=clock)
    a.start()
    a.observe(reading(60, clock.now + 100))
    clock.now += 101
    a.observe(reading(1, None))
    assert a.last_reading()["weekly_pct"] == 1


# --- a reset before its time (the user can reset the usage; the reset time stays) ---


def both(pct, source="claude /usage"):
    return Usage(weekly_pct=pct, weekly_resets=RESETS, five_hour_pct=pct,
                 five_hour_resets=RESETS, source=source)


@pytest.fixture
def worked():
    """A task that brought the week and the window from 40% to 88%, and its clock."""
    clock = Clock()
    a = Ledger("a", clock=clock)
    a.start()
    a.session(True)
    a.observe(both(40))
    a.observe(both(88))
    return a, clock


def figures(ledger):
    last, spent = ledger.last_reading(), ledger.week()["keys"]["a"]
    return (last["weekly_pct"], last["five_hour_pct"], spent["spent"],
            spent["window_spent"])


def test_an_early_reset_counts_once_the_endpoint_said_it_twice(worked):
    a, clock = worked
    a.observe(both(1))
    assert figures(a) == (88, 88, 48, 48), "one low figure may be wrong"
    assert a.drop_wait() == CONFIRM_SECONDS
    clock.now += CONFIRM_SECONDS - 1
    a.observe(both(1))
    assert figures(a) == (88, 88, 48, 48), "too soon after the first"
    clock.now += 1
    a.observe(both(3))
    assert figures(a) == (3, 3, 0, 0)
    assert a.drop_wait() is None
    assert a.last_reading()["weekly_resets"] == RESETS
    a.observe(both(7))
    assert figures(a) == (7, 7, 4, 4), "it counts on from there"


def test_a_wrong_low_figure_is_forgotten_when_the_high_one_is_said_again(worked):
    a, clock = worked
    for pct in (1, 88, 1, 87, 1):
        a.observe(both(pct))
        clock.now += CONFIRM_SECONDS
        assert figures(a) == (88, 88, 48, 48)


def test_the_stream_neither_begins_nor_confirms_a_drop(worked):
    a, clock = worked
    for _ in range(3):
        a.observe(both(1, "stream"))
        clock.now += CONFIRM_SECONDS
    assert figures(a) == (88, 88, 48, 48) and a.drop_wait() is None
    a.observe(both(1))
    clock.now += CONFIRM_SECONDS
    a.observe(both(1, "stream"))
    assert figures(a) == (88, 88, 48, 48)


def test_the_highest_of_the_low_figures_counts(worked):
    a, clock = worked
    a.observe(both(6))
    clock.now += CONFIRM_SECONDS
    a.observe(both(2))
    assert figures(a)[:2] == (6, 6)


def test_a_higher_figure_counts_at_once_also_after_a_low_one(worked):
    a, clock = worked
    a.observe(both(1))
    a.observe(both(93, "stream"))
    assert figures(a) == (93, 93, 53, 53)
    clock.now += CONFIRM_SECONDS
    a.observe(both(1))
    assert figures(a)[:2] == (93, 93), "it counts from the first one again"


def test_the_ledgers_own_reading_is_no_new_one(worked):
    a, clock = worked
    a.observe(both(1))
    clock.now += CONFIRM_SECONDS
    seen = a.last_reading()
    a.observe(both(88, "ledger"))
    assert a.last_reading() == seen, "it did not get younger"
    a.observe(both(1))
    assert figures(a)[:2] == (1, 1), "nor did it speak against the reset"


def test_times_noted_while_the_clock_was_wrong_do_not_count():
    clock = Clock()
    a, b = Ledger("a", clock=clock), Ledger("b", clock=clock)
    clock.now += 3 * 86400
    assert a.claim_request(120)
    clock.now -= 3 * 86400
    assert b.claim_request(120), "the claim is still to come"
    assert not a.claim_request(120), "this one counts"

    clock.now += 3 * 86400
    a.observe(reading(40))
    clock.now -= 3 * 86400 - 200
    assert b.recent_reading(120) is None, "nobody knows how old it is"
    # Claude's stream goes on, but the answer to a request is still to come.
    a.observe(Usage(weekly_pct=41.0, weekly_resets=RESETS, source="stream"))
    assert b.recent_reading(120).weekly_pct == 41
    assert b.recent_reading(120).five_hour_pct is None
    assert b.claim_request(120)


def test_finished_runs_take_no_share_and_are_listed_as_finished():
    a, b = Ledger("a"), Ledger("b")
    a.start()
    b.start(cap=4)
    b.session(True)
    b.finish()
    a.session(True)
    a.observe(reading(10))
    a.observe(reading(12))
    assert a.spent == pytest.approx(2)
    runs = read_runs()
    assert runs["b"] == {"spent": 0, "week_spent": 0, "cap": 4, "key": "b", "budget": None,
                         "window_spent": 0, "window_total": 0, "weight": 0,
                         "model": None, "window_budget": None, "use_leftover": False, "retry_at": None, "active": False,
                         "windows": 0,
                         "finished": True, "agent": "claude"}
    assert runs["a"]["active"] and not runs["a"]["finished"]


def test_old_finished_runs_are_pruned():
    clock = Clock()
    a = Ledger("a", clock=clock)
    a.start()
    a.finish()
    clock.now += 8 * 86400
    Ledger("b", clock=clock).start()
    assert set(read_runs()) == {"b"}


def test_a_corrupt_ledger_starts_over():
    path = ledger_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write("{oops")
    a = Ledger("a")
    a.start(cap=3)
    assert load()["runs"]["a"]["cap"] == 3


# The budget


def test_auto_spend_splits_what_is_left_below_the_threshold():
    ledger = Ledger("a")
    ledger.start()
    budget = Budget(60, spend="auto", spend_share=2, ledger=ledger)
    budget.plan(reading(40))
    assert budget.spend_cap == 10
    assert read_runs()["a"]["cap"] == 10


def test_a_spent_budget_refuses_the_next_session_with_run_budget():
    ledger = Ledger("a")
    ledger.start()
    budget = Budget(90, spend=2, ledger=ledger)
    ledger.session(True)
    ledger.observe(reading(40))
    assert budget.check(reading(41))[0]
    ledger.observe(reading(42))
    allowed, reason = budget.check(reading(42))
    assert not allowed
    assert "spend budget used" in reason
    assert budget.stop_kind == "run_budget"


def test_the_threshold_wins_over_the_spend_budget():
    ledger = Ledger("a")
    ledger.start()
    budget = Budget(40, spend="auto", ledger=ledger)
    budget.plan(reading(45))
    assert not budget.check(reading(45))[0]
    assert budget.stop_kind == "weekly_limit"


def test_run_counts_the_session_and_stops_at_the_budget(monkeypatch):
    monkeypatch.setattr(control, "interruptible_sleep", lambda secs: False)
    monkeypatch.setattr(runner, "fetch_usage", lambda *a, **k: reading(40))
    seen = {}

    def fake_session(cmd, structured=True, ledger=None):
        seen["active"] = read_runs()["a"]["active"]
        ledger.message(message("m1", 1000))
        s = SessionResult()
        s.usage = reading(43)
        ledger.observe(s.usage)
        s.returncode = 1
        s.result = {"subtype": "error_max_turns"}
        return s

    monkeypatch.setattr(runner, "run_session", fake_session)
    ledger = Ledger("a")
    ledger.start()
    budget = Budget(90, spend=3, ledger=ledger)
    assert run(["claude", "-p", "x"], budget) == Outcome.RUN_BUDGET
    assert seen["active"]
    assert ledger.spent == pytest.approx(3)


def test_the_watcher_stops_a_session_that_runs_past_the_budget(monkeypatch):
    ledger = Ledger("a")
    ledger.start()
    ledger.session(True)
    ledger.observe(reading(40))
    budget = Budget(90, spend=1, ledger=ledger)
    sleeps = iter([False, True])
    monkeypatch.setattr(control, "interruptible_sleep", lambda secs: next(sleeps))
    monkeypatch.setattr(control, "get_current_process", lambda: object())
    killed = []
    monkeypatch.setattr(control, "terminate_process", lambda proc: killed.append(proc))
    monkeypatch.setattr(runner, "fetch_usage", lambda *a, **k: reading(42))
    data = load()
    data["last"]["at"] -= 1000  # old enough to ask the endpoint
    with open(ledger_path(), "w") as f:
        json.dump(data, f)
    spend_watch_thread(budget, 60)
    assert killed
    assert control.stop_kind() == "run_budget"


# The CLI


def test_spend_needs_a_run_id(capsys):
    with pytest.raises(SystemExit):
        cli.main(["--spend", "5", "task"])


def test_cli_registers_and_finishes_the_run(monkeypatch):
    monkeypatch.setattr(cli, "install_sigint_handler", lambda: None)
    seen = {}

    def fake_run(cmd, budget, **kwargs):
        seen["cap"] = budget.spend_cap
        seen["runs"] = read_runs()
        return Outcome.COMPLETED

    monkeypatch.setattr(cli, "run", fake_run)
    monkeypatch.setattr(cli.threading, "Thread", lambda **k: type(
        "T", (), {"start": lambda self: None})())
    assert cli.main(["--run-id", "t1", "--spend", "4", "task"]) == 0
    assert seen["cap"] == 4
    assert "t1" in seen["runs"]
    assert read_runs()["t1"]["finished"]


def test_usage_json_lists_the_runs(monkeypatch, capsys):
    Ledger("t1").start(cap=5)
    monkeypatch.setattr(cli, "fetch_usage", lambda attempts=3: reading(40))
    assert cli.main(["--usage-json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["runs"]["t1"]["cap"] == 5


def test_runs_json_reads_only_the_ledger(monkeypatch, capsys):
    Ledger("t2").start(cap=2)
    monkeypatch.setattr(cli, "fetch_usage", lambda attempts=3: pytest.fail("no network"))
    assert cli.main(["--runs-json"]) == 0
    assert json.loads(capsys.readouterr().out)["t2"]["cap"] == 2


# --- the week: per key, reset at the weekly reset -----------------------------


def test_runs_of_one_key_add_up_for_the_week_and_start_again_at_the_reset():
    first = Ledger("t-1", key="t")
    first.start()
    first.set_task(10, False)
    first.session(True)
    first.observe(reading(10))
    first.observe(reading(14))
    first.session(False)
    first.finish()
    second = Ledger("t-2", key="t")
    second.start()
    second.set_task(10, False)
    second.session(True)
    second.observe(reading(17))
    week = second.week()
    assert week["keys"]["t"]["spent"] == pytest.approx(7)
    assert week["keys"]["t"]["budget"] == 10
    assert week["tasks"] == pytest.approx(7)
    assert week["overspent"] == 0
    assert first.spent == pytest.approx(4)  # what the run spent, all weeks
    second.observe(reading(1, resets=RESETS + 7 * 86400))
    assert second.week()["keys"]["t"]["spent"] == 0
    assert read_runs()["t-2"]["spent"] == pytest.approx(3)


def test_spending_past_the_budget_counts_as_overspent():
    a = Ledger("a", key="a")
    a.start()
    a.set_task(2, True)
    a.session(True)
    a.observe(reading(10))
    a.observe(reading(15))
    week = a.week()
    assert week["overspent"] == pytest.approx(3)
    assert read_runs()["a"]["use_leftover"] is True


def test_the_retry_time_is_in_the_ledger():
    a = Ledger("a")
    a.start()
    a.set_retry_at(1234.0)
    assert read_runs()["a"]["retry_at"] == 1234.0


# --- what a wrapper keeps: all windows, the weight, the model -----------------------


def window(five, resets, weekly=10.0):
    return Usage(weekly_pct=weekly, weekly_resets=RESETS, five_hour_pct=five,
                 five_hour_resets=resets, source="test")


def test_a_run_over_two_windows_keeps_the_percent_of_both():
    clock = Clock()
    a = Ledger("a", clock=clock)
    a.start()
    a.session(True)
    a.observe(window(10, clock.now + 5000))
    a.observe(window(50, clock.now + 5000))
    clock.now += 6000
    a.observe(window(5, clock.now + 18000))
    a.observe(window(30, clock.now + 18000))
    entry = load()["runs"]["a"]
    assert entry["window_spent"] == pytest.approx(25)
    assert read_runs()["a"]["window_total"] == pytest.approx(65)


def test_a_run_from_before_the_total_was_kept_has_none():
    a = Ledger("a")
    a.start()
    a.session(True)
    data = load()
    del data["runs"]["a"]["window_total"]
    with open(ledger_path(), "w") as f:
        json.dump(data, f)
    a.observe(window(10, RESETS))
    a.observe(window(20, RESETS))
    assert read_runs()["a"]["window_total"] is None


def test_the_runs_give_the_weight_and_the_model():
    a = Ledger("a")
    a.start()
    a.set_model("claude-opus-5-6")
    a.set_model(None)
    a.session(True)
    a.message(message("m1", 1000))
    a.result({"total_cost_usd": 1.25})
    a.session(False)
    a.finish()
    run = read_runs()["a"]
    assert run["weight"] == 1.25 and run["model"] == "claude-opus-5-6"


# --- --usage-request ----------------------------------------------------------------


def ask(capsys, *args):
    code = cli.main(["--usage-json", *args])
    return code, json.loads(capsys.readouterr().out)


def test_never_prints_the_last_reading_without_a_request(monkeypatch, capsys):
    monkeypatch.setattr(cli, "fetch_usage", lambda **k: pytest.fail("no request"))
    code, data = ask(capsys, "--usage-request", "never")
    assert code == 5 and data["requested"] is False
    clock = Clock()
    clock.now = time.time() - 3000  # old, but its windows are open
    a = Ledger("a", clock=clock)
    a.start()
    a.observe(window(30, time.time() + 600, weekly=20))
    clock.now += 1000
    a.observe(Usage(five_hour_pct=40.0, five_hour_resets=time.time() + 600,
                    source="stream"))
    code, data = ask(capsys, "--usage-request", "never", "--reserve", "50", "-t", "100")
    assert code == 0 and data["requested"] is False
    assert (data["weekly_pct"], data["five_hour_pct"]) == (20, 40)
    assert data["five_hour_at"] == pytest.approx(clock.now)
    assert data["weekly_at"] == pytest.approx(clock.now - 1000)
    assert data["shares"]["ceiling"] < 100 and data["window_cost"] > 0


def test_never_leaves_a_window_out_that_is_over(monkeypatch, capsys):
    monkeypatch.setattr(cli, "fetch_usage", lambda **k: pytest.fail("no request"))
    clock = Clock()
    clock.now = time.time() - 3000
    Ledger("a", clock=clock).observe(window(30, time.time() - 5, weekly=20))
    code, data = ask(capsys, "--usage-request", "never")
    assert code == 0
    assert data["five_hour_pct"] is None and data["five_hour_at"] is None
    assert data["weekly_pct"] == 20


def test_shared_asks_once_and_leaves_the_answer_for_the_runs(monkeypatch, capsys):
    asked = []
    monkeypatch.setattr(cli, "fetch_usage", lambda attempts=3: (
        asked.append(1), window(30, time.time() + 600))[1])
    code, data = ask(capsys, "--usage-request", "shared")
    assert code == 0 and data["requested"] is True and data["five_hour_pct"] == 30
    assert ask(capsys, "--usage-request", "shared")[1]["requested"] is False
    assert len(asked) == 1
    assert read_runs() == {}, "it is no run"
    assert Ledger("b").recent_reading(120).five_hour_pct == 30
    assert not Ledger("b").claim_request(120)


def test_the_default_leaves_its_answer_for_the_runs_and_prints_what_holds(
        monkeypatch, capsys):
    answers = iter([88, 1])
    monkeypatch.setattr(cli, "fetch_usage", lambda attempts=3: window(
        30, time.time() + 600, weekly=next(answers)))
    assert ask(capsys, "--usage-max-age", "0")[1]["weekly_pct"] == 88
    code, data = ask(capsys, "--usage-max-age", "0")
    assert code == 0 and data["requested"] is True
    assert data["weekly_pct"] == 88, "a much lower figure waits to be confirmed"
    assert load()["drops"]["weekly"]["pct"] == 1


def test_shared_does_not_ask_right_after_somebody_else(monkeypatch, capsys):
    monkeypatch.setattr(cli, "fetch_usage", lambda **k: pytest.fail("no request"))
    assert Ledger("a").claim_request(120)  # its answer is not there yet, or it failed
    code, data = ask(capsys, "--usage-request", "shared")
    assert code == 5 and data["requested"] is False


def test_a_failed_shared_request_says_that_it_asked(monkeypatch, capsys):
    monkeypatch.setattr(cli, "fetch_usage", lambda attempts=3: None)
    code, data = ask(capsys, "--usage-request", "shared")
    assert code == 5 and data["requested"] is True


def test_a_failed_request_says_whether_there_was_no_answer(monkeypatch, capsys):
    from claude_nightshift import usage

    def fail(error):
        def fetch():
            raise error
        monkeypatch.setattr(usage, "fetch_usage_claude", fetch)

    fail(ConnectionError("no network"))
    code, data = ask(capsys)
    assert code == 5 and data["unreachable"] is True
    fail(RuntimeError("rate limited"))
    code, data = ask(capsys)
    assert code == 5 and data["unreachable"] is False


def _start_with_others(name, barrier):
    """A run in a process of its own that takes a while between reading and writing."""
    real = ledger_module._load

    def slow_load(path):
        found = real(path)
        time.sleep(0.05)
        return found

    ledger_module._load = slow_load
    barrier.wait()
    Ledger(name).session(True)


def test_runs_in_several_processes_do_not_lose_each_others_entries():
    """Each writes the whole file again, so without the lock the last one wins."""
    fork = multiprocessing.get_context("fork")
    names = [f"run-{number}" for number in range(5)]
    barrier = fork.Barrier(len(names))
    processes = [fork.Process(target=_start_with_others, args=(name, barrier))
                 for name in names]
    for process in processes:
        process.start()
    for process in processes:
        process.join(30)
        assert process.exitcode == 0
    assert sorted(load()["runs"]) == names
