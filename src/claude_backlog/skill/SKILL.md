---
name: backlog
description: Put a task into the claude-backlog queue so a coding agent (Claude Code or Codex) does it later, unattended, while the user is away. Use when the user types /backlog or $backlog, or asks to add a task to the backlog, queue it for later, or have it done overnight or while they are out. Writes a self-contained prompt from the conversation and the project, shows it, and adds it with `claude-backlog add` after the user's OK.
---

<!-- installed by claude-backlog; 'claude-backlog install' keeps it up to date -->

# Add a task to the backlog

The task will run later with nobody at the keyboard: no one will approve
anything, and unless the user wants to be asked, the task decides everything
itself. The prompt you write is all the
next agent session will know, so it must stand on its own.

## Steps

1. **Find the task.** Use the arguments of `/backlog` if there are any,
   otherwise the job that was just discussed. If it is really unclear what
   the task is, ask once; otherwise do not ask.
2. **Find the project folder.** Default: the git root of the current
   working directory. Use another folder only if the task is clearly about
   it.
3. **Check the repository.** If the project folder is in a git
   repository, the task runs in its own worktree that starts from the last
   commit of the main branch, or of the task it starts after, so:
   - run `git -C "<project folder>" branch --show-current`. If that is not the
     main branch, its commits are not part of the task. If the task needs them
     or continues that work, propose `--base <that branch>`: the task then starts
     from it and is merged into it;
   - run `git -C "<project folder>" status --porcelain`. Uncommitted
     changes are not part of the task, and merging the task's branch later
     can conflict with them. If there are any, keep the list of files for
     the proposal and think of a short commit message that says what they
     are (`git -C "<project folder>" diff` helps);
   - run `claude-backlog list -C "<project folder>"`. It lists the tasks of
     the repository that are not merged yet, with the files their branches
     change; `claude-backlog export <id>` shows the prompt of one that has
     not run. The new task starts without their work. If it builds on one
     of them, or will change files that one changes or names, it should
     start after that task (if several, the one that runs last), so the
     branches do not conflict later.
4. **Collect what the next session needs**, by reading the code (read-only):
   the files and folders involved, how the project is built and tested (the
   exact commands), conventions that matter, and anything decided in this
   conversation that is not written down anywhere.
5. **Write the prompt**, in English whatever the language of the conversation is
   (the title too; only text that the task must quote or produce in another
   language stays in that language), following the
   user's prompt template: run `claude-backlog template` and keep its
   headings, replacing every line in angle brackets with real content (or
   deleting it where the template says a section is optional). With the
   default template that means:
   - **Goal**: what should be true when it is done, and why it matters;
   - **Context**: the findings from step 4, with concrete paths, the code
     to follow as a pattern, and the exact build, run and test commands;
   - **Constraints**: what must not change and what is out of scope;
   - **Done when**: results someone can observe, each with the exact
     command or step that checks it (prefer the project's own tests; ask
     for a test that fails before the change when that fits);
   - **Milestones**: for a long task, steps in order that can each be
     checked on their own;
   - **When unsure**: which choices the agent may make alone, how to choose
     where there is more than one good way, and what to do if something blocks
     the task. Name choices the user wants to make only for a task that may
     stop and ask (`--decisions ask`, step 8); any other task makes those too
     and reports them.

   Use only paths and commands you have seen. Do not add rules about
   working unattended, STATE.md, SUMMARY.md, git branches, commits or not
   weakening tests: claude-backlog adds those itself. Keep the prompt
   focused on the task. If `claude-backlog template` prints no template,
   use the headings above.
6. **Propose it.** Show the title (short, imperative), the priority (high,
   normal or low; normal unless the user said otherwise), the project folder,
   and the full prompt. Mention a model or effort only if the task needs one
   that differs from the defaults. Say which agent will do it: the default
   (the board's setting) unless the user named one; `codex` for Codex,
   `claude` for Claude Code, or `either` when the user does not mind which,
   so the queue can use whichever has usage left. Say who decides: normally the
   board's setting (the task decides itself, unless the user changed that).
   Suggest "Stop and ask me" when an important choice is the user's to make and
   cannot be settled in this conversation. If step 3 found a task to start after,
   name it and say which files the two share. If step 3 found uncommitted
   changes, say so: list the files (the first 20 and how many more), say that they are
   not part of the task's starting point, and offer to commit them first,
   with your proposed commit message. Ask for an OK; apply any changes the
   user asks for.
7. **Commit the changes first**, only if the user said yes to that, on the
   branch the repository has checked out and with its hooks running (no
   `--no-verify`, no other git identity, no push):

   ```bash
   git -C "<project folder>" add -A
   git -C "<project folder>" commit -m "<the message the user agreed to>"
   ```

   `git add -A` takes every change the list showed and leaves out what
   `.gitignore` lists. If the commit fails (a hook, no git identity), show
   the error and ask how to go on instead of working around it. If HEAD is
   detached, do not commit; say so. Never make committing the user's
   checkout part of the task's prompt: the task works in its own worktree.
8. **Add it** after the OK:

   ```bash
   claude-backlog add -C "<project folder>" -t "<title>" -p <priority> \
     --written-by "<your model ID>" --written-effort "$CLAUDE_EFFORT" - <<'PROMPT'
   <the prompt>
   PROMPT
   ```

   The board shows who wrote the prompt. `--written-by` is your own exact model
   ID, for example `claude-opus-5-6`; if you do not know it, give `claude` (or
   `codex` if you are Codex) instead of guessing a version. Leave
   `"$CLAUDE_EFFORT"` as it is, also when that variable is empty.

   Add `--hold` if the user wants it on hold rather than in the queue, and
   `--agent claude|codex|either` if the user chose an agent.
   `--decisions ask` lets the task stop at an important decision and wait on
   the board for the user's answer; `--decisions auto` makes it decide
   everything itself. Leave it out when the user did not choose.
   Leave the weekly budget at the board's setting unless the user asks for a
   number: `--budget PCT` is how much of the week the task may use (over
   all its attempts), and `--no-use-leftover` keeps it from going past that
   budget with what the user leaves unused. The percentage includes what
   the user uses while the task works. The common ceiling for the
   5 hours and the share of the week kept for the user hold for every task;
   they are settings of the board, not of a task.
   If step 3 found a task to start after and the user agreed, add
   `--after <its id>`: the task then waits for that task and starts from
   its branch. If the user agreed to another base branch in step 3, add
   `--base <branch>`.
9. **Confirm** with the task id that `claude-backlog add` printed, and
   mention that the board (`claude-backlog open`) shows the queue. The task
   runs when the user presses Run now, or when they are away if that is
   switched on.

If `claude-backlog` is not installed, say so and show the prompt anyway, so
it can be added by hand.
