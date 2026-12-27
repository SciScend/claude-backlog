import json
import sqlite3
import time

import pytest

from claude_backlog import db, settings, tasks
from claude_backlog.runner import limits_of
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
    tasks.set_status(conn, t["id"], "attention", attempts=3, note="failed", windows_used=6,
                     finished_at=1.0)
    moved = tasks.move(conn, t["id"], "queued")
    assert moved["attempts"] == 0
    assert moved["windows_used"] is None
    assert moved["note"] is None
    assert moved["finished_at"] is None


def test_a_finished_task_put_on_hold_starts_a_new_count_too(conn, plain_dir):
    t = tasks.create(conn, "a", plain_dir)
    tasks.set_status(conn, t["id"], "attention", windows_used=6)
    tasks.move(conn, t["id"], "hold")
    assert tasks.move(conn, t["id"], "queued")["windows_used"] is None
    tasks.set_status(conn, t["id"], "hold", windows_used=2)  # paused
    assert tasks.move(conn, t["id"], "queued")["windows_used"] == 2


@pytest.mark.parametrize("status", ["done", "attention", "archived"])
def test_a_finished_task_runs_again_with_a_fresh_count(conn, plain_dir, status):
    task_id = tasks.create(conn, "x", plain_dir)["id"]
    tasks.set_status(conn, task_id, status, attempts=3, windows_used=6, finished_at=5.0,
                     note="Not finished after 6 five-hour windows. Run again to continue.")
    task = tasks.move(conn, task_id, "queued")
    assert (task["status"], task["attempts"], task["note"]) == ("queued", 0, None)
    assert task["windows_used"] is None and task["finished_at"] is None


def test_a_paused_task_in_the_queue_is_not_paused(conn, plain_dir):
    task_id = tasks.create(conn, "x", plain_dir)["id"]
    tasks.set_status(conn, task_id, "hold", note=tasks.PAUSED_NOTE, attempts=1,
                     paused=1)
    assert tasks.move(conn, task_id, "hold", 1)["note"] == tasks.PAUSED_NOTE
    task = tasks.move(conn, task_id, "queued")
    assert (task["note"], task["attempts"], task["paused"]) == (None, 1, 0)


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
                                     "max_windows": "4", "budget": "40",
                                     "project_dir": str(repo)})
    assert t["title"] == "New"
    assert t["priority"] == 3
    assert t["model"] is None
    assert t["max_windows"] == "4"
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
    assert "threshold" not in task  # from before budgets: read and ignored


@pytest.mark.parametrize("fields, total", [
    ("max-windows: 2\nmax-attempts: 3", "6"),
    ("max-attempts: 3", "6"),  # 2 windows per attempt was the default
    ("max-windows: 3", "3"),
    ("max-windows: auto\nmax-attempts: 3", None),
    ("max-windows: auto", None),
    ("title: x", None),
])
def test_an_old_task_file_gives_the_total(conn, plain_dir, fields, total):
    t = tasks.create(conn, **tasks.parse_task_file(
        f"---\nproject: {plain_dir}\n{fields}\n---\nDo it\n"))
    assert t["max_windows"] == total
    assert "max-attempts" not in tasks.format_task_file(t)


def test_an_old_task_file_with_bad_attempts_is_refused(plain_dir):
    with pytest.raises(TaskError, match="max-attempts"):
        tasks.parse_task_file(f"---\nproject: {plain_dir}\nmax-attempts: x\n---\nDo it\n")


