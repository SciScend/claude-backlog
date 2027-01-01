import asyncio
import hashlib
import json
import re
import sqlite3
import time

import pytest
from starlette.testclient import TestClient

from claude_backlog import db, paths, server, settings, tasks
from claude_backlog.runner import Runner
from claude_backlog.server import MAX_CHANGED_FILES, STATIC, Service, create_app, events
from claude_backlog.usage import UsageCache
from conftest import git

LOCAL = "http://127.0.0.1:8765"


class IdleRunner:
    version = 0

    class inhibitor:
        available = True

    def __init__(self):
        self.started = []
        self.stopped = []
        self.state = "idle"
        self.slots = {}
        self.tasks = []

    def status(self):
        return {"state": self.state, "trigger": None, "until": None, "started_at": None,
                "tasks": [dict(t) for t in self.tasks],
                "stop_mode": None,
                "last_stop": None, "inhibit": True}

    def start(self, trigger, until=None):
        self.started.append((trigger, until))
        return True

    def begin(self, trigger, until=None, go_on=False):
        return {"started": self.start(trigger, until), "running": True, "message": "ok"}

    def stop(self, now=False, cause="you"):
        self.stopped.append(now)
        return False

    def pause(self, task_id):
        self.paused = task_id
        return any(t["task_id"] == task_id for t in self.tasks)

    def resume(self, task_id):
        self.resumed = task_id
        return self.start("run-now")


class NoUsage:
    version = 0

    def get(self):
        return {"usage": {"weekly_pct": 20.0}, "error": None, "read_at": 0}

    def look(self):
        pass

    def expire(self):
        pass


@pytest.fixture
def client(backlog_home):
    service = Service(runner_=IdleRunner(), usage=NoUsage(), port=8765)
    app = create_app(service)
    with TestClient(app, base_url=LOCAL) as c:
        c.service = service
        yield c
    service.close()


def post(client, path, body=None, **headers):
    return client.post(path, json=body or {}, headers=headers)


def test_state(client):
    data = client.get("/api/state").json()
    assert data["tasks"] == []
    assert data["settings"]["keep"] is None
    assert "threshold" not in data["settings"]
    assert data["settings"]["prompt_template"].startswith("## Goal\n<")
    assert data["default_prompt_template"] == settings.PROMPT_TEMPLATE
    assert data["usage"]["usage"]["weekly_pct"] == 20.0


def test_usage_from_nightshift_has_both_reset_times(backlog_home):
    # The header counts down to both resets, so the 5-hour one must come through too.
    service = Service(runner_=IdleRunner(), port=8765)
    app = create_app(service)
    with TestClient(app, base_url=LOCAL) as c:
        usage = c.get("/api/state").json()["usage"]["usage"]
    service.close()
    assert usage["weekly_pct"] == 12.0
    assert usage["weekly_resets"] == 1792400400.0
    assert usage["five_hour_pct"] == 3.0
    assert usage["five_hour_resets"] == 1792243200.0

def test_codex_usage_only_where_codex_is_installed(backlog_home, monkeypatch):
    service = Service(runner_=IdleRunner(), port=8765)
    app = create_app(service)
    with TestClient(app, base_url=LOCAL) as c:
        assert c.get("/api/state").json()["codex_usage"] is None
    service.close()
    monkeypatch.setenv("FAKE_NS_CODEX", "1")
    from claude_backlog import usage
    usage._capabilities.cache_clear()
    service = Service(runner_=IdleRunner(), port=8765)
    app = create_app(service)
    with TestClient(app, base_url=LOCAL) as c:
        codex = c.get("/api/state").json()["codex_usage"]["usage"]
    service.close()
    assert codex["agent"] == "codex"
    assert codex["weekly_pct"] == 41.0 and codex["five_hour_pct"] is None


def test_a_task_can_be_given_an_agent(client, plain_dir):
    task = post(client, "/api/tasks", {"prompt": "do it", "project_dir": str(plain_dir),
                                       "agent": "codex"}).json()["task"]
    assert task["agent"] == "codex"
    changed = client.patch(f"/api/tasks/{task['id']}", json={"agent": "either"}).json()
    assert changed["task"]["agent"] == "either"


def test_index_and_static(client):
    page = client.get("/").text
    assert "<strong>claude-backlog</strong>" in page
    assert client.get("/static/main.js").status_code == 200
    # Everything comes from here: the board asks no other server for anything.
    for file in STATIC.iterdir():
        if file.suffix in {".html", ".css", ".js"}:
            asked = r"""(?:url\(|src=|href=|import |fetch\()["'` ]*(?:https?:)?//"""
            assert not re.findall(asked, file.read_text(encoding="utf-8")), file.name


def test_index_links_versioned_static_files(client):
    # A browser that cached the old scripts or style sheets must load the new ones.
    page = client.get("/")
    assert page.headers["cache-control"] == "no-store"
    names = [f.name for pattern in ("*.js", "*.css") for f in STATIC.glob(pattern)]
    assert {"core.js", "main.js", "style.css"} <= set(names)
    for name in names:
        digest = hashlib.sha256((STATIC / name).read_bytes()).hexdigest()[:12]
        assert f'"/static/{name}?v={digest}"' in page.text
        assert client.get(f"/static/{name}?v={digest}").status_code == 200


def test_create_move_and_act(client, plain_dir):
    r = post(client, "/api/tasks", {"prompt": "Do it", "project_dir": str(plain_dir)})
    assert r.status_code == 200, r.text
    task_id = r.json()["task"]["id"]
    r = post(client, "/api/tasks", {"prompt": "Other", "project_dir": str(plain_dir)})
    other = r.json()["task"]["id"]
    r = post(client, f"/api/tasks/{other}/action", {"action": "run-next"})
    assert r.status_code == 200
    queue = [t["id"] for t in client.get("/api/state").json()["tasks"]]
    assert queue[0] == other
    r = post(client, f"/api/tasks/{task_id}/move", {"status": "hold"})
    assert r.json()["task"]["status"] == "hold"
    r = client.patch(f"/api/tasks/{task_id}", json={"title": "Renamed"})
    assert r.json()["task"]["title"] == "Renamed"
    detail = client.get(f"/api/tasks/{task_id}").json()
    assert detail["task"]["title"] == "Renamed"
    assert detail["runs"] == []
    r = post(client, f"/api/tasks/{task_id}/action", {"action": "delete"})
    assert r.status_code == 200
    assert client.get(f"/api/tasks/{task_id}").status_code == 404


def test_delete_removes_the_folder_of_the_task(client, plain_dir, backlog_home):
    made = [post(client, "/api/tasks", {"prompt": "x", "project_dir": str(plain_dir)}
                 ).json()["task"]["id"] for _ in range(3)]
    for task_id in made[:2]:
        folder = backlog_home / "tasks" / task_id
        (folder / "logs").mkdir(parents=True)
        for name in ("prompt.md", "SUMMARY.md", "logs/1.log"):
            (folder / name).write_text("x")
    for task_id in (made[0], made[2]):  # the last one has no folder
        r = post(client, f"/api/tasks/{task_id}/action", {"action": "delete"})
        assert r.json() == {"deleted": task_id}
    assert [f.name for f in (backlog_home / "tasks").iterdir()] == [made[1]]
    post(client, f"/api/tasks/{made[1]}/action", {"action": "archive"})
    assert (backlog_home / "tasks" / made[1] / "SUMMARY.md").exists(), "Archive keeps it"


def test_delete_says_when_the_folder_stays(client, plain_dir, monkeypatch):
    task = post(client, "/api/tasks", {"prompt": "x", "project_dir": str(plain_dir)})
    task_id = task.json()["task"]["id"]
    paths.task_dir(task_id).mkdir(parents=True)

    def refuse(folder):
        raise PermissionError(13, "Permission denied", str(folder))

    monkeypatch.setattr("claude_backlog.server.shutil.rmtree", refuse)
    r = post(client, f"/api/tasks/{task_id}/action", {"action": "delete"})
    assert r.status_code == 400
    assert str(paths.task_dir(task_id)) in r.json()["error"]
    assert client.get("/api/state").json()["tasks"] == []


