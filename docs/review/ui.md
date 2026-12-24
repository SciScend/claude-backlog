# Review of the board (page and API behind it)

Reviewed at commit `99179d93f752`. Nothing in the code was changed.

## Summary

28 findings: 2 critical, 5 high, 11 medium, 10 low. All are confirmed.

The five that matter most:

1. **U1**: "Start from" in the New task form is always sent as the current branch, so a task
   that should start from another branch, or after another task, does not.
2. **U2**: Cancel in the question of Run now leaves a held task in the queue, where it runs.
3. **U3**: a second click on "Add to the queue" adds, and runs, the task twice.
4. **U4**, **U5**, **U6**: text that I typed (answers, a note, a prompt) disappears without a
   question: on a change of tab, when an earlier note is read, or after one failed request.
5. **U7**: the tab Log shows the actions of the old attempt under the name of the new one.

How the findings were confirmed: the page's scripts ran unchanged in Node, over a small
stand-in for the DOM, against a separate board with the fakes of `tests/`; the stored result
was read back with the API. Paths of page files are below `src/claude_backlog/static/`.

## Findings

### U1. The choice in "Start from" is lost: the task starts from the current branch

- **Severity**: critical (a task that should wait for another one runs at once, without its work)
- **Status**: confirmed (script: the body of `POST /api/tasks`)
- **Where**: `new-task.js:600` and `new-task.js:548` (`projectReady()` before `formData()`),
  `new-task.js:392-395` (`checkProject()` builds the list again)
- **How to see it**: in a repository with the branches `main` (checked out) and `dev`, open New
  task, write a description, choose `dev` in Start from, press Add to the queue. The request has
  `base_branch: "main"`. The same happens with "after" a task: `after_task` is not sent. It
  happens with "Write it myself" too, and after "Commit now" (`new-task.js:482`). The request
  should have what was chosen.
- **Suggested fix**: in `checkProject()` keep the chosen value when the path is the same and the
  value is still in the new list. The hint "starting from main" (`new-task.js:397`) should follow
  the choice too. Test: run `addDescribed()` in Node with a chosen branch, and with `after:`, and
  compare the body that is sent.
- **Size of the fix**: small

### U2. Cancel in the question of "Run now" puts a held task into the queue

- **Severity**: critical (the task runs later although I cancelled)
- **Status**: confirmed (script, and the status read back)
- **Where**: `board.js:284`
- **How to see it**: one task runs and changes `src/a.py`. Drop a card from On hold, whose prompt
  names `src/a.py`, on Running. The board asks "Start a task that changes the same files?"; press
  Cancel. The task is now `queued`, and the queue starts it when the other one ends. The board first
  sends `queue` and only then `run-now`. docs/design.md, "Run now on a task", says that nothing
  starts and nothing moves until I decide. A refusal of `run-now` leaves it in the queue as well.
- **Suggested fix**: let `run-now` accept a held task and queue it only when it goes on; or put
  the task back on hold after Cancel. Test: the API test of an overlap with a held task expects
  the status `hold` afterwards.
- **Size of the fix**: small

### U3. A double click adds a task twice, and sends a note twice

- **Severity**: high (two equal tasks run and spend usage; it needs a double click)
- **Status**: confirmed (script: two `POST /api/tasks`; two equal notes stored)
- **Where**: `new-task.js:584-611` (`createTask`, `addDescribed`), `log.js:255` (`sendNote`)
- **How to see it**: fill the New task form and double click Add to the queue: two tasks are
  created. In the tab Log of a running task, double click Send: the note is stored twice. The
  second click should do nothing while the first request is under way.
- **Suggested fix**: disable the button until the answer comes, as `commitChanges()` does with
  `commitNow.busy`. Test: call the function twice without waiting and count the requests.
- **Size of the fix**: small

### U4. Typed answers and notes are dropped without a question

- **Severity**: high (loses what I wrote in ordinary use)
- **Status**: confirmed (script for the change of tab; the other ways read in the code)
- **Where**: `panel.js:840` (`mayLeaveTask` knows only `#edit-form`), `inbox.js:90`
  (`chooseItem`), `settings.js:256` (`beforeunload` only for Settings)
- **How to see it**: open a task that asks, type an answer of your own, click the tab Log and go
  back to Overview: the field is empty. The same with Esc, Close, another task, another item of the
  Inbox, and with a note typed in Log. The prompt and the settings of a task do ask "Discard the
  changes?". A reload of the page asks only in Settings, and not for a changed prompt or a filled
  New task form.