@pytest.mark.parametrize("saved, setting, totals", [
    ({}, 6, {"none": None, "both": "8", "windows": "3", "attempts": "10", "auto": None}),
    ({"max_windows": "3", "max_attempts": 2}, 6,
     {"none": None, "both": "8", "windows": "2", "attempts": "15", "auto": None}),
    ({"max_windows": "4"}, 12, {"windows": "3", "attempts": "20"}),
    ({"max_attempts": 1}, 2, {"windows": "1", "attempts": "10"}),
    ({"max_windows": "auto", "max_attempts": 5}, 6, {"windows": "5", "attempts": None}),
    ({"max_windows": ""}, 6, {"both": "8", "attempts": None}),
])
def test_the_migration_multiplies_windows_and_attempts(tmp_path, saved, setting, totals):
    """A database with windows per attempt and a number of attempts (schema 16)."""
    path = tmp_path / "old.db"
    old = sqlite3.connect(path)
    for version in range(1, 17):
        old.executescript(db.MIGRATIONS[version])
    old.execute("UPDATE meta SET schema_version = 16")
    for key, value in saved.items():
        old.execute("INSERT INTO settings VALUES (?, ?)", (key, json.dumps(value)))
    for name, windows, attempts in (("none", None, None), ("both", "4", 2),
                                    ("windows", "1", None), ("attempts", None, 5),
                                    ("auto", "auto", 2)):
        old.execute("INSERT INTO tasks (id, title, prompt, project_dir, created_at, "
                    "updated_at, max_windows, max_attempts, attempts) "
                    "VALUES (?, ?, 'p', '/', 1, 1, ?, ?, 2)",
                    (name, name, windows, attempts))
    old.commit()
    old.close()

    conn = db.connect(path)
    assert settings.get_all(conn)["max_windows"] == setting
    found = {t["id"]: t for t in tasks.list_tasks(conn)}
    assert {name: found[name]["max_windows"] for name in totals} == totals
    # Those that have worked already are still in the queue, with a new count.
    assert {(t["status"], t["windows_used"], t["attempts"]) for t in found.values()} == {
        ("queued", None, 2)}
    conn.close()
    conn = db.connect(path)  # not multiplied again
    assert settings.get_all(conn)["max_windows"] == setting
    assert tasks.get(conn, "both")["max_windows"] == "8"
    conn.close()


def test_a_running_task_may_change_only_its_limits(conn, plain_dir):
    t = tasks.create(conn, "x", plain_dir)
    tasks.set_status(conn, t["id"], "running")
    t = tasks.update(conn, t["id"], {"budget": "30", "use_leftover": True,
                                     "max_windows": 9})
    assert (t["budget"], t["use_leftover"], t["max_windows"]) == (30.0, 1, "9")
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
    assert (conf["keep"], conf["keep_since"], conf["budget"]) == (None, None, 25.0)
    assert conf["away_minutes"] == 15
    assert conf["on_return"] == "stop"
    conf = settings.update(conn, {"keep": 60, "away_enabled": False})
    assert conf["keep"] == 60.0 and conf["keep_since"] == pytest.approx(time.time(), abs=60)
    assert conf["away_enabled"] is False
    assert settings.update(conn, {"keep": 0})["keep"] == 0.0
    conf = settings.update(conn, {"keep": None})
    assert (conf["keep"], conf["keep_since"]) == (None, None)
    assert (conf["window_limit"], settings.window_ceiling(conf)) == (None, 80.0)
    assert (conf["window_margin"], conf["week_margin"]) == (3.0, 1.0)
    # Also the number that automatic has is one set by hand.
    for limit in (50, 80, 100):
        conf = settings.update(conn, {"window_limit": limit})
        assert conf["window_limit"] == settings.window_ceiling(conf) == limit
    assert settings.update(conn, {"window_limit": None})["window_limit"] is None
    assert "window_limit" not in settings.saved(conn)
    for bad in ({"keep": "x"}, {"keep": -1}, {"keep": True}, {"keep_since": 5},
                {"codex_reserve": 101}, {"on_return": "maybe"},
                {"nope": 1}, {"max_windows": "many"}, {"max_windows": 0},
                {"away_enabled": "yes"},
                {"keep": 101}, {"budget": 0}, {"budget": "lots"}, {"spend": "auto"},
                {"next_week_threshold": "50"}, {"window_limit": 0},
                {"window_limit": "80"}, {"window_limit": True},
                {"window_limit": 150}, {"window_budget": 40},
                {"window_margin": -1}, {"week_margin": 51}):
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


