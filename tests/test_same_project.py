"""Tasks on the same project: "start after" and the merge check."""

import shutil
import sqlite3
import subprocess
from pathlib import Path

import pytest

from claude_backlog import cli, conflicts, db, gitops, paths, server, settings, tasks
from claude_backlog.runner import Runner
from claude_backlog.tasks import TaskError
from conftest import git
from test_runner import FakeInhibitor, run_queue
from test_server import client  # noqa: F401  (the fixture)


def make_runner():
    return Runner(inhibitor=FakeInhibitor(), notifier=lambda t, b: None)


def done_in(conn, task_id):
    return tasks.get(conn, task_id)["status"] == "done"


# --- start after ----------------------------------------------------------------


def test_start_after_is_checked(conn, repo, plain_dir, tmp_path):
    a = tasks.create(conn, "a", repo)
    b = tasks.create(conn, "b", repo, after_task=a["id"])
    assert b["after_task"] == a["id"]
    with pytest.raises(TaskError, match="no task"):
        tasks.create(conn, "c", repo, after_task="nope-99")
    with pytest.raises(TaskError, match="same repository"):
        tasks.create(conn, "c", plain_dir, after_task=a["id"])
    with pytest.raises(TaskError, match="itself"):
        tasks.update(conn, a["id"], {"after_task": a["id"]})
    with pytest.raises(TaskError, match="each other"):
        tasks.update(conn, a["id"], {"after_task": b["id"]})
    # Clearing it from the edit form sends an empty value.
    assert tasks.update(conn, b["id"], {"after_task": ""})["after_task"] is None
    # Two folders that are not repositories only match when they are the same.
    other = tmp_path / "other"
    other.mkdir()
    p = tasks.create(conn, "p", plain_dir)
    tasks.create(conn, "q", plain_dir, after_task=p["id"])
    with pytest.raises(TaskError, match="same repository"):
        tasks.create(conn, "r", other, after_task=p["id"])


def test_start_after_is_fixed_once_the_task_has_run(conn, repo):
    a = tasks.create(conn, "a", repo)
    b = tasks.create(conn, "b", repo)
    tasks.set_status(conn, b["id"], "queued", attempts=1)
    with pytest.raises(TaskError, match="fixed"):
        tasks.update(conn, b["id"], {"after_task": a["id"]})
    tasks.update(conn, b["id"], {"after_task": "", "title": "same"})


def test_a_waiting_task_is_skipped_until_the_other_is_done(conn, repo):
    a = tasks.create(conn, "a", repo, status="hold")
    b = tasks.create(conn, "b", repo, after_task=a["id"])
    assert tasks.waits_for(conn, b)["id"] == a["id"]
    assert tasks.runnable(conn) == []
    assert tasks.next_queued(conn) is None
    tasks.set_status(conn, a["id"], "done")
    assert tasks.waits_for(conn, tasks.get(conn, b["id"])) is None
    assert tasks.next_queued(conn)["id"] == b["id"]
    tasks.set_status(conn, a["id"], "archived")
    assert tasks.next_queued(conn)["id"] == b["id"]


def test_deleting_a_task_frees_the_ones_after_it(conn, repo):
    a = tasks.create(conn, "a", repo, status="hold")
    b = tasks.create(conn, "b", repo, after_task=a["id"])
    tasks.delete(conn, a["id"])
    assert tasks.get(conn, b["id"])["after_task"] is None
    assert tasks.next_queued(conn)["id"] == b["id"]


def test_task_file_keeps_start_after(conn, repo):
    a = tasks.create(conn, "a", repo)
    b = tasks.create(conn, "b", repo, after_task=a["id"])
    text = tasks.format_task_file(b)
    assert f"after: {a['id']}" in text
    assert tasks.parse_task_file(text)["after_task"] == a["id"]


def test_cli_add_after(conn, repo, capsys):
    a = tasks.create(conn, "a", repo)
    assert cli.main(["add", "-C", str(repo), "--after", a["id"], "Then this"]) == 0
    assert f"starts after: {a['id']}" in capsys.readouterr().out
    assert tasks.queue(conn)[-1]["after_task"] == a["id"]


def test_the_runner_starts_it_from_the_other_tasks_branch(conn, repo, plan, calls):
    # Queued first, but it waits; the other task runs, then this one, in one run.
    b = tasks.create(conn, "b", repo)
    a = tasks.create(conn, "a", repo)
    tasks.update(conn, b["id"], {"after_task": a["id"]})
    plan({"exit": 0, "summary": True, "commit": True, "file": "a.txt"},
         {"exit": 0, "summary": True, "commit": True, "file": "b.txt"})
    run_queue(make_runner())
    assert done_in(conn, a["id"]) and done_in(conn, b["id"])
    assert len(calls()) == 2
    b = tasks.get(conn, b["id"])
    assert b["base_commit"] == git(repo, "rev-parse", f"backlog/{a['id']}")
    assert b["base_ref"] == f"backlog/{a['id']}"
    prompt = (paths.task_dir(b["id"]) / "prompt.md").read_text()
    assert f"started\n  from backlog/{a['id']} at" in prompt
    assert 'the branch of the task "a"' in prompt
    files = git(repo, "ls-tree", "--name-only", f"backlog/{b['id']}").split()
    assert "a.txt" in files and "b.txt" in files
    # Its own commits are only its own.
    assert len(gitops.commits(str(repo), b["base_commit"], b["branch"])) == 1


