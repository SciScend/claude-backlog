"""The history of the usage: what attempts used and how 5-hour windows ended
(design section 5, "The history of the usage")."""

import json
import sqlite3
import time

import pytest

from claude_backlog import db, history, runner, settings, tasks
from claude_backlog.history import FIVE_HOURS, Recorder
from claude_backlog.server import Service
from claude_backlog.usage import events_path
from test_runner import make_runner, run_queue  # noqa: F401
from test_server import NoUsage, live, make_task, wait_for  # noqa: F401
from test_side_by_side import HOLD, make_repo, shared_wait, started  # noqa: F401

DONE = {"exit": 0, "summary": True}
USED = {"weight": 3.25, "spent": 9.5, "window_spent": 20.0, "window_total": 85.0,
        "model": "claude-real-1"}


def attempt_of(conn, task_id):
    return dict(conn.execute("SELECT * FROM runs WHERE task_id = ? ORDER BY id DESC",
                             (task_id,)).fetchone())


# --- attempts ------------------------------------------------------------------------


def test_an_attempt_over_two_windows_keeps_what_it_used(conn, plain_dir, plan, tmp_path,
                                                        make_runner):  # noqa: F811
    settings.update(conn, {"effort": "high"})
    t = tasks.create(conn, "x", plain_dir, model="opus")["id"]
    plan({**DONE, "ledger": {**USED, "windows": 2},
          "wait": {"reason": "5-hour", "minutes": 1, "seconds": 1}})
    run_queue(make_runner())
    (tmp_path / "runs.json").unlink()  # the ledger forgot the run
    tasks.update(conn, t, {"model": "sonnet", "effort": "low"})
    run = attempt_of(conn, t)
    assert (run["weight"], run["spent"], run["window_spent"]) == (3.25, 9.5, 85.0)
    assert run["worked"] == pytest.approx(
        run["ended_at"] - run["started_at"] - run["waited"], abs=0.01)
    assert run["waited"] >= 1
    assert (run["agent"], run["model"]) == ("claude", "claude-real-1")
    assert run["effort"] == "high"


@pytest.mark.parametrize("step", [
    {"exit": 1}, {"exit": 3}, {"exit": 4, "windows": 6}, {"exit": 7}, {"exit": 130}])
def test_every_end_of_an_attempt_is_recorded(conn, plain_dir, plan, make_runner,  # noqa: F811
                                             step):
    t = tasks.create(conn, "x", plain_dir, model="opus")["id"]
    plan({**step, "ledger": {**USED, "model": None}})
    r = make_runner()
    assert r.start("run-now")
    wait_for(lambda: conn.execute("SELECT 1 FROM runs WHERE worked IS NOT NULL").fetchone())
    r.stop(now=True)
    r.wait(30)
    run = attempt_of(conn, t)
    assert (run["weight"], run["window_spent"]) == (3.25, 85.0)
    assert (run["model"], run["effort"]) == ("opus", None), "what was asked for"


def test_an_attempt_without_recorded_waits_has_no_working_time(conn, plain_dir, plan,
                                                               make_runner):  # noqa: F811
    t = tasks.create(conn, "x", plain_dir)["id"]
    plan({"rejected": "no such option"})  # it ends before it writes an event
    run_queue(make_runner())
    run = attempt_of(conn, t)
    assert run["ended_at"] and run["worked"] is None


def test_an_attempt_during_which_the_computer_slept_has_no_working_time(
        conn, plain_dir, plan, make_runner, monkeypatch):  # noqa: F811
    t = tasks.create(conn, "x", plain_dir)["id"]
    plan({**DONE, "ledger": USED})
    monkeypatch.setattr(history, "slept_between", lambda wall, monotonic: True)
    run_queue(make_runner())
    run = attempt_of(conn, t)
    assert run["worked"] is None and run["weight"] == 3.25


