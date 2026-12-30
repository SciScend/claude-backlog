"""Messages on the phone through ntfy (design section 8, "Messages on the phone")."""

import http.server
import json
import logging
import shutil
import threading
import time

import pytest

from claude_backlog import push, runner, settings, tasks
from claude_backlog.reached import Reached
from claude_backlog.runner import Runner
from claude_backlog.server import Service
from page import run_page
from test_runner import FakeInhibitor, run_queue
from test_server import NoUsage, client  # noqa: F401 (a fixture)

TITLE = "\u0417\u0430\u0434\u0430\u0447\u0430"  # a header could not carry it
TOPIC = "https://ntfy.example/secret-topic"


@pytest.fixture
def server():
    """A stand-in for ntfy: what it got, and what it answers."""
    got, answers = [], []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"]))
            got.append((self.path, json.loads(body)))
            code = answers.pop(0) if answers else 200
            self.send_response(code)
            if 300 <= code < 400:
                self.send_header("Location", "/elsewhere")
            self.end_headers()

        def log_message(self, *_):
            pass

    found = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=found.serve_forever, daemon=True).start()
    found.got, found.answers = got, answers
    found.url = f"http://127.0.0.1:{found.server_port}/secret-topic"
    yield found
    found.shutdown()
    found.server_close()


@pytest.fixture
def sent():
    return []


@pytest.fixture
def make_runner(sent, monkeypatch):
    monkeypatch.setattr(runner, "TELL_CHECK_SECONDS", 0)

    def make(deliver=None):
        def note(url, event, title, message, link=None):
            sent.append((event, title, message))
        pusher = push.Pusher(deliver or note, link=lambda: None, retries=())
        return Runner(inhibitor=FakeInhibitor(), notifier=lambda t, b: None, pusher=pusher)
    return make


def make_idle(sent):
    return Runner(inhibitor=FakeInhibitor(), notifier=lambda t, b: None, pusher=push.Pusher(
        lambda url, event, title, message, link=None: sent.append((event, title, message)),
        link=lambda: None, retries=()))


def on(conn, **more):
    settings.update(conn, {"push_url": TOPIC, "push_events": list(push.EVENTS), **more})


def run(r, sent):
    run_queue(r)
    r.pusher.join()
    return [event for event, *_ in sent]


@pytest.mark.parametrize("step, event, words", [
    ({"exit": 0, "summary": True}, "done", "Finished."),
    ({"exit": 1}, "attention", "Needs attention: nightshift failed (exit 1): see the log"),
    ({"exit": 3}, "waits", "Waits in the queue: the week is used up."),
])
def test_the_end_of_an_attempt(conn, plain_dir, plan, make_runner, sent, step, event,
                               words):
    on(conn)
    tasks.create(conn, "work", plain_dir, title="My task")
    plan(step)
    assert run(make_runner(), sent) == ["started", event, "stopped"]
    assert sent[1] == (event, "My task", words)


def test_a_question(conn, plain_dir, plan, make_runner, sent):
    on(conn)
    tasks.create(conn, "work", plain_dir, decision_mode="ask")
    plan({"exit": 0, "questions": [{"question": "Secret?", "answers": ["a", "b"],
                                    "recommended": 1, "why": "w"}]})
    assert run(make_runner(), sent) == ["started", "asked", "stopped"]
    assert "Secret" not in str(sent)


def test_a_task_that_could_not_be_prepared(conn, repo, make_runner, sent, monkeypatch):
    on(conn)
    tasks.create(conn, "work", repo)

    def fails(*_):
        raise OSError("disk full")
    monkeypatch.setattr(Runner, "_prepare", fails)
    assert run(make_runner(), sent) == ["attention", "stopped"]


def test_a_wait_and_its_end_are_told_once(conn, plain_dir, plan, make_runner, sent):
    on(conn)
    tasks.create(conn, "work", plain_dir)
    plan({"wait": {"reason": "5-hour", "seconds": 3.5}, "actions": [], "sleep": True,
          "sleep_seconds": 0.1, "exit": 0, "summary": True})
    assert run(make_runner(), sent)[:2] == ["started", "waits"]
    assert [e for e, *_ in sent].count("waits") == 1
    assert "Waits for the 5-hour reset. It goes on at about" in sent[1][2]


