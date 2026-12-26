import re
import sqlite3

import pytest

from claude_backlog import db, decisions, paths, tasks
from claude_backlog.prompt import decisions_count
from claude_backlog.server import Service, _state
from test_server import client, post  # noqa: F401  (client is a fixture)

NEW = """\
# Summary

Done.

## Decisions for me

- Drop the old table? If nobody answers it stays.
- Publish it?

## Choices made

- Kept the old name.

## Checks

All pass.
"""
OLD = NEW.split("## Choices made")[0]


def split(questions, choices="None"):
    return decisions.split(f"# S\n\n## Decisions for me\n\n{questions}\n\n"
                           f"## Choices made\n\n{choices}\n")


def test_both_sections_leave_the_summary():
    report = decisions.split(NEW)
    assert [q.html.strip() for q in report.questions] == [
        "Drop the old table? If nobody answers it stays.", "Publish it?"]
    assert "Kept the old name." in report.choices
    assert report.rest == decisions.render("# Summary\n\nDone.\n\n## Checks\n\nAll pass.")


@pytest.mark.parametrize("old", [True, False])
def test_what_is_left_open_stays_in_the_report(old):
    rest = ("## Only you can do\n\n- Log in to the shop.\n\nDone.\n\n"
            "## Left open\n\n- There is no backup.\n\n")
    report = decisions.split(rest + "## Choices made\n\n- Kept the old name.\n", old)
    assert report.rest == decisions.render(rest)
    assert report.choices == decisions.render("- Kept the old name.")
    assert report.questions == () and report.lead == ""


@pytest.mark.parametrize("text", [OLD, "# Summary\n\nDone.\n", "",
                                  "We list the choices made below.\n\n" + OLD])
def test_a_summary_without_the_heading_choices_made_is_not_split(text):
    assert decisions.split(text) is None


@pytest.mark.parametrize("nothing", [
    "None", "None.", "none needed.", "- None", "*None*", "**None.**", "", "N/A",
    "Nothing to decide.", "No open questions.", "There are no decisions for you.",
    "None at this time.", "None (see Choices made)."])
def test_nothing_is_no_item(nothing):
    report = split(nothing, nothing)
    assert report.questions == () and report.choices == "" and report.lead == ""


@pytest.mark.parametrize("text", [
    "None of the backups can be read. Restore them?", "Nothing was deleted; delete it?",
    "No decision was possible about the key.", "None, but the data is lost on restart."])
def test_a_sentence_that_begins_like_nothing_is_an_item(text):
    assert len(split(text).questions) == 1


def test_only_one_of_the_sections():
    report = decisions.split("# S\n\n## Choices made\n\n- a\n")
    assert report.questions == () and "a" in report.choices
    report = split("- a\n- b")
    assert len(report.questions) == 2 and report.choices == ""


def test_numbers_sublists_and_code_stay_in_their_item():
    report = split("1. First?\n   - yes\n   - no\n\n2. Run this?\n\n"
                   "   ```sh\n   # Choices made\n   make\n   ```\n\n   Or not.\n3) Third?")
    assert [q.number for q in report.questions] == ["1", "2", "3"]
    first, second, third = (q.html for q in report.questions)
    assert first.count("<li>") == 2
    assert '<code class="language-sh"># Choices made\nmake\n</code>' in second
    assert "Or not." in second and "Third" in third


def test_a_section_without_a_list_is_one_item():
    report = split("Keep the key?\n\nIt is used by two servers.\n\n```\n# a comment\n```")
    [only] = report.questions
    assert "two servers" in only.html and "# a comment" in only.html
    assert "By hand." in split("None", "By hand.").choices


def test_text_around_the_items_is_kept():
    report = split("These are open:\n\n- a\n\nMore on a.\n\n"
                   "### Server\n\nSoon.\n\n- b\n\n---")
    assert report.lead == "<p>These are open:</p>\n"
    a, b = (q.html for q in report.questions)
    assert "More on a." in a and "Server" not in a
    assert "Server" in b and "Soon." in b
    assert "Later" in split("- a\n\n### Later\n\nx").questions[0].html


@pytest.mark.parametrize("heading", [
    "### 4. Choices made", "**Choices made**\n---", "# CHOICES MADE:",
    "## Choices made ##"])
def test_the_heading_in_other_forms(heading):
    report = decisions.split("# S\n\n## Decisions for me (2)\n\n- a\n- b\n\n"
                             f"{heading}\n\n- c\n")
    assert len(report.questions) == 2 and "c" in report.choices
    assert "Decisions for me (2)" in report.lead


@pytest.mark.parametrize("text", [
    "## My decisions for me and you\n\n- a\n\n## Choices made\n\n- b\n",  # another heading
    "## Decisions for me: drop the table?\n\n## Choices made\n\n- b\n",  # a question
    "## Decisions for me\n\n- a\n\n```\nnever closed\n\n## Choices made\n\n- b\n",
    "> ## Choices made\n>\n> - b\n",
])
def test_what_cannot_be_split_safely_is_shown_whole(text):
    assert decisions.split(text) is None


