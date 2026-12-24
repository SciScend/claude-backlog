"""The migrations: cut short, by several processes at once, and the copy from before."""

import multiprocessing
import os
import shutil
import sqlite3

import pytest

from claude_backlog import db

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
