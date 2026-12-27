"""What a control of the menu says after a change: in a balloon next to it, for a short
time, and not in a message at the bottom of the page (design section 3, "The menu"). All
scripts of the page, run with node (page.py)."""

import copy
import json
import re
import shutil

import pytest

from claude_backlog import tasks
from claude_backlog.server import STATIC
from page import run_page
from test_server import client  # noqa: F401 (a fixture)

pytestmark = pytest.mark.skipif(not shutil.which("node"), reason="needs node")

# The timers of the page go only when a test lets the time pass. The service keeps what
# it is sent, and on automatic 43.2% of the week is kept.
CLOCK = r"""
const realTimeout = setTimeout;
let time = 0, timers = [];
globalThis.setTimeout = (run, ms = 0) => {
  if (ms < 1000) return realTimeout(run, ms);
  timers.push({ run, at: time + ms });
  return timers.at(-1);
};
globalThis.clearTimeout = (timer) => { timers = timers.filter((t) => t !== timer); };
const pass = async (ms) => {
  time += ms;
  const due = timers.filter((t) => t.at <= time);
  timers = timers.filter((t) => t.at > time);
  for (const timer of due) timer.run();
  await settle();
};
let fails = false, wait = null;
reply = async (method, path, data) => {
  if (method !== "PUT") return undefined;
  const failing = fails;
  if (wait) await wait;
  if (failing) return 500;
  const settings = { ...board.state.settings, ...data };
  const shares = settings.keep == null ? { mode: "auto", kept: 43.2 }
    : { mode: "fixed", kept: settings.keep };
  const usage = board.state.usage.usage && { ...board.state.usage.usage, shares };
  board.state = { ...board.state, settings, usage: { ...board.state.usage, usage } };
  return { settings };
};
// The service answers a save only when the given function is called.
const holdSaves = () => {
  let go;
  wait = new Promise((r) => { go = r; });
  return async () => { wait = null; go(); await settle(); };
};
const key = async (name, ...keys) => {
  const mark = $(`[data-mark="${name}"]`);
  for (const k of keys) mark.dispatchEvent(new Event("keydown", { key: k, bubbles: true }));
  await settle();
};
const step = async (by) => {
  await press(`[data-parallel-step="${by}"]`);
  await pass(1000);
};
const phone = () => { matchMedia = () => ({ matches: true, addEventListener() {} }); };
const looks = () => $$("#balloons .balloon").map((el) => el.className);
const marksOf = (icons) => icons.map((i) => i.attrs.get("d"));
"""

# FIVE_UP keeps more for me, FIVE_DOWN gives the tasks more room.
FIVE_DOWN = 'await key("window_limit", "ArrowDown", "Enter");'
FIVE_UP = 'await key("window_limit", "ArrowUp", "Enter");'
KEEP_UP = 'await key("keep", "ArrowUp", "Enter");'
KEEP_DOWN = 'await key("keep", "ArrowDown", "Enter");'
AUTOMATIC = 'await press("#keep-auto");'
FIVE_AUTOMATIC = 'await press("#window-auto");'
MORE, LESS = "await step(1);", "await step(-1);"
MENU_AWAY = 'await press(".menu-away");'
HEAD_AWAY = 'await press(".head [data-away]");'
BY_YOU = "Set by you until the weekly reset"
BY_ITSELF = "Automatic, goes down about 14% a day"
FIVE_BY_YOU = "Set by you until you go back to automatic"
BY_THE_CLOCK = "Automatic, the next task waits while the usage is ahead of the clock"
RUN_NOW = "Press Run now to go on with the queue"


@pytest.fixture
def board(client):  # noqa: F811
    state = copy.deepcopy(client.get("/api/state").json())
    state["settings"].update(window_limit=80, keep=30, parallel=2, away_enabled=False)
    state["usage"] = {"error": None, "usage": {
        "five_hour_pct": 20, "weekly_pct": 10, "five_hour_resets": None,
        "weekly_resets": None, "shares": {"mode": "fixed", "kept": 30}}}
    return {"state": state, "details": {}}


@pytest.fixture
def waiting(board, client, conn, plain_dir):  # noqa: F811
    """The queue has stopped and a task waits in it."""
    tasks.create(conn, "Goal", plain_dir)
    board["state"]["tasks"] = client.get("/api/state").json()["tasks"]
    return board


def page(board, end):
    return run_page(board, CLOCK + end)


def told(board, change, ms):
    """The balloons after the change, just before their time is over, and after it; and
    the messages."""
    return page(board, f"""
{change}
const now = balloonsNow(), tick = marksOf($$("#balloons path"));
await pass({ms - 1}); const last = balloonsNow();
await pass(1);
return [now, last, balloonsNow(), tick.every((d) => d === ICONS["tick-circle"]), said];""")


