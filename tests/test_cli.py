import io
from pathlib import Path

import pytest

from claude_backlog import cli, tasks
from conftest import git


def test_add_a_prompt(conn, plain_dir, capsys):
    assert cli.main(["add", "-C", str(plain_dir), "-p", "high", "Fix the tests"]) == 0
    out = capsys.readouterr().out
    assert "Added fix-the-tests-1" in out
    assert "not a git repository" in out
    task = tasks.get(conn, "fix-the-tests-1")
    assert task["priority"] == 1


def test_add_with_its_own_resume_session(conn, plain_dir):
    assert cli.main(["add", "-C", str(plain_dir), "--resume-session", "no", "Fix it"]) == 0
    assert tasks.get(conn, "fix-it-1")["resume_session"] == 0


def test_add_a_task_file_from_its_repo(conn, repo, capsys):
    path = repo / "task.md"
    path.write_text("---\ntitle: From a file\npriority: low\n---\nDo the work.\n")
    assert cli.main(["add", str(path)]) == 0
    task = tasks.queue(conn)[0]
    assert task["title"] == "From a file"
    assert task["project_dir"] == str(repo)
    assert task["priority"] == 3


def test_add_notes_uncommitted_changes(conn, repo, capsys):
    assert cli.main(["add", "-C", str(repo), "Clean task"]) == 0
    assert capsys.readouterr().err == ""
    (repo / "README.md").write_text("changed\n")
    assert cli.main(["add", "-C", str(repo), "Dirty task"]) == 0
    captured = capsys.readouterr()
    assert captured.err.count("\n") == 1
    assert f"{repo} has uncommitted changes" in captured.err
    task_id = captured.out.split()[1].rstrip(":")
    assert tasks.get(conn, task_id)["title"] == "Dirty task"
    assert tasks.get(conn, task_id)["status"] == "queued"


def test_add_from_stdin(conn, plain_dir, monkeypatch):
    monkeypatch.setattr("sys.stdin", io.StringIO("Prompt from stdin\nmore\n"))
    assert cli.main(["add", "-C", str(plain_dir), "--hold", "-t", "Stdin task", "-"]) == 0
    task = tasks.list_tasks(conn)[0]
    assert task["status"] == "hold"
    assert task["title"] == "Stdin task"
    assert task["prompt"] == "Prompt from stdin\nmore"


def test_add_error_is_reported(capsys):
    assert cli.main(["add", "-C", "/no/such", "x"]) == 2
    assert "does not exist" in capsys.readouterr().err


def test_list_and_export(conn, plain_dir, capsys):
    cli.main(["add", "-C", str(plain_dir), "First"])
    capsys.readouterr()
    cli.main(["list"])
    out = capsys.readouterr().out
    assert "Queue:" in out and "first-1" in out
    cli.main(["export", "first-1"])
    out = capsys.readouterr().out
    assert out.startswith("---\ntitle: First\n")


def test_export_by_number(conn, plain_dir, capsys):
    tasks.create(conn, "First", plain_dir)
    assert cli.main(["export", "first-1"]) == 0
    by_id = capsys.readouterr().out
    assert cli.main(["export", "1"]) == 0
    assert capsys.readouterr().out == by_id


@pytest.fixture
def api_calls(monkeypatch):
    calls = []

    def api(*args):
        calls.append(args)
        return {}

    monkeypatch.setattr(cli, "_api", api)
    return calls


@pytest.mark.parametrize("command", ["pause", "resume"])
@pytest.mark.parametrize("given", ["first-1", "1"])
def test_pause_and_resume_by_id_or_number(conn, plain_dir, api_calls, command, given):
    tasks.create(conn, "First", plain_dir)
    assert cli.main([command, given]) == 0
    assert api_calls == [("POST", "/api/tasks/first-1/action", {"action": command})]


@pytest.mark.parametrize("command", ["pause", "resume", "export"])
def test_a_number_matches_only_as_a_whole(conn, plain_dir, api_calls, capsys, command):
    conn.execute("UPDATE meta SET next_task_number = 11")
    assert tasks.create(conn, "Step 1", plain_dir)["id"] == "step-1-11"
    assert cli.main([command, "1"]) == 2
    out, err = capsys.readouterr()
    assert out == ""
    assert err == "claude-backlog: no task with number 1\n"
    assert api_calls == []


@pytest.mark.parametrize("command", ["pause", "resume", "export"])
def test_help_says_id_or_number(capsys, command):
    with pytest.raises(SystemExit):
        cli.main([command, "--help"])
    assert "the task's id or only its number" in capsys.readouterr().out


