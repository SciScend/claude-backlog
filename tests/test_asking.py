"""Who decides in a task, and a task that stops to ask (design section 6, "Deciding or
asking")."""

import json
import sqlite3

import pytest

from claude_backlog import asking, cli, db, paths, report, settings, tasks
from claude_backlog.server import _state
from test_decisions import NEW, card, detail, settle
from test_runner import (  # noqa: F401  (make_runner is a fixture)
    make_runner,
    resumed,
    run_queue,
    session_rows,
)
from test_server import client, post  # noqa: F401  (client is a fixture)

FORMAT = {"question": "Keep the old format?", "answers": ["Keep both", "Only the new one"],
          "recommended": 1, "why": "Two scripts read it."}
NAME = {"question": "Which name?", "answers": ["a", "b", "c"], "recommended": 3,
        "why": "It is shorter."}
DONE = {"exit": 0, "summary": "Done.\n\n## Choices made\n\n- three\n"}


# --- the mode -----------------------------------------------------------------------


def test_the_mode_is_the_setting_or_the_tasks_own(conn, plain_dir, plan, calls,
                                                  make_runner):  # noqa: F811
    assert settings.get(conn, "decision_mode") == "auto"
    ids = [tasks.create(conn, "x", plain_dir, decision_mode=mode)["id"]
           for mode in (None, "ask", "auto")]

    def modes():
        plan(*[DONE] * 3)
        run_queue(make_runner())
        asks = ["QUESTIONS.json" in (paths.task_dir(i) / "prompt.md").read_text()
                for i in ids]
        ran = [conn.execute("SELECT decision_mode FROM runs WHERE task_id = ? "
                            "ORDER BY id DESC", (i,)).fetchone()[0] for i in ids]
        assert asks == [mode == "ask" for mode in ran]
        return ran

    assert modes() == ["auto", "ask", "auto"]
    settings.update(conn, {"decision_mode": "ask"})
    for i in ids:
        tasks.move(conn, i, "queued")
    (paths.data_dir().parent / "calls.jsonl").unlink()
    assert modes() == ["ask", "ask", "auto"]


def test_a_mode_that_does_not_exist_is_refused(conn, plain_dir):
    with pytest.raises(tasks.TaskError, match="auto, ask"):
        tasks.create(conn, "x", plain_dir, decision_mode="maybe")
    with pytest.raises(ValueError, match="decision_mode"):
        settings.update(conn, {"decision_mode": "maybe"})


def test_the_mode_over_the_api(client, plain_dir):  # noqa: F811
    r = post(client, "/api/tasks", {"prompt": "x", "project_dir": str(plain_dir),
                                    "decision_mode": "ask"})
    t = r.json()["task"]
    assert t["decision_mode"] == "ask"
    for sent, kept in (("auto", "auto"), ("", None)):
        r = client.patch(f"/api/tasks/{t['id']}", json={"decision_mode": sent})
        assert r.json()["task"]["decision_mode"] == kept
    assert client.patch(f"/api/tasks/{t['id']}",
                        json={"decision_mode": "x"}).status_code == 400
    r = client.put("/api/settings", json={"decision_mode": "ask"})
    assert r.json()["settings"]["decision_mode"] == "ask"
    tasks.set_status(client.service.conn(), t["id"], "running")
    assert client.patch(f"/api/tasks/{t['id']}",
                        json={"decision_mode": "ask"}).status_code == 400


def test_the_mode_from_the_command_line_and_in_a_file(conn, plain_dir, tmp_path):
    def added(*args):
        assert cli.main(["add", "-C", str(plain_dir), *args]) == 0
        return max(tasks.list_tasks(conn), key=lambda t: t["position"])

    assert added("x")["decision_mode"] is None
    asks = added("--decisions", "ask", "x")
    assert asks["decision_mode"] == "ask"
    file = tmp_path / "task.md"
    file.write_text(tasks.format_task_file(asks))
    assert "\ndecisions: ask\n" in file.read_text()
    assert added(str(file))["decision_mode"] == "ask"
    assert added("--decisions", "auto", str(file))["decision_mode"] == "auto"
    file.write_text("---\ndecisions: default\n---\nx")
    assert added(str(file))["decision_mode"] is None
    with pytest.raises(tasks.TaskError):
        tasks.parse_task_file("---\ndecisions: perhaps\n---\nx")


