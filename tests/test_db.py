"""The migrations: cut short, by several processes at once, and the copy from before."""

import multiprocessing
import os
import re
import shutil
import sqlite3
from pathlib import Path

import pytest

from claude_backlog import db, settings, tasks

# Its own process for each attempt at a migration; fork, so that it starts fast.
fork = multiprocessing.get_context("fork")


def old_database(path, version):
    """A database as the version of the program with schema ``version`` left it, with
    a task and an attempt."""
    old = sqlite3.connect(path, isolation_level=None)
    old.execute("PRAGMA journal_mode = WAL")
    old.execute("PRAGMA synchronous = OFF")  # faster; only here
    for number in range(1, version + 1):
        step = db.MIGRATIONS[number]
        step(old) if callable(step) else old.executescript(step)
    old.execute("UPDATE meta SET schema_version = ?", (version,))
    old.execute("INSERT INTO tasks (id, title, prompt, project_dir, created_at, "
                "updated_at) VALUES ('t', 'My task', 'p', '/', 1, 1)")
    old.execute("INSERT INTO runs (task_id, started_at) VALUES ('t', 1)")
    old.close()


def schema(conn):
    """Everything that the migrations make, to compare two databases."""
    return sorted(tuple(row) for row in conn.execute(
        "SELECT type, name, sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'"))


def backup_of(path, version):
    return path.with_name(f"{path.name}.schema-{version}")


def content(path):
    """The schema version and the titles of the tasks, read without migrating."""
    conn = sqlite3.connect(path)
    try:
        return (conn.execute("SELECT schema_version FROM meta").fetchone()[0],
                [row[0] for row in conn.execute("SELECT title FROM tasks")])
    finally:
        conn.close()


def _open_and_die(path, statement):
    """Open the database and die, as at a power cut, before the given statement."""
    real, seen = sqlite3.connect, 0

    def count(_sql):
        nonlocal seen
        seen += 1
        if seen == statement:
            os._exit(9)

    def connect(*args, **kwargs):
        conn = real(*args, **kwargs)
        conn.set_trace_callback(count)
        return conn

    sqlite3.connect = connect
    db.connect(path)
    os._exit(0)


@pytest.mark.parametrize("version", [0, 1, 15, 23])
def test_a_migration_cut_short_anywhere_leaves_a_database_that_opens(tmp_path, version):
    new = db.connect(tmp_path / "new.db")
    expected = schema(new)
    new.close()
    if version:
        old_database(tmp_path / "old.db", version)
    statement, code = 0, 9
    while code == 9:
        statement += 1
        folder = tmp_path / str(statement)
        folder.mkdir()
        path = folder / "backlog.db"
        if version:
            shutil.copy(tmp_path / "old.db", path)
        process = fork.Process(target=_open_and_die, args=(path, statement))
        process.start()
        process.join(60)
        code = process.exitcode
        if version:  # all of the migration, or nothing of it
            assert content(path) in [(version, ["My task"]),
                                     (db.SCHEMA_VERSION, ["My task"])]
        conn = db.connect(path)
        assert schema(conn) == expected, f"cut short at statement {statement}"
        assert conn.execute("SELECT COUNT(*) FROM runs").fetchone()[0] == bool(version)
        conn.close()
        if version:
            assert content(backup_of(path, version)) == (version, ["My task"])
            assert sorted(p.name for p in folder.glob("*schema*")) == [
                f"backlog.db.schema-{version}"], "nothing half made is left"
    assert code == 0
    assert statement > 10


def _open_with_others(path, barrier, results):
    barrier.wait()
    try:
        conn = db.connect(path)
        version = conn.execute("SELECT schema_version FROM meta").fetchone()[0]
        conn.close()
        results.put(version)
    except Exception as exc:
        results.put(repr(exc))


@pytest.mark.parametrize("version", [0, 8, 23])
def test_several_processes_may_open_an_old_database_at_once(tmp_path, version):
    for attempt in range(8):
        path = tmp_path / f"{attempt}.db"
        if version:
            old_database(path, version)
        barrier, results = fork.Barrier(4), fork.Queue()
        processes = [fork.Process(target=_open_with_others, args=(path, barrier, results))
                     for _ in range(4)]
        for process in processes:
            process.start()
        assert [results.get(timeout=60) for _ in processes] == [db.SCHEMA_VERSION] * 4
        for process in processes:
            process.join(60)
        if version:
            assert content(path) == (db.SCHEMA_VERSION, ["My task"])
            assert content(backup_of(path, version)) == (version, ["My task"])