def test_no_word_is_lost():
    text = ("Intro w1.\n\n# S\n\n## Decisions for me - w2\n\nw3\n\n"
            "* w4 [w5][r]\n  1. w6\n\nw7\n\n#### w8\n\n| w9 |\n|---|\n| w10 |\n\n"
            "+ w11\n\n> w12\n\n#### w13\n\n"
            "## Rest w14\n\nw15\n\n## Choices made: w16\n\nw17\n\n- w18\n\n"
            "### w19\n\n<b>w20</b>\n\n## Decisions for me\n\n- w21\n\n"
            "# End w22\n\n[r]: https://example.com/w23\n")
    report = decisions.split(text)
    shown = "".join([report.rest, report.lead, *(q.html for q in report.questions),
                     report.choices])
    for n in range(1, 24):
        assert len(re.findall(rf"w{n}\b", shown)) == 1, n
    assert "<b>" not in shown  # untrusted text stays text


def test_a_question_is_known_by_its_text():
    def keys(text):
        return [q.key for q in split(text).questions]
    one = keys("- Drop the table?\n- Publish\n  it?")
    # Another place, number, line break and spacing between the items.
    again = keys("1. New?\n\n2. Publish it?\n\n3. Drop the table?")
    assert again[1:] == one[::-1] and again[0] not in one
    assert keys("- Drop the tables?")[0] not in one
    same = keys("- a\n- a")
    assert len(set(same)) == 2


# --- on the board -----------------------------------------------------------------


def done(client, folder, summary, title="t"):  # noqa: F811
    conn = client.service.conn()
    t = tasks.create(conn, "p", str(folder), title=title)["id"]
    tasks.set_status(conn, t, "done", attempts=1, finished_at=db.now())
    write(t, summary)
    return t


def write(task_id, summary):
    path = paths.task_dir(task_id) / "SUMMARY.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(summary)


def card(client, task_id):  # noqa: F811
    [found] = [t for t in client.get("/api/state").json()["tasks"] if t["id"] == task_id]
    return found["decisions"], found["decisions_tab"]


def detail(client, task_id):  # noqa: F811
    return client.get(f"/api/tasks/{task_id}").json()


def settle(client, task_id, question, value=True):  # noqa: F811
    return post(client, f"/api/tasks/{task_id}/action",
                {"action": "settle", "key": question["key"], "settled": value})


def test_settle_and_undo(client, plain_dir):  # noqa: F811
    t = done(client, plain_dir, NEW)
    before = detail(client, t)
    assert card(client, t) == (2, True)
    assert "Decisions for me" not in before["summary_html"]
    assert "Choices made" not in before["summary_html"]
    first, second = before["decisions"]["questions"]
    assert not first["settled"] and not second["settled"]
    assert settle(client, t, first).status_code == 200
    after = detail(client, t)
    assert [q["settled"] for q in after["decisions"]["questions"]] == [True, False]
    assert card(client, t) == (1, True)
    settle(client, t, first)  # twice is once
    settle(client, t, second)
    assert card(client, t) == (0, True)
    settle(client, t, first, False)
    assert card(client, t) == (1, True)
    # Nothing else changed, neither the task nor its report.
    assert after["task"] == {**before["task"], "decisions": 1,
                             "decision": second["text"]}
    assert (paths.task_dir(t) / "SUMMARY.md").read_text() == NEW
    assert client.service.runner.started == []


def test_settling_a_question_that_is_not_there(client, plain_dir):  # noqa: F811
    t = done(client, plain_dir, NEW)
    old = done(client, plain_dir, OLD)
    for task_id in (t, old):
        for key in ("nope", None, ["x"]):
            r = settle(client, task_id, {"key": key})
            assert r.status_code == 400
    assert decisions.settled(client.service.conn(), t) == set()


def test_an_old_summary_looks_and_counts_as_before(client, plain_dir):  # noqa: F811
    old = OLD + "  - a sub-point\n"
    t = done(client, plain_dir, old)
    assert card(client, t) == (3, False) and decisions_count(old) == 3
    found = detail(client, t)
    assert found["decisions"] is None
    assert found["summary_html"] == decisions.render(old)


def test_no_items_no_tab(client, plain_dir):  # noqa: F811
    t = done(client, plain_dir, "Done.\n\n## Decisions for me\n\nNone\n\n"
                                "## Choices made\n\nNone\n")
    assert card(client, t) == (0, False)
    found = detail(client, t)
    assert found["decisions"] is None and found["summary_html"] == "<p>Done.</p>\n"
    write(t, "## Choices made\n\n- a\n")
    assert card(client, t) == (0, False)
    found = detail(client, t)
    assert found["summary_html"] is None
    assert found["decisions"]["questions"] == [] and "a" in found["decisions"]["choices"]


