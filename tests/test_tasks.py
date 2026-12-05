import pytest

from claude_backlog import settings, tasks
from claude_backlog.tasks import TaskError


def test_slugify():
    assert tasks.slugify("Migrate the API client to v2!") == "migrate-the-api-client-to-v2"
    assert tasks.slugify("Поправи тестовете") == "popravi-testovete"
    assert tasks.slugify("!!!") == "task"
    assert len(tasks.slugify("x" * 100)) == 32


def test_title_skips_the_template_headings(conn, plain_dir):
    prompt = "## Goal\nMake the import page faster.\n\n## Context\nsrc/import/"
    assert tasks.create(conn, prompt, plain_dir)["title"] == "Make the import page faster."
    # A heading that is not from the template is still a good title.
    assert tasks.create(conn, "# Fix the login\nIt fails.", plain_dir)["title"] == \
        "Fix the login"
    settings.update(conn, {"prompt_template": ""})
    assert tasks.create(conn, prompt, plain_dir)["title"] == "Goal"


def test_create_in_a_git_repo(conn, repo):
    task = tasks.create(conn, "Do the thing\nin detail", repo, priority="high")
    assert task["id"] == "do-the-thing-1"
    assert task["title"] == "Do the thing"
    assert task["status"] == "queued"
    assert task["priority"] == 1
    assert task["repo_root"] == str(repo)
    assert task["base_branch"] == "main"
    assert task["in_git"]


def test_create_in_a_subfolder_records_it(conn, repo):
    (repo / "docs").mkdir()
    task = tasks.create(conn, "Write docs", repo / "docs")
    assert task["repo_root"] == str(repo)
    assert task["subdir"] == "docs"


def test_create_outside_git(conn, plain_dir):
    task = tasks.create(conn, "Tidy up", plain_dir, status="hold")
    assert not task["in_git"]
    assert task["status"] == "hold"
    assert task["base_branch"] is None


@pytest.mark.parametrize("kwargs, message", [
    ({"prompt": "  "}, "empty"),
    ({"project_dir": "/no/such/folder"}, "does not exist"),
    ({"priority": "urgent"}, "priority"),
    ({"status": "done"}, "queue or on hold"),
    ({"max_windows": "lots"}, "max windows"),
])
def test_create_rejects_bad_input(conn, plain_dir, kwargs, message):
    args = {"prompt": "x", "project_dir": plain_dir, **kwargs}
    with pytest.raises(TaskError, match=message):
        tasks.create(conn, **args)


def test_queue_order_is_priority_then_position(conn, plain_dir):
    a = tasks.create(conn, "a", plain_dir, priority="low")
    b = tasks.create(conn, "b", plain_dir)
    c = tasks.create(conn, "c", plain_dir)
    d = tasks.create(conn, "d", plain_dir, priority="high")
    assert [t["id"] for t in tasks.queue(conn)] == [d["id"], b["id"], c["id"], a["id"]]
    assert tasks.next_queued(conn)["id"] == d["id"]


def test_move_within_and_between_groups(conn, plain_dir):
    a = tasks.create(conn, "a", plain_dir)
    b = tasks.create(conn, "b", plain_dir)
    c = tasks.create(conn, "c", plain_dir)
    tasks.move(conn, c["id"], "queued", 2, 0)
    assert [t["title"] for t in tasks.queue(conn)] == ["c", "a", "b"]
    tasks.move(conn, a["id"], "queued", 2, 2)
    assert [t["title"] for t in tasks.queue(conn)] == ["c", "b", "a"]
    tasks.move(conn, b["id"], "queued", 2, 1)
    assert [t["title"] for t in tasks.queue(conn)] == ["c", "b", "a"]
    tasks.move(conn, a["id"], "queued", "high", 0)
    assert [t["title"] for t in tasks.queue(conn)] == ["a", "c", "b"]
    tasks.move(conn, c["id"], "hold")
    assert [t["title"] for t in tasks.queue(conn)] == ["a", "b"]
    assert tasks.get(conn, c["id"])["status"] == "hold"