def test_a_process_that_read_the_old_version_late_changes_nothing(tmp_path, monkeypatch):
    """Another process migrates between the look at the version and the migration."""
    path = tmp_path / "backlog.db"
    old_database(path, 15)
    real = db._version
    looks = []

    def version(conn):
        found = real(conn)
        looks.append(found)
        if len(looks) == 1:
            monkeypatch.setattr(db, "_version", real)
            db.connect(path).close()
        return found

    monkeypatch.setattr(db, "_version", version)
    db.connect(path).close()
    assert looks[0] == 15
    assert content(path) == (db.SCHEMA_VERSION, ["My task"])
    assert content(backup_of(path, 15)) == (15, ["My task"])


def test_a_new_or_current_database_gets_no_copy(tmp_path):
    db.connect(tmp_path / "backlog.db").close()
    db.connect(tmp_path / "backlog.db").close()
    assert not list(tmp_path.glob("*schema*"))


def test_without_room_for_the_copy_nothing_is_migrated(tmp_path):
    path = tmp_path / "backlog.db"
    old_database(path, 23)
    in_the_way = path.with_name("backlog.db.schema-23")
    in_the_way.mkdir()
    with pytest.raises(OSError):
        db.connect(path)
    assert content(path) == (23, ["My task"])
    in_the_way.rmdir()
    db.connect(path).close()
    assert content(path) == (db.SCHEMA_VERSION, ["My task"])


def test_a_database_of_a_newer_version_is_refused_and_not_touched(tmp_path):
    path = tmp_path / "backlog.db"
    db.connect(path).close()
    conn = sqlite3.connect(path)
    conn.execute("UPDATE meta SET schema_version = schema_version + 1")
    conn.commit()
    conn.close()
    with pytest.raises(RuntimeError, match="newer than this version") as refused:
        db.connect(path)
    assert str(db.SCHEMA_VERSION + 1) in str(refused.value)
    assert content(path) == (db.SCHEMA_VERSION + 1, [])
    assert not list(tmp_path.glob("*schema*"))


REBUILD = """
CREATE TABLE new_tasks AS SELECT * FROM tasks;
DROP TABLE tasks;
ALTER TABLE new_tasks RENAME TO tasks;
CREATE UNIQUE INDEX new_tasks_id ON tasks (id);
"""


def test_a_migration_that_rebuilds_a_table_keeps_what_refers_to_it(tmp_path, monkeypatch):
    """DROP TABLE deletes the rows, and with foreign keys on also the attempts."""
    path = tmp_path / "backlog.db"
    old_database(path, db.SCHEMA_VERSION)
    monkeypatch.setitem(db.MIGRATIONS, db.SCHEMA_VERSION + 1, REBUILD)
    monkeypatch.setattr(db, "SCHEMA_VERSION", db.SCHEMA_VERSION + 1)
    conn = db.connect(path)
    assert conn.execute("SELECT COUNT(*) FROM runs").fetchone()[0] == 1
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    conn.close()


def test_a_migration_that_loses_what_a_row_refers_to_is_undone(tmp_path, monkeypatch):
    path = tmp_path / "backlog.db"
    old_database(path, db.SCHEMA_VERSION)
    before = db.SCHEMA_VERSION
    monkeypatch.setitem(db.MIGRATIONS, before + 1, "DELETE FROM tasks;")
    monkeypatch.setattr(db, "SCHEMA_VERSION", before + 1)
    with pytest.raises(sqlite3.IntegrityError):
        db.connect(path)
    assert content(path) == (before, ["My task"])


def test_a_row_that_refers_to_nothing_already_does_not_stop_a_migration(tmp_path):
    path = tmp_path / "backlog.db"
    old_database(path, 23)
    conn = sqlite3.connect(path)
    conn.execute("INSERT INTO runs (task_id, started_at) VALUES ('gone', 1)")
    conn.commit()
    conn.close()
    db.connect(path).close()
    assert content(path) == (db.SCHEMA_VERSION, ["My task"])


# --- schema 27 -------------------------------------------------------------------

