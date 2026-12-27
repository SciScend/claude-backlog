"""The rule for extra tasks near the end of a 5-hour window: it is only logged
(design section 5, "Extra tasks near the end of a window")."""

import json
import time

import pytest

from claude_backlog import db, extra, history, settings, tasks
from claude_backlog.history import FIVE_HOURS
from claude_backlog.server import Service
from test_history import END, T0, World
from test_server import NoUsage, client, live, make_task, wait_for  # noqa: F401
from test_side_by_side import HOLD, make_repo, shared_wait, started  # noqa: F401

MINUTE = 60


def figures(code=None, *, loose=True, left=40.0, rate=0.5, spare=27.0):
    """nightshift's ``extra_task``; ``code``: what fails before the reading's age."""
    strict = code or (None if loose else "not-loose")
    return {"minutes_left": left, "rate": rate, "rate_measured": True, "spare": spare,
            "loose": loose, "allowed": strict is None, "code": strict,
            "allowed_any_week": code is None, "code_any_week": code}


class Queue:
    """What the rule asks the runner."""

    def __init__(self, *waiting, running=("r1",)):
        self.running, self.waiting = list(running), list(waiting)
        self.waits, self.asked = False, []

    def running_of(self, agent):
        return len(self.running)

    def busy_ids(self):
        return self.running

    def waits_at_limit(self, agent):
        return self.waits

    def extra_task(self, conn, agent, logged):
        self.asked.append(list(logged))
        found = next((t for t in self.waiting if t not in logged), None)
        return ({"id": found}, None) if found else (None, "queue-empty")


@pytest.fixture
def names(conn, plain_dir):
    return [tasks.create(conn, n, plain_dir)["id"] for n in ("one", "two", "three")]


@pytest.fixture
def window(conn):
    conn.execute("INSERT INTO windows (id, agent, resets_at) VALUES (1, 'claude', ?)",
                 (END,))
    return conn.execute("SELECT * FROM windows").fetchone()


def look(conn, queue, window, found, left=40.0, back=None):
    extra.evaluate(conn, queue, window, {"five_hour_pct": 30.0, "extra_task": found},
                   back, window["resets_at"] - left * MINUTE)
    return log(conn)


def log(conn):
    return [dict(r) for r in conn.execute("SELECT * FROM extra_tasks ORDER BY id")]


# --- the rule ---------------------------------------------------------------------------


def test_a_start_is_logged_with_its_figures(conn, window, names):
    [row] = look(conn, Queue(*names), window, figures())
    assert {k: row[k] for k in ("window_id", "agent", "at", "code", "code_loose",
                                "five_hour_pct", "rate", "spare", "minutes_left", "loose",
                                "task_id", "running")} == {
        "window_id": 1, "agent": "claude", "at": END - 40 * MINUTE, "code": None,
        "code_loose": None, "five_hour_pct": 30, "rate": 0.5, "spare": 27,
        "minutes_left": 40, "loose": 1, "task_id": names[0], "running": 1}


def test_both_results_are_kept_with_and_without_loose(conn, window, names):
    [row] = look(conn, Queue(*names), window, figures(loose=False))
    assert (row["code"], row["code_loose"], row["loose"]) == (None, "not-loose", 0)
    # When something else fails, "loose" comes first in the rule.
    rows = look(conn, Queue(), window, figures(loose=False), left=25)
    assert (rows[1]["code"], rows[1]["code_loose"]) == ("queue-empty", "not-loose")
    # But not before "spare".
    rows = look(conn, Queue(), window, figures("no-spare", loose=False), left=20)
    assert (rows[1]["code"], rows[1]["code_loose"]) == ("no-spare", "no-spare")