def test_moving_a_finished_task_back_resets_its_attempts(conn, plain_dir):
    t = tasks.create(conn, "a", plain_dir)
    tasks.set_status(conn, t["id"], "attention", attempts=3, note="failed",
                     finished_at=1.0)
    moved = tasks.move(conn, t["id"], "queued")
    assert moved["attempts"] == 0
    assert moved["note"] is None
    assert moved["finished_at"] is None


def test_cannot_move_or_edit_a_running_task(conn, plain_dir):
    t = tasks.create(conn, "a", plain_dir)
    tasks.set_status(conn, t["id"], "running")
    with pytest.raises(TaskError, match="running"):
        tasks.move(conn, t["id"], "hold")
    with pytest.raises(TaskError, match="running"):
        tasks.update(conn, t["id"], {"title": "b"})
    with pytest.raises(TaskError, match="running"):
        tasks.delete(conn, t["id"])


def test_update(conn, repo, plain_dir):
    t = tasks.create(conn, "a", plain_dir)
    t = tasks.update(conn, t["id"], {"title": "New", "priority": "low", "model": "",
                                     "max_windows": "auto", "budget": "40",
                                     "project_dir": str(repo)})
    assert t["title"] == "New"
    assert t["priority"] == 3
    assert t["model"] is None
    assert t["max_windows"] == "auto"
    assert t["budget"] == 40.0
    assert t["repo_root"] == str(repo)
    assert t["base_branch"] == "main"
    with pytest.raises(TaskError, match="cannot change"):
        tasks.update(conn, t["id"], {"status": "done"})


def test_project_is_fixed_after_the_first_attempt(conn, repo, plain_dir):
    t = tasks.create(conn, "a", repo)
    tasks.set_status(conn, t["id"], "queued", attempts=1)
    with pytest.raises(TaskError, match="fixed"):
        tasks.update(conn, t["id"], {"project_dir": str(plain_dir)})
    # Sending the same value back, as the edit form does, is fine.
    tasks.update(conn, t["id"], {"project_dir": str(repo), "title": "b"})


def test_task_file_round_trip(conn, repo):
    text = f"""---
title: Migrate the client
project: {repo}
priority: high
effort: high
max-windows: 3
budget: 25
use-leftover: yes
threshold: 100
---
Migrate every call.

Then run the tests.
"""
    kwargs = tasks.parse_task_file(text)
    task = tasks.create(conn, **kwargs)
    assert task["title"] == "Migrate the client"
    assert task["priority"] == 1
    assert task["effort"] == "high"
    assert task["max_windows"] == "3"
    assert task["prompt"] == "Migrate every call.\n\nThen run the tests."
    again = tasks.parse_task_file(tasks.format_task_file(task))
    assert again["title"] == "Migrate the client"
    assert again["prompt"] == task["prompt"]
    assert task["budget"] == 25.0 and task["use_leftover"] == 1
    assert again["budget"] == "25" and again["use_leftover"] == 1
    assert task["threshold"] is None  # from before budgets: read and ignored


def test_a_running_task_may_change_only_its_budget(conn, plain_dir):
    t = tasks.create(conn, "x", plain_dir)
    tasks.set_status(conn, t["id"], "running")
    t = tasks.update(conn, t["id"], {"budget": "30", "use_leftover": True,
                                     "window_limit": "50"})
    assert (t["budget"], t["use_leftover"], t["window_limit"]) == (30.0, 1, 50.0)
    with pytest.raises(TaskError, match="running"):
        tasks.update(conn, t["id"], {"title": "y"})


def test_task_file_without_front_matter_uses_the_default_project(plain_dir):
    kwargs = tasks.parse_task_file("Just a prompt\n", default_project=str(plain_dir))
    assert kwargs == {"prompt": "Just a prompt", "project_dir": str(plain_dir)}


def test_task_file_errors():
    with pytest.raises(TaskError, match="closing"):
        tasks.parse_task_file("---\ntitle: x\n")
    with pytest.raises(TaskError, match="unknown field"):
        tasks.parse_task_file("---\ncolour: red\n---\nx")


