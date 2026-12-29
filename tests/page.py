"""Runs all scripts of the page with node, on the stand-in for a browser in
fake_page.js and with the answers of a stand-in for the service."""

import json
import subprocess
from pathlib import Path

from claude_backlog.server import STATIC

FAKE_PAGE = Path(__file__).with_name("fake_page.js")

# The service: `board` has its answers, and a test changes them as the service would.
# What the page sends is kept in `sent`; `reply` can answer a request in another way (a
# number is the status of a failure). I answer each question of the page with the next of
# `answers`, the value of a button: "" is Cancel.
SERVICE = r"""
const sent = [], questions = [], said = [], answers = [];
let reply = () => undefined;
globalThis.fetch = async (path, { method, body }) => {
  // As the service does (AccessGuard in server.py).
  if (method !== "GET" && body === undefined) throw new Error(`${path} got no JSON`);
  const data = body && JSON.parse(body);
  if (method !== "GET") sent.push([method, path, data]);
  let [status, found] = [200, await reply(method, path, data)];
  if (typeof found === "number") [status, found] = [found, { error: `HTTP ${found}` }];
  const [, id, rest = ""] = /^\/api\/tasks\/([^/?]+)([^?]*)/.exec(path) || [];
  if (found === undefined && method === "GET") {
    if (path === "/api/state") found = board.state;
    else if (path === "/api/settled") found = { settled: [] };
    else if (id && !rest) found = board.details[id] || (status = 404, { error: "no task" });
    else if (rest === "/activity") {
      found = { run: null, known: true, running: false, rows: [], offset: 0, more: false };
    }
  }
  const text = JSON.stringify(found ?? { message: "Done." });
  return { ok: status < 400, status, headers: { get: () => "application/json" },
    json: async () => JSON.parse(text) };
};
"""

START = r"""
const settle = async () => {
  for (let i = 0; i < 5; i++) await new Promise((r) => setTimeout(r));
};
const dialogs = Object.getPrototypeOf($("#new-dialog"));
const plainShow = dialogs.showModal;
dialogs.showModal = function () {
  plainShow.call(this);
  if (!this.classList.contains("ask") || !$("p", this)) return; // it asks nothing
  questions.push({ title: $("h2", this).textContent, text: $("p", this).textContent,
    buttons: $$("button", this).map((b) => b.textContent) });
  if (!answers.length) throw new Error(`not expected: ${questions.at(-1).text}`);
  const value = answers.shift();
  setTimeout(() => this.close(value));
};
const plainToast = toast;
toast = (text, more) => { said.push(text); plainToast(text, more); };
// The state and the details of a task are two answers about the same task.
const change = (id, more) => {
  Object.assign(board.state.tasks.find((t) => t.id === id), more);
  Object.assign(board.details[id].task, more);
};
const update = async () => { await refresh(); await settle(); };
const type = (field, text) => {
  field.focus();
  field.value = text;
  field.dispatchEvent(new Event("input", { bubbles: true }));
};
// What the balloons at the controls of the menu say, each as its lines.
const balloonsNow = () => $$("#balloons .balloon")
  .map((el) => $$("p", el).map((p) => p.textContent));
const press = async (selector) => {
  const button = $(selector);
  if (!button) throw new Error(`there is no ${selector}`);
  button.click();
  await settle();
};
const open = async (id, tab) => { await openTask(id, tab); await settle(); };
// What was sent that starts something or changes a task's state.
const actions = () => sent.filter(([, path]) => /action$|run$/.test(path))
  .map(([, path, data]) => data.action || path).filter((name) => name !== "seen");
"""


def run_page(board, end):
    """What the code ``end`` gives back, on the page for ``board``: {state, details}."""
    html = (STATIC / "index.html").read_text()
    names = [line.split("/static/")[1].split('"')[0] for line in html.splitlines()
             if line.startswith("<script src=")]
    scripts = "\n".join((STATIC / n).read_text().replace('"use strict";', "")
                        for n in names)
    code = "\n".join((
        FAKE_PAGE.read_text(), f"const board = {json.dumps(board)};",
        f"openPage({json.dumps(html)});", SERVICE, scripts, START,
        "process.on('unhandledRejection', (e) => { console.error(e); process.exit(1); });",
        f"(async () => {{ await settle(); {end} }})()",
        ".then((out) => console.log(JSON.stringify(out ?? null)))",
        ".then(() => process.exit(0));"))
    out = subprocess.run(["node", "-"], input=code, capture_output=True, text=True,
                         timeout=60)
    assert out.returncode == 0, out.stderr[-3000:]
    return json.loads(out.stdout.splitlines()[-1])