DEAD = {"threshold", "next_threshold", "spend", "max_attempts", "window_limit",
        "window_budget", "rest_for"}


def columns(conn, table):
    return {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}


def test_the_columns_of_a_task_are_those_of_the_design(tmp_path):
    design = Path(__file__).parents[1].joinpath("docs/design.md").read_text()
    table = design.split("**tasks**")[1].split("**runs**")[0]
    listed = {name for line in table.splitlines() if line.startswith("| `")
              for name in re.findall(r"`(\w+)`", line.split("|")[1])}
    conn = db.connect(tmp_path / "backlog.db")
    assert columns(conn, "tasks") == listed
    assert not DEAD & listed
    conn.close()


def before_27(path):
    old_database(path, 26)
    old = sqlite3.connect(path)
    for name, status, note in (
            ("paused", "hold", "paused by you"),
            ("left", "hold", "paused by you; 1 temporary or big new file(s) not committed"),
            ("held", "hold", None),
            ("again", "queued", "paused by you; 1 temporary file")):
        old.execute("INSERT INTO tasks (id, title, prompt, project_dir, created_at, "
                    "updated_at, status, note, spend, window_budget) "
                    "VALUES (?, ?, 'p', '/', 1, 1, ?, ?, '5', 40)",
                    (name, name, status, note))
    old.execute("DELETE FROM runs")
    old.executemany("INSERT INTO runs (id, task_id, started_at, ended_at, result, agent) "
                    "VALUES (?, ?, ?, ?, ?, ?)", [
                        (1, "held", 10, 20, "done", None),
                        (2, "held", 30, None, None, None),
                        (3, "held", 40, None, None, "codex"),
                        (4, "left", 50, None, None, None)])
    old.commit()
    old.close()


def test_schema_27_drops_what_nothing_uses_and_notes_the_paused_tasks(tmp_path):
    path = tmp_path / "backlog.db"
    before_27(path)
    conn = db.connect(path)
    assert not DEAD & columns(conn, "tasks")
    assert {row["id"]: row["paused"] for row in conn.execute("SELECT * FROM tasks")} == {
        "t": 0, "paused": 1, "left": 1, "held": 0, "again": 0}
    # The attempts from before other agents were all Claude's.
    assert [row[0] for row in conn.execute("SELECT agent FROM runs ORDER BY id")] == [
        "claude", "claude", "codex", "claude"]
    conn.close()


def test_schema_28_brings_the_states_up_to_date(tmp_path):
    path = tmp_path / "backlog.db"
    old_database(path, 27)
    old = sqlite3.connect(path)
    for name, status, paused, note, attempts, finished_at in (
            ("paused", "hold", 0, "paused by you; 1 temporary file", 1, None),
            ("resumed", "hold", 1, None, 0, None),
            ("given-up", "archived", 0, None, 1, 5),
            ("was-done", "archived", 0, None, 2, 5),
            ("never-ran", "archived", 0, None, 0, None),
            ("old-report", "hold", 0, None, 1, 5),
            ("done", "done", 0, None, 1, 5)):
        old.execute("INSERT INTO tasks (id, title, prompt, project_dir, created_at, "
                    "updated_at, status, paused, note, attempts, finished_at) "
                    "VALUES (?, ?, 'p', '/', 1, 1, ?, ?, ?, ?, ?)",
                    (name, name, status, paused, note, attempts, finished_at))
    old.executemany("INSERT INTO runs (task_id, started_at, ended_at, result) "
                    "VALUES (?, ?, ?, ?)", [
                        ("given-up", 1, 2, "done"), ("given-up", 3, 4, "attention"),
                        ("was-done", 1, 2, "attention"), ("was-done", 3, 4, "done")])
    old.commit()
    old.close()
    conn = db.connect(path)
    got = {row["id"]: (row["paused"], row["archived_from"], row["attempts"],
                       row["finished_at"]) for row in conn.execute("SELECT * FROM tasks")}
    conn.close()
    assert got == {
        "t": (0, None, 0, None), "paused": (1, None, 1, None),
        "resumed": (0, None, 0, None), "given-up": (0, None, 1, 5),
        "was-done": (0, "done", 2, 5), "never-ran": (0, None, 0, None),
        "old-report": (0, None, 0, None), "done": (0, None, 1, 5)}


