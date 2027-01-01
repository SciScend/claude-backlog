// The panel of a task at the right: its head, the banner, the actions and the tabs
// Overview, Choices, Prompt, Settings and Changes. The tab Usage is in task-usage.js, the
// tab Log in log.js (design section 3, "The task's panel").
"use strict";

let openTaskId = null;
let openTab = "overview";
let detail = null; // the answer of /api/tasks/{id} for the open task
let opener = null; // what had the focus when the panel opened: [element, its data-key]
let byKeys = false; // whether the last thing I did was with the keyboard

document.addEventListener("keydown", () => { byKeys = true; }, true);
document.addEventListener("pointerdown", () => { byKeys = false; }, true);

// --- opening and closing -------------------------------------------------------------

// Opens a task over the view. Back closes the panel; another task takes its place.
// It is done when the panel is filled, so what comes next finds its fields.
async function openTask(id, tab = "overview") {
  if (id === openTaskId) {
    if (tab !== openTab && await mayLeaveTask()) showTab(tab);
    if (!detail) await loadDetail();
    return;
  }
  if (openTaskId && !(await mayLeaveTask())) return;
  const address = addressOf(view, id);
  if (openTaskId) history.replaceState(history.state, "", address);
  else history.pushState({ over: true }, "", address);
  const from = document.activeElement;
  if (!openTaskId) opener = [from, (from.closest("[data-key]") || from).dataset.key];
  const filled = showTask(id, tab);
  // The keyboard goes with me, else Tab goes through the whole page first.
  if (byKeys) $("#panel-title").focus({ preventScroll: true });
  await filled;
}

// Whether the panel now shows this task: I may have stayed at another one.
async function opened(id, tab) {
  await openTask(id, tab);
  return openTaskId === id && Boolean(detail);
}

async function closeTask() {
  if (!openTaskId || !(await mayLeaveTask())) return;
  const card = $(`.view:not([hidden]) [data-id="${CSS.escape(openTaskId)}"]`);
  const over = history.state && history.state.over;
  hideTask();
  if (over) history.back();
  else history.replaceState(null, "", addressOf(view));
  if (card && card.tabIndex >= 0) card.focus({ preventScroll: true });
  else giveFocusBack();
}

// To the button that opened the panel, or the one that is there in its place now.
function giveFocusBack() {
  const [from, key] = opener || [];
  const again = from && from.isConnected ? from : key && $(`.view:not([hidden]) [data-key="${CSS.escape(key)}"]`);
  if (again && again !== document.body) again.focus({ preventScroll: true });
}

// Gives the promise that the panel is filled.
function showTask(id, tab = "overview") {
  openTaskId = id;
  openTab = tab;
  detail = null;
  resetTaskUsage();
  resetLog();
  resetChanges();
  const body = $("#panel-body");
  body.replaceChildren();
  body.drawn = null;
  $("#panel").hidden = false;
  $("#app").classList.add("with-panel");
  renderPanel();
  markOpen();
  return loadDetail().then(() => {
    const task = taskById(id);
    if (task && task.new) taskAction(id, { action: "seen" }).catch(() => {});
  });
}

function hideTask() {
  openTaskId = null;
  detail = null;
  $("#panel").hidden = true;
  $("#app").classList.remove("with-panel");
  $("#panel-body").replaceChildren(); // nothing typed is left in it
  $("#panel-body").drawn = null;
  markOpen();
}

// Shows in the view which task is open.
function markOpen() {
  for (const el of $$(".view [data-id]")) el.classList.toggle("open", el.dataset.id === openTaskId);
}

async function loadDetail() {
  const id = openTaskId;
  if (!id) return;
  try {
    const found = await api("GET", taskPath(id));
    if (id !== openTaskId) return;
    const card = taskById(id);
    if (card) Object.assign(found.task, { worked_before: card.worked_before, cost_before: card.cost_before });
    detail = found;
  } catch (err) {
    if (id !== openTaskId) return;
    const gone = err.status === 404;
    if (gone && unsavedIn(["task", "note"]).length) {
      if (!detail.gone) toast("This task no longer exists. What you typed is still here: copy it before you close the panel.", { error: true });
      detail.gone = true;
      return;
    }
    toast(err.message, { error: true });
    if (!gone && detail) return; // the next state reads it again
    hideTask();
    history.replaceState(null, "", addressOf(view));
    return;
  }
  renderPanel();
}

function showTab(name) {
  openTab = name;
  const body = $("#panel-body");
  body.replaceChildren();
  body.drawn = null;
  body.scrollTop = 0;
  renderPanel();
}

// --- drawing -------------------------------------------------------------------------------

function renderPanel() {
  // The card is known at once; the rest comes a moment later.
  const task = detail ? detail.task : taskById(openTaskId);
  if (!task) return;
  const panel = $("#panel");
  panel.className = `panel ${projectClass(task.project_dir)}`;
  setHtml($("#panel-top"), `<i class="sq"></i><span class="truncate" title="${esc(task.project_dir)}">${esc(projectOf(task.project_dir).name)}</span><span class="num">${esc(numberOf(task.id))}</span>${priorityBars(task.priority)}`);
  setHtml($("#panel-title"), esc(task.title));
  setHtml($("#panel-status"), statusSelectHtml(task));
  setHtml($("#panel-facts"), factsLineHtml(task));
  showTimes(panel);
  renderTabs();
  if (!detail) {
    setHtml($("#panel-body"), '<p class="hint loading">Loading...</p>');
    return;
  }
  const banner = bannerHtml(detail);
  $("#panel-banner").hidden = !banner;
  setHtml($("#panel-banner"), banner);
  const body = $("#panel-body");
  if (openTab === "overview") renderOverview(body);
  if (openTab === "decisions") setChildren(body, sections(decisionsParts(detail)));
  if (EDIT_TABS[openTab]) renderEdit(body);
  if (openTab === "log") renderLog(body);
  if (openTab === "changes") renderChanges(body);
  if (openTab === "usage") renderTaskUsage(body);
  renderFoot();
}

function renderTabs() {
  const found = detail && (detail.decisions || answeredBy(detail.task).length);
  if (openTab === "decisions" && detail && !found) openTab = "overview";
  $('#panel-tabs [data-tab="decisions"]').hidden = !found;
  const old = Boolean(detail && detail.decisions && detail.decisions.questions.length);
  $("#decisions-name").textContent = old ? "Decisions" : "Choices";
  $("#decisions-count").textContent = (old && openDecisions(detail).length) || "";
  for (const b of $$("#panel-tabs button")) {
    const active = b.dataset.tab === openTab;
    // On a very narrow screen the tabs scroll.
    if (active && b.getAttribute("aria-selected") !== "true") b.scrollIntoView({ block: "nearest", inline: "nearest" });
    b.setAttribute("aria-selected", active);
    b.tabIndex = active ? 0 : -1;
    if (active) $("#panel-body").setAttribute("aria-labelledby", b.id);
  }
}

// [[name, html], ...] as sections with these names; the empty ones are left out.
const sections = (parts) => parts.filter(([, html]) => html).map(([name, html]) => [name, `<section class="part part-${name}">${html}</section>`]);

// The changes of the state that are possible now: [action, label].
function statusMoves(task) {
  if (task.status === "queued") return [["hold", "On hold"], ...(detail && !detail.run_now_problem ? [["run-now", "Running: run it now"]] : [])];
  if (task.status === "running") return [["pause", "On hold: pause it"]];
  if (task.status === "hold" && task.paused) return [["resume", "In the queue: resume it"]];
  if (task.status === "hold" && !task.blocking && !task.draft_error) return [["queue", "In the queue"]];
  if (["done", "attention"].includes(task.status)) return [["retry", "In the queue: run it again"], ["archive", task.has_worktree ? "Archived: remove the worktree too" : "Archived"]];
  if (task.status === "archived") return [["retry", "In the queue: run it again"]];
  return [];
}

function statusSelectHtml(task) {
  const moves = statusMoves(task);
  const css = `status-select is-${task.status}`;
  if (!moves.length) return `<span class="${css}">${STATUS_NAMES[task.status]}</span>`;
  return `<select class="${css}" data-key="state" data-status aria-label="State" title="The state of the task; choose another one to change it">
    <option value="">${STATUS_NAMES[task.status]}</option>${moves.map(([name, label]) => `<option value="${name}">${label}</option>`).join("")}</select>`;
}

// Who does the task: "sonnet-5-6, medium effort". What the task does not say itself
// is marked: "opus-5-6 (last run), high effort (default)". Another agent than Claude
// stands before it: "Codex, ...", "Either, now Codex, ...".
function agentLine(task) {
  const agent = agentOf(task);
  const parts = [];
  if (agent !== "claude") parts.push(`${AGENT_NAMES[agent]}${agent === "either" && task.current_agent ? `, now ${AGENT_NAMES[task.current_agent]}` : ""}`);
  const now = agentNow(task.agent, task.current_agent);
  const ran = task.last_agent === now ? task : {};
  const run = task.status === "running" ? "this run" : "last run";
  const own = ownModel(task);
  const model = own || ran.last_model;
  const defaults = defaultsOf(state.settings, claudeDefaults(task.project_dir), now, model);
  const value = (own, last, usual, text, unknown) => (own ? text(own) : last ? `${text(last)} (${run})` : usual ? `${text(usual)} (default)` : unknown);
  parts.push(value(own, ran.last_model, defaults.model, (m) => modelName(m).replace(/^claude-/, ""), "default model"),
    value(task.effort, ran.last_effort, defaults.effort, (e) => `${e} effort`, "default effort"));
  return parts.join(", ");
}

