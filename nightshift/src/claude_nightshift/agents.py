"""The coding agent a run drives: Claude Code (the default) or OpenAI's Codex CLI.

Each agent is a small adapter that knows four things: the command for a fresh
session and for a continued one, what the agent's JSON event stream means,
when a session ran into a usage limit, and where its usage is read. Everything
else - the gate, the waits, budgets and the ledger - is shared, with one pool
per agent (``--agent``, design section 15).
"""

from __future__ import annotations

import json
import os
import shlex
import shutil

__all__ = [
    "AGENTS",
    "CODEX_EFFORTS",
    "ClaudeAgent",
    "CodexAgent",
    "agent_status",
    "current",
    "current_name",
    "get",
    "pool_path",
    "set_agent",
]

AGENTS = ("claude", "codex")

SKIP_PERMISSIONS_FLAG = "--dangerously-skip-permissions"

# nightshift's --effort values and what Codex calls them
# (model_reasoning_effort); Codex has no "max".
CODEX_EFFORTS = {"low": "low", "medium": "medium", "high": "high",
                 "xhigh": "xhigh", "max": "xhigh"}


def _reminder_hook(path) -> str:
    """Settings for ``claude``, besides the user's own: what the file ``path`` says
    comes into the conversation each time its context was compacted. A session that is
    continued gets the text in its message (``status.reminder``)."""
    hook = {"type": "command", "command": f"cat {shlex.quote(os.path.abspath(path))}"}
    return json.dumps({"hooks": {"SessionStart": [{"matcher": "compact",
                                                   "hooks": [hook]}]}})


class ClaudeAgent:
    """Claude Code: ``claude -p ... --output-format stream-json``."""

    name = "claude"
    binary = "claude"
    label = "Claude"

    def base_flags(self, model=None, effort=None, max_turns=None, structured=True,
                   reminder_file=None):
        flags = []
        if model:
            flags.extend(["--model", model])
        if effort:
            flags.extend(["--effort", effort])
        if max_turns:
            flags.extend(["--max-turns", str(max_turns)])
        if structured:
            flags.extend(["--output-format", "stream-json", "--verbose"])
        if reminder_file:
            flags.extend(["--settings", _reminder_hook(reminder_file)])
        return flags

    def fresh_command(self, base_flags, prompt):
        return [self.binary, *base_flags, "-p", prompt]

    def continue_last_command(self, base_flags, prompt="continue"):
        return [self.binary, *base_flags, "-c", "-p", prompt]

    def resume_command(self, session_id, base_flags, prompt):
        return [self.binary, SKIP_PERMISSIONS_FLAG, *base_flags,
                "--resume", session_id, "-p", prompt]

    def unattended(self, cmd):
        """``cmd`` with the flag that lets the agent work without approvals."""
        cmd = list(cmd)
        if SKIP_PERMISSIONS_FLAG not in cmd:
            cmd.insert(1, SKIP_PERMISSIONS_FLAG)
        return cmd

    def prompt_index(self, cmd):
        """Index of the prompt in ``cmd``, or None."""
        for flag in ("-p", "--print"):
            try:
                idx = cmd.index(flag)
            except ValueError:
                continue
            if idx + 1 < len(cmd) and not cmd[idx + 1].startswith("-"):
                return idx + 1
            return None
        return None

    def on_stdin(self, cmd):
        """``cmd`` without its prompt, and the prompt, which the agent reads from
        its input then. An argument has at most 128 KB on Linux, and every user
        of the computer can read it. The prompt is None when ``cmd`` has none."""
        idx = self.prompt_index(cmd)
        if idx is None:
            return cmd, None
        return [*cmd[:idx], *cmd[idx + 1:]], cmd[idx]


class CodexAgent:
    """OpenAI's Codex CLI: ``codex exec --json ... PROMPT``.

    Every option goes before ``resume``: only some of them are accepted after
    it. Full access matches Claude's ``--dangerously-skip-permissions``; the
    worktree is the protection (design section 15, "Decided in review").
    """

    name = "codex"
    binary = "codex"
    label = "Codex"
    ACCESS_FLAGS = ("--sandbox", "danger-full-access", "-c", 'approval_policy="never"')

    def base_flags(self, model=None, effort=None, max_turns=None, structured=True,
                   reminder_file=None):
        flags = ["--skip-git-repo-check"]
        if structured:
            flags.append("--json")
        if model:
            flags.extend(["-m", model])
        if effort:
            flags.extend(["-c", f'model_reasoning_effort="{CODEX_EFFORTS.get(effort, effort)}"'])
        return flags  # Codex has no turn limit option; max_turns is not used

    @staticmethod
    def _prompt(prompt):
        # A prompt that starts with "-" would be read as an option.
        return "\n" + prompt if prompt.startswith("-") else prompt

    def fresh_command(self, base_flags, prompt):
        return [self.binary, "exec", *self.ACCESS_FLAGS, *base_flags, self._prompt(prompt)]

    def continue_last_command(self, base_flags, prompt="continue"):
        return [self.binary, "exec", *self.ACCESS_FLAGS, *base_flags,
                "resume", "--last", self._prompt(prompt)]

    def resume_command(self, session_id, base_flags, prompt):
        return [self.binary, "exec", *self.ACCESS_FLAGS, *base_flags,
                "resume", session_id, self._prompt(prompt)]

    def unattended(self, cmd):
        cmd = list(cmd)
        if "--sandbox" not in cmd and "exec" in cmd:
            at = cmd.index("exec") + 1
            cmd[at:at] = self.ACCESS_FLAGS
        return cmd

    def prompt_index(self, cmd):
        """The prompt is the last argument of a ``codex exec`` command."""
        if len(cmd) < 3 or "exec" not in cmd:
            return None
        last = cmd[-1]
        if last.startswith("-") or cmd[-2] in ("-m", "-c", "--sandbox", "resume"):
            return None
        return len(cmd) - 1

    def on_stdin(self, cmd):
        """As for Claude; ``-`` says that the prompt is on the input."""
        idx = self.prompt_index(cmd)
        if idx is None:
            return cmd, None
        return [*cmd[:idx], "-"], cmd[idx]


_ADAPTERS = {"claude": ClaudeAgent(), "codex": CodexAgent()}
_current = "claude"


def get(name):
    """The adapter of agent ``name``."""
    return _ADAPTERS[name]


def set_agent(name="claude"):
    """Make ``name`` the agent of this process (``--agent``)."""
    global _current
    if name not in _ADAPTERS:
        raise ValueError(f"unknown agent {name!r}; one of {', '.join(AGENTS)}")
    _current = name


def current():
    return _ADAPTERS[_current]


def current_name():
    return _current


def pool_path(path, agent=None):
    """``path`` of a per-pool file for ``agent`` (default: the current one).

    Claude keeps the file names nightshift always used; another agent gets
    ``-<agent>`` before the extension, so each pool has its own ledger and
    window-cost samples.
    """
    agent = agent or _current
    if agent == "claude":
        return path
    root, dot, ext = path.rpartition(".")
    if not dot or "/" in ext:
        return f"{path}-{agent}"
    return f"{root}-{agent}.{ext}"


def agent_status():
    """For ``--capabilities``: per agent, whether its CLI and its usage source
    are found on this machine."""
    from claude_nightshift.usage import cclimits_command

    cclimits = cclimits_command()
    usage_source = "cclimits" if cclimits[0] != "npx" else (
        "npx cclimits" if shutil.which("npx") else None)
    return {
        "claude": {"cli": bool(shutil.which("claude")), "usage": "claude /usage"},
        "codex": {"cli": bool(shutil.which("codex")), "usage": usage_source},
    }
