# The board in the design of the prototype

The prototype is `claude-backlog-design-by-gemini.jsx` in this folder: one
React file with invented data. This document says what it does, which parts of
it the board takes over, and where every function of the board before the
redesign is now. How the new board works is in `docs/design.md`, section 3.

## What the prototype is like

It was built as a page outside the repository, clicked through completely (every
view, filter, button, dialog and tab, dragging, selecting rows, both themes) at
1440 x 900 and at 390 px, and looked at in 48 screenshots.

What makes it good, and is kept:

- A calm frame that never changes: a side menu of 240 px with the brand, the
  repository switcher, the views and, at the bottom, what is left (slots and
  money); a header of 56 px with the title, three counts, the search and the
  two most important buttons.
- One look for everything: dark surfaces in four steps, hairlines instead of
  shadows, small radii, text of 12 to 14 px, and a monospaced face for numbers,
  names of files, branches and models.
- The card reads from top to bottom in the same order in every column: who and
  how urgent, what, what happens now, how far, by whom and for how much.
- State has a colour and a word: a coloured strip in the card says what the
  task does or waits for. The column "Needs You" has a border of its own.
- Details open in a drawer over the board, so the place on the board is kept.
- Two ways to one thing: the mouse, and Cmd/Ctrl+K.

What does not work well there, and is done differently:

- At 1440 px only three and a half of its six columns are visible, and "Needs
  You" is the one cut off.
- Repositories can be told apart only by opening a task: the card does not name
  them.
- Text in the "muted" tone has a contrast of about 3:1 on its background.
- Tables are cut off at the right on a phone, and nothing says that they scroll.
- The number of a task wraps into two lines in the head of a live run.
- The list in Cmd/Ctrl+K cannot be used with the arrow keys, and it shows
  shortcuts (N, A, 1 to 5) that do nothing.
- The drawer darkens and blurs the board, so two tasks cannot be compared.
- Columns without cards take as much room as full ones.

## The screens and actions of the prototype

"Taken" means that it is there with the same place and purpose; "adapted" that
it is there with the board's own data or rules; "dropped" that it is not there.

### Frame: menu, header, limits

| In the prototype | Here | How and why |
|---|---|---|
| Side menu, 240 px, with the brand and version | Taken | The version is the installed one. |
| Repository switcher: all, or one | Adapted | The projects of the tasks. Those with unfinished tasks come first, with their colour and number of open tasks. The choice holds for the board, List, Inbox, Live runs and Statistics, and is kept in the browser. |
| "Active worktrees" count in the switcher | Adapted | The number of unfinished tasks. Worktrees are named in the task's panel. |
| Menu: Board, List | Taken | The same two views open the board and the table. |
| Menu: Approvals Inbox, with a count | Adapted | **Inbox**: nothing asks for approval, but questions, decisions and failed tasks wait for the person. The count is of what waits. |
| Menu: Live Runs, with a pulsing dot | Taken | The dot is there while something runs; it does not pulse when all of it waits for a limit. |
| Menu: Guardrails & Settings | Adapted | **Settings**. |
| - | New | **Statistics**, between Live runs and Settings. |
| Worktree slots, one segment each | Adapted | Parallel tasks: a segment for each task that may run at once, filled when one does, dashed while it waits for a limit. |
| Daily spend against a cap | Adapted | There is no cap in dollars. The 5-hour window and the week lead, with their bars, marks and "Keep for me"; under them what the tasks cost today and in 7 days, which opens Statistics. |
| Light/Dark button | Taken | The first choice is the one of the system. |
| Button for Cmd/Ctrl+K | Taken | It names the key of the computer it runs on; on a phone it says Find. |
| Header: title of the view | Taken | The name of the open view, in the same place. |
| Header: counts of running, waiting, queued | Taken | A click goes to Live runs, the Inbox or the queue. The count of the Inbox is called "needs you". |
| Header: search by id, title, branch | Taken | Also by project, model and note. On the phone it opens from an icon. "/" goes to it. |
| Header: Auto-Run on/off | Adapted | Two things here: **Start when away** (start the queue when I am away), an on/off button in the same look, and **Run now**, which becomes **Stop** while the queue runs. |
| Header: New Task | Taken | Also with the key N. |
| Messages at the bottom right, with an icon | Taken | An error stays longer and has another colour. |
| Data that moves by itself every few seconds | Adapted | The changes are real: the service reports them (Server-Sent Events). |

