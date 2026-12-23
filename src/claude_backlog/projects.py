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


def _active(conn) -> list[str]:
    """The projects with an unfinished task, the longest active first."""
    return [r["project_dir"] for r in conn.execute(
        "SELECT project_dir FROM tasks WHERE status NOT IN ('done', 'archived') "
        "GROUP BY project_dir ORDER BY MIN(created_at), project_dir")]


def _assign(active, saved) -> dict[str, tuple[int, int]]:
    """(color, active) of each project. ``saved``: the same from before."""
    keep = {p: saved[p][0] for p in active if p in saved and saved[p][1]}
    used = Counter(keep.values())
    for project in active:
        if project in keep:
            continue
        last = saved[project][0] if project in saved else None
        if last is None or used[last]:
            # The first free one; with none free, the first of the least used.
            last = min(range(COLORS), key=lambda c: (used[c], c))
        keep[project] = last
        used[last] += 1
    return {**{p: (color, 0) for p, (color, _) in saved.items()},
            **{p: (color, 1) for p, color in keep.items()}}


def _saved(conn) -> dict[str, tuple[int, int]]:
    return {r["project_dir"]: (r["color"], r["active"])
            for r in conn.execute("SELECT * FROM project_colors")}


def colors(conn) -> dict[str, int]:
    """The color of each active project. The table is brought up to date first,
    and written only when something changed."""
    saved = _saved(conn)
    if _assign(_active(conn), saved) != saved:
        # No new revision: whoever reads the board gets the colors this way.
        conn.execute("BEGIN IMMEDIATE")
        try:
            saved = _assign(_active(conn), _saved(conn))
            conn.executemany(
                "INSERT INTO project_colors (project_dir, color, active) VALUES (?, ?, ?) "
                "ON CONFLICT (project_dir) DO UPDATE SET color = excluded.color, "
                "active = excluded.active",
                [(p, color, active) for p, (color, active) in saved.items()])
            conn.execute("COMMIT")
        except BaseException:
            conn.execute("ROLLBACK")
            raise
    return {p: color for p, (color, active) in saved.items() if active}


def describe(conn) -> list[dict]:
    """Every project with a task, for the board: first the active ones by name,
    then the others. ``open``: its unfinished tasks, ``tasks``: all but the
    archived ones."""
    color = colors(conn)
    rows = conn.execute(
        "SELECT project_dir, SUM(status NOT IN ('done', 'archived')) AS open, "
        "SUM(status != 'archived') AS tasks FROM tasks GROUP BY project_dir").fetchall()
    label = names(r["project_dir"] for r in rows)
    found = [{"dir": r["project_dir"], "name": label[r["project_dir"]],
              "color": color.get(r["project_dir"]), "open": r["open"], "tasks": r["tasks"]}
             for r in rows]
    return sorted(found, key=lambda p: (not p["open"], p["name"].lower(), p["dir"]))
