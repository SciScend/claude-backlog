"""The projects of the tasks: their names on the board and their colors (design
section 3, "Colours of the projects")."""

from __future__ import annotations

from collections import Counter
from pathlib import Path

__all__ = ["COLORS", "colors", "describe", "names"]

# How many colors the board has: seven hues, then the same ones with stripes.
# Which they are is in the style sheet (--project-0 and so on).
COLORS = 14


def names(folders) -> dict[str, str]:
    """What each folder is called: its own name, with as many of the folders above
    it as it takes to tell it from the others."""
    left = set(folders)
    found = {}
    depth = 1
    while left:
        labels = {f: "/".join(Path(f).parts[-depth:]) if depth < len(Path(f).parts)
                  else f for f in left}
        count = Counter(labels.values())
        ready = {f for f in left if count[labels[f]] == 1 or labels[f] == f}
        found.update((f, labels[f]) for f in ready)
        left -= ready
        depth += 1
    return found


def _projects(conn) -> list[tuple[str, int]]:
    """(project, 1 if it has an unfinished task) of every project with a task, also
    an archived one: the active ones first, then the oldest."""
    return [(r["project_dir"], int(r["since"] is not None)) for r in conn.execute(
        "SELECT project_dir, MIN(CASE WHEN status NOT IN ('done', 'archived') "
        "THEN created_at END) AS since FROM tasks GROUP BY project_dir "
        "ORDER BY since IS NULL, since, MIN(created_at), project_dir")]


def _assign(found, saved) -> dict[str, tuple[int, int]]:
    """(color, active) of each project. ``found``: from _projects(). ``saved``: the
    same as the result, from before; also of projects that have no task any more."""
    given = {p: saved[p][0] for p, _ in found if p in saved}
    held = Counter(given.values())  # by any project
    used = Counter(given[p] for p, active in found if active and p in given and saved[p][1])
    started = [p for p, active in found if active and not (p in saved and saved[p][1])]
    # Those that had a color choose first, so that no new project takes it.
    for project in sorted(started, key=lambda p: p not in given):
        last = given.get(project)
        if last is None or used[last] > min(used[c] for c in range(COLORS)):
            # One that no active project has, if possible also no finished one.
            color = min(range(COLORS), key=lambda c: (used[c], held[c], c))
            if last is not None:
                held[last] -= 1
            held[color] += 1
            given[project] = color
        used[given[project]] += 1
    for project, _ in found:
        if project not in given:
            given[project] = min(range(COLORS), key=lambda c: (held[c], c))
            held[given[project]] += 1
    return {**{p: (color, 0) for p, (color, _) in saved.items()},
            **{p: (given[p], active) for p, active in found}}


def _saved(conn) -> dict[str, tuple[int, int]]:
    return {r["project_dir"]: (r["color"], r["active"])
            for r in conn.execute("SELECT * FROM project_colors")}


def colors(conn) -> dict[str, int]:
    """The color of each project with a task. The table is brought up to date first,
    and written only when something changed."""
    found, saved = _projects(conn), _saved(conn)
    if _assign(found, saved) != saved:
        # No new revision: whoever reads the board gets the colors this way.
        conn.execute("BEGIN IMMEDIATE")
        try:
            found = _projects(conn)
            saved = _assign(found, _saved(conn))
            conn.executemany(
                "INSERT INTO project_colors (project_dir, color, active) VALUES (?, ?, ?) "
                "ON CONFLICT (project_dir) DO UPDATE SET color = excluded.color, "
                "active = excluded.active",
                [(p, color, active) for p, (color, active) in saved.items()])
            conn.execute("COMMIT")
        except BaseException:
            conn.execute("ROLLBACK")
            raise
    return {p: saved[p][0] for p, _ in found}


def describe(conn) -> list[dict]:
    """Every project with a task, for the board: first the active ones by name,
    then the others. ``open``: its unfinished tasks, ``tasks``: all but the
    archived ones."""
    rows = conn.execute(
        "SELECT project_dir, SUM(status NOT IN ('done', 'archived')) AS open, "
        "SUM(status != 'archived') AS tasks FROM tasks GROUP BY project_dir").fetchall()
    # Read after the projects, so that each has one, unless it was just deleted.
    color = colors(conn)
    rows = [r for r in rows if r["project_dir"] in color]
    label = names(r["project_dir"] for r in rows)
    found = [{"dir": r["project_dir"], "name": label[r["project_dir"]],
              "color": color[r["project_dir"]], "open": r["open"], "tasks": r["tasks"]}
             for r in rows]
    return sorted(found, key=lambda p: (not p["open"], p["name"].lower(), p["dir"]))
