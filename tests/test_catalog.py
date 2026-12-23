"""The list of models that is offered on the board (design section 3, "Model and
effort"): what the service reads from Claude Code and Codex, here from a fake `claude`,
and what the page makes of it, with the static scripts run in node."""

import json
import logging
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from claude_backlog import catalog, models
from claude_backlog.catalog import Catalog, CatalogError
from claude_backlog.server import STATIC, Service, create_app
from test_server import LOCAL, IdleRunner, NoUsage

FAKE = Path(__file__).parent / "fake_claude.py"


@pytest.fixture(autouse=True)
def fakes(tmp_path, monkeypatch):
    """The fake `claude`, and an empty folder in place of that of Codex."""
    monkeypatch.setenv("CLAUDE_BACKLOG_CLAUDE", f"{sys.executable} {FAKE}")
    monkeypatch.setenv("FAKE_CLAUDE_ARGS", str(tmp_path / "args.json"))
    monkeypatch.setenv("FAKE_CLAUDE_PID", str(tmp_path / "pid"))
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex"))


@pytest.fixture
def service(backlog_home):
    s = Service(runner_=IdleRunner(), usage=NoUsage(), port=8765)
    yield s
    s.close()


@pytest.fixture
def client(service):
    with TestClient(create_app(service), base_url=LOCAL) as c:
        yield c


def values(entries, more=False):
    return [m["value"] for m in entries if m["more"] is more]


def wait_for(test, seconds=10):
    until = time.monotonic() + seconds
    while not test():
        assert time.monotonic() < until, "it did not happen in time"
        time.sleep(0.02)


# --- Claude Code's list ---------------------------------------------------------------


def test_the_list_is_what_claude_code_answers(tmp_path):
    found = catalog.read_claude()
    assert found == [
        {"value": "opus", "name": "Opus 5.6", "note": "For complex work", "more": False},
        {"value": "haiku", "name": "Haiku 5.5", "note": "Fastest", "more": False},
        {
            "value": "claude-opus-5-5",
            "name": "Opus 5.5",
            "note": "For complex work",
            "more": True,
        },
    ]
    call = json.loads((tmp_path / "args.json").read_text())
    assert json.loads(call["request"])["request"] == {"subtype": "initialize"}
    assert call["args"][0] == "-p" and "--no-session-persistence" in call["args"]


def test_only_the_models_of_the_answer_are_used(client, service, caplog):
    caplog.set_level(logging.DEBUG)
    assert service.models.refresh()
    text = client.get("/api/state").text
    assert "Opus 5.5" in text
    assert "secret@example.com" not in text + caplog.text


def test_broken_entries_are_left_out(monkeypatch):
    entries = [None, 5, {}, {"value": 3}, {"value": " "}, {"value": "opus"},
               {"value": "x", "displayName": 1, "description": [], "overflow": "yes"}]
    monkeypatch.setenv("FAKE_CLAUDE_MODELS", json.dumps(entries))
    assert catalog.read_claude() == [
        {"value": "opus", "name": "opus", "note": "", "more": False},
        {"value": "x", "name": "x", "note": "", "more": False},
    ]


# --- without an answer -----------------------------------------------------------------


@pytest.mark.parametrize("mode", ["garbage", "old", "hang", "missing"])
def test_without_an_answer_the_aliases_are_the_list(monkeypatch, tmp_path, mode):
    monkeypatch.setenv("FAKE_CLAUDE_MODE", mode)
    if mode == "missing":
        monkeypatch.setenv("CLAUDE_BACKLOG_CLAUDE", str(tmp_path / "no-such-claude"))
    lists = Catalog()
    assert not lists.refresh(timeout=1)
    assert values(lists.get()["claude"]) == list(models.ALIASES)
    assert values(lists.get()["claude"], more=True) == []


