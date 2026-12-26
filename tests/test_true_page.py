"""The page says what is old, cut or failed, and can be used with the keyboard and a
screen reader. All scripts of the page, run with node on a stand-in for the browser
(page.py)."""

import shutil

import pytest

from claude_backlog.server import STATIC
from page import run_page
from test_server import client  # noqa: F401 (a fixture)
from test_typed_text import board  # noqa: F401 (a fixture)

pytestmark = pytest.mark.skipif(not shutil.which("node"), reason="needs node")

HELP = """
const [one, two, three] = board.ids;
const shown = (el) => {
  for (; el; el = el.parentElement) if (el.hidden) return false;
  return true;
};
const text = (selector) => {
  const el = $(selector);
  return el && shown(el) ? el.textContent : "";
};
"""


def page(board, end):  # noqa: F811
    return run_page(board, HELP + end)


# --- Statistics -----------------------------------------------------------------------

STATS = """
const sums = (cost) => ({ totals: { attempts: 1, cost, worked: 60, finished: 1,
  cost_per_task: cost }, before: null, days: 30, unit: "day", series: [], projects: [],
  models: [], agents: [], outcomes: [], tasks: [], windows: [], weeks: [], extra: [] });
let fails = false;
reply = (method, path) => (!path.startsWith("/api/stats") ? undefined
  : fails ? 500 : sums(path.includes("days=30") ? 30 : 7));
enterView("stats"); await settle();
"""


def test_statistics_do_not_show_the_figures_of_another_period(board):  # noqa: F811
    before, failed, back = page(board, STATS + """
const before = text(".stats");
fails = true; await press('[data-days="7"]');
const failed = text(".stats");
fails = false; stats.read = 0; renderStats(); await settle();
return [before, failed, text(".stats")];""")
    assert "$30.00" in before
    assert "$30.00" not in failed and "HTTP 500" in failed
    assert "$7.00" in back and "HTTP 500" not in back


def test_statistics_say_that_the_same_figures_are_old(board):  # noqa: F811
    failed = page(board, STATS + """
fails = true; stats.read = 0; renderStats(); await settle();
return text(".stats");""")
    assert "$30.00" in failed and "HTTP 500" in failed


def test_the_windows_stand_on_the_local_clock(board):  # noqa: F811
    """In the zone of the browser: one over midnight is in two rows, with one percent; one
    that an early reset ended stops where the next begins."""
    rows, tips, foot = page(board, """
process.env.TZ = "Asia/Tokyo";
const at = (day, hour) => new Date(2026, 2, day, hour).getTime() / 1000;
const open = (day, hour, pct) => ({ resets_at: at(day, hour) + 18000, five_hour_pct: pct,
  weekly_pct: 20, open: false });
state = { ...state, now: at(12, 12), receivedAt: Date.now() };
const week = { agent: "claude", resets_at: at(17, 0), since: null,
  windows: [open(10, 6, 30), open(10, 21, 101), open(11, 6, 60), open(11, 9, 80)] };
const box = element(`<div>${timelineHtml(week)}</div>`);
const rows = $$(".day-row", box).map((row) => [$(".day-name", row).textContent,
  $$(".window", row).map((w) => [w.getAttribute("style"), w.textContent,
    w.getAttribute("class").match(/full-./)[0]])]);
return [rows, $$(".window.main", box).map((w) => w.dataset.tip),
  $(".timeline-foot .hint", box).textContent];""")
    assert [name for name, _ in rows] == ["Tue 10", "Wed 11", "Thu 12"]
    assert rows[0][1] == [["left:25%;width:20.83%", "30%", "full-0"],
                          ["left:87.5%;width:12.50%", "100%", "full-3"]]
    assert rows[1][1] == [["left:0%;width:8.33%", "", "full-3"],
                          ["left:25%;width:12.50%", "60%", "full-1"],
                          ["left:37.5%;width:20.83%", "80%", "full-2"]]
    assert rows[2][1] == []
    assert "Tue 10 Mar 21:00 to Wed 11 Mar 02:00" in tips[1]
    assert "06:00 to 09:00" in tips[2] and "early reset" in tips[2]
    assert "early reset" not in tips[3]
    assert "42h of the 60h" in foot