def test_the_board_does_not_carry_the_texts_of_the_tasks(client, conn, plain_dir):
    made = [tasks.create(conn, "the long prompt", plain_dir, title="t",
                         description="my words") for _ in range(2)]
    tasks.archive(conn, made[1]["id"])
    for path in ("/api/state", "/api/archived"):
        answer = client.get(path)
        [card] = answer.json()["tasks"]
        assert not {"prompt", "description"} & set(card) and "questions" in card
        assert "the long prompt" not in answer.text and "my words" not in answer.text
        found = client.get(f"/api/tasks/{card['id']}").json()["task"]
        assert (found["prompt"], found["description"]) == ("the long prompt", "my words")


def test_errors_are_json(client):
    r = post(client, "/api/tasks", {"prompt": "x", "project_dir": "/no/such"})
    assert r.status_code == 400
    assert "does not exist" in r.json()["error"]
    r = client.put("/api/settings", json={"keep": 500})
    assert r.status_code == 400


def test_summary_is_rendered_without_html(client, plain_dir, backlog_home):
    task = post(client, "/api/tasks", {"prompt": "x", "project_dir": str(plain_dir)}).json()
    task_id = task["task"]["id"]
    folder = backlog_home / "tasks" / task_id
    folder.mkdir(parents=True)
    (folder / "SUMMARY.md").write_text("# Done\n\n<script>alert(1)</script>\n\n"
                                       "## Decisions for me\n\n- a\n")
    conn = client.service.conn()
    tasks.set_status(conn, task_id, "done", attempts=1, finished_at=5.0)
    detail = client.get(f"/api/tasks/{task_id}").json()
    assert "<h1>Done</h1>" in detail["summary_html"]
    assert "<script>" not in detail["summary_html"]
    card = next(t for t in client.get("/api/state").json()["tasks"] if t["id"] == task_id)
    assert card["decisions"] == 1
    assert card["new"]


def test_run_and_stop(client):
    assert post(client, "/api/run", {"until": "07:30"}).status_code == 200
    trigger, until = client.service.runner.started[0]
    assert trigger == "run-now" and until
    assert post(client, "/api/run", {"until": "7.30"}).status_code == 400
    post(client, "/api/stop", {"now": True})
    assert client.service.runner.stopped == [True]


def test_settings(client):
    r = client.put("/api/settings", json={"keep": 65, "away_minutes": 10})
    assert r.json()["settings"]["keep"] == 65.0


def test_only_values_of_my_own_are_stored(client, monkeypatch):
    def state():
        return client.get("/api/state").json()

    def put(**changes):
        return client.put("/api/settings", json=changes)

    assert state()["settings_saved"] == []
    put(budget=15, parallel=2, keep=40)
    assert state()["settings_saved"] == ["budget", "keep", "keep_since", "parallel"]
    assert put(budget=None, keep=None).json()["settings"]["budget"] == 25
    assert state()["settings_saved"] == ["parallel"]
    # A new version with another default reaches the board.
    monkeypatch.setitem(settings.DEFAULTS, "budget", 40.0)
    assert state()["settings"]["budget"] == state()["setting_defaults"]["budget"] == 40
    # Nothing is changed when one of the values is wrong.
    assert put(parallel=None, budget=0).status_code == 400
    assert state()["settings"]["parallel"] == 2
    assert put(nothing=None).status_code == put(keep_since=None).status_code == 400


def test_the_default_template_is_never_stored(client):
    def put(text):
        r = client.put("/api/settings", json={"prompt_template": text})
        return r.json()["settings"]["prompt_template"]

    assert put("My own") == "My own"
    assert put(settings.PROMPT_TEMPLATE + "\n") == settings.PROMPT_TEMPLATE
    assert client.get("/api/state").json()["settings_saved"] == []
    assert put("") == "", "no template"


def test_saved_defaults_are_removed_once(tmp_path):
    old = sqlite3.connect(tmp_path / "old.db", isolation_level=None)
    for version in range(1, 26):
        step = db.MIGRATIONS[version]
        step(old) if callable(step) else old.executescript(step)
    old.execute("UPDATE meta SET schema_version = 25")
    old.executemany("INSERT INTO settings VALUES (?, ?)", [
        ("budget", "15.0"), ("week_margin", "1.0"), ("resume_session", "true"),
        ("keep", "null"), ("prompt_template", json.dumps(settings.PROMPT_TEMPLATE.strip())),
        ("window_budget", "0.0")])
    old.close()
    conn = db.connect(tmp_path / "old.db")
    left = {row["key"] for row in conn.execute("SELECT key FROM settings")}
    conn.close()
    assert left == {"budget", "window_budget"}


def test_an_open_page_of_before_still_sends_never_above_for_the_week(client):
    """The weekly "never above" and the permanent share are gone: what an old page
    sends has no effect, and the rest of what it sends is saved."""
    r = client.put("/api/settings", json={"threshold": 60, "codex_threshold": 70,
                                          "reserve": 30,
                                          "away_minutes": 10})
    assert r.status_code == 200
    assert r.json()["settings"]["away_minutes"] == 10
    assert client.put("/api/settings", json={"threshold": "x"}).status_code == 200
    assert client.put("/api/settings", json={"reserve": None}).status_code == 200
    conf = client.get("/api/state").json()["settings"]
    assert not {"threshold", "codex_threshold", "reserve"} & set(conf)
    assert (conf["keep"], conf["codex_reserve"]) == (None, 50), "not turned into it"
    saved = client.service.conn().execute("SELECT key FROM settings").fetchall()
    assert [row["key"] for row in saved] == ["away_minutes"]


def test_the_usage_is_read_for_the_whole_week_and_again_for_a_new_share(client,
                                                                        monkeypatch):
    client.service.conn().executemany("INSERT INTO settings VALUES (?, '60.0')",
                                      [("threshold",), ("codex_threshold",)])
    assert client.service._share_args() == ["-t", "100", "--keep", "auto"]
    assert client.service._codex_share_args() == ["--agent", "codex", "-t", "100",
                                                  "--reserve", "50"]
    read = []
    cache = UsageCache(extra_args=client.service._share_args)
    monkeypatch.setattr(cache, "_read", lambda: (
        read.append(cache.extra_args()), setattr(cache, "read_at", time.time())))
    client.service.usage = cache
    client.get("/api/state")
    client.put("/api/settings", json={"budget": 20})
    client.get("/api/state")
    assert len(read) == 1
    client.put("/api/settings", json={"keep": 20})
    client.get("/api/state")
    assert [args[:5] for args in read[1:]] == [["-t", "100", "--keep", "20",
                                                "--keep-since"]]
    client.put("/api/settings", json={"keep": None})  # "Back to automatic"
    client.get("/api/state")
    assert read[2:] == [["-t", "100", "--keep", "auto"]]


@pytest.mark.parametrize("agent", ["claude", "codex"])
def test_what_a_running_task_has_read_reaches_an_open_page(client, tmp_path, monkeypatch,
                                                           agent):
    monkeypatch.setenv("FAKE_NS_CODEX", "1")
    monkeypatch.setattr(UsageCache, "LOOK_EVERY", 0)
    service = client.service
    service.usage = UsageCache(extra_args=service._share_args)
    key = "usage" if agent == "claude" else "codex_usage"
    calls = tmp_path / "usage-calls.jsonl"

    def reading(weekly):
        at = time.time()
        (tmp_path / "usage.json").write_text(json.dumps({"never": {
            "weekly_pct": weekly, "weekly_at": at, "weekly_resets": at + 86400}}))
        return at

    class Request:
        app = type("App", (), {"state": type("State", (), {"service": service})})

        async def is_disconnected(self):
            return False

    async def listen():
        stream = (await events(Request())).body_iterator
        await stream.__anext__()
        reading(50.0)
        waiting = asyncio.ensure_future(stream.__anext__())
        done, _ = await asyncio.wait({waiting}, timeout=1.5)
        assert not done and not calls.exists(), "no task runs: no look"
        service.runner.slots = {"t": {"agent": agent, "started_at": time.time()}}
        await asyncio.wait_for(waiting, 10)
        at = reading(60.0)
        await asyncio.wait_for(stream.__anext__(), 10)
        await stream.aclose()
        return at

    client.get("/api/state")
    at = asyncio.run(listen())
    state = client.get("/api/state").json()[key]
    assert (state["usage"]["weekly_pct"], state["value_at"]) == (60.0, at)
    asked = [json.loads(line) for line in calls.read_text().splitlines()]
    assert all(args[-2:] == ["--usage-request", "never"] for args in asked)
    assert all(("codex" in args) == (agent == "codex") for args in asked)