@pytest.mark.parametrize("change, ends", [
    ({"budget": 40}, True),
    ({"use_leftover": True}, True),
    ({"title": "y"}, False),
    ({"max_windows": 9}, False),
])
def test_only_a_changed_budget_ends_a_rest(conn, plain_dir, change, ends):
    t = tasks.create(conn, "x", plain_dir)
    tasks.set_status(conn, t["id"], "queued", rest_until=2000000000)
    assert (tasks.update(conn, t["id"], change)["rest_until"] is None) == ends


@pytest.mark.parametrize("field", ["window-budget", "window-limit"])
def test_an_old_task_file_is_imported_without_its_5_hour_field(conn, plain_dir, field):
    kwargs = tasks.parse_task_file(
        f"---\nproject: {plain_dir}\nbudget: 30\n{field}: 50\n---\nDo it\n")
    t = tasks.create(conn, **kwargs)
    assert (t["prompt"], t["budget"]) == ("Do it", 30.0)
    assert not {"window_budget", "window_limit"} & set(t)
    assert field not in tasks.format_task_file(t)


def test_a_new_task_may_use_what_i_leave_unused(conn, plain_dir):
    assert tasks.create(conn, "x", plain_dir)["use_leftover"] == 1
    t = tasks.create(conn, "x", plain_dir, use_leftover=False)
    assert t["use_leftover"] == 0
    again = tasks.create(conn, **tasks.parse_task_file(tasks.format_task_file(t)))
    assert again["use_leftover"] == 0


def test_a_database_with_a_saved_never_above_for_the_week_opens(tmp_path):
    path = tmp_path / "backlog.db"
    conn = db.connect(path)
    conn.executemany("INSERT INTO settings VALUES (?, ?)",
                     [("threshold", "60.0"), ("codex_threshold", "70.0"),
                      ("reserve", "45.0")])
    conn.commit()
    conn.close()
    conn = db.connect(path)
    conf = settings.get_all(conn)
    assert not {"threshold", "codex_threshold", "reserve"} & set(conf)
    # The permanent share of before is no value set by hand: automatic holds.
    assert (conf["keep"], conf["codex_reserve"]) == (None, 50)
    assert settings.update(conn, {"reserve": 40})["keep"] is None
    assert settings.update(conn, {"keep": 40})["keep"] == 40
    conn.close()


def test_the_migration_keeps_the_settings_and_the_tasks(tmp_path):
    """A database from before the common ceilings (schema 14)."""
    path = tmp_path / "old.db"
    old = sqlite3.connect(path)
    for version in range(1, 15):
        old.executescript(db.MIGRATIONS[version])
    old.execute("UPDATE meta SET schema_version = 14")
    for key, value in (("threshold", 95.0), ("window_limit", 70.0), ("reserve", 30.0)):
        old.execute("INSERT INTO settings VALUES (?, ?)", (key, json.dumps(value)))
    for name, leftover, limit, budget, rest in (("a", 0, 60.0, 20.0, None),
                                                ("b", 1, None, 10.0, 2000000000.0)):
        old.execute("INSERT INTO tasks (id, title, prompt, project_dir, created_at, "
                    "updated_at, use_leftover, window_limit, budget, rest_until) "
                    "VALUES (?, ?, 'p', '/', 1, 1, ?, ?, ?, ?)",
                    (name, name, leftover, limit, budget, rest))
    old.commit()
    kept = [row[1] for row in old.execute("PRAGMA table_info(tasks)")
            if row[1] not in db.DEAD_COLUMNS]
    before = old.execute(f"SELECT {', '.join(kept)} FROM tasks ORDER BY id").fetchall()
    old.close()

    conn = db.connect(path)
    conf = settings.get_all(conn)
    # What I saved stays, except the 5-hour ceiling, which is automatic since schema 31.
    assert (conf["window_limit"], conf["keep"]) == (None, None)
    # What I never saved gets the new default.
    assert (conf["budget"], conf["window_margin"]) == (25, 3)
    a, b = (tasks.get(conn, name) for name in "ab")
    rows = conn.execute(f"SELECT {', '.join(kept)} FROM tasks ORDER BY id").fetchall()
    assert [tuple(r) for r in rows] == before
    assert (a["use_leftover"], b["use_leftover"]) == (0, 1), "unchanged"
    # A task's own limit has no effect any more.
    assert limits_of(conf, a)["window_threshold"] == 80
    conn.close()


