"""The list of steps a task keeps in its STATE.md (design section 5, "The list
of steps"): how it is read, what the board gets, and the hint in Overview."""

import asyncio
import json
import os
import time

import pytest
from starlette.testclient import TestClient

from claude_backlog import paths, runner, steps, tasks
from claude_backlog.runner import Runner
from claude_backlog.server import Service, create_app, events
from test_server import LOCAL, IdleRunner, Inhibitor, NoUsage, post

GOOD = "# State\n\n## Steps\n- [x] Design\n- [ ] Tests\n- [ ] Docs\n\n## Notes\nMore.\n"


def names(found):
    return found and [s["name"] for s in found]


def ticks(found):
    return found and "".join("x" if s["done"] else "-" for s in found)


def many(count, done=0):
    return "## Steps\n" + "".join(
        f"- [{'x' if i < done else ' '}] Step {i + 1}\n" for i in range(count))


# --- reading ----------------------------------------------------------------------


def test_a_good_list():
    found = steps.parse(GOOD)
    assert names(found) == ["Design", "Tests", "Docs"] and ticks(found) == "x--"


@pytest.mark.parametrize("text, expected", [
    ("# STEPS\n* [X] a\n* [ ] b\n", "x-"),
    ("text\n#### steps ##\r\n- [ ] a\r\n- [x] b\r\n", "-x"),
    ("## Steps\n- [~] a\n- [x] b\n- [-] c\n", "-x-"),
    # The first section counts, up to the next heading of any level.
    ("## Steps\n- [x] a\n- [ ] b\n### More\n- [ ] c\n## Steps\n- [ ] d\n", "x-"),
    # Other lines are ignored, indented ones too.
    ("## Steps\nIn order:\n\n- [x] a\n  - [ ] a1\n- plain\n1. [ ] n\n- [ ] b\n", "x-"),
    # An index or a link is not another box.
    ("## Steps\n- [x] read list[x]\n- [ ] see [x](y) and [1]\n", "x-"),
    (many(2), "--"),
    (many(20, 20), "x" * 20),
])
def test_what_is_read(text, expected):
    assert ticks(steps.parse(text)) == expected


@pytest.mark.parametrize("text", [
    "", "# State\n- [x] a\n- [ ] b\n", "## Next Steps\n- [x] a\n- [ ] b\n",
    "## Steps\nnothing yet\n", many(1), many(21), many(35),
    "## Steps\n- [x] a [x] b [ ] c\n- [ ] d\n- [ ] e\n",
    "## Steps\n[x] a [ ] b\n- [ ] d\n- [ ] e\n",
])
def test_no_valid_list(text):
    assert steps.parse(text) is None


def test_a_long_name_is_cut():
    found = steps.parse("## Steps\n- [ ] " + "long " * 100 + "\n- [ ] b\n")
    assert len(found[0]["name"]) <= steps.NAME_LENGTH
    assert found[0]["name"].endswith("...")


def test_the_notes_without_the_steps():
    assert steps.without(GOOD) == "# State\n\n## Notes\nMore.\n"
    assert steps.without("## Steps\n- [x] a\n- [ ] b\n") is None
    # What else stands there is not hidden.
    assert steps.without("## Steps\n- [x] a\nWhy: b.\n- [ ] c\n") == "## Steps\nWhy: b.\n"


# --- a running task ---------------------------------------------------------------


@pytest.fixture
def state_file(backlog_home):
    """Write the STATE.md of a task; ``at`` is the time of the file."""
    def write(text, task_id="t-1", at=None):
        path = paths.task_dir(task_id) / "STATE.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        if at is not None:
            os.utime(path, (at, at))
        return path
    return write


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def test_the_list_follows_the_file(state_file):
    reader = steps.Reader()

    def shown(text, at):
        state_file(text, at=at)
        return ticks(reader.running("t-1", 100))

    assert reader.running("t-1", 100) is None  # no file
    assert shown(many(3, 0), 101) == "---"
    assert shown(many(3, 2), 102) == "xx-"
    assert shown(many(3, 1), 103) == "x--"  # going back
    assert shown(many(5, 1), 104) == "x----"  # steps added
    assert shown(many(2, 1), 105) == "x-"  # and removed
    assert shown("## Steps\n- [ ] a\n- [x] b\n- [ ] c\n", 106) == "-x-"  # out of order
    assert shown(many(3, 3), 107) == "xxx"