const UNKNOWN_DEFAULT = "It is not set in the task or in Settings, and it is not known what the agent itself will use.";

function factsLineHtml(task) {
  const copy = (name, value, shown, what) => `<button type="button" class="fact" data-key="copy-${what}" data-copy="${esc(value)}" data-what="${what}" title="Copy: ${esc(value)}">${icon(name)}<span class="mono truncate">${esc(shown)}</span></button>`;
  const worked = workedText(task);
  return [
    task.branch ? copy("branch", task.branch, task.branch, "Branch copied") : "",
    task.worktree ? copy("folder", task.worktree, "worktree", "Folder copied") : "",
    `<span class="fact mono"${/default (model|effort)/.test(agentLine(task)) ? ` title="${UNKNOWN_DEFAULT}"` : ""}>${esc(agentLine(task))}</span>`,
    worked ? `<span class="fact mono" title="Time worked, without the waits">${worked}</span>` : "",
    `<span class="fact mono">${costText(task)}</span>`,
  ].join("");
}

// What the task needs from me, with the button that solves it.
function bannerHtml({ task, decisions }) {
  const box = (tone, name, text, ...buttons) => `<div class="banner tone-${tone}">${icon(name)}<p>${text}</p><div class="actions">${buttons.join("")}</div></div>`;
  const button = (name, label, main) => `<button type="button" class="btn small${main ? " primary" : ""}" data-key="banner-${name}" data-action="${name}">${label}</button>`;
  if (task.needs === "question" && askedNow(task).length) return box("amber", "question", `The task stopped to ask you: ${plural(task.blocking, "question")}.`, button("answer", "Answer", true));
  if (task.needs === "question") return box("amber", "question", `${plural(task.blocking, "question")} to answer before the task can run.`, button("answer", "Answer", true));
  if (task.needs === "draft") return box("rose", "alert", `Claude could not write the prompt: ${esc(task.draft_error)}`, button("redraft", "Retry the draft", true), button("write", "Write it myself"));
  if (task.needs === "failed" || task.needs === "windows") {
    return box(task.needs === "failed" ? "rose" : "amber", task.needs === "failed" ? "cross" : "clock", esc(capital(task.note || "the task did not finish")),
      button("retry", "Run again", true), button("retry-note", "Run again with a note"));
  }
  const boxes = [];
  if (task.needs === "decision" && decisions && openTab !== "decisions") boxes.push(box("amber", "question", `${plural(task.decisions, "decision")} for you.`, button("decide", "Decide", true)));
  if ((gitState(task) || {}).key === "update" && !(task.followers || []).length) {
    boxes.push(box("amber", "merge", `Needs update: merging into ${esc(task.base_branch)} would conflict.`, button("conflict", "Show")));
  }
  return boxes.join("");
}

// --- the actions ------------------------------------------------------------------------------

// Whether the banner has the buttons for the next step, such as Run again.
const bannerHasNext = (task) => ["failed", "windows", "draft"].includes(task.needs);

// A finished task with nothing left to merge or to decide.
const isSettled = (task) => task.status === "done" && !task.needs && Boolean(task.merged || task.included_in || !task.commits || task.branch_deleted);

// Every button that removes something names all that it removes.
function removalLabel(name, task) {
  if (name === "archive") return task.has_worktree ? "Archive and remove the worktree" : "Archive";
  return task.has_worktree ? "Delete the branch and the worktree" : "Delete the branch";
}

// The next steps of a task by its state: [action, label].
function nextSteps(task) {
  switch (task.status) {
    case "queued": return [["run-now", "Run now"], ["run-next", "Run next"], ["hold", "Put on hold"]];
    case "hold":
      if (task.draft_error) return [["redraft", "Retry the draft"], ["write", "Write it myself"]];
      if (task.paused) return [["resume", "Resume"], ["queue", "Add to the queue"]];
      return task.blocking ? [] : [["queue", "Add to the queue"], ["run-next", "Run next"]];
    case "running": return [["pause", "Pause"], ...(openTab === "log" ? [] : [["note", "Write a note"]])];
    case "done": case "attention": {
      const again = [["retry", "Run again"], ["retry-note", "Run again with a note"]];
      return isSettled(task) ? [["archive", removalLabel("archive", task)], ...again] : again;
    }
    case "archived": return [["retry", "Run again"]];
    default: return [];
  }
}

// The buttons at the bottom of the panel, and those under "More".
function actionsOf({ task, merge, session_kept: sessionKept }) {
  const main = [];
  const rare = [];
  if (merge && merge.ok) main.push(["merge", `Merge into ${merge.base}`]);
  if (!bannerHasNext(task)) main.push(...nextSteps(task));
  // One line of buttons.
  const most = isPhone() || (merge && merge.ok) || main.some(([, label]) => label.length > 20) ? 2 : 3;
  while (main.length > most) rare.unshift(main.pop());
  if (sessionKept && task.status !== "running") rare.push(["fresh", "Start fresh next time"]);
  if (!["running", "archived", "drafting"].includes(task.status) && !isSettled(task)) rare.push(["archive", removalLabel("archive", task)]);
  if (task.branch && !["running", "queued"].includes(task.status)) rare.push(["delete-branch", removalLabel("delete-branch", task)]);
  if (task.status !== "running") rare.push(["delete", "Delete the task"]);
  return { main, rare };
}

const ACTION_ICONS = { "run-now": "play", merge: "merge", retry: "retry", "retry-note": "note", "run-next": "top", hold: "pause", pause: "pause", resume: "play", queue: "layers", redraft: "retry", write: "pencil", answer: "question", note: "note", fresh: "spark", archive: "archive", "delete-branch": "branch", "remove-worktree": "folder", resolve: "merge", changes: "list", delete: "trash" };

function renderFoot() {
  const foot = $("#panel-foot");
  const { task } = detail;
  const editing = editDirty();
  foot.hidden = false;
  $("#panel-save").hidden = !editing;
  $("#panel-actions").hidden = editing;
  const { main, rare } = actionsOf(detail);
  const problem = detail.run_now_problem;
  const live = liveOf(task.id);
  const button = ([name, label], i) => {
    let more = "";
    if (name === "run-now") more = problem ? ` disabled title="Cannot start now: ${esc(problem)}"` : ' title="Starts at once, also next to the tasks that run; starts the queue if it is not running"';
    if (name === "pause") more = `${live && live.pausing ? " disabled" : ""} title="Stop this task now and put it on hold; its branch keeps its progress. The other tasks go on."`;
    // Only the next step is highlighted, and a finished task has none but the merge.
    const quiet = i || bannerHasNext(task) || name === "pause" || (task.status === "done" && name !== "merge");
    const tone = quiet ? "" : name === "run-now" || name === "resume" ? " good" : " primary";
    const text = name === "pause" && live && live.pausing ? "Pausing..." : name === "retry-note" && isPhone() ? "With a note" : label;
    return `<button type="button" class="btn${tone}" data-key="${name}" data-action="${name}"${more}>${icon(ACTION_ICONS[name])}${esc(text)}</button>`;
  };
  setHtml($("#panel-actions"), main.map(button).join(""));
  $("#panel-more").hidden = editing || !rare.length;
  setHtml($("#panel-more-menu"), rare.map(([name, label]) => `<button type="button" class="${name.startsWith("delete") ? "danger" : ""}" data-action="${name}">${icon(ACTION_ICONS[name])}${label}</button>`).join(""));
}

const DELETE_TEXT = "The history, the figures in the statistics, the worktree and the task's folder with its prompt, notes, report and logs are removed too. The branch is kept, with its commits. Archive keeps the history and the figures as well.";

// Archive, Delete and Delete the branch remove the task's worktree. When it has work that
// no branch has, the board refuses and says what: then this asks, and names just that
// ("discard"), so that nothing else is lost. Gives null when I did not agree.
const REMOVING = { archive: "Archive", "delete-branch": "Delete the branch", delete: "Delete" };
const losingWork = (name, tasks, text) => confirmIt({
  title: `Lose the work in the worktree${tasks > 1 ? "s" : ""}?`,
  text: `${REMOVING[name]} removes the worktree${tasks > 1 ? "s" : ""}. This is only there, on no branch, and would be lost:\n\n${text}`,
  ok: `${REMOVING[name]} and lose it`, danger: true, careful: true,
});

// Archived work that is not merged is easily forgotten: it is in no list of what is left
// to merge. So Archive names it first.
const hasOwnWork = (t) => Boolean(t.branch && !t.branch_deleted && t.commits && !t.merged && !t.included_in);
async function mayArchive(tasks) {
  const open = tasks.filter(hasOwnWork);
  if (!open.length) return true;
  const one = open.length === 1;
  const lines = open.slice(0, 6).map((t) => `${numbered(t.id, t.title)}: ${plural(t.commits, "commit")} ${["done", "attention"].includes(t.status) ? `not in ${t.base_branch || "the base branch"}` : "on its branch, and it is not finished"}`);
  return confirmIt({
    title: "Archive work that is not merged?",
    text: `${lines.join("\n")}${open.length > 6 ? `\nand ${open.length - 6} more` : ""}\n\n${one ? "The branch stays, but the task is" : "The branches stay, but the tasks are"} no longer on the board or under "To merge" in the Inbox.`,
    ok: tasks.length > 1 ? `Archive ${plural(tasks.length, "task")}` : removalLabel("archive", tasks[0]),
  });
}