def test_goes_on_only_when_it_works_again(conn, tmp_path, make_runner, sent):
    on(conn)
    r = make_runner()
    log = tmp_path / "1.log"
    slot = {"log_path": str(log)}

    def event(name, **more):
        with log.with_suffix(".events.jsonl").open("a") as f:
            f.write(json.dumps({"time": time.time(), "event": name, **more}) + "\n")
        r._push_wait(conn, slot, "t-1", "Task")
        r.pusher.join()
        return [e for e, *_ in sent]

    soon = time.time() + 60
    assert event("wait", reason="usage-endpoint", until=soon) == []
    assert event("wait", reason="weekly", until=soon) == ["waits"]
    assert event("wait-end") == ["waits"]
    assert event("wait", reason="5-hour", until=soon) == ["waits"]
    assert event("wait-end") == ["waits"]
    assert event("session") == ["waits", "resumed"]
    assert event("wait", reason="5-hour", until=soon) == ["waits", "resumed", "waits"]


def test_the_next_attempt_goes_on(conn, plain_dir, plan, make_runner, sent):
    on(conn)
    task = tasks.create(conn, "work", plain_dir)
    plan({"exit": 7}, {"exit": 0, "summary": True})
    r = make_runner()
    assert r.start()
    deadline = time.time() + 20
    while tasks.get(conn, task["id"])["rest_until"] is None and time.time() < deadline:
        time.sleep(0.05)
    tasks.set_status(conn, task["id"], "queued", rest_until=None)
    r.wait(30)
    r.pusher.join()
    assert [e for e, *_ in sent] == ["started", "waits", "resumed", "done", "stopped"]
    assert "It goes on at about" in sent[1][2]


@pytest.mark.parametrize("change", [{"push_url": None}, {"push_events": []}])
def test_nothing_without_an_address_or_an_event(conn, plain_dir, plan, make_runner, sent,
                                                change):
    on(conn, **change)
    tasks.create(conn, "work", plain_dir)
    assert run(make_runner(), sent) == []


def test_only_the_chosen_events(conn, plain_dir, make_runner, sent):
    on(conn, push_events=["done"])
    tasks.create(conn, "work", plain_dir)
    assert run(make_runner(), sent) == ["done"]


def test_moves_by_hand_and_pause_are_not_told(conn, plain_dir, plan, make_runner, sent):
    on(conn)
    task = tasks.create(conn, "work", plain_dir)
    tasks.move(conn, task["id"], "hold")
    tasks.move(conn, task["id"], "queued")
    plan({"sleep": True, "sleep_seconds": 20})
    r = make_runner()
    assert r.start()
    deadline = time.time() + 20
    while not (r.slots.get(task["id"]) or {}).get("proc") and time.time() < deadline:
        time.sleep(0.05)
    r.pause(task["id"])
    r.wait(30)
    r.pusher.join()
    assert [e for e, *_ in sent] == ["started", "stopped"]


def test_a_slow_or_broken_server_does_not_hold_up_the_queue(conn, plain_dir, make_runner):
    on(conn)
    task = tasks.create(conn, "work", plain_dir)
    release = threading.Event()

    def stuck(*_):
        release.wait(30)
        raise RuntimeError("broken")
    r = make_runner(stuck)
    run_queue(r)  # ends while the first message still hangs
    assert not release.is_set() and tasks.get(conn, task["id"])["status"] == "done"
    release.set()
    r.pusher.join()


# --- what is kept for me is reached ----------------------------------------------------