def test_one_row_per_window_says_why_not_by_the_last_look(conn, window, names):
    look(conn, Queue(), window, figures("no-spare"), left=44)
    [row] = look(conn, Queue(), window, figures("no-spare", spare=3.0), left=30)
    assert (row["code"], row["spare"], row["at"]) == ("no-spare", 3, END - 30 * MINUTE)
    [row] = look(conn, Queue(), window, figures(), left=20)
    assert row["code"] == "queue-empty"
    [row] = look(conn, Queue(), window, figures("too-late"), left=9.9)
    assert row["code"] == "queue-empty", "the rule was over"


def test_the_conditions_only_backlog_knows(conn, window, names):
    queue, now = Queue(*names), END - 40 * MINUTE
    assert look(conn, queue, window, figures(), back=now - 29 * MINUTE)[0]["code"] == (
        "came-back")
    queue.waits = True
    assert look(conn, queue, window, figures(), back=now)[0]["code"] == "limit-wait"
    assert queue.asked == [], "the tasks are only looked at when the rest is right"
    queue.waits = False
    queue.running = []
    assert len(look(conn, queue, window, figures())) == 1, "nothing without a running task"
    queue.running = ["r1", "r2", "r3"]
    assert look(conn, queue, window, figures())[0]["code"] == "too-many"
    queue.running = ["r1", "r2"]
    rows = look(conn, queue, window, figures(), back=now - 30 * MINUTE)
    assert rows[1]["code"] is None and rows[1]["running"] == 2


def test_logged_starts_count_as_running_and_are_10_minutes_apart(conn, window, names):
    queue = Queue(*names)
    look(conn, queue, window, figures(), left=40)
    rows = look(conn, queue, window, figures(left=30.5), left=30.5)
    assert [r["code"] for r in rows] == [None, "recent-start"]
    rows = look(conn, queue, window, figures(left=30.0), left=30)
    assert [r["task_id"] for r in rows if r["code"] is None] == names[:2]
    assert queue.asked == [[], names[:1], names[:1]]
    # One runs and two are logged: three.
    rows = look(conn, queue, window, figures(left=20.0), left=20)
    assert [r["code"] for r in rows if r["code"]] == ["too-many"]
    # One of them has ended since.
    tasks.set_status(conn, names[0], "done")
    rows = look(conn, Queue(names[2]), window, figures(left=15.0), left=15)
    assert [r["task_id"] for r in rows if r["code"] is None] == names


def test_an_older_answer_without_the_figures_is_no_look(conn, window, names):
    extra.evaluate(conn, Queue(*names), window, {"five_hour_pct": 30.0}, None, END)
    assert log(conn) == []


# --- what it would have saved ----------------------------------------------------------


def past(conn, *, ago=1.0, pct=50.0, starts=(), agent="claude", worked=200, **columns):
    """A finished window that ended ``ago`` days ago, 80 - 3 at 8% of the week."""
    end = NOW - ago * 86400
    row = {"agent": agent, "resets_at": end, "five_hour_pct": pct, "window_cost": 8.0,
           "window_limit": 80.0, "window_margin": 3.0, "minutes_worked": worked,
           "minutes_waited": 0, "closed_at": end, **columns}
    window_id = conn.execute(
        f"INSERT INTO windows ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})",
        tuple(row.values())).lastrowid
    for left, rate, running, loose in starts:
        conn.execute("INSERT INTO extra_tasks (window_id, agent, at, five_hour_pct, rate, "
                     "minutes_left, loose, running, task_id) VALUES (?, ?, ?, ?, ?, ?, ?, "
                     "?, 't')", (window_id, agent, end - left * MINUTE, 30.0, rate, left,
                                 loose, running))


NOW = T0


@pytest.fixture
def since(conn):
    def begin(days):
        conn.execute("UPDATE meta SET extra_since = ?", (NOW - days * 86400,))
    begin(14)
    return begin


def one(conn):
    [claude] = extra.summary(conn, NOW)
    [entry] = claude["list"]
    return claude, entry