class Reading:
    """Usage of which nightshift says by which rule a part of the week is kept."""

    def __init__(self, mode, read_at, error=None):
        self.answer = {"usage": {"weekly_pct": 1.0, "shares": {"mode": mode}},
                       "error": error, "read_at": read_at}

    def get(self):
        return self.answer

    def expire(self):
        pass


def test_a_value_set_by_hand_ends_with_the_week(client, plain_dir):
    """nightshift says that automatic holds again: the board drops the value, also
    for the running tasks."""
    from claude_backlog import paths
    conn = client.service.conn()
    t = tasks.create(conn, "x", plain_dir)
    tasks.set_status(conn, t["id"], "running")
    client.put("/api/settings", json={"keep": 30})
    now = time.time()

    def keep_with(*reading, **more):
        client.service.usage = Reading(*reading, **more)
        return client.get("/api/state").json()["settings"]["keep"]

    assert keep_with("manual", now + 60) == 30
    assert keep_with("auto", now - 60) == 30, "read before the value was set"
    assert keep_with("auto", now + 60, error="x") == 30, "the reading is an old one"
    assert keep_with("auto", now + 60) is None
    limits = json.loads((paths.task_dir(t["id"]) / "limits.json").read_text())
    assert limits["keep"] == "auto"
    revision = client.get("/api/state").json()["revision"]
    assert client.get("/api/state").json()["revision"] == revision, "nothing to write"


def test_guard_refuses_other_hosts(client):
    r = client.get("/api/state", headers={"Host": "evil.example"})
    assert r.status_code == 403


def test_guard_refuses_cross_site_writes(client):
    r = post(client, "/api/run", {}, Origin="http://evil.example")
    assert r.status_code == 403
    r = client.post("/api/run", content=b"until=", headers={
        "Content-Type": "application/x-www-form-urlencoded"})
    assert r.status_code == 403
    r = post(client, "/api/run", {}, Origin=LOCAL)
    assert r.status_code == 200


def test_phone_port_refuses_a_host_that_is_not_a_tailscale_name(backlog_home):
    """A web page whose name is made to point to this computer (DNS rebinding) can
    send any header, so the login alone does not keep it out."""
    service = Service(runner_=IdleRunner(), usage=NoUsage(), port=8765)
    settings.update(service.conn(), {"tailscale_login": "me@example.com"})
    login = {"Tailscale-User-Login": "me@example.com"}
    with TestClient(create_app(service), base_url="http://evil.example:8766") as c:
        for path in ("/", "/api/state", "/static/core.js"):
            r = c.get(path, headers=login)
            assert r.status_code == 403
        assert ".ts.net" in r.text and "Settings" in r.text, "it says what to do"
        assert c.get("/api/state").text == r.text, "nothing about the login"
        for host in ("127.0.0.1:8766", "localhost:8766", "ts.net", "evilts.net",
                     "box.tailnet.ts.net.evil.example", "evil.example:.ts.net", ""):
            r = c.get("/api/state", headers={**login, "Host": host})
            assert r.status_code == 403, host
        for host in ("box.tailnet.ts.net", "Box.Tailnet.ts.net", "box.tailnet.ts.net:8443"):
            r = c.get("/api/state", headers={**login, "Host": host})
            assert r.status_code == 200, host
    service.close()


def test_phone_port_needs_the_right_tailscale_login(backlog_home):
    # The phone port is the board port + 1; make it 443 to match the test URL.
    service = Service(runner_=IdleRunner(), usage=NoUsage(), port=442)
    app = create_app(service)
    with TestClient(app, base_url="https://box.tailnet.ts.net") as c:
        assert c.get("/api/state").status_code == 403  # no login configured
        settings.update(service.conn(), {"tailscale_login": "me@example.com"})
        assert c.get("/api/state").status_code == 403  # no header
        r = c.get("/api/state", headers={"Tailscale-User-Login": "someone@else.com"})
        assert r.status_code == 403
        r = c.get("/api/state", headers={"Tailscale-User-Login": "me@example.com"})
        assert r.status_code == 200
        r = c.post("/api/run", json={}, headers={"Tailscale-User-Login": "me@example.com",
                                                 "Origin": "https://box.tailnet.ts.net"})
        assert r.status_code == 200
        r = c.post("/api/run", json={}, headers={"Tailscale-User-Login": "me@example.com",
                                                 "Origin": "https://evil.example"})
        assert r.status_code == 403
    service.close()


def test_project_info(client, repo, plain_dir):
    info = client.get("/api/project-info", params={"path": str(repo)}).json()
    assert info == {"exists": True, "git": True, "root": str(repo), "branch": "main",
                    "base": "main", "branches": ["main"], "dirty": False,
                    "claude": {"model": None, "efforts": {}}}
    info = client.get("/api/project-info", params={"path": str(plain_dir)}).json()
    assert info["git"] is False
    assert client.get("/api/project-info", params={"path": "/no/such"}).json() == {
        "exists": False}


def test_project_changes(client, repo):
    changes = client.get("/api/project-changes", params={"path": str(repo)}).json()
    assert changes == {"root": str(repo), "branch": "main", "files": [], "total": 0}
    (repo / "README.md").write_text("changed\n")
    (repo / "new file.txt").write_text("new\n")
    changes = client.get("/api/project-changes", params={"path": str(repo)}).json()
    assert changes["files"] == [{"status": " M", "path": "README.md"},
                                {"status": "??", "path": "new file.txt"}]
    assert changes["total"] == 2
    for i in range(MAX_CHANGED_FILES + 5):
        (repo / f"extra-{i:02}.txt").write_text("x\n")
    changes = client.get("/api/project-changes", params={"path": str(repo)}).json()
    assert len(changes["files"]) == MAX_CHANGED_FILES
    assert changes["total"] == MAX_CHANGED_FILES + 7


def test_project_changes_needs_a_repository(client, plain_dir):
    r = client.get("/api/project-changes", params={"path": str(plain_dir)})
    assert r.status_code == 400
    assert "not a git repository" in r.json()["error"]


def test_commit_now(client, repo):
    (repo / ".gitignore").write_text("secret.txt\n")
    (repo / "secret.txt").write_text("do not commit\n")
    (repo / "README.md").write_text("changed\n")
    (repo / "notes.md").write_text("new\n")
    r = post(client, "/api/project-commit",
             {"path": str(repo), "message": "Save my work before the task"})
    assert r.status_code == 200, r.text
    assert r.json()["branch"] == "main"
    assert r.json()["commit"] == git(repo, "rev-parse", "--short", "HEAD")
    assert git(repo, "status", "--porcelain") == ""
    assert git(repo, "log", "-1", "--format=%s") == "Save my work before the task"
    assert git(repo, "ls-files") == ".gitignore\nREADME.md\nnotes.md"
    assert (repo / "secret.txt").exists()
    info = client.get("/api/project-info", params={"path": str(repo)}).json()
    assert info["dirty"] is False