# --- the archived tasks in List -------------------------------------------------------


def test_the_filter_archived_has_what_was_archived_in_the_panel(board):  # noqa: F811
    got = page(board, """
const gone = [{ ...board.state.tasks[1], status: "archived" }];
const archive = (id) => {
  const at = board.state.tasks.findIndex((t) => t.id === id);
  gone.push({ ...board.state.tasks.splice(at, 1)[0], status: "archived" });
};
board.state.tasks.splice(1, 1);
reply = (method, path, data) => {
  if (path === "/api/archived") return { tasks: [...gone] };
  if (data && data.action === "archive") archive(one);
  if (data && data.action === "delete") gone.shift();
  return undefined;
};
const rows = () => $$(".list-table tbody tr").map((r) => r.dataset.id);
await update();
enterView("list"); chooseFilter("archived"); await settle();
const first = rows();
chooseFilter("all"); await doAction(one, "archive"); await settle();
chooseFilter("archived"); await settle();
const then = rows();
answers.push("ok"); await doAction(two, "delete"); await settle();
return [first, then, rows()];""")
    one, two, _ = board["ids"]
    assert got[0] == [two]
    assert sorted(got[1]) == sorted([one, two])
    assert got[2] == [one]


# --- the usage ------------------------------------------------------------------------

OLD = """
const now = board.state.now;
const old = { usage: { five_hour_pct: 41, weekly_pct: 23, five_hour_resets: now - 60,
  weekly_resets: now + 86400 }, error: "no answer", value_at: now - 7260 };
"""


def test_old_figures_of_the_usage_are_marked(board):  # noqa: F811
    problem, reset, after = page(board, OLD + """
board.state.usage = old; await update();
const row = [text("#meter-problem"), text('[data-bar="window"] .meter-reset')];
board.state.usage = { ...old, error: null, value_at: now }; await update();
return [...row, text("#meter-problem")];""")
    assert "no answer" in problem and "2h 01m" in problem
    assert "resets in" not in reset
    assert after == ""


def test_old_figures_are_marked_on_the_phone_and_for_codex(board):  # noqa: F811
    line, label, codex = page(board, OLD + """
board.state.usage = board.state.codex_usage = old; await update();
return [$("#usage-line").innerText ?? $("#usage-line").textContent,
  $("#usage-line").getAttribute("aria-label"), text("#codex-line")];""")
    assert "old" in line and "2h 01m" in label
    assert "41%" in codex and "no answer" in codex and "2h 01m" in codex


# --- the keyboard ---------------------------------------------------------------------

KEYS = """
const key = (el, name) => {
  el.focus();
  el.dispatchEvent(new Event("keydown", { key: name, bubbles: true }));
};
const focus = () => document.activeElement;
"""


@pytest.mark.parametrize("name, field", [
    ("answer", ".ask-answer"), ("write", "#edit-form textarea"),
    ("note", "#note-form textarea"),
])
def test_an_action_finds_its_field_the_first_time(board, name, field):  # noqa: F811
    status = "running" if name == "note" else "hold"
    assert page(board, KEYS + f"""
change(one, {{ status: "{status}", needs: "question", blocking: 1, questions: [{{
  question: "Which?", answers: ["A", "B"], recommended: 1, why: "W", answer: "",
  blocking: true, asked: 1 }}] }});
board.details[one].runs = [{{ id: 5, started_at: 1000, ended_at: null }}];
await update();
await doAction(one, "{name}");
return focus() === $("#panel {field}");""")