def test_a_database_from_before_the_modes(tmp_path):
    path = tmp_path / "old.db"
    old = sqlite3.connect(path, isolation_level=None)
    for version in range(1, 25):
        step = db.MIGRATIONS[version]
        step(old) if callable(step) else old.executescript(step)
    old.execute("UPDATE meta SET schema_version = 24")
    old.execute("INSERT INTO tasks (id, title, prompt, project_dir, status, created_at, "
                "updated_at, questions) VALUES ('t', 't', 'p', '/', 'queued', 1, 1, ?)",
                (json.dumps([{"question": "Q?", "assumption": "A", "blocking": False,
                              "answer": ""}]),))
    old.execute("INSERT INTO runs (task_id, started_at, result) VALUES ('t', 1, 'done')")
    old.close()
    conn = db.connect(path)
    task = tasks.get(conn, "t")
    assert (task["decision_mode"] or settings.get(conn, "decision_mode")) == "auto"
    assert task["questions"][0]["question"] == "Q?"
    assert conn.execute("SELECT decision_mode FROM runs").fetchone()[0] is None
    conn.close()


# --- stopping and going on -------------------------------------------------------------


def test_a_task_stops_to_ask_and_goes_on_with_the_answer(conn, plain_dir, plan, calls,
                                                         make_runner):  # noqa: F811
    t = tasks.create(conn, "one", plain_dir, decision_mode="ask", priority="high")["id"]
    waits = tasks.create(conn, "after", plain_dir, after_task=t)["id"]
    other = tasks.create(conn, "two", plain_dir)["id"]
    plan({"exit": 0, "questions": [FORMAT, NAME], "session_id": "s-1"}, DONE)
    r = make_runner()
    run_queue(r)
    # Its place was free for the next task; the one that starts after it waits.
    assert [c["args"][c["args"].index("--task-key") + 1] for c in calls()] == [t, other]
    assert tasks.get(conn, waits)["status"] == "queued"
    task = tasks.get(conn, t)
    assert (task["status"], task["attempts"], task["finished_at"]) == ("hold", 0, None)
    assert len(tasks.open_blocking(task)) == 2
    assert conn.execute("SELECT result FROM runs WHERE task_id = ?",
                        (t,)).fetchone()[0] == "asked"
    assert "1 waiting for your answer" in r.notes[-1]
    with pytest.raises(tasks.TaskError, match="answer the questions"):
        tasks.move(conn, t, "queued")

    # Some of the answers: it still waits, and they can be changed.
    assert tasks.answer(conn, t, {"0": "Keep both"})["status"] == "hold"
    assert tasks.answer(conn, t, {"0": "Only the new one"})["status"] == "hold"
    task = tasks.answer(conn, t, {"1": "my own\nin two lines"})
    assert (task["status"], task["prompt"]) == ("queued", "one")
    with pytest.raises(tasks.TaskError, match="answered already"):
        tasks.answer(conn, t, {"0": "Keep both"})

    tasks.set_status(conn, waits, "hold")
    plan(DONE, DONE, DONE)
    run_queue(make_runner())
    assert resumed(calls()[-1]) == "s-1"
    assert session_rows(conn, t) == [("fresh", "first attempt"), ("continued", "s-1")]
    assert (paths.task_dir(t) / "ANSWERS.md").read_text() == (
        "# Answers from the user\n\n- Keep the old format?\n  Answer: Only the new one\n"
        "- Which name?\n  Answer: my own\n  in two lines\n")
    task = tasks.get(conn, t)
    assert (task["status"], task["attempts"]) == ("done", 1)
    assert [q["answer"] for q in task["questions"]] == ["Only the new one",
                                                        "my own\nin two lines"]


def test_the_old_file_does_not_stop_the_task_again(conn, plain_dir, plan,
                                                   make_runner):  # noqa: F811
    t = tasks.create(conn, "x", plain_dir, decision_mode="ask")["id"]
    plan({"exit": 0, "questions": [FORMAT]}, {"exit": 0}, DONE)
    run_queue(make_runner())
    assert (paths.task_dir(t) / "QUESTIONS.json").exists()
    tasks.answer(conn, t, {"0": "Keep both"})
    run_queue(make_runner())  # it writes neither a report nor questions
    task = tasks.get(conn, t)
    assert task["status"] == "attention" and "SUMMARY.md" in task["note"]
    assert not (paths.task_dir(t) / "QUESTIONS.json").exists()
    assert len(list(paths.task_dir(t).glob("QUESTIONS-*.json"))) == 1