def test_a_half_written_file_keeps_the_last_good_list(state_file):
    clock = Clock()
    reader = steps.Reader(clock)
    state_file(many(3, 1), at=101)
    assert ticks(reader.running("t-1", 100)) == "x--"
    clock.now += 60  # seen long ago: the time counts from the first bad look
    path = state_file("## St", at=102)
    assert ticks(reader.running("t-1", 100)) == "x--"
    clock.now += 9
    path.unlink()
    assert ticks(reader.running("t-1", 100)) == "x--"
    clock.now += 1
    assert reader.running("t-1", 100) is None
    state_file(many(3, 2), at=103)
    assert ticks(reader.running("t-1", 100)) == "xx-"


def test_a_bad_file_without_a_good_one_before(state_file):
    state_file("## Steps\n- [ ] a", at=101)
    assert steps.Reader().running("t-1", 100) is None


def test_a_big_file_has_no_list(state_file):
    state_file(many(3) + "x" * steps.MAX_BYTES, at=101)
    assert steps.Reader().running("t-1", 100) is None
    assert steps.saved("t-1") is None


def test_an_old_finished_list_is_not_shown_until_the_file_changes(state_file):
    reader = steps.Reader()
    state_file(many(3, 3), at=99)
    assert reader.running("t-1", 100) is None
    state_file(many(3, 3), at=101)
    assert ticks(reader.running("t-1", 100)) == "xxx"
    # A second attempt goes on with an unfinished list at once.
    state_file(many(3, 2), at=150)
    assert ticks(reader.running("t-1", 200)) == "xx-"


# --- what is kept for an attempt --------------------------------------------------


def add_run(conn, task_id, started, log="[]", **columns):
    values = {"task_id": task_id, "started_at": started, "steps_log": log, **columns}
    return conn.execute(
        f"INSERT INTO runs ({', '.join(values)}) VALUES "
        f"({', '.join('?' * len(values))})", tuple(values.values())).lastrowid


def log_of(conn, run_id):
    text = conn.execute("SELECT steps_log FROM runs WHERE id = ?",
                        (run_id,)).fetchone()[0]
    return text and json.loads(text)


def test_the_changes_of_the_ticks_are_kept(conn, plain_dir, state_file):
    t = tasks.create(conn, "x", plain_dir)["id"]
    run = add_run(conn, t, 1000)
    other = tasks.create(conn, "y", plain_dir)["id"]
    before = add_run(conn, other, 1000, log=None)  # from before the rule
    state_file(many(3, 1), other, at=1010)
    steps.record_all(conn)
    assert log_of(conn, run) == []
    state_file("## Steps\n", t, at=1010)
    steps.record_all(conn)
    assert log_of(conn, run) == []
    for ticked, at in ((0, 1020), (0, 1030), (2, 1040), (1, 1050)):
        state_file(many(3, ticked), t, at=at)
        steps.record(conn, run, 1060)
    assert log_of(conn, run) == [[1020, 0], [1040, 2], [1050, 1]]
    assert log_of(conn, before) is None
    # Another process, after a restart, goes on with what was recorded.
    state_file(many(3, 3), t, at=1070)
    steps.record(conn, run, 1080)
    assert log_of(conn, run)[-1] == [1070, 3]
    conn.execute("UPDATE runs SET ended_at = 1090")
    state_file(many(3, 0), t, at=1100)
    steps.record(conn, run, 1110)
    assert log_of(conn, run)[-1] == [1070, 3]


def test_an_old_finished_list_is_not_recorded(conn, plain_dir, state_file):
    t = tasks.create(conn, "x", plain_dir)["id"]
    run = add_run(conn, t, 1000)
    state_file(many(3, 3), t, at=900)
    steps.record(conn, run, 1010)
    assert log_of(conn, run) == []
    # An unfinished one is there from the start of the attempt.
    state_file(many(3, 1), t, at=900)
    steps.record(conn, run, 1010)
    assert log_of(conn, run) == [[1000, 1]]


def test_the_service_looks_without_an_open_page(conn, plain_dir, state_file):
    t = tasks.create(conn, "x", plain_dir)["id"]
    run = add_run(conn, t, time.time() - 5)
    state_file(many(3, 1), t)
    service = Service(runner_=IdleRunner(), usage=NoUsage())
    service.start_steps_check(every=0.02)
    try:
        deadline = time.time() + 10
        while not log_of(conn, run):
            assert time.time() < deadline, "timed out"
            time.sleep(0.02)
    finally:
        service.close()
    assert log_of(conn, run)[0][1] == 1


