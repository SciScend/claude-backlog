"""What I type in the page stays: an update does not drop, wipe or change it, leaving it
asks, and nothing starts while a change is not saved. All scripts of the page, run with
node on a stand-in for the browser (page.py)."""

import shutil

import pytest

from claude_backlog import tasks
from page import run_page
from test_server import client  # noqa: F401 (a fixture)

pytestmark = pytest.mark.skipif(not shutil.which("node"), reason="needs node")


answers = {}  # those of the service are the same for every test, so it is asked once


@pytest.fixture
def board(request):
    """The answers of the service for three tasks of one repository, all in the queue."""
    if not answers:
        needs = [request.getfixturevalue(name) for name in ("client", "conn", "repo")]
        answers.update(ask_service(*needs))
    return answers


def ask_service(client, conn, repo):  # noqa: F811
    ids = [tasks.create(conn, project_dir=str(repo), title=f"Task {n}",
                        prompt=f"## Goal\nPrompt {n}")["id"] for n in (1, 2, 3)]
    return {"state": client.get("/api/state").json(), "ids": ids,
            "details": {i: client.get(f"/api/tasks/{i}").json() for i in ids}}


def test_the_page_opens(board):
    got = run_page(board, """
await open(board.ids[0]);
return [$("#panel-title").textContent, $$(".card").length];""")
    assert got == ["Task 1", 3]


QUESTION = """
const ask = (id, more = {}) => change(id, { status: "hold", needs: "question", blocking: 1,
  questions: [{ question: "Which?", assumption: "A", answer: "", blocking: true,
    ...more }] });
const runs = (id, ...numbers) => {
  const run = (n) => ({ id: n, started_at: 1000 + n, ended_at: null });
  board.details[id].runs = numbers.map(run);
};
const works = (id) => { change(id, { status: "running" }); runs(id, 5); };
const [one, two, three] = board.ids;
const answer = () => $("#panel-body [data-q]");
"""


def page(board, end):
    return run_page(board, QUESTION + end)


# --- leaving what is not saved asks ---------------------------------------------------


@pytest.mark.parametrize("leave", [
    'await open(one, "log")', "await open(two)", "await closeTask()",
    'await press(\'#panel-tabs [data-tab="edit"]\')',
    'location.hash = "#/board"; await route()',
])
def test_leaving_a_typed_answer_asks(board, leave):
    got = page(board, f"""
ask(one); await update(); await open(one);
type(answer(), "mine");
answers.push("", "ok");
{leave}; await settle();
const kept = [openTaskId === one, openTab, answer().value];
{leave}; await settle();
return [kept, questions, openTaskId === one && openTab === "overview"];""")
    kept, questions, still_there = got
    assert kept == [True, "overview", "mine"]
    assert len(questions) == 2 and "answer" in questions[0]["text"].lower()
    assert not still_there


def test_leaving_a_typed_note_asks(board):
    got = page(board, """
works(one); await update(); await open(one, "log");
type($("#note-text"), "keep it");
answers.push("");
await open(one, "overview");
return [questions.length, questions[0].text, openTab, $("#note-text").value];""")
    assert got == [1, "A note to the task is not sent.", "log", "keep it"]


def test_nothing_is_asked_when_nothing_was_typed(board):
    got = page(board, """
ask(one, { answer: "saved" }); works(two); await update();
await open(one);
for (const tab of ["log", "edit", "settings"]) await open(two, tab);
await closeTask();
return [questions, openTaskId, leavingAsks()];""")
    assert got == [[], None, False]


INBOX = """
ask(one); ask(two); await update();
enterView("inbox"); await settle();
const field = () => $("#inbox-detail [data-q]");
const first = inbox.chosen;
type(field(), "mine");
const item = (id) => `[data-item="waiting/${id}"]`;
const other = first === `waiting/${one}` ? two : one;
const chosen = other === one ? two : one;
"""


def test_another_item_of_the_inbox_asks(board):
    got = page(board, INBOX + """
answers.push("", "ok");
await press(item(other));
const kept = [inbox.chosen === first, field().value];
await press(item(other));
return [kept, questions.length, inbox.chosen === `waiting/${other}`, field().value];""")
    assert got == [[True, "mine"], 2, True, ""]


def test_the_same_item_and_another_view_keep_the_answer(board):
    got = page(board, INBOX + """
await press(item(chosen));
const same = field().value;
enterView("board"); await update(); enterView("inbox"); await settle();
return [same, field().value, leavingAsks(), questions.length];""")
    assert got == ["mine", "mine", True, 0]