def test_one_that_hangs_is_stopped(monkeypatch, tmp_path):
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "hang")
    with pytest.raises(CatalogError):
        catalog.read_claude(timeout=1)
    pid = int((tmp_path / "pid").read_text())
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)


def test_the_board_does_not_wait_for_the_list(client, service, monkeypatch, tmp_path):
    gate = tmp_path / "gate"
    monkeypatch.setenv("FAKE_CLAUDE_WAIT", str(gate))
    service.models.start()
    wait_for((tmp_path / "pid").exists)  # it is being asked now
    assert values(client.get("/api/state").json()["models"]["claude"]) == list(
        models.ALIASES
    )
    assert not gate.exists()
    gate.touch()
    wait_for(lambda: values(service.models.get()["claude"], more=True))
    found = client.get("/api/state").json()["models"]["claude"]
    assert values(found) == ["opus", "haiku"]
    assert values(found, more=True) == ["claude-opus-5-5"]


def test_a_list_stays_when_a_later_reading_fails(monkeypatch, tmp_path):
    lists = Catalog()
    assert lists.refresh()
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "garbage")
    assert not lists.refresh()
    assert values(lists.get()["claude"], more=True) == ["claude-opus-5-5"]
    monkeypatch.setenv("CLAUDE_BACKLOG_CLAUDE", str(tmp_path / "no-such-claude"))
    assert not lists.refresh()
    assert values(lists.get()["claude"]) == list(models.ALIASES), "it is gone"


# --- Codex -----------------------------------------------------------------------------


def test_codex_has_its_own_list(tmp_path):
    assert catalog.read_codex() == [], "no file"
    file = tmp_path / "codex" / "models_cache.json"
    file.parent.mkdir()
    file.write_text(json.dumps({"models": [
        {"slug": "gpt-a", "display_name": "GPT A", "visibility": "list",
         "description": "Fast"},
        {"slug": "gpt-b", "display_name": "GPT B", "visibility": "hide"},
        "x",
    ]}))
    assert catalog.read_codex() == [
        {"value": "gpt-a", "name": "GPT A", "note": "Fast", "more": False}
    ]
    for broken in ("{", "[]", '{"models": 3}'):
        file.write_text(broken)
        assert catalog.read_codex() == []


# --- the page ---------------------------------------------------------------------------

LISTS = {
    "claude": [
        {"value": "opus", "name": "Opus 5.6", "note": "For complex work", "more": False},
        {"value": "claude-opus-5-5", "name": "Opus 5.5", "note": "", "more": True},
    ],
    "codex": [{"value": "gpt-a", "name": "GPT A", "note": "", "more": False}],
}
# Just enough of a page. A select has the options of its HTML, as in a browser.
PAGE = """
const nothing = () => {};
globalThis.matchMedia = () => ({ matches: false, addEventListener: nothing });
globalThis.localStorage = { getItem: () => null };
globalThis.document = { documentElement: { dataset: {} }, addEventListener: nothing };
globalThis.addEventListener = nothing;
class Select {
  set innerHTML(html) {
    this.html = html;
    this.options = [...html.matchAll(/<option value="([^"]*)"([^>]*)>([^<]*)/g)]
      .map(([, value, rest, name]) =>
        ({ value, name, selected: rest.includes("selected") }));
    this.at = Math.max(0, this.options.findIndex((o) => o.selected));
  }
  get value() { return this.options[this.at]?.value ?? ""; }
  set value(value) { this.at = this.options.findIndex((o) => o.value === value); }
  get shown() { return this.options[this.at]?.name; }
}
const model = new Select();
"""


