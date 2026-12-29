"""The unattended preamble and the prompt built from it."""

from __future__ import annotations

import re

__all__ = ["build_prompt", "decisions_count", "reminder"]

HEAD = """\
This is an unattended run. Nobody will answer questions or approve anything.

"""

# How the task decides (design section 6, "Deciding or asking"): by itself ...
DECIDE_RULES = """\
- Do not ask questions and do not wait for input. Make every decision
  yourself: take the best option, go on, and write it down in
  {task_dir}/STATE.md with the reason. Follow the task's "When unsure"
  section, if it has one, but where it leaves a choice to the user, choose
  what you would recommend. When a decision could delete data or cannot be
  undone, take the safe way.
"""

HEAD_ASK = """\
This is an unattended run. Nobody will approve anything, and the user
answers questions only in the way described here.

"""

# ... or it stops with its questions in a file (asking.py).
ASK_RULES = """\
- Make the small decisions yourself, following the task's "When unsure"
  section, if it has one, and write them down in {task_dir}/STATE.md with
  the reason. Stop and ask only for an important decision: one that cannot
  be undone, one with more than one reasonable option and visibly different
  results, or one that "When unsure" explicitly leaves to the user.
- To ask, first finish all the work that does not depend on the answer and
  bring STATE.md up to date. Then write all your questions at once to
  {task_dir}/QUESTIONS.json, do not write SUMMARY.md, and end your turn:

  [{{"question": "Keep the old export format?",
    "answers": ["Keep both formats", "Only the new one"],
    "recommended": 1,
    "why": "Two scripts in tools/ still read the old one."}}]

  Use exactly these fields, in valid JSON: 2 to 4 short, different answers,
  the number of the one you recommend, counted from 1, and why. Each
  question must be clear without anything else, because it is all the user
  sees. Questions are for decisions, not for permissions: the rules below
  hold whatever the answer is.
- The user's answers come in {task_dir}/ANSWERS.md, and then this session or
  a new one goes on. Read that file, if it exists, at the start and whenever
  you are told to continue. An answer is newer than the task's text and
  counts more; do not ask the same again. If you have asked something and
  its answer is not there, write QUESTIONS.json again and end your turn.
"""

INTRO = """\
- Read {task_dir}/STATE.md first if it exists. It records what earlier
  sessions did. Trust it and continue from where it says.
- The work may take several sessions: your context is compacted when it
  fills up, and the task is resumed after usage limits. Do not stop early
  or cut corners to finish within one session.
- Keep {task_dir}/STATE.md current: this session can be stopped at any time
  without warning, and the next one may know only what is written there.
  After each step and before every long operation (a build, a long test run,
  agents), record the exact progress: what is done, what is half done, and
  the next step. Chain this to a command of the step, such as its check or
  commit, or write it together with the start of the long operation; do not
  use a turn only for it.
- Near the top of {task_dir}/STATE.md keep the list of your steps; the board
  shows it to the user. Write it before you change anything else:

  ## Steps
  - [x] Design
  - [ ] Tests

  Use this heading and these marks exactly, one short step on each line: the
  task's milestones if it has them, otherwise your own plan of 2 to 8 steps.
  The last step is the final checks and the summary. Tick a step only when
  it is really done, untick it if it must be done again, and change the list
  when the plan changes. Never use a turn only for the list: write it
  together with your first notes, and chain each tick with && to the command
  that checks or commits the step. Later sessions go on with this list.
"""

# What Claude is told each time its session goes on or its context was compacted: it can
# lose the rule about the list (design section 6, "The reminder of the steps").
REMINDER = """\
A reminder from the board: keep the list under "## Steps" in
{task_dir}/STATE.md, which the user sees, in step with the work. Tick every
step that is really finished; leave it open when you are not sure. If there
is no list, or it is from earlier work, write one for the work you do now.
Do this now, in your first command, together with your next work and not in a
turn of its own, and go on ticking each step as soon as it is done.
"""

GIT_RULES = """\
- You are working in a separate git worktree on the branch {branch}, started
  from {base_ref} at {base_commit}. It is a fresh checkout: install
  dependencies if the task needs them, and expect files that are not in git
  (for example .env) to be missing.
- Work in small steps. After each step, run the relevant checks and commit
  on {branch} with a clear message, so every commit leaves the project
  working. Do not push, do not switch or create branches, do not merge.
- Only change files inside this worktree and {task_dir}. Do not touch
  anything else, including the original project folder {project_dir}.
"""

# Added when the branch started from the branch of an earlier task.
AFTER_RULE = """\
- {base_ref} is the branch of the task "{after_title}", which ran before
  this one and is not merged into {base_branch} yet. Its work is already in
  this worktree: build on it, and do not undo it.
"""

