"""What an attempt did, and the notes to a task (design sections 5 and 6)."""

import json
import time

import pytest
from starlette.testclient import TestClient

from claude_backlog import activity, notes, paths, tasks, usage
from claude_backlog.runner import Runner
from claude_backlog.server import Service, create_app
from test_runner import FakeInhibitor
from test_server import LOCAL, IdleRunner, NoUsage, post


@pytest.fixture
def client(backlog_home):
    service = Service(runner_=IdleRunner(), usage=NoUsage(), port=8765)
    with TestClient(create_app(service), base_url=LOCAL) as c:
        c.service = service
        yield c
    service.close()


@pytest.fixture
def write(tmp_path):
    log = tmp_path / "7.log"

    def append(*events, end="\n"):
        with open(usage.events_path(log), "a") as f:
            f.write("\n".join(json.dumps({"time": 100 + i, **e})
                              for i, e in enumerate(events)) + end)
        return log
    return append


def action(id, tool="Bash", target="ls", **fields):
    return {"event": "action", "id": id, "tool": tool, "target": target, **fields}


def ended(id, failed=False):
    return {"event": "action-end", "id": id, "failed": failed}


def test_paths_are_relative_to_the_folders_of_the_task():
    folders = ("/w/t-1", "/data/t-1", None)
    short = {t: activity.shorten(t, folders) for t in (
        "/w/t-1/src/a.py", "cd /w/t-1 && pytest -q", "cat /data/t-1/STATE.md",
        "grep -r x /w/t-1", "/etc/hosts")}
    assert list(short.values()) == ["src/a.py", "pytest -q", "cat STATE.md",
                                    "grep -r x .", "/etc/hosts"]


def test_the_files_an_attempt_read_and_changed(write, tmp_path):
    log = write(action("a", "Read", "/w/x/a.py"), action("b", "Read", "/w/x/b.py"),
                action("c", "Edit", "/w/x/b.py"), action("d", "Bash", "cat /w/x/c.py"),
                action("e", "Edit", "src/d.py, src/e.py"), action("f", "Read", "/w/x/a.py"))
    assert activity.files(log, ("/w/x",)) == {
        "changed": ["b.py", "src/d.py", "src/e.py"], "read": ["a.py"]}
    assert activity.files(None) == {"changed": [], "read": []}
    assert activity.files(tmp_path / "none.log") == {"changed": [], "read": []}


def test_a_page_reads_only_what_is_new(write):
    log = write({"event": "session"}, action("a", target="/w/x/a.py"), ended("a"))
    first = activity.read(log, 0, ("/w/x",))
    assert [r["event"] for r in first["rows"]] == ["session", "action", "action-end"]
    assert first["rows"][1]["target"] == "a.py"
    assert first["known"] and not first["more"] and not first["cut"]
    write({"event": "say", "text": "Now b."})
    second = activity.read(log, first["offset"])
    assert [r["event"] for r in second["rows"]] == ["say"]
    assert activity.read(log, second["offset"])["rows"] == []


def test_a_line_that_is_being_written_comes_the_next_time(write):
    log = write(action("a"), action("b"), end="")
    first = activity.read(log)
    assert [r["id"] for r in first["rows"]] == ["a"]
    assert not first["more"]  # nothing to ask for at once
    write(end="\n")
    assert [r["id"] for r in activity.read(log, first["offset"])["rows"]] == ["b"]


def test_a_long_file_begins_near_its_end_or_at_its_start(write, monkeypatch):
    monkeypatch.setattr(activity, "CHUNK", 1000)
    log = write(*(action(f"a{i}") for i in range(100)))
    last = activity.read(log)
    assert last["cut"] and last["rows"][-1]["id"] == "a99" and not last["more"]
    found, offset, more = [], -1, True
    while more:
        part = activity.read(log, offset)
        found += [r["id"] for r in part["rows"]]
        offset, more = part["offset"], part["more"]
    assert found == [f"a{i}" for i in range(100)]


def test_an_attempt_without_events_is_not_known(tmp_path):
    assert not activity.read(tmp_path / "none.log")["known"]
    assert not activity.read(None)["known"]


@pytest.mark.parametrize("events, expected", [
    ([action("a", "Read", "/w/a")], ("Read", "a", False, False)),
    ([action("a"), ended("a", True)], ("Bash", "ls", True, True)),
    ([action("a"), action("b", "Edit", "/w/b"), ended("a")], ("Edit", "b", False, False)),
    ([action("a"), {"event": "say", "text": "Done."}], ("Bash", "ls", False, False)),
])
def test_the_last_action(write, events, expected):
    last = activity.last_action(write(*events), ("/w",))
    assert (last["tool"], last["target"], last["ended"], last["failed"]) == expected


@pytest.mark.parametrize("events", [
    [], [{"event": "session"}], [action("a"), {"event": "wait", "until": 1}],
    [action("a"), {"event": "session"}]])
def test_no_last_action(write, events):
    assert activity.last_action(write(*events)) is None


def test_actions_do_not_change_the_waits_and_the_time(write):
    log = write({"event": "session"}, {"event": "wait", "until": 1}, {"event": "wait-end"},
                action("a"), {"event": "say", "text": '"event": "wait"'})
    assert [e["event"] for e in usage.read_events(log)] == ["session", "wait", "wait-end"]
    assert usage.worked_seconds(log, 100, 110) == 9
    assert usage.read_wait(log) is None