@pytest.fixture
def reading(conn, sent):
    """Note one reading after another; gives the titles of the messages so far."""
    def send(conf, event, *said):
        if event in conf["push_events"]:
            sent.append((event, *said))
    settings.update(conn, {"push_events": ["window", "week"]})
    told = Reached(lambda: settings.get_all(conn), send)
    now = time.time()
    count = iter(range(1, 100))

    def read(window=None, week=None, ceiling=57.0, resets=0, agent="claude", at=None):
        at = now + (next(count) if at is None else at)
        told.note(agent, {
            "five_hour_pct": window, "five_hour_at": at, "five_hour_resets": now + resets,
            "weekly_pct": week, "weekly_at": at, "weekly_resets": now + 86400,
            "shares": {"ceiling": ceiling}})
        return [title for _, title, _ in sent]
    return read


def test_the_five_hours_are_told_once_in_each_window(reading, sent):
    assert reading(70) == reading(76.9) == []
    assert reading(77.2) == ["5 hours: 77% used"]
    assert sent[0][0] == "window"
    assert sent[0][2].startswith("The tasks stop at 77%; 20% is kept for you. It resets at")
    assert len(reading(76)) == len(reading(80)) == 1
    assert len(reading(90, at=-5)) == 1  # an old reading
    assert len(reading(3, resets=18000)) == 1
    assert len(reading(78, resets=18005)) == 2


def test_the_week_is_told_again_when_more_of_it_is_free(reading, sent):
    assert reading(week=50) == []
    assert reading(week=56) == ["Week: 56% used"] == reading(week=57)
    assert "stop at 56%; 43% is kept for you" in sent[0][2]
    assert len(reading(week=60, ceiling=71.0)) == 1
    assert reading(week=70, ceiling=71.0)[1:] == ["Week: 70% used"]


def test_what_was_over_it_or_a_line_that_moved_is_not_told(conn, reading):
    assert reading(90) == []  # the first reading
    assert reading(20, resets=18000) == reading(50, resets=18000) == []
    settings.update(conn, {"window_limit": 40})
    assert reading(51, resets=18000) == []


def test_nothing_kept_and_codex(conn, reading, sent):
    settings.update(conn, {"window_limit": 100})
    assert reading(99, 10, agent="codex") == []
    assert reading(100, 60, agent="codex") == [
        "5 hours (Codex): 100% used", "Week (Codex): 60% used"]
    assert "nothing is kept for you" in sent[0][2]


def test_it_is_told_before_the_tasks_stop(conn, reading, sent):
    settings.update(conn, {"push_events": None})
    assert reading(60, 45) == reading(66.9, 50.9) == []
    assert reading(67, 51) == ["5 hours: 67% used, the tasks stop at 77%",
                               "Week: 51% used, the tasks stop at 56%"]
    assert [event for event, *_ in sent] == ["window_near", "week_near"]
    assert sent[0][2].startswith("The tasks stop at 77%; 20% is kept for you. It")
    assert len(reading(76, 55)) == 2
    assert reading(77, 56)[2:] == ["5 hours: 77% used", "Week: 56% used"]


@pytest.mark.parametrize("events, told", [
    (None, "window"), (["window_near"], "window_near"), (["window"], "window")])
def test_one_message_when_a_reading_passes_both(conn, reading, sent, events, told):
    settings.update(conn, {"push_events": events})
    reading(50)
    reading(80)
    reading(85)
    assert [event for event, *_ in sent] == [told]


def test_how_near_is_a_setting(conn, reading):
    settings.update(conn, {"push_events": None, "window_near_points": 20,
                           "week_near_points": 2})
    assert reading(56, 53) == []
    assert reading(57, 53.9) == ["5 hours: 57% used, the tasks stop at 77%"]
    settings.update(conn, {"window_near_points": 5})  # a later point is told too
    assert reading(72, 54)[1:] == ["5 hours: 72% used, the tasks stop at 77%",
                                   "Week: 54% used, the tasks stop at 56%"]
    for wrong in (0, 51, "10"):
        with pytest.raises(ValueError, match="week_near_points"):
            settings.update(conn, {"week_near_points": wrong})