def test_answer_on_a_card_goes_to_the_answer(board):  # noqa: F811
    assert page(board, KEYS + """
change(one, { status: "hold", needs: "question", blocking: 1,
  questions: [{ question: "Which?", assumption: "A", answer: "", blocking: true }] });
await update();
await moveTask(one, "answer");
return focus() === $("#panel [data-q]");""")


def test_enter_on_a_card_goes_to_the_panel_and_back(board):  # noqa: F811
    assert page(board, KEYS + """
const card = $(`.card[data-id="${one}"]`);
key(card, "Enter"); await settle();
const there = focus().id;
await closeTask();
return [there, focus().dataset.id === one];""") == ["panel-title", True]


def test_a_button_that_opened_the_panel_gets_the_focus_back(board):  # noqa: F811
    assert page(board, KEYS + """
const button = $("#palette-open");
key(button, "Enter"); openTask(one); await settle();
const there = focus().id;
await closeTask();
return [there, focus().id];""") == ["panel-title", "palette-open"]


def test_the_mouse_leaves_the_focus_where_it_is(board):  # noqa: F811
    assert page(board, KEYS + """
const card = $(`.card[data-id="${one}"]`);
key(card, "ArrowDown"); card.focus();
card.dispatchEvent(new Event("pointerdown", { bubbles: true }));
card.click(); await settle();
return [openTaskId === one, focus() === card];""") == [True, True]


# --- the messages ---------------------------------------------------------------------


def test_messages_come_after_one_over_the_list_of_keys(board):  # noqa: F811
    assert page(board, """
showKeys();
toast("over the list");
$("dialog[open]").close();
toast("after it");
return [$("#toasts").isConnected, $$(".toast").map((t) => t.textContent)];""") == [
        True, ["over the list", "after it"]]


# --- what is cut ----------------------------------------------------------------------


def test_a_log_that_is_cut_says_so_and_can_be_read_whole(board):  # noqa: F811
    cut, whole, whole_head = page(board, """
change(one, { status: "done" });
board.details[one].runs = [{ id: 5, started_at: 1000, ended_at: 1100 }];
const all = "first\\nsecond\\nthird\\n";
reply = (method, path) => {
  if (!path.includes("/log?")) return undefined;
  const asked = Number(new URLSearchParams(path.split("?")[1]).get("offset"));
  const from = asked < 0 ? 0 : asked || 13;
  const to = asked ? Math.min(from + 6, all.length) : all.length;
  return { run: 5, text: all.slice(from, to), offset: to, cut: !asked,
    more: to < all.length, running: false };
};
await update(); await open(one, "log"); await press("[data-log-full='1']");
const cut = [text(".log"), text("#log-box .activity-head")];
await press("[data-log-whole]"); await settle();
return [cut, text(".log"), text("#log-box .activity-head")];""")
    assert cut[0] == "third\n" and "beginning" in cut[1]
    assert whole == "first\nsecond\nthird\n" and whole_head == ""


def test_a_diff_that_is_cut_says_so(board):  # noqa: F811
    cut, whole = page(board, """
change(one, { status: "done", branch: "b" });
board.details[one].files = ["a", "b", "c"].map((file) => ({ file, added: 1, removed: 0 }));
const diff = `diff --git a/a b/a
--- a/a
+++ b/a
@@ -1 +1,2 @@
 x
+y
`;
let cut = true;
reply = (method, path) => (path.endsWith("/diff") ? { text: diff, cut } : undefined);
await update(); await open(one, "changes");
const first = text("#panel-body");
cut = false; resetChanges(); renderPanel(); await settle();
return [first, text("#panel-body")];""")
    assert "3 files changed" in cut and "+3" in cut and "first 1 of" in cut
    assert "1 file changed" in whole and "first 1 of" not in whole


# --- Up and Down ----------------------------------------------------------------------