def test_a_wrong_figure_does_not_stop_the_task(conn, plain_dir, plan, make_runner,  # noqa: F811
                                               monkeypatch):
    t = tasks.create(conn, "x", plain_dir)["id"]
    plan({**DONE, "ledger": {"weight": {"a": 1}, "window_total": "x", "model": 7}})
    run_queue(make_runner())
    assert tasks.get(conn, t)["status"] == "done"
    assert attempt_of(conn, t)["weight"] is None
    monkeypatch.setattr(history, "_number", lambda v: 1 / 0)
    tasks.move(conn, t, "queued")
    plan(DONE)
    run_queue(make_runner())
    assert tasks.get(conn, t)["status"] == "done"


def write_events(log, *events):
    log.parent.mkdir(parents=True, exist_ok=True)
    events_path(log).write_text("".join(json.dumps(e) + "\n" for e in events))


def test_an_attempt_cut_short_worked_until_the_service_last_saw_it(conn, plain_dir,
                                                                   tmp_path):
    t = tasks.create(conn, "x", plain_dir)["id"]
    tasks.set_status(conn, t, "running")
    log = tmp_path / "logs" / "1.log"
    write_events(log, {"time": 110, "event": "session"},
                 {"time": 200, "event": "wait", "reason": "5-hour", "until": 900},
                 {"time": 300, "event": "wait-end"})
    conn.execute("INSERT INTO runs (id, task_id, started_at, log_path, agent, model) "
                 "VALUES (1, ?, 100, ?, 'claude', 'opus')", (t, str(log)))
    conn.execute("INSERT INTO activity (agent, started_at, ended_at, state) "
                 "VALUES ('claude', 100, 700, 'work')")
    (tmp_path / "runs.json").write_text(json.dumps({f"{t}-1": USED}))
    runner.recover(conn)
    run = attempt_of(conn, t)
    assert run["worked"] == pytest.approx(500)  # not until now
    assert (run["weight"], run["spent"], run["window_spent"]) == (3.25, 9.5, 85.0)
    assert run["result"] == "interrupted"


def test_a_database_of_the_previous_version_keeps_its_runs(tmp_path):
    path = tmp_path / "old.db"
    old = sqlite3.connect(path)
    for version in range(1, 17):
        old.executescript(db.MIGRATIONS[version])
    db.MIGRATIONS[17](old)
    old.execute("UPDATE meta SET schema_version = 17")
    old.execute("INSERT INTO tasks (id, title, prompt, project_dir, created_at, "
                "updated_at) VALUES ('t', 't', 'p', '/', 1, 1)")
    for run in ((1000, 0, 300), (1000, 0, None), (1000, None, 0), (None, None, None)):
        old.execute("INSERT INTO runs (task_id, started_at, ended_at, exit_code, waited, "
                    "spent) VALUES ('t', 100, ?, ?, ?, 4.5)", run)
    old.commit()
    old.close()
    conn = db.connect(path)
    assert db.SCHEMA_VERSION == 31
    rows = conn.execute("SELECT * FROM runs ORDER BY id").fetchall()
    # From before waits were recorded, or cut short: no working time.
    assert [r["worked"] for r in rows] == [600, None, None, None]
    assert [r["spent"] for r in rows] == [4.5] * 4
    assert {r["weight"] for r in rows} == {None}
    assert conn.execute("SELECT COUNT(*) FROM windows").fetchone()[0] == 0
    conn.close()
    db.connect(path).close()  # opens again


# --- 5-hour windows, on a clock of the test ---------------------------------------------

T0 = 1_800_000_000.0
END = T0 + FIVE_HOURS  # the reset of the window that began at T0


class Queue:
    """What the recorder asks the runner."""

    def __init__(self):
        self.states = {}
        self.answer = (False, "queue-empty")

    def activity(self, conn):
        return dict(self.states)

    def could_start(self, conn, agent):
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