def test_after_a_merged_task_it_starts_from_the_base_branch(conn, repo, plan):
    a = tasks.create(conn, "a", repo)
    plan({"exit": 0, "summary": True, "commit": True, "file": "a.txt"})
    run_queue(make_runner())
    git(repo, "merge", "-q", "--no-edit", f"backlog/{a['id']}")
    (repo / "later.txt").write_text("x\n")
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "later on main")
    b = tasks.create(conn, "b", repo, after_task=a["id"])
    plan({"exit": 0, "summary": True})
    run_queue(make_runner())
    b = tasks.get(conn, b["id"])
    assert b["base_commit"] == git(repo, "rev-parse", "main")
    assert b["base_ref"] is None
    assert "from main at" in (paths.task_dir(b["id"]) / "prompt.md").read_text()


def test_the_run_says_why_it_stopped_when_only_waiting_tasks_are_left(conn, repo):
    a = tasks.create(conn, "a", repo, status="hold")
    tasks.create(conn, "b", repo, after_task=a["id"])
    r = make_runner()
    run_queue(r)
    assert r.last_stop["reason"] == "the tasks left in the queue wait for other tasks"


def test_old_databases_get_the_new_column(tmp_path):
    path = tmp_path / "old.db"
    old = sqlite3.connect(path)
    old.executescript(db.MIGRATIONS[1])
    old.close()
    conn = db.connect(path)
    version = conn.execute("SELECT schema_version FROM meta").fetchone()[0]
    assert version == db.SCHEMA_VERSION
    columns = {r[1] for r in conn.execute("PRAGMA table_info(tasks)")}
    assert {"after_task", "base_ref", "description", "draft_target", "draft_error",
            "questions", "merge_ref"} <= columns
    conn.close()


# --- the merge check ------------------------------------------------------------


def branch_with(repo, name, files, base="main"):
    git(repo, "branch", name, base)
    git(repo, "switch", "-q", name)
    for file, text in files.items():
        (repo / file).write_text(text)
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", f"work on {name}")
    git(repo, "switch", "-q", "main")


def test_merge_conflicts(repo):
    branch_with(repo, "one", {"README.md": "one\n"})
    branch_with(repo, "two", {"README.md": "two\n"})
    branch_with(repo, "three", {"other.txt": "x\n"})
    assert gitops.merge_conflicts(str(repo), "one", "two") == ["README.md"]
    assert gitops.merge_conflicts(str(repo), "one", "three") == []
    assert gitops.merge_conflicts(str(repo), "one", "no-such-branch") is None
    assert gitops.is_ancestor(str(repo), "main", "one")
    assert not gitops.is_ancestor(str(repo), "one", "two")
    assert set(gitops.branch_tips(str(repo))) == {"main", "one", "two", "three"}


def finished(conn, repo, title, files):
    task = tasks.create(conn, title, repo)
    base = git(repo, "rev-parse", "main")
    branch = f"backlog/{task['id']}"
    branch_with(repo, branch, files)
    return tasks.set_status(conn, task["id"], "done", branch=branch, base_commit=base,
                            attempts=1)


def cards_by_title(client):  # noqa: F811
    return {c["title"]: c for c in client.get("/api/state").json()["tasks"]}


def test_the_board_shows_conflicts_between_finished_tasks(client, conn, repo):  # noqa: F811
    finished(conn, repo, "one", {"README.md": "one\n"})
    finished(conn, repo, "two", {"README.md": "two\n"})
    finished(conn, repo, "three", {"other.txt": "x\n"})
    cards = cards_by_title(client)
    assert [c["with"] for c in cards["one"]["conflicts"]] == ["two"]
    assert cards["one"]["conflicts"][0]["files"] == ["README.md"]
    assert [c["with"] for c in cards["two"]["conflicts"]] == ["one"]
    assert cards["three"]["conflicts"] == []


def test_the_board_shows_conflicts_with_the_base_branch_and_merges(client, conn, repo):  # noqa: F811
    one = finished(conn, repo, "one", {"README.md": "one\n"})
    two = finished(conn, repo, "two", {"other.txt": "x\n"})
    (repo / "README.md").write_text("changed on main\n")
    git(repo, "commit", "-q", "-am", "main moves on")
    git(repo, "merge", "-q", "--no-edit", two["branch"])
    cards = cards_by_title(client)
    assert cards["one"]["conflicts"] == [{"with": "main", "task_id": None,
                                          "files": ["README.md"]}]
    assert cards["two"]["merged"] is True
    assert cards["two"]["conflicts"] == []
    detail = client.get(f"/api/tasks/{one['id']}").json()
    assert detail["task"]["conflicts"][0]["files"] == ["README.md"]


def test_an_archived_task_knows_that_it_was_merged(client, conn, repo):  # noqa: F811
    one = finished(conn, repo, "one", {"one.txt": "x\n"})
    two = finished(conn, repo, "two", {"two.txt": "x\n"})
    git(repo, "merge", "-q", "--no-edit", one["branch"])
    for task, merged in ((one, True), (two, False)):
        tasks.archive(conn, task["id"])
        found = client.get(f"/api/tasks/{task['id']}").json()["task"]
        assert (found["status"], found["merged"]) == ("archived", merged)


def test_the_board_shows_who_a_task_waits_for(client, conn, repo):  # noqa: F811
    a = tasks.create(conn, "first", repo, status="hold")
    r = client.post("/api/tasks", json={"prompt": "second", "project_dir": str(repo),
                                        "after_task": a["id"]})
    assert r.status_code == 200
    card = cards_by_title(client)["second"]
    assert card["after_title"] == "first"
    assert card["waiting"] is True
    tasks.set_status(conn, a["id"], "done")
    assert cards_by_title(client)["second"]["waiting"] is False
    info = client.get("/api/project-info", params={"path": str(repo)}).json()
    assert info["root"] == str(repo)