def test_go_without_the_service(conn, monkeypatch):
    import pytest

    from claude_backlog import settings

    settings.update(conn, {"port": 1024})  # nothing listens there
    with pytest.raises(SystemExit, match="no service runs"):
        cli.main(["go"])


@pytest.mark.parametrize("answer, code", [
    ({"started": True, "running": True, "message": "The queue is started."}, 0),
    ({"started": False, "running": True, "message": "The queue runs already."}, 0),
    ({"started": False, "running": False, "message": "The queue cannot start: x."}, 1),
])
def test_go_says_what_happened(conn, monkeypatch, capsys, answer, code):
    monkeypatch.setattr(cli, "_api", lambda *args: answer)
    assert cli.main(["go"]) == code
    out, err = capsys.readouterr()
    assert answer["message"] in (err if code else out)


def test_unit_file_runs_this_python_with_path():
    from claude_backlog.install import desktop_text, unit_text

    unit = unit_text(python="/opt/py/bin/python", path_env="/usr/bin:/bin")
    assert "ExecStart=/opt/py/bin/python -m claude_backlog serve" in unit
    assert "Environment=PATH=/usr/bin:/bin" in unit
    assert "KillMode=mixed" in unit
    assert "WantedBy=default.target" in unit
    assert "http://127.0.0.1:8765/" in desktop_text(8765)


def test_unit_file_keeps_spaces_and_percent_signs():
    from claude_backlog.install import unit_text

    unit = unit_text(python="/opt/my py%h/python",
                     path_env='/usr/bin:/mnt/c/Program Files/x:/100%/bin:/q"q:/b\\b')
    assert 'ExecStart="/opt/my py%%h/python" -m claude_backlog serve\n' in unit
    assert ('Environment="PATH=/usr/bin:/mnt/c/Program Files/x:/100%%/bin:/q\\"q:/b\\\\b"\n'
            in unit)


def test_report_quotes_summaries(conn, plain_dir, backlog_home):
    from claude_backlog import report
    from claude_backlog.runner import Attempt

    task = tasks.create(conn, "Write docs", plain_dir)
    folder = backlog_home / "tasks" / task["id"]
    folder.mkdir(parents=True)
    (folder / "SUMMARY.md").write_text("# Summary\nAll done.\n")
    attempt = Attempt(task["id"], task["title"], 0, "done", "done", True, False,
                      started_at=0.0, ended_at=3700.0, commits=2)
    path = report.write(conn, 0.0, 3700.0, "the queue is empty", "away", [attempt])
    text = path.read_text()
    assert "Started because: you were away. Stopped: the queue is empty." in text
    assert "| done | 0 | 1h01m | - | 2 |" in text
    assert "> # Summary" in text
    assert report.summary_line("the queue is empty", [attempt]).startswith(
        "Stopped: the queue is empty. 1 done")


def test_phone_setup_shows_the_enable_link_when_serve_hangs(monkeypatch, capsys):
    import subprocess

    from claude_backlog import install

    def hang(cmd, **kwargs):
        raise subprocess.TimeoutExpired(cmd, kwargs["timeout"],
                                        output=b"Serve is not enabled.\nhttps://enable\n")

    monkeypatch.setattr(install.shutil, "which", lambda name: "/usr/bin/" + name)
    monkeypatch.setattr(install.subprocess, "run", hang)
    assert install.setup_phone(8765) == 1
    out = capsys.readouterr().out
    assert "https://enable" in out
    assert "install --phone' again" in out


def test_template_command(conn, capsys):
    from claude_backlog import settings

    assert cli.main(["template"]) == 0
    assert capsys.readouterr().out.startswith("## Goal\n<")
    settings.update(conn, {"prompt_template": ""})
    cli.main(["template"])
    assert "No prompt template" in capsys.readouterr().out


def test_install_copies_the_skill(tmp_path, monkeypatch):
    from claude_backlog import install

    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    install._install_skill()
    skill = (tmp_path / "home" / ".claude" / "skills" / "backlog" / "SKILL.md").read_text()
    assert install.SKILL_MARKER in skill
    assert 'git -C "<project folder>" status --porcelain' in skill


def test_codex_gets_the_same_skill(tmp_path, monkeypatch):
    from claude_backlog import install

    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    install._install_skill(install.codex_skill_path(), "Codex $backlog")
    path = tmp_path / "home" / ".agents" / "skills" / "backlog" / "SKILL.md"
    assert install.SKILL_MARKER in path.read_text()
    assert "--agent claude|codex|either" in path.read_text()
    install._remove_skill(install.codex_skill_path())
    assert not path.exists()