### Board

| In the prototype | Here | How and why |
|---|---|---|
| Column Backlog | Adapted | **On hold**. |
| Column Planning | Dropped | No plan is approved here. A task whose prompt is being written is a card in the column it will go to. |
| Column Running | Taken | The tasks that run now, with what each does at the moment. |
| Column Needs You, with a border | Adapted | **Needs attention**: failed tasks and tasks that used up their windows. |
| Column Review / PR | Dropped | No review holds a task up. Finished work is in Done, with Merge in its panel. |
| Column Done | Taken | Newest first. |
| - | New | **Queue**, with the groups High, Normal and Low, whose order is the order of the work. |
| Column head: dot, name, count | Taken | The count is of the cards that the filters leave. |
| Six columns of 292 px, scrolled sideways | Adapted | Five columns share the width; a column without cards is narrow. They all fit from 1366 px on. |
| Drag a card to another column | Adapted | Only where it means something: to Queue and On hold as before, to Running (Run now) and from Running to On hold (Pause). |
| Card: priority bars and id | Taken | The number of the task. Normal is grey, not blue. |
| Card: permission mode | Dropped | There are no modes: a task never asks for permission. |
| Card: title, two lines | Taken | Three lines when it is that long; the rest in the tooltip. |
| Card: what it does now | Taken | The last action with its file, from new events of nightshift (protocol 7). |
| Card: why it waits for a person | Adapted | Questions, decisions, the reason of a failure. |
| Card: blocked by | Adapted | "Waits for 53", also because of the same files. |
| Card: "% ctx" bar | Adapted | The steps of the task, "3 of 6". |
| Card: agent and model | Adapted | Model and effort; the agent when it is not Claude. |
| Card: time and cost | Taken | The time without waits. The cost is only the sum; a tooltip says what it is. |
| - | New | The head of the card has the colour of its project and its name ("Colours of the projects" in the design). |
| Filter All, Active Only, Needs You, Blocked | Taken | "Needs you" is what the Inbox counts; "Blocked" what waits for another task or an answer. New: "Not merged". |
| Hint "Drag cards across columns" | Adapted | The place shows the status line: what the queue does and why it stopped. |

### List

| In the prototype | Here | How and why |
|---|---|---|
| Table of all tasks, a click opens the drawer | Taken | Also the archived ones, under their own filter. |
| Sorting by id, status, priority, ctx, cost | Taken | By every column, both ways, also with the keyboard; "ctx" is the steps. The priority is shown as bars, as on the cards. |
| Column Title & Branch | Taken | With the project, in its colour. |
| Column Agent / Mode | Adapted | Agent, model and effort. |
| Button in each row: Review Gate, Run, Merge PR, Open | Adapted | The next step of that task: Answer, Decide, Run now, Pause, Resume, Merge, Run again, or Open. |
| Select rows, select all | Taken | "All" is what the filters show. |
| Run Selected, Pause / Backlog, Clear | Adapted | Run, Queue, Hold, Priority, Archive, Delete, Clear. Each says how many of the selected tasks it is for, and is absent when it is for none. |
| - | New | The filters Done and Archived. Archived tasks were not to be seen anywhere. |

### Approvals Inbox