# --- many finished tasks ----------------------------------------------------------


@pytest.fixture
def git_calls(monkeypatch):
    """The git commands that run, by their first word after the options."""
    calls, start = [], subprocess.Popen.__init__

    def note(self, args, *more, **options):
        if isinstance(args, list) and args[0] == "git":
            calls.append(args[3] if args[1] == "-c" else args[1])
        start(self, args, *more, **options)

    monkeypatch.setattr(subprocess.Popen, "__init__", note)
    return calls


def test_git_is_not_asked_about_every_finished_task_again(client, conn, repo, git_calls):  # noqa: F811
    made = [finished(conn, repo, f"t{i}", {f"{i}.txt": "x\n"}) for i in range(4)]
    git(repo, "merge", "-q", "--no-edit", made[0]["branch"])
    first = cards_by_title(client)
    assert [c["commits"] for c in first.values()] == [1] * 4
    git_calls.clear()
    assert cards_by_title(client) == first
    assert git_calls == ["for-each-ref"]
    # The branch of one task moves: only that one is counted again.
    git(repo, "switch", "-q", made[1]["branch"])
    git(repo, "commit", "-q", "--allow-empty", "-m", "more")
    git(repo, "switch", "-q", "main")
    git_calls.clear()
    assert cards_by_title(client)["t1"]["commits"] == 2
    assert git_calls.count("rev-list") == 1


def test_the_detail_of_a_task_works_out_only_its_own_card(client, conn, repo, monkeypatch):  # noqa: F811
    first = finished(conn, repo, "one", {"README.md": "one\n"})
    finished(conn, repo, "two", {"README.md": "two\n"})
    waiting = tasks.create(conn, "Change README.md", repo, title="three")
    after = tasks.create(conn, "four", repo, after_task=first["id"])
    cards = cards_by_title(client)
    made, card = [], server._card
    monkeypatch.setattr(server, "_card", lambda conn, task, *more: (
        made.append(task["id"]), card(conn, task, *more))[1])
    for task in (first, waiting, after):
        made.clear()
        found = client.get(f"/api/tasks/{task['id']}").json()["task"]
        assert made == [task["id"]]
        shown = cards[task["title"]]
        assert {key: found[key] for key in shown} == shown, "the same as on the board"


def test_the_cache_holds_all_pairs_of_the_open_branches(monkeypatch):
    asked = []
    monkeypatch.setattr(conflicts, "_cache", {})
    monkeypatch.setattr(gitops, "is_ancestor", lambda *a: asked.append(a) and False)
    monkeypatch.setattr(gitops, "merge_conflicts", lambda *a: asked.append(a) or [])
    tips = {"/r": {"main": "m", **{f"b{i}": f"c{i}" for i in range(100)}}}

    def annotate():
        conflicts.annotate([{"id": str(i), "title": "t", "status": "done",
                             "repo_root": "/r", "branch": f"b{i}", "base_branch": "main"}
                            for i in range(100)], tips)

    annotate()
    assert len(asked) > 10_000
    asked.clear()
    annotate()
    assert asked == []


# --- a branch inside another one ----------------------------------------------


def stacked(conn, repo, title, on, **fields):
    """A task whose branch goes on from that of ``on``."""
    t = tasks.create(conn, title, repo, after_task=on["id"])
    branch_with(repo, f"backlog/{t['id']}", {f"{title}.txt": "x\n"}, base=on["branch"])
    return tasks.set_status(conn, t["id"], fields.pop("status", "done"), **{
        "branch": f"backlog/{t['id']}", "attempts": 1,
        "base_commit": git(repo, "rev-parse", on["branch"]), **fields})


def test_a_stack_is_included_in_its_last_done_task(client, conn, repo):  # noqa: F811
    a = finished(conn, repo, "a", {"a.txt": "a\n"})
    b = stacked(conn, repo, "b", a)
    c = stacked(conn, repo, "c", b)
    d = stacked(conn, repo, "d", c, status="attention")
    cards = cards_by_title(client)
    last = {"task_id": c["id"], "with": "c"}
    assert [cards[t]["included_in"] for t in "abc"] == [last, last, None]
    # One that is not done yet, or goes elsewhere, does not hide them.
    assert cards["d"]["id"] == d["id"]
    git(repo, "branch", "feature", "main")
    tasks.set_status(conn, c["id"], "done", base_branch="feature")
    cards = cards_by_title(client)
    assert cards["a"]["included_in"]["task_id"] == b["id"]
    assert cards["b"]["included_in"] is None


def test_a_task_without_its_base_branch_is_unchecked(client, conn, repo):  # noqa: F811
    a = finished(conn, repo, "a", {"a.txt": "a\n"})
    assert cards_by_title(client)["a"]["unchecked"] is False
    tasks.set_status(conn, a["id"], "done", base_branch="gone")
    assert cards_by_title(client)["a"]["unchecked"] is True


def test_a_branch_inside_a_later_one_is_not_checked_on_its_own(client, conn, repo):  # noqa: F811
    a = finished(conn, repo, "a", {"README.md": "a\n"})
    b = tasks.create(conn, "b", repo, after_task=a["id"])
    branch_with(repo, f"backlog/{b['id']}", {"b.txt": "b\n"}, base=a["branch"])
    tasks.set_status(conn, b["id"], "done", branch=f"backlog/{b['id']}",
                     base_commit=git(repo, "rev-parse", a["branch"]), attempts=1)
    (repo / "README.md").write_text("main\n")
    git(repo, "commit", "-q", "-am", "main moves on")
    cards = cards_by_title(client)
    assert cards["a"]["included_in"] == {"task_id": b["id"], "with": "b"}
    assert cards["a"]["conflicts"] == []
    assert [c["with"] for c in cards["b"]["conflicts"]] == ["main"]
    assert cards["a"]["followers"] == [{"task_id": b["id"], "with": "b", "status": "done"}]