def test_an_update_does_not_take_the_item_that_i_answer_away(board):
    """It is answered elsewhere, or a search hides it: the text stays until I leave it, and
    its buttons still work."""
    got = page(board, INBOX + """
change(chosen, { status: "queued", needs: null, questions: [] });
await update();
const kept = field().value;
reply = (method, path) => {
  if (path.endsWith("/answers")) return { task: board.details[chosen].task };
};
await press('#inbox-detail [data-answers="save"]');
return [kept, sent.at(-1)[2], inbox.chosen === `waiting/${other}`];""")
    assert got == ["mine", {"answers": {"0": "mine"}}, True]


@pytest.mark.parametrize("typed", [
    'await open(one, "edit"); type($("#edit-form").prompt, "new")',
    'await open(one, "settings"); type($("#edit-form").budget, "12")',
    'ask(one); await update(); await open(one); type(answer(), "mine")',
    'works(one); await update(); await open(one, "log"); type($("#note-text"), "keep")',
    'enterView("settings"); type($("#settings-form").budget, "12")',
    'await openNewTask("queued"); type($("#description"), "a task")',
])
def test_a_reload_asks_for_everything_that_is_not_saved(board, typed):
    got = page(board, f"const before = leavingAsks(); {typed}; await settle(); "
                      "return [before, leavingAsks()];")
    assert got == [False, True]


# --- an update leaves what I type alone -----------------------------------------------


def test_the_questions_stay_while_i_answer_although_the_task_started(board):
    got = page(board, """
ask(one, { blocking: false }); change(one, { status: "queued", needs: null, blocking: 0 });
await update(); await open(one);
type(answer(), "mine");
answer().setSelectionRange(2, 2);
const field = answer();
works(one); await update();
const now = answer();
return [now.value, document.activeElement === now, now.selectionStart, now === field];""")
    assert got == ["mine", True, 2, True]


def test_a_note_that_i_type_survives_that_the_last_one_is_read(board):
    got = page(board, """
works(one);
const note = { at: 1000, text: "first", read: false };
board.details[one].notes = [note];
await update(); await open(one, "log");
const before = $("#note-form").textContent;
type($("#note-text"), "second");
note.read = true;
await update();
const after = $("#note-form").textContent;
return [before.includes("not read yet"), after.includes("the task has read it"),
  $("#note-text").value, document.activeElement === $("#note-text")];""")
    assert got == [True, True, "second", True]


def test_a_note_that_i_type_survives_the_end_of_the_task(board):
    got = page(board, """
works(one); await update(); await open(one, "log");
type($("#note-text"), "second");
change(one, { status: "done" }); await update();
const kept = [$("#note-text").value, $("#note-form button").disabled,
  $("#note-form").textContent.includes("not running")];
type($("#note-text"), ""); await update();
return [kept, Boolean($("#note-form"))];""")
    assert got == [["second", True, True], False]


# --- a failed request -----------------------------------------------------------------


def test_a_failed_request_keeps_the_panel_and_the_prompt(board):
    got = page(board, """
await open(one, "edit");
type($("#edit-form").prompt, "new");
reply = (method, path) => {
  if (path === `/api/tasks/${one}`) throw new TypeError("Failed to fetch");
};
await update();
const lost = [openTaskId === one, $("#edit-form")?.prompt.value];
reply = (method, path) => (path === `/api/tasks/${one}` ? 500 : undefined);
await update();
return [lost, [openTaskId === one, $("#edit-form")?.prompt.value]];""")
    assert got == [[True, "new"], [True, "new"]]


def test_the_panel_of_a_deleted_task_closes(board):
    got = page(board, """
await open(one); delete board.details[one]; await update();
return [openTaskId, said.length];""")
    assert got == [None, 1]


def test_a_deleted_task_leaves_the_prompt_that_i_type(board):
    got = page(board, """
await open(one, "edit"); type($("#edit-form").prompt, "new");
delete board.details[one]; await update(); await update();
const kept = [openTaskId === one, $("#edit-form")?.prompt.value, said.length];
answers.push("ok"); await closeTask();
return [kept, openTaskId];""")
    assert got == [[True, "new", 1], None]


def test_a_task_that_does_not_exist_is_a_404(client):  # noqa: F811
    answer = client.get("/api/tasks/none-1")
    assert (answer.status_code, answer.json()["error"]) == (404, "no task 'none-1'")


# --- the tab Log ----------------------------------------------------------------------

LOG = """
const row = (n) => ({ event: "say", time: 1000 + n, text: `text of ${n}` });
let newest = 5;
reply = (method, path) => {
  const [, kind, query] = /\\/(activity|log)\\?(.*)/.exec(path) || [];
  if (!kind) return undefined;
  const params = new URLSearchParams(query);
  const run = Number(params.get("run")) || newest;
  const offset = Number(params.get("offset")) || 0;
  const same = { run, running: true };
  if (kind === "log") return { ...same, text: `log of ${run}`.slice(offset), offset: 8 };
  const rows = offset ? [] : [row(run)];
  return { ...same, known: true, more: false, offset: 1, rows };
};
works(one); await update(); await open(one, "log");
const again = async () => {
  newest = 6; runs(one, 6, 5);
  await update(); await readLog(); await settle();
};
"""


