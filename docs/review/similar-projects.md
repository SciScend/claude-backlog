# Projects similar to claude-backlog

Checked on 2026-12-26, against claude-backlog at commit `a5a0a6f`. Everything here is read from
the projects' own repositories and documentation. Nothing was installed or run, so this says
what the projects claim, not how well they work.

## Short answer

**No project I found does everything claude-backlog does, but each single part exists somewhere,
and a few projects come close.** There are two kinds, and claude-backlog is where they meet:

- **Boards** run several agents side by side, each in its own worktree. Many are mature, but
  they are built for a person who is there and answers. Few plan the use of a subscription.
- **Quota queues** use what is left of a Claude subscription while the user is away. They know
  about the 5-hour and the weekly limit, but they are small, new, and mostly have no board.

The five closest, the closest first:

1. [Deus Ex Machina][dxm]: the most similar board. A queue across projects, a worktree for each
   card, questions with answers to click, statistics, Claude and Codex, and a pace that follows
   the 5-hour window. I found no part of the week kept for the user, and no start when they leave.
2. [SessionMaxxing][smx]: the most similar idea. A queue in the browser on Linux that fills
   unused 5-hour windows and keeps the week on pace. It has no worktrees and no Codex.
3. [gmwd][gmwd]: the most similar behavior. It starts when the user is idle, stops when they are
   back, and keeps a part of both limits. It has a terminal interface, no board in the browser.
4. [agent-kanban by DylanJones][dj]: a board with an Inbox that pauses at a usage limit and goes
   on by itself after the reset. It does not say that it keeps a part of the week.
5. [Kangentic][kang]: the most complete of the active boards that I looked at closely, with
   phone apps. At a limit it moves on to another account.

The first four have 0 stars on GitHub and are one to three months old
([1][dxm-api], [2][smx-api], [3][gmwd-api], [4][dj-api]). They show that the idea is in the air,
not that there is a safe replacement.

