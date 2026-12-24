"""The words of the page and of the messages: they name what is there and say what
happens. The static scripts are run with node."""

import json
import os
import re
import shutil
import subprocess

import pytest

from claude_backlog import server, tasks
from claude_backlog.server import STATIC

node = pytest.mark.skipif(not shutil.which("node"), reason="needs node")


def run(end, names=("core.js", "board.js"), locale="C.UTF-8"):
    """What the code ``end`` prints, after the scripts of the page."""
    code = "\n".join((STATIC / n).read_text().replace('"use strict";', "") for n in names)
    page = (
        "const nothing = () => {}; "
        "globalThis.matchMedia = () => ({ matches: false, addEventListener: nothing }); "
        "globalThis.localStorage = { getItem: () => null };"
        "const stub = { addEventListener: nothing, dataset: {}, classList: "
        "{ add: nothing, toggle: nothing }, querySelector: () => stub };"
        "globalThis.document = { documentElement: { dataset: {} },"
        " addEventListener: nothing, querySelector: () => stub,"
        " querySelectorAll: () => [] };"
        "globalThis.addEventListener = nothing;\n"
    )
    out = subprocess.run(
        ["node", "-"], input=page + code + end, capture_output=True, text=True,
        timeout=30, env={**os.environ, "LANG": locale, "LC_ALL": locale},
    )
    assert out.returncode == 0, out.stderr
    return out.stdout.strip()


def page(name="index.html"):
    return " ".join((STATIC / name).read_text().split())


@node
def test_dates_are_english_whatever_the_locale_of_the_browser():
    end = """
const monday = new Date(2001, 0, 1, 9, 5).getTime() / 1000;
console.log(JSON.stringify([when(monday), whenShort(monday), clockTime(monday)]));
"""
    long, short, clock = json.loads(run(end, ("core.js",), "de_DE.UTF-8"))
    assert re.fullmatch(r"Mon,? 1 Jan 09:05", long), long
    assert short == "1 Jan 2001"
    assert clock == "09:05"


def test_no_date_of_the_page_takes_the_locale_of_the_browser():
    for script in STATIC.glob("*.js"):
        text = script.read_text()
        found = re.findall(r"toLocale\w*String\(\s*(?:\[\]|\)|undefined)", text)
        assert not found, script.name


@node
@pytest.mark.parametrize(
    "started, runner, said",
    [
        (True, "running", "Resumed: at the top of its priority; the queue started."),
        (False, "running", "Back at the top of its priority: it starts when a running "
                           "task makes room."),
        (False, "idle", "Back at the top of its priority."),
    ],
)
def test_resume_says_where_the_task_goes(started, runner, said):
    end = f"""
act = async () => ({{ started: {json.dumps(started)} }});
api = async () => ({{}});
toast = (text) => console.log(text);
state = {{ runner: {{ state: "{runner}" }} }};
resumeTask("t-1");
"""
    assert run(end) == said


@node
def test_top_says_that_it_also_raises_the_priority():
    end = 'console.log(movesOf({ status: "queued" })[0].title);'
    assert run(end) == "To the top of the queue, with High priority"


def test_the_switch_has_one_name():
    html = page()
    # The button in the header has the short form, and nothing else.
    assert html.count("Start when away") == 1
    assert "Start the queue when I am away" not in html
    assert html.count("Start when I am away") == 2
    assert "Start when away" not in page("palette.js")


def test_the_warning_about_suspend_names_the_field_of_the_settings(monkeypatch):
    values = {"idle-delay": "300", "sleep-inactive-ac-type": "suspend",
              "sleep-inactive-ac-timeout": "600"}
    monkeypatch.setattr(server, "_gsetting", lambda schema, key: values.get(key))
    warning = server.power_warnings(30)[0]
    field = re.search(r"<label>(Away means[^<]*?) <input", page())[1]
    assert field in warning


def test_the_texts_name_what_is_there():
    html = page()
    assert '"Start fresh next time", under More' in html
    assert "After Add, " not in html
    assert "in the tab Prompt" in html
    assert "what the agent's own settings say" in html
    assert "Claude Code's own settings say" not in html


def test_a_session_is_continued_on_or_off_everywhere():
    assert ">Yes</option>" not in page()
    assert '"Yes"' not in page("panel.js")
    assert 's.resume_session ? "on" : "off"' in page("panel.js")
    assert 's.resume_session ? "on" : "off"' in page("new-task.js")


def test_the_refusal_of_an_edit_names_all_that_can_change(conn, plain_dir):
    task = tasks.create(conn, "p", plain_dir)
    tasks.set_status(conn, task["id"], "running")
    with pytest.raises(tasks.TaskError, match="Use what I leave unused"):
        tasks.update(conn, task["id"], {"title": "other"})


def test_the_settings_say_what_stops_a_task_that_goes_in_circles():
    assert ('"Use what I leave unused" the budget does not stop it while the week has room '
            "for tasks, but the number of 5-hour windows does") in page()