# --- the overlap hint -------------------------------------------------------------


def overlaps(card):
    return [(o["with"], o["files"]) for o in card["overlaps"]]


def test_a_task_that_names_files_another_one_changes_gets_a_hint(client, conn, repo):  # noqa: F811
    (repo / "app.py").write_text("x = 1\n")
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "app")
    finished(conn, repo, "one", {"README.md": "one\n"})
    tasks.create(conn, "Edit `README.md` and app.py.", repo, title="first")
    tasks.create(conn, "Then the README.md again.", repo, title="second")
    tasks.create(conn, "Write notes.txt from scratch.", repo, title="new file")
    tasks.create(conn, "Also README.md.", repo, title="held", status="hold")
    one_id = next(t["id"] for t in tasks.list_tasks(conn) if t["title"] == "one")
    tasks.create(conn, "README.md once more.", repo, title="chained",
                 after_task=one_id)
    cards = cards_by_title(client)
    assert overlaps(cards["first"]) == [("one", ["README.md"])]
    # The queue runs in order, so a task is only compared with the ones before it.
    assert overlaps(cards["second"]) == [("one", ["README.md"]),
                                         ("first", ["README.md"])]
    assert sorted(overlaps(cards["held"])) == [("chained", ["README.md"]),
                                               ("first", ["README.md"]),
                                               ("one", ["README.md"]),
                                               ("second", ["README.md"])]
    assert cards["new file"]["overlaps"] == []
    assert cards["chained"]["overlaps"] == []
    assert cards["one"]["overlaps"] == []


def test_no_hint_once_the_other_branch_is_merged(client, conn, repo):  # noqa: F811
    one = finished(conn, repo, "one", {"README.md": "one\n"})
    tasks.create(conn, "Change README.md.", repo, title="later")
    assert overlaps(cards_by_title(client)["later"]) == [("one", ["README.md"])]
    git(repo, "merge", "-q", "--no-edit", one["branch"])
    assert cards_by_title(client)["later"]["overlaps"] == []


def test_no_hint_with_another_task_that_waits_for_this_one(client, conn, repo):  # noqa: F811
    a = tasks.create(conn, "Change README.md.", repo, title="a")
    tasks.create(conn, "Change README.md too.", repo, title="b", after_task=a["id"])
    tasks.move(conn, a["id"], "queued", None, None)  # b is now ahead of a
    assert cards_by_title(client)["a"]["overlaps"] == []


# --- resolving a conflict with Claude --------------------------------------------


def test_update_with_claude_merges_the_base_branch_in_a_branch_of_its_own(
        client, conn, repo, plan):  # noqa: F811
    a = tasks.create(conn, "Rewrite README.md", repo, title="a")
    plan({"exit": 0, "summary": True, "commit": True, "file": "README.md",
          "text": "from a\n"})
    run_queue(make_runner())
    (repo / "README.md").write_text("from main\n")
    git(repo, "commit", "-q", "-am", "main moves on")
    assert [c["with"] for c in cards_by_title(client)["a"]["conflicts"]] == ["main"]

    r = client.post(f"/api/tasks/{a['id']}/action", json={"action": "resolve"})
    assert r.status_code == 200, r.text
    up = r.json()["task"]
    assert up["title"] == 'Update "a" with main'
    assert up["after_task"] == a["id"] and up["merge_ref"] == "main"
    assert client.get(f"/api/tasks/{up['id']}").json()["written"] == \
        "Written by claude-backlog"
    assert up["status"] == "queued"
    assert "Merging them conflicts in: README.md." in up["prompt"]
    assert "git merge main" in up["prompt"]
    again = client.post(f"/api/tasks/{a['id']}/action", json={"action": "resolve"})
    assert again.status_code == 400 and "already builds" in again.json()["error"]
    assert cards_by_title(client)["a"]["followers"][0]["task_id"] == up["id"]

    plan({"exit": 0, "summary": True,
          "git": [["merge", "-q", "-X", "ours", "--no-edit", "main"]]})
    run_queue(make_runner())
    prompt = (paths.task_dir(up["id"]) / "prompt.md").read_text()
    assert f"This task merges main into backlog/{up['id']}" in prompt
    cards = cards_by_title(client)
    assert cards["a"]["included_in"]["task_id"] == up["id"]
    assert cards["a"]["conflicts"] == []
    assert cards['Update "a" with main']["conflicts"] == []
    # Merging the follow-up branch brings in both.
    git(repo, "merge", "-q", "--no-edit", f"backlog/{up['id']}")
    cards = cards_by_title(client)
    assert cards["a"]["merged"] and cards['Update "a" with main']["merged"]


def test_combine_with_claude_merges_the_other_tasks_branch(client, conn, repo):  # noqa: F811
    one = finished(conn, repo, "one", {"README.md": "one\n"})
    two = finished(conn, repo, "two", {"README.md": "two\n"})
    r = client.post(f"/api/tasks/{one['id']}/action",
                    json={"action": "resolve", "with": two["id"]})
    assert r.status_code == 200, r.text
    task = r.json()["task"]
    assert task["title"] == 'Combine "one" with "two"'
    assert task["merge_ref"] == two["branch"] and task["after_task"] == one["id"]
    assert 'What the task "two" did' in task["prompt"]