@pytest.mark.parametrize("task, way, narrow, index", [
    (2, "up", "true", 0), (0, "down", "true", 2),
    (2, "up", "false", 1), (0, "down", "false", 1),
])
def test_up_and_down_go_over_a_task_that_is_shown(
        board, task, way, narrow, index):  # noqa: F811
    sent = page(board, f"""
for (const id of [one, three]) change(id, {{ needs: "failed" }});
await update();
if ({narrow}) chooseFilter("needs"); // it hides the one in the middle
await moveTask(board.ids[{task}], "{way}");
return sent.filter(([, path]) => path.endsWith("/move"));""")
    assert [body for *_, body in sent] == [
        {"status": "queued", "priority": 2, "index": index}]


# --- a service that does not answer ---------------------------------------------------

STOPPED = """
const stop = () => { reply = () => { throw new TypeError("Failed to fetch"); }; };
"""


def test_an_action_says_that_the_service_does_not_answer(board):  # noqa: F811
    assert page(board, STOPPED + """
stop(); await moveTask(one, "hold");
return said;""") == ["The service does not answer. Is it running?"]


def test_the_form_does_not_call_the_folder_missing(board):  # noqa: F811
    unknown, missing = page(board, STOPPED + """
await openNewTask("queued"); await settle();
$("#project-input").value = "/some/folder";
stop(); await press("#new-add");
const unknown = text("#new-error");
reply = (method, path) => (path.includes("project-info") ? { exists: false } : undefined);
await press("#new-add");
return [unknown, text("#new-error")];""")
    assert unknown == "The service does not answer. Is it running?"
    assert missing == "The project folder does not exist."


def test_a_filter_does_not_take_away_the_bar_of_the_lost_service(board):  # noqa: F811
    lost, still, back = page(board, STOPPED + """
stop(); await update();
const lost = text("#notices");
await press('[data-filter="active"]');
const still = text("#notices");
reply = () => undefined; await update();
return [lost, still, text("#notices")];""")
    assert "cannot reach the service" in lost and still == lost
    assert "cannot reach the service" not in back


# --- names and roles ------------------------------------------------------------------


def test_the_usage_line_of_the_phone_says_its_figures(board):  # noqa: F811
    label = page(board, """
board.state.usage = { usage: { five_hour_pct: 41, weekly_pct: 23 }, error: null };
await update();
return $("#usage-line").getAttribute("aria-label");""")
    assert "5 hours 41%" in label and "week 23%" in label


def test_every_error_of_a_form_is_said(board):  # noqa: F811
    assert page(board, """
return $$(".form-error").filter((p) => p.getAttribute("role") !== "alert")
  .map((p) => p.id);""") == []


def test_the_tabs_belong_to_the_panel(board):  # noqa: F811
    assert page(board, """
await open(one, "settings");
const body = $("#panel-body"), tab = $('#panel-tabs [data-tab="settings"]');
return [body.getAttribute("role"), body.getAttribute("aria-labelledby") === tab.id,
  Boolean(tab.id), $$("#panel-tabs [role=tab]")
    .every((t) => t.getAttribute("aria-controls") === "panel-body")];""") == [
        "tabpanel", True, True, True]


def test_every_dialog_has_a_name(board):  # noqa: F811
    names = page(board, """
const names = [];
const name = () => {
  const dialog = $$("dialog[open]").at(-1);
  names.push($(`#${dialog.getAttribute("aria-labelledby")}`, dialog)?.textContent);
};
showKeys(); name(); $("dialog[open]").close();
answers.push("", "");
confirmIt({ title: "Sure?", text: "T", ok: "Yes" }); name(); await settle();
runAgainWithNote(one); name(); await settle();
names.push($$("dialog").every((d) => d.getAttribute("aria-labelledby")
  || d.getAttribute("aria-label")));
return names;""")
    assert names == ["Keys", "Sure?", "Run again with a note", True]


# --- reduced motion -------------------------------------------------------------------