def test_a_restart_looks_once_more(conn, plain_dir, state_file):
    t = tasks.create(conn, "x", plain_dir)["id"]
    tasks.set_status(conn, t, "running")
    run = add_run(conn, t, time.time() - 5)
    state_file(many(3, 1), t)
    runner.recover(conn)
    assert log_of(conn, run)[0][1] == 1


# --- with a real runner -----------------------------------------------------------


def run_queue(times=1):
    for _ in range(times):
        r = Runner(inhibitor=Inhibitor(), notifier=lambda title, body: None)
        assert r.start("run-now")
        r.wait(30)
        assert r.state == "idle"


def test_an_attempt_records_its_list_at_the_end(conn, plain_dir, plan):
    t = tasks.create(conn, "x", plain_dir)["id"]
    path = str(paths.task_dir(t) / "STATE.md")
    plan({"exit": 3}, {"exit": 0, "summary": True, "write": {path: many(3, 3)}})
    run_queue(2)
    first, second = [json.loads(r["steps_log"]) for r in conn.execute(
        "SELECT steps_log FROM runs ORDER BY id")]
    assert first == [] and [e[1] for e in second] == [3]


@pytest.fixture
def client(backlog_home):
    service = Service(runner_=IdleRunner(), usage=NoUsage(), port=8765)
    with TestClient(create_app(service), base_url=LOCAL) as c:
        c.service = service
        yield c
    service.close()


def detail_of(client, task_id):
    return client.get(f"/api/tasks/{task_id}").json()


def start(client, task_id, started, **columns):
    """An attempt that runs since ``started``."""
    conn = client.service.conn()
    tasks.set_status(conn, task_id, "running")
    run = add_run(conn, task_id, started, **columns)
    slot = {"started_at": started, "run_key": None, "log_path": columns.get("log_path")}
    client.service.runner.slots = {task_id: slot}
    client.service.runner.tasks = [{"task_id": task_id, **slot}]
    return run


def end(client, task_id, status, **columns):
    conn = client.service.conn()
    client.service.runner.slots, client.service.runner.tasks = {}, []
    sets = ", ".join(f"{name} = ?" for name in columns)
    conn.execute(f"UPDATE runs SET {sets} WHERE ended_at IS NULL", tuple(columns.values()))
    tasks.set_status(conn, task_id, status)


def on_card(client):
    return client.get("/api/state").json()["runner"]["tasks"][0]["steps"]


def test_the_card_and_overview_of_a_running_task(client, plain_dir, state_file):
    t = tasks.create(client.service.conn(), "x", plain_dir)["id"]
    start(client, t, time.time() - 5)
    assert on_card(client) is None
    state_file("## Steps\n- [ ] <b>a</b>\n", t)
    data = detail_of(client, t)
    assert data["steps"] is None and data["state_md"] == "## Steps\n- [ ] <b>a</b>\n"
    state_file(GOOD, t)
    data = detail_of(client, t)
    assert on_card(client) == data["steps"] == steps.parse(GOOD)
    assert data["state_md"] == "# State\n\n## Notes\nMore.\n"
    assert "steps_log" not in data["runs"][0]


def test_run_again_with_an_old_finished_list(client, plain_dir, state_file):
    conn = client.service.conn()
    t = tasks.create(conn, "x", plain_dir)["id"]
    now = time.time()
    state_file(many(3, 3), t, at=now - 100)
    add_run(conn, t, now - 200, ended_at=now - 90, result="done", worked=110)
    tasks.set_status(conn, t, "done")
    assert ticks(detail_of(client, t)["steps"]) == "xxx"
    assert post(client, f"/api/tasks/{t}/action", {"action": "retry"}).status_code == 200
    assert ticks(detail_of(client, t)["steps"]) == "xxx"
    start(client, t, now - 5)
    assert on_card(client) is None
    data = detail_of(client, t)
    assert data["steps"] is None and data["state_md"] == many(3, 3)
    state_file(many(4, 3), t)
    assert ticks(on_card(client)) == ticks(detail_of(client, t)["steps"]) == "xxx-"


