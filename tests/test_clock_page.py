"""The two modes of "5 hours" in the menu and in Settings, the mark of the clock and what
the page says while a task waits for it (design section 3, "The menu"). All scripts of the
page, run with node (page.py)."""

import copy
import shutil

import pytest

from claude_backlog import tasks
from page import run_page
from test_server import client  # noqa: F401 (a fixture)

pytestmark = pytest.mark.skipif(not shutil.which("node"), reason="needs node")

MINUTE = 60
AUTOMATIC = "Automatic, the next task waits while the usage is ahead of the clock"
BY_HAND = "Set by you until you go back to automatic"
WHY = "83% of the 5 hours is used, but only 36% of their time has passed"

# The service keeps what it is sent.
SERVICE = r"""
reply = async (method, path, data) => {
  if (method !== "PUT") return undefined;
  const settings = { ...board.state.settings, ...data };
  const own = Object.keys(data).filter((name) => data[name] != null);
  board.state = { ...board.state, settings, settings_saved: own };
  return { settings: board.state.settings };
};
const saves = () => sent.filter(([method]) => method === "PUT").map(([, , data]) => data);
const mark = $("#clock-mark"), handle = $('[data-mark="window_limit"]');
const words = (el) => el.textContent.replace(/\s+/g, " ").trim();
const rounded = (left) => Math.round(parseFloat(left) * 10) / 10;
const place = () => (mark.hidden ? null : rounded(mark.style.left));
const phoneClock = () => $$("#usage-line .clock")
  .map((el) => rounded(el.getAttribute("style").replace("left:", "")));
const stripes = (name) => {
  const zone = $(`.meter-row[data-bar="${name}"] .kept`);
  return zone.hidden ? null : zone.style.clipPath;
};
const control = () => ({ clock: place(), stripes: stripes("window"),
  phone: phoneClock(), at: handle.style.left,
  manual: handle.classList.contains("manual"), button: !$("#window-auto").hidden,
  text: words($("#window-now")), how: $("#window-now").title });
"""


@pytest.fixture
def board(client):  # noqa: F811
    """On automatic; 83% of the 5 hours is used after 36% of their time."""
    state = copy.deepcopy(client.get("/api/state").json())
    state["settings"].update(window_limit=None, keep=None)
    now = state["now"]
    state["usage"] = {"error": None, "usage": {
        "five_hour_pct": 83, "five_hour_resets": now + 192 * MINUTE,
        "weekly_pct": 10, "weekly_resets": None,
        "next_task": {"allowed": False, "code": "ahead", "clock": 36, "clock_at": now,
                      "starts_at": now + 141 * MINUTE}}}
    return {"state": state, "details": {}}


@pytest.fixture
def held(board):
    """The queue runs, and its next task waits for the clock."""
    state = board["state"]
    state["runner"].update(state="running", trigger="run-now", tasks=[], clock_held={
        "claude": {"code": "ahead", "starts_at": state["now"] + 141 * MINUTE,
                   "used": 83, "clock": 36}})
    return board


def page(board, end):
    return run_page(board, SERVICE + end)


# --- the two modes ----------------------------------------------------------------------


def test_automatic_has_the_clock_and_no_button(board):
    assert page(board, "return control();") == {
        "clock": 36, "stripes": "inset(0 0 0 80%)", "phone": [36], "at": "80%",
        "manual": False, "button": False,
        "text": "Keep for me 20%", "how": AUTOMATIC}


@pytest.mark.parametrize("value", [80, 60, 100])
def test_by_hand_has_the_button_and_the_clock(board, value):
    board["state"]["settings"]["window_limit"] = value
    assert page(board, "return control();") == {
        "clock": 36, "phone": [36], "at": f"{value}%",
        "stripes": None if value == 100 else f"inset(0 0 0 {value}%)",
        "manual": True, "button": True,
        "text": f"Keep for me {100 - value}%", "how": BY_HAND}


def test_moving_the_handle_and_the_button_change_the_mode(board):
    by_hand, automatic, sent, focus = page(board, """
handle.dispatchEvent(new Event("keydown", { key: "ArrowDown", bubbles: true }));
handle.dispatchEvent(new Event("keydown", { key: "Enter", bubbles: true }));
await settle();
const byHand = control();
$("#window-auto").focus();
await press("#window-auto");
return [byHand, control(), saves(), document.activeElement.id];""")
    assert (by_hand["clock"], by_hand["at"], by_hand["manual"], by_hand["button"]) == (
        36, "81%", True, True)
    assert (automatic["clock"], automatic["at"], automatic["manual"],
            automatic["button"]) == (36, "80%", False, False)
    assert sent == [{"window_limit": 81}, {"window_limit": None}]
    assert focus == "window-now"  # the button is gone


def test_the_button_is_that_of_the_week(board):
    same, icons = page(board, """
const [a, b] = [$("#window-auto"), $("#keep-auto")];
const alike = (name) => a.getAttribute(name) === b.getAttribute(name);
return [["title", "aria-label", "class"].map(alike),
  [a, b].map((el) => $("path", el).attrs.get("d"))];""")
    assert same == [True] * 3
    assert icons[0] == icons[1]


def test_screen_readers_hear_the_mode_and_the_clock(board):
    before, after = page(board, """
const heard = () => [handle.getAttribute("aria-valuetext"),
  handle.getAttribute("aria-valuenow"), mark.getAttribute("role"),
  mark.getAttribute("aria-label") === mark.title, mark.title];
const before = heard();
board.state.settings.window_limit = 70; await update();
return [before, heard()];""")
    passed = "36% of the time of the 5 hours has passed."
    assert before == ["Keep for me 20%, automatic", "20", "img", True,
                      passed + " The next task starts when not more than that is used."]
    # By hand the clock holds nothing.
    assert after == ["Keep for me 30%, set by you", "30", "img", True, passed]


