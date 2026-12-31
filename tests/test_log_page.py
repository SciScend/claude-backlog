"""What the tab Log and Live runs say about the waits of an attempt."""

import shutil

import pytest

from test_new_task_page import run

pytestmark = pytest.mark.skipif(not shutil.which("node"), reason="needs node")

WAIT = "{time: 1, event: 'wait', reason: 'reserve'}, {time: 2, event: 'wait-end'}"


@pytest.mark.parametrize("rows, running, said", [
    (WAIT, "false", "Stopped while it waited"),
    (WAIT, "true", "Goes on"),
    (WAIT + ", {time: 3, event: 'session'}", "false", "Goes on"),
], ids=["stopped", "still runs", "went on"])
def test_the_end_of_a_wait(rows, running, said):
    html = run(f"""
const activity = new Activity("t-1");
for (const row of [{rows}]) activity.add(row);
activity.running = {running};
console.log(JSON.stringify(activityRows(activity, 10)[1][1]));""")
    assert f"<p>{said}</p>" in html
