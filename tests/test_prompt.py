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


def test_the_example_in_the_rule_is_read_as_a_list():
    from textwrap import dedent

    from claude_backlog import steps
    text = build_prompt(task(), "/data/tasks/x-1")
    example = dedent(text[text.index("  ## Steps"):text.index("  Use this heading")])
    assert steps.parse(example) == [{"name": "Design", "done": True},
                                    {"name": "Tests", "done": False}]


def test_every_task_keeps_questions_and_choices_apart():
    from textwrap import dedent

    from claude_backlog import decisions
    for t in (task(), task(worktree="/w/x", branch="backlog/x-1", base_branch="main")):
        text = build_prompt(t, "/data/tasks/x-1")
        rule = text[text.index("write /data/tasks/x-1/SUMMARY.md"):text.index("The task:")]
        questions, choices = rule.split("## Choices made")
        assert "\n  ## Decisions for me\n" in questions
        said = " ".join(questions.split())
        assert "Only questions that need the user's answer or action, or \"None\"." in said
        assert "what happens if nobody answers, and your recommendation" in said
        assert "a risk of losing data, belongs here, first" in said
        said = " ".join(choices.split())
        assert "Always write this heading, with \"None\" if there is nothing." in said
        # The board recognizes a report with these headings.
        shape = dedent(rule[rule.index("  ## Decisions for me"):])
        assert decisions.split(shape).questions


def test_a_merge_task_reports_its_choices_as_choices():
    from claude_backlog.conflicts import FOLLOW_UP_PROMPT
    assert 'SUMMARY.md under "Choices made"' in FOLLOW_UP_PROMPT
