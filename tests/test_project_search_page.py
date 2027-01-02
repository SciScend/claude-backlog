"""The search field of the project menu: what it finds and in which order, its keys, and
that an update of the board leaves it alone. All scripts of the page, run with node on a
stand-in for the browser (page.py)."""

import shutil

import pytest

from page import run_page
from test_server import client  # noqa: F401 (a fixture)

pytestmark = pytest.mark.skipif(not shutil.which("node"), reason="needs node")

# "Notes" and "New notebook" in Bulgarian.
NOTES = "\u0411\u0435\u043b\u0435\u0436\u043a\u0438"
NOTEBOOK = "\u041d\u043e\u0432 \u0431\u0435\u043b\u0435\u0436\u043d\u0438\u043a"

SETUP = """
const projects = (...names) => {
  board.state.projects = names.map((name, i) => (
    { ...board.state.projects[0], dir: `/p/${name}`, name, open: i < 2 ? i + 1 : 0 }));
};
projects("web-shop", "claude-backlog", "blog", "old-backlog",
  "\u0411\u0435\u043b\u0435\u0436\u043a\u0438", "api");
await update();
const field = () => $("#project-find");
const rows = () => $$("#project-menu [data-project]")
  .map((row) => $(".truncate", row).textContent);
const marked = () => $$("#project-menu .active")
  .map((row) => $(".truncate", row).textContent).join();
const key = (name) => {
  const event = new Event("keydown", { key: name, bubbles: true });
  document.activeElement.dispatchEvent(event);
  return event.defaultPrevented;
};
const opened = () => !$("#project-menu").hidden;
const find = async (text) => { await press("#project-button"); type(field(), text); };
"""


@pytest.fixture
def page(client):  # noqa: F811
    state = client.get("/api/state").json()
    state["projects"] = [{"dir": "/p/one", "name": "one", "open": 0}]
    return lambda end: run_page({"state": state, "details": {}}, SETUP + end)


def found(page, names, typed):
    return page(f"projects(...{names!r}); await update(); await find({typed!r});"
                " return rows();")


def test_the_empty_field_has_the_focus_and_the_whole_list(page):
    got = page("""
await press("#project-button");
return [document.activeElement === field(), rows(), marked(),
  $$("#project-menu .menu-label").map((el) => el.textContent)];""")
    assert got == [True, ["All projects", "web-shop", "claude-backlog", "blog",
                          "old-backlog", NOTES, "api"],
                   "All projects", ["Active", "Idle"]]


@pytest.mark.parametrize("names, typed, want", [
    # The characters in this order, not necessarily together, in any case.
    (["web-shop", "blog", "Wash"], "WSH", ["web-shop", "Wash"]),
    (["web-shop", "blog"], "hs", []),
    # The beginning of the name, that of a word, in a row, then anything.
    (["xaxpxi", "rapid", "my-api", "api-docs"], "api",
     ["api-docs", "my-api", "rapid", "xaxpxi"]),
    (["cab", "claude-backlog"], "cb", ["claude-backlog", "cab"]),
    (["xshopx", "webShop"], "shop", ["webShop", "xshopx"]),
    # The best place counts, not the first one.
    (["b-x-acklog", "abc-backlog"], "backlog", ["abc-backlog", "b-x-acklog"]),
    (["api-docs", "api"], "api", ["api", "api-docs"]),
    (["api-two", "api-one"], "api", ["api-two", "api-one"]),
    (["my-project"], "my proj", ["my-project"]),
    ([NOTEBOOK, NOTES], "\u0431\u0435\u043b", [NOTES, NOTEBOOK]),
    # The same letter, in one character or in two.
    (["\u043c\u043e\u0439"], "\u043c\u043e\u0438\u0306", ["\u043c\u043e\u0439"]),
])
def test_what_is_found_and_the_best_first(page, names, typed, want):
    assert found(page, names, typed) == want


def test_the_keys_pick_a_project(page):
    got = page("""
const out = [];
await find("blog");
out.push(rows(), marked(), field().getAttribute("aria-activedescendant"));
key("ArrowDown"); out.push(marked());
key("ArrowUp"); key("ArrowUp"); out.push(marked());
key("ArrowDown");
out.push(key("Enter"), project, opened(), document.activeElement.id);
return out;""")
    assert got == [["blog", "claude-backlog", "old-backlog"], "blog", "project-row-0",
                   "claude-backlog", "old-backlog",
                   True, "/p/blog", False, "project-button"]


