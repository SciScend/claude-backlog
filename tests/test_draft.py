import datetime
import json
import sys
import time
from pathlib import Path

import pytest

from claude_backlog import db, draft, settings

FAKE = Path(__file__).with_name("fake_claude.py")


@pytest.fixture(autouse=True)
def fake_claude(monkeypatch, tmp_path):
    monkeypatch.setenv(draft.CLAUDE_ENV, f"{sys.executable} {FAKE}")
    monkeypatch.setenv("FAKE_CLAUDE_ARGS", str(tmp_path / "claude-args.json"))


@pytest.fixture
def claude_call(tmp_path):
    """What the fake claude was called with: args, cwd and request."""
    return lambda: json.loads((tmp_path / "claude-args.json").read_text())


def test_request_holds_the_description_the_pack_and_the_template():
    text = draft.build_request("Make imports fast", settings.PROMPT_TEMPLATE, "/p/app",
                               "## Files (1)\nmain.py\n")
    assert "<description>\nMake imports fast\n</description>" in text
    assert "<project>\n## Files (1)\nmain.py\n</project>" in text
    assert "## When unsure" in text
    assert "/p/app" in text
    assert "the default is to assume and go on" in text


def test_command_has_no_tools_and_the_model_and_effort():
    cmd = draft.command("sonnet", "low")
    assert cmd[cmd.index("--tools") + 1] == ""
    assert "--strict-mcp-config" in cmd
    assert "--no-session-persistence" in cmd
    assert cmd[cmd.index("--output-format") + 1] == "json"
    assert json.loads(cmd[cmd.index("--json-schema") + 1]) == draft.SCHEMA
    assert cmd[cmd.index("--model") + 1] == "sonnet"
    assert cmd[cmd.index("--effort") + 1] == "low"
    cmd = draft.command("", "")
    assert "--model" not in cmd and "--effort" not in cmd


def test_draft_is_one_call_with_the_pack(repo, claude_call):
    (repo / "importer.py").write_text("def load():\n    pass\n")
    result = draft.draft("Make imports in importer.py fast", str(repo),
                         settings.PROMPT_TEMPLATE, "haiku", "medium")
    assert result["prompt"] == f"## Goal\nDone in {repo}.\n"
    assert result["title"] == "Speed up imports"
    assert result["questions"] == [
        {"question": "Keep the old format?", "assumption": "Yes, it stays.",
         "blocking": False},
        *({"question": f"Q{i}", "assumption": f"A{i}", "blocking": False}
          for i in range(2, 6)),
    ]
    call = claude_call()
    assert call["cwd"] == str(repo)
    args = call["args"]
    assert args[args.index("--tools") + 1] == ""
    assert args[args.index("--model") + 1] == "haiku"
    assert args[args.index("--effort") + 1] == "medium"
    assert "<description>\nMake imports in importer.py fast\n</description>" \
        in call["request"]
    assert "## README.md\nhello" in call["request"]


def test_draft_uses_the_draft_settings(repo, claude_call):
    conn = db.connect()
    conf = settings.get_all(conn)
    assert (conf["draft_model"], conf["draft_effort"]) == ("sonnet", "low")
    draft.draft("x", str(repo), "", conf["draft_model"], conf["draft_effort"])
    args = claude_call()["args"]
    assert args[args.index("--model") + 1] == "sonnet"
    assert args[args.index("--effort") + 1] == "low"
    conf = settings.update(conn, {"draft_model": "", "draft_effort": ""})
    draft.draft("x", str(repo), "", conf["draft_model"], conf["draft_effort"])
    args = claude_call()["args"]
    assert "--model" not in args and "--effort" not in args
    # Any model of the list, also an older one by its full name.
    for name in ("fable", "claude-opus-5-5"):
        assert settings.update(conn, {"draft_model": name})["draft_model"] == name
    with pytest.raises(ValueError):
        settings.update(conn, {"draft_model": 5})
    with pytest.raises(ValueError):
        settings.update(conn, {"draft_effort": "huge"})
    conn.close()


def test_blocking_questions(plain_dir, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "blocking")
    result = draft.draft("Store the tasks", str(plain_dir), "")
    assert result["questions"] == [{"question": "Which database?",
                                    "assumption": "SQLite.", "blocking": True}]


def test_draft_errors(plain_dir, monkeypatch):
    with pytest.raises(draft.DraftError, match="Describe"):
        draft.draft("  ", str(plain_dir), "")
    with pytest.raises(draft.DraftError, match="does not exist"):
        draft.draft("x", str(plain_dir / "missing"), "")
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "error")
    with pytest.raises(draft.DraftError, match="usage limit"):
        draft.draft("x", str(plain_dir), "")
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "garbage")
    with pytest.raises(draft.DraftError, match="something went wrong"):
        draft.draft("x", str(plain_dir), "")
    monkeypatch.setenv(draft.CLAUDE_ENV, "/nonexistent/claude")
    with pytest.raises(draft.DraftError, match="not installed"):
        draft.draft("x", str(plain_dir), "")


def test_a_usage_limit_is_drafted_again_after_the_reset(plain_dir, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "limit")
    reset = (datetime.datetime.now() + datetime.timedelta(hours=2)).replace(
        second=0, microsecond=0)
    clock = reset.strftime("%I:%M%p").lstrip("0").lower()
    monkeypatch.setenv("FAKE_CLAUDE_LIMIT",
                       f"You've hit your session limit - resets {clock} (Europe/Sofia)")
    with pytest.raises(draft.DraftError, match="session limit") as caught:
        draft.draft("x", str(plain_dir), "")
    assert caught.value.retry_at == reset.timestamp() + draft.RESET_MARGIN


def test_a_usage_limit_without_a_reset_time_is_drafted_again_later(plain_dir,
                                                                    monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "limit")
    before = time.time()
    with pytest.raises(draft.DraftError) as caught:
        draft.draft("x", str(plain_dir), "")
    assert before + draft.LIMIT_RETRY <= caught.value.retry_at <= \
        time.time() + draft.LIMIT_RETRY


def test_other_failures_are_not_drafted_again(plain_dir, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "error")
    with pytest.raises(draft.DraftError) as caught:
        draft.draft("x", str(plain_dir), "")
    assert caught.value.retry_at is None


SONNET, HAIKU = "claude-sonnet-5-6", "claude-haiku-5-5"


@pytest.mark.parametrize("usage, asked, writer", [
    ({SONNET: {"outputTokens": 9}}, "", SONNET),
    ({HAIKU: {"outputTokens": 900}, SONNET: {"outputTokens": 9}}, "sonnet", SONNET),
    ({SONNET: {"outputTokens": 9}, HAIKU: {"outputTokens": 900}}, "", HAIKU),
    ({SONNET: {"outputTokens": 9}, HAIKU: {"outputTokens": 900}}, "opus", HAIKU),
    ("none", "sonnet", "sonnet"),
    ("none", "", "claude"),
    # Not as expected: no reason for the draft to fail.
    ({}, "sonnet", "sonnet"),
    ([SONNET], "sonnet", "sonnet"),
    ({SONNET: None, HAIKU: {"outputTokens": "many"}}, "sonnet", SONNET),
])
def test_the_draft_names_the_model_that_wrote_it(plain_dir, monkeypatch, usage, asked,
                                                 writer):
    monkeypatch.setenv("FAKE_CLAUDE_USAGE",
                       usage if usage == "none" else json.dumps(usage))
    result = draft.draft("x", str(plain_dir), "", asked, "low")
    assert (result["written_by"], result["written_effort"]) == (writer, "low")