def test_a_task_can_ask_again(conn, plain_dir, plan, make_runner):  # noqa: F811
    t = tasks.create(conn, "x", plain_dir, decision_mode="ask")["id"]
    plan({"exit": 0, "questions": [FORMAT]},
         {"exit": 0, "questions": [NAME], "summary": True}, DONE)
    run_queue(make_runner())
    tasks.answer(conn, t, {"0": "Keep both"})
    run_queue(make_runner())
    task = tasks.get(conn, t)
    # A report next to questions is set aside: the task is not done.
    assert task["status"] == "hold" and not (paths.task_dir(t) / "SUMMARY.md").exists()
    assert [q["question"] for q in tasks.open_blocking(task)] == [NAME["question"]]
    with pytest.raises(tasks.TaskError, match="answered already"):
        tasks.answer(conn, t, {"0": "Only the new one"})
    tasks.answer(conn, t, {"1": "c"})
    run_queue(make_runner())
    answers = (paths.task_dir(t) / "ANSWERS.md").read_text()
    assert "Answer: Keep both" in answers and "Answer: c" in answers


BROKEN = [
    ("", "empty"), ("{not json", "not valid JSON"), ("[" * 100_000, "not valid JSON"),
    ("[]", "no list of questions"), ("{}", "no list of questions"),
    ('["x"]', "question 1 is not an object"), ("\"" + "x" * 100_000 + "\"", "too long"),
    *[(json.dumps([NAME, {**FORMAT, **change}]), f"question 2 {why}") for change, why in (
        ({"question": " "}, 'has no "question"'), ({"why": None}, 'has no "why"'),
        ({"answers": ["a"]}, "needs 2 to 4"), ({"answers": ["a", "a "]}, "needs 2 to 4"),
        ({"answers": list("abcde")}, "needs 2 to 4"),
        ({"answers": ["a", 1]}, "needs 2 to 4"), ({"answers": "ab"}, "needs 2 to 4"),
        ({"recommended": 3}, "does not say which"),
        ({"recommended": True}, "does not say which"),
        ({"recommended": "Keep both"}, "does not say which"))],
]


@pytest.mark.parametrize("text, why", BROKEN, ids=range(len(BROKEN)))
def test_a_broken_file_is_refused_with_the_reason(tmp_path, text, why):
    (tmp_path / "QUESTIONS.json").write_text(text)
    with pytest.raises(asking.QuestionsError, match=why):
        asking.read(tmp_path, 1.0)


def test_a_file_in_another_encoding_or_a_folder_is_refused(tmp_path):
    path = tmp_path / "QUESTIONS.json"
    path.write_bytes(b'["\xff\xfe"]')
    with pytest.raises(asking.QuestionsError, match="not valid JSON"):
        asking.read(tmp_path, 1.0)
    path.unlink()
    assert asking.read(tmp_path, 1.0) == []
    path.mkdir()
    with pytest.raises(asking.QuestionsError):
        asking.read(tmp_path, 1.0)


def test_a_broken_file_does_not_stop_the_queue(conn, plain_dir, plan,
                                               make_runner):  # noqa: F811
    t = tasks.create(conn, "x", plain_dir, decision_mode="ask")["id"]
    other = tasks.create(conn, "y", plain_dir)["id"]
    plan({"exit": 0, "questions": "[{"}, DONE)
    run_queue(make_runner())
    task = tasks.get(conn, t)
    assert (task["status"], task["questions"]) == ("attention", [])
    assert "wanted to ask you" in task["note"] and "not valid JSON" in task["note"]
    assert tasks.get(conn, other)["status"] == "done"


@pytest.mark.parametrize("mode, step, status", [
    ("auto", {**DONE, "questions": [FORMAT]}, "done"),  # it may not ask
    ("ask", {"exit": 7, "questions": [FORMAT]}, "queued"),  # a limit: it goes on later
])
def test_when_the_file_does_not_count(conn, plain_dir, plan, make_runner,  # noqa: F811
                                      mode, step, status):
    import time
    t = tasks.create(conn, "x", plain_dir, decision_mode=mode)["id"]
    plan(step)
    run_queue(make_runner(), until=time.time() + 60)
    task = tasks.get(conn, t)
    assert (task["status"], task["questions"]) == (status, [])