@pytest.mark.parametrize("saved", [None, 15.0])
def test_the_migration_drops_the_5_hour_budgets(tmp_path, saved):
    """A database from when a task could have a 5-hour budget (schema 15)."""
    path = tmp_path / "old.db"
    old = sqlite3.connect(path)
    for version in range(1, 16):
        old.executescript(db.MIGRATIONS[version])
    old.execute("UPDATE meta SET schema_version = 15")
    old.execute("INSERT INTO settings VALUES ('window_budget', '30.0')")
    if saved:
        old.execute("INSERT INTO settings VALUES ('budget', ?)", (json.dumps(saved),))
    later = time.time() + 3600
    spent = "5-hour budget spent"
    for name, budget, rest, rest_for, note in (
            ("window", 20.0, later, "window", spent),
            ("files", 20.0, later, "window", f"{spent}; left out 2 files"),
            ("either", 20.0, None, None, f"{spent}; goes on with Codex"),
            ("own-week", 20.0, later, "week", "weekly budget spent"),
            ("week", None, later, "week", "weekly budget spent")):
        old.execute("INSERT INTO tasks (id, title, prompt, project_dir, created_at, "
                    "updated_at, budget, window_budget, rest_until, rest_for, note) "
                    "VALUES (?, ?, 'p', '/', 1, 1, ?, 40.0, ?, ?, ?)",
                    (name, name, budget, rest, rest_for, note))
    old.execute("INSERT INTO runs (task_id, started_at, ended_at, exit_code, result) "
                "VALUES ('window', 1, 2, 8, 'window-budget')")
    old.commit()
    old.close()

    conn = db.connect(path)
    conf = settings.get_all(conn)
    assert "window_budget" not in conf
    assert conf["budget"] == (saved or 25.0), "a saved value stays"
    found = {t["id"]: t for t in tasks.list_tasks(conn)}
    assert found["window"]["note"] is None
    assert found["files"]["note"] == "left out 2 files"
    assert found["either"]["note"] == "goes on with Codex"
    assert "window_budget" not in limits_of(conf, found["window"])
    # Only a spent weekly budget still rests; the default one is higher now,
    # unless I had saved it.
    runnable = {t["id"] for t in tasks.runnable(conn)}
    assert runnable == {"window", "files", "either"} | (set() if saved else {"week"})
    run = conn.execute("SELECT exit_code, result FROM runs").fetchone()
    assert tuple(run) == (8, "window-budget"), "the history stays"
    conn.close()


def test_task_files_carry_the_budget(conn, plain_dir):
    kwargs = tasks.parse_task_file(f"---\nproject: {plain_dir}\nbudget: 4\n---\nDo it\n")
    t = tasks.create(conn, **kwargs)
    assert t["budget"] == 4.0
    assert "budget: 4\n" in tasks.format_task_file(t)
    assert "use-leftover: yes\n" in tasks.format_task_file(t)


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


# --- who wrote the prompt -------------------------------------------------------------


OPUS = {"written_by": "claude-opus-5-6", "written_effort": "medium"}
BY_OPUS = "Written by Opus 5.6, medium effort"


def line(conn, task):
    return tasks.written_line(tasks.get(conn, task["id"]))


def test_the_author_of_a_prompt(conn, plain_dir):
    def written(**author):
        return line(conn, tasks.create(conn, "x", plain_dir, **author))

    assert written(**OPUS) == BY_OPUS
    assert written(written_by="claude-opus-5-6", written_effort="") == "Written by Opus 5.6"
    assert written() == "Written by you"
    assert written(written_by=" ", written_effort="high") == "Written by you"


