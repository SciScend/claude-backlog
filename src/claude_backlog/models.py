"""The names of the models, and what Claude Code uses when a task and the board
name no model or effort (design section 3, "Model and effort").

Claude Code's settings are only read, and only for the model and the effort.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

from claude_backlog import gitops

__all__ = ["ALIASES", "clean", "defaults", "display_name", "family"]

# What `claude --model` takes besides full names; each is the latest version.
ALIASES = ("opus", "sonnet", "haiku", "fable")
# What an effort can be in Claude Code's settings; "max" is for one session only.
EFFORTS = ("low", "medium", "high", "xhigh")
# From these versions on Claude Code ignores "effortLevel" in the user's own file.
OWN_EFFORT_SINCE = {"opus": (5, 5), "sonnet": (5, 5), "haiku": (5, 5), "fable": (5, 2)}

_LARGE = "[1m]"  # a suffix for the large context window
_FULL = re.compile(r"claude-(opus|sonnet|haiku|fable)-(\d{1,2})(?:-(\d{1,2}))?(?:-\d{8})?")


def clean(name) -> str | None:
    """A model's name as it is stored: an alias in lower case, any other name as it
    was typed, both without the spaces around them. None for no name."""
    name = str(name or "").strip()
    lower = name.lower()
    return (lower if lower.removesuffix(_LARGE) in ALIASES else name) or None


def family(model) -> str | None:
    """A task names a model by an alias, a session reports its full name."""
    name = (model or "").lower()
    return next((f for f in ALIASES if f in name), name or None)


def display_name(name: str) -> str:
    """A model's name as it is read: "Opus 5.6" of "claude-opus-5-6", "Sonnet" of an
    alias; a name the board does not know as it is."""
    plain = name.strip().lower().removesuffix(_LARGE)
    if plain in (*ALIASES, "claude", "codex"):
        return plain.capitalize()
    match = _FULL.fullmatch(plain)
    if not match:
        return name
    return f"{match[1].capitalize()} {'.'.join(filter(None, match.group(2, 3)))}"


def _version(name) -> tuple | None:
    """("opus", (5, 6)) of a full name, ("opus", None) of an alias, None of a name
    that says neither."""
    name = (name or "").strip().lower().removesuffix(_LARGE)
    if name in ALIASES:
        return name, None
    match = _FULL.fullmatch(name)
    return (match[1], (int(match[2]), int(match[3] or 0))) if match else None


def _read(path) -> dict:
    """The settings in a file; none when it is missing or broken."""
    try:
        found = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return {}
    return found if isinstance(found, dict) else {}


def _model(conf) -> str | None:
    name = conf.get("model")
    name = clean(name) if isinstance(name, str) else None
    return None if name == "default" else name  # that is the account's own


def _level(value) -> str | None:
    return value if isinstance(value, str) and value in EFFORTS else None


def _saved_levels(conf) -> dict[tuple | None, str]:
    """The efforts saved for single models: {version: effort}."""
    saved = conf.get("modelSettings")
    if not isinstance(saved, dict):
        return {}
    return {
        _version(name): level
        for name, entry in saved.items()
        if isinstance(entry, dict) and (level := _level(entry.get("effortLevel")))
    }


def _effort(files, model) -> str | None:
    """The effort with which Claude Code would start ``model``, or None when the
    files do not settle it. ``files``: [(settings, is it the user's own file)],
    the one that counts most first."""
    version = _version(model)
    for conf, own in files:
        saved = _saved_levels(conf)
        if version in saved and version is not None:
            return saved[version]
        # An alias, or a name the board does not know, may be one of the saved ones.
        if version is None and saved:
            return None
        if (
            version
            and version[1] is None
            and any(v is None or v[0] == version[0] for v in saved)
        ):
            return None
        level = _level(conf.get("effortLevel"))
        if not level:
            continue
        if not own:
            return level
        if version and version[1] and version[1] < OWN_EFFORT_SINCE[version[0]]:
            return level
    return None


def _user_file() -> Path:
    folder = os.environ.get("CLAUDE_CONFIG_DIR") or "~/.claude"
    return Path(folder).expanduser() / "settings.json"


def _project_files(folder, root) -> list[dict]:
    """The project's settings as a task gets them: it runs in a worktree, which has
    only what git tracks, and Claude Code reads the local file from the main
    checkout then."""
    local = _read(Path(root or folder) / ".claude" / "settings.local.json")
    path = Path(folder) / ".claude" / "settings.json"
    shared = _read(path)
    if (
        root
        and (_model(shared) or _level(shared.get("effortLevel")) or _saved_levels(shared))
        and not gitops.is_tracked(path)
    ):
        shared = {}
    return [local, shared]


def defaults(folder=None, root=None, names=()) -> dict:
    """What Claude Code uses in a project ``folder`` (``root``: of its repository)
    when nothing is asked for, or in general without a folder:
    ``{"model": name or None, "efforts": {model: effort}}``.

    The effort depends on the model, so there is one for each alias, each of
    ``names`` and, as "", for a model that is not known; those that the files do
    not settle are absent."""
    files = [(_read(_user_file()), True)]
    if folder:
        files = [(conf, False) for conf in _project_files(folder, root)] + files
    model = next((name for conf, _ in files if (name := _model(conf))), None)
    wanted = {"", *ALIASES, *filter(None, (model, *names))}
    efforts = {name: level for name in sorted(wanted) if (level := _effort(files, name))}
    return {"model": model, "efforts": efforts}