async function removeTask(id, name) {
  let discard;
  for (;;) {
    try {
      return await taskAction(id, discard === undefined ? { action: name } : { action: name, discard });
    } catch (err) {
      if (!err.unsaved) throw err;
      discard = err.unsaved;
    }
    if (!(await losingWork(name, 1, discard))) return null;
  }
}

// The actions after which a task runs, or may at any moment; a new draft replaces its prompt.
const STARTING = ["run-now", "run-next", "queue", "resume", "retry", "retry-note", "redraft"];

// Does something with a task by the name of the action, from any view. Asks before
// what cannot be undone. Gives null when nothing happened.
async function doAction(id, name) {
  const task = taskById(id) || (detail && detail.task.id === id ? detail.task : {});
  const kept = task.has_worktree ? "Archived, and the worktree is removed." : "Archived.";
  const done = { redraft: "Claude is writing the prompt again.", "run-next": "It runs next.", hold: "Put on hold.", queue: "Added to the queue.", retry: "Back in the queue.", fresh: "The next attempt starts a new session.", archive: `${kept} ${task.branch ? "The branch stays. " : ""}List shows it under the filter Archived.`, delete: "Deleted.", "delete-branch": task.has_worktree ? "The branch and the worktree are deleted." : "The branch is deleted." };
  if (name === "open") return openTask(id);
  if (name === "answer") {
    if (!(await opened(id, "overview"))) return null;
    const field = $("#panel .ask-answer") || $("#panel .question-blocking input") || $("#panel [data-q]");
    if (field) field.focus();
    return null;
  }
  if (name === "decide") return openTask(id, "decisions");
  if (name === "conflict") {
    if (!(await opened(id, "overview"))) return null;
    const part = $("#panel .part-merge");
    if (part) part.scrollIntoView({ behavior: gliding(), block: "start" });
    return null;
  }
  if (name === "write") {
    if (await opened(id, "edit") && $("#edit-form")) selectHint($("#edit-form").prompt);
    return null;
  }
  if (name === "note") {
    if (await opened(id, "log") && $("#note-form")) $("#note-form").text.focus();
    return null;
  }
  if (name === "pause") return pauseTask(id);
  if (STARTING.includes(name) && !(await mayStart([id]))) return null;
  if (name === "resume") return resumeTask(id);
  if (name === "run-now") return runTaskNow(id);
  if (name === "merge") return mergeBranch(id);
  if (name === "changes") return openTask(id, "changes");
  if (name === "resolve") return resolveConflict(id, null);
  if (name === "remove-worktree") {
    const freed = await act(taskAction(id, { action: name }));
    if (freed) toast(`The worktree is removed, ${fileSize(freed.freed)} freed. The branch stays.`);
    if (id === openTaskId) loadDetail();
    return freed;
  }
  if (name === "retry-note") return runAgainWithNote(id);
  if (name === "delete" && !(await confirmIt({ title: "Delete this task?", text: DELETE_TEXT, ok: "Delete", danger: true }))) return null;
  if (name === "delete-branch" && !(await confirmIt({ title: `${removalLabel(name, task)}?`, text: task.merged ? `Its commits are in ${task.merged_into || task.base_branch} and stay there. The task and its report stay.` : "Commits that are not merged are lost. The task and its report stay.", ok: removalLabel(name, task), danger: true }))) return null;
  if (name === "archive" && !(await mayArchive([task]))) return null;
  if (["archive", "delete"].includes(name) && !(await mayGoOn([...placesOf([id]), ...(id === openTaskId ? ["note"] : [])]))) return null;
  const result = REMOVING[name] ? await act(removeTask(id, name)) : await act(taskAction(id, { action: name }), done[name]);
  if (result && REMOVING[name]) toast(done[name]); // null: I did not agree
  if (result && id === openTaskId) {
    if (name === "delete" || name === "archive") closeTask();
    else loadDetail();
  }
  return result;
}

// "Update with Claude" (``other`` null) or "Combine with Claude": a task that merges.
async function resolveConflict(id, other) {
  const result = await act(taskAction(id, { action: "resolve", with: other }));
  if (result) toast(`Queued "${numbered(result.task.id, result.task.title)}".`);
  if (id === openTaskId) loadDetail();
  return result;
}

async function mergeBranch(id) {
  let about = detail && openTaskId === id ? detail : null;
  try {
    about = about || await api("GET", taskPath(id));
  } catch (err) {
    toast(err.message, { error: true });
    return null;
  }
  const { task, commits, merge } = about;
  if (!merge || !merge.ok) {
    toast(merge ? merge.reason : "There is nothing to merge.", { error: true });
    return null;
  }
  const agreed = await confirmIt({
    title: `Merge into ${merge.base}?`,
    text: `${plural(commits.length, "commit")} of ${task.branch} come into ${merge.base} in ${task.repo_root}, with a merge commit. Nothing is pushed.${withStack(task)} The worktree and the branch stay.`,
    ok: `Merge into ${merge.base}`,
  });
  if (!agreed) return null;
  const result = await act(taskAction(id, { action: "merge", tip: commits.length ? commits[0].sha : null }));
  if (result) toast(`Merged into ${result.base} (${result.commit}). The worktree and the branch stay.`);
  if (id === openTaskId) loadDetail();
  return result;
}

// The task runs again on its branch, and reads the note at the start.
async function runAgainWithNote(id) {
  const task = taskById(id) || (detail && detail.task);
  const dialog = askDialog(`<dialog class="ask"><form method="dialog">
    <h2>Run again with a note</h2>
    <p>${esc(numbered(id, task ? task.title : ""))} goes back to the queue. It continues on its branch and reads the note at the start.</p>
    <label>What should it do or change? <textarea name="text" rows="5" autofocus required></textarea></label>
    <div class="actions"><button class="btn ghost" value="" type="submit" formnovalidate>Cancel</button>
      <button class="btn primary" value="ok" type="submit">Run again</button></div></form></dialog>`);
  const text = await new Promise((resolve) => {
    dialog.addEventListener("close", () => {
      resolve(dialog.returnValue === "ok" ? $("textarea", dialog).value.trim() : "");
      dropDialog(dialog);
    }, { once: true });
  });
  if (!text) return null;
  const result = await act(taskAction(id, { action: "retry", note: text }), "Back in the queue, with your note.");
  if (result && id === openTaskId) loadDetail();
  return result;
}

// --- Overview ----------------------------------------------------------------------------------------

function renderOverview(body) {
  drawWithAnswers(body, sections(overviewHtml(detail)));
}

function overviewHtml(detail) {
  const { task } = detail;
  const running = task.status === "running";
  const started = running || detail.summary_html;
  const prompt = ["prompt", promptHtml(task)];
  const steps = ["steps", stepsHtml(detail)];
  return [
    ["now", nowHtml(detail)],
    ["questions", running ? "" : questionsHtml(task)],
    ["overlaps", overlapsHtml(task)],
    ["description", task.description && (task.status === "drafting" || task.draft_error) ? `<h3>Your description</h3><pre class="text">${esc(task.description)}</pre>` : ""],
    ...(running ? [steps] : []),
    ["summary", detail.summary_html ? `<h3>What the task reports</h3><div class="summary">${detail.summary_html}</div>` : ""],
    ["notes", notesHtml(detail.notes)],
    ...(started ? [] : [prompt]),
    ...(running ? [] : [steps]),
    ["files", filesUsedHtml(detail.files_used)],
    ["branch", branchHtml(detail)],
    ["merge", mergeCheckHtml(task)],
    ...(started ? [prompt] : []),
    ["facts", factsHtml(detail)],
    ["state", detail.state_md ? `<details><summary>Progress notes of the task (STATE.md)</summary><pre class="text">${esc(detail.state_md)}</pre></details>` : ""],
  ];
}

// What the task waits for and other words about it that the banner does not have.
function nowHtml(detail) {
  const { task } = detail;
  const limit = limitReached(detail);
  const inBanner = task.needs === "failed" || task.needs === "windows";
  const note = limit ? limit.note : task.note;
  const lines = [];
  if (task.status === "drafting") lines.push(["plum", "", "Claude is writing the prompt from your description. This usually takes 10 to 20 seconds."]);
  if (task.draft_error && task.draft_retry_at) lines.push(["plum", "alert", `${esc(sentence(task.draft_error))} ${esc(draftRetryText(task))} Or retry the draft now, or write the prompt yourself.`]);
  if (task.waits_in_vain) lines.push(["", "lock", `${esc(capital(waitsFor(task)))}. Run that one again, or take it out of "Start after" in <button type="button" class="link" data-key="start-after-link" data-open-tab="settings">the tab Settings</button>.`]);
  else if (task.waiting) lines.push(["", "lock", `Waits for "${esc(numbered(task.after_task, task.after_title))}"${task.fixed ? "" : ": its branch starts from that task's branch, unless that one is merged already"}.`]);
  if (limit && !inBanner) lines.push(["", "clock", `${esc(limit.text)}${limit.usage ? `${/[.]$/.test(limit.text) ? "" : "."} ${usageLink()}` : ""}`]);
  if (limit && inBanner && limit.usage) lines.push(["", "clock", `Its limits can be raised in ${limitsLink("the tab Settings")}.`]);
  if (note && !inBanner) lines.push(["", task.paused ? "pause" : "note", esc(capital(note))]);
  return lines.map(([tone, name, text]) => `<p class="line${tone ? ` tone-${tone}` : ""}">${name ? icon(name) : '<i class="dot pulse"></i>'}<span>${text}</span></p>`).join("");
}