def test_add_with_an_agent(conn, plain_dir, capsys):
    assert cli.main(["add", "-C", str(plain_dir), "--agent", "codex", "do it"]) == 0
    assert "agent: codex" in capsys.readouterr().out
    assert tasks.list_tasks(conn)[0]["agent"] == "codex"


def test_add_with_budgets(conn, plain_dir):
    assert cli.main(["add", "-C", str(plain_dir), "--budget", "20",
                     "--no-use-leftover", "do it"]) == 0
    t = tasks.list_tasks(conn)[0]
    assert (t["budget"], t["use_leftover"]) == (20, 0)
    assert cli.main(["add", "-C", str(plain_dir), "and this"]) == 0
    t = next(t for t in tasks.list_tasks(conn) if t["prompt"] == "and this")
    assert (t["budget"], t["use_leftover"]) == (None, 1)


def test_add_has_no_5_hour_budget(plain_dir, capsys):
    with pytest.raises(SystemExit):
        cli.main(["add", "--help"])
    text = capsys.readouterr().out
    assert "--budget" in text and "window-budget" not in text
    with pytest.raises(SystemExit):
        cli.main(["add", "-C", str(plain_dir), "--window-budget", "40", "do it"])


def test_the_report_marks_what_was_spent_as_an_estimate(conn):
    from claude_backlog import report
    from claude_backlog.runner import Attempt

    attempts = [Attempt(name, name, 4, "deferred", "queued", True, False, ended_at=60.0,
                        spent=spent)
                for name, spent in (("a", 3.5), ("b", 0.0), ("c", None))]
    text = report.write(conn, 0.0, 60.0, "the queue is empty", "run-now",
                        attempts).read_text()
    spent = [line.split(" | ")[4] for line in text.splitlines() if "deferred" in line]
    assert spent == ["~3.5%", "~0%", "-"]


def test_add_says_when_git_cannot_tell_about_changes(conn, repo, capsys):
    (repo / ".git" / "index").write_bytes(b"broken")
    assert cli.main(["add", "-C", str(repo), "A task"]) == 0
    assert "cannot tell whether" in capsys.readouterr().err


def test_add_with_the_author_of_the_prompt(conn, plain_dir, tmp_path, capsys):
    def added(*options, source="Do it"):
        assert cli.main(["add", "-C", str(plain_dir), *options, source]) == 0
        task_id = capsys.readouterr().out.split()[1].rstrip(":")
        return tasks.written_line(tasks.get(conn, task_id))

    opus = ("--written-by", "claude-opus-5-6")
    assert added(*opus, "--written-effort", "medium") == \
        "Written by Opus 5.6, medium effort"
    assert added(*opus, "--written-effort", "") == "Written by Opus 5.6"
    assert added() == "Written by you"
    assert added("--written-by", "", "--written-effort", "high") == "Written by you"
    # A task file names its author; the options name another one.
    path = tmp_path / "task.md"
    path.write_text("---\nwritten-by: sonnet\nwritten-effort: low\nprompt-edited: yes\n"
                    "---\nDo it\n")
    assert added(source=str(path)) == "Written by Sonnet, low effort, edited by you"
    assert added(*opus, source=str(path)) == "Written by Opus 5.6"


def test_add_does_not_guess_the_author(conn, plain_dir, monkeypatch):
    monkeypatch.setenv("CLAUDE_EFFORT", "high")
    assert cli.main(["add", "-C", str(plain_dir), "Do it"]) == 0
    assert tasks.written_line(tasks.list_tasks(conn)[0]) == "Written by you"


def test_the_skill_names_the_author_with_options_that_add_has(capsys):
    skill = Path(tasks.__file__).with_name("skill").joinpath("SKILL.md").read_text()
    assert '--written-effort "$CLAUDE_EFFORT"' in skill
    with pytest.raises(SystemExit):
        cli.main(["add", "--help"])
    shown = capsys.readouterr().out
    for option in ("--written-by", "--written-effort"):
        assert option in shown and option in skill


def test_add_starts_from_main_or_from_the_base_that_is_given(conn, repo, capsys):
    git(repo, "switch", "-q", "-c", "feature")
    assert cli.main(["add", "-C", str(repo), "one"]) == 0
    said = capsys.readouterr()
    assert "base branch: main" in said.out
    assert "feature is checked out" in said.err and "--base feature" in said.err
    assert cli.main(["add", "-C", str(repo), "--base", "feature", "two"]) == 0
    said = capsys.readouterr()
    assert "base branch: feature" in said.out and "checked out" not in said.err
    assert cli.main(["add", "-C", str(repo), "--base", "typo", "three"]) == 2
    assert "no branch 'typo'" in capsys.readouterr().err
    assert len(tasks.list_tasks(conn)) == 2
