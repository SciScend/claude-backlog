"""What the page shows for the model and effort of a task, and what it does with the
questions of a draft: the functions of the static scripts, run with node."""

import json
import shutil
import subprocess

import pytest

from claude_backlog.server import STATIC

pytestmark = pytest.mark.skipif(not shutil.which("node"), reason="needs node")

CLAUDE = {
    "": {"model": "opus", "efforts": {"claude-opus-4-8": "low"}},
    "/project": {"model": "haiku", "efforts": {"haiku": "high"}},
}


def run(end):
    """What the code ``end`` prints, after the scripts of the page."""
    names = ("core.js", "new-task.js", "panel.js")
    code = "\n".join((STATIC / n).read_text().replace('"use strict";', "") for n in names)
    page = (
        "const nothing = () => {}; "
        "globalThis.matchMedia = () => ({ matches: false, addEventListener: nothing }); "
        "globalThis.localStorage = { getItem: () => null };"
        "globalThis.document = { documentElement: { dataset: {} },"
        " addEventListener: nothing };"
        "globalThis.addEventListener = nothing;\n"
    )
    out = subprocess.run(
        ["node", "-"], input=page + code + end, capture_output=True, text=True, timeout=30
    )
    assert out.returncode == 0, out.stderr
    return out.stdout.strip()


def line(task, settings=None, claude=None):
    """The words for ``task`` in the head of its panel."""
    state = {
        "settings": {
            "default_agent": "claude",
            "model": "",
            "effort": "",
            **(settings or {}),
        },
        "claude": CLAUDE if claude is None else claude,
        "models": {"claude": [], "codex": [{"value": "gpt-9"}]},
        "projects": [],
        "tasks": [],
    }
    task = {
        "agent": None,
        "current_agent": None,
        "model": None,
        "effort": None,
        "status": "queued",
        "last_model": None,
        "last_effort": None,
        "last_agent": None,
        "project_dir": "/any",
        **task,
    }
    return run(
        f"\nstate = {json.dumps(state)}; console.log(agentLine({json.dumps(task)}));"
    )


@pytest.mark.parametrize(
    "question, sent, still_open",
    [
        ({"blocking": False}, 1, 1),
        ({"blocking": False, "accepted": True}, 0, 0),
        ({"blocking": True}, 0, 1),
    ],
)
def test_save_with_empty_fields_accepts_the_assumptions(question, sent, still_open):
    task = {
        "id": "t-1",
        "status": "hold",
        "questions": [{"question": "Q", "assumption": "A", "answer": "", **question}],
    }
    out = run(f"""
const task = {json.dumps(task)}, sent = [];
api = async (method, path, body) => {{ sent.push(body); return {{ task }}; }};
toast = nothing; refresh = async () => {{}};
const root = {{ querySelectorAll: () => [{{ dataset: {{ q: "0" }}, value: "" }}] }};
saveAnswers(task, root, false).then(() =>
  console.log(JSON.stringify([sent, openQuestions(task).length])));""")
    assert json.loads(out) == [[{"answers": {}}] * sent, still_open]


RAN = {"last_model": "claude-opus-5-6", "last_effort": "low", "last_agent": "claude"}


@pytest.mark.parametrize(
    "task, settings, shown",
    [
        (
            {"model": "claude-sonnet-5-6", "effort": "medium"},
            {},
            "sonnet-5-6, medium effort",
        ),
        ({"effort": "xhigh"}, {}, "opus (default), xhigh effort"),
        ({}, {}, "opus (default), default effort"),
        (
            {},
            {"model": "sonnet", "effort": "max"},
            "sonnet (default), max effort (default)",
        ),
        ({"project_dir": "/project"}, {}, "haiku (default), high effort (default)"),
        ({"model": "claude-opus-4-8"}, {}, "opus-4-8, low effort (default)"),
        ({"model": "Opus"}, {}, "opus, default effort"),
        (RAN, {"model": "sonnet"}, "opus-5-6 (last run), low effort (last run)"),
        (
            {**RAN, "status": "running", "effort": "high"},
            {},
            "opus-5-6 (this run), high effort",
        ),
        ({**RAN, "model": "haiku"}, {}, "haiku, low effort (last run)"),
        ({"agent": "codex"}, {}, "Codex, default model, default effort"),
        (
            {**RAN, "agent": "codex"},
            {"effort": "high"},
            "Codex, default model, high effort (default)",
        ),
        (
            {"agent": "either", "current_agent": "codex"},
            {},
            "Either, now Codex, default model, default effort",
        ),
        ({"agent": "either"}, {}, "Either, opus (default), default effort"),
        # Another agent does not get the model, so it is not shown for it either.
        ({"agent": "codex"}, {"model": "opus"}, "Codex, default model, default effort"),
        (
            {"agent": "either", "current_agent": "codex", "model": "sonnet"},
            {"model": "opus"},
            "Either, now Codex, default model, default effort",
        ),
        ({"agent": "codex", "model": "gpt-9"}, {}, "Codex, gpt-9, default effort"),
        ({"agent": "codex", "model": "own"}, {}, "Codex, own, default effort"),
        (
            {"agent": "claude"},
            {"model": "gpt-9", "default_agent": "codex"},
            "opus (default), default effort",
        ),
    ],
)
def test_the_head_of_the_panel_has_model_and_effort(task, settings, shown):
    assert line(task, settings) == shown


def test_nothing_known():
    assert (
        line({}, claude={"": {"model": None, "efforts": {}}})
        == "default model, default effort"
    )
