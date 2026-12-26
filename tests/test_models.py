"""The names of the models and what Claude Code's own settings say (design section 3,
"Model and effort"). conftest gives every test an empty CLAUDE_CONFIG_DIR."""

import json
import os
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from claude_backlog import cli, models, settings, tasks
from claude_backlog.server import Service, create_app
from conftest import git
from test_server import LOCAL, IdleRunner, NoUsage

EVERY_ALIAS = ("fable", "haiku", "opus", "sonnet")


def write(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content if isinstance(content, str) else json.dumps(content))


@pytest.fixture
def user():
    """Writes the user's settings of Claude Code."""
    return lambda content: write(
        Path(os.environ["CLAUDE_CONFIG_DIR"]) / "settings.json", content
    )


@pytest.fixture
def client(backlog_home):
    service = Service(runner_=IdleRunner(), usage=NoUsage(), port=8765)
    with TestClient(create_app(service), base_url=LOCAL) as c:
        yield c
    service.close()


# --- the names ------------------------------------------------------------------------


@pytest.mark.parametrize(
    "typed, stored",
    [
        ("Opus", "opus"),
        ("  SONNET ", "sonnet"),
        ("fable", "fable"),
        ("Opus[1M]", "opus[1m]"),
        ("claude-opus-5-6", "claude-opus-5-6"),
        (" claude-opus-5-6 ", "claude-opus-5-6"),
        ("My-Gateway/Opus", "My-Gateway/Opus"),
        ("", None),
        ("  ", None),
        (None, None),
    ],
)
def test_an_alias_has_one_spelling_and_other_names_stay(conn, plain_dir, typed, stored):
    assert models.clean(typed) == stored
    t = tasks.create(conn, "x", plain_dir, model=typed)
    assert t["model"] == stored
    tasks.update(conn, t["id"], {"model": "haiku"})
    assert tasks.update(conn, t["id"], {"model": typed})["model"] == stored
    assert settings.update(conn, {"model": typed or ""})["model"] == (stored or "")


def test_every_way_in_stores_an_alias_the_same(client, conn, plain_dir, tmp_path):
    made = client.post(
        "/api/tasks", json={"prompt": "x", "project_dir": str(plain_dir), "model": " Opus "}
    ).json()["task"]
    assert made["model"] == "opus"
    changed = client.patch(f"/api/tasks/{made['id']}", json={"model": "Sonnet "}).json()
    assert changed["task"]["model"] == "sonnet"
    file = tmp_path / "task.md"
    file.write_text("---\ntitle: from a file\nmodel: Opus\n---\nDo it.\n")
    assert cli.main(["add", str(file), "-C", str(plain_dir)]) in (0, None)
    assert cli.main(["add", "from the options", "-C", str(plain_dir), "-m", "OPUS"]) in (
        0,
        None,
    )
    stored = {t["title"]: t["model"] for t in tasks.list_tasks(conn)}
    assert (stored["from a file"], stored["from the options"]) == ("opus", "opus")


# --- Claude Code's settings -------------------------------------------------------------


def test_the_users_settings(user):
    user({"model": "Sonnet", "effortLevel": "high", "env": {"SECRET": "x"}})
    assert models.defaults() == {"model": "sonnet", "efforts": {}}, "ignored from 5.5 on"
    user({"model": "claude-opus-4-8", "effortLevel": "high"})
    assert models.defaults() == {
        "model": "claude-opus-4-8",
        "efforts": {"claude-opus-4-8": "high"},
    }


@pytest.mark.parametrize(
    "content",
    [
        "{broken",
        "",
        "[1]",
        "null",
        "\x00",
        {"model": 5, "effortLevel": ["high"]},
        {"model": " ", "effortLevel": "enormous", "modelSettings": "x"},
        {
            "model": "default",
            "modelSettings": {"opus": 3, "claude-opus-5-6": {"effortLevel": 1}},
        },
    ],
)
def test_a_broken_file_is_no_error(user, content):
    user(content)
    assert models.defaults() == {"model": None, "efforts": {}}


def test_a_missing_file_is_no_error(tmp_path):
    nothing = {"model": None, "efforts": {}}
    assert models.defaults() == nothing
    assert models.defaults(tmp_path / "gone", tmp_path / "gone") == nothing


def test_without_a_config_dir_it_is_the_home_folder(tmp_path, monkeypatch):
    monkeypatch.delenv("CLAUDE_CONFIG_DIR")
    monkeypatch.setenv("HOME", str(tmp_path))
    write(tmp_path / ".claude" / "settings.json", {"model": "haiku"})
    assert models.defaults()["model"] == "haiku"


def test_the_effort_saved_for_a_model(user):
    user(
        {
            "model": "claude-opus-5-6",
            "effortLevel": "low",
            "modelSettings": {
                "claude-opus-5-6": {"effortLevel": "xhigh"},
                "claude-sonnet-4-6": {"effortLevel": "medium"},
            },
        }
    )
    names = [
        "claude-opus-5-6[1m]",
        "claude-sonnet-4-6-20260101",
        "claude-haiku-4-5",
        "claude-fable-5-1",
        "claude-fable-5-2",
        "claude-opus-5-5",
    ]
    assert models.defaults(names=names)["efforts"] == {
        "claude-opus-5-6": "xhigh",
        "claude-opus-5-6[1m]": "xhigh",
        "claude-sonnet-4-6-20260101": "medium",
        "claude-haiku-4-5": "low",
        "claude-fable-5-1": "low",
    }