def test_commit_now_refuses(client, repo, plain_dir):
    (repo / "README.md").write_text("changed\n")
    for message in ("", "   "):
        r = post(client, "/api/project-commit", {"path": str(repo), "message": message})
        assert r.status_code == 400
        assert "commit message" in r.json()["error"]
    r = post(client, "/api/project-commit", {"path": str(plain_dir), "message": "Save"})
    assert r.status_code == 400
    assert "not a git repository" in r.json()["error"]
    assert git(repo, "log", "-1", "--format=%s") == "first"
    git(repo, "checkout", "-q", "--", "README.md")
    r = post(client, "/api/project-commit", {"path": str(repo), "message": "Save"})
    assert r.status_code == 409
    assert "nothing to commit" in r.json()["error"]


def test_commit_now_refuses_a_detached_head(client, repo):
    git(repo, "checkout", "-q", "--detach")
    (repo / "README.md").write_text("changed\n")
    r = post(client, "/api/project-commit", {"path": str(repo), "message": "Save"})
    assert r.status_code == 409
    assert "detached HEAD" in r.json()["error"]
    assert git(repo, "status", "--porcelain") == "M README.md"


def test_commit_now_needs_a_git_identity(client, tmp_path, monkeypatch):
    empty = tmp_path / "empty-gitconfig"
    empty.write_text("")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(empty))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    for name in ("GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_NAME",
                 "GIT_COMMITTER_EMAIL", "EMAIL"):
        monkeypatch.delenv(name, raising=False)
    path = tmp_path / "anonymous"
    path.mkdir()
    git(path, "init", "-q", "-b", "main")
    (path / "a.txt").write_text("a\n")
    git(path, "add", ".")
    git(path, "-c", "user.name=Setup", "-c", "user.email=setup@example.com",
        "commit", "-q", "-m", "first")
    (path / "a.txt").write_text("changed\n")
    r = post(client, "/api/project-commit", {"path": str(path), "message": "Save"})
    assert r.status_code == 409
    error = r.json()["error"]
    assert "does not know who you are" in error
    assert "git config --global user.email" in error
    assert git(path, "log", "-1", "--format=%s") == "first"
    assert git(path, "status", "--porcelain") == "M a.txt"


def test_commit_now_runs_the_hooks(client, repo):
    hook = repo / ".git" / "hooks" / "pre-commit"
    hook.write_text("#!/bin/sh\necho 'lint failed: README.md is too short' >&2\nexit 1\n")
    hook.chmod(0o755)
    (repo / "README.md").write_text("changed\n")
    (repo / "notes.md").write_text("new\n")
    r = post(client, "/api/project-commit", {"path": str(repo), "message": "Save"})
    assert r.status_code == 409
    error = r.json()["error"]
    assert "still uncommitted" in error
    assert "lint failed: README.md is too short" in error
    assert git(repo, "log", "-1", "--format=%s") == "first"
    # Nothing is left staged either: the index is as it was.
    assert git(repo, "status", "--porcelain") == "M README.md\n?? notes.md"


def test_projects_and_folders(client, tmp_path):
    root = tmp_path / "work"
    for name in ("app/.git", "lib", "group/site", "group/notes", "plain/sub", ".hidden/x"):
        (root / name).mkdir(parents=True)
    (root / "lib" / "pyproject.toml").write_text("")
    (root / "group" / "site" / "package.json").write_text("")
    client.put("/api/settings", json={"project_roots": [str(root)]})
    data = client.get("/api/projects").json()
    assert data["folders"] == [str(root / "app"), str(root / "group" / "site"),
                               str(root / "lib")]
    data = client.get("/api/folders", params={"path": str(root)}).json()
    assert data["folders"] == [
        {"path": str(root / "app"), "project": True},
        {"path": str(root / "group"), "project": False},
        {"path": str(root / "lib"), "project": True},
        {"path": str(root / "plain"), "project": False},
    ]
    assert client.get("/api/folders", params={"path": "/no/such"}).json()["folders"] == []


def test_projects_through_a_symlink_listed_once(client, tmp_path):
    import os

    real = tmp_path / "data" / "projects"
    for name in ("app", "other"):
        (real / name).mkdir(parents=True)
        (real / name / "pyproject.toml").write_text("")
    link = tmp_path / "projects"
    link.symlink_to(real, target_is_directory=True)
    real = real.resolve()

    def listed():
        data = client.get("/api/projects").json()
        return data["recent"] + data["folders"]

    def assert_once(paths):
        reals = [os.path.realpath(p) for p in paths]
        assert sorted(reals) == sorted(set(reals)), paths
        assert set(reals) == {str(real / "app"), str(real / "other")}

    client.put("/api/settings", json={"project_roots": [str(link)]})
    r = post(client, "/api/tasks", {"prompt": "Do it", "project_dir": str(link / "app")})
    assert r.status_code == 200, r.text
    data = client.get("/api/projects").json()
    assert data["recent"] == [str(real / "app")]
    assert data["folders"] == [str(link / "other")]
    assert_once(listed())
    # Two roots that are the same real folder count as one.
    roots = [str(link), str(real), str(tmp_path)]
    client.put("/api/settings", json={"project_roots": roots})
    assert_once(listed())


# --- the prompt drafted in the background ----------------------------------------


@pytest.fixture
def fake_claude(monkeypatch, tmp_path):
    """The fake claude, held back until release() is called."""
    import sys
    from pathlib import Path

    fake = Path(__file__).with_name("fake_claude.py")
    gate = tmp_path / "release-claude"
    monkeypatch.setenv("CLAUDE_BACKLOG_CLAUDE", f"{sys.executable} {fake}")
    monkeypatch.setenv("FAKE_CLAUDE_WAIT", str(gate))
    return lambda: gate.write_text("")


def drafted(client, task_id):
    client.service.wait_drafts()
    return client.get(f"/api/tasks/{task_id}").json()["task"]


def test_a_task_is_drafted_in_the_background(client, repo, fake_claude):
    r = post(client, "/api/tasks", {"description": "Make the imports fast\nwith a cache",
                                    "project_dir": str(repo), "priority": "high"})
    assert r.status_code == 200, r.text
    task = r.json()["task"]
    assert task["status"] == "drafting"
    assert task["draft_target"] == "queued"
    assert task["title"] == "Make the imports fast"
    assert task["prompt"] == ""
    conn = client.service.conn()
    assert tasks.next_queued(conn) is None
    cards = client.get("/api/state").json()["tasks"]
    card = next(t for t in cards if t["id"] == task["id"])
    assert card["status"] == "drafting"
    # Nothing can start it or overwrite the draft meanwhile.
    r = post(client, f"/api/tasks/{task['id']}/action", {"action": "run-next"})
    assert r.status_code == 400 and "still writing" in r.json()["error"]
    r = post(client, f"/api/tasks/{task['id']}/move", {"status": "queued"})
    assert r.status_code == 400
    r = client.patch(f"/api/tasks/{task['id']}", json={"prompt": "mine"})
    assert r.status_code == 400
    fake_claude()
    task = drafted(client, task["id"])
    assert task["status"] == "queued"
    assert task["priority"] == 1
    assert task["prompt"] == f"## Goal\nDone in {repo}."
    assert task["title"] == "Speed up imports"
    assert task["questions"][0] == {"question": "Keep the old format?",
                                    "assumption": "Yes, it stays.", "blocking": False,
                                    "answer": ""}
    assert task["draft_error"] is None
    assert tasks.next_queued(conn)["id"] == task["id"]
    # The model is that of the answer, not the alias of the setting.
    detail = client.get(f"/api/tasks/{task['id']}").json()
    assert detail["written"] == "Written by Sonnet 5.6, low effort"


def test_a_draft_goes_where_the_form_said(client, repo, fake_claude):
    fake_claude()
    r = post(client, "/api/tasks", {"description": "Tidy up", "project_dir": str(repo),
                                    "status": "hold"})
    assert drafted(client, r.json()["task"]["id"])["status"] == "hold"


