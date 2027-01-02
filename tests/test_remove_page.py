"""What the page asks before Archive, Delete and Delete the branch remove work that no
branch has: the functions of the static scripts, run with node."""

import json
import shutil
import subprocess

import pytest

from claude_backlog.server import STATIC

pytestmark = pytest.mark.skipif(not shutil.which("node"), reason="needs node")

PAGE = r"""
const nothing = () => {};
globalThis.matchMedia = () => ({ matches: false, addEventListener: nothing });
globalThis.localStorage = { getItem: () => null, setItem: nothing };
globalThis.addEventListener = nothing;
globalThis.document = { documentElement: { dataset: {} }, addEventListener: nothing,
  querySelector: () => null, querySelectorAll: () => [] };
"""

# The service refuses while I did not agree to the text that a task has in ``lost``. What
# is sent, asked and said is kept; I answer each question with the next of ``answers``.
SERVICE = r"""
const task = (id) => ({ id, title: `Title ${id}`, status: "done", number: 1 });
state = { settings: {}, tasks: [task("a-1"), task("b-2"), task("c-3")], runner: {} };
const sent = [], asked = [], said = [], lost = {};
let answers = [];
globalThis.fetch = async (path, options) => {
  const id = path.split("/")[3], body = JSON.parse(options.body);
  sent.push([id, body]);
  const now = lost[id];
  const refused = now !== undefined && body.discard !== now;
  return { ok: !refused, status: refused ? 409 : 200,
    headers: { get: () => "application/json" },
    json: async () => (refused ? { error: `Lost: ${now}`, unsaved: now } : {}) };
};
confirmIt = async (question) => { asked.push(question); return answers.shift(); };
toast = (text, { error = false } = {}) => { said.push(error ? `error: ${text}` : text); };
refresh = async () => {};
"""


def run(end):
    """What the code ``end`` leaves in sent, asked and said."""
    scripts = "\n".join((STATIC / n).read_text().replace('"use strict";', "")
                        for n in ("core.js", "panel.js", "list.js"))
    code = "\n".join((PAGE, scripts, SERVICE, f"(async () => {{ {end}",
                      "console.log(JSON.stringify({ sent, asked, said })); })();"))
    out = subprocess.run(["node", "-"], input=code, capture_output=True, text=True,
                         timeout=30)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


LOST = "1 file is not committed:\ntemp/model.py"


@pytest.mark.parametrize("name", ["archive", "delete", "delete-branch"])
def test_it_asks_before_work_is_lost(name):
    first = [] if name == "archive" else [True]
    got = run(f"""lost["a-1"] = {json.dumps(LOST)};
answers = {json.dumps([*first, True])};
await doAction("a-1", "{name}");""")
    assert got["sent"] == [["a-1", {"action": name}],
                           ["a-1", {"action": name, "discard": LOST}]]
    question = got["asked"][-1]
    assert LOST in question["text"] and "worktree" in question["text"]
    assert question["ok"].endswith("and lose it")
    assert question["danger"] and question["careful"]
    assert len(got["asked"]) == len(first) + 1 and len(got["said"]) == 1


def test_nothing_happens_when_i_do_not_agree():
    got = run(f"""lost["a-1"] = {json.dumps(LOST)}; answers = [false];
await doAction("a-1", "archive");""")
    assert got["sent"] == [["a-1", {"action": "archive"}]]
    assert got["said"] == [], "it must not say that it is archived"


def test_nothing_is_asked_without_a_loss():
    got = run('await doAction("a-1", "archive");')
    assert got["asked"] == [] and got["said"][0].startswith("Archived.")


def test_the_list_asks_once_for_all_of_them():
    got = run(f"""lost["a-1"] = {json.dumps(LOST)}; lost["c-3"] = "2 files";
listRows = () => state.tasks; list.chosen = new Set(["a-1", "b-2", "c-3"]);
answers = [true];
await bulk("archive");
said.push([...list.chosen]);""")
    [question] = got["asked"]
    assert LOST in question["text"] and "2 files" in question["text"]
    assert "Title a-1" in question["text"] and "Title b-2" not in question["text"]
    assert got["sent"][-2:] == [["a-1", {"action": "archive", "discard": LOST}],
                                ["c-3", {"action": "archive", "discard": "2 files"}]]
    assert got["said"] == ["3 tasks archived. The branches stay.", []]


def test_what_i_keep_in_the_list_stays_selected():
    got = run(f"""lost["a-1"] = {json.dumps(LOST)};
listRows = () => state.tasks; list.chosen = new Set(["a-1", "b-2"]);
answers = [true, false];
await bulk("delete");
said.push([...list.chosen]);""")
    assert [body for _, body in got["sent"]] == [{"action": "delete"}] * 2
    assert got["said"] == ["1 task deleted.", ["a-1"]]


def test_the_text_of_delete_says_what_goes():
    [question] = run('answers = [false]; await doAction("a-1", "delete");')["asked"]
    assert "worktree" in question["text"]
    assert "prompt, notes, report and logs" in question["text"]
    assert "Archive keeps it all" not in question["text"]


# --- what a button removes, and work that is not merged ----------------------------

UNMERGED = """Object.assign(state.tasks[0], { branch: "backlog/a-1", commits: 3,
  base_branch: "main", has_worktree: true });
"""