def test_only_one_place_decides_whether_a_scroll_glides():
    found = [(path.name, line.strip()) for path in sorted(STATIC.glob("*.js"))
             for line in path.read_text(encoding="utf-8").splitlines()
             if '"smooth"' in line]
    assert [name for name, _ in found] == ["core.js"], found


@pytest.mark.parametrize("reduce, behavior", [("true", "instant"), ("false", "smooth")])
def test_show_at_a_conflict_heeds_reduced_motion(board, reduce, behavior):  # noqa: F811
    assert page(board, f"""
globalThis.matchMedia = (query) => ({{ matches: query.includes("reduce") && {reduce} }});
change(one, {{ status: "done", conflicts: [{{ with: "main", files: ["a"] }}] }});
await update();
const how = [];
Object.getPrototypeOf($("#panel")).scrollIntoView = (o) => how.push(o.behavior);
await doAction(one, "conflict");
return how.filter(Boolean);""") == [behavior]


# --- "Starts from" in the tab Overview ------------------------------------------------


def test_starts_from_is_right_after_starts_after_or_priority(board):  # noqa: F811
    after, alone, detached, no_git = page(board, """
const facts = async (more, from) => {
  change(one, more);
  board.details[one].starts_from = from;
  await update(); await open(one, "overview");
  const names = $$(".facts dt").map((el) => el.textContent);
  const at = names.indexOf("Starts from");
  const value = at < 0 ? null : $$(".facts dd")[at];
  return { names: names.slice(1, 4), value: value && value.textContent,
    mono: Boolean(value && $(".mono", value)) };
};
return [
  await facts({ after_task: two, after_title: "Task 2" }, `backlog/${two}`),
  await facts({ after_task: null, after_title: null }, "main"),
  await facts({}, "HEAD"),
  await facts({}, null)];""")
    assert after == {"names": ["Priority", "Starts after", "Starts from"],
                     "value": f"backlog/{board['ids'][1]}", "mono": True}
    assert alone == {"names": ["Priority", "Starts from", "Agent"], "value": "main",
                     "mono": True}
    assert detached["value"] == "no branch (detached HEAD)"
    assert no_git["names"] == ["Priority", "Agent", "Decisions"]


# --- who wrote the prompt, in the tab Prompt ------------------------------------------


def test_the_line_under_the_prompt_says_who_wrote_it(board):  # noqa: F811
    by_opus = "Written by Opus 5.6, medium effort"
    got = page(board, f"""
const line = async (written, more = {{}}) => {{
  change(one, more);
  board.details[one].written = written;
  await update(); await open(one, "edit");
  const el = $(".written");
  const label = $("#edit-form").prompt.parentElement;
  return el && [el.textContent, el.previousElementSibling === label,
    el.classList.contains("hint")];
}};
return [
  await line("{by_opus}"),
  await line("{by_opus}, edited by you"),
  await line("Written by you"),
  await line("Written by you", {{ status: "running" }}),
  await line("<b>x</b>"),
  await line(null, {{ status: "drafting", prompt: "" }}),
  await line(null, {{ status: "hold", prompt: "", description: "d",
    draft_error: "no" }})];""")
    assert got == [[text, True, False] for text in (
        by_opus, f"{by_opus}, edited by you", "Written by you", "Written by you",
        "<b>x</b>")] + [None, None]


def test_edited_by_you_is_there_after_save(board):  # noqa: F811
    assert page(board, """
board.details[one].written = "Written by Sonnet";
await update(); await open(one, "edit");
reply = (method, path, data) => {
  if (method !== "PATCH") return undefined;
  change(one, data);
  board.details[one].written = "Written by Sonnet, edited by you";
  return {};
};
const before = $(".written").textContent;
type($("#edit-form").prompt, "## Goal\\nAnother one");
await saveEdit(); await settle();
return [before, $(".written").textContent];""") == [
        "Written by Sonnet", "Written by Sonnet, edited by you"]


# --- a deleted branch -----------------------------------------------------------------