def test_the_log_follows_to_the_new_attempt(board):
    got = page(board, LOG + """
const before = $("#log-box .activity").textContent;
await again();
const now = $("#log-box .activity").textContent;
return [before.includes("text of 5"), $("#log-run").value, now];""")
    assert got[:2] == [True, "6"]
    assert "text of 6" in got[2] and "text of 5" not in got[2]


def test_the_full_log_of_the_new_attempt_begins_at_its_beginning(board):
    got = page(board, LOG + """
await press('[data-log-full="1"]');
const before = $("#log-box .log").textContent;
await again();
return [before, $("#log-box .log").textContent];""")
    assert got == ["log of 5", "log of 6"]


def test_the_attempt_that_i_chose_stays(board):
    got = page(board, LOG + """
await again();
chooseRun(5); renderPanel(); await settle();
newest = 7; runs(one, 7, 6, 5); await update();
return [$("#log-run").value, $("#log-box .activity").textContent.includes("text of 5")];""")
    assert got == ["5", True]


# --- the view Settings ----------------------------------------------------------------

SETTINGS = """
enterView("settings"); await settle();
const form = $("#settings-form");
"""


@pytest.mark.parametrize("name, text", [("project_roots", "/one\\n"), ("budget", "1.0")])
def test_an_update_leaves_the_text_of_a_setting_alone(board, name, text):
    got = page(board, SETTINGS + f"""
type(form.{name}, "{text}"); form.{name}.setSelectionRange(2, 2);
await update();
const kept = [form.{name}.value, form.{name}.caret];
board.state.settings.max_windows = 9; board.state.settings_saved.push("max_windows");
await update();
return [...kept, form.{name}.value, form.max_windows.value];""")
    text = text.replace("\\n", "\n")
    assert got == [text, 2, text, "9"]


def test_an_update_leaves_a_half_typed_number_alone(board):
    got = page(board, SETTINGS + """
const field = form.budget;
Object.defineProperty(field, "value", { get: () => "", set: () => said.push("set") });
field.invalid = true; // "-": a browser gives "" for it
await update();
return said;""")
    assert got == []


def test_saved_settings_are_tidied_but_not_what_i_type_meanwhile(board):
    got = page(board, SETTINGS + """
type(form.project_roots, "/one\\n\\n"); type(form.budget, "7");
let go;
reply = async (method) => {
  if (method !== "PUT") return undefined;
  await new Promise((resolve) => { go = resolve; });
  Object.assign(board.state.settings, { project_roots: ["/one"], budget: 7 });
  board.state.settings_saved.push("project_roots", "budget");
  return {};
};
const saving = saveSettings(); await settle();
type(form.budget, "75");
go(); await saving; await settle();
return [form.project_roots.value, form.budget.value, Object.keys(settingsChanges())];""")
    assert got == ["/one", "75", ["budget"]]


def test_leaving_the_settings_still_asks_and_discards(board):
    got = page(board, SETTINGS + """
type(form.budget, "7");
answers.push("", "ok");
location.hash = "#/board"; await route();
const kept = [view, form.budget.value];
location.hash = "#/board"; await route();
enterView("settings");
return [kept, questions.length, form.budget.value];""")
    assert got == [["settings", "7"], 2, ""]


# --- nothing starts while a change is not saved ---------------------------------------

DIRTY = """
await open(one, "edit"); type($("#edit-form").prompt, "new");
"""


@pytest.mark.parametrize("start", [
    'doAction(one, "run-now")', 'doAction(one, "run-next")', 'moveTask(one, "top")',
    'dropped(taskById(one), { status: "running" })', "startQueue()",
])
@pytest.mark.parametrize("choice, first", [("", None), ("save", "PATCH"), ("ok", "POST")])
def test_a_start_asks_for_an_unsaved_prompt(board, start, choice, first):
    got = page(board, DIRTY + f"""
answers.push("{choice}");
await {start}; await settle();
return [questions, sent.map(([method]) => method), actions().length,
  $("#edit-form").prompt.value];""")
    questions, methods, started, text = got
    assert len(questions) == 1
    assert questions[0]["buttons"] == ["Cancel", "Discard", "Save"]
    if choice:
        assert methods[0] == first and started == 1
        assert text == "## Goal\nPrompt 1"  # what the service has, in this test
    else:
        assert methods == [] and text == "new"