def test_a_line_that_rises_slowly_is_near_once(conn, reading):
    settings.update(conn, {"push_events": ["week_near"]})
    reading(week=50)
    assert len(reading(week=51)) == 1
    for step in range(1, 5):
        assert len(reading(week=51 + step / 2, ceiling=57 + step / 2)) == 1
    assert len(reading(week=65, ceiling=71)) == 2


def test_the_service_tells_it(backlog_home, conn, sent, monkeypatch):
    on(conn)
    service = Service(runner_=make_idle(sent), usage=NoUsage())
    monkeypatch.setattr("claude_backlog.server.Recorder.start", lambda self: None)
    monkeypatch.setattr("claude_backlog.history.ask_usage", lambda *_, **__: None)
    service.start_recorder()
    now = time.time()
    for pct in (50, 78):
        service.usage.value = {"five_hour_pct": pct, "five_hour_at": now + pct,
                               "five_hour_resets": now + 9000}
        service._recorder.ask = lambda *_, **__: None
        service._recorder.tick()
    service.runner.pusher.join()
    assert [event for event, *_ in sent] == ["window"]
    service.close()


# --- sending ------------------------------------------------------------------------


def test_what_is_sent(server):
    push.deliver(server.url + "?auth=abc", "asked", TITLE, "x" * 900,
                 "https://pc.example/#/board/1")
    path, body = server.got[0]
    assert path == "/?auth=abc"
    assert body["topic"] == "secret-topic" and body["title"] == TITLE
    assert len(body["message"]) == push.MAX_MESSAGE and body["priority"] == 4
    assert body["click"] == "https://pc.example/#/board/1"


@pytest.mark.parametrize("code, tries", [(503, 2), (403, 1), (301, 1)])
def test_tries_again_only_when_it_may_help(server, caplog, code, tries):
    server.answers.append(code)
    pusher = push.Pusher(link=lambda: None, retries=(0,))
    conf = {"push_url": server.url, "push_events": ["done"], "tailscale_login": ""}
    with caplog.at_level(logging.DEBUG):
        pusher.send(conf, "done", "T", "M")
        pusher.join()
    assert len(server.got) == tries
    assert "secret-topic" not in caplog.text
    assert bool(caplog.records) == (tries == 1)


def test_the_link_opens_the_task():
    seen = []
    pusher = push.Pusher(lambda *a: seen.append(a[-1]), link=lambda: "https://pc.example")
    for login in ("", "me@example.com"):
        pusher.send({"push_url": TOPIC, "push_events": ["done"], "tailscale_login": login},
                    "done", "T", "M", "t-1")
    pusher.join()
    assert seen == [None, "https://pc.example/#/board/t-1"]


# --- settings -----------------------------------------------------------------------


@pytest.mark.parametrize("url", ["ntfy.sh/topic", "ftp://ntfy.sh/topic", "https://ntfy.sh",
                                 "https://ntfy.sh/", "https://ntfy.sh/a/b", "file:///etc",
                                 "https://me:pw@ntfy.sh/topic", "https://ntfy.sh/a b",
                                 "https://ntfy.sh:x/topic", "https:///topic"])
def test_an_address_that_is_no_topic(conn, url):
    with pytest.raises(ValueError, match="ntfy address"):
        settings.update(conn, {"push_url": url})


def test_the_events_are_checked_and_can_be_none(conn):
    assert settings.get(conn, "push_events") == list(push.DEFAULT_EVENTS)
    with pytest.raises(ValueError, match="push_events"):
        settings.update(conn, {"push_events": ["nothing"]})
    assert settings.update(conn, {"push_events": ["usage", "done"]})["push_events"] == [
        "done", "usage"]
    assert settings.update(conn, {"push_events": []})["push_events"] == []


def test_the_test_button(client, server):  # noqa: F811
    assert client.post("/api/push/test", json={"url": server.url}).status_code == 200
    example = server.got[0][1]
    assert example["title"] == "Example task (a test)"
    assert example["message"].startswith("Waits for the 5-hour reset. It goes on at about")
    server.answers.append(403)
    refused = client.post("/api/push/test", json={"url": server.url})
    assert refused.status_code == 400 and "status 403" in refused.json()["error"]
    assert client.post("/api/push/test", json={"url": ""}).status_code == 400