class World:
    """A recorder, a clock and nightshift's answers. ``ledger``: agent -> its
    last reading; ``endpoint``: agent -> what a request would give."""

    def __init__(self, conn):
        self.conn, self.now, self.asleep = conn, T0, 0.0
        conn.execute("PRAGMA synchronous = OFF")  # hours of looks in a test
        self.queue = Queue()
        self.ledger, self.endpoint = {}, {}
        self.looks, self.requests = [], []
        self.restart()

    def restart(self):
        self.recorder = Recorder(
            lambda: self.conn, self.queue, lambda agent: ["--agent", agent],
            ask=self.ask, clock=lambda: self.now,
            monotonic=lambda: self.now - self.asleep)

    def reading(self, pct, resets=END, **more):
        return {"five_hour_pct": pct, "five_hour_resets": resets, "five_hour_at": self.now,
                "weekly_pct": 31.0, "weekly_resets": END + 86400, "weekly_at": self.now,
                "shares": {"ceiling": 62.5}, "window_cost": 7.5, "requested": False,
                **more}

    def ask(self, args, timeout=30):
        agent = args[args.index("--agent") + 1]
        if args[args.index("--usage-request") + 1] == "never":
            self.looks.append(agent)
            found = self.ledger.get(agent)
            if found and found["five_hour_resets"] > self.now:
                return found
            return {"error": "none", "requested": False}
        self.requests.append((agent, self.now))
        answer = self.endpoint.get(agent)
        if callable(answer):
            answer = answer()
        return answer

    def go(self, until, step=30):
        """Let the time pass, with a look every ``step`` seconds."""
        while self.now < until:
            self.now = min(until, self.now + step)
            self.recorder.tick()

    def rows(self, agent="claude"):
        return [dict(r) for r in self.conn.execute(
            "SELECT * FROM windows WHERE agent = ? ORDER BY resets_at", (agent,))]


@pytest.fixture
def world(conn):
    return World(conn)


FIGURES = ("five_hour_pct", "read_at", "weekly_pct", "weekly_read_at", "weekly_resets",
           "weekly_line", "window_cost", "could_start", "could_start_code")


def test_a_window_with_a_run_going_needs_no_request(world, conn):
    settings.update(conn, {"window_limit": 90, "window_margin": 2})
    world.queue.states = {"claude": "work"}
    world.recorder.tick()
    world.ledger["claude"] = world.reading(5)
    world.go(END - 280)
    world.ledger["claude"] = world.reading(70)
    world.go(END - 100)
    world.ledger["claude"] = world.reading(76)  # the last one counts
    read = world.now
    world.queue.answer = (True, None)
    world.go(END + 30)
    [row] = world.rows()
    assert world.requests == []
    assert [row[k] for k in FIGURES] == [76, read, 31, read, END + 86400, 62.5, 7.5,
                                         1, None]
    assert (row["resets_at"], row["window_limit"], row["window_margin"]) == (END, 90, 2)
    assert END <= row["closed_at"] <= END + 30 and row["asked_at"] is None
    assert row["minutes_worked"] == pytest.approx(300, abs=1)
    assert row["minutes_waited"] == row["minutes_unknown"] == 0


def test_a_window_in_which_the_queue_ended_early_gets_one_request(world):
    world.queue.states = {"claude": "work"}
    world.recorder.tick()
    world.ledger["claude"] = world.reading(5)
    world.go(T0 + 3600)
    world.queue.states = {"claude": "wait"}
    world.go(T0 + 5400)
    world.queue.states = {}
    world.recorder.tick()
    world.endpoint["claude"] = lambda: world.reading(44, resets=END + 2, requested=True)
    world.queue.answer = (False, "not-running")
    world.go(END + 60)
    [row] = world.rows()
    [(agent, at)] = world.requests
    assert agent == "claude" and END - 90 <= at < END
    assert (row["five_hour_pct"], row["read_at"], row["asked_at"]) == (44, at, at)
    assert (row["could_start"], row["could_start_code"]) == (0, "not-running")
    assert row["minutes_worked"] == pytest.approx(60, abs=1)
    assert row["minutes_waited"] == pytest.approx(30, abs=1)
    assert row["minutes_idle"] == pytest.approx(210, abs=1)
    world.go(END + 7200)
    assert len(world.requests) == 1 and len(world.rows()) == 1