@pytest.mark.parametrize("pct, starts, left, gain", [
    # 27 were left, one task could have used 0.5 x 40 = 20 of them.
    (50, [(40, 0.5, 1, 1)], 27, 1.6),
    # Two tasks shared the rate: 10.
    (50, [(40, 0.5, 2, 1)], 27, 0.8),
    # A second start 10 minutes later: 20 + 15, but only 27 were left.
    (50, [(40, 0.5, 1, 1), (30, 0.5, 1, 1)], 27, 2.16),
    (40, [(40, 0.5, 1, 1), (30, 0.5, 1, 1)], 37, 2.8),
    (77, [(40, 0.5, 1, 1)], 0, 0),
    (79, [(40, 0.5, 1, 1)], 0, 0),
])
def test_the_gain_of_a_window(conn, since, pct, starts, left, gain):
    past(conn, pct=pct, starts=starts)
    claude, entry = one(conn)
    assert entry["gain"] == claude["saved"] == pytest.approx(gain)
    assert claude["moved"] == claude["unknown"] == 0
    assert (entry["result"], entry["left"], entry["usage"]) == ("saved", left, 30)
    assert entry["starts"] == len(starts)


def test_without_a_ceiling_there_is_no_margin(conn, since):
    past(conn, pct=90, starts=[(40, 0.5, 1, 1)], window_limit=100.0)
    assert one(conn)[1]["left"] == 10


def test_the_first_start_says_saved_or_moved_forward(conn, since):
    past(conn, ago=3, starts=[(40, 0.5, 1, 1), (30, 0.5, 1, 0)])
    past(conn, ago=2, starts=[(40, 0.5, 1, 0), (30, 0.5, 1, 1)])
    past(conn, ago=1, starts=[(40, 0.5, 1, 0)])
    past(conn, ago=0.5)
    [claude] = extra.summary(conn, NOW)
    assert [e["result"] for e in claude["list"]] == ["moved", "moved", "saved"]
    assert claude["saved"] == pytest.approx(2.16)
    assert claude["moved"] == pytest.approx(2.16 + 1.6)
    assert (claude["windows"], claude["days"]) == (4, 14)


def test_a_window_without_a_last_percent_is_unknown_not_0(conn, since):
    past(conn, ago=2, starts=[(40, 0.5, 1, 1)])
    past(conn, ago=1, pct=None, window_cost=None, starts=[(40, 0.5, 1, 1)])
    past(conn, ago=0.5, pct=None)  # nothing would have started
    [claude] = extra.summary(conn, NOW)
    assert claude["unknown"] == 1 and claude["saved"] == pytest.approx(1.6)
    entry = claude["list"][0]
    assert (entry["result"], entry["gain"], entry["left"]) == ("unknown", None, None)


def test_the_last_28_days_or_since_the_log_began(conn, since):
    past(conn, ago=20, starts=[(40, 0.5, 1, 1)])
    past(conn, ago=30, starts=[(40, 0.5, 1, 1)])
    past(conn, ago=1)
    past(conn, ago=2, worked=0)  # the queue only held a task
    conn.execute("INSERT INTO windows (agent, resets_at) VALUES ('claude', ?)",
                 (NOW + 60,))  # still open
    [claude] = extra.summary(conn, NOW)
    assert (claude["days"], claude["windows"], claude["list"]) == (14, 1, [])
    since(100)
    [claude] = extra.summary(conn, NOW)
    assert (claude["days"], claude["windows"], len(claude["list"])) == (28, 2, 1)
    since(0.1)
    assert extra.summary(conn, NOW) == [{"agent": "claude", "days": 1, "windows": 0,
                                         "saved": 0, "moved": 0, "unknown": 0, "list": []}]


def test_codex_has_its_own_line_when_it_has_windows(conn, since):
    past(conn, agent="codex", starts=[(40, 0.5, 1, 0)])
    claude, codex = extra.summary(conn, NOW)
    assert (claude["windows"], codex["windows"], codex["agent"]) == (0, 1, "codex")
    assert codex["moved"] == pytest.approx(1.6)