def test_a_button_names_all_that_it_removes():
    got = run("""
for (const has_worktree of [true, false]) {
  said.push(["archive", "delete-branch"].map((n) => removalLabel(n, { has_worktree })));
}""")
    assert got["said"] == [
        ["Archive and remove the worktree", "Delete the branch and the worktree"],
        ["Archive", "Delete the branch"]]


def test_archive_asks_when_the_work_is_not_merged():
    got = run(UNMERGED + 'answers = [false]; await doAction("a-1", "archive");')
    [question] = got["asked"]
    assert "3 commits not in main" in question["text"]
    assert question["ok"] == "Archive and remove the worktree"
    assert got["sent"] == [] and got["said"] == []
    got = run(UNMERGED + 'answers = [true]; await doAction("a-1", "archive");')
    assert got["sent"] == [["a-1", {"action": "archive"}]]
    assert got["said"][0].startswith("Archived, and the worktree is removed. The branch")


@pytest.mark.parametrize("more", [
    "merged: true", "commits: 0", "branch_deleted: true",
    'included_in: { task_id: "b-2", with: "Title b-2" }'])
def test_archive_does_not_ask_when_no_work_is_forgotten(more):
    got = run(UNMERGED + f"""Object.assign(state.tasks[0], {{ {more} }});
await doAction("a-1", "archive");""")
    assert got["asked"] == [] and len(got["sent"]) == 1


def test_the_list_asks_once_about_work_that_is_not_merged():
    got = run(UNMERGED + """
listRows = () => state.tasks; list.chosen = new Set(["a-1", "b-2"]); answers = [false];
await bulk("archive");""")
    [question] = got["asked"]
    assert "Title a-1" in question["text"] and "Title b-2" not in question["text"]
    assert question["ok"] == "Archive 2 tasks" and got["sent"] == []


@pytest.mark.parametrize("more, state", [
    ("", "Ready to merge"),
    ("merged: true, merged_into: 'main'", "Merged into main"),
    ("commits: 0", "No commits"),
    ('included_in: { task_id: "b-2", with: "B" }', "Included in "),
    ("conflicts: [{ with: 'main', task_id: null, files: ['a'] }]", "Needs update"),
    ("conflicts: [{ with: 'B', task_id: 'b-2', files: ['a'] }]", "Ready to merge"),
    ("unchecked: true", "Not merged"),
    ("status: 'attention'", None),
])
def test_the_git_state_of_a_done_task(more, state):
    got = run(UNMERGED + f"""Object.assign(state.tasks[0], {{ {more} }});
said.push((gitState(state.tasks[0]) || {{ text: null }}).text);""")
    assert got["said"][0] == state or (state and got["said"][0].startswith(state))


def test_a_merged_task_says_what_is_left_and_merging_removes_nothing():
    got = run(UNMERGED + """
const t = state.tasks[0];
said.push(leftHtml(t));
Object.assign(t, { merged: true, merged_into: "main" });
said.push(leftHtml(t));
t.has_worktree = false;
said.push(leftHtml(t));""")
    before, both, branch = got["said"]
    assert before == ""
    for name in ("Remove the worktree", "Delete the branch and the worktree",
                 "Archive and remove the worktree"):
        assert name in both and name not in branch
    assert "The commits are in main and stay there." in both


# --- Remove merged worktrees --------------------------------------------------------

def test_the_button_for_merged_worktrees_follows_the_project():
    got = run("""
const t = (id, more) => ({ id, status: "done", merged: true, has_worktree: true,
  project_dir: "/a", ...more });
state.tasks = [t("a-1"), t("b-2", { project_dir: "/b" }), t("c-3", { merged: false }),
  t("d-4", { has_worktree: false }), t("e-5", { status: "hold" })];
said.push(withMergedWorktree().map((x) => x.id)); project = "/b";
said.push(withMergedWorktree().map((x) => x.id));""")
    assert got["said"] == [["a-1", "b-2"], ["b-2"]]


def test_the_list_of_worktrees_says_what_goes_and_what_stays():
    got = run("""state.projects = [];
const t = (id, keep, size) => ({ id, title: `<${id}>`, project_dir: "/a", keep, size });
said.push(worktreesHtml([t("a-1", null, 2.5e9), t("b-2", "it is running", 0)]));
said.push(worktreesHtml([]));""")
    both, none = got["said"]
    goes, stays = both.split("<details>")
    assert 'value="a-1" checked' in goes and "2.5 GB" in goes and "b-2" not in goes
    assert "1 worktree kept" in stays and "It is running." in stays
    assert "<a-1>" not in both and "nothing to remove" in none


def test_the_kept_worktrees_are_under_the_name_of_their_project():
    got = run("""state.projects = [];
const t = (id, project_dir) => ({ id, title: id, project_dir, size: 0,
  keep: "it is on hold" });
said.push(worktreesHtml([t("a-1", "/x/first"), t("b-2", "/x/second"),
  t("c-3", "/x/first")]));""")
    [html] = got["said"]
    _, first, second = html.split('<div class="clean-group">')
    assert "first" in first and "a-1" in first and "c-3" in first and "b-2" not in first
    assert "second" in second and "b-2" in second