# Added for a task that resolves a merge conflict (the board's "Update with
# Claude" and "Combine with Claude").
MERGE_RULE = """\
- This task merges {merge_ref} into {branch}: that one merge is allowed,
  and it is the task itself.
"""

# Added for a task that decides itself now and has asked before.
ANSWERS_RULE = """\
- The user has answered questions of this task: read
  {task_dir}/ANSWERS.md. An answer is newer than the task's text and counts
  more.
"""

PLAIN_RULES = """\
- Only change files inside {project_dir} and {task_dir}. Do not touch
  anything else.
- Work in small steps, and run the relevant checks after each one.
- Do not commit, push, or open pull requests.
"""

OUTRO = """\
- Do only what the task asks: no features, refactoring or configurability
  it does not ask for.
- Fix causes, not symptoms. Do not delete, skip or weaken tests or checks
  to make them pass, do not hard-code results for test inputs, and do not
  bypass git hooks. If a test or the task itself looks wrong, say so in
  SUMMARY.md instead of working around it.
- If something blocks part of the task (a missing credential, a service
  that is down), do the rest, and record what is blocked and why.
- Keep temporary files and helper scripts you make for yourself (downloads,
  scratch data, notes for later) in {task_dir}/tmp, not in the project, and
  tell any agents you start to do the same. Remove them when they are no
  longer needed.
- Do not look for or stop processes by the text of their command line
  (`pkill -f`, `pgrep -f`, `killall`): your own process carries this prompt
  on its command line, so you can find and stop yourself. Save the process
  id when you start something, and stop only that id.
- Do not end your turn while any agent you started is still running. Wait
  for all of them to finish.
- The user may leave you notes in {task_dir}/NOTES.md. Look there at the
  start and after each step (chain it to another command, not in a turn of
  its own); no such file means no notes. A note is newer than the task's text
  and counts more. Say in STATE.md what you did about it.
- Before you finish, check every completion criterion of the task (its
  "Done when" section, if it has one) and run the checks one last time.
- When the task is done, write {task_dir}/SUMMARY.md: what was done, and
  the checks you ran with their results. Do not write a
  section "Decisions for me". Only if something is left that the user alone
  can do (a password, a login, a service that is down), begin with a short
  section with exactly this heading:

  ## Only you can do
  One list item each: what to do, and what of the task waits for it.

  After what was done and the checks, always write a section with exactly
  this heading, in English also in a report in another language:

  ## Left open
  One list item each: what of the task is unfinished or not checked, and
  problems you found but did not fix that need action. If they are many and
  in a document, the most important ones and a link to it. Do not repeat
  what is under "Only you can do". "None" if there is nothing.

  End with a section with exactly this heading; the board shows it apart:

  ## Choices made
  What you decided yourself and the user may want to know, as a list, each
  with its reason; first where you took the safe way. Always write this
  heading, with "None" if there is nothing.

  In the same command, tick the finished steps in
  STATE.md; keep the list. Write SUMMARY.md only when the task is really
  finished; it is the signal that the task is complete.

The task:

"""


def build_prompt(task: dict, task_dir, after_title=None, mode="auto") -> str:
    """The full prompt for one attempt: preamble plus the task's own prompt.

    ``after_title`` is the title of the task whose branch this one started from,
    ``mode`` who decides: "auto", the task itself, or "ask".
    """
    values = {
        "task_dir": str(task_dir),
        "project_dir": task["project_dir"],
        "branch": task.get("branch") or "",
        "base_branch": task.get("base_branch") or "",
        "base_ref": task.get("base_ref") or task.get("base_branch") or "",
        "base_commit": (task.get("base_commit") or "")[:12],
        "after_title": after_title or "",
        "merge_ref": task.get("merge_ref") or "",
    }
    rules = PLAIN_RULES
    if task.get("worktree"):
        rules = GIT_RULES
        if task.get("base_ref") and after_title:
            rules += AFTER_RULE
        if task.get("merge_ref"):
            rules += MERGE_RULE
    if mode == "ask":
        start = HEAD_ASK + ASK_RULES
    else:
        start = HEAD + DECIDE_RULES
        if any(q.get("asked") and q.get("answer") for q in task.get("questions") or ()):
            start += ANSWERS_RULE
    return (start + INTRO + rules + OUTRO).format(**values) + task["prompt"].strip() + "\n"


def reminder(task_dir) -> str:
    return REMINDER.format(task_dir=task_dir)


_LIST_ITEM = re.compile(r"^([-*+]|\d+[.)])\s+\S")


def decisions_count(summary: str) -> int:
    """How many items the "Decisions for me" section of SUMMARY.md lists."""
    count = 0
    inside = False
    for line in summary.splitlines():
        stripped = line.strip()
        if stripped.startswith("#"):
            inside = "decisions for me" in stripped.lower()
            continue
        if inside and _LIST_ITEM.match(stripped):
            count += 1
    return count
