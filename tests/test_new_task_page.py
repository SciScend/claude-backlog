"""What the page sends for what I choose in the form New task and in a note: the
functions of the static scripts, run with node on a small stand-in for the page."""

import json
import shutil
import subprocess

import pytest

from claude_backlog.server import STATIC

pytestmark = pytest.mark.skipif(not shutil.which("node"), reason="needs node")

# The elements are made when they are first asked for. A <select> knows its options
# from its innerHTML, and its value behaves as in a browser.
PAGE = r"""
const nothing = () => {};
globalThis.matchMedia = () => ({ matches: false, addEventListener: nothing });
globalThis.localStorage = { getItem: () => null, setItem: nothing };
globalThis.addEventListener = nothing;

function fake(more = {}) {
  const made = { value: "", hidden: false, disabled: false, textContent: "", innerHTML: "",
    className: "", dataset: {}, listeners: {}, focus: nothing, close: nothing,
    addEventListener(name, run) { this.listeners[name] = run; },
    blur: nothing, setSelectionRange: nothing };
  // Defined, not copied: a getter stays a getter.
  return Object.defineProperties(made, Object.getOwnPropertyDescriptors(more));
}

function fakeSelect() {
  let options = [], chosen = -1, html = "";
  return fake({
    get innerHTML() { return html; },
    set innerHTML(text) {
      html = text;
      const found = [...text.matchAll(/<option value="([^"]*)"([^>]*)>/g)];
      options = found.map((m) => m[1]);
      const marked = found.findIndex((m) => / selected/.test(m[2]));
      chosen = marked >= 0 ? marked : options.length ? 0 : -1;
    },
    get value() { return chosen < 0 ? "" : options[chosen]; },
    set value(value) { chosen = options.indexOf(value); },
  });
}

const elements = { "#base-branch": fakeSelect() };
globalThis.document = {
  documentElement: { dataset: {} },
  addEventListener: nothing,
  querySelector: (selector) => (elements[selector] ||= fake()),
  querySelectorAll: () => [],
};

// The form New task: its named fields, as FormData reads them.
const form = fake({ reset: nothing });
for (const name of ["project_dir", "description", "prompt", "title", "model", "agent"]) {
  form[name] = fake();
}
form.project_dir.value = "/repo";
form.status = fake({ value: "queued" });
form.use_leftover = { checked: true };
form.base_branch = elements["#base-branch"];
elements["#new-form"] = form;
globalThis.FormData = class {
  entries() {
    return Object.entries(form).filter(([, f]) => f && typeof f.value === "string")
      .map(([name, f]) => [name, f.value]);
  }
};
"""

# The service: a repository with two branches and one task; what is sent is kept.
SERVICE = r"""
state = { settings: { prompt_template: "## Goal\n<the goal>\n" }, claude: { "": null },
  tasks: [{ id: "t-1", title: "First", repo_root: "/repo", project_dir: "/repo",
            status: "done", merged: true, number: 1 }] };
const info = { exists: true, git: true, root: "/repo", branch: "main", base: "main",
               branches: ["main", "dev"], dirty: false };
const sent = [];
api = async (method, path, body) => {
  if (path.startsWith("/api/project-info")) return info;
  sent.push({ method, path, body });
  return {};
};
toast = nothing; refresh = async () => {}; nameNewDefaults = nothing;
const base = elements["#base-branch"];
const told = () => elements["#project-info"].textContent;
const later = () => new Promise((resolve) => setTimeout(resolve, 0));
"""


def run(end):
    """What the code ``end`` prints as JSON, after the scripts of the page."""
    names = ("core.js", "new-task.js", "log.js", "panel.js", "board.js")
    scripts = "\n".join(
        (STATIC / n).read_text().replace('"use strict";', "") for n in names
    )
    code = "\n".join(
        (PAGE, scripts, SERVICE, "setInterval = nothing;",
         f"(async () => {{ {end} }})().then(() => process.exit(0));")
    )
    out = subprocess.run(
        ["node", "-"], input=code, capture_output=True, text=True, timeout=30
    )
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


@pytest.mark.parametrize(
    "add", ["form.description.value = 'do it'; await addDescribed();",
            "await writeMyself(); form.prompt.value = 'do it'; await addTask();"],
    ids=["described", "written"],
)
@pytest.mark.parametrize(
    "choice, sent",
    [("dev", {"base_branch": "dev"}), ("after:t-1", {"after_task": "t-1"})],
    ids=["branch", "after"],
)
def test_the_choice_in_start_from_is_sent(add, choice, sent):
    body = run(f"""
await checkProject();
base.value = {json.dumps(choice)};
{add}
console.log(JSON.stringify(sent[0].body));""")
    got = {k: body[k] for k in ("base_branch", "after_task") if k in body}
    assert got == sent