| In the prototype | Here | How and why |
|---|---|---|
| List of gates at the left, details at the right | Taken | On the phone one after the other. |
| Permission request with the command and its risk | Dropped | Nothing asks for permission. |
| Plan sign-off | Dropped | No plan is approved. |
| Kind, id and repository above the title | Taken | The kinds are Question, Decision, Failed, Windows used up, Draft failed. |
| Full Inspector | Taken | "Open task". |
| Approve & Resume | Adapted | What the item allows: Save answers and queue it, Mark as settled, Run again, Retry the draft, Merge. |
| Approve once & Remember | Dropped | There are no rules to remember. |
| Deny with Feedback | Adapted | **Run again with a note**: the text goes to the task, which reads it at the start. |
| The next gate is selected after an answer | Taken | So a list of questions can be answered one after another. |
| Recently resolved | Taken | Decisions marked as settled, with Open again. |
| Empty inbox | Taken | It says that nothing waits, and that nothing here stops the other tasks. |

### Live runs

| In the prototype | Here | How and why |
|---|---|---|
| A card for each running task, two in a row | Taken | One in a row below 1200 px. |
| Pause button | Taken | Stops the task and puts it on hold; its branch keeps the progress. |
| Open Inspector | Taken | "Open task". |
| Worktree, time, cost, ctx | Adapted | Branch, time, cost, part of the week, steps. |
| Bar with the auto-compact line | Adapted | The segments of the steps, with the name of the current one. |
| Rows "hour, action, file" | Taken | From nightshift's events; what the agent says is between them. |
| Idle slot: a click starts the next task | Adapted | One place for all that are free. Starts the queue when a task can start; otherwise it says why not, or offers New task. |

### Task drawer

| In the prototype | Here | How and why |
|---|---|---|
| Drawer from the right, up to 672 px | Adapted | It does not cover the rest: another card can be clicked. Its left edge can be dragged. On the phone it fills the screen. |
| Status select | Adapted | Only the changes that are possible now. |
| Branch, worktree (a click copies) | Taken | Both can be copied. |
| Agent, model, time, cost | Taken | Under the title. The time is without the waits; the cost is explained in a tooltip. |
| Amber banner with Approve and Deny | Adapted | What the task needs, with the action that solves it. |
| Overview: specification prompt | Adapted | In the tab Prompt, where it can be changed; Overview shows its first lines with a link. |
| Overview: acceptance criteria with ticks | Adapted | The task's own steps. The task ticks them, not the person. |
| Overview: add a criterion | Adapted | A note to a running task, or a change of the prompt. |
| Overview: context files loaded | Adapted | The files the last attempt changed and read, from the events. |
| Overview: per-task budget | Adapted | The weekly budget of the task, in the tab Usage, with its forecast. |
| Live Trace: blocks with tool, time, duration, result | Adapted | Rows of time, action, target and duration; a failed action is marked. The output is not copied into the events: it is in the full log, one click away. |
| Steer agent mid-session | Adapted | **Note to the task**: the task reads it when it finishes the step it is at. |
| Diff: totals, a button for each file, line numbers | Taken | The real diff of the task's branch against its base. |
| Request Changes | Adapted | Run again with a note. |
| Merge PR & Remove Worktree | Adapted | Merge into the base branch, as before; no pull request. |
| Hooks & Config: hooks with their result | Dropped | Hooks belong to Claude Code's own settings; the board neither sets nor sees them. |
| Hooks & Config: MCP calls | Adapted | Rows of the activity, with the server and the tool. |
| - | New | The tabs Decisions and Usage, which the board already had. |

### New task

| In the prototype | Here | How and why |
|---|---|---|
| Title and specification prompt | Adapted | A description, from which Claude writes the prompt, or "Write it myself" with title and prompt. |
| Repository | Adapted | The folder picker, which can reach any folder. |
| Agent preset | Adapted | Claude, Codex or either, with the model and effort. |
| Priority | Taken | High, Normal, Low, which are the groups of the queue. |
| Permission mode | Dropped | There are none. |
| Budget in dollars | Adapted | The weekly budget in percent and the most 5-hour windows. |
| Blocked by | Adapted | "Start from": a branch, or after another task. |
| Isolated worktree | Dropped | Always so in a git repository; the form says it. |
| Start immediately | Adapted | "Put in": Queue or On hold. |

