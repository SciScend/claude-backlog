"""The live demo (demo/): what the build makes, and its mock with the page's own scripts,
run with node on the stand-in for a browser in fake_page.js."""

import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from claude_backlog.server import STATIC, create_app

ROOT = Path(__file__).parent.parent
FAKE_PAGE = Path(__file__).with_name("fake_page.js")

# What the browser keeps, below the mock.
STORAGE = """
const stored = {};
globalThis.localStorage = {
  getItem: (key) => stored[key] ?? null,
  setItem(key, value) { stored[key] = value; },
  removeItem(key) { delete stored[key]; },
};
"""

START = r"""
const settle = async () => {
  for (let i = 0; i < 20; i++) await new Promise((r) => setTimeout(r));
};
const ask = async (method, path, data) => {
  const got = await fetch(path, { method, body: data && JSON.stringify(data) });
  return { status: got.status, data: await got.json() };
};
const get = async (path) => {
  const { status, data } = await ask("GET", path);
  if (status !== 200) throw new Error(`${path}: ${data.error}`);
  return data;
};
const post = (path, data) => ask("POST", path, data);
const doTo = (id, data) => post(`/api/tasks/${id}/action`, data);
const board = async () => (await get("/api/state")).tasks;
// The first task that `test` holds for.
const first = async (test) => (await board()).find(test);
const one = async (id) => (await board()).find((t) => t.id === id);
"""


@pytest.fixture(scope="module")
def demo(tmp_path_factory):
    """The demo, built with the documented command."""
    out = tmp_path_factory.mktemp("site") / "claude-backlog"
    subprocess.run([sys.executable, str(ROOT / "demo" / "build.py"), str(out)],
                   check=True, capture_output=True, timeout=120)
    return out


def scripts_of(demo):
    html = (demo / "index.html").read_text()
    return re.findall(r'<script src="([^"?]+)', html)


def run(demo, end, page=False):
    """What the code ``end`` gives back, with the mock; with ``page`` also with all
    scripts of the page."""
    names = scripts_of(demo)
    if not page:
        names = [n for n in names if n.startswith("static/demo/")]
    html = (demo / "index.html").read_text()
    code = "\n".join((
        FAKE_PAGE.read_text(), "globalThis.window = globalThis;", STORAGE,
        f"openPage({json.dumps(html)});",
        "globalThis.fetch = (path) => { throw new Error(`asks a server: ${path}`); };",
        *((demo / n).read_text().replace('"use strict";', "") for n in names), START,
        "process.on('unhandledRejection', (e) => { console.error(e); process.exit(1); });",
        f"(async () => {{ await settle(); {end} }})()",
        ".then((out) => { process.stdout.write(JSON.stringify(out ?? null),",
        "  () => process.exit(0)); });"))
    out = subprocess.run(["node", "-"], input=code, capture_output=True, text=True,
                         timeout=60)
    assert out.returncode == 0, out.stderr[-3000:]
    assert not out.stderr, out.stderr[-3000:]
    return json.loads(out.stdout)


# --- the build -------------------------------------------------------------------


def test_the_demo_works_under_a_sub_path(demo):
    html = (demo / "index.html").read_text()
    for path in demo.rglob("*"):
        if path.suffix in (".html", ".js", ".css", ".json"):
            text = re.sub(r"(?<=[\w.])/static/", "", path.read_text())
            assert "/static/" not in text, path
    links = re.findall(r'(?:src|href)="([^"#]+)"', html)
    own = [link.split("?")[0] for link in links if not link.startswith("https://")]
    assert len(own) > 20
    assert [link for link in own if not (demo / link).is_file()] == []
    manifest = json.loads((demo / "static" / "manifest.json").read_text())
    assert all((demo / "static" / icon["src"]).is_file() for icon in manifest["icons"])
    assert (demo / "static" / manifest["start_url"]).resolve() == demo.resolve()