function promptHtml(task) {
  if (!task.prompt.trim()) return "";
  const lines = task.prompt.trim().split("\n");
  const short = lines.slice(0, 9).join("\n").slice(0, 700);
  const cut = short.length < task.prompt.trim().length;
  return `<div class="part-head"><h3>Prompt</h3><button type="button" class="link" data-key="open-prompt" data-open-tab="edit">${["running", "archived"].includes(task.status) ? "Read it" : "Read or change it"}</button></div>
    <pre class="text excerpt${cut ? " cut" : ""}">${esc(short)}</pre>`;
}

const MOST_FILES = 12;

function filesUsedHtml(used) {
  const { changed = [], read = [] } = used || {};
  if (!changed.length && !read.length) return "";
  const chips = (files, css) => files.slice(0, MOST_FILES).map((f) => `<span class="file ${css}" title="${esc(f)}">${esc(f)}</span>`).join("")
    + (files.length > MOST_FILES ? `<span class="hint">and ${files.length - MOST_FILES} more</span>` : "");
  return `<h3>Files the last attempt used</h3>
    ${changed.length ? `<p class="files"><span class="hint">Changed</span>${chips(changed, "changed")}</p>` : ""}
    ${read.length ? `<p class="files"><span class="hint">Read</span>${chips(read, "")}</p>` : ""}`;
}

function notesHtml(notes) {
  if (!notes || !notes.length) return "";
  return `<h3>Your notes to the task</h3><ul class="notes">${notes.map((n) => `<li><span class="hint">${esc(when(n.at))}, ${n.read ? "read by the task" : "not read yet"}</span><p>${esc(n.text)}</p></li>`).join("")}</ul>`;
}

// What became of the branch and its commits when it is not there any more: the service
// says it in one word (conflicts.deleted_branch).
function deletedText({ task, deleted_branch: what }) {
  const name = task.merged_into || task.base_branch;
  const base = !name || name === "HEAD" ? "the base commit" : name;
  return {
    merged: `The branch is deleted; its commits are in ${base}.`,
    unmerged: `The branch is deleted; its commits are not in ${base}.`,
    empty: "The branch is deleted; it had no commits.",
    unknown: "The branch is deleted, and its commits were not recorded before that.",
    lost: "The branch is deleted, and its commits are not in git any more. That happens after a squash or a rebase merge.",
    "no-repository": `The repository ${task.repo_root} cannot be read, so the branch and its commits cannot be shown.`,
  }[what] || "";
}

// The state of the branch in one line, with what it means.
function gitStateHtml(task) {
  const git = gitState(task);
  if (!git) return "";
  const base = esc(task.base_branch || "the base branch");
  const more = {
    included: () => `Merging <button type="button" class="link" data-key="git-other" data-other="${esc(task.included_in.task_id)}">${esc(numbered(task.included_in.task_id, task.included_in.with))}</button> brings this work in too.`,
    update: () => `${base} has changed since the task started, and merging would conflict.`,
    unknown: () => "The board cannot merge it; the reason is below.",
    ready: () => `${plural(task.commits, "commit")} for ${base}.`,
  }[git.key];
  return `<p class="line${{ merged: " tone-sage", update: " tone-amber" }[git.key] || ""}">${icon(git.key === "merged" ? "tick" : "merge")}<span><strong>${esc(git.text)}.</strong>${more ? ` ${more()}` : ""}</span></p>`;
}

// The other tasks of a stack, which one merge brings in together.
const withStack = (task) => {
  const stack = stackOf(task);
  return stack.length ? ` It brings in the work of ${stack.map((t) => numbered(t.id, t.title)).join(", ")} too.` : "";
};
function stackHtml(task) {
  const stack = stackOf(task);
  return stack.length ? `<p class="hint">Merging it brings in ${stack.length > 1 ? "these tasks" : "this task"} too:</p>
    <ol class="stack">${stack.map((t) => `<li><button type="button" class="link" data-key="stack-${esc(t.id)}" data-other="${esc(t.id)}">${esc(numbered(t.id, t.title))}</button></li>`).join("")}</ol>` : "";
}

// What is left of a merged task, each with its own button that names all it removes.
function leftHtml(task) {
  if ((gitState(task) || {}).key !== "merged" || !(task.branch || task.has_worktree)) return "";
  const base = esc(task.merged_into || task.base_branch);
  const row = (name, label, text) => `<li><span class="hint">${text}</span><button type="button" class="btn small" data-key="left-${name}" data-action="${name}">${icon(ACTION_ICONS[name])}${label}</button></li>`;
  return `<h4>What is left of it</h4><ul class="left-over">
    ${task.has_worktree ? row("remove-worktree", "Remove the worktree", "The folder with the task's copy of the project. The branch and the task stay.") : ""}
    ${task.branch && !task.branch_deleted ? row("delete-branch", removalLabel("delete-branch", task), `The commits are in ${base} and stay there. The task and its report stay.`) : ""}
    ${row("archive", removalLabel("archive", task), "Takes the task off the board; List shows it under Archived. The branch stays.")}</ul>`;
}

const commitsHtml = (commits, since) => `<details class="commits"><summary>${plural(commits.length, "commit")} since ${since}</summary>
    <ul>${commits.map((c) => `<li><code>${esc(c.sha.slice(0, 10))}</code> ${esc(c.subject || "")}</li>`).join("")}</ul></details>`;

function branchHtml(detail) {
  const { task, commits, merge } = detail;
  const deleted = deletedText(detail);
  if (deleted) return `<h3>Branch</h3><p>${esc(deleted)}</p>${commits.length ? commitsHtml(commits, esc((task.kept_base || "").slice(0, 10))) : ""}`;
  if (!task.branch) return task.in_git ? "" : '<h3>Branch</h3><p class="hint">This folder is not a git repository, so the task runs in the folder itself, without a branch.</p>';
  const from = task.base_ref ? `<p class="hint">It started from the branch of "${esc(task.after_title ? numbered(task.after_task, task.after_title) : task.after_task || task.base_ref)}", not merged into ${esc(task.base_branch || "the base branch")} when this task started, so merging this branch brings in that task's work too.</p>` : "";
  const list = commits.length ? commitsHtml(commits, `${esc((task.base_commit || "").slice(0, 10))} of ${esc(task.base_ref || task.base_branch || "the base")}`)
    : `<p class="hint">No commits yet; it starts at ${esc((task.base_commit || "").slice(0, 10))} of ${esc(task.base_ref || task.base_branch || "the base")}.</p>`;
  const git = gitStateHtml(task);
  const command = `${detail.merge_command && commits.length && !task.merged ? `<div class="copy-line"><code>${esc(detail.merge_command)}</code><button type="button" class="btn small" data-key="copy-merge" data-copy="${esc(detail.merge_command)}">${icon("copy")}Copy</button></div>` : ""}`;
  const details = `${list}${from}${command}`;
  return `<h3>Branch</h3>${git}${stackHtml(task)}${mergeHintHtml(merge)}${leftHtml(task)}
    ${git ? `<details class="branch-details"><summary>Details</summary>${details}</details>` : details}`;
}

function factsHtml(detail) {
  const { task } = detail;
  const rows = [["Project folder", `<span class="mono">${esc(task.project_dir)}</span>`], ["Priority", PRIORITY_NAMES[task.priority]]];
  if (task.after_title) rows.push(["Starts after", esc(numbered(task.after_task, task.after_title))]);
  if (detail.starts_from) rows.push(["Starts from", `<span class="mono">${esc(detail.starts_from === "HEAD" ? "no branch (detached HEAD)" : detail.starts_from)}</span>`]);
  rows.push(["Agent", `${esc(AGENT_NAMES[agentOf(task)])}${agentOf(task) === "either" && task.current_agent ? `, now ${AGENT_NAMES[task.current_agent]}` : ""}`]);
  rows.push(["Decisions", DECISION_NAMES[task.decision_mode || state.settings.decision_mode]]);
  if (task.worktree) rows.push(["Worktree", `<span class="mono">${esc(task.worktree)}</span>`]);
  rows.push(["Files of the task", `<span class="mono">${esc(detail.task_dir)}</span>`], ["Added", esc(when(task.created_at))]);
  if (task.finished_at) rows.push([task.status === "attention" ? "Stopped" : "Finished", esc(when(task.finished_at))]);
  return `<h3>About the task</h3><dl class="facts">${rows.map(([name, value]) => `<dt>${name}</dt><dd>${value}</dd>`).join("")}</dl>`;
}

