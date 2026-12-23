"""The events action, action-end and say: what a session does (protocol 7)."""

import json
import sys

import pytest

from claude_nightshift import activity, agents, events, session


@pytest.fixture
def written(tmp_path):
    path = tmp_path / "run.events.jsonl"
    events.set_events_file(str(path))

    def read():
        found = [json.loads(line) for line in path.read_text().splitlines()] \
            if path.exists() else []
        for event in found:
            assert event.pop("time") > 0
        return found

    return read


def assistant(*blocks, **fields):
    return {"type": "assistant", "message": {"content": list(blocks)}, **fields}


def tool(name, id="t1", **args):
    return {"type": "tool_use", "id": id, "name": name, "input": args}


def result(id="t1", **fields):
    return {"type": "user", "message": {"content": [
        {"type": "tool_result", "tool_use_id": id, "content": "SECRET", **fields}]}}


def test_an_action_and_its_end(written):
    activity.claude_activity(assistant({"type": "text", "text": " Now the parser. "},
                                       tool("Edit", file_path="/w/src/a.py",
                                            old_string="SECRET", new_string="SECRET")))
    activity.claude_activity(result())
    activity.claude_activity(assistant(tool("Bash", "t2", command="pytest -q\nruff check",
                                            description="Run the tests")))
    activity.claude_activity(result("t2", is_error=True))
    assert written() == [
        {"event": "say", "text": "Now the parser."},
        {"event": "action", "id": "t1", "tool": "Edit", "target": "/w/src/a.py"},
        {"event": "action-end", "id": "t1", "failed": False},
        {"event": "action", "id": "t2", "tool": "Bash", "target": "pytest -q ruff check"},
        {"event": "action-end", "id": "t2", "failed": True}]


@pytest.mark.parametrize("args, target", [
    ({"pattern": "TODO", "path": "src"}, "TODO"),
    ({"notebook_path": "/w/a.ipynb", "new_source": "x"}, "/w/a.ipynb"),
    ({"url": "https://example.org", "prompt": "what is it"}, "https://example.org"),
    ({"description": "Find the callers", "prompt": "long", "subagent_type": "Explore"},
     "Find the callers"),
    ({"todos": [{"content": "x"}]}, ""),
    ({}, ""),
    (None, ""),
])
def test_what_a_tool_works_on(written, args, target):
    activity.claude_activity(assistant({"type": "tool_use", "id": "t", "name": "X",
                                        "input": args}))
    assert written()[0]["target"] == target


def test_long_texts_are_cut(written):
    activity.claude_activity(assistant({"type": "text", "text": "w" * 5000},
                                       tool("Bash", command="c" * 5000)))
    say, action = written()
    assert len(say["text"]) == activity.SAY_LENGTH and say["text"].endswith("...")
    assert len(action["target"]) == activity.TARGET_LENGTH


def test_the_actions_of_an_agent_are_marked(written):
    activity.claude_activity(assistant({"type": "text", "text": "Looking."},
                                       tool("Read", file_path="/w/a"),
                                       parent_tool_use_id="t0"))
    assert [e.get("agent") for e in written()] == [True, True]


@pytest.mark.parametrize("event", [
    {"type": "system", "subtype": "init"},
    {"type": "user", "message": {"content": "the prompt"}},
    {"type": "assistant", "message": None},
    {"type": "assistant", "message": {"content": [None, {"type": "thinking"}]}},
])
def test_other_events_write_nothing(written, event):
    activity.claude_activity(event)
    assert written() == []


def test_codex_actions(written):
    open_items = set()

    def take(kind, **item):
        activity.codex_activity({"type": f"item.{kind}", "item": item}, open_items)

    command = {"id": "i1", "type": "command_execution",
               "command": "/bin/bash -lc 'pytest -q'"}
    take("started", **command, status="in_progress")
    take("completed", **command, status="failed", exit_code=1, aggregated_output="SECRET")
    take("completed", id="i2", type="file_change", status="completed",
         changes=[{"path": "/w/a.py", "kind": "update"}, {"path": "/w/b.py"}])
    take("completed", id="i3", type="mcp_tool_call", server="docs", tool="find")
    take("completed", id="i4", type="reasoning", text="hm")
    take("completed", id="i5", type="agent_message", text="Done.")
    assert open_items == set()
    assert written() == [
        {"event": "action", "id": "i1", "tool": "Bash", "target": "pytest -q"},
        {"event": "action-end", "id": "i1", "failed": True},
        {"event": "action", "id": "i2", "tool": "Edit", "target": "/w/a.py, /w/b.py"},
        {"event": "action-end", "id": "i2", "failed": False},
        {"event": "action", "id": "i3", "tool": "mcp__docs__find", "target": ""},
        {"event": "action-end", "id": "i3", "failed": False},
        {"event": "say", "text": "Done."}]


def run_stream(tmp_path, lines):
    script = tmp_path / "agent.py"
    script.write_text("".join(f"print({json.dumps(json.dumps(line))})\n"
                              for line in lines))
    return session.run_session([sys.executable, str(script)])


def test_a_claude_session_writes_them(written, tmp_path):
    run_stream(tmp_path, [assistant(tool("Read", file_path="/w/a")), result(),
                          {"type": "result", "subtype": "success"}])
    assert [e["event"] for e in written()] == ["action", "action-end"]


def test_a_codex_session_writes_them(written, tmp_path, monkeypatch):
    monkeypatch.setattr(agents, "current_name", lambda: "codex")
    item = {"id": "i1", "type": "command_execution", "command": "ls", "exit_code": 0}
    run_stream(tmp_path, [{"type": "thread.started", "thread_id": "x"},
                          {"type": "item.started", "item": item},
                          {"type": "item.completed", "item": item},
                          {"type": "turn.completed"}])
    assert [e["event"] for e in written()] == ["action", "action-end"]