def test_the_demo_is_the_real_page(demo):
    names = scripts_of(demo)
    real = re.findall(r'<script src="/([^"?]+)', (STATIC / "index.html").read_text())
    assert [n for n in names if not n.startswith("static/demo/")] == real
    # The mock is there before the page's first script, also the one in its head.
    html = (demo / "index.html").read_text()
    assert html.index("static/demo/mock.js") == html.index("<script") + len('<script src="')
    for name in real:
        assert (demo / name).read_bytes() == (STATIC.parent / name).read_bytes()
    assert "demo-note" in html
    assert "demo" not in (STATIC / "index.html").read_text()


def test_nothing_of_this_computer_is_in_the_demo(demo):
    text = (demo / "static" / "demo" / "answers.js").read_text()
    assert "/home/demo/projects/" in text
    for own in (Path.home(), tempfile.gettempdir(), ROOT):
        assert f"{own}/" not in text
    mails = set(re.findall(r"[\w.+-]+@[\w-]+\.\w+", text.replace("@pytest.mark", "")))
    assert mails <= {"demo@example.com"}


def test_the_build_leaves_a_folder_with_something_else(tmp_path):
    (tmp_path / "mine.txt").write_text("mine")
    done = subprocess.run([sys.executable, str(ROOT / "demo" / "build.py"), str(tmp_path)],
                          capture_output=True, text=True, timeout=60)
    assert done.returncode and "is no demo" in done.stderr
    assert (tmp_path / "mine.txt").read_text() == "mine"


# --- the answers -----------------------------------------------------------------


def test_the_mock_has_every_route_of_the_service(demo):
    routes = {f"{method} {route.path}" for route in create_app(None).app.routes
              if route.path.startswith("/api/") and getattr(route, "methods", None)
              for method in route.methods - {"HEAD"}}
    assert "GET /api/state" in routes
    # "change" comes from the mock's own EventSource.
    assert routes - {"GET /api/events"} - set(run(demo, "return demo.routes;")) == set()


def test_every_get_of_the_page_has_an_answer(demo):
    found = run(demo, """
        const got = {};
        const see = async (path) => { got[path] = await ask("GET", path); };
        const dir = encodeURIComponent((await board())[0].project_dir);
        for (const path of ["state", "live", "stats", "stats?days=7", "stats?days=30",
          "stats?days=90", `stats?days=30&project=${dir}`, `stats?project=${dir}`,
          "settled", "archived", "projects", "folders?path=~/projects/", "folders?path=/",
          `project-info?path=${dir}`, `project-changes?path=${dir}`, "project-info?path=/x",
          "phone", "phone/qr.svg", "nothing"]) await see(`/api/${path}`);
        for (const { id } of [...await board(), ...(await get("/api/archived")).tasks]) {
          for (const rest of ["", "/diff", "/log", "/activity"]) {
            await see(`/api/tasks/${id}${rest}`);
          }
        }
        return got;""")
    refused = {path.split("?")[0] for path, got in found.items() if got["status"] != 200}
    assert refused == {"/api/project-changes", "/api/project-info", "/api/phone",
                       "/api/phone/qr.svg", "/api/nothing"}
    assert all("not a part of the demo" in got["data"]["error"]
               for got in found.values() if got["status"] != 200)


def test_the_answers_have_the_shape_of_the_service(demo):
    # The mock puts its answers together anew; no field may be missing or added.
    differ = run(demo, """
        const { state, tasks, paths } = DEMO_ANSWERS.start;
        const keys = (value) => Object.keys(value).sort().join();
        const differ = [];
        const same = (what, a, b) => {
          if (keys(a) !== keys(b)) differ.push([what, keys(a), keys(b)]);
        };
        const now = await get("/api/state");
        same("state", now, state);
        same("runner", now.runner, state.runner);
        same("live", now.runner.tasks[0], state.runner.tasks[0]);
        same("project", now.projects[0], state.projects[0]);
        const archived = await get("/api/archived");
        same("archived", archived.tasks[0], paths["/api/archived"].tasks[0]);
        for (const task of state.tasks) {
          same(task.id, now.tasks.find((t) => t.id === task.id), task);
          const [detail, was] = [await get(`/api/tasks/${task.id}`), tasks[task.id]];
          same(`${task.id} detail`, detail, was.detail);
          same(`${task.id} task`, detail.task, was.detail.task);
          for (const run of Object.keys(was.runs)) for (const kind of ["activity", "log"]) {
            const answer = await get(`/api/tasks/${task.id}/${kind}?run=${run}`);
            same(`${task.id} ${kind}`, answer, was.runs[run][kind]);
          }
        }
        return differ;""")
    assert differ == []