def test_start_fresh_keeps_the_list(client, plain_dir, state_file):
    t = tasks.create(client.service.conn(), "x", plain_dir)["id"]
    state_file(GOOD, t, at=time.time() - 100)
    (paths.task_dir(t) / "session-id").write_text("abc\n")
    assert post(client, f"/api/tasks/{t}/action", {"action": "fresh"}).status_code == 200
    assert ticks(detail_of(client, t)["steps"]) == "x--"
    start(client, t, time.time())
    assert ticks(on_card(client)) == "x--"


# --- the list is not kept ---------------------------------------------------------

NOT_WRITTEN = "This task has not written its list of steps."
AT_THE_END = ("The steps were ticked only at the end, so the progress was not shown "
              "while it worked.")


def waits(path, *spans):
    """The events file of an attempt that waited ``spans`` (from, to)."""
    lines = [{"time": spans[0][0] - 1, "event": "session"}]
    for since, until in spans:
        lines += [{"time": since, "event": "wait", "reason": "5-hour", "until": until},
                  {"time": until, "event": "wait-end"}]
    path.with_suffix(".events.jsonl").write_text(
        "".join(json.dumps(line) + "\n" for line in lines))
    return str(path)


def test_the_hint_of_a_running_task_without_a_list(client, plain_dir, state_file,
                                                   tmp_path):
    conn = client.service.conn()
    t = tasks.create(conn, "x", plain_dir)["id"]
    now = time.time()
    run = start(client, t, now - 900)

    def hint():
        return detail_of(client, t)["steps_note"]

    assert hint() == NOT_WRITTEN
    # It worked for less than 10 minutes: 5 of the 15 were a wait and a bit.
    conn.execute("UPDATE runs SET log_path = ?",
                 (waits(tmp_path / "1.log", (now - 800, now - 450)),))
    assert hint() is None
    conn.execute("UPDATE runs SET log_path = NULL, steps_log = NULL")
    assert hint() is None  # from before the rule
    conn.execute("UPDATE runs SET steps_log = '[]'")
    state_file(GOOD, t)
    assert hint() is None  # it is there, although the service did not look yet
    steps.record(conn, run)
    state_file("", t)
    client.service.steps = steps.Reader()
    data = detail_of(client, t)
    assert data["steps"] is None and data["steps_note"] is None  # it was written


def test_the_hint_of_a_running_task_that_ticks_nothing(client, plain_dir, state_file,
                                                       tmp_path):
    conn = client.service.conn()
    t = tasks.create(conn, "x", plain_dir)["id"]
    now, hour = time.time(), 3600
    state_file(many(4, 1), t)

    def log(*entries):
        return json.dumps([[now - at * hour, n] for at, n in entries])

    first = add_run(conn, t, now - 9 * hour, ended_at=now - 5 * hour, result="paused",
                    worked=4 * hour)
    last = start(client, t, now - 1.5 * hour)

    def hint(before, after):
        conn.execute("UPDATE runs SET steps_log = ? WHERE id = ?", (before, first))
        conn.execute("UPDATE runs SET steps_log = ? WHERE id = ?", (after, last))
        return detail_of(client, t)["steps_note"]

    text = ("No step was ticked in the last {} hours of work, so the task may be further "
            "than this list shows.")
    seen = log((1.5, 1))
    assert hint(log((9, 0), (7, 1)), seen) == text.format(3)  # 2 and 1.5, no pause
    assert detail_of(client, t)["steps_behind"] is True  # shown as a warning
    assert hint(log((9, 0), (5.1, 1)), seen) is None  # less than 2 hours
    assert detail_of(client, t)["steps_behind"] is False
    assert hint(log((9, 0), (7, 1)), log((1.5, 1), (1, 2))) is None  # ticked now
    assert hint(log((9, 0)), seen) is None  # ticked between the two
    assert hint(None, seen) is None
    at_a_limit = add_run(conn, t, now - 4 * hour, ended_at=now - 4 * hour, result="limit")
    assert hint(log((9, 0), (7, 1)), seen) == text.format(3)
    conn.execute("DELETE FROM runs WHERE id = ?", (at_a_limit,))
    # A wait is no work.
    conn.execute("UPDATE runs SET log_path = ? WHERE id = ?",
                 (waits(tmp_path / "1.log", (now - 1.4 * hour, now - 60)), last))
    assert hint(log((9, 0), (6.5, 1)), seen) is None
    assert hint(log((9, 0), (7, 1)), seen) == text.format(2)
    state_file(many(4, 4), t)
    assert hint(log((9, 0), (7, 1)), seen) is None  # nothing is open