// The task's list of steps, as it stands in its notes, and the hint that the
// task does not keep it.
function stepsHtml(detail) {
  const running = detail.task.status === "running";
  const live = running && liveOf(detail.task.id);
  const steps = (live && live.steps) || detail.steps;
  const note = detail.steps_note;
  if (!steps && !note && !running) return "";
  const now = steps && running ? currentStepOf(steps) : -1;
  const items = (steps || []).map((s, i) => {
    const [kind, says] = s.done ? ["done", "Done"] : i === now ? ["now", "Now"] : ["open", "Open"];
    return `<li class="${kind}"><span class="step-mark" role="img" aria-label="${says}">${s.done ? icon("tick") : ""}</span><span>${esc(s.name)}</span></li>`;
  });
  const count = steps ? `<span class="hint">${steps.filter((s) => s.done).length} of ${steps.length} done</span>` : "";
  const behind = note && detail.steps_behind;
  return `<div class="part-head"><h3>Steps</h3>${count}</div>
    ${behind ? `<p class="steps-behind">${icon("alert")}<span>${esc(note)}</span></p>` : ""}
    ${steps ? `<ol class="steps-list">${items.join("")}</ol>` : running ? '<p class="hint">No steps yet: the task writes them at the start.</p>' : ""}
    ${note && !behind ? `<p class="hint">${esc(note)}</p>` : ""}`;
}

function usageLink(text = "Usage") {
  return `<button type="button" class="link" data-key="usage-link" data-open-tab="usage">${text}</button>`;
}

// Leads to where the limits of the task can be changed.
function limitsLink(text) {
  return `<button type="button" class="link" data-key="limits-link" data-open-tab="settings" data-limits>${text}</button>`;
}

// The notes of a task that a limit of its own or of the week stopped.
const LIMIT_NOTE = /^(?:Not finished after \d+ five-hour windows?[.] Run again to continue[.]|weekly budget (?:spent|or model limit reached)|the week is used up|weekly ceiling reached[^;]*)(; )?/;

// What a task waits for or was stopped by, in the words of its card, and what
// its note says besides; null when there is no such thing. "usage": it is a
// limit, which the Usage tab explains.
function limitReached({ task, waiting }) {
  if (waiting) return { text: waitText(waiting), note: task.note, usage: waiting.reason !== "usage-endpoint" };
  if (!["queued", "hold", "attention"].includes(task.status)) return null;
  const match = LIMIT_NOTE.exec(task.note || "");
  const text = restText(task);
  if (text) return { text, note: match ? task.note.slice(match[0].length) : task.note, usage: true };
  return match ? { text: task.note, note: "", usage: true } : null;
}

// Why "Merge into <base>" is not offered; a conflict is explained in the merge check.
function mergeHintHtml(merge) {
  if (!merge) return "";
  if (merge.ok) return `<p class="hint">Merge into ${esc(merge.base)} merges this branch in your project folder, with a merge commit and your git hooks. Nothing is pushed, and the worktree and the branch stay.</p>`;
  if (merge.code === "conflict") return "";
  return `<p class="hint">To merge from the board: ${esc(merge.reason)} Or use the command under Details.</p>`;
}

const fileList = (files) => files.map((f) => `<span class="mono">${esc(f)}</span>`).join(", ");

// Which branches this one would conflict with, and the follow-up tasks
// that resolve a conflict ("Update with Claude", "Combine with Claude").
function mergeCheckHtml(task) {
  const parts = [];
  const followers = task.followers || [];
  const canResolve = task.status === "done" && !followers.length;
  const isDone = (id) => state.tasks.some((t) => t.id === id && t.status === "done");
  for (const c of task.conflicts || []) {
    if (c.task_id) {
      parts.push(`<div class="note-box"><p>This branch and the branch of "${esc(numbered(c.task_id, c.with))}" both change ${fileList(c.files)}. Either one can be merged first; the other one then needs an update.</p>
        ${canResolve && isDone(c.task_id) ? `<button type="button" class="btn small" data-key="resolve-${esc(c.task_id)}" data-resolve="${esc(c.task_id)}">Combine with Claude</button>` : ""}</div>`);
    } else {
      parts.push(`<div class="note-box"><p>Merging this branch into ${esc(c.with)} would conflict in ${fileList(c.files)}: ${esc(c.with)} has changed since the task started.</p>
        ${canResolve ? '<button type="button" class="btn small" data-key="resolve" data-resolve="">Update with Claude</button>' : ""}</div>`);
    }
  }
  if (task.conflicts && task.conflicts.length) {
    parts.push(followers.length
      ? `<p class="hint">"${esc(numbered(followers[0].task_id, followers[0].with))}" builds on this branch; merge that one once it is done.</p>`
      : `<p class="hint">The task itself finished; only merging needs care. ${task.status === "done"
        ? "Update with Claude queues a task that starts from this branch, merges the newer branch into it, resolves the conflicts and runs the checks; Combine with Claude does the same with the other task's branch. You then merge that task's branch, which brings this one in. Or merge one branch first and resolve the rest by hand."
        : "Merge one branch first and resolve the rest by hand, or run this task again."}</p>`);
  }
  return parts.length ? `<h3>Merge check</h3>${parts.join("")}` : "";
}

// Before a task starts: other unmerged tasks that change the files its prompt names.
function overlapsHtml(task) {
  const held = heldBy(task);
  const others = (task.overlaps || []).filter((o) => !held.some((h) => h.task_id === o.task_id));
  if (!held.length && !others.length) return "";
  const statusOf = (id) => (taskById(id) || {}).status;
  // "Start after" is fixed once a task has run.
  const button = (o) => (task.fixed ? "" : `<button type="button" class="btn small" data-key="after-${esc(o.task_id)}" data-start-after="${esc(o.task_id)}">Start after it</button>`);
  const boxes = held.map((o) => {
    const more = o.files.length - 5;
    const reason = o.files.length
      ? `both change ${fileList(o.files.slice(0, 5))}${more > 0 ? ` and ${more} more` : ""}`
      : "the board cannot tell whether the two change the same files";
    return `<div class="note-box"><p>The queue starts this task when "${esc(numbered(o.task_id, o.with))}" has ended: ${reason}. Run now can start it before that.</p>${button(o)}</div>`;
  }).concat(others.map((o) => {
    const started = ["running", "done", "attention"].includes(statusOf(o.task_id));
    return `<div class="note-box"><p>The prompt names ${fileList(o.files)}, which "${esc(numbered(o.task_id, o.with))}" ${started ? "changes" : "names"} too. That task runs first, and this one would start without its work, so the two branches may conflict when both are merged.</p>${button(o)}</div>`;
  }));
  return `<h3>Same files as other tasks</h3>
    ${boxes.join("")}
    ${task.fixed ? "" : '<p class="hint">Start after it: this task waits for that one and starts from its branch, so merging this one brings in both. Leave it as it is if the tasks change different parts of these files.</p>'}`;
}

// --- questions, here and in the Inbox -----------------------------------------------------------

// The questions with which the task stopped: the answers to choose from, and a field for
// another one. A choice goes into the field, so there is one place with the answer.
function askedHtml(task, asked) {
  return `<div class="questions" data-questions="${esc(task.id)}"><h3>The task asks you</h3>
    <p class="hint">It did what does not depend on the answers. Once every question is answered, it goes back to the queue and goes on from there.</p>
    ${asked.map(([q, i]) => `<div class="question asked"><span>${esc(q.question)}</span>
      <div class="ask-answers" role="group" aria-label="${esc(q.question)}">${q.answers.map((a, n) => `<button type="button" class="ask-answer" data-choose="${i}" data-answer="${esc(a)}" data-key="choose-${i}-${n}" aria-pressed="${a === q.answer}"><span>${esc(a)}</span>${n + 1 === q.recommended ? '<span class="tag tone-sage">recommended</span>' : ""}</button>`).join("")}</div>
      <small class="hint">Why it recommends that: ${esc(q.why)}</small>
      <label>Your answer <input data-q="${i}" data-key="q-${i}" value="${esc(q.answer || "")}" placeholder="Choose one above, or write your own" autocomplete="off"></label></div>`).join("")}
    <div class="actions start"><button type="button" class="btn primary" data-key="answers-save" data-answers="save">Send ${asked.length > 1 ? "answers" : "answer"}</button></div>
  </div>`;
}

// Marks the answer that is in the field.
function markChosen(root) {
  for (const b of $$("[data-choose]", root)) {
    const field = $(`[data-q="${b.dataset.choose}"]`, root);
    b.setAttribute("aria-pressed", Boolean(field) && field.value.trim() === b.dataset.answer);
  }
}

// The questions that can be answered now. Those of the draft: each with what the prompt
// assumes and an answer field.
function questionsHtml(task) {
  const asked = askedNow(task);
  if (asked.length) return ["hold", "archived"].includes(task.status) ? askedHtml(task, asked) : "";
  const drafted = (task.questions || []).map((q, i) => [q, i]).filter(([q]) => !q.asked);
  if (!drafted.length) return "";
  const held = task.status === "hold" && task.blocking;
  return `<div class="questions" data-questions="${esc(task.id)}"><h3>Claude's questions</h3>
    <p class="hint">${held
    ? "The task waits on hold until the questions marked as blocking are answered."
    : "The prompt already assumes an answer. Answer the ones you care about and save: the answers are added to the prompt, and an empty field accepts the assumption."}</p>
    ${drafted.map(([q, i]) => `<label class="question${q.blocking ? " question-blocking" : ""}">
      <span>${esc(q.question)}${q.blocking ? ' <span class="tag tone-amber">blocking</span>' : ""}</span>
      ${q.assumption ? `<small class="hint">${q.accepted ? "Accepted" : "Assumed"}: ${esc(q.assumption)}</small>` : ""}
      <input data-q="${i}" data-key="q-${i}" value="${esc(q.answer || "")}" placeholder="Your answer${q.blocking ? "" : " (optional)"}" autocomplete="off"></label>`).join("")}
    <div class="actions start">${held ? '<button type="button" class="btn primary" data-key="answers-queue" data-answers="queue">Save answers and queue it</button>' : ""}
      <button type="button" class="btn" data-key="answers-save" data-answers="save">Save answers</button></div>
  </div>`;
}