def test_a_blocking_question_holds_the_task(client, repo, fake_claude, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "blocking")
    fake_claude()
    task_id = post(client, "/api/tasks", {"description": "Store the tasks",
                                          "project_dir": str(repo)}).json()["task"]["id"]
    task = drafted(client, task_id)
    assert task["status"] == "hold"
    assert task["blocking"] == 1
    r = post(client, f"/api/tasks/{task_id}/action", {"action": "queue"})
    assert r.status_code == 400 and "questions" in r.json()["error"]
    r = post(client, f"/api/tasks/{task_id}/answers", {"answers": {"0": "PostgreSQL"}})
    assert r.status_code == 200, r.text
    assert tasks.open_blocking(r.json()["task"]) == []
    assert "- Which database?\n  Answer: PostgreSQL" in r.json()["task"]["prompt"]
    r = post(client, f"/api/tasks/{task_id}/action", {"action": "queue"})
    assert r.status_code == 200
    assert tasks.next_queued(client.service.conn())["id"] == task_id


def test_a_failed_draft_holds_the_task_with_the_error(client, repo, fake_claude,
                                                      monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "error")
    fake_claude()
    task_id = post(client, "/api/tasks", {"description": "Do it",
                                          "project_dir": str(repo)}).json()["task"]["id"]
    task = drafted(client, task_id)
    assert task["status"] == "hold"
    assert task["draft_error"] == "Claude failed: usage limit"
    r = post(client, f"/api/tasks/{task_id}/action", {"action": "queue"})
    assert r.status_code == 400 and "no prompt" in r.json()["error"]
    # Retry the draft.
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "ok")
    r = post(client, f"/api/tasks/{task_id}/action", {"action": "redraft"})
    assert r.status_code == 200, r.text
    assert r.json()["task"]["status"] == "drafting"
    task = drafted(client, task_id)
    assert task["status"] == "queued"
    assert task["draft_error"] is None
    r = post(client, f"/api/tasks/{task_id}/action", {"action": "redraft"})
    assert r.status_code == 400


def test_a_draft_stopped_by_a_usage_limit_is_retried_by_itself(client, repo,
                                                               fake_claude, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "limit")
    fake_claude()
    task_id = post(client, "/api/tasks", {"description": "Do it",
                                          "project_dir": str(repo)}).json()["task"]["id"]
    task = drafted(client, task_id)
    assert task["status"] == "hold"
    assert task["draft_error"] == "Claude failed: You've hit your session limit"
    assert task["draft_retry_at"] > time.time() + 60
    # Not before the reset.
    assert client.service.retry_drafts() == []
    conn = client.service.conn()
    assert tasks.due_drafts(conn, task["draft_retry_at"]) == [task_id]
    conn.execute("UPDATE tasks SET draft_retry_at = 1 WHERE id = ?", (task_id,))
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "ok")
    assert client.service.retry_drafts() == [task_id]
    task = drafted(client, task_id)
    assert task["status"] == "queued"
    assert task["draft_error"] is None and task["draft_retry_at"] is None
    assert client.service.retry_drafts() == []


def test_a_draft_written_by_hand_is_not_retried(client, repo, fake_claude, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "limit")
    fake_claude()
    task_id = post(client, "/api/tasks", {"description": "Do it",
                                          "project_dir": str(repo)}).json()["task"]["id"]
    drafted(client, task_id)
    r = client.patch(f"/api/tasks/{task_id}", json={"prompt": "## Goal\nDo it by hand."})
    assert r.json()["task"]["draft_retry_at"] is None
    assert tasks.due_drafts(client.service.conn(), time.time() + 86400) == []


def test_a_failed_draft_can_be_written_by_hand(client, repo, fake_claude, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "garbage")
    fake_claude()
    task_id = post(client, "/api/tasks", {"description": "Do it",
                                          "project_dir": str(repo)}).json()["task"]["id"]
    assert drafted(client, task_id)["draft_error"] == "Claude failed: something went wrong"
    r = client.patch(f"/api/tasks/{task_id}", json={"prompt": "## Goal\nDo it by hand."})
    assert r.json()["task"]["draft_error"] is None
    r = post(client, f"/api/tasks/{task_id}/action", {"action": "queue"})
    assert r.json()["task"]["status"] == "queued"


def test_answers_go_into_the_prompt(client, repo, fake_claude):
    fake_claude()
    task_id = post(client, "/api/tasks", {"description": "Make imports fast",
                                          "project_dir": str(repo)}).json()["task"]["id"]
    drafted(client, task_id)
    r = post(client, f"/api/tasks/{task_id}/answers", {"answers": {"0": "No, drop it.",
                                                                   "2": "Yes"}})
    assert r.status_code == 200, r.text
    task = r.json()["task"]
    assert task["questions"][0]["answer"] == "No, drop it."
    assert task["prompt"] == (
        f"## Goal\nDone in {repo}.\n\n"
        "## Answers from the user\n\n"
        "These answers replace what the prompt above assumes about the same questions.\n\n"
        "- Keep the old format?\n  Answer: No, drop it.\n"
        "- Q3\n  Answer: Yes")
    # Answering again rewrites the section; clearing every answer removes it.
    r = post(client, f"/api/tasks/{task_id}/answers", {"answers": {"2": ""}})
    prompt = r.json()["task"]["prompt"]
    assert prompt.count("## Answers from the user") == 1
    assert "Q3" not in prompt and "No, drop it." in prompt
    r = post(client, f"/api/tasks/{task_id}/answers", {"answers": {"0": ""}})
    assert r.json()["task"]["prompt"] == f"## Goal\nDone in {repo}."
    r = post(client, f"/api/tasks/{task_id}/answers", {"answers": {"9": "x"}})
    assert r.status_code == 400


def test_saving_accepts_the_assumptions_left_as_they_are(client, repo, fake_claude):
    fake_claude()
    task_id = post(client, "/api/tasks", {"description": "Make imports fast",
                                          "project_dir": str(repo)}).json()["task"]["id"]
    before = drafted(client, task_id)
    url = f"/api/tasks/{task_id}/answers"
    task = post(client, url, {"answers": {}}).json()["task"]
    assert all(q["accepted"] for q in task["questions"])
    assert task["prompt"] == before["prompt"]
    # It can still be answered, and then it is not the assumption that counts.
    task = post(client, url, {"answers": {"0": "No"}}).json()["task"]
    assert [q["accepted"] for q in task["questions"][:2]] == [False, True]
    assert "Answer: No" in task["prompt"]


def test_saving_does_not_accept_a_blocking_question(client, repo, fake_claude, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "blocking")
    fake_claude()
    task_id = post(client, "/api/tasks", {"description": "Make imports fast",
                                          "project_dir": str(repo)}).json()["task"]["id"]
    drafted(client, task_id)
    task = post(client, f"/api/tasks/{task_id}/answers", {"answers": {}}).json()["task"]
    assert len(tasks.open_blocking(task)) == 1
    assert not any(q["accepted"] for q in task["questions"] if q["blocking"])


def test_drafts_left_over_are_resumed(client, repo, fake_claude):
    conn = client.service.conn()
    task = tasks.create(conn, "", repo, description="Make imports fast")
    assert task["status"] == "drafting"
    fake_claude()
    client.service.resume_drafts()
    assert drafted(client, task["id"])["status"] == "queued"


UPDATED = "claude-backlog was updated: restart the service"


def update_the_program(conn):
    """A command of a newer version migrated the database under the running service."""
    conn.execute("UPDATE meta SET schema_version = schema_version + 1")


def test_a_draft_at_a_newer_database_fails_and_says_why(client, repo, fake_claude):
    fake_claude()
    conn = client.service.conn()
    task = tasks.create(conn, "", repo, description="Make imports fast")
    update_the_program(conn)
    client.service.start_draft(task["id"])
    client.service.wait_drafts()
    task = tasks.get(conn, task["id"])
    assert (task["status"], task["draft_error"]) == ("hold", UPDATED)
    assert task["draft_retry_at"] is None