def test_the_board_gets_the_sum(client):  # noqa: F811
    before = time.time()
    [claude] = client.get("/api/stats").json()["extra"]
    assert (claude["agent"], claude["windows"], claude["days"]) == ("claude", 0, 1)
    row = client.service.conn().execute("SELECT extra_since FROM meta").fetchone()
    assert abs(row[0] - before) < 60, "the log began with this database"


# --- in the recorder -------------------------------------------------------------------


class Recorded(Queue):
    """The runner of test_history's World, with a queue for the rule."""

    def __init__(self, *waiting):
        super().__init__(*waiting)
        self.states = {"claude": "work"}

    def activity(self, conn):
        return dict(self.states)

    def could_start(self, conn, agent):
        return bool(self.waiting), None


@pytest.fixture
def world(conn, names):
    w = World(conn)
    w.queue = Recorded(*names)
    w.restart()
    w.ledger["claude"] = w.reading(30, extra_task=figures("too-early"))
    w.go(T0 + 2 * MINUTE)  # it finds the window
    assert w.rows()
    return w


def test_the_rule_is_evaluated_at_each_new_reading_without_a_request(world, conn,
                                                                     monkeypatch):
    seen = []
    evaluate = extra.evaluate
    monkeypatch.setattr(extra, "evaluate", lambda *a: (seen.append(world.now),
                                                       evaluate(*a)))
    before = len(world.looks)
    world.go(END - 46 * MINUTE)
    assert len(world.looks) == before and seen == []
    world.ledger["claude"] = world.reading(30, extra_task=figures("no-spare"))
    world.go(END - 41 * MINUTE)
    assert len(seen) == 1, "the same reading counts once"
    assert 4 <= len(world.looks) - before <= 6, "it looks once a minute"
    world.ledger["claude"] = world.reading(31, extra_task=figures())
    world.go(END - 39 * MINUTE)
    assert len(seen) == 2
    assert [r["code"] for r in log(conn)] == ["no-spare", None]
    assert world.requests == []


def test_no_look_while_no_task_runs_or_for_another_window(world, conn):
    world.queue.states = {"claude": "none"}
    world.ledger["claude"] = world.reading(30, extra_task=figures())
    before = len(world.looks)
    world.go(END - 20 * MINUTE)
    assert len(world.looks) == before
    world.queue.states = {"claude": "work"}
    world.ledger["claude"] = world.reading(30, resets=END + FIVE_HOURS,
                                           extra_task=figures())
    world.go(END - 12 * MINUTE)
    assert len(world.looks) > before and log(conn) == []


def test_a_window_from_the_start_to_the_sum(world, conn):
    conn.execute("UPDATE meta SET extra_since = ?", (T0,))
    world.go(END - 40 * MINUTE)
    world.ledger["claude"] = world.reading(30, extra_task=figures(left=39.0, rate=0.4))
    world.go(END - 4 * MINUTE)
    world.ledger["claude"] = world.reading(47)
    world.go(END + MINUTE)
    [claude] = extra.summary(conn, world.now)
    [entry] = claude["list"]
    # 80 - 3 - 47 = 30 left, 0.4 x 39 = 15.6 of it used, at 7.5% of the week.
    assert (entry["left"], entry["gain"]) == (30, pytest.approx(1.17))
    assert (claude["windows"], claude["days"]) == (1, 1)


# --- with the real runner --------------------------------------------------------------


def say_yes(tmp_path, **more):
    now = time.time()
    (tmp_path / "usage.json").write_text(json.dumps({"never": {
        "five_hour_pct": 30.0, "five_hour_resets": now + 40 * MINUTE, "five_hour_at": now,
        "weekly_pct": 5.0, "weekly_at": now, "weekly_resets": now + 86400,
        "requested": False, "extra_task": figures(), **more}}))