def test_the_sample_shows_every_state(demo):
    tasks, now = run(demo, "return [await board(), Date.now() / 1000];")
    assert 10 <= len(tasks) <= 14
    count = {s: sum(t["status"] == s for t in tasks)
             for s in ("hold", "queued", "running", "attention", "done")}
    assert count["running"] == 2 and all(count.values())
    assert {t["priority"] for t in tasks if t["status"] == "queued"} == {1, 2, 3}
    assert [t["needs"] for t in tasks if t["needs"]] == ["question", "failed"]
    # The demo never looks old.
    assert all(now - 7 * 86400 < t["created_at"] <= now for t in tasks)
    assert max(t["finished_at"] or 0 for t in tasks) > now - 86400


# --- it is live ------------------------------------------------------------------


def test_tasks_advance_and_the_next_one_starts(demo):
    before, after, end = run(demo, """
        const look = async () => {
          const { runner, tasks, usage } = await get("/api/state");
          const live = runner.tasks.map((t) => [t.task_id,
            t.steps && t.steps.filter((s) => s.done).length, t.cost]);
          return { live, pct: usage.usage.five_hour_pct,
            status: Object.fromEntries(tasks.map((t) => [t.id, t.status])) };
        };
        const before = await look();
        demo.advance(120);
        const after = await look();
        demo.advance(3600);
        return [before, after, await look()];""")
    done = [i for i, s in after["status"].items()
            if s == "done" and before["status"][i] == "running"]
    started = [i for i, s in after["status"].items()
               if s == "running" and before["status"][i] == "queued"]
    assert len(done) == 1 and len(started) == 1 and len(after["live"]) == 2
    [(_, steps, cost)] = [t for t in before["live"] if t[0] not in done]
    [(_, more_steps, more)] = [t for t in after["live"] if t[0] not in started]
    assert more_steps > steps and more > cost and after["pct"] > before["pct"]
    assert end["status"][started[0]] == "done"


def test_the_next_task_waits_for_the_clock(demo):
    held, mine, by_hand, automatic = run(demo, """
        const look = async () => {
          const { runner, tasks, usage, window_ceiling } = await get("/api/state");
          const { five_hour_pct: used, next_task: { clock } } = usage.usage;
          return { state: runner.state, held: runner.clock_held,
            running: runner.tasks.length,
            queued: tasks.filter((t) => t.status === "queued").length,
            ahead: used > clock, below: used < window_ceiling };
        };
        demo.advance(600);
        const held = await look();
        const { id } = await first((t) => t.status === "queued" && t.priority === 3);
        await doTo(id, { action: "run-now" }); demo.advance(2);
        const mine = [(await one(id)).status, await look()];
        await ask("PUT", "/api/settings", { window_limit: 100 }); demo.advance(2);
        const byHand = await look();
        await ask("PUT", "/api/settings", { window_limit: null }); demo.advance(2);
        return [held, mine, byHand, await look()];""")
    assert (held["state"], held["running"], held["queued"]) == ("running", 0, 2)
    assert held["ahead"] and held["below"]
    assert held["held"]["claude"]["code"] == "ahead"
    status, now = mine
    assert (status, now["running"], now["queued"]) == ("running", 1, 1)
    assert (by_hand["running"], by_hand["queued"], by_hand["held"]) == (2, 0, {})
    assert (automatic["running"], automatic["held"]) == (2, {})  # nothing is stopped