def test_an_idle_board_asks_nothing_and_starts_no_process(world):
    world.ledger["claude"] = world.reading(50)
    world.go(END + 3600)
    assert world.looks == world.requests == world.rows() == []


@pytest.mark.parametrize("answer", [
    None, {"error": "x", "requested": True},
    {"five_hour_pct": 1.0, "five_hour_resets": END + FIVE_HOURS, "five_hour_at": END + 1,
     "requested": True}])
def test_a_failed_last_reading_leaves_the_row_incomplete(world, answer):
    world.queue.states = {"claude": "work"}
    world.ledger["claude"] = world.reading(5)
    world.recorder.tick()
    world.endpoint["claude"] = answer
    world.go(END + 60)
    [row] = world.rows()
    assert len(world.requests) == 1
    assert [row[k] for k in FIGURES] == [None] * len(FIGURES)
    assert row["window_limit"] == 80 and row["closed_at"]
    assert row["minutes_worked"] == pytest.approx(300, abs=1)


def test_a_refused_request_is_tried_again_and_does_not_count(world):
    """nightshift may not ask yet, because a run has just asked."""
    world.queue.states = {"claude": "wait"}
    world.ledger["claude"] = world.reading(5)
    world.recorder.tick()
    world.endpoint["claude"] = {"error": "a moment ago", "requested": False}
    world.go(END - 60)
    assert world.rows()[0]["asked_at"] is None
    world.endpoint["claude"] = lambda: world.reading(79, requested=True)
    world.go(END + 30)
    assert world.rows()[0]["five_hour_pct"] == 79 and world.rows()[0]["asked_at"]


def test_an_old_reading_is_not_the_last_one(world):
    world.queue.states = {"claude": "work"}
    world.recorder.tick()
    world.go(END - 330)
    world.ledger["claude"] = world.reading(66)  # 5.5 minutes before the reset
    world.go(END + 30)
    assert world.rows()[0]["five_hour_pct"] is None
    assert len(world.requests) == 1


def test_the_week_of_an_older_reading_is_left_out(world):
    """Claude's stream may give the 5-hour figure alone."""
    world.queue.states = {"claude": "work"}
    world.ledger["claude"] = world.reading(5)
    world.recorder.tick()
    world.go(END - 100)
    world.ledger["claude"] = {**world.reading(66), "weekly_at": END - 2000}
    world.go(END + 30)
    [row] = world.rows()
    assert row["five_hour_pct"] == 66
    assert row["weekly_pct"] is row["weekly_line"] is row["weekly_read_at"] is None


def test_a_restart_in_a_window_gives_one_row_with_both_parts(world):
    world.queue.states = {"claude": "work"}
    world.ledger["claude"] = world.reading(5)
    world.recorder.tick()
    world.go(T0 + 3600)
    world.queue.states = {}
    world.now += 600  # the service is off
    world.restart()
    world.recorder.tick()
    world.queue.states = {"claude": "work"}
    world.recorder.tick()
    world.go(T0 + 4200 + 1800)
    world.queue.states = {}
    world.go(END - 80)
    assert len(world.requests) == 1
    world.restart()  # right after the request, which failed
    world.go(END + 60)
    [row] = world.rows()
    assert len(world.requests) == 1
    assert row["minutes_worked"] == pytest.approx(90, abs=1)
    assert row["minutes_idle"] == pytest.approx(210, abs=1)