@pytest.mark.parametrize("agent, did_it, model, kept", [
    (None, "codex", None, None),
    (None, "codex", "my-model", None),  # chosen for Codex, which did the task
    ("codex", "codex", "my-model", None),
    ("claude", "claude", "my-model", "my-model"),
    ("either", "codex", "sonnet", "sonnet"),  # Claude's, although Codex ended it
])
def test_claude_resolves_a_conflict_also_when_codex_is_the_default(
        conn, repo, agent, did_it, model, kept):
    settings.update(conn, {"default_agent": "codex"})
    one = finished(conn, repo, "one", {"README.md": "one\n"})
    two = finished(conn, repo, "two", {"README.md": "two\n"})
    three = finished(conn, repo, "three", {"README.md": "three\n"})
    for task in (one, two):
        tasks.set_status(conn, task["id"], "done", agent=agent, current_agent=did_it,
                         model=model, effort="high")
    update = conflicts.follow_up(conn, one["id"])
    combine = conflicts.follow_up(conn, two["id"], three["id"])
    for task in (update, combine):
        assert (task["agent"], task["model"], task["effort"]) == ("claude", kept, "high")


def test_follow_up_needs_a_done_task_with_a_branch(conn, repo, plain_dir):
    queued = tasks.create(conn, "q", repo)
    with pytest.raises(TaskError, match="only a done task"):
        conflicts.follow_up(conn, queued["id"])
    plain = tasks.create(conn, "p", plain_dir)
    tasks.set_status(conn, plain["id"], "done")
    with pytest.raises(TaskError, match="no branch"):
        conflicts.follow_up(conn, plain["id"])
    one = finished(conn, repo, "one", {"README.md": "one\n"})
    with pytest.raises(TaskError, match="only the branch of a done task"):
        conflicts.follow_up(conn, one["id"], queued["id"])


def test_cli_lists_the_unmerged_tasks_of_a_repository(conn, repo, plain_dir, capsys):
    one = finished(conn, repo, "one", {"README.md": "one\n"})
    finished(conn, repo, "two", {"two.txt": "two\n"})
    tasks.create(conn, "Next", repo, title="next")
    git(repo, "merge", "-q", "--no-edit", one["branch"])
    assert cli.main(["list", "-C", str(repo)]) == 0
    out = capsys.readouterr().out
    assert "one" not in out.replace("done", "")  # merged
    assert "two" in out and "changes: two.txt" in out
    assert "next" in out and "queued" in out
    assert cli.main(["list", "-C", str(plain_dir)]) == 0
    assert "not a git repository" in capsys.readouterr().out


# --- "Merge into <base branch>" ---------------------------------------------------


def merge_state(client, task_id):  # noqa: F811
    return client.get(f"/api/tasks/{task_id}").json()["merge"]


def merge_action(client, task_id, **extra):  # noqa: F811
    return client.post(f"/api/tasks/{task_id}/action", json={"action": "merge", **extra})


def test_merge_from_the_board(client, conn, repo):  # noqa: F811
    one = finished(conn, repo, "one", {"one.txt": "1\n"})
    state = merge_state(client, one["id"])
    assert state == {"base": "main", "ok": True, "reason": None, "code": None}
    tip = git(repo, "rev-parse", one["branch"])
    r = merge_action(client, one["id"], tip=tip)
    assert r.status_code == 200, r.text
    assert r.json()["base"] == "main"
    assert r.json()["commit"] == git(repo, "rev-parse", "--short", "HEAD")
    # A merge commit, with the task's title in its message, on main.
    assert git(repo, "rev-parse", "HEAD^2") == tip
    assert git(repo, "log", "-1", "--format=%B").startswith(f"Merge {one['branch']}\n\none")
    assert git(repo, "status", "--porcelain") == ""
    assert cards_by_title(client)["one"]["merged"] is True
    assert merge_state(client, one["id"]) is None
    assert merge_action(client, one["id"]).status_code == 400


def test_merge_refuses_when_the_checkout_is_not_ready(client, conn, repo):  # noqa: F811
    one = finished(conn, repo, "one", {"one.txt": "1\n"})
    head = git(repo, "rev-parse", "HEAD")

    def refused(code):
        assert merge_state(client, one["id"])["code"] == code
        r = merge_action(client, one["id"])
        assert r.status_code == 400
        assert git(repo, "rev-parse", "HEAD") == head
        return r.json()["error"]

    # Uncommitted changes to a tracked file; an untracked file is fine.
    (repo / "notes.txt").write_text("mine\n")
    (repo / "README.md").write_text("edited\n")
    assert "1 file has uncommitted changes" in refused("dirty")
    assert (repo / "README.md").read_text() == "edited\n"
    git(repo, "checkout", "README.md")
    # Another branch checked out.
    git(repo, "switch", "-q", "-c", "other")
    assert "other is checked out, not main" in refused("checkout")
    git(repo, "switch", "-q", "main")
    # A merge in progress (git keeps MERGE_HEAD until it is finished).
    (repo / ".git" / "MERGE_HEAD").write_text(head + "\n")
    assert "A merge is not finished" in refused("in-progress")
    (repo / ".git" / "MERGE_HEAD").unlink()
    assert merge_state(client, one["id"])["ok"] is True
    # The branch moved after the user looked at it.
    r = merge_action(client, one["id"], tip=head)
    assert r.status_code == 400 and "changed since" in r.json()["error"]


def test_merge_refuses_a_conflict(client, conn, repo):  # noqa: F811
    one = finished(conn, repo, "one", {"README.md": "one\n"})
    (repo / "README.md").write_text("changed on main\n")
    git(repo, "commit", "-q", "-am", "main moves on")
    head = git(repo, "rev-parse", "HEAD")
    assert merge_state(client, one["id"])["code"] == "conflict"
    r = merge_action(client, one["id"])
    assert r.status_code == 400 and "README.md" in r.json()["error"]
    assert git(repo, "rev-parse", "HEAD") == head
    assert git(repo, "status", "--porcelain") == ""


