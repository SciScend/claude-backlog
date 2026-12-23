"""The colors and names of the projects (design section 3, "Colours of the
projects")."""

import pytest

from claude_backlog import db, projects, tasks


@pytest.fixture
def add(conn, tmp_path):
    def make(name, status="queued"):
        folder = tmp_path / name
        folder.mkdir(parents=True, exist_ok=True)
        task = tasks.create(conn, "do it", str(folder))
        if status != "queued":
            tasks.set_status(conn, task["id"], status)
        return task["id"], str(folder)
    return make


def by_name(conn):
    return {p["name"]: p["color"] for p in projects.describe(conn)}


def test_active_projects_get_different_colors(conn, add):
    for name in ("a", "b", "c"):
        add(name)
    add("a", "hold")
    add("old", "done")
    add("older", "archived")
    assert by_name(conn) == {"a": 0, "b": 1, "c": 2, "old": 3, "older": 4}


@pytest.mark.parametrize("status", ["done", "archived"])
def test_a_project_with_only_finished_tasks_has_a_color(conn, add, status):
    add("a", status)
    assert by_name(conn) == {"a": 0}


@pytest.mark.parametrize("status", ["drafting", "hold", "queued", "running", "attention"])
def test_every_unfinished_state_keeps_the_project_active(conn, add, status):
    add("a", status)
    assert by_name(conn) == {"a": 0}


def test_what_other_projects_do_changes_no_color(conn, add):
    first, _ = add("a")
    add("b")
    before = by_name(conn)
    add("c")
    assert by_name(conn) == {**before, "c": 2}
    tasks.set_status(conn, first, "done")
    assert by_name(conn) == {"a": 0, "b": 1, "c": 2}  # a finished project keeps it
    add("d")
    tasks.set_status(conn, first, "archived")
    assert by_name(conn) == {"a": 0, "b": 1, "c": 2, "d": 3}


def test_active_projects_differ_although_finished_ones_hold_colors(conn, add):
    for number in range(projects.COLORS):
        add(f"old{number:02}", "done")
    before = by_name(conn)
    assert sorted(before.values()) == list(range(projects.COLORS))
    for number in range(projects.COLORS):
        add(f"new{number:02}")
        by_name(conn)
    now = by_name(conn)
    assert sorted(c for p, c in now.items() if p.startswith("new")) == list(
        range(projects.COLORS))
    assert {p: now[p] for p in before} == before


def test_a_project_that_is_active_again_gets_its_last_color_if_it_is_free(conn, add):
    add("a", "done")
    add("b", "done")
    for number in range(projects.COLORS - 2):
        add(f"p{number:02}")
    before = by_name(conn)
    assert (before["a"], before["b"]) == (12, 13)
    add("c")  # no color is without a project, so it shares one with a finished one
    assert by_name(conn) == {**before, "c": 12}
    add("b")
    assert by_name(conn) == {**before, "c": 12}
    add("a")  # all are taken by active projects, 12 as often as the others
    assert by_name(conn) == {**before, "c": 12}


def test_a_project_that_is_active_again_changes_a_color_that_is_taken(conn, add):
    add("a", "done")
    _, folder = add("b")
    assert by_name(conn) == {"a": 1, "b": 0}
    conn.execute("UPDATE project_colors SET color = 1 WHERE project_dir = ?", (folder,))
    assert by_name(conn) == {"a": 1, "b": 1}
    add("a")
    assert by_name(conn) == {"a": 0, "b": 1}


def test_a_new_project_does_not_take_the_color_of_one_that_starts_again(conn, add):
    for number in range(projects.COLORS):
        add(f"p{number:02}", "done")
    before = by_name(conn)
    add("new")
    add("p00")
    assert by_name(conn) == {**before, "new": 1}


def test_a_database_from_before_finished_projects_had_a_color(conn, add):
    """It has rows only for the projects that were active while it had the table."""
    dirs = {name: add(name, status)[1] for name, status in (
        ("old", "archived"), ("done", "done"), ("a", "queued"), ("b", "hold"),
        ("last", "done"))}
    conn.executemany("INSERT INTO project_colors VALUES (?, ?, ?)",
                     [(dirs["a"], 5, 1), (dirs["b"], 0, 1), (dirs["last"], 5, 0)])
    assert by_name(conn) == {"a": 5, "b": 0, "last": 5, "old": 1, "done": 2}


def test_a_project_without_tasks_leaves_its_color(conn, add):
    task, _ = add("a")
    by_name(conn)
    conn.execute("DELETE FROM tasks WHERE id = ?", (task,))
    add("b")
    assert by_name(conn) == {"b": 0}


def test_the_colors_are_the_same_for_another_connection(conn, add):
    for name in ("a", "b"):
        add(name)
    before = projects.colors(conn)
    other = db.connect()
    assert projects.colors(other) == before
    other.close()


def test_only_a_change_writes(conn, add):
    add("a")
    projects.colors(conn)
    changes, revision = conn.total_changes, db.revision(conn)
    projects.colors(conn)
    assert conn.total_changes == changes
    add("b")
    projects.colors(conn)
    assert db.revision(conn) == revision + 1  # the new task, not its color
    add("c", "archived")
    projects.colors(conn)
    changes, revision = conn.total_changes, db.revision(conn)
    projects.colors(conn)
    assert (conn.total_changes, db.revision(conn)) == (changes, revision)


def test_with_no_color_left_the_least_used_is_given_twice(conn, add):
    for number in range(projects.COLORS + 2):
        add(f"p{number:02}")
    given = [color for _, color in sorted(by_name(conn).items())]
    assert given == [*range(projects.COLORS), 0, 1]


def test_more_finished_projects_than_colors_share_the_least_used(conn, add):
    for number in range(2 * projects.COLORS + 1):
        add(f"p{number:02}", "done")
    given = [color for _, color in sorted(by_name(conn).items())]
    assert given == [*range(projects.COLORS), *range(projects.COLORS), 0]


def test_folders_with_the_same_name_are_told_apart():
    assert projects.names(["/w/site", "/w/api", "/home/me/site"]) == {
        "/w/site": "w/site", "/w/api": "api", "/home/me/site": "me/site"}
    assert projects.names(["/a/x/site", "/b/x/site"]) == {
        "/a/x/site": "a/x/site", "/b/x/site": "b/x/site"}
    assert projects.names(["/site", "/a/site"]) == {"/site": "/site", "/a/site": "a/site"}


def test_the_active_projects_come_first(conn, add):
    add("a", "done")
    add("z")
    add("z", "done")
    assert [(p["name"], p["open"], p["tasks"]) for p in projects.describe(conn)] == [
        ("z", 1, 2), ("a", 0, 1)]