**Recommendation: go on with claude-backlog, and take ideas from the others**
([reasons](#recommendation)).

## Comparison

The table is in three parts with the same projects. How to read it:

- **The source of a row is the link on its name in the first part**, unless a cell has a link of
  its own.
- **"Not confirmed"** means that I did not find it in the pages I read. The project may have it.
- **"No"** is used only where the source says so, or describes another way of working.

### The board and the queue

| Project | Several projects | Priority and dependencies | Works alone from a queue | Worktree and branch | Diff and merge | Questions in one place |
|---|---|---|---|---|---|---|
| claude-backlog ([README](../../README.md)) | Yes, one board | 3 priorities; after one other task | Yes | Yes | Both | Inbox, answers to click |
| [Deus Ex Machina][dxm] | Yes, one board | Priority; dependencies not confirmed | Yes | Yes | Approve or ask for changes; a diff view and a merge button not confirmed | To-dos, answers to click |
| [SessionMaxxing][smx] | Yes, a folder for each task | [Priority; after up to 20 tasks][smx-doc] | Yes | [No, it works in the folder itself][smx-doc] | Changed files and commit; merge does not apply | Not confirmed |
| [gmwd][gmwd] | Yes, a repository for each topic | Priority 1 to 5; dependencies not confirmed | Yes, one job at a time | Yes | By hand, with git | Not confirmed |
| [agent-kanban (DylanJones)][dj] | Yes | Not confirmed | Yes, when the scheduler is on | Yes | Both, with comments on lines | Inbox |
| [Kangentic][kang] | Yes, a board for each and a common monitor | [Priority as a label and filter][kang-ov]; workflows with dependencies | Yes, [first in, first out][kang-sess] | Yes | Diff and pull request state; local merge not confirmed | Cards that need you are marked |
| [amux][amux] | [Yes][amux-wt] | Not confirmed | Yes, also schedules | [One checkout for a project, one task at a time][amux-wt] | [A person approves the result][amux-wt] | Not confirmed |
| [Autopilot][auto] | Yes, also several repositories in one project | Order of tasks; some tasks run alone | Yes, up to 6 at once | Yes, with 2 or more slots | Diff; a merge queue into a run branch, never into `main` | Not confirmed |
| [leftover][left] | Yes, all folders below one | Ranked by use and cost | Yes, one job at a time | Yes | By hand, with git | All questions before the start |
| [claude-overnight][over] | Yes, trusted repositories | A job can go first; a follow-up continues a job | Yes | Yes | By hand; a summary with the size of the diff | No, it makes assumptions |
| [claude-queue][cq] | Yes, a folder for each task | Priority 0 to 100; several dependencies | Yes | Not confirmed | Not confirmed | Not confirmed |
| [Vibe Kanban][vk] | [Project pages only export now][vk-rel] | Priority in the README, but see [below](#stopped-or-changed) | Not confirmed | Yes | Both, with comments on lines | Not confirmed |
| [Cline Kanban][cline] | Not confirmed | Chains of linked cards | Yes, linked cards with auto-commit | Yes | Both, with comments on lines | Not confirmed |
| [Kanban Code][kc] | Yes | Not confirmed | Not confirmed | Yes | Through GitHub pull requests | Column "Waiting" |
| [dev-3.0][dev3] | Yes, one overview | Priority; dependencies not confirmed | Scheduled runs; a queue not confirmed | Yes | Both, with comments on lines | A mark on the card |

### Limits, agents and access

| Project | Starts when the user is away | At the 5-hour limit | Keeps a part of the week | Claude and Codex | Statistics | Phone | Local, own subscription |
|---|---|---|---|---|---|---|---|
| claude-backlog | Yes, by the screensaver | Waits, continues the session | Yes, less each day | Both | Yes | Yes, over Tailscale | Yes |
| Deus Ex Machina | Not confirmed | Paces the runs; another agent can take over | Not confirmed; it shows the week | Both, and others | Yes | Phone layout; network access is off by default | Yes |
| SessionMaxxing | [In the hours that are usually quiet][smx-doc] | [Waits, continues the session][smx-doc] | [Yes, follows the pace of the week][smx-doc] | [Claude only; Codex was removed][smx-doc] | Yes | Not confirmed | Yes |
| gmwd | Yes, after 10 idle minutes | Always keeps 15% of the window | Yes, 10% by default | Claude only | Daily digest | Not confirmed | Yes |
| agent-kanban (DylanJones) | Not confirmed | Pauses, goes on after the reset | Not confirmed | Both, and others | Last usage only | From other devices, with a login | Yes |
| Kangentic | Not confirmed | [Goes on with another account][kang-acc]; waiting not confirmed | Not confirmed | Both, 16 in all | [Usage of each account][kang-acc] | iOS and Android | Yes |
| amux | Not confirmed | Holds the work until the reset | Not confirmed | Both, and others | Not confirmed | iOS app and browser | Yes, or its cloud |
| Autopilot | By hours and weekdays | Another agent takes over, or it waits | Not confirmed | Both, and others | Yes | Telegram | Yes |
| leftover | No, the user starts it | Waits | Yes, 5% by default, [not in the last 12 hours][left-src] | Claude only | Cost of each job | Not confirmed | Yes |
| claude-overnight | In a night window, 01:00 to 07:00 | Stops at 60%, goes on in the next window | Yes, stops at 80% of the week | Claude only | Not confirmed | Not confirmed | Yes |
| claude-queue | No, the user starts the worker | Pauses at 95% until the reset | 5% by default, the same threshold | Claude only | Counts by status | Not confirmed | Yes, but needs the session cookie of claude.ai |
| Vibe Kanban | Not confirmed | Not confirmed | Not confirmed | Both, 10 or more | Not confirmed | Not confirmed | Yes |
| Cline Kanban | Not confirmed | Not confirmed | Not confirmed | Not confirmed by name | Not confirmed | Not confirmed | Yes |
| Kanban Code | Not confirmed | [Tells the user when it resets][kc-conv] | Not confirmed | Claude; Codex not confirmed | Tokens and cost | iPhone app | Yes, or a remote machine |
| dev-3.0 | Not confirmed | [Shows both limits][dev3-limit]; waiting not confirmed | Not confirmed | Both, and others | Yes | Browser, with a QR code | Yes |

### Platform, license, price and activity

| Project | Platform | License | Price | Last release | Last commit | Stars |
|---|---|---|---|---|---|---|
| claude-backlog | Linux with systemd | MIT | Free | 0.1.0, 2026-12-24 | 2026-12-26 | - |
| Deus Ex Machina | Node.js; Windows is described, others not confirmed | MIT | Free | None | [2026-12-18][dxm-c] | [0][dxm-api] |
| SessionMaxxing | Linux; Docker | Apache-2.0 | Free | None on GitHub | [2026-11-14][smx-c] | [0][smx-api] |
| gmwd | macOS; Linux and Windows with less | [No license file found][gmwd-api] | Free | [0.2.1, 2026-10-31][gmwd-r] | [2026-10-31][gmwd-c] | [0][gmwd-api] |
| agent-kanban (DylanJones) | macOS service; others not confirmed; Docker | [No license file found][dj-api] | Free | None | [2026-10-01][dj-c] | [0][dj-api] |
| Kangentic | Windows, macOS, Linux | AGPL-3.0 | Free, no paid tier | [0.75.0, 2026-12-24][kang-r] | [2026-12-24][kang-c] | [169][kang-api] |
| amux | macOS, Linux | MIT with Commons Clause | Free; cloud from $39 a month | [Mac app, 2026-12-26][amux-r] | [2026-12-26][amux-c] | [600][amux-api] |
| Autopilot | macOS, Windows, Linux | FSL-1.1, Apache-2.0 after 2 years | Free | [0.1.78, 2026-12-19][auto-r] | [2026-12-19][auto-c] | [10][auto-api] |
| leftover | Linux, macOS, Windows | MIT | Free | None | [2026-11-23][left-c] | [0][left-api] |
| claude-overnight | macOS, Linux | MIT | Free | [0.7.2, 2026-10-05][over-pypi] | [2026-10-05][over-c] | [13][over-api] |
| claude-queue | Python; systems not confirmed | [MIT][cq-api] | Free | None | [2026-04-28][cq-c] | [24][cq-api] |
| Vibe Kanban | Started with `npx`; systems not confirmed | [Apache-2.0][vk-api] | Free | [0.1.48, 2026-12-05][vk-rel] | [2026-12-05][vk-c] | [29,081][vk-api] |
| Cline Kanban | Started with `npx`; systems not confirmed | Apache-2.0 | Free | [0.1.70, 2026-07-12][cline-r] | [2026-11-06][cline-c] | [1,407][cline-api] |
| Kanban Code | macOS 26, Windows | [Apache-2.0][kc-api] | Free | [0.1.32, 2026-08-10][kc-r] | [2026-12-26][kc-c] | [350][kc-api] |
| dev-3.0 | macOS, Windows (new), Linux without a window | [Apache-2.0][dev3-api] | Free | [1.69.0, 2026-12-24][dev3-r] | [2026-12-26][dev3-c] | [347][dev3-api] |

"Free" is the price of the tool. The subscription of the agent comes on top, as it does for
claude-backlog.

## The closest ones

### Deus Ex Machina

- **Better:** [recurring tasks in plain words][dxm], and cards made from Gmail, Slack or Jira. A
  card with a list can become one card for each item. The number of runs at once adapts to what
  is left of the 5-hour window. Another agent can take over at a limit. Its statistics also show
  how long finished work waits for review.
- **Missing:** I found nothing about a part of the week kept for the user, a start when they
  leave, or a check for conflicts between branches. A failed run is not tried again by itself.
- **For whom:** someone who works all day next to the board and also wants mail, calendar and
  recurring work in it.

### SessionMaxxing

- **Better:** it [learns the quiet hours][smx-doc] from the last 30 days, estimates when each
  task will start, and lets a task wait for up to 20 others. It can also open a new 5-hour window
  as soon as the last one ends.
- **Missing:** [separate branches][smx-doc]. A task changes the real folder, so two tasks of one
  repository never run together, and unwanted work has to be taken out by hand. Codex was
  removed. With its option to apply changes, a run also [pushes][smx-doc] when the branch has an
  upstream.
- **For whom:** someone on Linux with Claude only, who wants the windows full and does not need
  to review each task as a branch.

### gmwd

- **Better:** [safety][gmwd]. Jobs run in a sandbox without network and without
  `--dangerously-skip-permissions`, and gmwd makes the commits itself. claude-backlog runs
  Claude with that option. gmwd also spreads the week evenly over the windows that are left.
- **Missing:** a board, a diff view, Codex, and more than one job at a time. The check of
  keyboard and mouse works [only on macOS][gmwd]; elsewhere "idle" means that Claude Code was
  not used for 10 minutes. There is no license file, so its code may not be reused.
- **For whom:** someone on a Mac who likes the terminal and wants research and small fixes done
  from leftover usage.

### agent-kanban by DylanJones

- **Better:** the [way from report to merge][dj]: one agent sorts, one fixes, another one
  reviews (Codex by default), and comments on lines of the diff go back to the agent. Agents run
  in containers by default. It can import issues and pull requests from GitHub.
- **Missing:** nothing is said about a part of the week for the user or a start when they
  leave. It calls itself "fully vibe-coded, with human testing", has no license file, and its
  last commit is [from 2026-10-01][dj-c].
- **For whom:** someone who maintains a project with many issues and wants a second agent to
  review each fix.

### Kangentic

- **Better:** maturity and reach. [Phone apps with encryption, 16 agents, work on a remote host,
  installers for three systems][kang], columns with their own agent and actions, and workflows
  that span projects.
- **Missing:** the documents I read describe [another account][kang-acc] at a usage limit, not
  waiting for the reset, and no share of the week for the user. It says itself that it is
  [not for people who work on one task at a time][kang].
- **For whom:** someone who steers many agents at once and is there to answer them.

## What only claude-backlog has

I did not find these elsewhere. That is not proof: I went through the READMEs of about 60
projects, some only in part, and the further documents of some of them. I did not read their
code, and new ones appear every week.

- **The whole combination**: a board for several projects, a branch for each task, a merge on
  the board, waiting for the 5-hour limit, a part of the week kept, and a start when the user
  leaves. Without the board, gmwd is the nearest.
- **A kept part of the week that shrinks by a daily plan** down to nothing, with a value set by
  hand as the other choice. Others have a fixed share ([gmwd][gmwd], [leftover][left]) or a pace
  ([SessionMaxxing][smx-doc]).
- **A start from the screensaver on Linux.** gmwd has the same idea with other signs.
- **A weekly budget for each task**, in percent of the week, next to the common ceilings.
- **A check for conflicts between finished branches**, and a guess from the prompt which tasks
  would change the same files, so that they do not run together. SessionMaxxing solves this
  [more simply][smx-doc]: one task at a time for each repository.
- **The choice, for each task, to decide alone or to stop and ask**, with a report of the
  choices it made. Questions with answers to click exist elsewhere, such as in
  [Deus Ex Machina][dxm].

These are **not** unique, though they may look so: waiting for the reset, a kept part of the
week, a separate worktree, an Inbox, Claude next to Codex, and access from a phone.

## Ideas worth taking

In order of use for claude-backlog. "Effort" is my rough guess: small is up to about a day of
work, medium is several days.

| # | Idea | From | Effort | In `docs/design.md`? |
|---|---|---|---|---|
| 1 | **A message on the phone** when a task asks or fails, or the queue stops. Today a question can wait for hours without anyone knowing. | [Kangentic][kang], [Autopilot][auto] (Telegram) | Small | Yes, planned: section 11, phase 2 (ntfy) |
| 2 | **Comments on lines of the diff** that go back to the task as one new round. It fits "Run again with a note". | [agent-kanban][dj], [dev-3.0][dev3] | Medium | No |
| 3 | **Checks that the board runs itself** after a task, such as the project's tests, with the result on the card. Today the task reports on its own tests. | [Autopilot][auto], [Ravenseat][raven] | Medium | No |
| 4 | **Prepare the worktree**: copy the ignored files a project names (such as `.env`) and run its setup script. | [agent-kanban by lzhgus][lz], [dev-3.0][dev3] | Small | No; the preamble only warns that they are missing |
| 5 | **A review by the other agent** before I look: Codex reads what Claude did, or the other way round. | [agent-kanban][dj], [Kander][kander] | Medium | No |
| 6 | **Adapt the number of tasks to the window**, so that less is lost at the reset. | [Deus Ex Machina][dxm], [gmwd][gmwd] | Medium | Partly: section 5 and decision 22 only log what it would save |
| 7 | **Wait for several tasks**, not only one. | [SessionMaxxing][smx-doc], [claude-queue][cq] | Medium | Yes, as out of scope: section 13 |
| 8 | **Split a list into tasks** when a new task names several independent things. | [Deus Ex Machina][dxm] | Medium | No |
| 9 | **A sandbox as an option** for tasks that need no network. | [gmwd][gmwd], [agent-kanban][dj] | Medium or more | Only for Codex, and rejected there: section 15 |
| 10 | **Recurring tasks**, such as a weekly update of dependencies. | [Deus Ex Machina][dxm], [Claude Code][cc-routines] | Medium | Starting the queue at set times is out of scope: section 13 |

I would do 1 and 4 first: they are small and remove real waits and failures. For 6, wait for the
4 weeks of measurements that decision 22 asks for.

## Recommendation

**Go on with claude-backlog on its own, and take ideas, not a new base.**

1. **Switching would lose what it is for.** The large boards solve another problem: too many
   agents that wait for a person. I found no plan for the week in them.
2. **The projects with the same goal are no safer.** They are new, have few users, and each one
   lacks something basic: SessionMaxxing has no branches, gmwd no board, and Deus Ex Machina no
   kept part of the week that I could find.
3. **Large boards can stop too.** Vibe Kanban has [29,081 stars][vk-api], and the company behind
   it [closed][vk-end]. A small tool whose code you own does not have that risk.
4. **Combining brings little.** Two tools would each start tasks from the same limits without
   knowing of each other, and claude-nightshift already does the part that others would add.

**Code:** Deus Ex Machina and SessionMaxxing have licenses that allow reuse in an MIT project,
if their notices are kept. From gmwd and agent-kanban (DylanJones) take ideas only, as they have
no license file. Kangentic is under the AGPL, so its code does not fit into an MIT project.

**When to look again:**

- **Claude Code itself.** It already [waits for a limit and continues][cc-wait] in an open
  session (on by default, up to three times in a row), and [agent view][cc-agents] runs background
  sessions in worktrees. If it gets a queue and a kept part of the week, most of the reason for
  claude-backlog is gone.
- **Deus Ex Machina**, if it learns to keep a part of the week. It would then be a real
  alternative, also on Windows.

I would check both again in about three months.

## Also checked

### Ready-made services

| Service | What it does | Main difference | Price |
|---|---|---|---|
| [Linear's coding agent][linear] | Works on issues in the cloud and opens pull requests; automations can start it | Not on your computer. Uses Linear's AI credits, or [your own API key or a linked Claude organization][linear] | [Plans from $0; the agent by usage][linear-price] |
| [GitHub Copilot in the cloud][copilot] | Works on tasks and opens pull requests; has automations | Only for repositories on GitHub; one branch and one pull request for each task; [59 minutes at most][copilot] on GitHub Actions | [In the paid plans, from $10 a month][copilot-price] |
| [Claude Code: scheduled tasks in the cloud][cc-routines] | Runs a prompt at set times, on an API call or on a GitHub event | A fresh clone in the cloud, on your subscription; research preview. Triggers, not a queue with priorities | Part of the Claude plans from Pro |
| [Claude Code Desktop: scheduled tasks][cc-desktop] | The same on your computer, with a worktree as an option | Only while the app is open and the computer awake | Not confirmed separately |
| [Claude Code: agent view][cc-agents] | One list of background sessions across projects | A session starts when you send it. Research preview | Not confirmed separately |

### Stopped or changed

- **Vibe Kanban**: the sources that disagree are both right. The company [closed on
  2026-04-10][vk-end] and handed the project to the community. Version 0.1.44 [turned the project
  pages into an export page][vk-rel], and the announcement lists kanban issues among the remote
  services to be removed. Releases still come: [three from 2026-11-15 to 2026-12-05][vk-rel], two
  of them for security. So it is maintained, but its README still describes a board that was
  announced to go.
- **Auto-Claude** is now [Aperant][aperant]. The current version only gets maintenance, while 3.0
  is built in another repository. The last commit here is [from 2026-06-14][aperant-c].
- **claude-autopilot** (hseinmoussa), a queue for the command line, has no commit after
  [2026-02-08][cap-c].

### Other projects

- **Boards and orchestrators:**
  - [Conductor][conductor]: agents in parallel on a Mac or in its cloud; price not confirmed.
  - [Claude Squad][squad]: sessions in worktrees, in the terminal.
  - [Nimbalyst][nimb]: a visual workspace with a board of sessions and an iOS app.
  - [Agentbox][agentbox]: agents as an inbox; the order of the projects decides what runs first.
  - [Multica][multica]: a shared board for a team and its agents; [free for 2 members][multica-price].
  - [Symphony][symphony] by OpenAI: gives each open issue of a tracker an agent.
  - [agent-board by codeplant][codeplant]: an encrypted board with workers on Linux or macOS,
    which [holds back less urgent tasks][codeplant-lim] above a chosen usage.
- **Boards that run no agents by themselves:** [Backlog.md][bmd] keeps tasks as Markdown in the
  repository. The user gives them to an agent.
- **Queues and limits:**
  - [MindAttic.Orchestrator][mind]: fills each 5-hour window to about 98% and
    [keeps 10% of the week][mind]. It is for Windows, works directly on `main`, and all rights
    are reserved.
  - [groundcrew][ground]: takes tasks from a tracker and follows a [weekly paced budget][ground-conf].
  - [claude-auto-resume][resume]: a script that continues one session after a limit.
  - [claude-code-queue by davorinpavlica][davor]: a queue for macOS that starts at the reset.
- **Found through the first list, not compared closely:** [openkanban][openkanban],
  [claude-agents-dashboard][epatel], [agent-kanban by saltbo][saltbo],
  [agent-task-board][davidcjw] and [Kagan][kagan].

## How this was checked

- READMEs and further documents were read through the GitHub API; dates, licenses and stars come
  from the same API on 2026-12-26. "Last commit" is the newest one on the default branch.
- Services were read in their own documentation and price pages.
- Comparison articles were used only to find names. Many are written by the maker of one of the
  tools, such as [Nimbalyst on Vibe Kanban][nimb-blog]. No fact here rests on one.

[dxm]: https://github.com/fabriciopf/deus-ex-machina
[dxm-c]: https://github.com/fabriciopf/deus-ex-machina/commits/main
[dxm-api]: https://api.github.com/repos/fabriciopf/deus-ex-machina
[smx]: https://github.com/alexdalat/sessionmaxxing
[smx-doc]: https://github.com/alexdalat/sessionmaxxing/blob/main/AGENTS.md
[smx-c]: https://github.com/alexdalat/sessionmaxxing/commits/main
[smx-api]: https://api.github.com/repos/alexdalat/sessionmaxxing
[gmwd]: https://github.com/riceball-tw/gmwd
[gmwd-r]: https://github.com/riceball-tw/gmwd/releases
[gmwd-c]: https://github.com/riceball-tw/gmwd/commits/main
[gmwd-api]: https://api.github.com/repos/riceball-tw/gmwd
[dj]: https://github.com/DylanJones/agent-kanban
[dj-c]: https://github.com/DylanJones/agent-kanban/commits/main
[dj-api]: https://api.github.com/repos/DylanJones/agent-kanban
[kang]: https://github.com/Kangentic/kangentic
[kang-ov]: https://github.com/Kangentic/kangentic/blob/main/docs/user-guide/overview.md
[kang-sess]: https://github.com/Kangentic/kangentic/blob/main/docs/user-guide/sessions-and-worktrees.md
[kang-acc]: https://github.com/Kangentic/kangentic/blob/main/docs/integrations/accounts.md
[kang-r]: https://github.com/Kangentic/kangentic/releases
[kang-c]: https://github.com/Kangentic/kangentic/commits/main
[kang-api]: https://api.github.com/repos/Kangentic/kangentic
[amux]: https://github.com/mixpeek/amux
[amux-wt]: https://github.com/mixpeek/amux/blob/main/docs/project-single-worktree.md
[amux-r]: https://github.com/mixpeek/amux/releases
[amux-c]: https://github.com/mixpeek/amux/commits/main
[amux-api]: https://api.github.com/repos/mixpeek/amux
[auto]: https://github.com/AutopilotFoundry/autopilot
[auto-r]: https://github.com/AutopilotFoundry/autopilot/releases
[auto-c]: https://github.com/AutopilotFoundry/autopilot/commits/main
[auto-api]: https://api.github.com/repos/AutopilotFoundry/autopilot
[left]: https://github.com/iampreetdave-max/leftover
[left-src]: https://github.com/iampreetdave-max/leftover/blob/main/skills/leftover/leftover.py
[left-c]: https://github.com/iampreetdave-max/leftover/commits/main
[left-api]: https://api.github.com/repos/iampreetdave-max/leftover
[over]: https://github.com/rohanprichard/claude-overnight
[over-pypi]: https://pypi.org/project/claude-overnight/
[over-c]: https://github.com/rohanprichard/claude-overnight/commits/main
[over-api]: https://api.github.com/repos/rohanprichard/claude-overnight
[cq]: https://github.com/vasiliyk/claude-queue
[cq-c]: https://github.com/vasiliyk/claude-queue/commits/main
[cq-api]: https://api.github.com/repos/vasiliyk/claude-queue
[vk]: https://github.com/BloopAI/vibe-kanban
[vk-rel]: https://github.com/BloopAI/vibe-kanban/releases
[vk-end]: https://vibekanban.com/blog/shutdown
[vk-c]: https://github.com/BloopAI/vibe-kanban/commits/main
[vk-api]: https://api.github.com/repos/BloopAI/vibe-kanban
[cline]: https://github.com/cline/kanban
[cline-r]: https://github.com/cline/kanban/releases
[cline-c]: https://github.com/cline/kanban/commits/main
[cline-api]: https://api.github.com/repos/cline/kanban
[kc]: https://github.com/langwatch/kanban-code
[kc-conv]: https://github.com/langwatch/kanban-code/blob/main/docs/conversations.md
[kc-r]: https://github.com/langwatch/kanban-code/releases
[kc-c]: https://github.com/langwatch/kanban-code/commits/main
[kc-api]: https://api.github.com/repos/langwatch/kanban-code
[dev3]: https://github.com/h0x91b/dev-3.0
[dev3-limit]: https://github.com/h0x91b/dev-3.0/blob/main/change-logs/2026/07/05/feature-agent-rate-limit-indicator.md
[dev3-r]: https://github.com/h0x91b/dev-3.0/releases
[dev3-c]: https://github.com/h0x91b/dev-3.0/commits/main
[dev3-api]: https://api.github.com/repos/h0x91b/dev-3.0
[raven]: https://github.com/vegardjorg/ravenseat
[lz]: https://github.com/lzhgus/agent-kanban
[kander]: https://github.com/dualface/kander
[cc-wait]: https://code.claude.com/docs/en/interactive-mode#wait-for-a-usage-limit-to-reset
[cc-agents]: https://code.claude.com/docs/en/agent-view
[cc-routines]: https://code.claude.com/docs/en/routines
[cc-desktop]: https://code.claude.com/docs/en/desktop-scheduled-tasks
[linear]: https://linear.app/docs/linear-cloud-coding-agent
[linear-price]: https://linear.app/pricing
[copilot]: https://docs.github.com/en/copilot/concepts/copilot-surfaces/copilot-on-github
[copilot-price]: https://github.com/features/copilot/plans
[aperant]: https://github.com/AndyMik90/Aperant
[aperant-c]: https://github.com/AndyMik90/Aperant/commits/develop
[cap-c]: https://github.com/hseinmoussa/claude-autopilot/commits/main
[conductor]: https://www.conductor.build/
[squad]: https://github.com/smtg-ai/claude-squad
[nimb]: https://github.com/Nimbalyst/nimbalyst
[nimb-blog]: https://nimbalyst.com/blog/vibe-kanban-after-bloop-whats-next/
[agentbox]: https://github.com/savannahfeder/agentbox
[multica]: https://github.com/multica-ai/multica
[multica-price]: https://multica.ai/pricing
[symphony]: https://github.com/openai/symphony
[codeplant]: https://github.com/codeplant-de/agent-board
[codeplant-lim]: https://github.com/codeplant-de/agent-board/blob/main/docs/workers.md
[bmd]: https://github.com/MrLesk/Backlog.md
[mind]: https://github.com/mindattic/MindAttic.Orchestrator/blob/main/docs/overview.md
[ground]: https://github.com/ClipboardHealth/groundcrew
[ground-conf]: https://github.com/ClipboardHealth/groundcrew/blob/main/docs/configuration.md
[resume]: https://github.com/terryso/claude-auto-resume
[davor]: https://github.com/davorinpavlica/claude-code-queue
[openkanban]: https://github.com/TechDufus/openkanban
[epatel]: https://github.com/epatel/claude-agents-dashboard
[saltbo]: https://github.com/saltbo/agent-kanban
[davidcjw]: https://github.com/davidcjw/agent-task-board
[kagan]: https://github.com/kagan-sh/kagan