def test_a_failed_merge_is_undone(client, conn, repo):  # noqa: F811
    one = finished(conn, repo, "one", {"one.txt": "1\n"})
    head = git(repo, "rev-parse", "HEAD")
    hook = repo / ".git" / "hooks" / "pre-merge-commit"
    hook.write_text("#!/bin/sh\necho 'not today' >&2\nexit 1\n")
    hook.chmod(0o755)
    r = merge_action(client, one["id"])
    assert r.status_code == 409
    assert "undone" in r.json()["error"] and "not today" in r.json()["error"]
    assert git(repo, "rev-parse", "HEAD") == head
    assert git(repo, "status", "--porcelain") == ""
    assert not (repo / ".git" / "MERGE_HEAD").exists()


def test_merge_is_only_offered_for_finished_tasks(client, conn, repo):  # noqa: F811
    one = finished(conn, repo, "one", {"one.txt": "1\n"})
    tasks.set_status(conn, one["id"], "hold")
    assert merge_state(client, one["id"]) is None
    assert merge_action(client, one["id"]).status_code == 400
    tasks.set_status(conn, one["id"], "attention")
    assert merge_state(client, one["id"])["ok"] is True


# --- which tasks may run at the same time -----------------------------------------


@pytest.fixture
def files_repo(repo):
    """A repository with a few files for prompts to name."""
    for name in ("a.txt", "b.txt", "c.txt"):
        (repo / name).write_text("old\n")
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "files")
    return repo


def running_task(conn, repo, prompt, **kwargs):
    """A task that runs, with its branch and worktree."""
    task = tasks.create(conn, prompt, repo, **kwargs)
    worktree = str(paths.worktree_dir(task["id"]))
    branch = f"backlog/{task['id']}"
    base = git(repo, "rev-parse", "HEAD")
    gitops.ensure_worktree(str(repo), branch, worktree, base)
    conn.execute("UPDATE tasks SET branch = ?, worktree = ?, base_commit = ? "
                 "WHERE id = ?", (branch, worktree, base, task["id"]))
    return tasks.set_status(conn, task["id"], "running"), paths.worktree_dir(task["id"])


def shared_files(busy, task):
    return [(o["task_id"], o["files"]) for o in conflicts.Running(busy).overlaps(task)]


def test_running_tasks_overlap_by_the_files_named_and_changed(conn, files_repo):
    busy, worktree = running_task(conn, files_repo, "Change a.txt.")
    same = tasks.create(conn, "Edit a.txt and b.txt.", files_repo)
    other = tasks.create(conn, "Edit b.txt.", files_repo)
    assert shared_files([busy], same) == [(busy["id"], ["a.txt"])]
    assert shared_files([busy], other) == []
    assert shared_files([busy], busy) == []  # never with itself
    # An uncommitted change counts, also the old name of a renamed file.
    (worktree / "c.txt").write_text("new\n")
    git(worktree, "mv", "b.txt", "d.txt")
    assert shared_files([busy], other) == [(busy["id"], ["b.txt"])]
    third = tasks.create(conn, "Edit c.txt.", files_repo)
    assert shared_files([busy], third) == [(busy["id"], ["c.txt"])]
    # So does a committed one, and a new file that the other prompt names.
    git(worktree, "commit", "-q", "-am", "work")
    assert shared_files([busy], third) == [(busy["id"], ["c.txt"])]
    (worktree / "new.txt").write_text("new\n")
    (worktree / "tmp").mkdir()
    (worktree / "tmp" / "scratch.txt").write_text("not for the branch\n")
    fourth = tasks.create(conn, "README.md, new.txt and tmp/scratch.txt.", files_repo)
    assert shared_files([busy], fourth) == [(busy["id"], ["new.txt"])]


@pytest.fixture
def plain_git(monkeypatch):
    """Git as it is without settings of the user."""
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")


NOT_ASCII = "\u043f\u043b\u0430\u043d-caf\u00e9.txt"


def test_running_tasks_overlap_in_a_file_whose_name_is_not_ascii(conn, repo, plain_git):
    (repo / NOT_ASCII).write_text("old\n")
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "files")
    busy, worktree = running_task(conn, repo, "Make it better.")
    (worktree / NOT_ASCII).write_text("new\n")
    git(worktree, "commit", "-q", "-am", "work")
    same = tasks.create(conn, f"Edit {NOT_ASCII}.", repo)
    assert shared_files([busy], same) == [(busy["id"], [NOT_ASCII])]


def test_a_name_that_is_not_ascii_is_shown_as_it_is(client, repo, plain_git):  # noqa: F811
    conn = client.service.conn()
    task, worktree = running_task(conn, repo, "Make it better.")
    (worktree / NOT_ASCII).write_text("new\n")
    git(worktree, "add", ".")
    git(worktree, "commit", "-q", "-m", "work")
    diff = client.get(f"/api/tasks/{task['id']}/diff").json()["text"]
    assert f"+++ b/{NOT_ASCII}\n" in diff
    [file] = client.get(f"/api/tasks/{task['id']}").json()["files"]
    assert file["file"] == NOT_ASCII