# --- the mark ---------------------------------------------------------------------------


@pytest.mark.parametrize("minutes, shown", [(0, 36), (96, 68), (191.9, 100), (192, None)])
def test_the_mark_moves_on_between_the_readings(board, minutes, shown):
    board["state"]["now"] += minutes * MINUTE
    assert page(board, "return place();") == shown


@pytest.mark.parametrize("figures", [
    {"next_task": {"allowed": True, "code": None, "clock": None, "clock_at": 1,
                   "starts_at": None}, "five_hour_resets": None},  # it has not begun
    {"next_task": None}, {"next_task": {"clock": None}}])
def test_without_an_open_window_there_is_no_mark(board, figures):
    board["state"]["usage"]["usage"].update(figures)
    assert page(board, "return [place(), phoneClock(), handle.style.left];") == [
        None, [], "80%"]


def test_without_a_reading_there_is_no_mark(board):
    board["state"]["usage"] = {"error": "no figures", "usage": None}
    assert page(board, "return [place(), handle.style.left];") == [None, "80%"]


@pytest.mark.parametrize("left, shown", [(7, 0), (3.5, 50), (0.7, 90), (0, None),
                                         (None, None)])
def test_the_week_has_a_clock_too(board, left, shown):
    now = board["state"]["now"]
    board["state"]["usage"]["usage"]["weekly_resets"] = (
        None if left is None else now + left * 86400)
    got, phone = page(board, """
const week = $("#week-clock");
return [week.hidden ? null : [rounded(week.style.left), week.title], phoneClock()];""")
    assert got == (None if shown is None else [
        shown, f"{shown}% of the time of the week has passed."])
    assert phone == [36, *([] if shown is None else [shown])]


# --- a held queue -----------------------------------------------------------------------


HELD = """[$$("#clock-held p").map((p) => [p.textContent, p.title]),
  $("#clock-held").hidden, statusLine()]"""


def test_the_menu_says_when_the_next_task_starts(held):
    at, lines, hidden, status = page(held, f"""
const at = when(board.state.now + 141 * 60);
return [at, ...{HELD}];""")
    assert lines == [[f"Next task starts at about {at}", WHY + "."]] and not hidden
    assert status == f"Next task starts at about {at}: {WHY}."


def test_the_place_that_is_free_says_it_too(held, client, conn, plain_dir):  # noqa: F811
    tasks.create(conn, "Goal", plain_dir)
    held["state"]["tasks"] = client.get("/api/state").json()["tasks"]
    at, text = page(held, "return [when(board.state.now + 141 * 60), freePlace(1).text];")
    assert text == f"Next task starts at about {at}. {WHY}."


def test_codex_is_named(held):
    held["state"]["runner"]["clock_held"] = {"codex": {
        "code": "ahead", "starts_at": held["state"]["now"] + 60, "used": 60.4,
        "clock": 60.2}}
    at, lines, _, status = page(held, f"return [when(board.state.now + 60), ...{HELD}];")
    why = "60.4% of the 5 hours of Codex is used, but only 60.2% of their time has passed"
    assert lines == [[f"Next Codex task starts at about {at}", why + "."]]
    assert status == f"Next Codex task starts at about {at}: {why}."


def test_usage_that_cannot_be_read_is_said(held):
    held["state"]["runner"]["clock_held"]["claude"] = {
        "code": "unreadable", "starts_at": None, "used": None, "clock": None}
    lines, _, status = page(held, f"return {HELD};")
    assert lines[0][0] == "Next task waits for the usage"
    assert status == ("Next task waits for the usage: the usage cannot be read now. "
                      "It is asked for again every minute.")


@pytest.mark.parametrize("why", ["nothing is held", "by hand"])
def test_nothing_is_said_when_nothing_waits(held, why):
    if why == "by hand":
        held["state"]["settings"]["window_limit"] = 80
    else:
        held["state"]["runner"]["clock_held"] = {}
    assert page(held, f"return {HELD};") == [
        [], True, "Starting the queue with Run now."]


# --- Settings ---------------------------------------------------------------------------


FIELD = """[field.value, field.placeholder, $("#window-how").textContent,
  $("#settings-window-auto").hidden, $("#in-effect dd").textContent]"""


def test_settings_has_the_same_two_modes(board):
    automatic, typed, back, sent = page(board, f"""
location.hash = "#/settings"; route(); await settle();
const field = $("#settings-form").window_limit;
const automatic = {FIELD};
type(field, "30");
const typed = {FIELD};
await saveSettings(); await settle();
await press("#settings-window-auto");
const back = {FIELD};
await saveSettings(); await settle();
return [automatic, typed, back, saves()];""")
    clock = (" The next task waits while more of a window is used than of its time has "
             "passed.")
    stop = "The tasks begin to stop at {}%, because {}% of each window is kept for you."
    on_automatic = ["", "Automatic", f"5 hours: a{AUTOMATIC[1:]}.", True,
                    stop.format(77, 20) + clock]
    assert automatic == back == on_automatic
    assert typed == ["30", "Automatic", f"5 hours: s{BY_HAND[1:]}.", False,
                     stop.format(67, 30)]
    assert sent == [{"window_limit": 70}, {"window_limit": None}]