def test_answers_to_the_draft_stay_apart(conn, plain_dir):
    t = tasks.create(conn, "Do it.", plain_dir)["id"]
    drafted = {"question": "Fast?", "assumption": "Yes", "blocking": False, "answer": ""}
    asked = {**FORMAT, "blocking": True, "answer": "", "asked": 5.0}
    tasks.set_status(conn, t, "hold", questions=json.dumps([drafted, asked]))
    task = tasks.answer(conn, t, {"0": "No"})
    assert task["status"] == "hold" and "- Fast?\n  Answer: No" in task["prompt"]
    task = tasks.answer(conn, t, {"1": "Keep both"})
    assert task["status"] == "queued" and "Keep the old format?" not in task["prompt"]


def test_the_report_of_a_run_names_who_waits():
    from claude_backlog.runner import Attempt
    asked = Attempt("t", "t", 0, "asked", "hold", False, False)
    line = report.summary_line("the queue is empty", [asked])
    assert "1 waiting for your answer" in line and "0 back in the queue" in line


# --- on the board ------------------------------------------------------------------------


def ended(client, folder, mode, summary):  # noqa: F811
    """A task whose last attempt ran in ``mode`` and left ``summary``."""
    conn = client.service.conn()
    t = tasks.create(conn, "p", str(folder))["id"]
    tasks.set_status(conn, t, "done", attempts=1, finished_at=db.now())
    conn.execute("INSERT INTO runs (task_id, started_at, ended_at, result, exit_code, "
                 "decision_mode) VALUES (?, 1, 2, 'done', 0, ?)", (t, mode))
    path = paths.task_dir(t) / "SUMMARY.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(summary)
    return t


def test_only_an_older_report_has_decisions_for_me(client, plain_dir):  # noqa: F811
    old = ended(client, plain_dir, None, NEW)
    assert card(client, old) == (2, True)
    [first, _] = detail(client, old)["decisions"]["questions"]
    assert settle(client, old, first).status_code == 200
    assert len(client.get("/api/settled").json()["settled"]) == 1
    for mode in asking.MODES:
        new = ended(client, plain_dir, mode, NEW)
        assert card(client, new) == (0, False)
        found = detail(client, new)
        assert found["task"]["needs"] is None
        assert found["decisions"]["questions"] == []
        assert "Kept the old name." in found["decisions"]["choices"]
        assert "Drop the old table?" in found["summary_html"]  # nothing is lost
        assert settle(client, new, first).status_code == 400
        whole = ended(client, plain_dir, mode, NEW.split("## Choices made")[0])
        assert card(client, whole) == (0, False)


def test_what_only_i_can_do_stays_in_overview(client, plain_dir):  # noqa: F811
    t = ended(client, plain_dir, "auto", "## Only you can do\n\n- Log in to the shop.\n\n"
              "Done.\n\n## Choices made\n\n- a\n")
    found = detail(client, t)
    assert "Only you can do" in found["summary_html"]
    assert "Log in to the shop." in found["summary_html"]


def test_a_question_waits_in_the_inbox_until_it_is_answered(client,  # noqa: F811
                                                            plain_dir):
    conn = client.service.conn()
    t = tasks.create(conn, "p", str(plain_dir), decision_mode="ask")["id"]
    asked = [{**q, "blocking": True, "answer": "", "asked": 5.0} for q in (FORMAT, NAME)]
    tasks.set_status(conn, t, "hold", questions=json.dumps(asked))
    [found] = _state(client.service)["tasks"]
    assert (found["needs"], found["blocking"]) == ("question", 2)
    r = post(client, f"/api/tasks/{t}/answers", {"answers": {"1": "b"}})
    assert r.json()["task"]["status"] == "hold"
    assert _state(client.service)["tasks"][0]["blocking"] == 1
    r = post(client, f"/api/tasks/{t}/answers", {"answers": {"0": "Keep both"}})
    assert r.json()["task"]["status"] == "queued"
    [found] = _state(client.service)["tasks"]
    assert found["needs"] is None and found["questions"][1]["answer"] == "b"