def test_the_api_gives_the_actions_of_an_attempt(client, conn, plan, plain_dir):
    plan({"exit": 0, "summary": True, "actions": [["Edit", f"{plain_dir}/a.py"],
                                                  ["Bash", "pytest -q", "failed"]]})
    task = tasks.create(conn, "do it", str(plain_dir))
    runner = Runner(inhibitor=FakeInhibitor(), notifier=lambda *_: None)
    runner.start("run-now")
    runner.wait(30)
    found = client.get(f"/api/tasks/{task['id']}/activity").json()
    assert found["run"] and found["known"] and not found["running"]
    actions = [r for r in found["rows"] if r["event"] == "action"]
    assert [(r["tool"], r["target"]) for r in actions] == [
        ("Edit", "a.py"), ("Bash", "pytest -q")]
    again = client.get(f"/api/tasks/{task['id']}/activity",
                       params={"run": found["run"], "offset": found["offset"]}).json()
    assert again["rows"] == []
    assert client.get(f"/api/tasks/{task['id']}/activity?offset=x").status_code == 400
    assert client.get("/api/tasks/none/activity").status_code == 404


def test_a_task_that_never_ran_has_no_activity(client, conn, plain_dir):
    task = tasks.create(conn, "do it", str(plain_dir))
    found = client.get(f"/api/tasks/{task['id']}/activity").json()
    assert found["run"] is None and found["rows"] == [] and not found["known"]


def running(client, conn, plain_dir, write, *events):
    """A task that runs, with these events."""
    task = tasks.create(conn, "do it", str(plain_dir))
    tasks.set_status(conn, task["id"], "running")
    log, start = write(*events), time.time() - 60
    conn.execute("INSERT INTO runs (task_id, started_at, log_path) VALUES (?, ?, ?)",
                 (task["id"], start, str(log)))
    client.service.runner.state = "running"
    client.service.runner.tasks = [{"task_id": task["id"], "run_key": f"{task['id']}-1",
                                    "started_at": start, "log_path": str(log)}]
    return task["id"]


def test_the_page_can_ask_what_the_running_tasks_do(client, conn, plain_dir, write):
    task_id = running(client, conn, plain_dir, write, action("a", target=f"{plain_dir}/x"))
    for path in ("/api/live", "/api/state"):
        [task] = client.get(path).json()["runner"]["tasks"]
        assert task["task_id"] == task_id
        assert task["action"]["target"] == "x" and task["waiting"] is None
        assert task["worked"] >= 60 and "log_path" not in task


# --- notes -----------------------------------------------------------------------


def test_a_note_reaches_the_folder_of_the_task(client, conn, plain_dir, write):
    task_id = running(client, conn, plain_dir, write, action("a"))
    assert post(client, f"/api/tasks/{task_id}/note", {"text": " Use tabs. "}).json()[
        "notes"][0]["text"] == "Use tabs."
    post(client, f"/api/tasks/{task_id}/note", {"text": "## A heading\n\nand a line"})
    assert [n["text"] for n in notes.read(task_id)] == ["Use tabs.",
                                                        "## A heading\n\nand a line"]
    assert "Use tabs." in (paths.task_dir(task_id) / "NOTES.md").read_text()
    seen = client.get(f"/api/tasks/{task_id}").json()["notes"]
    assert [n["read"] for n in seen] == [False, False]


def test_a_note_is_read_once_the_task_opened_the_file(client, conn, plain_dir, write):
    task_id = running(client, conn, plain_dir, write, action("a"))
    notes.add(task_id, "Use tabs.")
    now = time.time()
    write({**action("b", target=f"cat {paths.task_dir(task_id)}/NOTES.md"),
           "time": now - 30})
    assert not client.get(f"/api/tasks/{task_id}").json()["notes"][0]["read"]
    write({**action("c", target=f"cat {paths.task_dir(task_id)}/NOTES.md"),
           "time": now + 30})
    assert client.get(f"/api/tasks/{task_id}").json()["notes"][0]["read"]


def test_what_is_no_note(client, conn, plain_dir):
    task = tasks.create(conn, "do it", str(plain_dir))
    path = f"/api/tasks/{task['id']}/note"
    assert "empty" in post(client, path, {"text": "  "}).json()["error"]
    assert "longer" in post(client, path, {"text": "x" * 10_001}).json()["error"]
    tasks.set_status(conn, task["id"], "archived")
    assert post(client, path, {"text": "x"}).status_code == 400
    assert notes.read(task["id"]) == []


def test_run_again_with_a_note(client, conn, plain_dir):
    task = tasks.create(conn, "do it", str(plain_dir))
    tasks.set_status(conn, task["id"], "attention", note="failed")
    path = f"/api/tasks/{task['id']}/action"
    assert post(client, path, {"action": "retry", "note": "Skip the slow test."}).json()[
        "task"]["status"] == "queued"
    assert [n["text"] for n in notes.read(task["id"])] == ["Skip the slow test."]
    post(client, path, {"action": "hold"})
    post(client, path, {"action": "queue"})
    assert len(notes.read(task["id"])) == 1
