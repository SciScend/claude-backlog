"""Claude's usage: Claude Code fetches it (``claude -p "/usage"``), nightshift reads
what it saved. The text and the exit code of the command say nothing: without a
network it prints old figures and reports success."""

import copy
import datetime
import json
import sys
import time

import pytest

from claude_nightshift import cli
from claude_nightshift import usage as usage_mod
from claude_nightshift.usage import Usage, parse_saved_usage

NOW = 1_798_299_600.0

# What Claude Code 2.1.358 saves in ~/.claude.json (abridged).
SAVED = {"cachedUsageUtilization": {
    "fetchedAtMs": 1_798_299_578_801,
    "accountUuid": "00000000-0000-0000-0000-000000000000",
    "utilization": {
        "five_hour": {"utilization": 63, "utilization_precise": 62.2,
                      "resets_at": "2026-12-26T16:40:00+00:00", "limit_dollars": None},
        "seven_day": {"utilization": 44, "utilization_precise": 43.1,
                      "resets_at": "2026-12-29T06:00:00+00:00", "limit_dollars": None},
        "seven_day_opus": None,
    },
}}


def saved(fetched_ago=20.0, now=NOW, **windows):
    state = copy.deepcopy(SAVED)
    entry = state["cachedUsageUtilization"]
    entry["fetchedAtMs"] = int((now - fetched_ago) * 1000)
    entry["utilization"].update(windows)
    return state


def iso(epoch):
    return datetime.datetime.fromtimestamp(epoch, datetime.timezone.utc).isoformat()


def test_usage_describe():
    assert Usage(weekly_pct=41.4, five_hour_pct=12, source="x").describe() == (
        "5h 12%, 7d 41% (via x)"
    )
    assert Usage(source="x").describe() == "no data (via x)"


def test_the_saved_figures_are_read():
    usage = parse_saved_usage(SAVED, NOW)
    assert (usage.five_hour_pct, usage.weekly_pct) == (62.2, 43.1)
    assert usage.five_hour_resets == 1_798_303_200
    assert usage.weekly_resets == 1_798_524_000
    assert usage.observed_at == pytest.approx(1_798_299_578.801)


def test_whole_percents_do_when_there_are_no_precise_ones():
    usage = parse_saved_usage(saved(seven_day={"utilization": 44, "resets_at": None}), NOW)
    assert usage.weekly_pct == 44 and usage.weekly_resets is None


@pytest.mark.parametrize("age", [usage_mod.SAVED_MAX_AGE + 1, 58 * 60, 86400, -3600])
def test_old_figures_are_not_a_reading(age):
    with pytest.raises(ConnectionError, match="no new usage figures"):
        parse_saved_usage(saved(age), NOW)


def test_figures_from_before_a_reset_are_not_a_reading():
    over = {"utilization": 100, "resets_at": iso(NOW - 5)}
    with pytest.raises(ConnectionError, match="before the reset") as error:
        parse_saved_usage(saved(20, five_hour=over), NOW)
    # Claude Code fetches new ones once these are about a minute old.
    assert error.value.wait == pytest.approx(usage_mod.SAVED_REUSED_FOR - 20)


@pytest.mark.parametrize("state", [
    {}, [], None,
    {"cachedUsageUtilization": "63%"},
    {"cachedUsageUtilization": {"utilization": {}}},
    {"cachedUsageUtilization": {"fetchedAtMs": NOW * 1000}},
    saved(five_hour=None, seven_day=None),
    saved(five_hour=63),
    saved(seven_day={"used": 44}),
    saved(seven_day={"utilization": "many"}),
    saved(seven_day={"utilization": -1}),
    saved(seven_day={"utilization": 44, "resets_at": "Dec 29, 8am"}),
])
def test_an_unknown_format_is_never_guessed(state):
    with pytest.raises(RuntimeError):
        parse_saved_usage(state, NOW)