// The answers that were changed: [the number of the question, the text, what is saved].
const typedAnswers = (root) => $$("[data-q]", root).filter((el) => el.value !== el.defaultValue).map((el) => [el.dataset.q, el.value, el.defaultValue]);

function keepAnswers(root, typed) {
  for (const [q, value] of typed) {
    const el = $(`[data-q="${q}"]`, root);
    if (el) el.value = value;
  }
  markChosen(root);
}

// Draws the parts of a task. The answers that I type stay, and when the task does not ask
// for them any more, its questions stay with them until I save or leave them.
function drawWithAnswers(root, items) {
  const typed = typedAnswers(root);
  const at = items.findIndex(([name]) => name === "questions");
  if (typed.length && !(at >= 0 && typed.every(([q]) => items[at][1].includes(`data-q="${q}"`)))) {
    const kept = ["questions", $('[data-child="questions"]', root).drawn];
    if (at >= 0) items[at] = kept;
    else items.splice(items.findIndex(([name]) => !["head", "now"].includes(name)), 0, kept);
  }
  setChildren(root, items, () => keepAnswers(root, typed));
}

// Whether an answer was chosen or typed and is not saved.
const answersTyped = (root) => typedAnswers(root).some(([, value, saved]) => value.trim() !== saved.trim());

function dropAnswers(root) {
  for (const el of $$("[data-q]", root)) el.value = el.defaultValue;
}

// Gives whether it worked.
async function saveAnswers(task, root, queue) {
  const typed = $$("[data-q]", root).map((el) => [el, el.value]);
  const answers = {};
  for (const [el, text] of typed) {
    const value = text.trim();
    if (value !== ((task.questions[Number(el.dataset.q)] || {}).answer || "")) answers[el.dataset.q] = value;
  }
  const some = Object.keys(answers).length;
  const asked = askedNow(task).length;
  // Both put the task in the queue, which may have a changed prompt in the other place.
  if ((queue || asked) && !(await mayStart([task.id], root.closest("#inbox-detail") ? "inbox" : "task"))) return false;
  // Saving also accepts the assumptions of the questions of the draft left empty.
  const accepts = !asked && openQuestions(task).some((q) => !q.blocking);
  let now = null;
  let good = true;
  try {
    if (some || accepts) {
      now = (await api("POST", taskPath(task.id, "/answers"), { answers })).task;
      for (const [el, text] of typed) el.defaultValue = text; // it is saved now
      // The questions go from above what is in sight.
      if (now.status !== task.status) root.closest("#panel-body, #inbox-detail").scrollTop = 0;
    }
    if (queue) await taskAction(task.id, { action: "queue" });
    if (asked && some) toast(now.status !== "queued" ? "Saved. The task goes on when every question is answered."
      : `The task is back in the queue, at the top of its priority.${state.runner.state === "idle" ? " Press Run now to start it." : ""}`);
    else toast(queue ? "Saved and added to the queue." : some ? "The answers are in the prompt." : accepts ? "Saved. The prompt keeps its assumptions." : "Nothing changed.");
  } catch (err) {
    toast(err.message, { error: true });
    good = false;
  }
  await refresh();
  return good;
}

// A click in the questions; true when it was one of their buttons.
function questionsClick(e, task) {
  const choice = e.target.closest("[data-choose]");
  if (choice) {
    const root = choice.closest(".questions");
    const field = $(`[data-q="${choice.dataset.choose}"]`, root);
    field.value = field.value.trim() === choice.dataset.answer ? "" : choice.dataset.answer;
    markChosen(root);
    return true;
  }
  const button = e.target.closest("[data-answers]");
  if (!button) return false;
  saveAnswers(task, button.closest(".questions"), button.dataset.answers === "queue");
  return true;
}

// --- Choices; in an older report Decisions, here and in the Inbox -------------------------------------------------------------------------

// What I answered when the task stopped to ask.
const answeredBy = (task) => (task.questions || []).filter((q) => q.asked && q.answer);

const openDecisions = ({ decisions }) => decisions.questions.filter((q) => !q.settled);

// The html of the questions and choices comes from the service, which renders
// the summary without raw HTML.
function decisionsParts(detail) {
  const { lead, questions, choices } = detail.decisions || { lead: "", questions: [], choices: "" };
  const item = (q) => `<li class="decision${q.settled ? " settled" : ""}">
    ${q.number ? `<span class="decision-number">${esc(q.number)}.</span>` : ""}
    <div class="summary" id="decision-${esc(q.key)}">${q.html}</div>
    <button type="button" class="btn small" data-settle="${esc(q.key)}" data-settled="${!q.settled}" data-key="${esc(q.key)}" aria-describedby="decision-${esc(q.key)}">${q.settled ? "Open again" : "Mark as settled"}</button></li>`;
  const list = (title, items) => (items.length ? `<h3>${title}</h3><ul class="decisions">${items.map(item).join("")}</ul>` : "");
  const open = questions.filter((q) => !q.settled);
  const answered = answeredBy(detail.task);
  return [
    ["lead", lead ? `<div class="summary">${lead}</div>` : ""],
    ["open", open.length ? list("Decisions for you", open) : questions.length ? '<p class="hint">Nothing waits for you here.</p>' : ""],
    ["settled", list("Settled", questions.filter((q) => q.settled))],
    ["answers", answered.length ? `<h3>Your answers</h3><dl class="answers">${answered.map((q) => `<dt>${esc(q.question)}</dt><dd>${esc(q.answer)}</dd>`).join("")}</dl>` : ""],
    ["choices", choices ? `<h3>Choices the task made</h3><div class="summary">${choices}</div>` : ""],
  ];
}

async function settleDecision(id, button) {
  const { settle: key, settled } = button.dataset;
  button.disabled = true;
  const result = await act(taskAction(id, { action: "settle", key, settled: settled === "true" }));
  if (!result) {
    button.disabled = false;
    if (id === openTaskId) loadDetail(); // the summary changed meanwhile
  }
  return result;
}

// --- Prompt and Settings ----------------------------------------------------------------------------------------

// Both tabs are one form, #edit-form, each with its own fields; Save and Discard are
// in the foot of the panel.
const EDIT_TABS = { edit: promptFieldsHtml, settings: settingsFieldsHtml };

function renderEdit(body) {
  const html = `<form id="edit-form" data-id="${esc(detail.task.id)}" data-tab="${openTab}" class="edit" novalidate>
    ${EDIT_TABS[openTab](detail.task)}
    <p class="form-error" id="edit-error" role="alert" hidden></p></form>`;
  const form = $("#edit-form", body);
  if (!form || form.dataset.id !== detail.task.id || form.dataset.tab !== openTab || (form.drawn !== html && !editDirty() && !menuHolds(body))) {
    keepFocus(body, () => {
      body.innerHTML = html;
      body.drawn = null;
      const fresh = $("#edit-form");
      fresh.drawn = html;
      for (const field of fresh.elements) if (field.name) field.dataset.key = `edit-${field.name}`;
      dressSelects(body);
    });
  }
  nameTaskDefaults();
}

// What "Default" is in the tab Settings, for the agent and model that are chosen there.
function nameTaskDefaults() {
  const form = $("#edit-form");
  if (!form || !form.model) return;
  const { task } = detail;
  fillModels(form.model, form.agent.value || state.settings.default_agent, form.model.dataset.stored);
  nameDefaults(form, state.settings, claudeDefaults(task.project_dir), agentNow(form.agent.value, form.agent.value === (task.agent || "") ? task.current_agent : null));
}

const draftingLine = (text) => `<p class="line tone-plum"><i class="dot pulse"></i><span>${text}</span></p>`;

function promptFieldsHtml(t) {
  const locked = t.status === "running";
  const drafting = t.status === "drafting";
  const off = locked || drafting ? "disabled" : "";
  // A failed draft: start from the template with the description in it.
  const prompt = t.prompt || (t.description ? templateWith(t.description) : "");
  return `${locked ? `<p class="line">${icon("lock")}<span>The task is running; pause it to change this. Its limits can change at any time, in ${limitsLink("the tab Settings")}. To tell it something now, use the note in the tab Log.</span></p>` : ""}
    ${drafting ? draftingLine("Claude is writing the prompt. It can be changed once the draft is done.") : ""}
    <label>Title <input name="title" value="${esc(t.title)}" ${off}></label>
    <label class="grow">Prompt <textarea name="prompt" rows="18" ${off}>${esc(prompt)}</textarea></label>
    ${detail.written ? `<p class="written">${esc(detail.written)}</p>` : ""}`;
}

const DECISION_HINT = "Decide itself: the task makes every choice alone and reports it. Stop and ask me: at an important decision it waits on hold for your answer, then goes on.";

