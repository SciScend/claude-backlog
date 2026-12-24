"""What the page says when I start the queue or change a limit: all scripts of the page,
run with node on a stand-in for the browser (page.py)."""

import json
import shutil

import pytest

from claude_backlog import tasks
from page import run_page
from test_server import client  # noqa: F401 (a fixture)

pytestmark = pytest.mark.skipif(not shutil.which("node"), reason="needs node")


@pytest.fixture
def board(client, conn, plain_dir):  # noqa: F811
    """One task in the queue, and nothing runs."""
    tasks.create(conn, "Goal", plain_dir)
    return {"state": client.get("/api/state").json(), "details": {}}


def answer(**fields):
    """The page gets this answer when it starts the queue."""
    fields = {"started": True, "running": True, "message": "The words.", **fields}
    return f"reply = (m, path) => path === '/api/run' ? {json.dumps(fields)} : undefined;"


@pytest.mark.parametrize("running", [True, False])
def test_run_now_says_what_the_service_answers(board, running):
    said, looks, sent = run_page(board, answer(started=running, running=running) + """
await press("#run-now");
return [said, $$("#toasts .toast").at(-1).className, sent.map(([, path]) => path)];""")
    assert said == ["The words."]
    assert ("error" in looks) == (not running)
    assert sent == ["/api/run"]


def test_run_until_says_it_too(board):
    said, sent = run_page(board, answer(started=False, running=False) + """
$("#run-until").value = "07:30";
closeMenu = () => {};
await press("#run-until-go");
return [said, sent];""")
    assert said == ["The words."]
    assert sent == [["POST", "/api/run", {"until": "07:30"}]]


@pytest.mark.parametrize("trigger, stop_mode, shown", [
    ("away", None, True), ("away", "after", True), ("away", "now", False),
    ("run-now", None, False), ("run-now", "after", False),
])
def test_keep_running_is_there_when_it_can_do_it(board, trigger, stop_mode, shown):
    board["state"]["runner"].update(state="stopping" if stop_mode else "running",
                                    trigger=trigger, stop_mode=stop_mode)
    got = run_page(board, """
return [!$("#keep-running").hidden, !$("#run-split").hidden,
  paletteActions().some((a) => a.name.startsWith("Keep running"))];""")
    assert got == [shown] * 3