def test_a_diff_that_is_too_long_says_that_it_is_cut(client, repo, monkeypatch):  # noqa: F811
    task = finished(client.service.conn(), repo, "one", {"long.txt": "line\n" * 100})
    path = f"/api/tasks/{task['id']}/diff"
    whole = client.get(path).json()
    monkeypatch.setattr(gitops, "MAX_DIFF_BYTES", 203)
    cut = client.get(path).json()
    assert (whole["cut"], cut["cut"]) == (False, True)
    assert whole["text"].startswith(cut["text"]) and len(cut["text"]) <= 203
    assert cut["text"].endswith("+line\n")


def test_conflicts_in_a_file_whose_name_is_not_ascii(repo, plain_git):
    branch_with(repo, "one", {NOT_ASCII: "one\n"})
    branch_with(repo, "two", {NOT_ASCII: "two\n"})
    assert gitops.merge_conflicts(str(repo), "one", "two") == [NOT_ASCII]


def test_an_earlier_attempts_changes_count_for_the_new_task(conn, files_repo):
    busy, _ = running_task(conn, files_repo, "Change a.txt.")
    again, worktree = running_task(conn, files_repo, "Change b.txt.")
    (worktree / "a.txt").write_text("changed in the first attempt\n")
    git(worktree, "commit", "-q", "-am", "work")
    again = tasks.set_status(conn, again["id"], "queued", attempts=1)
    assert shared_files([busy], again) == [(busy["id"], ["a.txt"])]


def test_no_known_files_is_unknown(conn, files_repo, plain_dir, tmp_path):
    busy, worktree = running_task(conn, files_repo, "Make it better.")
    named = tasks.create(conn, "Edit a.txt.", files_repo)
    assert shared_files([busy], named) == [(busy["id"], [])]
    (worktree / "b.txt").write_text("new\n")  # now something is known of it
    assert shared_files([busy], named) == []
    vague = tasks.create(conn, "Also make it better.", files_repo)
    assert shared_files([busy], vague) == [(busy["id"], [])]
    # Tasks of other repositories, or outside git, need no check.
    outside = tasks.create(conn, "Edit a.txt.", plain_dir)
    assert shared_files([busy], outside) == []
    assert shared_files([outside], named) == []
    elsewhere = tmp_path / "elsewhere"
    git(tmp_path, "clone", "-q", str(files_repo), str(elsewhere))
    assert shared_files([busy], tasks.create(conn, "Edit b.txt.", elsewhere)) == []


def slow_hook(repo, name, script=""):
    """A hook that runs for a minute; its process id is in the file that is returned."""
    pid = repo.parent / "hook.pid"
    hook = repo / ".git" / "hooks" / name
    hook.write_text(f"#!/bin/sh\necho $$ > {pid}\n{script}\nsleep 60\n")
    hook.chmod(0o755)
    return pid


def is_alive(pid_file):
    pid = pid_file.read_text().strip()
    try:
        stat = Path("/proc", pid, "stat").read_text()
    except OSError:
        return False
    return stat.rsplit(")", 1)[1].split()[0] != "Z"


@pytest.fixture
def quick(monkeypatch):
    monkeypatch.setattr(gitops, "MERGE_TIMEOUT", 1)
    monkeypatch.setattr(gitops, "MERGE_GRACE", 1)


@pytest.mark.parametrize("script", ["", "trap '' TERM"], ids=["ends", "goes-on"])
def test_a_merge_that_runs_out_of_time_is_undone(client, conn, repo, quick,  # noqa: F811
                                                 script):
    one = finished(conn, repo, "one", {"one.txt": "1\n", "README.md": "one\n"})
    (repo / "mine.txt").write_text("mine\n")
    head = git(repo, "rev-parse", "HEAD")
    pid = slow_hook(repo, "pre-merge-commit", script)
    r = merge_action(client, one["id"])
    assert r.status_code == 409
    assert "undone; nothing changed" in r.json()["error"]
    assert "did not finish in 1 seconds" in r.json()["error"]
    assert git(repo, "rev-parse", "HEAD") == head
    assert git(repo, "status", "--porcelain") == "?? mine.txt"
    assert (repo / "README.md").read_text() == "hello\n"
    assert not (repo / "one.txt").exists()
    assert not is_alive(pid), "the hook would work on in my checkout"


def test_a_merge_that_cannot_be_undone_says_what_is_left(client, conn, repo,  # noqa: F811
                                                         quick):
    # Edited while the merge ran: the file of the merge must not go over it.
    one = finished(conn, repo, "one", {"one.txt": "1\n", "README.md": "one\n"})
    slow_hook(repo, "pre-merge-commit", "echo edited > README.md")
    r = merge_action(client, one["id"])
    assert r.status_code == 409
    assert "nothing changed" not in r.json()["error"]
    assert "README.md" in r.json()["error"] and "one.txt" in r.json()["error"]
    assert (repo / "README.md").read_text() == "edited\n"


def test_a_merge_whose_last_hook_is_slow_is_a_merge(client, conn, repo,  # noqa: F811
                                                    quick):
    one = finished(conn, repo, "one", {"one.txt": "1\n"})
    slow_hook(repo, "post-merge")
    r = merge_action(client, one["id"])
    assert r.status_code == 409 and "is merged" in r.json()["error"]
    assert git(repo, "rev-parse", "HEAD^2") == git(repo, "rev-parse", one["branch"])
    assert git(repo, "status", "--porcelain") == ""
    assert cards_by_title(client)["one"]["merged"] is True


def test_what_a_hook_leaves_running_does_not_hold_the_merge(client, conn, repo,  # noqa: F811
                                                            quick):
    one = finished(conn, repo, "one", {"one.txt": "1\n"})
    hook = repo / ".git" / "hooks" / "post-merge"
    hook.write_text("#!/bin/sh\nsleep 3 &\n")
    hook.chmod(0o755)
    assert merge_action(client, one["id"]).status_code == 200


