"""What a session does, for the events file: ``action``, ``action-end``, ``say``.

Only the name of a tool and one line about what it works on: never what a
tool gave back, and never the content of a file.
"""

from __future__ import annotations

import os.path
import shlex

from claude_nightshift import events

__all__ = ["claude_activity", "codex_activity"]

TARGET_LENGTH = 300
SAY_LENGTH = 600

# What a tool works on, the first of these that its input has.
_TARGET_KEYS = ("command", "file_path", "notebook_path", "pattern", "path", "url",
                "query", "skill", "description", "subject", "task_id")


def _cut(text, length) -> str:
    text = str(text)
    return text if len(text) <= length else text[:length - 3] + "..."


def _line(value) -> str:
    """One line, whatever the value is."""
    return _cut(" ".join(str(value or "").split()), TARGET_LENGTH)


def _say(text, **fields) -> None:
    text = str(text or "").strip()
    if text:
        events.emit("say", text=_cut(text, SAY_LENGTH), **fields)


def _claude_target(args) -> str:
    if not isinstance(args, dict):
        return ""
    return _line(next((args[key] for key in _TARGET_KEYS if args.get(key)), ""))


def claude_activity(event) -> None:
    """The events for one stream-json event of ``claude``."""
    if event.get("type") not in ("assistant", "user"):
        return
    content = (event.get("message") or {}).get("content")
    if not isinstance(content, list):
        return
    # Of an agent that the session started, not of the session itself.
    fields = {"agent": True} if event.get("parent_tool_use_id") else {}
    for block in content:
        if not isinstance(block, dict):
            continue
        kind = block.get("type")
        if event["type"] == "assistant" and kind == "text":
            _say(block.get("text"), **fields)
        elif event["type"] == "assistant" and kind == "tool_use":
            events.emit("action", id=str(block.get("id") or ""),
                        tool=str(block.get("name") or "tool"),
                        target=_claude_target(block.get("input")), **fields)
        elif event["type"] == "user" and kind == "tool_result":
            events.emit("action-end", id=str(block.get("tool_use_id") or ""),
                        failed=bool(block.get("is_error")))


def _codex_command(command) -> str:
    """The command itself, without the shell Codex runs it in."""
    if isinstance(command, list):
        parts = [str(part) for part in command]
    else:
        try:
            parts = shlex.split(str(command or ""))
        except ValueError:
            return _line(command)
    if (len(parts) == 3 and os.path.basename(parts[0]) in ("bash", "sh", "zsh")
            and parts[1] in ("-c", "-lc")):
        return _line(parts[2])
    return _line(command if not isinstance(command, list) else shlex.join(parts))


def _codex_action(item) -> tuple[str, str] | None:
    kind = item.get("type")
    if kind == "mcp_tool_call":
        return f"mcp__{item.get('server') or 'mcp'}__{item.get('tool') or 'tool'}", ""
    if kind == "command_execution":
        return "Bash", _codex_command(item.get("command"))
    if kind == "file_change":
        changed = [str(c.get("path")) for c in item.get("changes") or [] if c.get("path")]
        return "Edit", _line(", ".join(changed))
    if kind == "web_search":
        return "WebSearch", _line(item.get("query"))
    return None


def codex_activity(event, open_items) -> None:
    """The events for one event of ``codex exec --json``. ``open_items``: the
    ids of the items that have started, kept by the caller for the session."""
    kind = event.get("type")
    item = event.get("item") or {}
    if kind not in ("item.started", "item.completed"):
        return
    if item.get("type") == "agent_message":
        if kind == "item.completed":
            _say(item.get("text"))
        return
    action = _codex_action(item)
    if action is None:
        return
    key = str(item.get("id") or "")
    if key not in open_items:
        events.emit("action", id=key, tool=action[0], target=action[1])
    if kind == "item.started":
        open_items.add(key)
        return
    open_items.discard(key)
    failed = item.get("status") == "failed" or item.get("exit_code") not in (0, None)
    events.emit("action-end", id=key, failed=failed)
