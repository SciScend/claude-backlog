"""The handles on the usage bars of the menu: a move saves by itself, once, and what is
not a move saves nothing. All scripts of the page, run with node (page.py)."""

import copy
import shutil

import pytest

from page import run_page
from test_server import client  # noqa: F401 (a fixture)

pytestmark = pytest.mark.skipif(not shutil.which("node"), reason="needs node")

# A bar is 100 px wide, so a pixel is a percent. The service keeps what it is sent.
HANDLES = r"""
let fails = false, answer = null; // when true, a save waits until answer() is called
reply = async (method, path, data) => {
  if (method !== "PUT") return undefined;
  if (answer) await new Promise((r) => { answer = r; });
  if (fails) return 500;
  board.state = { ...board.state, settings: { ...board.state.settings, ...data } };
  return { settings: board.state.settings };
};
const handle = (key) => {
  const mark = $(`[data-mark="${key}"]`);
  mark.parentElement.getBoundingClientRect = () => ({ width: 100 });
  mark.setPointerCapture = () => {};
  const send = (type, more) =>
    mark.dispatchEvent(new Event(type, { bubbles: true, ...more }));
  return {
    send,
    down: () => { mark.focus(); send("pointerdown", { button: 0, clientX: 0 }); },
    move: (x) => send("pointermove", { clientX: x }),
    up: () => send("lostpointercapture"),
    key: (...names) => names.forEach((name) => send("keydown", { key: name })),
    at: () => mark.style.left,
  };
};
const saves = () => sent.filter(([method]) => method === "PUT").map(([, , data]) => data);
const rest = async () => { await new Promise((r) => setTimeout(r, 1100)); await settle(); };
const five = handle("window_limit"), week = handle("keep");
"""


@pytest.fixture
def board(client):  # noqa: F811
    """Both are automatic: the 5-hour ceiling is 80, and 43.2% of the week is kept."""
    state = copy.deepcopy(client.get("/api/state").json())
    state["settings"].update(window_limit=None, keep=None)
    state["usage"] = {"error": None, "usage": {
        "five_hour_pct": 20, "weekly_pct": 10, "five_hour_resets": None,
        "weekly_resets": None, "shares": {"mode": "auto", "kept": 43.2}}}
    return {"state": state, "details": {}}


def page(board, end):
    return run_page(board, HANDLES + end)


@pytest.mark.parametrize("name, saved, place", [
    ("five", {"window_limit": 70}, "70%"), ("week", {"keep": 53}, "47%")])
def test_a_drag_saves_once_at_the_release(board, name, saved, place):
    got = page(board, f"""
{name}.down(); {name}.move(-4); {name}.move(-10); await rest();
const during = saves();
{name}.up(); await settle(); await update();
return [during, saves(), {name}.at()];""")
    assert got == [[], [saved], place]


@pytest.mark.parametrize("name", ["five", "week"])
@pytest.mark.parametrize("what", [
    "X.down(); X.up()",
    "X.down(); X.move(-10); X.move(0); X.up()",
    'X.down(); X.move(-10); X.key("Escape"); X.move(-20); X.up()',
    'X.down(); X.move(-10); X.send("pointercancel"); X.up()',
    'X.key("ArrowUp", "ArrowDown")',
    'X.key("ArrowUp", "ArrowUp", "Escape")',
])
def test_what_is_not_a_move_saves_nothing(board, name, what):
    got = page(board, f"""
const before = {name}.at();
{what.replace("X", name)}; await rest();
return [saves(), {name}.at() === before];""")
    assert got == [[], True]


def test_the_arrow_keys_save_after_the_last_one(board):
    got = page(board, """
for (let i = 0; i < 5; i++) {
  week.key("ArrowUp");
  await new Promise((r) => setTimeout(r, 300));
}
await update(); // an update of the board leaves the handle where it is
const before = [saves(), week.at()];
await rest();
return [before, saves(), week.at()];""")
    assert got == [[[], "52%"], [{"keep": 48}], "52%"]


@pytest.mark.parametrize("end", ['five.key("Enter")', 'five.send("blur")'])
def test_enter_and_leaving_save_at_once(board, end):
    got = page(board, f"""
five.key("ArrowUp", "ArrowUp"); {end}; await settle();
const now = saves();
await rest();
return [now, saves()];""")
    assert got == [[{"window_limit": 78}]] * 2  # 22% kept


def test_a_failed_save_puts_the_handle_back(board):
    got = page(board, """
fails = true;
week.down(); week.move(-10); week.up(); await settle();
return [saves(), week.at(), balloonsNow(), said, $("#keep-auto").hidden];""")
    assert got == [[{"keep": 53}], "56.8%", [["Not saved", "HTTP 500"]], [], True]


def test_an_update_leaves_the_handle_during_the_drag_and_the_save(board):
    got = page(board, """
answer = true;
const places = [];
five.down(); five.move(-10); await update(); places.push(five.at());
five.up(); await update(); places.push(five.at());
answer(); await settle(); places.push(five.at());
return [places, saves()];""")
    assert got == [["70%"] * 3, [{"window_limit": 70}]]


@pytest.mark.parametrize("name, key, by_hand, place", [
    ("week", "keep", 53, "56.8%"), ("five", "window_limit", 70, "80%")])
def test_back_to_automatic_comes_after_the_save_of_the_handle(board, name, key, by_hand,
                                                              place):
    got = page(board, f"""
answer = true;
{name}.down(); {name}.move(-10); {name}.up(); await settle();
backToAutomatic("{key}"); await settle();
const held = saves().length, go = answer;
answer = null; go(); await settle(); await settle();
return [held, saves(), {name}.at()];""")
    assert got == [1, [{key: by_hand}, {key: None}], place]


def test_little_room_warns_and_does_not_stop_the_save(board):
    got = page(board, """
const warning = $("#limit-warning"), seen = [warning.hidden];
week.down(); week.move(-52); week.up(); await settle(); seen.push(warning.hidden);
await press("#keep-auto"); await settle(); seen.push(warning.hidden);
return [seen, saves()];""")
    assert got == [[True, False, True], [{"keep": 95}, {"keep": None}]]