# --- "Starts from" in the panel ---------------------------------------------------


def starts_from(client, task):  # noqa: F811
    answer = client.get(f"/api/tasks/{task['id']}")
    assert answer.status_code == 200
    return answer.json()["starts_from"]


def test_starts_from_is_the_base_branch_chosen_when_it_was_added(client, conn, repo):  # noqa: F811
    git(repo, "branch", "feature")
    task = tasks.create(conn, "a", repo, status="hold", base_branch="feature")
    assert starts_from(client, task) == "feature"


def test_a_new_task_starts_from_the_main_branch(conn, repo):
    git(repo, "switch", "-q", "-c", "feature")
    assert tasks.create(conn, "a", repo)["base_branch"] == "main"
    git(repo, "switch", "-q", "--detach")
    assert tasks.create(conn, "b", repo)["base_branch"] == "main"
    git(repo, "switch", "-q", "feature")
    git(repo, "branch", "-m", "main", "trunk")
    assert tasks.create(conn, "c", repo)["base_branch"] == "feature", "no main branch"


def test_a_task_takes_the_base_branch_of_the_one_it_starts_after(conn, repo):
    git(repo, "branch", "feature")
    git(repo, "branch", "other")
    a = tasks.create(conn, "a", repo, base_branch="feature")["id"]
    assert tasks.create(conn, "b", repo, after_task=a)["base_branch"] == "feature"
    chosen = tasks.create(conn, "c", repo, after_task=a, base_branch="other")
    assert chosen["base_branch"] == "other"
    later = tasks.create(conn, "d", repo)["id"]
    assert tasks.update(conn, later, {"after_task": a})["base_branch"] == "feature"
    # Other changes, and the same project again, leave it.
    assert tasks.update(conn, later, {"title": "D"})["base_branch"] == "feature"
    assert tasks.update(conn, chosen["id"], {
        "project_dir": str(repo), "after_task": a})["base_branch"] == "other"
    git(repo, "branch", "-D", "feature")
    assert tasks.create(conn, "e", repo, after_task=a)["base_branch"] == "main"


def test_another_repository_has_its_own_base_branch(conn, repo, plain_dir, tmp_path):
    git(repo, "branch", "feature")
    task = tasks.create(conn, "a", repo, base_branch="feature")["id"]
    assert tasks.update(conn, task, {"project_dir": str(plain_dir)})["base_branch"] is None
    assert tasks.update(conn, task, {"project_dir": str(repo)})["base_branch"] == "main"


def test_starts_from_the_branch_of_a_task_that_has_not_started(client, conn, repo):  # noqa: F811
    a = tasks.create(conn, "a", repo, status="hold")
    b = tasks.create(conn, "b", repo, after_task=a["id"])
    assert starts_from(client, b) == f"backlog/{a['id']}"
    # It has started, but has no commits yet: that is not a merged branch.
    git(repo, "branch", f"backlog/{a['id']}")
    tasks.set_status(conn, a["id"], "attention", branch=f"backlog/{a['id']}",
                     base_commit=git(repo, "rev-parse", "main"), attempts=1)
    assert starts_from(client, b) == f"backlog/{a['id']}"


def test_starts_from_the_branch_of_a_finished_task_until_it_is_merged(client, conn, repo):  # noqa: F811
    a = finished(conn, repo, "a", {"a.txt": "a\n"})
    b = tasks.create(conn, "b", repo, after_task=a["id"])
    assert starts_from(client, b) == a["branch"]
    git(repo, "merge", "-q", "--no-edit", a["branch"])
    assert starts_from(client, b) == "main"


def test_starts_from_the_base_branch_when_the_other_one_is_deleted(client, conn, repo):  # noqa: F811
    a = finished(conn, repo, "a", {"a.txt": "a\n"})
    b = tasks.create(conn, "b", repo, after_task=a["id"])
    git(repo, "branch", "-D", a["branch"])
    assert starts_from(client, b) == "main"


def test_starts_from_what_it_really_started_from(client, conn, repo, plan):  # noqa: F811
    a = tasks.create(conn, "a", repo)
    b = tasks.create(conn, "b", repo, after_task=a["id"])
    foreseen = starts_from(client, b)
    plan({"exit": 0, "summary": True, "commit": True, "file": "a.txt"},
         {"exit": 0, "summary": True, "commit": True, "file": "b.txt"})
    run_queue(make_runner())
    assert starts_from(client, a) == "main"
    assert starts_from(client, b) == foreseen == f"backlog/{a['id']}"
    git(repo, "merge", "-q", "--no-edit", f"backlog/{a['id']}")
    assert starts_from(client, b) == f"backlog/{a['id']}"


def test_starts_from_nothing_without_git_and_from_a_detached_head(client, conn, repo,  # noqa: F811
                                                                  plain_dir):
    assert starts_from(client, tasks.create(conn, "a", plain_dir)) is None
    git(repo, "switch", "-q", "--detach")
    git(repo, "branch", "-m", "main", "trunk")
    assert starts_from(client, tasks.create(conn, "b", repo)) == "HEAD"


def test_the_panel_opens_when_the_repository_or_the_base_branch_is_gone(client, conn, repo):  # noqa: F811
    a = finished(conn, repo, "a", {"a.txt": "a\n"})
    b = tasks.create(conn, "b", repo, after_task=a["id"])
    git(repo, "branch", "-m", "main", "trunk")
    assert [starts_from(client, t) for t in (a, b)] == ["main", "main"]
    shutil.rmtree(repo)
    assert [starts_from(client, t) for t in (a, b)] == ["main", "main"]
    assert client.get("/api/state").status_code == 200
