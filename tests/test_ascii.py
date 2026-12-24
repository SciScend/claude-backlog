"""CLAUDE.md: only ASCII in code, documents and messages."""

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent

# Written in Bulgarian.
BULGARIAN = {"docs/guide.bg.md", "docs/tutorial.bg.md"}
# A table that writes Cyrillic titles with Latin letters, and its test.
CYRILLIC = {"src/claude_backlog/tasks.py", "tests/test_tasks.py"}
# A prototype of a page, kept as it was received.
AS_RECEIVED = {"docs/proposals/claude-backlog-design-by-gemini.jsx"}


def ascii_problem(name, text):
    """The first character of the file ``name`` that may not be there."""
    for number, line in enumerate(text.split("\n"), 1):
        for char in line:
            if char in "\t\r" or 32 <= ord(char) <= 126:
                continue
            if name in CYRILLIC and "\u0400" <= char <= "\u04ff":
                continue
            return f"{name}:{number}: U+{ord(char):04X}"
    return None


@pytest.mark.skipif(not shutil.which("git") or not (ROOT / ".git").exists(),
                    reason="needs the git repository")
def test_the_tracked_text_files_are_ascii():
    names = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True,
                           text=True, check=True).stdout.split("\0")
    problems = []
    for name in filter(None, names):
        if name in BULGARIAN or name in AS_RECEIVED or not (ROOT / name).is_file():
            continue
        try:
            text = (ROOT / name).read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue  # an image
        problems.append(ascii_problem(name, text))
    assert list(filter(None, problems)) == []