def test_a_draft_that_waits_is_left_to_the_restarted_service(client, repo):
    conn = client.service.conn()
    task = tasks.create(conn, "", repo, description="Make imports fast")
    tasks.fail_draft(conn, task["id"], "the usage limit", retry_at=time.time() - 1)
    update_the_program(conn)
    assert client.service.retry_drafts() == []
    assert tasks.due_drafts(conn) == [task["id"]]


@pytest.mark.parametrize("headers", [
    {}, {"host": "pc.tail1.ts.net", "tailscale-user-login": "me@example.com"}])
def test_the_board_says_that_the_database_is_newer(backlog_home, conn, headers):
    settings.update(conn, {"tailscale_login": "me@example.com"})
    update_the_program(conn)
    service = Service(runner_=IdleRunner(), usage=NoUsage(), port=8765)
    base_url = LOCAL if not headers else "http://127.0.0.1:8766"
    with TestClient(create_app(service), base_url=base_url) as c:
        r = c.get("/api/state", headers=headers)
        assert (r.status_code, r.json()) == (503, {"error": UPDATED})
    service.close()


def test_a_task_needs_a_prompt_or_a_description(client, repo):
    r = post(client, "/api/tasks", {"description": " ", "project_dir": str(repo)})
    assert r.status_code == 400 and "prompt is empty" in r.json()["error"]


def test_running_tasks_show_what_they_spent(backlog_home):
    class Runs:
        version = 0

        def get(self):
            return {"a-1": {"spent": 1.5, "key": "a", "week_spent": 1.5, "budget": 15.0},
                    "a-0": {"spent": 3.0, "key": "a", "week_spent": 2.0, "budget": 15.0}}

    idle = IdleRunner()
    idle.tasks = [{"task_id": "a", "started_at": 1.0, "run_key": "a-1"},
                  {"task_id": "b", "started_at": 2.0, "run_key": None}]
    service = Service(runner_=idle, usage=NoUsage(), port=8765, runs=Runs())
    with TestClient(create_app(service), base_url=LOCAL) as c:
        running = c.get("/api/state").json()["runner"]["tasks"]
    assert running[0]["spent"] == 1.5
    assert running[0]["week_spent"] == 3.5 and running[0]["budget"] == 15.0
    assert running[1]["spent"] is None and running[1]["week_spent"] is None
    service.close()


def test_settings_take_parallel_tasks_and_budgets(client):
    r = client.put("/api/settings", json={"parallel": 3, "keep": 40, "budget": 20})
    assert r.json()["settings"]["parallel"] == 3
    assert (r.json()["settings"]["keep"], r.json()["settings"]["budget"]) == (40, 20)
    assert client.put("/api/settings", json={"parallel": 0}).status_code == 400
    assert client.put("/api/settings", json={"budget": "lots"}).status_code == 400


@pytest.mark.parametrize("port, status", [
    (1023, 400), (1024, 200), (65534, 200), (65535, 400), (99999999, 400), (-1, 400)])
def test_the_port_and_the_phone_port_after_it_must_exist(client, port, status):
    r = client.put("/api/settings", json={"port": port})
    assert r.status_code == status
    saved = client.get("/api/state").json()["settings"]["port"]
    assert saved == (port if status == 200 else 8765)


def test_a_changed_budget_reaches_a_running_task(client, plain_dir):
    from claude_backlog import paths
    conn = client.service.conn()
    t = tasks.create(conn, "x", plain_dir)
    tasks.set_status(conn, t["id"], "running")
    r = client.patch(f"/api/tasks/{t['id']}", json={"budget": 40, "use_leftover": True})
    assert r.status_code == 200
    limits = json.loads((paths.task_dir(t["id"]) / "limits.json").read_text())
    assert limits["task_budget"] == 40 and limits["use_leftover"] is True
    client.put("/api/settings", json={"keep": 30})
    limits = json.loads((paths.task_dir(t["id"]) / "limits.json").read_text())
    assert (limits["threshold"], limits["keep"]) == (100, 30)
    assert limits["keep_since"] == pytest.approx(time.time(), abs=60)
    client.put("/api/settings", json={"keep": None})
    limits = json.loads((paths.task_dir(t["id"]) / "limits.json").read_text())
    assert (limits["keep"], limits["keep_since"]) == ("auto", None)
    assert limits["window_threshold"] == 80
    client.put("/api/settings", json={"window_limit": 60, "window_margin": 5,
                                      "week_margin": 2})
    limits = json.loads((paths.task_dir(t["id"]) / "limits.json").read_text())
    assert limits["window_threshold"] == 60
    assert (limits["window_margin"], limits["week_margin"]) == (5, 2)
    client.put("/api/settings", json={"window_limit": None})
    limits = json.loads((paths.task_dir(t["id"]) / "limits.json").read_text())
    assert limits["window_threshold"] == 80, "back to automatic"
    assert "window_budget" not in limits


def test_a_5_hour_budget_cannot_be_set(client, plain_dir):
    conn = client.service.conn()
    t = post(client, "/api/tasks", {"prompt": "x", "project_dir": str(plain_dir),
                                    "window_budget": 40}).json()["task"]
    assert "window_budget" not in t
    r = client.patch(f"/api/tasks/{t['id']}", json={"window_budget": 40})
    assert r.status_code == 400
    assert client.put("/api/settings", json={"window_budget": 40}).status_code == 400
    # A value saved before does no harm, and is not shown.
    conn.execute("INSERT INTO settings VALUES ('window_budget', '40.0')")
    assert "window_budget" not in client.get("/api/state").json()["settings"]


def test_a_new_default_budget_wakes_the_tasks_that_rest_for_it(client, plain_dir):
    conn = client.service.conn()
    later = time.time() + 3600
    made = {}
    for name, own in (("default", None), ("own", 20)):
        t = tasks.create(conn, name, plain_dir, budget=own)
        tasks.set_status(conn, t["id"], "queued", rest_until=later)
        made[name] = t["id"]

    def resting():
        return {n for n, i in made.items() if tasks.get(conn, i)["rest_until"]}

    client.put("/api/settings", json={"budget": 25})
    assert resting() == {"default", "own"}, "nothing changed"
    client.put("/api/settings", json={"budget": 30})
    assert resting() == {"own"}


def test_a_running_task_says_until_when_nightshift_waits(client, plain_dir, backlog_home):
    conn = client.service.conn()
    t = tasks.create(conn, "x", plain_dir)
    tasks.set_status(conn, t["id"], "running")
    path = backlog_home / "1.log"
    (backlog_home / "1.events.jsonl").write_text(
        json.dumps({"time": 1, "event": "session"}) + "\n"
        + json.dumps({"time": 2, "event": "wait", "reason": "weekly",
                      "until": 1764576000, "message": "waiting for the weekly reset"})
        + "\n", encoding="utf-8")
    conn.execute("INSERT INTO runs (task_id, started_at, log_path) VALUES (?, 1, ?)",
                 (t["id"], str(path)))
    data = client.get(f"/api/tasks/{t['id']}/log").json()
    assert data["running"] and data["waiting"]["reason"] == "weekly"
    assert client.get(f"/api/tasks/{t['id']}").json()["waiting"]["reason"] == "weekly"
    conn.execute("UPDATE runs SET ended_at = 2")
    assert client.get(f"/api/tasks/{t['id']}/log").json()["waiting"] is None