def test_the_state_select_asks_too(board):
    got = page(board, DIRTY + """
answers.push("");
const select = $("#panel-status select");
board.details[one].run_now_problem = null;
renderPanel();
select.value = "run-now";
select.dispatchEvent(new Event("change", { bubbles: true }));
await settle();
return [questions.length, sent.length];""")
    assert got == [1, 0]


def test_nothing_starts_when_saving_fails(board):
    got = page(board, DIRTY + """
answers.push("save");
reply = (method) => (method === "PATCH" ? 400 : undefined);
await doAction(one, "run-now"); await settle();
return [actions(), $("#edit-form").prompt.value, $("#edit-error").hidden];""")
    assert got == [[], "new", False]


def test_a_start_asks_for_a_typed_answer(board):
    got = page(board, """
ask(one, { blocking: false }); change(one, { status: "queued", needs: null, blocking: 0 });
await update(); await open(one); type(answer(), "mine");
answers.push("save");
reply = (method, path) => {
  if (path.endsWith("/answers")) return { task: board.details[one].task };
};
await doAction(one, "run-now"); await settle();
return sent.map(([, path, data]) =>
  [path.split("/").at(-1), data.answers || data.action]);""")
    assert got == [["answers", {"0": "mine"}], ["action", "run-now"]]


def test_the_answers_in_the_inbox_do_not_queue_a_task_with_an_unsaved_prompt(board):
    got = page(board, """
ask(one); await update();
enterView("inbox"); await settle();
await open(one, "edit"); type($("#edit-form").prompt, "new");
type($("#inbox-detail [data-q]"), "mine");
answers.push("");
await press('#inbox-detail [data-answers="queue"]');
return [questions.length, sent.length, $("#inbox-detail [data-q]").value];""")
    assert got == [1, 0, "mine"]


def test_another_task_starts_without_a_question(board):
    got = page(board, DIRTY + """
await doAction(two, "run-now"); await settle();
return [questions.length, actions(), $("#edit-form").prompt.value];""")
    assert got == [0, ["run-now"], "new"]


def test_run_for_several_tasks_asks_first(board):
    got = page(board, DIRTY + """
enterView("list"); await settle();
list.chosen = new Set([one, two]);
answers.push("");
await bulk("run"); await settle();
return [questions.length, actions()];""")
    assert got == [1, []]


def test_the_queue_asks_for_unsaved_settings(board):
    got = page(board, SETTINGS + """
type(form.budget, "7");
answers.push("", "save");
await startQueue();
const first = sent.length;
await startQueue(); await settle();
return [first, sent.map(([, path]) => path)];""")
    assert got == [0, ["/api/settings", "/api/run"]]


def test_archive_asks_before_and_not_after(board):
    got = page(board, """
change(one, { status: "hold" }); await update();
await open(one, "edit"); type($("#edit-form").prompt, "new");
answers.push("", "ok");
await doAction(one, "archive");
const first = [sent.length, $("#edit-form").prompt.value];
await doAction(one, "archive"); await settle();
return [first, questions.length, actions(), openTaskId];""")
    assert got == [[0, "new"], 2, ["archive"], None]


def test_what_i_type_while_the_prompt_is_saved_stays(board):
    got = page(board, DIRTY + """
let go;
reply = async (method) => {
  if (method !== "PATCH") return undefined;
  await new Promise((resolve) => { go = resolve; });
  change(one, { prompt: "new" });
  return {};
};
const saving = saveEdit(); await settle();
type($("#edit-form").prompt, "new, and more");
go(); await saving; await settle();
return [$("#edit-form").prompt.value, editChanges()];""")
    assert got == ["new, and more", {"prompt": "new, and more"}]


# --- the tab Settings of a task -------------------------------------------------------


@pytest.mark.parametrize("name", ["project_dir", "budget"])
def test_another_task_does_not_take_the_focus(board, name):
    got = page(board, f"""
await open(one, "settings");
const field = $("#edit-form").{name};
field.focus(); field.setSelectionRange(3, 3);
change(two, {{ status: "done" }}); await update();
const now = document.activeElement;
return [field.isConnected, now.name, now.isConnected, now.selectionStart];""")
    assert got == [False, name, True, 3 if name == "project_dir" else None]


# --- the limit a task rests for -------------------------------------------------------


@pytest.mark.parametrize("note", ["weekly budget or model limit reached",
                                  "weekly budget spent"])  # in notes that are kept
def test_the_limit_of_a_resting_task_is_said_once(board, note):
    got = page(board, f"""
change(one, {{ rest_until: Date.now() / 1000 + 3600, note: "{note}; left out 2 files" }});
await update();
return limitReached({{ task: taskById(one) }});""")
    assert got["text"].startswith("Weekly budget or model limit reached; tries again ")
    assert got["note"] == "left out 2 files"