def test_the_demo_shows_the_two_modes_of_the_5_hours(demo):
    before, held, by_hand = run(demo, """
        const shown = () => [!$("#clock-mark").hidden, !$("#window-auto").hidden,
          $("#clock-held").textContent.slice(0, 26)];
        const before = shown();
        demo.advance(600); await refresh(); await settle();
        const held = shown();
        const handle = $('[data-mark="window_limit"]');
        for (const key of ["ArrowUp", "Enter"]) {
          handle.dispatchEvent(new Event("keydown", { key, bubbles: true }));
        }
        await settle(); demo.advance(2); await refresh(); await settle();
        return [before, held, shown()];""", page=True)
    assert before == [True, False, ""]
    assert held == [True, False, "Next task starts at about "]
    assert by_hand == [False, True, ""]


def test_a_finished_task_has_its_result(demo):
    detail, diff, rows = run(demo, """
        const { id } = await first((t) => t.status === "running" && t.priority === 1);
        demo.advance(120);
        return [await get(`/api/tasks/${id}`), await get(`/api/tasks/${id}/diff`),
          (await get(`/api/tasks/${id}/activity`)).rows];""")
    assert detail["task"]["status"] == "done" and detail["task"]["new"]
    assert "Left open" in detail["summary_html"]
    assert detail["commits"] and detail["merge"] and "diff --git" in diff["text"]
    assert all(step["done"] for step in detail["steps"])
    # No action comes twice.
    ids = [row["id"] for row in rows if row["event"] == "action"]
    assert len(ids) == len(set(ids))
    said = [row["text"] for row in rows if row["event"] == "say"]
    assert len(said) == len(set(said))


# --- the actions -----------------------------------------------------------------


def test_moving_a_card(demo):
    order = run(demo, """
        const { id } = await first((t) => t.status === "hold" && !t.blocking);
        await post(`/api/tasks/${id}/move`, { status: "queued", priority: 1, index: 0 });
        const { priority_name, position, status } = await one(id);
        await post(`/api/tasks/${id}/move`, { status: "hold" });
        return [status, priority_name, position, (await one(id)).status];""")
    assert order == ["queued", "high", 1, "hold"]


def test_run_now_starts_a_task_next_to_the_others(demo):
    said, status, running, refused = run(demo, """
        const { id } = await first((t) => t.status === "queued" && t.priority === 3);
        const said = await doTo(id, { action: "run-now" });
        demo.advance(2);
        const waits = await first((t) => t.waiting);
        return [said.data.message, (await one(id)).status,
          (await get("/api/live")).runner.tasks.length,
          await doTo(waits.id, { action: "run-now" })];""")
    assert said.startswith("The task starts in a moment")
    assert status == "running" and running == 3
    assert refused["status"] == 400 and "waits for" in refused["data"]["error"]


def test_pause_and_resume(demo):
    paused, later, resumed = run(demo, """
        const { id } = await first((t) => t.status === "running");
        await doTo(id, { action: "pause" });
        demo.advance(4);
        const paused = await one(id);
        demo.advance(10);
        const later = await one(id);
        await post("/api/stop", { now: true });
        demo.advance(4);
        await doTo(id, { action: "resume" });
        demo.advance(2);
        return [paused, later, await one(id)];""")
    assert (paused["status"], paused["paused"]) == ("hold", True)
    assert later["cost"] == paused["cost"]
    assert resumed["status"] == "running" and resumed["cost"] >= paused["cost"]


def test_answering_the_questions_queues_the_task(demo):
    half, status, position = run(demo, """
        const task = await first((t) => t.needs === "question");
        const { questions } = (await get(`/api/tasks/${task.id}`)).task;
        const send = (n) => post(`/api/tasks/${task.id}/answers`,
          { answers: { [n]: "The first" } });
        await send(0);
        const half = (await one(task.id)).status;
        for (let n = 1; n < questions.length; n++) await send(n);
        const { status, position } = await one(task.id);
        return [half, status, position];""")
    assert (half, status, position) == ("hold", "queued", 1)