def test_the_hint_names_where_the_task_starts_from():
    hints = run("""
const hints = [];
await checkProject();
hints.push(told());
for (const choice of ["dev", "after:t-1"]) {
  base.value = choice;
  showStartsFrom();
  hints.push(told());
}
console.log(JSON.stringify(hints));""")
    assert "starting from main" in hints[0]
    assert "starting from dev" in hints[1]
    assert "starting from the branch of" in hints[2] and "First" in hints[2]


def test_the_form_starts_from_the_main_branch_and_names_the_one_checked_out():
    got = run("""
info.branch = "dev";
await checkProject();
const got = [base.value, told()];
base.value = "dev";
showStartsFrom();
console.log(JSON.stringify([...got, told()]));""")
    assert got[0] == "main"
    assert "starting from main" in got[1] and "dev is checked out" in got[1]
    assert "starting from dev" in got[2] and "checked out" not in got[2]


def test_another_project_starts_from_its_own_branch():
    chosen = run("""
await checkProject();
base.value = "dev";
form.project_dir.value = "/other";
await checkProject();
console.log(JSON.stringify(base.value));""")
    assert chosen == "main"


def test_a_choice_that_is_gone_is_not_replaced_without_a_word():
    got = run("""
await checkProject();
base.value = "dev";
info.branches = ["main"];
form.description.value = "do it";
await addDescribed();
const first = [sent.length, elements["#new-error"].textContent];
await addDescribed();
console.log(JSON.stringify([...first, sent.length]));""")
    assert got[0] == 0 and "Start from" in got[1]
    assert got[2] == 1  # I have seen it: the second Add goes


@pytest.mark.parametrize(
    "choice, steps",
    [("", ["run-now"]), ("t-2", ["run-now", "PATCH", "queue"])],
    ids=["cancel", "start-after-it"],
)
def test_run_now_on_a_held_task_queues_nothing_before_i_choose(choice, steps):
    got = run(f"""
state.tasks.push({{ id: "t-9", status: "hold", title: "Held" }});
api = async (method, path, body) => {{
  sent.push(method === "PATCH" ? method : body.action);
  return body.action === "run-now" ? {{ overlap: [] }} : {{}};
}};
askOverlap = async () => {json.dumps(choice)};
await runTaskNow("t-9");
console.log(JSON.stringify(sent));""")
    assert got == steps


@pytest.mark.parametrize("add", ["addDescribed", "writeThenAdd"])
def test_a_double_click_adds_one_task(add):
    got = run(f"""
await checkProject();
form.description.value = "do it";
const writeThenAdd = () => addTask();
if ("{add}" === "writeThenAdd") {{ await writeMyself(); form.prompt.value = "do it"; }}
await Promise.all([{add}(), {add}()]);
const first = sent.length;
await {add}();
console.log(JSON.stringify([first, sent.length]));""")
    assert got == [1, 2]  # and the next task can be added


def test_a_double_click_sends_one_note():
    got = run("""
openTaskId = "t-1"; loadDetail = nothing;
const button = fake();
const note = { text: fake({ value: "keep it" }), querySelector: () => button };
const both = [sendNote(note), sendNote(note)];
const busy = button.disabled;
await Promise.all(both);
const first = [sent.length, note.text.value, busy, button.disabled];
note.text.value = "and this";
await sendNote(note);
console.log(JSON.stringify([...first, sent.length]));""")
    assert got == [1, "", True, False, 2]


def test_what_i_type_while_a_note_is_sent_stays():
    got = run("""
openTaskId = "t-1"; loadDetail = nothing;
const note = { text: fake({ value: "first" }), querySelector: () => fake() };
const going = sendNote(note);
note.text.value = "second";
await going;
console.log(JSON.stringify(note.text.value));""")
    assert got == "second"


def again(second):
    """Write it myself, then ``second``, Back, and Write it myself once more."""
    return run(f"""
const note = elements["#prompt-changed"] = fake({{ hidden: true }});
form.description.value = "do it";
await writeMyself();
{second}
await writeMyself();
console.log(JSON.stringify([form.prompt.value, note.hidden]));""")


def test_write_it_myself_again_follows_a_changed_description():
    prompt, hidden = again('form.description.value = "do that";')
    assert prompt == "## Goal\ndo that\n" and hidden


def test_write_it_myself_again_keeps_a_prompt_that_i_edited_and_says_so():
    prompt, hidden = again(
        'form.prompt.value = "my own"; form.description.value = "do that";'
    )
    assert prompt == "my own" and not hidden


def test_write_it_myself_again_says_nothing_when_the_description_is_the_same():
    prompt, hidden = again('form.prompt.value = "my own";')
    assert prompt == "my own" and hidden