def test_an_alias_does_not_guess_between_versions(user, plain_dir):
    user({"modelSettings": {"claude-opus-5-5": {"effortLevel": "medium"}}})
    write(plain_dir / ".claude" / "settings.json", {"effortLevel": "low"})
    assert models.defaults()["efforts"] == {}
    # The project's effort is for every model, so the user's entries do not matter.
    assert models.defaults(plain_dir)["efforts"] == dict.fromkeys(("", *EVERY_ALIAS), "low")
    write(
        plain_dir / ".claude" / "settings.json",
        {
            "effortLevel": "low",
            "modelSettings": {"claude-opus-5-5": {"effortLevel": "high"}},
        },
    )
    assert models.defaults(plain_dir)["efforts"] == dict.fromkeys(
        ("fable", "haiku", "sonnet"), "low"
    )


def test_the_projects_settings_come_first(user, plain_dir):
    user({"model": "opus"})
    write(
        plain_dir / ".claude" / "settings.json", {"model": "sonnet", "effortLevel": "low"}
    )
    assert models.defaults(plain_dir)["model"] == "sonnet"
    write(plain_dir / ".claude" / "settings.local.json", {"model": "haiku"})
    found = models.defaults(plain_dir)
    assert (found["model"], found["efforts"]["haiku"]) == ("haiku", "low")
    write(plain_dir / ".claude" / "settings.local.json", "{broken")
    assert models.defaults(plain_dir)["model"] == "sonnet"


def test_in_a_repository_a_task_gets_only_the_tracked_file(user, repo):
    user({"model": "opus"})
    write(repo / ".claude" / "settings.json", {"model": "sonnet"})
    assert models.defaults(repo, repo)["model"] == "opus", "its worktree does not have it"
    git(repo, "add", ".claude")
    git(repo, "commit", "-q", "-m", "settings")
    assert models.defaults(repo, repo)["model"] == "sonnet"
    (repo / "sub").mkdir()
    write(repo / ".claude" / "settings.local.json", {"model": "haiku"})
    assert models.defaults(repo / "sub", repo)["model"] == "haiku", "that of the root"


# --- what the page gets ---------------------------------------------------------------


def test_the_page_gets_the_model_and_effort_and_nothing_else(client, conn, user, plain_dir):
    user(
        {
            "model": "claude-opus-4-8",
            "effortLevel": "high",
            "apiKeyHelper": "secret-1",
            "env": {"TOKEN": "secret-2"},
        }
    )
    write(
        plain_dir / ".claude" / "settings.json",
        {"model": "sonnet", "env": {"T": "secret-3"}},
    )
    tasks.create(conn, "x", plain_dir, model="claude-opus-4-6")
    answers = [
        client.get("/api/state"),
        client.get("/api/project-info", params={"path": str(plain_dir)}),
    ]
    assert not any("secret" in a.text for a in answers)
    state, info = (a.json() for a in answers)
    efforts = {"claude-opus-4-6": "high"}
    assert state["claude"] == {
        "": {"model": "claude-opus-4-8", "efforts": {**efforts, "claude-opus-4-8": "high"}},
        str(plain_dir): {"model": "sonnet", "efforts": efforts},
    }
    assert info["claude"] == {"model": "sonnet", "efforts": {}}


def test_the_defaults_of_a_project_like_all_others_are_not_repeated(
    client, conn, user, repo
):
    user({"model": "opus"})
    tasks.create(conn, "x", repo)
    assert client.get("/api/state").json()["claude"] == {
        "": {"model": "opus", "efforts": {}}
    }


def test_a_task_without_a_choice_stores_none(client, conn, user, plain_dir):
    user({"model": "claude-opus-4-8", "effortLevel": "high"})
    settings.update(conn, {"model": "sonnet", "effort": "low"})
    made = client.post(
        "/api/tasks", json={"prompt": "x", "project_dir": str(plain_dir)}
    ).json()
    assert (made["task"]["model"], made["task"]["effort"]) == (None, None)


@pytest.mark.parametrize("name, shown", [
    ("claude-opus-5-6", "Opus 5.6"),
    ("claude-sonnet-5", "Sonnet 5"),
    ("claude-haiku-4-5-20251001", "Haiku 4.5"),
    ("claude-sonnet-4-20250514", "Sonnet 4"),
    ("claude-opus-5-6[1m]", "Opus 5.6"),
    ("sonnet", "Sonnet"),
    ("opus[1m]", "Opus"),
    ("claude", "Claude"),
    ("codex", "Codex"),
    ("gpt-6-Codex", "gpt-6-Codex"),
    ("claude-backlog", "claude-backlog"),
])
def test_the_name_of_a_model_as_it_is_read(name, shown):
    assert models.display_name(name) == shown
