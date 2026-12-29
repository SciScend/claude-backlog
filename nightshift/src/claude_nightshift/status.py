"""The status file that carries progress between compressed-context resumes."""

from __future__ import annotations

__all__ = [
    "STATUS_FILE",
    "STATUS_INSTRUCTION",
    "extract_task_from_command",
    "inject_prompt",
    "read_status_file",
    "reminder",
    "set_reminder_file",
    "set_status_file",
    "status_file",
    "status_instruction",
]

STATUS_FILE = ".nightshift-status.md"

# The file actually used; --status-file changes it.
_status_path = STATUS_FILE

# The text for a session that goes on; --reminder-file sets it.
_reminder_path = None


def _instruction(path):
    return (
        "\n\nBefore your session ends, write a concise progress summary to "
        f"`{path}`: what's done, key decisions, and next steps."
    )


STATUS_INSTRUCTION = _instruction(STATUS_FILE)


def set_status_file(path=None):
    """Use ``path`` as the status file (``None`` restores the default)."""
    global _status_path
    _status_path = path or STATUS_FILE


def status_file():
    """The status file in use."""
    return _status_path


def status_instruction():
    """The instruction appended to prompts, naming the status file in use."""
    return _instruction(_status_path)


def set_reminder_file(path=None):
    """Use ``path`` as the reminder of sessions that go on (``None``: no reminder)."""
    global _reminder_path
    _reminder_path = path


def reminder():
    """What goes after "continue" when a session goes on: the text of the reminder
    file, or nothing without one. Not for Codex."""
    from claude_nightshift import agents

    if not _reminder_path or agents.current().name != "claude":
        return ""
    try:
        with open(_reminder_path, encoding="utf-8") as f:
            text = f.read().strip()
    except (OSError, UnicodeDecodeError):
        return ""
    return f"\n\n{text}" if text else ""


def read_status_file(path=None):
    """Read the compressed-context status file, if it exists."""
    if path is None:
        path = _status_path
    try:
        with open(path) as f:
            return f.read().strip()
    except (FileNotFoundError, OSError):
        return None


def extract_task_from_command(cmd):
    """Extract the prompt from a command list of the current agent."""
    from claude_nightshift import agents

    idx = agents.current().prompt_index(list(cmd))
    return None if idx is None else cmd[idx]


def inject_prompt(cmd, suffix):
    """Append text to the prompt in a command list. Returns a new list."""
    from claude_nightshift import agents

    cmd = list(cmd)
    idx = agents.current().prompt_index(cmd)
    if idx is not None:
        cmd[idx] = cmd[idx] + suffix
    return cmd
