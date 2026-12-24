"""The models that are available on this computer, for the lists of the board (design
section 3, "Model and effort").

Claude Code says it itself: `claude -p` with streaming input answers an "initialize"
request with, among other things, the models that `/model` lists. No prompt is sent.
Only the models are used: the answer also has the account, which is not kept or logged.
"""

from __future__ import annotations

import json
import logging
import os
import signal
import subprocess
import threading
from pathlib import Path

from claude_backlog import models, paths
from claude_backlog.draft import claude_command

__all__ = ["Catalog", "CatalogError", "model_for", "read_claude", "read_codex"]

logger = logging.getLogger(__name__)

TIMEOUT = 30
REFRESH = 60 * 60
RETRY = 10 * 60

REQUEST = {"type": "control_request", "request_id": "models",
           "request": {"subtype": "initialize"}}

# The list when Claude Code does not say: always the latest version of each.
FALLBACK = [{"value": name, "name": name.capitalize(), "note": "The latest version",
             "more": False} for name in models.ALIASES]


class CatalogError(Exception):
    """Claude Code did not give its models. ``missing``: it is not installed."""

    def __init__(self, message: str, missing: bool = False):
        super().__init__(message)
        self.missing = missing


def _text(value) -> str:
    return value.strip() if isinstance(value, str) else ""


def _command() -> list[str]:
    # Nothing of the user's is started for this: no hooks, tools or MCP servers.
    return [*claude_command(), "-p", "--input-format", "stream-json",
            "--output-format", "stream-json", "--verbose", "--no-session-persistence",
            "--strict-mcp-config", "--tools", "",
            "--settings", json.dumps({"disableAllHooks": True})]


def _ask(timeout) -> str:
    """What Claude Code writes to its standard output after the request."""
    folder = paths.data_dir()
    folder.mkdir(parents=True, exist_ok=True)
    try:
        proc = subprocess.Popen(_command(), cwd=folder, stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                text=True, start_new_session=True)
    except FileNotFoundError:
        raise CatalogError("Claude Code is not installed", missing=True) from None
    except OSError as exc:
        raise CatalogError(f"Claude Code did not start: {exc.strerror}") from None
    with proc:
        try:
            return proc.communicate(json.dumps(REQUEST) + "\n", timeout=timeout)[0]
        except subprocess.TimeoutExpired:
            raise CatalogError(f"no answer within {timeout:g} seconds") from None
        finally:
            if proc.poll() is None:
                os.killpg(proc.pid, signal.SIGKILL)  # with what it started itself


def _models(output: str) -> list:
    """The models in the answer to the request; other lines come before it."""
    for line in output.splitlines():
        try:
            message = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if isinstance(message, dict) and message.get("type") == "control_response":
            answer = message.get("response")
            answer = answer.get("response") if isinstance(answer, dict) else None
            found = answer.get("models") if isinstance(answer, dict) else None
            return found if isinstance(found, list) else []
    return []


def read_claude(timeout=TIMEOUT) -> list[dict]:
    """Claude's models as ``{"value", "name", "note", "more"}``: ``value`` is what
    `--model` takes, ``more`` marks the older ones. Raises CatalogError."""
    found = [{"value": value, "name": _text(m.get("displayName")) or value,
              "note": _text(m.get("description")), "more": m.get("overflow") is True}
             for m in _models(_ask(timeout)) if isinstance(m, dict)
             and (value := _text(m.get("value"))) and value != "default"]
    if not found:
        raise CatalogError("its answer has no list of models")
    return found


def read_codex() -> list[dict]:
    """The models that Codex lists, from the file where it keeps them; none without it."""
    folder = Path(os.environ.get("CODEX_HOME") or "~/.codex").expanduser()
    try:
        data = json.loads((folder / "models_cache.json").read_text("utf-8"))
    except (OSError, ValueError, RecursionError):
        return []
    found = data.get("models") if isinstance(data, dict) else None
    return [{"value": value, "name": _text(m.get("display_name")) or value,
             "note": _text(m.get("description")), "more": False}
            for m in (found if isinstance(found, list) else []) if isinstance(m, dict)
            and m.get("visibility") == "list" and (value := _text(m.get("slug")))]


def _belongs(name, agent, chosen_for, codex) -> bool:
    """Is the model ``name`` one of ``agent``? A name that neither ``codex``, the names
    in Codex's list, nor its form settles is of the agent ``chosen_for``; the forms
    offer Claude's models for "either"."""
    name = models.clean(name)
    if name in codex:
        owner = "codex"
    elif "claude" in name.lower() or models.family(name) in models.ALIASES:
        owner = "claude"
    else:
        owner = "codex" if chosen_for == "codex" else "claude"
    return owner == agent


def model_for(task, conf, agent) -> tuple[str | None, list[str]]:
    """The model with which ``agent`` starts ``task``: the task's own, else that of the
    settings, else None, the agent's default. And the models that were left out, because
    they are the other agent's (design section 15, "The task's agent")."""
    default = conf["default_agent"]
    codex = {m["value"] for m in read_codex()}
    left_out = []
    for name, chosen_for in ((task["model"], task["agent"] or default),
                             (conf["model"], default)):
        if name and _belongs(name, agent, chosen_for, codex):
            return name, left_out
        if name and name not in left_out:
            left_out.append(name)
    return None, left_out


class Catalog:
    """Keeps the lists. ``get`` never waits: a thread reads them (``start``)."""

    def __init__(self):
        self.lists = {"claude": FALLBACK, "codex": []}
        self._closing = threading.Event()
        self._thread = None

    def get(self) -> dict[str, list[dict]]:
        return self.lists

    def refresh(self, timeout=TIMEOUT) -> bool:
        """Read the lists now. False when Claude Code did not give its own."""
        # Codex first: it is only a file, and Claude Code may take its time.
        self.lists = {**self.lists, "codex": read_codex()}
        try:
            claude = read_claude(timeout)
        except CatalogError as exc:
            logger.info("no list of models from Claude Code: %s", exc)
            if exc.missing:
                self.lists = {**self.lists, "claude": FALLBACK}
            return False
        self.lists = {**self.lists, "claude": claude}
        return True

    def start(self) -> None:
        def loop():
            wait = 0
            while not self._closing.wait(wait):
                wait = RETRY
                try:
                    if self.refresh():
                        wait = REFRESH
                except Exception:
                    logger.exception("could not read the models")

        self._thread = threading.Thread(target=loop, name="models", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._closing.set()