def test_a_long_log_says_that_it_is_cut_and_can_be_read_whole(
        client, plain_dir, backlog_home, monkeypatch):
    monkeypatch.setattr(server, "LOG_CHUNK", 1000)
    conn = client.service.conn()
    t = tasks.create(conn, "x", plain_dir)
    path = backlog_home / "1.log"
    whole = "".join(f"{n} \u20ac\u20ac\u20ac\n" for n in range(300))
    conn.execute("INSERT INTO runs (task_id, started_at, ended_at, log_path) "
                 "VALUES (?, 1, 2, ?)", (t["id"], str(path)))

    def read(offset=None):
        params = {} if offset is None else {"offset": offset}
        return client.get(f"/api/tasks/{t['id']}/log", params=params).json()

    path.write_text("short\n", encoding="utf-8")
    assert (read()["text"], read()["cut"], read()["more"]) == ("short\n", False, False)
    path.write_text(whole, encoding="utf-8")
    end = read()
    assert end["cut"] and not end["more"] and end["text"][0].isdigit()
    assert whole.endswith("\n" + end["text"])
    found, piece = "", read(-1)
    while True:
        assert not piece["cut"]
        found += piece["text"]
        if not piece["more"]:
            break
        piece = read(piece["offset"])
    assert found == whole


def test_the_running_time_leaves_the_waits_out(client, plain_dir, backlog_home):
    conn = client.service.conn()
    t = tasks.create(conn, "x", plain_dir)
    tasks.set_status(conn, t["id"], "running")
    path = backlog_home / "1.log"
    events = backlog_home / "1.events.jsonl"
    start = time.time() - 1000
    conn.execute("INSERT INTO runs (task_id, started_at, log_path) VALUES (?, ?, ?)",
                 (t["id"], start, str(path)))
    client.service.runner.tasks = [{"task_id": t["id"], "started_at": start,
                                    "run_key": None, "log_path": str(path)}]

    def worked():
        log = client.get(f"/api/tasks/{t['id']}/log").json()
        detail = client.get(f"/api/tasks/{t['id']}").json()
        state = client.get("/api/state").json()["runner"]["tasks"][0]
        return [(log["worked"], log["worked_at"]),
                (detail["worked"], detail["worked_at"]),
                (state["worked"], state["worked_at"])]

    for value, at in worked():  # no events file: all the time so far
        assert value == pytest.approx(at - start)
    # A wait that ended: the running time is smaller by exactly its length.
    events.write_text(
        json.dumps({"time": start + 100, "event": "wait", "reason": "5-hour",
                    "until": start + 400, "message": "waiting"}) + "\n"
        + json.dumps({"time": start + 400, "event": "wait-end"}) + "\n",
        encoding="utf-8")
    for value, at in worked():
        assert value == pytest.approx(at - start - 300)
    # A wait going on: the time stands still at its start.
    with events.open("a", encoding="utf-8") as f:
        f.write(json.dumps({"time": start + 900, "event": "wait", "reason": "weekly",
                            "until": start + 9000, "message": "waiting"}) + "\n")
    for value, _ in worked():
        assert value == pytest.approx(900 - 300)
    # A finished attempt gives the time it worked, without what it waited.
    client.service.runner.tasks = []
    conn.execute("UPDATE runs SET ended_at = ?, waited = 300, worked = 700",
                 (start + 1000,))
    tasks.set_status(conn, t["id"], "done")
    assert client.get(f"/api/tasks/{t['id']}").json()["runs"][0]["worked"] == 700
    assert client.get(f"/api/tasks/{t['id']}/log").json()["worked"] == 700
    # Attempts recorded before the waits were: not known, and not all their time.
    conn.execute("UPDATE runs SET waited = NULL, worked = NULL")
    assert client.get(f"/api/tasks/{t['id']}").json()["runs"][0]["worked"] is None


def test_pause_and_resume(client, plain_dir):
    conn = client.service.conn()
    first = tasks.create(conn, "first", plain_dir)
    t = tasks.create(conn, "x", plain_dir)
    tasks.set_status(conn, t["id"], "running")
    client.service.runner.tasks = [{"task_id": t["id"], "started_at": 1, "run_key": None}]
    action = f"/api/tasks/{t['id']}/action"
    assert post(client, action, {"action": "pause"}).status_code == 200
    assert client.service.runner.paused == t["id"]
    assert post(client, f"/api/tasks/{first['id']}/action",
                {"action": "pause"}).status_code == 400
    # The runner puts it on hold like this when nightshift has stopped.
    client.service.runner.tasks = []
    tasks.set_status(conn, t["id"], "hold", note=tasks.PAUSED_NOTE, paused=1)
    card = next(c for c in client.get("/api/state").json()["tasks"] if c["id"] == t["id"])
    assert card["paused"]
    data = post(client, action, {"action": "resume"}).json()
    assert data["started"] and client.service.runner.resumed == t["id"]
    assert data["task"]["status"] == "queued" and data["task"]["note"] is None
    assert tasks.next_queued(conn)["id"] == t["id"]  # ahead of "first"


def test_start_fresh_forgets_the_kept_session(client, plain_dir):
    conn = client.service.conn()
    t = tasks.create(conn, "x", plain_dir)
    session = paths.task_dir(t["id"]) / "session-id"
    session.parent.mkdir(parents=True, exist_ok=True)
    session.write_text("abc\n")
    assert client.get(f"/api/tasks/{t['id']}").json()["session_kept"]
    action = f"/api/tasks/{t['id']}/action"
    tasks.set_status(conn, t["id"], "running")
    assert post(client, action, {"action": "fresh"}).status_code == 400
    assert session.exists()
    tasks.set_status(conn, t["id"], "queued")
    assert post(client, action, {"action": "fresh"}).status_code == 200
    assert not session.exists()
    assert not client.get(f"/api/tasks/{t['id']}").json()["session_kept"]


# --- Run now on a task (design section 4) -------------------------------------

DONE = {"exit": 0, "summary": True}
SLOW = {"sleep": True, "sleep_seconds": 1.5, **DONE}


class Inhibitor:
    available = True

    def start(self, why):
        return True

    def stop(self):
        pass


@pytest.fixture
def live(backlog_home):
    """The board with a real runner, on the fake nightshift."""
    runner = Runner(inhibitor=Inhibitor(), notifier=lambda title, body: None)
    service = Service(runner_=runner, usage=NoUsage(), port=8765)
    with TestClient(create_app(service), base_url=LOCAL) as c:
        c.service = service
        c.runner = runner
        yield c
    runner.shutdown()
    service.close()


@pytest.fixture
def make_task(conn, tmp_path):
    """A task in a folder of its own, so that tasks can run side by side."""
    def make(name, **kwargs):
        (tmp_path / name).mkdir()
        return tasks.create(conn, name, tmp_path / name, **kwargs)["id"]
    return make


def run_now(client, task_id):
    return post(client, f"/api/tasks/{task_id}/action", {"action": "run-now"})


def detail_of(client, task_id):
    return client.get(f"/api/tasks/{task_id}").json()


def ran(calls):
    """The tasks nightshift was started for, in order."""
    return [c["args"][c["args"].index("--task-key") + 1] for c in calls()]


def wait_for(condition):
    deadline = time.time() + 10
    while not condition():
        assert time.time() < deadline, "timed out"
        time.sleep(0.02)


def test_run_now_starts_an_idle_queue_with_this_task(live, conn, make_task, calls):
    high = make_task("high", priority="high")
    normal = make_task("normal")
    last = make_task("last", priority="low")
    data = run_now(live, last).json()
    assert data["started"]
    assert data["message"] == "The queue started with this task."
    assert data["task"]["priority_name"] == "high"
    live.runner.wait(30)
    assert ran(calls) == [last, high, normal]  # the queue goes on after it
    assert live.runner.last_stop["trigger"] == "run-now"


def test_run_now_starts_at_once_when_every_slot_is_taken(live, conn, make_task, calls,
                                                         task_plans):
    first = make_task("first", priority="high")
    high = make_task("high", priority="high")
    last = make_task("last", priority="low")
    task_plans({first: [SLOW]})
    # Also in a run that started because I was away, which becomes mine.
    assert live.runner.start("away")
    wait_for(lambda: first in ran(calls))
    data = run_now(live, last).json()
    assert not data["started"]  # the queue ran already
    assert data["message"] == ('The task starts in a moment, next to "first". They share '
                               "the same 5-hour window, so it fills faster.")
    assert live.runner.trigger == "run-now"
    wait_for(lambda: last in ran(calls))
    assert tasks.get(conn, first)["status"] == "running"
    live.runner.wait(30)
    assert ran(calls) == [first, last, high]
    assert tasks.get(conn, first)["status"] == "done"  # not interrupted