@pytest.mark.parametrize("change, lines, ms", [
    (FIVE_UP, ["Keep for me 21%", FIVE_BY_YOU], 3000),
    (FIVE_AUTOMATIC, ["Keep for me 20%", BY_THE_CLOCK], 3000),
    (KEEP_UP, ["Keep for me 31%", BY_YOU], 3000),
    (AUTOMATIC, ["Keep for me 43%", BY_ITSELF], 3000),
    (MORE, ["Up to 3 at once"], 1000),
    (LESS, ["One at a time"], 1000),
    (MENU_AWAY, ["On"], 1000),
    (HEAD_AWAY, ["On"], 1000),
])
def test_a_change_is_confirmed_at_its_control(board, change, lines, ms):
    assert told(board, change, ms) == [[lines], [lines], [], True, []]


def test_away_can_be_turned_off(board):
    board["state"]["settings"]["away_enabled"] = True
    assert told(board, HEAD_AWAY, 1000) == [[["Off"]], [["Off"]], [], True, []]


@pytest.mark.parametrize("change, lines", [
    (FIVE_DOWN, ["Keep for me 19%", RUN_NOW]),
    (KEEP_DOWN, ["Keep for me 29%", RUN_NOW]),
    (MORE, ["Up to 3 at once", RUN_NOW]),
])
def test_more_room_says_to_press_run_now(waiting, change, lines):
    assert told(waiting, change, 4000) == [[lines], [lines], [], True, []]


@pytest.mark.parametrize("change, lines, ms", [
    (FIVE_UP, ["Keep for me 21%", FIVE_BY_YOU], 3000),
    (FIVE_AUTOMATIC, ["Keep for me 20%", BY_THE_CLOCK], 3000),
    (KEEP_UP, ["Keep for me 31%", BY_YOU], 3000),
    (LESS, ["One at a time"], 1000),
])
def test_less_room_does_not(waiting, change, lines, ms):
    assert told(waiting, change, ms) == [[lines], [lines], [], True, []]


SHOWN = """[$('[data-mark="window_limit"]').style.left, $('[data-mark="keep"]').style.left,
  $("#keep-auto").hidden, $("#window-auto").hidden, $("#parallel-now").textContent,
  $(".menu-away").getAttribute("aria-pressed")]"""


@pytest.mark.parametrize(
    "change", [FIVE_UP, FIVE_AUTOMATIC, KEEP_UP, AUTOMATIC, MORE, MENU_AWAY, HEAD_AWAY])
def test_an_error_is_red_and_the_saved_value_comes_back(board, change):
    got = page(board, f"""
fails = true;
const shown = () => JSON.stringify({SHOWN});
const before = shown();
{change}
const now = [balloonsNow(), looks()], same = shown() === before;
await pass(5999); const last = balloonsNow().length;
await pass(1);
return [now, same, last, balloonsNow(), said];""")
    assert got == [[[["Not saved", "HTTP 500"]], ["balloon error"]], True, 1, [], []]


# The button is gone once it has worked.
AGAIN = {AUTOMATIC: 'await backToAutomatic("keep"); await settle();',
         FIVE_AUTOMATIC: 'await backToAutomatic("window_limit"); await settle();'}


@pytest.mark.parametrize("change, name", [
    (FIVE_UP, "5 hours"), (FIVE_AUTOMATIC, "5 hours"),
    (KEEP_UP, "Week"), (AUTOMATIC, "Week"),
    (MORE, "Parallel tasks"), (MENU_AWAY, "Start when away")])
def test_in_the_closed_menu_only_an_error_is_told_as_a_message(board, change, name):
    got = page(board, f"""
phone(); openSide(false);
{change}
const good = [balloonsNow(), [...said]];
fails = true;
{AGAIN.get(change, change)}
return [good, balloonsNow(), said, $$("#toasts .error").length];""")
    assert got == [[[], []], [], [f"{name}: not saved. HTTP 500"], 1]


def test_the_open_menu_of_the_phone_has_the_balloon(board):
    got = page(board, f"""
phone(); openSide(true); fails = true;
{FIVE_UP}
const open = [balloonsNow().length, said.length];
openSide(false); // before the error could be read
return [open, balloonsNow(), said];""")
    assert got == [[1, 0], [], ["5 hours: not saved. HTTP 500"]]


def test_an_error_behind_a_dialog_is_a_message(board):
    got = page(board, f"""
const go = holdSaves(); fails = true;
{FIVE_UP}
openPalette(); await go();
return [balloonsNow(), said];""")
    assert got == [[], ["5 hours: not saved. HTTP 500"]]