### Guardrails & Settings

| In the prototype | Here | How and why |
|---|---|---|
| Cards of settings, beside a column with the result | Taken | The column "In effect now" says in words what the settings mean at this moment. |
| Max concurrent worktrees, a slider | Taken | Parallel tasks. |
| Daily spend cap, per-task cap in dollars | Dropped | No cap in dollars; the limits are the 5-hour ceiling, "Keep for me" and the weekly budget of a task. |
| Auto-compact threshold, a slider | Dropped | Claude Code compacts by itself; the board has no such setting. |
| Permission mode | Dropped | There are none. |
| Protected path deny rules | Dropped | They belong to Claude Code's settings of each project. A rule here would stop tasks without anyone there to answer. |
| Lifecycle hooks | Dropped | The same. |
| Desktop notifications | Dropped | The service always sends one when a run ends; there was never a switch for it. |
| .claude/settings.json with a Copy button | Adapted | "Copy as JSON" copies the board's settings. |

### Cmd/Ctrl+K

| In the prototype | Here | How and why |
|---|---|---|
| Search over actions and tasks | Taken | With the arrow keys and Enter. |
| New task; pause or resume Auto-Run | Taken | New task; Run now, or Stop after this task; Start when away on or off. |
| Approve top gate | Adapted | Opens the first item of the Inbox. |
| Jump to a view, with its number | Taken | The numbers 1 to 6 work, and so do N, "/" and "?". |
| Tasks with their status, five at most | Taken | Eight, with the project; archived ones too. |
| - | New | Switch the project, switch the theme. |

### Phone

| In the prototype | Here | How and why |
|---|---|---|
| Hidden menu, opened by a button | Taken | It also has the limits and "Start when I am away". |
| Columns that slide sideways | Taken | With the names and counts of the columns above them, which can be tapped. |
| Slots and spend only in the menu | Adapted | The two bars are always visible in one thin line, which opens the menu. |
| Tables that are cut off | Adapted | Each row of List is a small card. |

## The functions of the board before the redesign

### Header

| Function | Place in the new board |
|---|---|
| New task | Header; on the phone the button at the bottom; the key N; Cmd/Ctrl+K; the empty queue; an idle place in Live runs |
| Bar "5 hours": usage, reset | Side menu, bottom; on the phone the line under the header |
| Handle on the 5-hour bar, dragged or moved with the arrow keys, with Save and Cancel | The same bar in the side menu |
| Bar "This week", now "Week", with the mark where the tasks stop, its tooltip with the split | Side menu |
| Keep for me: value, what is left of it, change in place, warning when little is left | Side menu, under the week |
| Codex usage, when it is known or used | Side menu, under "Keep for me" |
| "Usage unknown" and its reason | In the place of the bars |
| Run now | Header |
| Run until a time | The arrow beside Run now |
| Stop after this task, Stop now | In the place of Run now while the queue runs |
| Keep running when I am back | The same place, when the run started because I was away; in a narrow window and on the phone in the menu of Stop |
| Start when I am away, with its minutes or "not available on this desktop" | "Start when away" in the header, on the phone in the menu; the details in its tooltip and in Settings |
| Status line: idle or working, on what, why it stopped, until when | The strip under the header of Board and List; in the menu on the phone |
| Warnings (battery, suspend, versions) | A bar above every view; can be folded to one line |
| Connection lost, error of the board | The same bar |

### Columns and cards