# The whole way, with a stand-in for the claude command.


def claude_saves(monkeypatch, state, code=0):
    """The command writes ``state`` (None: nothing) and ends with ``code``."""
    path = usage_mod.state_path()
    script = ("import os, sys\n"
              f"path, text = {path!r}, {json.dumps(state)!r}\n"
              "if text != 'null':\n"
              "    os.makedirs(os.path.dirname(path), exist_ok=True)\n"
              "    open(path, 'w').write(text)\n"
              "print('Current session: 63% used')\n"
              f"sys.exit({code})\n")
    monkeypatch.setattr(usage_mod, "USAGE_COMMAND", [sys.executable, "-c", script])


def fresh(ago=1.0):
    now = time.time()
    return saved(ago, now,
                 five_hour={"utilization": 63, "utilization_precise": 62.2,
                            "resets_at": iso(now + 3600)},
                 seven_day={"utilization": 44, "utilization_precise": 43.1,
                            "resets_at": iso(now + 86400)})


def test_fetch_usage_reads_what_claude_code_saved(monkeypatch):
    claude_saves(monkeypatch, fresh())
    usage = usage_mod.fetch_usage(attempts=1)
    assert (usage.five_hour_pct, usage.weekly_pct) == (62.2, 43.1)
    assert usage.source == "claude /usage"


def test_success_with_old_figures_is_no_answer(monkeypatch, capsys):
    claude_saves(monkeypatch, fresh(ago=600))
    assert cli.main(["--usage-json"]) == 5
    data = json.loads(capsys.readouterr().out)
    assert "no answer" in data["error"] and "online" in data["error"]
    assert "weekly_pct" not in data


def test_an_unknown_format_is_told(monkeypatch, capsys):
    claude_saves(monkeypatch, {"cachedUsageUtilization": {"new": 1}})
    assert cli.main(["--usage-json"]) == 5
    assert "format" in json.loads(capsys.readouterr().out)["error"]


def test_without_saved_figures_the_reason_is_told(monkeypatch):
    claude_saves(monkeypatch, None, code=1)
    assert usage_mod.fetch_usage(attempts=1) is None
    assert "logged in" in usage_mod.usage_error()
    assert not usage_mod.usage_unreachable()


def test_a_missing_claude_command_is_told(monkeypatch):
    monkeypatch.setattr(usage_mod, "USAGE_COMMAND", ["no-such-claude-command"])
    assert usage_mod.fetch_usage(attempts=1) is None
    assert "not installed" in usage_mod.usage_error()
    assert not usage_mod.usage_unreachable()


def test_a_claude_that_hangs_is_no_answer(monkeypatch):
    monkeypatch.setattr(usage_mod, "USAGE_COMMAND", ["sleep", "30"])
    with pytest.raises(ConnectionError):
        usage_mod.fetch_usage_claude(timeout=0.2)


def test_after_a_reset_it_waits_for_new_figures(monkeypatch):
    now = time.time()
    reading, waits = Usage(weekly_pct=1.0, source="claude /usage"), []
    over = saved(10, now, five_hour={"utilization": 100, "resets_at": iso(now - 2)})

    def fetch():
        return reading if waits else parse_saved_usage(over)

    monkeypatch.setattr(usage_mod, "fetch_usage_claude", fetch)
    monkeypatch.setattr(usage_mod, "interruptible_sleep", lambda s: waits.append(s))
    assert usage_mod.fetch_usage() is reading
    assert len(waits) == 1 and 50 < waits[0] <= usage_mod.SAVED_REUSED_FOR


def test_the_state_file_follows_claude_config_dir(monkeypatch):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", "/somewhere")
    assert usage_mod.state_path() == "/somewhere/.claude.json"
    monkeypatch.delenv("CLAUDE_CONFIG_DIR")
    monkeypatch.setenv("HOME", "/home/me")
    assert usage_mod.state_path() == "/home/me/.claude.json"