def test_run_now_takes_a_free_slot_of_a_running_queue(live, conn, make_task, calls,
                                                      task_plans):
    settings.update(conn, {"parallel": 2})
    first = make_task("first")
    task_plans({first: [SLOW]})
    assert live.runner.start("run-now")
    wait_for(lambda: tasks.get(conn, first)["status"] == "running")
    other = make_task("other", status="hold")
    tasks.move(conn, other, "queued")
    data = run_now(live, other).json()
    assert "in a moment" in data["message"]
    wait_for(lambda: other in ran(calls))
    assert tasks.get(conn, first)["status"] == "running"


def test_run_now_says_when_the_queue_is_stopping(live, conn, make_task, calls,
                                                 task_plans):
    first = make_task("first")
    other = make_task("other")
    task_plans({first: [SLOW]})
    assert live.runner.start("run-now")
    wait_for(lambda: tasks.get(conn, first)["status"] == "running")
    live.runner.stop()
    data = run_now(live, other).json()
    assert not data["started"]
    assert "the queue is stopping" in data["message"]
    live.runner.wait(30)
    assert ran(calls) == [first]


def test_run_now_says_when_the_pool_has_no_room(live, conn, make_task, calls,
                                                task_plans):
    settings.update(conn, {"parallel": 2})
    slow = make_task("slow", agent="codex")
    limited = make_task("limited")
    task_plans({slow: [SLOW], limited: [{"exit": 3}]})
    assert live.runner.start("run-now")
    wait_for(lambda: (live.runner.pools.get("claude") or {}).get("blocked"))
    message = run_now(live, limited).json()["message"]
    assert "cannot start in this run: the week is used up" in message


def test_run_now_refuses_a_task_that_cannot_start(live, conn, make_task, calls):
    before = make_task("before")
    waits = tasks.create(conn, "waits", tasks.get(conn, before)["project_dir"],
                         after_task=before)["id"]
    rests = make_task("rests")
    tasks.set_status(conn, rests, "queued", rest_until=time.time() + 3600)
    finished = make_task("finished")
    tasks.set_status(conn, finished, "done")
    for task_id, why in ((waits, 'waits for "before"'), (rests, "rests until"),
                         (finished, "not in the queue or on hold")):
        r = run_now(live, task_id)
        assert r.status_code == 400 and why in r.json()["error"]
        task = tasks.get(conn, task_id)
        assert task["priority_name"] == "normal"  # it stays where it was
        # The Overview has the same reason for the disabled button.
        detail = detail_of(live, task_id)
        assert detail["run_now_problem"] == r.json()["error"]
    assert detail_of(live, before)["run_now_problem"] is None
    assert tasks.get(conn, finished)["status"] == "done"
    assert live.runner.state == "idle" and live.runner.last_stop is None
    assert calls() == []


def test_run_now_queues_a_held_task_only_when_it_can_start(live, conn, make_task,
                                                           calls, task_plans):
    before = make_task("before")
    waits = tasks.create(conn, "waits", tasks.get(conn, before)["project_dir"],
                         after_task=before, status="hold")["id"]
    empty = make_task("empty", status="hold")
    conn.execute("UPDATE tasks SET prompt = '' WHERE id = ?", (empty,))
    for task_id, why in ((waits, 'waits for "before"'), (empty, "no prompt yet")):
        r = run_now(live, task_id)
        assert r.status_code == 400 and why in r.json()["error"]
        assert tasks.get(conn, task_id)["status"] == "hold"
    held = make_task("held", status="hold")
    task_plans({held: [SLOW]})
    assert run_now(live, held).json()["started"]
    wait_for(lambda: tasks.get(conn, held)["status"] == "running")


def test_run_says_why_the_queue_does_not_start(live, conn, make_task, monkeypatch):
    make_task("one")
    monkeypatch.setenv("FAKE_NS_PROTOCOL", "1")
    data = post(live, "/api/run").json()
    assert not data["started"] and not data["running"]
    assert "protocol 1" in data["message"]
    assert data["runner"]["state"] == "idle"


def test_run_says_what_it_started(live, make_task, task_plans):
    task_plans({make_task("one"): [SLOW]})
    data = post(live, "/api/run", {"until": "07:30"}).json()
    assert data["started"] and data["running"]
    assert data["message"] == "The queue is started. No new task after 07:30."
    again = post(live, "/api/run").json()
    assert not again["started"] and again["running"]


def test_run_now_with_the_wrong_nightshift_is_refused(live, conn, make_task,
                                                      monkeypatch):
    task_id = make_task("one")
    monkeypatch.setenv("FAKE_NS_PROTOCOL", "1")
    r = run_now(live, task_id)
    assert r.status_code == 400 and "protocol" in r.json()["error"]
    assert tasks.get(conn, task_id)["priority_name"] == "normal"
    assert live.runner.state == "idle"


def test_the_forms_have_one_field_for_a_tasks_length():
    page = (STATIC / "index.html").read_text(encoding="utf-8")
    script = "".join(f.read_text(encoding="utf-8") for f in STATIC.glob("*.js"))
    assert page.count("Max 5-hour windows <input") == 2  # New task and Settings
    assert script.count("Max 5-hour windows <input") == 1  # the tab Usage
    for text in (page, script):
        assert "max_attempts" not in text and "windows per attempt" not in text


def test_the_forms_have_a_field_for_who_decides():
    page = (STATIC / "index.html").read_text(encoding="utf-8")
    panel = (STATIC / "panel.js").read_text(encoding="utf-8")
    assert page.count('name="decision_mode"') == 2  # New task and Settings
    assert panel.count('name="decision_mode"') == 1  # the tab Settings of a task
    for name in ("Decide itself", "Stop and ask me"):
        assert page.count(f">{name}</option>") == 2


def test_a_changed_number_of_windows_reaches_the_running_task(client, repo):
    task = client.post("/api/tasks", json={"prompt": "x", "project_dir": str(repo)}
                       ).json()["task"]
    conn = client.app.state.service.conn()
    tasks.set_status(conn, task["id"], "running")
    limits = paths.task_dir(task["id"]) / "limits.json"
    assert client.put("/api/settings", json={"max_windows": 4}).status_code == 200
    assert json.loads(limits.read_text())["max_windows"] == 4
    assert client.patch(f"/api/tasks/{task['id']}",
                        json={"max_windows": "9"}).status_code == 200
    assert json.loads(limits.read_text())["max_windows"] == 9


@pytest.mark.parametrize("own, before, after, kept", [
    (None, "codex", "claude", "codex"),
    (None, "claude", "codex", "claude"),
    ("either", "codex", "claude", "codex"),
])
def test_another_default_agent_leaves_a_running_task_its_limits(client, plain_dir, own,
                                                                before, after, kept):
    client.put("/api/settings", json={"default_agent": before})
    conn = client.service.conn()
    task = tasks.create(conn, "x", plain_dir, agent=own)
    tasks.set_status(conn, task["id"], "running", current_agent=before)
    file = paths.task_dir(task["id"]) / "limits.json"
    # The board writes the file for a change of the default agent, and for a later one.
    for change in ({"default_agent": after}, {"window_limit": 70}):
        assert client.put("/api/settings", json=change).status_code == 200
        limits = json.loads(file.read_text())
        if kept == "codex":
            assert limits["reserve"] == 50 and "keep" not in limits
        else:
            assert limits["keep"] == "auto" and "reserve" not in limits
    usage = client.get(f"/api/tasks/{task['id']}").json()["usage"]
    assert usage["agent"] == kept
    # The next attempt is by the new default.
    tasks.set_status(conn, task["id"], "queued")
    if own is None:
        usage = client.get(f"/api/tasks/{task['id']}").json()["usage"]
        assert usage["agent"] == after