def test_escape_and_tab_change_nothing_and_the_field_is_empty_again(page):
    got = page("""
const out = [];
await find("api"); key("Enter");
for (const name of ["Escape", "Tab"]) {
  await find("blog"); key(name);
  out.push(project, opened(), document.activeElement.id);
}
await press("#project-button");
out.push(field().value, marked(), rows().length);
key("ArrowDown"); out.push(marked()); key("Enter");
out.push(project);
return out;""")
    assert got == ["/p/api", False, "project-button"] * 2 + [
        "", "api", 7, "All projects", None]


def test_a_tick_is_on_the_chosen_project_and_the_numbers_on_the_active_ones(page):
    got = page("""
const look = () => $$("#project-menu [data-project]").map((row) => [
  $(".truncate", row).textContent, row.getAttribute("aria-selected") === "true",
  $$(".icon", row).length, $(".count", row)?.textContent || ""]);
projects("one", "two", "three");
await update();
await press("#project-button");
const out = [look()];
key("ArrowDown"); key("Enter");
await press("#project-button"); key("ArrowDown");
out.push(look(), marked());
return out;""")
    # "All projects" has a folder too.
    assert got == [
        [["All projects", True, 2, ""], ["one", False, 0, "1"], ["two", False, 0, "2"],
         ["three", False, 0, ""]],
        [["All projects", False, 1, ""], ["one", True, 1, "1"], ["two", False, 0, "2"],
         ["three", False, 0, ""]],
        "two"]


def test_a_click_in_the_field_keeps_the_list_and_the_arrow_closes_it(page):
    assert page("""
await find("shop");
await press("#project-find");
const out = [opened(), field().value];
await press("#project-close");
return [...out, opened(), project, document.activeElement.id];""") == [
        True, "shop", False, None, "project-button"]


def test_a_click_picks_a_project(page):
    assert page("""
await find("shop");
await press("#project-menu [data-project]");
return [project, opened()];""") == ["/p/web-shop", False]


def test_only_the_list_scrolls_while_it_is_open_and_it_ends_above_the_keyboard(page):
    got = page("""
const box = $("#project-box");
const look = () => [box.shown, $(".side-top").classList.contains("held"),
  box.style.maxHeight];
$("#switcher").getBoundingClientRect = () => ({ left: 12, bottom: 96, width: 215 });
await press("#project-button");
const out = [look()];
visualViewport.height = 400;
visualViewport.dispatchEvent(new Event("resize"));
out.push(look());
visualViewport.height = 150;
visualViewport.dispatchEvent(new Event("resize"));
out.push(look(), [box.style.left, box.style.top, box.style.width]);
key("Escape");
return [...out, look().slice(0, 2)];""")
    assert got == [[True, True, "420px"], [True, True, "292px"], [True, True, "110px"],
                   ["12px", "100px", "215px"], [False, False]]


def test_without_a_match_the_menu_says_so(page):
    got = page("""
const says = () => $("#project-none").textContent;
await find("zzz");
const out = [rows(), says(), field().getAttribute("aria-activedescendant")];
key("ArrowDown"); key("Enter");
out.push(project, opened());
type(field(), ""); out.push(rows().length, says());
return out;""")
    assert got == [[], "No project found.", None, None, True, 7, ""]


def test_an_update_leaves_the_field_and_the_mark(page):
    got = page("""
await find("blog"); key("ArrowDown");
const before = field();
before.setSelectionRange(1, 2);
projects("blog-new", "web-shop", "claude-backlog", "blog");
await update();
return [field() === before, document.activeElement === before, before.value,
  before.selectionStart, rows(), marked(), opened()];""")
    assert got == [True, True, "blog", 1, ["blog", "blog-new", "claude-backlog"],
                   "claude-backlog", True]


def test_only_the_project_menu_has_a_field(page):
    got = page("""
const fields = [];
const plain = Object.getPrototypeOf(element("<div></div>"));
plain.showPopover = plain.hidePopover = () => {};
placeMenu = () => {};
for (const select of $$("select")) {
  select.disabled = false;
  openMenuOf(select);
  fields.push($$("input", openSelect.menu).length);
  menuClosed(openSelect.menu);
}
const others = $$(".menu").filter((menu) => !menu.closest("#project-menu"));
return [fields.length > 3, Math.max(...fields), others.length > 2,
  others.filter((menu) => $('[role="combobox"]', menu)).length,
  $$("#project-menu input").length, field().getAttribute("aria-label")];""")
    assert got == [True, 0, True, 0, 1, "Find a project"]