| Function | Place in the new board |
|---|---|
| On hold, Queue with three groups, Running, Needs attention, Done | Five columns |
| Counts of the columns | Heads of the columns, and the tabs on the phone |
| Name of the first group on the line of the column's name | The same |
| Empty groups as drop zones while dragging | The same |
| Dragging: order, priority, On hold, Run again | The same, and to Running and from it |
| Top, Up, Down, Hold on a card | On the phone always; on the computer in the head of the card when the mouse or the focus is on it |
| Queue it, Run again, Answer, Write it myself, Retry the draft | The same |
| Pause, Resume | Always visible |
| Number and title | The same |
| Project | Head of the card, in the colour of the project |
| "New" since I last looked | The same |
| Claude is writing the prompt | Strip in the card |
| Failed draft, and when it is tried again | Strip in the card, and in the Inbox |
| Questions to answer, blocking or not | Strip in the card, and in the Inbox |
| Agent (Codex, Either and which one now) | Foot of the card |
| Model and effort when they differ from the default | Foot of the card |
| Runs in place, no branch | Foot of the card |
| Attempts so far | Foot of the card, from the second on |
| Waits for a task; after a task | Strip in the card |
| Waits because of the same files, or unknown files | Strip in the card |
| May change the same files | Strip in the card, quieter |
| Done at, commits, merged, in the branch of another | Foot of the card |
| Decisions for you, opens the tab | Strip in the card, and in the Inbox |
| Merge conflict with a branch | Strip in the card |
| Weekly budget spent, tries again at; the week is used up | Strip in the card |
| Running: the time worked | Foot of the card, large in Live runs |
| Running: waits until, for what, goes on in | Strip in the card, which turns grey |
| Running: steps | Bar in the card |
| Running: part of the weekly budget | Live runs, and the tab Usage |
| Running: last lines of the log | The last action on the card; the activity in Live runs; the full log in the panel |
| Running: branch and attempt | Live runs and the panel |
| Empty queue with New task | The same |

### The panel

| Function | Place in the new board |
|---|---|
| Opens beside the board, dragged at its left edge, one scrollbar at the right | The same |
| Escape or Close | The same, and Back on the phone |
| Overview: status, priority, folder, agent, starts after | Head of the panel, and a table of facts in Overview |
| All actions: Run now (with the reason when it cannot), Run next, Put on hold, Add to the queue, Pause, Resume, Run again, Start fresh, Retry the draft, Write it myself, Merge, Archive, Delete, Delete the branch | At the bottom of the panel, in every tab; the rarer ones under "More" |
| Limits and notes | Banner in the panel, or the first lines of Overview |
| Claude's questions with answers, kept while typing | Overview, and the Inbox |
| Same files as other tasks, Start after it | Overview |
| Your description, while the draft is not there | Overview |
| SUMMARY.md, formatted | Overview |
| Branch, base commit, commits, worktree | Head of the panel and Overview |
| Merge hint, merge command with Copy, merge check, Update or Combine with Claude | Overview; a conflict also has a banner that leads there |
| Steps, with the hint when the list is not kept | Overview |
| Progress notes, task folder | Overview, folded |
| Decisions: open, settled, choices made | The same tab |
| Prompt and settings: every field, locked while it runs | The same tab |
| Log of each attempt, live | Tab Log: Activity or Full log |
| Changes: files and diff | The same tab |
| Usage: limits with Change, used, expected, forecast, attempts | The same tab |

### New task, settings, the rest

| Function | Place in the new board |
|---|---|
| Two steps, folder picker with browsing, commit now, tasks that are not merged, Start from, all settings of a task, model list, template hints, question before closing | The same form in the new look |
| Dialog sizes changed by dragging | New task keeps it; Settings is a page now |
| Settings in five tabs, invalid field opens its tab | One page of cards; an invalid field is scrolled to |
| Extra tasks near the end of a window | Statistics |
| What the screensaver detector sees | Settings, "When I am away" |
| Phone address and QR code | Settings, "Phone" |
| Restore the default template | Settings, "Prompts" |
| Question before a task that may change the same files | The same dialog |
| Phone: one column at a time, last one remembered | Tabs that go with the sliding columns |
| Live updates from the service | The same |
| Installed on the home screen of a phone | The same |