DELETED = """
const kept = "a".repeat(40);
const commit = { sha: "b".repeat(40), subject: "the work", short: "bbb", time: 1 };
const diff = `diff --git a/a.txt b/a.txt
--- a/a.txt
+++ b/a.txt
@@ -1 +1,2 @@
 x
+y
`;
reply = (method, path) => (path.endsWith("/diff") ? { text: diff, cut: false } : undefined);
const show = async (what, commits, more = {}) => {
  change(one, { status: "done", merged: what === "merged", commits: commits.length,
    branch: null, base_commit: null, base_branch: "trunk", kept_base: kept, ...more });
  Object.assign(board.details[one], { deleted_branch: what, commits, merge: null,
    files: commits.length ? [{ file: "a.txt", added: 1, removed: 0 }] : [] });
  await update(); await open(one, "overview");
  const overview = text("#panel-body");
  await open(one, "changes");
  return [overview, text("#panel-body")];
};
"""


@pytest.mark.parametrize("branch", ["null", '"backlog/x"'])
def test_the_work_of_a_deleted_branch_is_shown(board, branch):  # noqa: F811
    (overview, changes), actions = page(board, DELETED + f"""
const got = await show("merged", [commit], {{ branch: {branch},
  branch_deleted: Boolean({branch}) }});
return [got, $$("#panel-actions button").map((b) => b.dataset.action)];""")
    assert "The branch is deleted; its commits are in trunk." in overview
    assert "1 commit since aaaaaaaaaa" in overview and "the work" in overview
    assert "Merged into" not in overview and "git -C" not in overview
    assert "1 file changed" in changes and "a.txt" in changes and "+y" in changes
    assert actions[0] == "archive"


@pytest.mark.parametrize("what, words", [
    ("lost", "its commits are not in git any more"),
    ("unknown", "its commits were not recorded"),
    ("empty", "it had no commits"),
    ("no-repository", "cannot be read"),
])
def test_what_cannot_be_shown_of_a_deleted_branch_is_said(board, what, words):  # noqa: F811
    for shown in page(board, DELETED + f'return show("{what}", []);'):
        assert words in shown
        assert "No commits yet" not in shown and "No changes yet" not in shown
        assert "No branch yet" not in shown


def test_a_deleted_branch_is_not_offered_for_a_merge(board):  # noqa: F811
    here, gone, overview = page(board, DELETED + """
const more = { branch: "b", branch_deleted: false, attempts: 1 };
await show("unmerged", [commit], more);
const count = () => state.tasks.filter(isUnmerged).length;
const here = count();
const [overview] = await show("unmerged", [commit], { ...more, branch_deleted: true });
return [here, count(), overview];""")
    assert (here, gone) == (1, 0)
    assert "its commits are not in trunk" in overview


def test_new_work_replaces_that_of_the_deleted_branch(board):  # noqa: F811
    _, changes = page(board, DELETED + """
await show("merged", [commit]);
reply = (method, path) => (path.endsWith("/diff") ? { text: "", cut: false } : undefined);
return show(null, [], { branch: "b", base_commit: kept });""")
    assert "No changes yet." in changes


# --- the filters on the phone, which shows one column ---------------------------------


@pytest.mark.parametrize(("phone", "name", "column"), [
    (True, "blocked", "hold"), (True, "unmerged", "done"), (True, "active", None),
    (True, "all", None), (False, "unmerged", None)])
def test_a_filter_on_the_phone_shows_a_column_with_its_tasks(
        board, phone, name, column):  # noqa: F811
    shown = page(board, f"""
change(two, {{ status: "hold", blocking: 1 }});
change(three, {{ status: "done", branch: "b", commits: 1 }});
await update();
matchMedia = () => ({{ matches: {str(phone).lower()}, addEventListener() {{}} }});
const columns = [];
showColumn = (status) => columns.push(status);
await press('[data-filter="{name}"]');
return columns;""")
    assert shown == ([column] if column else [])