def ended(client, plain_dir, state_file, *, text, log, worked, status="done",
          result="done", ago=3600):
    """The detail of a task whose attempt ended, with ``log`` in seconds before
    the end."""
    conn = client.service.conn()
    t = tasks.create(conn, "x", plain_dir)["id"]
    now = time.time()
    start(client, t, now - ago)
    if text:
        state_file(text, t, at=now - 5)
    kept = None if log is None else json.dumps([[now - at, n] for at, n in log])
    end(client, t, status, ended_at=now, worked=worked, result=result, steps_log=kept)
    return detail_of(client, t)


@pytest.mark.parametrize("text, log, worked, expected", [
    # No list.
    (None, [], 600, NOT_WRITTEN),
    ("## Steps\nsome\n", [], 3000, NOT_WRITTEN),
    (None, [], 599, None),  # a short task, or one that waited most of its time
    (None, [], None, None),  # it is not known how long it worked
    (None, None, 3000, None),  # from before the rule
    # Open steps, also after a short time.
    (many(6, 4), [(3000, 0), (2000, 4)], 3000,
     "The task is done, but 2 of 6 steps are not ticked."),
    (many(3, 2), [(50, 0), (20, 2)], 60,
     "The task is done, but 1 of 3 steps is not ticked."),
    (many(6, 4), None, 3000, None),
    # Everything ticked at the end.
    (many(3, 3), [(3000, 0), (30, 3)], 3000, AT_THE_END),
    (many(3, 3), [(30, 3)], 3000, AT_THE_END),
    (many(3, 3), [(3000, 0), (900, 1), (30, 3)], 3000, None),  # ticks during the work
    (many(3, 3), [(3000, 0), (30, 3)], 599, None),
    (many(2, 2), [(3000, 0), (30, 2)], 3000, None),
    (many(3, 3), None, 3000, None),
])
def test_the_hint_of_a_done_task(client, plain_dir, state_file, text, log, worked,
                                 expected):
    data = ended(client, plain_dir, state_file, text=text, log=log, worked=worked)
    assert data["steps_note"] == expected and data["steps_behind"] is False
    assert data["task"]["status"] == "done" and data["task"]["note"] is None


@pytest.mark.parametrize("text, log, expected", [
    (None, [], NOT_WRITTEN),
    (many(6, 4), [(3000, 0), (2000, 4)], None),
])
def test_the_hint_of_an_unfinished_task(client, plain_dir, state_file, text, log,
                                        expected):
    data = ended(client, plain_dir, state_file, text=text, log=log, worked=3000,
                 status="attention", result="attention")
    assert data["steps_note"] == expected


def test_overview_of_a_done_task_with_open_steps(client, plain_dir, state_file):
    text = "## Steps\n- [x] a\n- [ ] b\n- [x] c\n\nNotes.\n"
    data = ended(client, plain_dir, state_file, text=text, log=[(3000, 0), (2000, 2)],
                 worked=3000)
    assert ticks(data["steps"]) == "x-x"  # never ticked for the task
    assert data["state_md"] == "## Steps\n\nNotes.\n"


def test_an_old_list_is_not_shown_next_to_the_hint_that_there_is_none(
        client, plain_dir, state_file):
    t = ended(client, plain_dir, state_file, text=many(3, 3), log=[], worked=3000)
    assert t["steps_note"] == NOT_WRITTEN and t["steps"] is None
    assert t["state_md"] == many(3, 3)


# --- an open page -----------------------------------------------------------------


def test_a_changed_list_is_an_event_for_an_open_page(client, plain_dir, state_file):
    t = tasks.create(client.service.conn(), "x", plain_dir)["id"]
    start(client, t, time.time() - 5)
    state_file(many(3, 0), t)

    class Request:
        """A page that listens to /api/events."""
        app = type("App", (), {"state": type("State", (), {"service": client.service})})

        async def is_disconnected(self):
            return False

    async def listen():
        stream = (await events(Request())).body_iterator
        first = await stream.__anext__()
        waiting = asyncio.ensure_future(stream.__anext__())
        done, _ = await asyncio.wait({waiting}, timeout=2.2)
        assert not done  # nothing changed, no event
        state_file(many(3, 1), t)
        second = await asyncio.wait_for(waiting, 5)
        await stream.aclose()
        return first, second

    assert all("event: change" in e for e in asyncio.run(listen()))