def page(code, lists=LISTS):
    """What ``code`` logs as JSON, with the scripts of the page around it."""
    if not shutil.which("node"):
        pytest.skip("needs node")
    names = ("core.js", "new-task.js", "panel.js")
    scripts = "\n".join(
        (STATIC / n).read_text().replace('"use strict";', "") for n in names
    )
    state = {
        "models": lists, "projects": [], "tasks": [],
        "settings": {"default_agent": "claude", "decision_mode": "auto"},
    }
    out = subprocess.run(
        ["node", "-"],
        input=f"{PAGE}{scripts}\nstate = {json.dumps(state)};\n{code}",
        capture_output=True, text=True, timeout=30,
    )
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def test_the_current_models_come_first_and_the_older_under_more_models():
    html = page('fillModels(model, ""); console.log(JSON.stringify(model.html));')
    current, older = html.split('<optgroup label="More models" data-more>')
    assert re.findall(r">([^<]+)</option>", current) == ["Default", "Opus 5.6"]
    assert re.findall(r">([^<]+)</option>", older) == ["Opus 5.5"]
    assert "Other" not in html


def test_the_aliases_have_no_more_models():
    lists = {"claude": catalog.FALLBACK, "codex": []}
    html = page('fillModels(model, ""); console.log(JSON.stringify(model.html));', lists)
    assert re.findall(r'value="([^"]*)"', html) == ["", *models.ALIASES]
    assert "optgroup" not in html


@pytest.mark.parametrize("name", ["claude-opus-4-1", "my-gateway/opus", "gpt-a"])
def test_a_stored_model_outside_the_list_survives_the_form(name):
    """Also when the list is read anew while the form is open."""
    found = page(f"""
      fillModels(model, "claude", {json.dumps(name)});
      const first = [model.value, model.shown];
      state.models = {{ ...state.models, claude: state.models.claude.slice(0, 1) }};
      fillModels(model, "claude", {json.dumps(name)});
      console.log(JSON.stringify([first, [model.value, model.shown]]));""")
    assert found == [[name, f"{name} (not in the list)"]] * 2


def test_an_old_spelling_of_an_alias_is_in_the_list():
    found = page("""fillModels(model, "claude", "Opus");
      console.log(JSON.stringify([model.value, model.shown]));""")
    assert found == ["Opus", "Opus 5.6"]


def test_the_agent_decides_which_models_there_are():
    found = page("""
      const seen = [];
      const as = (agent) => {
        fillModels(model, agent, "opus");
        seen.push([model.value, model.options.map((o) => o.value)]);
      };
      for (const agent of ["claude", "codex", "either"]) as(agent);
      model.value = "claude-opus-5-5";
      for (const agent of ["codex", "claude"]) as(agent);
      console.log(JSON.stringify(seen));""")
    claude = ["", "opus", "claude-opus-5-5"]
    assert [value for value, _ in found] == ["opus", "", "opus", "", "claude-opus-5-5"]
    assert found[0][1] == found[2][1] == claude
    assert "gpt-a" in found[1][1] and "claude-opus-5-5" not in found[1][1]


def names_in(html):
    return re.findall(r'<(?:select|input|textarea)\b[^>]*?name="(\w+)"', html)


def test_agent_model_and_effort_stand_together():
    html = (STATIC / "index.html").read_text()
    names = names_in(html)
    at = names.index("default_agent")
    assert names[at:at + 3] == ["default_agent", "model", "effort"], "Settings"
    at = names.index("agent")
    assert names[at:at + 4] == ["agent", "model", "effort", "budget"], "New task"
    tab = page("""console.log(JSON.stringify(settingsFieldsHtml({ id: "a", status: "queued",
      project_dir: "/p", model: null })));""")
    rows = [names_in(row) for row in tab.split('<div class="fields')]
    at = rows.index(["agent", "model", "effort"])
    assert rows[at + 1][0] == "priority"


def test_no_model_is_typed():
    html = (STATIC / "index.html").read_text()
    assert not re.search(r'<input[^>]*name="(draft_)?model"', html)
    for file in STATIC.glob("*.js"):
        text = file.read_text()
        assert not re.search(r'<input[^>]*name="(draft_)?model"', text), file.name
        assert "full model name" not in text.lower(), file.name