def test_a_service_that_was_off_at_the_reset_closes_the_row_later(world):
    world.queue.states = {"claude": "work"}
    world.ledger["claude"] = world.reading(5)
    world.recorder.tick()
    world.go(T0 + 3600)
    world.queue.states = {}
    world.now = END + 9000
    world.restart()
    world.recorder.tick()
    [row] = world.rows()
    assert row["closed_at"] and row["five_hour_pct"] is None and not world.requests
    assert row["window_limit"] is None, "nobody looked at the end of the window"
    assert row["minutes_worked"] == pytest.approx(60, abs=1)


def test_sleep_is_neither_work_nor_idle(world):
    world.queue.states = {"claude": "work"}
    world.ledger["claude"] = world.reading(5)
    world.recorder.tick()
    world.go(T0 + 3600)
    world.now += 3600
    world.asleep += 3600
    world.recorder.tick()
    world.go(END + 30)
    [row] = world.rows()
    assert row["minutes_unknown"] == pytest.approx(60, abs=1)
    assert row["minutes_worked"] == pytest.approx(240, abs=1.5)


def test_claude_and_codex_have_their_own_rows(world):
    late = END + 1800
    world.queue.states = {"claude": "work", "codex": "wait"}
    world.ledger = {"claude": world.reading(5), "codex": world.reading(8, resets=late - 1)}
    world.recorder.tick()
    world.endpoint = {"claude": lambda: world.reading(50, requested=True),
                      "codex": lambda: world.reading(20, resets=late - 1, requested=True)}
    world.go(late + 60)
    assert [r["five_hour_pct"] for r in world.rows("codex")] == [20]
    assert world.rows("codex")[0]["minutes_waited"] == pytest.approx(300, abs=31)
    assert world.rows("claude")[0]["five_hour_pct"] == 50
    assert world.rows("claude")[0]["minutes_worked"] == pytest.approx(300, abs=1)
    assert sorted(a for a, _ in world.requests) == ["claude", "codex"]


def test_a_plan_without_a_5_hour_window_gets_no_row(world):
    world.queue.states = {"codex": "work"}
    world.ledger["codex"] = {**world.reading(None), "five_hour_resets": END}
    world.go(END + 60)
    assert world.rows("codex") == [] and world.requests == []


def test_a_run_over_a_reset_gets_a_row_for_each_window(world):
    world.queue.states = {"claude": "work"}
    world.ledger["claude"] = world.reading(5)
    world.recorder.tick()
    world.go(END + 120)
    world.ledger["claude"] = world.reading(1, resets=END + FIVE_HOURS)
    world.go(END + 3600)
    world.queue.states = {}
    world.go(END + FIVE_HOURS + 60)
    first, second = world.rows()
    assert first["minutes_worked"] == pytest.approx(300, abs=1)
    assert second["minutes_worked"] == pytest.approx(60, abs=1)
    assert len(world.requests) == 2


def test_an_error_in_one_part_does_not_keep_the_others_from_recording(world):
    world.queue.states = {"claude": "work"}
    world.ledger["claude"] = world.reading(5)
    world.recorder.tick()
    world.queue.answer = RuntimeError("git")
    world.go(END - 100)
    world.ledger["claude"] = world.reading(66)
    world.go(END + 30)
    [row] = world.rows()
    assert row["five_hour_pct"] == 66 and row["could_start"] is None
    assert row["closed_at"]


# --- with the real runner --------------------------------------------------------------


def test_what_the_queue_does_per_agent(live, conn, make_task, calls, task_plans):  # noqa: F811
    r = live.runner
    works, waits = make_task("works"), make_task("waits", agent="codex")
    assert r.activity(conn) == {}
    settings.update(conn, {"parallel": 2})
    task_plans({works: [HOLD], waits: [shared_wait("5-hour")]})
    assert r.start("run-now")
    started(live, calls, works, waits)
    wait_for(lambda: r.activity(conn) == {"claude": "work", "codex": "wait"})