def test_settings_defaults_and_validation(conn):
    conf = settings.get_all(conn)
    assert (conf["threshold"], conf["reserve"], conf["budget"]) == (95.0, 50.0, 15.0)
    assert conf["away_minutes"] == 15
    assert conf["on_return"] == "stop"
    conf = settings.update(conn, {"threshold": 60, "away_enabled": False})
    assert conf["threshold"] == 60.0
    assert conf["away_enabled"] is False
    assert settings.update(conn, {"reserve": 0})["reserve"] == 0.0
    assert conf["window_limit"] == 100.0
    assert settings.update(conn, {"window_limit": 50})["window_limit"] == 50.0
    for bad in ({"threshold": 0}, {"threshold": "x"}, {"on_return": "maybe"},
                {"nope": 1}, {"max_windows": "many"}, {"away_enabled": "yes"},
                {"reserve": 101}, {"budget": 0}, {"budget": "lots"}, {"spend": "auto"},
                {"next_week_threshold": "50"}, {"window_limit": 0},
                {"window_limit": 150}):
        with pytest.raises(ValueError):
            settings.update(conn, bad)


def test_a_task_budget_is_a_percentage(conn, plain_dir):
    t = tasks.create(conn, "x", plain_dir, budget="5%")
    assert t["budget"] == 5.0
    assert tasks.update(conn, t["id"], {"budget": "2.50"})["budget"] == 2.5
    assert tasks.update(conn, t["id"], {"budget": ""})["budget"] is None
    for bad in ("0", "101", "lots", "auto"):
        with pytest.raises(tasks.TaskError):
            tasks.update(conn, t["id"], {"budget": bad})


def test_a_window_limit_is_a_percentage(conn, plain_dir):
    t = tasks.create(conn, "x", plain_dir, window_limit="50%")
    assert t["window_limit"] == 50.0
    assert tasks.update(conn, t["id"], {"window_limit": ""})["window_limit"] is None
    for bad in ("0", "101", "half"):
        with pytest.raises(tasks.TaskError):
            tasks.update(conn, t["id"], {"window_limit": bad})


def test_a_new_window_limit_does_not_end_a_rest(conn, plain_dir):
    t = tasks.create(conn, "x", plain_dir)
    conn.execute("UPDATE tasks SET rest_until = 2000000000 WHERE id = ?", (t["id"],))
    assert tasks.update(conn, t["id"], {"window_limit": 40})["rest_until"] == 2000000000


def test_task_files_carry_the_window_limit(conn, plain_dir):
    kwargs = tasks.parse_task_file(
        f"---\nproject: {plain_dir}\nwindow-limit: 50\n---\nDo it\n")
    t = tasks.create(conn, **kwargs)
    assert t["window_limit"] == 50.0
    assert "window-limit: 50\n" in tasks.format_task_file(t)


def test_task_files_carry_the_budget(conn, plain_dir):
    kwargs = tasks.parse_task_file(f"---\nproject: {plain_dir}\nbudget: 4\n---\nDo it\n")
    t = tasks.create(conn, **kwargs)
    assert t["budget"] == 4.0
    assert "budget: 4\n" in tasks.format_task_file(t)
    assert "use-leftover" not in tasks.format_task_file(t)


def test_a_task_keeps_its_own_resume_session_choice(conn, plain_dir):
    t = tasks.create(conn, "x", plain_dir)
    assert t["resume_session"] is None
    assert "resume-session" not in tasks.format_task_file(t)
    assert tasks.update(conn, t["id"], {"resume_session": "0"})["resume_session"] == 0
    assert tasks.update(conn, t["id"], {"resume_session": "1"})["resume_session"] == 1
    assert tasks.update(conn, t["id"], {"resume_session": ""})["resume_session"] is None
    with pytest.raises(TaskError):
        tasks.update(conn, t["id"], {"resume_session": "maybe"})


def test_task_files_carry_resume_session(conn, plain_dir):
    kwargs = tasks.parse_task_file(
        f"---\nproject: {plain_dir}\nresume-session: no\n---\nDo it\n")
    t = tasks.create(conn, **kwargs)
    assert t["resume_session"] == 0
    assert "resume-session: no\n" in tasks.format_task_file(t)