- **Suggested fix**: count changed answer fields and a filled note as unsaved in `mayLeaveTask()`,
  ask the same in the Inbox, and use one function for `beforeunload`. Test: type in `[data-q]`,
  call `openTask(id, "log")` and expect the question.
- **Size of the fix**: medium

### U5. A note that I am typing is wiped when the task reads the previous one

- **Severity**: high (loses what I wrote, at a moment I cannot foresee)
- **Status**: confirmed (script)
- **Where**: `log.js:143` and `log.js:246` (the hint "not read yet" is in the same HTML as the field)
- **How to see it**: send a note to a running task, begin to type a second one, and wait until the
  task has read the first. The hint under the field changes, so the form is drawn again and the
  field is empty. The text should stay.
- **Suggested fix**: draw the hint in an element of its own, or carry the text and the caret over as
  `renderOverview()` does with the answers. Test: fill `#note-text`, set the last note to read, call
  `renderPanel()` and expect the text.
- **Size of the fix**: small

### U6. One failed request closes the panel and loses an unsaved prompt

- **Severity**: high (loses work; most likely on a phone, where a connection drops for a moment)
- **Status**: confirmed (script)
- **Where**: `panel.js:77-82` (`loadDetail`)
- **How to see it**: change the prompt of a task and do not save. Let `GET /api/state` work and the
  `GET /api/tasks/{id}` after it fail once. The panel closes with the toast "Failed to fetch";
  opened again it has the old prompt. It should close only when the task no longer exists.
- **Suggested fix**: give the errors of `api()` their HTTP status, and close the panel only for a
  task that was not found; for anything else keep it as it is. Test: a fetcher that fails once, with
  a changed `#edit-form`.
- **Size of the fix**: small

### U7. The tab Log shows the old attempt under the name of the new one

- **Severity**: high (wrong information, and no way to see that it is wrong)
- **Status**: confirmed (script)
- **Where**: `log.js:37` (the activity keeps the first attempt it got), `log.js:132` (the heading
  takes the newest), `log.js:201-206` (the full log is asked for without the attempt)
- **How to see it**: open the tab Log of a running task, press Pause, then Resume, and leave the tab
  open. The heading and the list say the new attempt, "running", but the rows are those of the old
  one and nothing new comes. With Full log open the board asks for the new attempt from the offset
  of the old one: the text of both is joined, and the beginning of the new one is missing.
- **Suggested fix**: when no attempt was chosen and the newest one is another than that of
  `logTab.activity`, begin anew as `chooseRun()` does; always send `run` for the full log. Test:
  answer first with run 5, then with run 6, and expect only the text of 6.
- **Size of the fix**: small

### U8. Text typed in Settings changes under the hands when the page updates itself

- **Severity**: medium
- **Status**: confirmed (script for the values; how a browser treats a half typed number is to be
  checked there)
- **Where**: `settings.js:118-122` (every new state fills the changed fields from their parsed
  values), `settings.js:91-94`
- **How to see it**: in "Folders that hold your projects" type a path and Enter. When any task
  changes, the new line is gone, and what follows is joined to the first path. In Weekly budget type
  `1.0`; after an update it is `1`, so a further `5` gives 15 instead of 1.05.
- **Suggested fix**: remember that a setting was changed and leave the text of its field alone; fill
  only the fields that were not changed, and only when the settings really differ (`state.settings`
  is a new object each time). Test: type `"/one\n"`, call `refresh()`, expect the same text.
- **Size of the fix**: small

### U9. The toast "The queue is started" also comes when it is not started

- **Severity**: medium
- **Status**: confirmed (API and script for a; b is read in `runner.py:377-393`, which leaves
  `stop_mode` as it is)
- **Where**: `frame.js:680-683`, `frame.js:711`; the answer is `{"started": false}` from
  `server.py:936-939`
- **How to see it**: (a) with a claude-nightshift that does not belong to the board
  (`FAKE_NS_PROTOCOL=none`), press Run now: the toast says "The queue is started." and nothing runs.
  (b) In a run that started while I was away press Stop after this task and then Keep running: the
  toast says "It keeps running when you come back.", but `stop_mode` stays `after` and the queue
  stops after the task.
