"""The number of "Parallel tasks" in the menu: it saves by itself, once, after the last
click, and the line under it says what runs. All scripts of the page, run with node
(page.py)."""

import copy
import shutil

import pytest

from page import run_page
from test_server import client  # noqa: F401 (a fixture)

pytestmark = pytest.mark.skipif(not shutil.which("node"), reason="needs node")

# The service keeps what it is sent.
STEPPER = r"""
let fails = false;
reply = async (method, path, data) => {
  if (method !== "PUT") return undefined;
  if (fails) return 500;
  board.state = { ...board.state, settings: { ...board.state.settings, ...data } };
  return { settings: board.state.settings };
};
const button = (step) => $(`[data-parallel-step="${step}"]`);
const more = () => button(1).click(), less = () => button(-1).click();
const escape = () =>
  button(1).dispatchEvent(new Event("keydown", { key: "Escape", bubbles: true }));
const shown = () => $("#parallel-now").textContent;
const line = () => $("#parallel-line").textContent;
const saves = () => sent.filter(([method]) => method === "PUT").map(([, , data]) => data);
const rest = async () => { await new Promise((r) => setTimeout(r, 1100)); await settle(); };
"""


@pytest.fixture
def board(client):  # noqa: F811
    state = copy.deepcopy(client.get("/api/state").json())
    state["settings"]["parallel"] = 2
    return {"state": state, "details": {}}


def page(board, end):
    return run_page(board, STEPPER + end)


def test_several_clicks_are_one_save(board):
    got = page(board, """
more(); more(); await update(); // an update of the board leaves the number
const before = [saves(), shown()];
await rest(); await update();
return [before, saves(), shown(), balloonsNow(), said];""")
    assert got == [[[], "4"], [{"parallel": 4}], "4", [["Up to 4 at once"]], []]


@pytest.mark.parametrize("what", [
    "more(); less()",
    'more(); escape()',
])
def test_what_is_taken_back_saves_nothing(board, what):
    assert page(board, f"{what}; await rest(); return [saves(), shown()];") == [[], "2"]


@pytest.mark.parametrize("start, step, end, saved", [
    (1, -1, 1, []), (8, 1, 8, []), (12, 1, 12, []), (12, -1, 11, [{"parallel": 11}])])
def test_the_number_stays_from_1_to_8(board, start, step, end, saved):
    """More than 8 comes from Settings, and here it only goes down."""
    board["state"]["settings"]["parallel"] = start
    got = page(board, f"""
const off = button({step}).getAttribute("aria-disabled");
button({step}).click(); await rest();
return [off, shown(), saves()];""")
    assert got == [str(not saved).lower(), str(end), saved]


def test_a_failed_save_puts_the_number_back(board):
    got = page(board, """
fails = true; more(); await rest();
return [shown(), balloonsNow(), said];""")
    assert got == ["2", [["Not saved", "HTTP 500"]], []]


def test_a_handle_and_the_number_do_not_drop_each_others_save(board):
    got = page(board, """
const mark = $('[data-mark="window_limit"]');
more();
mark.dispatchEvent(new Event("keydown", { key: "ArrowDown", bubbles: true }));
await rest();
return saves().map((data) => Object.keys(data)[0]).sort();""")
    assert got == ["parallel", "window_limit"]


@pytest.mark.parametrize("most, working, waiting, line", [
    (2, 0, 0, "None running"),
    (2, 2, 0, "2 running"),
    (2, 1, 1, "1 running, 1 waiting for a limit"),
    (2, 0, 2, "2 waiting for a limit"),
    (2, 3, 0, "3 running, no new one until fewer than 2 run"),
    (1, 1, 1, "1 running, 1 waiting for a limit, no new one until they end"),
])
def test_the_line_says_what_runs(board, most, working, waiting, line):
    board["state"]["settings"]["parallel"] = most
    waits = [None] * working + ["5-hour"] * waiting
    tasks = [{"task_id": f"t{i}", "waiting": w} for i, w in enumerate(waits)]
    got = page(board, f"""
board.state = {{ ...board.state, runner: {{ ...board.state.runner,
  tasks: {tasks!r}.map((t) => ({{ ...t }})) }} }};
state = board.state; renderParallel();
return line();""".replace("None", "null"))
    assert got == line
