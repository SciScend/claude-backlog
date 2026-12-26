import pytest

from claude_backlog.prompt import build_prompt, decisions_count


def task(**extra):
    base = {"project_dir": "/p/app", "prompt": "Do it.\n", "worktree": None,
            "branch": None, "base_branch": None, "base_commit": None}
    return {**base, **extra}


def test_prompt_in_a_worktree_mentions_the_branch():
    text = build_prompt(task(worktree="/w/x", branch="backlog/x-1", base_branch="main",
                             base_commit="abcdef1234567890"), "/data/tasks/x-1")
    assert text.startswith("This is an unattended run.")
    assert "/data/tasks/x-1/STATE.md" in text
    assert "on the branch backlog/x-1" in text
    assert "from main at abcdef123456" in text
    assert "Do not commit" not in text
    assert text.endswith("The task:\n\nDo it.\n")
    assert "every commit leaves the project\n  working" in text
    assert "Do not delete, skip or weaken tests" in text
    assert '"Done when" section' in text


def test_prompt_after_another_task_names_its_branch():
    t = task(worktree="/w/y", branch="backlog/y-2", base_branch="main",
             base_ref="backlog/x-1", base_commit="1234567890abcdef")
    text = build_prompt(t, "/data/tasks/y-2", "Do x first")
    assert "from backlog/x-1 at 1234567890ab" in text
    assert 'branch of the task "Do x first"' in text
    assert "not merged into main yet" in text
    # Without the earlier task's title (it was deleted), only the branch is named.
    text = build_prompt(t, "/data/tasks/y-2")
    assert "from backlog/x-1 at" in text
    assert "Do x first" not in text and "branch of the task" not in text


def test_prompt_without_git_forbids_commits():
    text = build_prompt(task(), "/data/tasks/x-1")
    assert "Only change files inside /p/app and /data/tasks/x-1" in text
    assert "Do not commit" in text
    assert "worktree" not in text


def test_prompt_forbids_stopping_processes_by_command_line_text():
    for t in (task(), task(worktree="/w/x", branch="backlog/x-1", base_branch="main")):
        text = build_prompt(t, "/data/tasks/x-1")
        assert "(`pkill -f`, `pgrep -f`, `killall`)" in text
        assert "stop only that id" in text


def test_decisions_count():
    summary = """# Summary
- not a decision

## Decisions for me

- keep the old API?
* rename the module
1. which license
2) when to release

## Problems
- something
"""
    assert decisions_count(summary) == 4
    assert decisions_count("# Summary\nAll done.") == 0


def test_prompt_keeps_scratch_files_in_the_task_folder(tmp_path):
    from claude_backlog.prompt import build_prompt
    text = build_prompt({"prompt": "Do it.", "project_dir": "/p"}, tmp_path / "t")
    assert f"{tmp_path / 't'}/tmp" in text


def test_every_task_keeps_a_list_of_its_steps():
    for t in (task(), task(worktree="/w/x", branch="backlog/x-1", base_branch="main")):
        text = build_prompt(t, "/data/tasks/x-1")
        assert "top of /data/tasks/x-1/STATE.md keep the list of your steps" in text
        assert "\n  ## Steps\n  - [x] Design\n  - [ ] Tests\n" in text
        assert "Never use a turn only for the list" in text
        assert "tick the finished steps in\n  STATE.md; keep the list." in text
        assert text.index("STATE.md current") < text.index("keep the list of your steps")
        assert "Mark everything done" not in text


def test_every_task_records_its_progress_before_it_can_be_stopped():
    for t in (task(), task(worktree="/w/x", branch="backlog/x-1", base_branch="main")):
        text = build_prompt(t, "/data/tasks/x-1")
        start = text.index("- Keep /data/tasks/x-1/STATE.md current")
        rule = " ".join(text[start:text.index("\n- ", start)].split())
        assert "can be stopped at any time without warning" in rule
        assert "After each step and before every long operation" in rule
        assert "what is done, what is half done, and the next step" in rule
        assert "do not use a turn only for it" in rule
        assert "or are about to" not in text


def test_the_example_in_the_rule_is_read_as_a_list():
    from textwrap import dedent

    from claude_backlog import steps
    text = build_prompt(task(), "/data/tasks/x-1")
    example = dedent(text[text.index("  ## Steps"):text.index("  Use this heading")])
    assert steps.parse(example) == [{"name": "Design", "done": True},
                                    {"name": "Tests", "done": False}]


BOTH = pytest.mark.parametrize("mode", ["auto", "ask"])