def test_set_up_makes_a_name_that_nobody_can_guess(client, conn):  # noqa: F811
    assert client.get("/api/push").json() == {"topic": None, "link": None, "qr": None}
    first = client.post("/api/push/setup", json={}).json()
    url = settings.get(conn, "push_url")
    assert url == f"https://ntfy.sh/{first['topic']}" == push.clean_url(url)
    assert len(first["topic"]) == len("backlog-") + 24
    assert first["link"] == f"ntfy://ntfy.sh/{first['topic']}?display=claude-backlog"
    assert "<svg" in first["qr"] and client.get("/api/push").json() == first
    assert client.post("/api/push/setup", json={}).json()["topic"] != first["topic"]


def test_a_new_name_stays_on_my_own_server():
    url = push.new_url("http://ntfy.lan:8080/old?auth=abc")
    assert url.startswith("http://ntfy.lan:8080/backlog-") and url.endswith("?auth=abc")
    link = push.phone_link(url)
    assert link.endswith("?display=claude-backlog&secure=false") and "abc" not in link


@pytest.mark.skipif(not shutil.which("node"), reason="needs node")
def test_set_up_and_new_name_in_settings(client):  # noqa: F811
    board = {"state": client.get("/api/state").json(), "details": {}}
    assert run_page(board, """
let made = 0;
const info = () => ({ topic: `name-${made}`, link: `ntfy://s/name-${made}`, qr: "<svg/>" });
reply = async (method, path) => {
  if (path === "/api/push") return info();
  if (path !== "/api/push/setup") return undefined;
  made += 1;
  board.state = { ...board.state, settings_saved: ["push_url"],
    settings: { ...board.state.settings, push_url: `https://s/name-${made}` } };
  return info();
};
confirmIt = async () => true;
location.hash = "#/settings"; route(); await settle();
const form = $("#settings-form");
const seen = () => [$("#push-setup").hidden, $("#push-phone").hidden, $("#push-new").hidden,
  $("#push-test").hidden, $("#push-topic").textContent, form.push_url.value,
  $("#save-bar").hidden];
const out = [seen()];
await press("#push-make"); await settle(); out.push(seen());
await press("#push-new"); await settle(); out.push(seen());
return out;""") == [
        [False, True, True, True, "", "", True],
        [True, False, False, False, "name-1", "https://s/name-1", True],
        [True, False, False, False, "name-2", "https://s/name-2", True]]


@pytest.mark.skipif(not shutil.which("node"), reason="needs node")
def test_the_boxes_in_settings(client):  # noqa: F811
    board = {"state": client.get("/api/state").json(), "details": {}}
    boxes, sends, none, back = run_page(board, """
reply = async (method, path, data) => {
  if (method !== "PUT") return undefined;
  const own = Object.keys(data).filter((name) => data[name] != null);
  board.state = { ...board.state, settings: { ...board.state.settings, ...data },
    settings_saved: own };
  return { settings: board.state.settings };
};
const saves = () => sent.filter(([method]) => method === "PUT").map(([, , data]) => data);
location.hash = "#/settings"; route(); await settle();
const checked = () => pushBoxes().filter((b) => b.checked).map((b) => b.value);
const tick = (value, on) => {
  const box = pushBoxes().find((b) => b.value === value);
  box.checked = on;
  box.dispatchEvent(new Event("input", { bubbles: true }));
};
const first = checked();
tick("done", false);
const changes = settingsChanges();
for (const b of pushBoxes()) tick(b.value, false);
await saveSettings(); await settle();
const none = [saves(), checked(), settingsChanges()];
for (const event of first) tick(event, true);
return [first, changes, none, settingsChanges()];""")
    usual = list(push.DEFAULT_EVENTS)
    assert boxes == usual
    assert sends == {"push_events": usual[1:]}
    assert none == [[{"push_events": []}], [], {}]
    assert back == {"push_events": None}
