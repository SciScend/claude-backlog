"""The page says what is old, cut or failed, and can be used with the keyboard and a
screen reader. All scripts of the page, run with node on a stand-in for the browser
(page.py)."""

import shutil

import pytest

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
