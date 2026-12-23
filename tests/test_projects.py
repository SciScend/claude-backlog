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
    assert by_name(conn) == {"a": 0, "b": 1, "c": 2, "old": None, "older": None}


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
    assert by_name(conn) == {"a": None, "b": 1, "c": 2}
    add("d")  # the color of "a" is free again
    assert by_name(conn) == {"a": None, "b": 1, "c": 2, "d": 0}


def test_a_project_that_is_active_again_gets_its_last_color_if_it_is_free(conn, add):
    add("a")
    b, _ = add("b")
    c, _ = add("c")
    by_name(conn)
    for task in (b, c):
        tasks.set_status(conn, task, "done")
    assert by_name(conn) == {"a": 0, "b": None, "c": None}
    add("c")
    assert by_name(conn)["c"] == 2  # not 1, the first free one
    add("d")  # takes the color that "b" had
    add("b")
    assert by_name(conn) == {"a": 0, "b": 3, "c": 2, "d": 1}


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


def test_with_no_color_left_the_least_used_is_given_twice(conn, add):
    for number in range(projects.COLORS + 2):
        add(f"p{number:02}")
    given = [color for _, color in sorted(by_name(conn).items())]
    assert given == [*range(projects.COLORS), 0, 1]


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