function settingsFieldsHtml(t) {
  const locked = t.status === "running";
  const off = locked ? "disabled" : "";
  const fixed = locked || t.fixed ? "disabled" : "";
  const s = state.settings;
  const opt = (value, label, current) => `<option value="${value}"${String(current ?? "") === value ? " selected" : ""}>${label}</option>`;
  return `<fieldset class="edit-group"><legend>Task</legend>
    ${locked ? `<p class="line">${icon("lock")}<span>The task is running with these; pause it to change them. The limits below can change now.</span></p>` : ""}
    <label>Project folder <input name="project_dir" class="mono" value="${esc(t.project_dir)}" ${fixed}>
      ${t.fixed ? `<small class="hint">Fixed once the task has run, because its branch depends on it. ${t.waits_in_vain ? '"Start after" can only be taken out: that task was archived before it was done.' : 'So is "Start after".'}</small>` : ""}</label>
    <label>Start after <select name="after_task" ${t.waits_in_vain && !locked ? "" : fixed}>
      ${opt("", t.in_git ? `No, start from ${esc(t.base_branch || "the current branch")}` : "No", t.after_task)}
      ${afterChoices(t.repo_root || t.project_dir, t.id, t.after_task).filter((o) => !t.fixed || o.id === t.after_task).map((o) => opt(esc(o.id), esc(o.label), t.after_task)).join("")}
    </select></label>
    <div class="fields even">
      <label>Agent <select name="agent" title="Who does the task: Claude Code, OpenAI's Codex CLI, or either, whichever has usage left. Another agent starts a new session." ${off}>${opt("", `Default (${esc(AGENT_NAMES[s.default_agent] || "Claude")})`, t.agent)}${Object.entries(AGENT_NAMES).map(([v, l]) => opt(v, l, t.agent)).join("")}</select></label>
      <label>Model <select name="model" data-stored="${esc(t.model || "")}" ${off}></select></label>
      <label>Effort <select name="effort" ${off}>${opt("", "Default", t.effort)}${["low", "medium", "high", "xhigh", "max"].map((e) => opt(e, e, t.effort)).join("")}</select></label>
    </div>
    <div class="fields even">
      <label>Priority <select name="priority" ${off}>${opt("1", "High", t.priority)}${opt("2", "Normal", t.priority)}${opt("3", "Low", t.priority)}</select></label>
      <label class="two">Decisions <select name="decision_mode" ${off}>${opt("", `Default (${DECISION_NAMES[s.decision_mode]})`, t.decision_mode)}${Object.entries(DECISION_NAMES).map(([v, l]) => opt(v, l, t.decision_mode)).join("")}</select></label>
      <label>Continue the previous session <select name="resume_session" title="Whether a later attempt of the task continues the Claude session its previous attempt left (its agents too), or starts a new one; Default is what Settings say" ${off}>${opt("", `Default (${s.resume_session ? "on" : "off"})`, t.resume_session)}${opt("1", "On", t.resume_session)}${opt("0", "Off", t.resume_session)}</select></label>
    </div>
    <p class="hint">${DECISION_HINT}</p></fieldset>
    <fieldset class="edit-group" id="edit-limits"><legend>Limits</legend>
    <div class="fields">
      <label>Weekly budget, % <input name="budget" type="number" min="0.1" max="100" step="any" value="${esc(t.budget ?? "")}" placeholder="Default (${esc(pct1(s.budget))})"></label>
      <label>Max 5-hour windows <input name="max_windows" type="number" min="1" step="1" value="${esc(t.max_windows || "")}" placeholder="Default (${esc(s.max_windows)})"></label>
    </div>
    <label class="inline"><input name="use_leftover" type="checkbox" ${t.use_leftover ? "checked" : ""}> Use what I leave unused</label>
    <p class="hint">They can change while the task runs too. An empty field is the default. What the task used of them is in its tab ${usageLink()}.</p></fieldset>`;
}

// After a link to the limits: they are below the other settings.
function showLimits() {
  const group = $("#edit-limits");
  if (!group) return;
  group.scrollIntoView({ block: "nearest" });
  $("#edit-form").budget.focus({ preventScroll: true });
}

// The tasks of the same repository (or folder) a task can start after.
function afterChoices(root, exceptId, current) {
  const sameRepo = (t) => (t.repo_root || t.project_dir) === root;
  const list = state.tasks.filter((t) => t.id !== exceptId && sameRepo(t));
  const choices = list.map((t) => ({ id: t.id, label: `${numbered(t.id, t.title)} (${STATUS_NAMES[t.status].toLowerCase()})` }));
  if (current && !choices.some((c) => c.id === current)) choices.push({ id: current, label: current });
  return choices;
}

// What a field had when the form was drawn, or was saved with since.
function drawnValue(field) {
  const { saved } = field.form;
  if (saved && field.name in saved) return saved[field.name];
  if (field.type === "checkbox") return field.defaultChecked;
  if (field.tagName === "SELECT") return ([...field.options].find((o) => o.defaultSelected) || field.options[0]).value;
  return field.defaultValue.replace(/\r\n/g, "\n");
}

// What was changed in the form and is not saved: {field: value}. Only what was
// changed here: the rest may have changed elsewhere meanwhile.
function editChanges() {
  const form = $("#edit-form");
  const changes = {};
  if (!form || !detail || form.dataset.id !== detail.task.id) return changes;
  for (const field of form.elements) {
    if (!field.name || field.disabled) continue;
    const now = field.type === "checkbox" ? field.checked : field.value.replace(/\r\n/g, "\n");
    // Something that is no number reads as empty; saving it says so.
    if (now !== drawnValue(field) || field.validity.badInput) changes[field.name] = now;
  }
  return changes;
}

const editDirty = () => Object.keys(editChanges()).length > 0;

UNSAVED.task = {
  id: () => openTaskId,
  what() {
    if (editDirty()) return `${openTab === "edit" ? "The title or the prompt" : "A setting"} of this task was changed and is not saved.`;
    return openTaskId && answersTyped($("#panel-body")) ? "An answer to a question of this task is not saved." : "";
  },
  drop() {
    if ($("#edit-form")) $("#edit-form").remove();
    dropAnswers($("#panel-body"));
    renderPanel();
  },
  save: () => (editDirty() ? saveEdit() : saveAnswers(detail.task, $("#panel-body .questions"), false)),
};

const mayLeaveTask = () => mayGoOn(["task", "note"]);

// Gives whether it is saved.
async function saveEdit() {
  const form = $("#edit-form");
  const changes = editChanges();
  if (!Object.keys(changes).length) {
    toast("Nothing changed.");
    return true;
  }
  if (!form.reportValidity()) return false; // it goes to the field and says why
  const show = (message) => {
    const box = $("#edit-error");
    box.textContent = message;
    box.hidden = false;
    box.scrollIntoView({ block: "nearest" });
  };
  const problem = "prompt" in changes ? templateProblem(changes.prompt) : "";
  if (problem) {
    show(problem);
    return false;
  }
  try {
    await api("PATCH", taskPath(form.dataset.id), changes);
  } catch (err) {
    show(err.message);
    return false;
  }
  toast("Saved.");
  // The panel fills the form with what is saved, unless I typed more meanwhile.
  form.saved = { ...form.saved, ...changes };
  form.drawn = null;
  await loadDetail();
  await refresh();
  return true;
}

// --- Changes ---------------------------------------------------------------------------------------------------------

// The diff of the open task, and the file of it that is shown.
const noChanges = () => ({ id: null, stamp: "", files: null, cut: false, error: "", chosen: null, whole: false });
let changes = noChanges();

const resetChanges = () => { changes = noChanges(); };

// A unified diff as files with numbered lines: [{name, added, removed, binary, lines}].
function parseDiff(text) {
  const files = [];
  let file = null;
  let before = 0;
  let after = 0;
  for (const line of text.split("\n")) {
    if (line.startsWith("diff --git ")) {
      const names = / b\/(.*)$/.exec(line);
      file = { name: names ? names[1] : line.slice(11), added: 0, removed: 0, binary: false, lines: [], head: true };
      files.push(file);
    } else if (!file) {
      continue;
    } else if (line.startsWith("@@")) {
      const at = /^@@ -(\d+)(?:,\d+)? \+(\d+)/.exec(line);
      before = Number(at[1]);
      after = Number(at[2]);
      file.head = false;
      file.lines.push(["hunk", "", "", line]);
    } else if (file.head) {
      if (line.startsWith("+++ b/")) file.name = line.slice(6);
      if (line.startsWith("rename from ")) file.from = line.slice(12);
      if (line.startsWith("Binary files ")) file.binary = true;
    } else if (line.startsWith("+")) {
      file.added += 1;
      file.lines.push(["add", "", after++, line]);
    } else if (line.startsWith("-")) {
      file.removed += 1;
      file.lines.push(["del", before++, "", line]);
    } else if (line.startsWith(" ") || line === "") {
      file.lines.push(["", before++, after++, line]);
    }
  }
  // The end of the text is no line of the last file.
  if (file && file.lines.length && file.lines[file.lines.length - 1][3] === "") file.lines.pop();
  return files;
}

const MOST_LINES = 1500;