@BOTH
def test_every_task_reports_its_choices_and_what_only_i_can_do(mode):
    from textwrap import dedent

    from claude_backlog import decisions
    for t in (task(), task(worktree="/w/x", branch="backlog/x-1", base_branch="main")):
        text = build_prompt(t, "/data/tasks/x-1", mode=mode)
        rule = text[text.index("write /data/tasks/x-1/SUMMARY.md: what"):
                    text.index("The task:")]
        said = " ".join(rule.split())
        assert "Do not write a section \"Decisions for me\"." in said
        assert "\n  ## Decisions for me" not in text
        assert "that the user alone can do (a password, a login, a service that is" in said
        assert "Always write this heading, with \"None\" if there is nothing." in said
        # The board recognizes the choices by their heading, and leaves the rest whole.
        report = decisions.split(dedent(rule[rule.index("  ## Only you can do"):]), False)
        assert "Only you can do" in report.rest and "What you decided" in report.choices


@BOTH
def test_every_task_reports_what_is_left_open_under_one_heading(mode):
    for t in (task(), task(worktree="/w/x", branch="backlog/x-1", base_branch="main")):
        text = build_prompt(t, "/data/tasks/x-1", mode=mode)
        assert text.count("\n  ## Left open\n") == 1
        assert (text.index("  ## Only you can do\n") < text.index("  ## Left open\n")
                < text.index("  ## Choices made\n"))
        assert "problems left open" not in text
        before, section = text.split("  ## Left open\n")
        before = " ".join(before[before.index("  ## Only you can do\n"):].split())
        section = " ".join(section[:section.index("  ## Choices made\n")].split())
        assert "always write a section with exactly this heading" in before
        assert "in English also in a report in another language" in before
        assert "what of the task is unfinished or not checked" in section
        assert "problems you found but did not fix that need action" in section
        assert "Do not repeat what is under \"Only you can do\"" in section
        assert "\"None\" if there is nothing" in section


def test_a_task_that_decides_itself_leaves_nothing_to_me():
    said = " ".join(build_prompt(task(), "/data/tasks/x-1").split())
    assert "Nobody will answer questions or approve anything." in said
    assert "Do not ask questions and do not wait for input." in said
    assert "where it leaves a choice to the user, choose what you would recommend" in said
    assert "could delete data or cannot be undone, take the safe way" in said
    assert "QUESTIONS.json" not in said and "ANSWERS.md" not in said


def test_a_task_that_may_ask_is_told_when_and_how():
    text = build_prompt(task(), "/data/tasks/x-1", mode="ask")
    said = " ".join(text.split())
    assert "Do not ask questions" not in said and "{" + "{" not in text
    for when in ("cannot be undone", "more than one reasonable option",
                 "\"When unsure\" explicitly leaves to the user"):
        assert when in said
    assert "first finish all the work that does not depend on the answer" in said
    assert "all your questions at once to /data/tasks/x-1/QUESTIONS.json" in said
    assert "The user's answers come in /data/tasks/x-1/ANSWERS.md" in said
    assert "Questions are for decisions, not for permissions" in said


def test_the_example_of_a_question_is_one_the_board_can_read(tmp_path):
    from claude_backlog import asking
    text = build_prompt(task(), "/data/tasks/x-1", mode="ask")
    example = text[text.index("  [{"):text.index("  Use exactly these fields")]
    (tmp_path / "QUESTIONS.json").write_text(example)
    [question] = asking.read(tmp_path, 1.0)
    assert question["answers"] == ["Keep both formats", "Only the new one"]


@BOTH
def test_the_mode_changes_no_rights(mode):
    text = build_prompt(task(worktree="/w/x", branch="backlog/x-1", base_branch="main"),
                        "/data/tasks/x-1", mode=mode)
    assert "Only change files inside this worktree" in text
    assert "Do not push, do not switch or create branches, do not merge." in text


def test_a_task_that_decides_itself_now_still_reads_my_answers():
    asked = {"question": "Q?", "asked": 1.0, "answer": "Yes"}
    assert "ANSWERS.md" in build_prompt(task(questions=[asked]), "/t")
    for q in ({**asked, "answer": ""}, {"question": "Q?", "answer": "Yes"}):
        assert "ANSWERS.md" not in build_prompt(task(questions=[q]), "/t")


def test_a_merge_task_reports_its_choices_as_choices():
    from claude_backlog.conflicts import FOLLOW_UP_PROMPT
    assert 'SUMMARY.md under "Choices made"' in FOLLOW_UP_PROMPT