- **Suggested fix**: look at `started` in the answer and show the reason; let Keep running take back
  "Stop after this task", or hide it then. Test: an answer with `started: false` gives an error toast.
- **Size of the fix**: small

### U10. A task can be started while a change of its prompt is not saved

- **Severity**: medium (the task runs with the old prompt; the change can then not be saved while it
  runs)
- **Status**: confirmed (script: the select stays; the rest read in the code)
- **Where**: `panel.js:106` (state select) and `panel.js:116` (banner); only the foot hides its
  actions, `panel.js:267`
- **How to see it**: open a queued task, change the prompt, and choose "Running: run it now" in the
  state select at the top. The task starts with the saved prompt, without a question.
- **Suggested fix**: ask `mayLeaveTask()`, with Save as a third choice, at the start of `doAction()`
  when the task is the open one and the form is changed. Test: `doAction(id, "run-now")` with a
  changed form sends nothing before the answer.
- **Size of the fix**: small

### U11. File names that are not ASCII are shown as octal codes

- **Severity**: medium (every such name, with git's own default settings)
- **Status**: confirmed (`git diff` with `core.quotepath=true`, git's default, through `parseDiff()`)
- **Where**: `gitops.py:354` (`diff`); the regular expressions at `panel.js:891` and `panel.js:903`
- **How to see it**: let a task commit a file with a Cyrillic or accented name, on a computer where
  `core.quotepath` is not set to false. The tab Changes calls the file
  `"a/src/\320\277...py" "b/src/\320\277...py"`. It should show the name.
- **Suggested fix**: run git with `-c core.quotepath=false` in `gitops.git()`, and use `-z` where
  names are read. The function `changed_names()` has the same output, and its names are compared with
  those of `ls-tree -z`; whether the check for the same files misses such a file is for the review of
  the engine. Test: a commit with a non-ASCII name and a git configuration without the option.
- **Size of the fix**: small

### U12. After a failed request Statistics shows the old figures under the new period

- **Severity**: medium
- **Status**: confirmed (script)
- **Where**: `stats.js:62` keeps the error, `stats.js:85-91` shows it only when there is no data yet
- **How to see it**: open Statistics with 30 days, let the next request fail, press 7 days. The
  button 7 days is pressed, the figures are those of 30 days, and no error is shown.
- **Suggested fix**: show the error above the figures, or draw nothing when the data is for another
  period or project than the chosen one. Test: `renderStats()` with a failing fetcher.
- **Size of the fix**: small

### U13. The filter Archived does not show a task that was archived from the panel

- **Severity**: medium (the toast sends me to this list)
- **Status**: confirmed (script)
- **Where**: `list.js:24`, `list.js:88`; the action at `panel.js:323-327` does not empty `list.archived`
- **How to see it**: in List open the filter Archived, go back to All, open a task and archive it in
  the panel. The toast says "List shows it under the filter Archived."; the filter does not have it,
  also after an update of the page, until I leave List. In the same way a task that was run again or
  deleted from the panel stays in the list.
- **Suggested fix**: forget `list.archived` with every new state, as the Inbox does with its details.
  Test: read the archived tasks, archive one with `doAction()`, expect it among the rows.
- **Size of the fix**: small

### U14. When the usage can no longer be read, the bars keep the old figures without a word

- **Severity**: medium (the figures decide when I start work)
- **Status**: confirmed (unambiguous in the code of both sides)
- **Where**: `usage.py:251-267` (an error keeps `value`), `frame.js:226-228` (the problem is shown only
  without a value)
- **How to see it**: let the usage be read once, then let `claude-nightshift --usage-json` fail. The
  menu goes on showing the last percentages, later with "resets in 0m". `/api/state` has the error
  in `usage.error`, but the page does not show it.
- **Suggested fix**: show the error and the age of the figures also when there is a value; the API
  would have to give the time of the last good reading, since `read_at` is that of the last attempt.
  Test: `renderUsage()` with a value and an error shows `#meter-problem`.
- **Size of the fix**: small

### U15. Links in a report lead away from the board, and images are loaded from the network

- **Severity**: medium
- **Status**: confirmed (the HTML in `summary_html`)
- **Where**: `decisions.py:20`, `decisions.py:53`; shown at `panel.js:401`
- **How to see it**: let a report have `[the notes](docs/notes.md)` and an image from another
  server. The link becomes `<a href="docs/notes.md">`: a click leaves the board for an address of the
  service that does not exist, and what was typed is lost. The image is asked for from the other
  server when the task is opened, while docs/design.md, section 3, says that the page talks only to
  the service on this computer. Raw HTML is escaped correctly.
- **Suggested fix**: open web links in a new tab with `rel="noopener noreferrer"`, show relative links
  as text, and show an image as a link. Test: render a summary with the three and compare.
- **Size of the fix**: small

### U16. With 300 finished tasks every update of the page takes more than a second

- **Severity**: medium
- **Status**: confirmed (measured with 300 finished tasks of one repository, each with a branch)
- **Where**: `server.py:309-314` (`_commit_count`, one `git rev-list` for each task),
  `server.py:613` (`_detail` builds all cards for one task)
- **How to see it**: `GET /api/state` took 1.2 s and gave 515 KB, `GET /api/tasks/{id}` 1.2 to 1.3 s;
  `/api/live` took 2 ms and `/api/stats` 12 ms. About four fifths of it are the 305 processes of
  `rev-list`. The page asks for the state after every change, and for the open task after it, so an
  action shows its result after more than two seconds.
- **Suggested fix**: keep the number of commits by the hashes of base and branch, as
  `conflicts._cached` does, reading all branches of a repository with one `for-each-ref`; in
  `_detail` build only the cards that are needed. Test: count the git processes of a second
  `/api/state`.
- **Size of the fix**: medium

### U17. Opening a task does not take the keyboard to it, and "Answer" does so only the second time

- **Severity**: medium (keyboard and screen reader)
- **Status**: confirmed (script)
- **Where**: `panel.js:13-23` (`openTask` does not wait for the details), `panel.js:293-298`
- **How to see it**: press Enter on a card: the panel opens, the focus stays on the card, and Tab goes
  through the rest of the page before it reaches the panel. In List press Answer: the panel opens
  without the focus in the answer; press it again and the focus is there. "Write it myself" and
  "Write a note" depend on the same.
- **Suggested fix**: let `openTask()` return after `loadDetail()`, so that the actions find their
  field; after opening with the keyboard focus the heading of the panel (`closeTask` already gives
  the focus back). Test: `doAction(id, "answer")` with a closed panel puts the focus on
  `.ask-answer`.
- **Size of the fix**: small

### U18. After a toast over the list of keys no toast can be shown any more

- **Severity**: medium (rare, but errors are then silent until a reload)
- **Status**: confirmed (script: `toast()` throws)
- **Where**: `main.js:134`; `core.js:226` moves `#toasts` into the open dialog
- **How to see it**: start something slow, press `?`, and let the toast come while the list of keys is
  open; close it. `#toasts` is removed with the dialog. From then on `toast()` throws, and `act()` no
  longer updates the page after an action.
- **Suggested fix**: move `#toasts` back to the body before the dialog is removed, as `confirmIt()`
  does (`core.js:318`); best in one function for all three dialogs. Test: open, toast, close, toast.
- **Size of the fix**: small

### U19. A change of another task takes the focus out of the tab Settings of a task

- **Severity**: low
- **Status**: confirmed (script: the form is replaced and the focused field is no longer in the page)
- **Where**: `panel.js:731-737` (`innerHTML` without `keepFocus`)
- **How to see it**: put the cursor in Weekly budget of a task and wait until another task of the same
  repository starts or ends: its state is in the list "Start after", so the whole form is drawn
  again. What I type next goes nowhere.
- **Suggested fix**: use `keepFocus()` and give the fields a `data-key`. Test: focus the field, change
  the state of another task, call `renderPanel()`, expect the focus in the same field.
- **Size of the fix**: small

### U20. "Press Run now to go on with the queue" comes after settings that make no room

- **Severity**: low
- **Status**: confirmed (script)
- **Where**: `frame.js:277-282`
- **How to see it**: with an idle queue that has a task, change the agent from Claude to Codex, the
  screensaver minutes from 15 to 99, or "stop early by" to a larger number, and save. The toast adds
  the sentence each time, because any larger value counts, also of a text. Larger margins even make
  less room.
- **Suggested fix**: look only at the settings that make room (`window_limit`, `keep`, `budget`,
  `max_windows`, `parallel`, and smaller margins). Test: a table of changes and expected hints.
- **Size of the fix**: small

### U21. Long logs and large diffs are cut without saying so

- **Severity**: low
- **Status**: confirmed (code of the API; `parseDiff()` with a cut diff)
- **Where**: `server.py:917-918` (the full log begins 200,000 bytes before its end), `gitops.py:355-356`
  with `panel.js:887`
- **How to see it**: open Full log of an attempt with a log of 1 MB: it begins in the middle of a line,
  and there is no way to the beginning (Activity has "Show it from the start"). With a diff of more
  than 2 MB the tab Changes counts only the files before the cut as "files changed", and the line
  "[diff truncated]" is dropped.
- **Suggested fix**: return whether the text was cut and say it above the text, with a button for the
  whole log as in Activity. Test: a log over the limit gives `cut: true`; a cut diff gives a hint.
- **Size of the fix**: small

### U22. "Write it myself" for the second time ignores a changed description

- **Severity**: low
- **Status**: confirmed (script)
- **Where**: `new-task.js:549`
- **How to see it**: write a description, press Write it myself, then Back, change the description and
  press Write it myself again. The prompt still has the first text. The description is not sent with
  the task, so the change is lost without a word.
- **Suggested fix**: build the prompt again when it was not changed by hand since it was built;
  otherwise say under the field that the description changed. Test: the steps above in Node.
- **Size of the fix**: small

### U23. "Up" and "Down" seem to do nothing while a filter or the search is on

- **Severity**: low
- **Status**: confirmed (script: the task moves by one place among all tasks)
- **Where**: `board.js:351-363`
- **How to see it**: search for a word that hides the task above a queued one and press Up. The task
  goes over the hidden one; what is seen does not change and no message comes. Dragging is made for
  this case (`dropBody`).
- **Suggested fix**: move over the next task that is shown, in the way of `dropBody`. Test: three
  queued tasks, the middle one hidden; Up on the last one goes to index 0.
- **Size of the fix**: small

### U24. An archived task that was merged offers the merge command again

- **Severity**: low
- **Status**: confirmed (API and code)
- **Where**: `server.py:614-617` (`merged=False` for every archived task), `panel.js:466`
- **How to see it**: merge a task, archive it and open it from the filter Archived. "Merged into
  main." is gone, and the `git merge` command to copy is there.
- **Suggested fix**: work out `merged` for the one archived task as for the others. Test: the detail
  of a merged and archived task has `merged: true`.
- **Size of the fix**: small

### U25. When the service does not answer, the messages mislead

- **Severity**: low
- **Status**: confirmed (script)
- **Where**: `core.js:198` (the browser's own text), `new-task.js:405-408` with `new-task.js:508`,
  `frame.js:530-539`
- **How to see it**: stop the service. An action says only "Failed to fetch". Add in the New task form
  says "The project folder does not exist.", though it could not ask. A click on a filter removes the
  bar "The board cannot reach the service" until the next try of the live connection.
- **Suggested fix**: translate a failed `fetch` in `api()` into "The service does not answer. Is it
  running?"; let `projectReady()` tell the two cases apart; draw the notices only when not `lost`.
  Test: the three steps with a failing fetcher.
- **Size of the fix**: small

### U26. Names and roles that a screen reader misses

- **Severity**: low
- **Status**: confirmed (in the HTML; how each reader says it is not tested)
- **Where**: `index.html:129`, `index.html:414`, `index.html:286`, `core.js:308`, `panel.js:359`,
  `main.js:130`
- **How to see it**: the usage line of the phone has an `aria-label` that replaces its two percentages;
  the error of the New task form has no `role="alert"`, unlike the other three form errors; the tabs of
  the panel have no `tabpanel`; the dialogs made by the scripts have no name.
- **Suggested fix**: put the figures into the label, add `role="alert"`, connect tabs and panel with
  `aria-controls`, and give each dialog `aria-labelledby` its heading. Test: check the attributes in
  the files, as `tests/test_contrast.py` checks the colors.
- **Size of the fix**: small

### U27. Three smooth scrolls ignore "reduce motion"

- **Severity**: low
- **Status**: confirmed (code; `showColumn` in the same file does look at it)
- **Where**: `board.js:236`, `panel.js:303`, `stats.js:353`
- **How to see it**: turn on reduced motion in the system and press "Show" at a merge conflict: the
  panel glides there. The rule in `style.css:565` stops animations and transitions, not scrolls that a
  script starts.
- **Suggested fix**: one helper that gives `"smooth"` or `"instant"`, used in all four places. Test: no
  other `behavior: "smooth"` in the scripts.
- **Size of the fix**: small

### U28. Words that do not say what happens, or differ from place to place

- **Severity**: low
- **Status**: confirmed (texts and code)
- **Where**: `board.js:330-331` and `board.js:124`; `index.html` (New tasks, `resume_session`);
  `core.js:93`, `core.js:102`
- **How to see it**:
  - Resume says "Back at the top of the queue", but the task goes to the top of its priority
    (`tasks.py:629`): with a task of High priority waiting, a Normal one is not the next. The toast after
    an answer says it correctly ("at the top of its priority").
  - Under New tasks: "'Default' is what Claude Code's own settings say". That holds for the model and
    effort of Claude, not for Agent and Decisions, which stand in the same card, nor for Codex.
  - "Continue the previous session" is On or Off in Settings, and Yes or No in a task.
  - Dates have the language of the browser in an English page ("Do., 24. Dez." with German), while
    amounts of money are always in the English form.
- **Suggested fix**: change the texts; use `en-GB` or another fixed form for dates. Test: `when()`
  under another locale gives the English form.
- **Size of the fix**: small

## Decisions worth another look

- **"Stop after this task" cannot be taken back** (docs/design.md, section 3, "The header", has only
  Stop now beside it). It is one click without a question; for a long task the only way back is to be
  there when it ends and press Run now. The button could become "Go on after this task".
- **Run now on a task sets High priority** (section 4). It stays High after a pause or a failed
  attempt, so a task that I started once out of turn keeps going before the others.

## To check in the browser

1. **Number fields in Settings** (U8): while a task runs, type `12.` in Weekly budget and wait for an
   update. Is the field emptied, or the cursor moved?
2. **Save bar in Settings with a task open**: change a setting, then open a task with Ctrl K. Can Save
   settings still be reached, or does the panel cover it?
3. **List with a task open**, in a window of about 1100 px: are the columns that the panel leaves free
   enough to tell the tasks apart?
4. **Focus after an update** (U17, U19): go through a card, the panel and the Inbox with Tab only,
   while a task runs. Does the focus ever jump to the top of the page?
5. **Dropdown at the edge of the window and in the New task form, on a phone**: open Model, unfold
   More models, turn the phone. Does the menu stay in sight, and does the first tap choose nothing?
6. **Many tabs**: open the board in seven tabs. Each keeps a live connection, and a browser allows
   about six to one address over HTTP/1.1. Does the seventh load?
7. **Phone, Prompt tab with the keyboard open**: are Save changes and Discard in sight?

## What was checked

| Area | Result |
|---|---|
| New task: all fields, description, "Write it myself", hints of the template, folder and branch, Commit now, discard question | U1, U3, U22, U25 |
| Draft by Claude with questions; its error and retry (code) | nothing further |
| Questions of a task: choosing, own text, several questions, update while typing in Overview and Inbox | the text survives an update; U4 |
| Edit prompt and task settings: agent, model, effort, decisions, session; changed, sent, reset to default | correct; U6, U10, U19 |
| Settings: every field saved, read back and reset to the default; empty fields; agent changed, model, agent back; a model not in the list | correct; U8, U20 |
| Priority, order, dragging (code), actions for several tasks | U23 |
| Run, run until, pause, stop, resume, Run now beside a running task | U2, U9 |
| Log, full log, notes, Live runs | U5, U7, U21 |
| Report, choices, changes, usage of a task | U11, U15, U21 |
| Merge, Combine and Update with Claude, a second click on it, archive, run again | correct; U13, U24 |
| Inbox, statistics, Ctrl K, keys | U12, U18 |
| Usage bars, Keep for me, handles (code) | U14 |
| Service stopped, failed and late answers, reload, links to a task | late answers are dropped correctly; U6, U25 |
| Text of tasks and agents in HTML | no place without `esc()` found; raw HTML in a report is escaped |
| Listeners and timers | none that pile up; every interval is set once |
| Dropdown (`select.js`): keys, Escape, Tab, typing, folded models, update while it is open (code) | nothing found; the drawing is for the browser |
| Rules for narrow windows and touch (code) | nothing found; see the list for the browser |
| 300 tasks | U16 |

Not checked: how anything looks, a real phone, a real screen reader, real claude-nightshift, Claude or
Codex, and the documents.