def test_a_task_has_at_most_one_open_attempt(tmp_path):
    path = tmp_path / "backlog.db"
    before_27(path)
    conn = db.connect(path)
    # Two were open, from an error that left the first one so: the last one stays.
    assert [tuple(row) for row in conn.execute(
        "SELECT id, ended_at, result FROM runs ORDER BY id")] == [
            (1, 20, "done"), (2, 30, "interrupted"), (3, None, None), (4, None, None)]
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO runs (task_id, started_at) VALUES ('held', 60)")
    conn.execute("UPDATE runs SET ended_at = 60 WHERE id = 3")
    conn.execute("INSERT INTO runs (task_id, started_at) VALUES ('held', 70)")
    conn.close()


def test_an_older_sqlite_keeps_the_columns(tmp_path, monkeypatch):
    """DROP COLUMN came with SQLite 3.35; Python 3.10 can have an older one."""
    path = tmp_path / "backlog.db"
    before_27(path)
    monkeypatch.setattr(sqlite3, "sqlite_version_info", (3, 34, 1))
    conn = db.connect(path)
    assert columns(conn, "tasks") >= DEAD
    assert "paused" in columns(conn, "tasks")
    assert conn.execute("SELECT schema_version FROM meta").fetchone()[0] >= 27
    conn.close()


def test_schema_29_says_who_wrote_the_older_prompts(tmp_path):
    path = tmp_path / "backlog.db"
    old_database(path, 28)
    old = sqlite3.connect(path)
    for name, prompt, description, questions, merge_ref in (
            ("drafted", "p", "d", "[]", None),
            ("by-hand", "p", None, None, None),
            ("asked", "p", None, '[{"question": "Q", "asked": 1}]', None),
            ("failed", "", "d", None, None),
            ("failed-by-hand", "p", "d", None, None),
            ("update", "p", None, None, "main")):
        old.execute("INSERT INTO tasks (id, title, prompt, project_dir, created_at, "
                    "updated_at, description, questions, merge_ref) "
                    "VALUES (?, ?, ?, '/', 1, 1, ?, ?, ?)",
                    (name, name, prompt, description, questions, merge_ref))
    old.commit()
    old.close()
    conn = db.connect(path)
    got = {row["id"]: row["written_by"] for row in conn.execute("SELECT * FROM tasks")}
    assert got == {"t": "unknown", "drafted": "claude", "by-hand": "unknown",
                   "asked": "unknown", "failed": None, "failed-by-hand": None,
                   "update": "claude-backlog"}
    assert {tuple(row) for row in conn.execute(
        "SELECT written_effort, prompt_edited FROM tasks")} == {(None, 0)}
    assert tasks.written_line(tasks.get(conn, "drafted")) == "Written by Claude"
    assert tasks.written_line(tasks.get(conn, "by-hand")) == "Author not recorded"
    assert tasks.written_line(tasks.get(conn, "failed-by-hand")) == "Written by you"
    conn.close()


def test_schema_30_adds_the_commits_of_a_task_without_asking_git(tmp_path):
    path = tmp_path / "backlog.db"
    old_database(path, 29)
    old = sqlite3.connect(path)
    old.execute("UPDATE tasks SET repo_root = '/gone', branch = 'b', base_commit = 'c'")
    old.commit()
    old.close()
    conn = db.connect(path)
    task = tasks.get(conn, "t")
    assert (task["kept_base"], task["kept_tip"], task["branch"]) == (None, None, "b")
    conn.close()


def test_schema_31_starts_everybody_on_the_automatic_5_hour_ceiling(tmp_path):
    path = tmp_path / "backlog.db"
    old_database(path, 30)
    old = sqlite3.connect(path)
    for key, value in (("window_limit", "70.0"), ("window_margin", "5.0"),
                       ("keep", "40.0")):
        old.execute("INSERT INTO settings VALUES (?, ?)", (key, value))
    old.commit()
    old.close()
    conn = db.connect(path)
    conf = settings.get_all(conn)
    assert (conf["window_limit"], conf["window_margin"], conf["keep"]) == (None, 5, 40)
    settings.update(conn, {"window_limit": 60})
    conn.close()
    conn = db.connect(path)  # only once: what is saved after it stays
    assert settings.get(conn, "window_limit") == 60
    conn.close()