def test_adding_a_task(demo):
    wrong, draft, ready, prompt, done, seen = run(demo, """
        const project_dir = (await board())[0].project_dir;
        const wrong = await post("/api/tasks", { project_dir: "/x", description: "x" });
        const { data } = await post("/api/tasks", { project_dir,
          description: "Print a list",
          priority: "high", status: "queued" });
        const { id } = data.task;
        const draft = await one(id);
        demo.advance(9);
        const ready = await one(id);
        const { prompt } = (await get(`/api/tasks/${id}`)).task;
        await doTo(id, { action: "run-now" });
        demo.advance(900);
        return [wrong, draft, ready, prompt, await one(id),
          (await get(`/api/tasks/${id}`)).summary_html];""")
    assert wrong["status"] == 400 and "not a part of the demo" in wrong["data"]["error"]
    assert draft["status"] == "drafting" and draft["title"] == "Print a list"
    assert ready["status"] in ("queued", "running") and ready["priority"] == 1
    assert "Print a list" in prompt
    assert done["status"] == "done" and seen


def test_the_rest_of_the_actions(demo):
    found = run(demo, """
        const out = {};
        const done = await first((t) => t.status === "done" && !t.merged);
        out.merge = (await doTo(done.id, { action: "merge" })).status;
        out.merged = (await one(done.id)).merged;
        await doTo(done.id, { action: "archive" });
        const archived = await get("/api/archived");
        out.archived = archived.tasks.some((t) => t.id === done.id);
        const failed = await first((t) => t.status === "attention");
        await doTo(failed.id, { action: "retry", note: "Try again" });
        out.retry = (await one(failed.id)).status;
        out.notes = (await get(`/api/tasks/${failed.id}`)).notes.length;
        const low = await first((t) => t.priority === 3);
        await ask("PATCH", `/api/tasks/${low.id}`, { title: "New name", priority: 2 });
        out.patched = [(await one(low.id)).title, (await one(low.id)).priority];
        await doTo(low.id, { action: "delete" });
        out.gone = (await ask("GET", `/api/tasks/${low.id}`)).status;
        await ask("PUT", "/api/settings", { parallel: 1, keep: 50 });
        const { settings, usage } = await get("/api/state");
        out.settings = [settings.parallel, usage.usage.shares.kept];
        await post("/api/stop", {});
        out.stopping = (await get("/api/live")).runner.state;
        demo.advance(400);
        out.idle = (await get("/api/live")).runner.state;
        out.run = (await post("/api/run", {})).data.started;
        out.commit = (await post("/api/project-commit", {})).data.error;
        return out;""")
    assert "not a part of the demo" in found.pop("commit")
    assert found == {
        "merge": 200, "merged": True, "archived": True, "retry": "queued", "notes": 1,
        "patched": ["New name", 2], "gone": 404, "settings": [1, 50],
        "stopping": "stopping", "idle": "idle", "run": True}


# --- the page on the mock --------------------------------------------------------


def test_the_page_runs_on_the_mock(demo):
    cards, titles, opened, tasks = run(demo, """
        const cards = $$(".board .card").length;
        const titles = [];
        for (const name of ["list", "inbox", "live", "stats", "settings", "board"]) {
          location.hash = `#/${name}`;
          $(`#nav [data-view="${name}"]`).click();
          await settle();
          titles.push($("#view-title").textContent);
        }
        const { id, title } = await first((t) => t.status === "done");
        await openTask(id);
        await settle();
        return [cards, titles, $("#panel").textContent.includes(title),
          (await board()).length];
        """, page=True)
    assert cards == tasks and opened
    assert len(titles) == 6


def test_a_real_board_keeps_what_it_remembers(demo):
    # A board on the same address would have the same localStorage in the browser.
    stored, project, theme = run(demo, """
        localStorage.setItem("backlog.project", '"/x"');
        localStorage.setItem("backlog.theme", "light");
        return [stored, localStorage.getItem("backlog.project"),
          localStorage.getItem("backlog.theme")];""")
    assert stored == {"claude-backlog-demo.theme": "light"}
    assert (project, theme) == ('"/x"', "light")