function renderChanges(body) {
  const { task, files, commits } = detail;
  const empty = (text) => setHtml(body, `<div class="empty">${icon("branch")}<p>${text}</p></div>`);
  const deleted = deletedText(detail);
  if (deleted && !commits.length) {
    empty(esc(deleted));
    return;
  }
  if (!task.branch && !deleted) {
    empty(task.in_git ? "No branch yet: the task has not run." : "This is not a git repository, so there is no branch to compare.");
    return;
  }
  // Another commit or another list of files: the diff is another one.
  const stamp = JSON.stringify([commits.length ? commits[0].sha : "", files]);
  if (changes.id !== task.id || changes.stamp !== stamp) {
    changes = { ...changes, id: task.id, stamp };
    loadDiff(task.id, stamp);
  }
  if (!changes.files) {
    if (changes.error) empty(esc(changes.error));
    else setHtml(body, '<p class="hint loading">Reading the changes...</p>');
    return;
  }
  if (!changes.files.length) {
    empty(changes.cut ? "The changes are too long to show here." : deleted ? "The commits of the deleted branch change no files." : "No changes yet.");
    return;
  }
  // The list of the task has all files, also those after the place where the diff is cut.
  const all = changes.cut ? files : changes.files;
  const sum = (key) => all.reduce((total, f) => total + (f[key] || 0), 0);
  const chosen = changes.files.find((f) => f.name === changes.chosen) || changes.files[0];
  const figures = (f) => (f.binary ? "binary" : `<span class="plus">+${f.added}</span> <span class="minus">-${f.removed}</span>`);
  setHtml(body, `<div class="diff-head"><span>${plural(all.length, "file")} changed</span><span class="mono">${figures({ added: sum("added"), removed: sum("removed") })}</span></div>
    ${changes.cut ? `<p class="line tone-amber diff-cut">${icon("alert")}<span>The diff is too long to show whole. Here are the first ${changes.files.length} of the ${all.length} files, and the last of these may miss its end.</span></p>` : ""}
    <div class="diff-files" role="group" aria-label="Changed files">${changes.files.map((f) => `<button type="button" data-key="file-${esc(f.name)}" data-file="${esc(f.name)}" aria-pressed="${f === chosen}" title="${esc(f.name)}"><span class="truncate"><bdi>${esc(f.name)}</bdi></span><span class="mono">${figures(f)}</span></button>`).join("")}</div>
    ${diffHtml(chosen)}`);
}

function diffHtml(file) {
  if (file.binary) return '<p class="hint">A binary file: there are no lines to show.</p>';
  if (!file.lines.length && changes.cut && file === changes.files[changes.files.length - 1]) return '<p class="hint">The diff is cut before the lines of this file.</p>';
  if (!file.lines.length) return `<p class="hint">${file.from ? `Renamed from ${esc(file.from)}.` : "No lines changed."}</p>`;
  const lines = changes.whole ? file.lines : file.lines.slice(0, MOST_LINES);
  const rest = file.lines.length - lines.length;
  const row = ([kind, before, after, text]) => (kind === "hunk" ? `<tr class="hunk"><td colspan="2"></td><td>${esc(text)}</td></tr>`
    : `<tr${kind ? ` class="${kind}"` : ""}><td>${before}</td><td>${after}</td><td>${esc(text) || " "}</td></tr>`);
  return `<div class="diff-box" tabindex="0" aria-label="Changes in ${esc(file.name)}"><table class="diff"><colgroup><col class="n"><col class="n"><col></colgroup><tbody>${lines.map(row).join("")}</tbody></table></div>
    ${rest > 0 ? `<p><button type="button" class="btn small" data-whole>Show ${rest} more lines</button></p>` : ""}`;
}

async function loadDiff(id, stamp) {
  let found;
  try {
    const { text, cut } = await api("GET", taskPath(id, "/diff"));
    found = { files: parseDiff(text), cut, error: "" };
  } catch (err) {
    found = { files: null, error: err.message };
  }
  if (changes.id !== id || changes.stamp !== stamp) return;
  Object.assign(changes, found);
  if (openTab === "changes" && detail && openTaskId === id) renderPanel();
}

// --- resizing -----------------------------------------------------------------------------------------------------------

// The left edge of the panel is dragged; the width stays for the next time.
function setupPanelWidth() {
  const root = document.documentElement;
  const set = (width) => root.style.setProperty("--panel-width", `${Math.round(Math.min(Math.max(width, 420), Math.max(420, innerWidth - 300)))}px`);
  const kept = memory.get("panel-width");
  if (kept) set(kept);
  const handle = $("#panel-edge");
  let start = null;
  handle.addEventListener("mousedown", (e) => e.preventDefault()); // the focus stays
  handle.addEventListener("pointerdown", (e) => {
    if (e.button !== 0) return;
    handle.setPointerCapture(e.pointerId);
    start = { x: e.clientX, width: $("#panel").offsetWidth };
  });
  handle.addEventListener("pointermove", (e) => { if (start) set(start.width + start.x - e.clientX); });
  handle.addEventListener("lostpointercapture", () => {
    start = null;
    memory.set("panel-width", $("#panel").offsetWidth);
  });
  handle.addEventListener("dblclick", () => {
    root.style.removeProperty("--panel-width");
    memory.set("panel-width", null);
  });
}

// --- setting up ------------------------------------------------------------------------------------------------------------

function setupPanel() {
  $("#panel-head").innerHTML = `<div class="panel-top-line"><div class="panel-top" id="panel-top"></div><button type="button" class="btn ghost icon-only small" id="panel-close" aria-label="Close" title="Close (Esc)">${icon("close")}</button></div>
    <h2 id="panel-title" tabindex="-1"></h2><div class="panel-meta"><span id="panel-status"></span><span id="panel-facts"></span></div>`;
  $("#panel").insertAdjacentHTML("afterbegin", '<div class="panel-edge" id="panel-edge" aria-hidden="true" title="Drag to change the width"></div>');
  $("#panel-foot").innerHTML = `<div class="actions" id="panel-save" hidden><button type="button" class="btn ghost" data-edit-discard>Discard</button><button class="btn primary" type="submit" form="edit-form">Save changes</button></div>
    <div class="actions start" id="panel-actions"></div>
    <div class="split" id="panel-more"><button type="button" class="btn ghost" id="panel-more-button" aria-haspopup="true" aria-expanded="false">More${icon("down-small")}</button><div class="menu" id="panel-more-menu" hidden></div></div>`;
  setupMenu($("#panel-more-button"), $("#panel-more-menu"));
  setupPanelWidth();
  $("#panel-close").addEventListener("click", closeTask);
  $("#panel-status").addEventListener("change", async (e) => {
    const name = e.target.value;
    e.target.value = ""; // the select shows the state again; what I chose is an action
    if (name) await doAction(openTaskId, name);
  });
  $("#panel-tabs").addEventListener("click", async (e) => {
    const b = e.target.closest("[data-tab]");
    if (b && b.dataset.tab !== openTab && await mayLeaveTask()) showTab(b.dataset.tab);
  });
  $("#panel-tabs").addEventListener("keydown", (e) => {
    const step = { ArrowRight: 1, ArrowLeft: -1 }[e.key];
    if (!step) return;
    e.preventDefault();
    const tabs = $$("#panel-tabs button:not([hidden])");
    const next = tabs[(tabs.indexOf(e.target) + step + tabs.length) % tabs.length];
    next.click();
    next.focus();
  });
  setupPanelClicks();
}

function setupPanelClicks() {
  const panel = $("#panel");
  panel.addEventListener("click", async (e) => {
    if (!detail) return;
    const on = (name) => e.target.closest(`[data-${name}]`);
    const copy = on("copy");
    if (copy) return void copyText(copy.dataset.copy, copy.dataset.what);
    const link = on("open-tab");
    if (link) {
      if (link.dataset.openTab !== openTab && !(await mayLeaveTask())) return;
      showTab(link.dataset.openTab);
      if ("limits" in link.dataset) showLimits();
      return;
    }
    if (openTab === "usage" && usageClick(e.target)) return;
    if (openTab === "log" && logClick(e.target)) return;
    if (questionsClick(e, detail.task)) return;
    const settle = on("settle");
    if (settle) return void settleDecision(openTaskId, settle);
    const file = on("file");
    if (file) {
      changes.chosen = file.dataset.file;
      changes.whole = false;
      return void renderPanel();
    }
    if (on("whole")) {
      changes.whole = true;
      return void renderPanel();
    }
    if (on("edit-discard")) return void UNSAVED.task.drop();
    const resolve = on("resolve");
    if (resolve) return void resolveConflict(openTaskId, resolve.dataset.resolve || null);
    const other = on("other");
    if (other) return void openTask(other.dataset.other);
    const startAfter = on("start-after");
    if (startAfter) {
      await act(api("PATCH", taskPath(openTaskId), { after_task: startAfter.dataset.startAfter }), "It now starts after that task.");
      return void loadDetail();
    }
    const action = on("action");
    if (action) {
      if (closeMenu) closeMenu();
      doAction(openTaskId, action.dataset.action);
    }
  });
  for (const event of ["input", "change"]) {
    panel.addEventListener(event, (e) => {
      if (!detail || !e.target.closest("#edit-form")) return;
      nameTaskDefaults();
      renderFoot();
    });
  }
  panel.addEventListener("input", (e) => { if (e.target.matches("[data-q]")) markChosen(panel); });
  panel.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && e.target.matches("[data-q]")) {
      e.preventDefault();
      saveAnswers(detail.task, e.target.closest(".questions"), false);
    }
  });
  panel.addEventListener("submit", (e) => {
    e.preventDefault();
    if (e.target.id === "edit-form") saveEdit();
    if (e.target.id === "note-form") sendNote(e.target);
  });
}