def test_a_changed_prompt_is_edited_by_the_user(conn, plain_dir):
    task = tasks.create(conn, "## Goal\nDo it.", plain_dir, **OPUS)
    for same in ({"title": "Another"}, {"model": "haiku", "effort": "low"},
                 {"prompt": "## Goal\nDo it."}, {"prompt": "\n## Goal\r\nDo it. \r\n"}):
        tasks.update(conn, task["id"], same)
        assert line(conn, task) == BY_OPUS, same
    tasks.update(conn, task["id"], {"prompt": "## Goal\nDo it well."})
    assert line(conn, task) == f"{BY_OPUS}, edited by you"
    tasks.update(conn, task["id"], {"title": "A third one"})
    assert line(conn, task) == f"{BY_OPUS}, edited by you"


def test_the_users_own_prompt_is_not_edited(conn, plain_dir):
    task = tasks.create(conn, "x", plain_dir)
    tasks.update(conn, task["id"], {"prompt": "y"})
    assert line(conn, task) == "Written by you"


def test_a_prompt_whose_author_is_not_known(conn, plain_dir):
    task = tasks.create(conn, "x", plain_dir, written_by=tasks.UNKNOWN_AUTHOR)
    assert line(conn, task) == "Author not recorded"
    tasks.update(conn, task["id"], {"prompt": "y"})
    assert line(conn, task) == "Author not recorded, edited by you"


def test_a_draft_records_its_author(conn, plain_dir):
    task = tasks.create(conn, project_dir=plain_dir, description="d")
    assert line(conn, task) is None  # Claude is writing
    tasks.fail_draft(conn, task["id"], "no")
    assert line(conn, task) is None  # there is no prompt
    tasks.start_draft(conn, task["id"])
    question = {"question": "Q", "assumption": "A", "blocking": False}
    tasks.finish_draft(conn, task["id"], {"prompt": "x", "questions": [question], **OPUS})
    assert line(conn, task) == BY_OPUS
    # The answer goes into the prompt, which is no edit of the user.
    assert "Yes." in tasks.answer(conn, task["id"], {"0": "Yes."})["prompt"]
    assert line(conn, task) == BY_OPUS
    tasks.update(conn, task["id"], {"prompt": "y"})
    assert line(conn, task) == f"{BY_OPUS}, edited by you"


def test_a_new_draft_is_not_edited(conn, plain_dir):
    task = tasks.create(conn, "x", plain_dir, description="d", prompt_edited=True, **OPUS)
    tasks.set_status(conn, task["id"], "drafting")
    tasks.finish_draft(conn, task["id"], {"prompt": "y", "written_by": "haiku"})
    assert line(conn, task) == "Written by Haiku"


def test_a_prompt_by_hand_after_a_failed_draft(conn, plain_dir):
    task = tasks.create(conn, project_dir=plain_dir, description="d")
    tasks.fail_draft(conn, task["id"], "no")
    tasks.update(conn, task["id"], {"prompt": "x"})
    assert line(conn, task) == "Written by you"
    tasks.update(conn, task["id"], {"prompt": "y"})
    assert line(conn, task) == "Written by you"


def test_the_prompt_of_a_task_that_merges(conn, repo):
    task = tasks.create(conn, "x", repo, merge_ref="main")
    assert line(conn, task) == "Written by claude-backlog"
    tasks.update(conn, task["id"], {"prompt": "y"})
    assert line(conn, task) == "Written by claude-backlog, edited by you"


@pytest.mark.parametrize("author, edit", [
    (OPUS, False), (OPUS, True), ({"written_by": "codex"}, True),
    ({"merge_ref": "main"}, True), ({}, True)])
def test_task_files_carry_the_author(conn, repo, author, edit):
    task = tasks.create(conn, "x", repo, **author)
    if edit:
        task = tasks.update(conn, task["id"], {"prompt": "y"})
    text = tasks.format_task_file(task)
    again = tasks.create(conn, **tasks.parse_task_file(text))
    assert line(conn, again) == line(conn, task)
    assert ("written-by" in text, "prompt-edited" in text) == \
        (bool(author), bool(author and edit))