def test_nothing_is_started_when_the_rule_says_yes(conn, make_task, calls,  # noqa: F811
                                                   task_plans, tmp_path, monkeypatch):
    say_yes(tmp_path)
    settings.update(conn, {"window_limit": 80})  # the clock asks nothing
    monkeypatch.setattr(history, "CONSIDER_EVERY", 0)
    monkeypatch.setattr(history, "TICK_SECONDS", 0.5)
    made = [make_task(n) for n in ("one", "two", "three")]
    task_plans({t: [HOLD] for t in made})
    service = Service(usage=NoUsage(), port=8765)
    r = service.runner
    service.start_recorder()
    try:
        assert r.start("run-now")
        wait_for(lambda: conn.execute("SELECT 1 FROM extra_tasks").fetchone())
        before = db.revision(conn), [t["id"] for t in tasks.queue(conn)]
        time.sleep(1.5)  # three rounds of the runner's loop
        assert len(calls()) == 1
        assert list(r.slots) == made[:1]
        assert (db.revision(conn), [t["id"] for t in tasks.queue(conn)]) == before
        assert [tasks.get(conn, t)["status"] for t in made] == [
            "running", "queued", "queued"]
    finally:
        r.shutdown()
        service.close()
    [row] = log(conn)
    assert (row["code"], row["task_id"], row["running"]) == (None, made[1], 1)
    asked = [json.loads(line) for line in
             (tmp_path / "usage-calls.jsonl").read_text().splitlines()]
    # The other requests are for the windows of the week, whatever the rule says.
    assert all("never" in args or "1200" in args for args in asked)
    assert all("--window-threshold" in args for args in asked)


def test_which_task_would_be_the_extra_one(live, conn, make_task, calls,  # noqa: F811
                                           task_plans):
    r = live.runner
    made = [make_task(n) for n in ("one", "two", "three")]
    task_plans({t: [HOLD] for t in made})
    assert r.running_of("claude") == 0
    assert r.start("run-now")
    started(live, calls, made[0])
    before = db.revision(conn)
    assert r.extra_task(conn, "claude")[0]["id"] == made[1]
    assert r.extra_task(conn, "claude", made[1:2])[0]["id"] == made[2]
    assert r.extra_task(conn, "claude", made[1:]) == (None, "queue-empty")
    assert r.extra_task(conn, "codex") == (None, "queue-empty")
    assert (r.running_of("claude"), r.running_of("codex")) == (1, 0)
    assert db.revision(conn) == before, "it only looks"


def test_a_task_with_the_files_of_a_logged_one_would_not_start(
        live, conn, make_repo, make_task, calls, task_plans):  # noqa: F811
    r, root = live.runner, make_repo("one")
    first = make_task("first")
    task_plans({first: [HOLD]})
    assert r.start("run-now")
    started(live, calls, first)
    second, third = (tasks.create(conn, f"Change README.md {n}", root)["id"]
                     for n in ("here", "there"))
    assert r.extra_task(conn, "claude")[0]["id"] == second
    assert r.extra_task(conn, "claude", [second]) == (None, "same-files")
    assert tasks.get(conn, third)["status"] == "queued"


def test_a_task_the_queue_starts_itself_is_no_extra_one(live, conn, make_task,  # noqa: F811
                                                        calls, task_plans):
    r = live.runner
    first, second = make_task("first"), make_task("second")
    task_plans({t: [HOLD] for t in (first, second)})
    assert r.start("run-now")
    started(live, calls, first)
    assert r.extra_task(conn, "claude")[0]["id"] == second
    r._pick = lambda conn, busy: None  # the moment before the queue starts it
    settings.update(conn, {"parallel": 2})
    assert r.extra_task(conn, "claude") == (None, "queue-starts")


def test_a_wait_at_a_limit_is_the_agents_own(live, conn, make_task, task_plans):  # noqa: F811
    r = live.runner
    waits = make_task("waits")
    task_plans({waits: [shared_wait("window-limit")]})
    assert r.start("run-now")
    wait_for(lambda: r.waits_at_limit("claude"))
    assert not r.waits_at_limit("codex")