def test_marks_survive_a_restart_and_a_new_summary(client, plain_dir):  # noqa: F811
    t = done(client, plain_dir, NEW)
    for q in detail(client, t)["decisions"]["questions"]:
        settle(client, t, q)
    write(t, NEW.replace("Publish it?", "Publish it now?\n- And the docs?"))
    restarted = Service(runner_=client.service.runner, usage=client.service.usage)
    [now] = _state(restarted)["tasks"]
    restarted.close()
    assert now["decisions"] == 2
    assert [q["settled"] for q in detail(client, t)["decisions"]["questions"]] == [
        True, False, False]


def test_deleting_a_task_deletes_its_marks(client, plain_dir):  # noqa: F811
    t, other = done(client, plain_dir, NEW), done(client, plain_dir, NEW, "u")
    for task_id in (t, other):
        settle(client, task_id, detail(client, task_id)["decisions"]["questions"][0])
    post(client, f"/api/tasks/{t}/action", {"action": "delete"})
    rows = client.service.conn().execute("SELECT task_id FROM settled_decisions").fetchall()
    assert [r["task_id"] for r in rows] == [other]


def test_a_database_of_the_previous_version(tmp_path):
    path = tmp_path / "old.db"
    old = sqlite3.connect(path, isolation_level=None)
    for version in range(1, 22):
        step = db.MIGRATIONS[version]
        step(old) if callable(step) else old.executescript(step)
    old.execute("UPDATE meta SET schema_version = 21")
    old.execute("INSERT INTO tasks (id, title, prompt, project_dir, created_at, "
                "updated_at) VALUES ('t', 't', 'p', '/', 1, 1)")
    old.close()
    conn = db.connect(path)
    [version] = conn.execute("SELECT schema_version FROM meta").fetchone()
    assert version == db.SCHEMA_VERSION
    assert decisions.settled(conn, "t") == set()
    decisions.settle(conn, "t", "k", True)
    assert decisions.settled(conn, "t") == {"k"}
    conn.close()


NEW_TAB = 'target="_blank" rel="noopener noreferrer"'


@pytest.mark.parametrize("text, html", [
    # A web link opens in a new tab.
    ("[site](https://a.example/x)", f'<a href="https://a.example/x" {NEW_TAB}>site</a>'),
    ("<HTTP://a.example>", f'<a href="HTTP://a.example" {NEW_TAB}>HTTP://a.example</a>'),
    ('[*b*][r]\n\n[r]: https://a.example "T"',
     f'<a href="https://a.example" title="T" {NEW_TAB}><em>b</em></a>'),
    ("[me](mailto:me@example.com)", f'<a href="mailto:me@example.com" {NEW_TAB}>me</a>'),
    # Any other one would leave the board: it is text, with where it points.
    ("[the notes](docs/notes.md)", "the notes (docs/notes.md)"),
    ("[`docs/a b.md`](<docs/a b.md>)", "<code>docs/a b.md</code>"),
    ("[**up**](/api/state)", "<strong>up</strong> (/api/state)"),
    ("[x](//a.example/<b>)", "x (//a.example/&lt;b&gt;)"),
    ("[x](http:notes.md)", "x (http:notes.md)"),
    ("[x](file:///etc/hosts) [y]()", "[x](file:///etc/hosts) y"),
    # An image is a link, so nothing is loaded before it is opened.
    ("![a *shot*](https://a.example/x.png)",
     f'<a href="https://a.example/x.png" {NEW_TAB}>a shot</a>'),
    ("![](https://a.example/x.png)",
     f'<a href="https://a.example/x.png" {NEW_TAB}>https://a.example/x.png</a>'),
    ("![shot](x.png)", "shot (x.png)"),
    ("[![state](https://a.example/x.png)](https://b.example)",
     f'<a href="https://b.example" {NEW_TAB}>state</a>'),
    ("[![](https://a.example/x.png)](https://b.example)",
     f'<a href="https://b.example" {NEW_TAB}>https://a.example/x.png</a>'),
    ("[![shot](https://a.example/x.png)](x.md)",
     f'<a href="https://a.example/x.png" {NEW_TAB}>shot</a> (x.md)'),
    # One that is in the report itself loads nothing.
    ("![dot](data:image/png;base64,AAAA)",
     '<img src="data:image/png;base64,AAAA" alt="dot" />'),
])
def test_links_and_images_of_a_report(text, html):
    assert decisions.render(text) == f"<p>{html}</p>\n"
    report = decisions.split(f"{text}\n\n## Choices made\n\n{text}\n")
    assert report.rest == report.choices == f"<p>{html}</p>\n"


def test_the_page_gets_a_report_that_loads_nothing(client, plain_dir):  # noqa: F811
    task = post(client, "/api/tasks", {"prompt": "p", "project_dir": str(plain_dir)}).json()
    task = task.get("task", task)
    folder = paths.task_dir(task["id"])
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "SUMMARY.md").write_text(
        "[the notes](docs/notes.md) ![shot](https://a.example/x.png)\n", encoding="utf-8")
    html = client.get(f"/api/tasks/{task['id']}").json()["summary_html"]
    assert "the notes (docs/notes.md)" in html
    assert "<img" not in html and f'<a href="https://a.example/x.png" {NEW_TAB}>' in html