@pytest.mark.parametrize("name", ["window_limit", "keep"])
@pytest.mark.parametrize("failing", [False, True])
def test_a_new_move_takes_the_place_of_the_old_balloon(board, name, failing):
    got = page(board, f"""
fails = {json.dumps(failing)};
await key("{name}", "ArrowUp", "Enter");
const first = balloonsNow().length;
fails = false;
await key("{name}", "ArrowUp");
const value = $('[data-mark="{name}"]').parentElement.querySelector(".meter-value");
const moving = [balloonsNow(), value.hidden];
await key("{name}", "Enter");
const second = balloonsNow();
await pass(999); // the first one's time does not end the second one
return [first, moving, second.length, balloonsNow().length, value.hidden, said];""")
    assert got == [1, [[], False], 1, 1, True, []]


def test_a_drag_and_a_click_take_the_old_balloon_away(board):
    got = page(board, f"""
const mark = $('[data-mark="window_limit"]');
mark.setPointerCapture = () => {{}};
{FIVE_DOWN}
mark.dispatchEvent(new Event("pointerdown", {{ button: 0, clientX: 0 }}));
const dragged = balloonsNow();
mark.dispatchEvent(new Event("lostpointercapture"));
{MORE}
const more = balloonsNow();
await press('[data-parallel-step="1"]');
const clicked = balloonsNow();
await pass(1000);
const again = balloonsNow();
{HEAD_AWAY} {HEAD_AWAY}
return [dragged, more, clicked, again, balloonsNow().at(-1)];""")
    assert got == [[], [["Up to 3 at once"]], [], [["Up to 4 at once"]], ["Off"]]


@pytest.mark.parametrize("end, lines", [
    ("Escape", [["Not saved", "HTTP 500"]]), ("Enter", [["Keep for me 22%", FIVE_BY_YOU]])])
def test_a_result_waits_while_the_control_is_changed_again(board, end, lines):
    """A new save makes it out of date; without one it must not get lost."""
    got = page(board, f"""
const go = holdSaves(); fails = true;
{FIVE_UP}
fails = false;
await key("window_limit", "ArrowUp"); await go();
const during = balloonsNow();
await key("window_limit", "{end}");
return [during, balloonsNow(), said];""")
    assert got == [[], lines, []]


def test_an_update_neither_hides_nor_repeats_a_balloon(board):
    got = page(board, f"""
{KEEP_UP}
const el = $("#balloons .balloon");
await pass(1500); await update(); render();
const same = $("#balloons .balloon") === el, there = balloonsNow().length;
await pass(1500); const over = balloonsNow().length;
await update(); render();
return [same, there, over, balloonsNow().length];""")
    assert got == [True, 1, 0, 0]


def test_from_the_palette_the_answer_is_a_message(board):
    got = page(board, """
const away = () => paletteActions().find((a) => a.name.startsWith("Start when I am away"));
await away().go(); await settle();
fails = true; await away().go(); await settle();
return [balloonsNow(), said];""")
    assert got == [[], ["The queue will start when you are away.", "HTTP 500"]]


def test_automatic_without_a_reading_is_told_at_the_text(board):
    board["state"]["usage"] = {"error": "no figures", "usage": None}
    got = page(board, """
await press("#keep-auto");
return [balloonsNow(), balloons.keep.at.id, $('[data-mark="keep"]').hidden];""")
    assert got == [[["Keep for me -", BY_ITSELF]], "keep-now", True]


@pytest.mark.parametrize("control, size, place", [
    # over the control, in the middle of it
    ((100, 400, 20, 16), (80, 20), ("70px", "374px")),
    # not past the edges of the menu, which is 240 px wide
    ((0, 400, 6, 16), (120, 40), ("6px", "354px")),
    ((230, 400, 6, 16), (120, 40), ("114px", "354px")),
    # under it where there is no room
    ((100, 10, 20, 30), (80, 20), ("70px", "46px")),
])
def test_the_balloon_stays_in_the_menu(board, control, size, place):
    got = page(board, f"""
const box = (left, top, width, height) =>
  ({{ left, top, right: left + width, bottom: top + height, width, height }});
$("#side").getBoundingClientRect = () => box(0, 0, 240, 900);
const at = $("#parallel-step"), el = document.createElement("div");
at.getBoundingClientRect = () => box(...{list(control)});
[el.offsetWidth, el.offsetHeight] = {list(size)};
placeBalloon({{ el, at }});
return [el.style.left, el.style.top, el.style.maxWidth];""")
    assert got == [*place, "228px"]


def test_screen_readers_hear_the_balloons():
    html = (STATIC / "index.html").read_text()
    tag = re.search(r'<div[^>]* id="balloons"[^>]*>', html).group(0)
    assert 'aria-live="polite"' in tag and "aria-hidden" not in tag


def test_keep_for_me_is_a_text(board):
    got = page(board, """
const text = $("#keep-now"), fields = $$("form, input", text.closest(".limits"));
return [text.localName, text.title, text.textContent.trim(), fields.length];""")
    assert got == ["span", BY_YOU, "Keep for me 30%", 0]