def code(r, conn, agent="claude"):
    before = db.revision(conn)
    answer = r.could_start(conn, agent)
    assert db.revision(conn) == before, "it only looks"
    return answer


def test_whether_one_more_task_could_run(live, conn, make_task, calls, task_plans):  # noqa: F811
    r = live.runner
    assert code(r, conn) == (False, "queue-empty")
    made = [make_task(n) for n in ("one", "two", "three", "four")]
    assert code(r, conn) == (False, "not-running")
    assert code(r, conn, "codex") == (False, "queue-empty")
    task_plans({t: [HOLD] for t in made})
    assert r.start("run-now")
    started(live, calls, made[0])
    assert code(r, conn) == (True, None)
    r.run_now(conn, made[1])
    r.run_now(conn, made[2])
    started(live, calls, *made[:3])
    assert code(r, conn) == (False, "too-many")
    r.stop()
    assert code(r, conn) == (False, "stopping")
    assert tasks.get(conn, made[3])["status"] == "queued"


def test_a_shared_wait_keeps_a_task_from_starting(
        live, conn, make_task, task_plans):  # noqa: F811
    r = live.runner
    waits = make_task("waits")
    task_plans({waits: [shared_wait("window-limit")]})
    assert r.start("run-now")
    wait_for(lambda: r._shared_wait("claude"))
    make_task("other")
    assert code(r, conn) == (False, "limit-wait")


def test_files_decide_for_tasks_of_one_repository(live, conn, make_repo, calls,  # noqa: F811
                                                  task_plans):
    r = live.runner
    root = make_repo("one")
    first = tasks.create(conn, "Change README.md", root)["id"]
    task_plans({first: [HOLD]})
    assert r.start("run-now")
    started(live, calls, first)
    second = tasks.create(conn, "Do something", root)["id"]
    assert code(r, conn) == (False, "files-unknown")
    third = tasks.create(conn, "Also change README.md", root, priority="high")["id"]
    assert code(r, conn) == (False, "same-files")
    for t in (second, third):
        tasks.move(conn, t, "hold")
    tasks.create(conn, "later", root, after_task=first)
    assert code(r, conn) == (False, "resting")


def test_the_service_records_and_the_queue_goes_on(conn, make_task, task_plans,  # noqa: F811
                                                   calls, tmp_path):
    """The thread, the fake nightshift and a last reading that fails."""
    end = time.time() + 3
    (tmp_path / "usage.json").write_text(json.dumps({"never": {
        "five_hour_pct": 12.0, "five_hour_resets": end, "five_hour_at": end - 400,
        "weekly_pct": 5.0, "weekly_at": end - 400, "requested": False}}))
    settings.update(conn, {"window_limit": 80})  # the clock asks nothing
    one, two = make_task("one"), make_task("two")
    task_plans({one: [{"sleep": True, "sleep_seconds": 5, **DONE}], two: [DONE]})
    r = runner.Runner(notifier=lambda title, body: None)
    service = Service(runner_=r, usage=NoUsage(), port=8765)
    service.start_recorder()
    try:
        before = db.revision(conn)
        assert r.start("run-now")
        wait_for(lambda: conn.execute(
            "SELECT 1 FROM windows WHERE closed_at IS NOT NULL").fetchone())
        r.wait(30)
    finally:
        r.shutdown()
        service.close()
    row = conn.execute("SELECT * FROM windows").fetchone()
    assert row["asked_at"] and row["five_hour_pct"] is None
    assert row["minutes_worked"] > 0
    asked = [json.loads(line) for line in
             (tmp_path / "usage-calls.jsonl").read_text().splitlines()]
    # The other requests are for the windows of the week, whatever the queue does.
    assert sum("shared" in args and "1200" not in args for args in asked) == 1
    assert all("--keep" in args for args in asked)
    assert [tasks.get(conn, t)["status"] for t in (one, two)] == ["done", "done"]
    assert before < db.revision(conn)
