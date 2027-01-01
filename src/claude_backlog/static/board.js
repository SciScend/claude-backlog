// The view Board: the columns, the cards, moving them, and the actions on a task
// that the other views use too (design section 3, "Columns" and "Cards").
"use strict";

// --- what a card says ---------------------------------------------------------------

function actionText(action) {
  return `${toolName(action.tool)}${action.target ? `${/\s/.test(action.target) ? ":" : ""} ${action.target}` : ""}`;
}

const after = (o) => numbered(o.task_id, o.with);

// What matters now about a task, the most important first: {tone, icon, text, title,
// tab}. A mark with a tab opens the task there.
function marksOf(task) {
  const marks = [];
  const add = (tone, name, text, more) => marks.push({ tone, icon: name, text, ...more });
  const live = task.status === "running" && liveOf(task.id);
  if (task.status === "running") {
    if (live && live.pausing) add("", "pause", "Pausing...");
    else if (live && live.waiting) add("", "clock", waitText(live.waiting), { title: live.waiting.line });
    else if (live && live.action) add("brand", "", actionText(live.action), { mono: true, tab: "log" });
    else add("brand", "", "Working");
  }
  if (task.status === "drafting") add("plum", "", "Claude is writing the prompt");
  const asked = askedNow(task).filter(([q]) => !q.answer);
  if (asked.length) add("amber", "question", `${plural(asked.length, "question")} for you: ${asked[0][0].question}`, { tab: "overview" });
  else if (task.blocking) add("amber", "question", `${plural(task.blocking, "question")} to answer before it can run`, { tab: "overview" });
  if (task.draft_error) add(task.draft_retry_at ? "plum" : "rose", "alert", task.draft_retry_at ? `${sentence(task.draft_error)} ${draftRetryText(task)}` : task.draft_error);
  if (task.status === "attention") {
    add(task.needs === "windows" ? "amber" : "rose", task.needs === "windows" ? "clock" : "cross", capital(task.note || "it did not finish"));
  }
  // Only of a report from before the modes of decision; without "Choices made" its number
  // is in the foot.
  if (task.needs === "decision") {
    add("amber", "question", `${plural(task.decisions, "decision")} for you${task.decision ? `: ${task.decision}` : ""}`, { tab: "decisions" });
  }
  if (task.waiting) add("", "lock", capital(waitsFor(task)));
  const held = heldBy(task);
  for (const o of held) add("", "lock", `Waits for ${after(o)} (${o.files.length ? "same files" : "files unknown"})`, { title: o.files.join("\n") });
  const rest = restText(task);
  if (rest) add("", "clock", rest);
  else if (task.paused) add("", "pause", capital(task.note));
  else if (task.note && ["queued", "hold"].includes(task.status)) add("", "note", capital(task.note));
  if (!task.blocking && ["queued", "hold"].includes(task.status)) {
    const open = openQuestions(task).length;
    if (open) add("plum", "question", `${plural(open, "question")} from Claude`, { tab: "overview" });
  }
  if (isUnmerged(task)) {
    const git = gitState(task);
    const base = (task.conflicts || []).find((c) => !c.task_id);
    add(git.key === "update" ? "amber" : "", "merge", git.text, {
      title: base ? `Merging into ${base.with} would conflict in:\n${base.files.join("\n")}` : `${plural(task.commits, "commit")} on ${task.branch}, not in ${task.base_branch || "the base branch"} yet`, tab: "overview" });
  }
  for (const o of task.overlaps || []) {
    if (!held.some((h) => h.task_id === o.task_id)) add("", "layers", `May change the same files as ${after(o)}`, { title: o.files.join("\n") });
  }
  return marks;
}

function markHtml(mark, i) {
  const inner = `${mark.icon ? icon(mark.icon) : `<i class="dot${mark.tone ? " pulse" : ""}"></i>`}<span${mark.mono ? ' class="mono"' : ""}>${esc(mark.text)}</span>`;
  const attrs = `class="mark${mark.tone ? ` tone-${mark.tone}` : ""}${mark.mono ? " one-line" : ""}" title="${esc(mark.title || mark.text)}"`;
  return mark.tab ? `<button type="button" ${attrs} data-key="mark-${i}" data-tab="${mark.tab}">${inner}</button>` : `<p ${attrs}>${inner}</p>`;
}

const MOST_MARKS = 3;

// The buttons of a card: {move, icon, label, title}; `always` shows them without
// the mouse or the focus on the card.
function movesOf(task) {
  if (task.status === "queued") {
    return [{ move: "top", icon: "top", label: "Top", title: "To the top of the queue, with High priority" }, { move: "up", icon: "up", label: "Up" },
      { move: "down", icon: "down", label: "Down" }, { move: "hold", icon: "pause", label: "Hold", title: "Put on hold" }];
  }
  if (task.status === "hold" && task.draft_error) return [{ move: "redraft", icon: "retry", label: "Retry the draft" }, { move: "write", icon: "pencil", label: "Write it myself" }];
  if (task.status === "hold" && task.blocking) return [{ move: "answer", icon: "question", label: "Answer" }];
  if (task.status === "hold" && !task.paused) return [{ move: "queue", icon: "layers", label: "Queue it" }];
  if (task.status === "attention" || task.status === "done") return [{ move: "retry", icon: "retry", label: "Run again" }];
  return [];
}

// The left part of the foot: what differs from the defaults, and for a finished task
// what became of it.
function footText(task) {
  const parts = [];
  if (task.status === "done") {
    parts.push(whenShort(task.finished_at));
    if (task.merged) parts.push("merged");
    else if (task.included_in) parts.push(lower(gitState(task).text));
    else if (task.commits) parts.push(plural(task.commits, "commit"));
    if (!task.in_git) parts.push("no branch");
    if (task.decisions && !task.decisions_tab) parts.push(plural(task.decisions, "decision"));
    return parts.join(", ");
  }
  const agent = agentOf(task);
  if (agent !== "claude") parts.push(AGENT_NAMES[task.current_agent && task.status === "running" ? task.current_agent : agent]);
  if (ownModel(task)) parts.push(task.model);
  if (task.effort) parts.push(task.effort);
  const attempt = task.attempts + (task.status === "running" ? 1 : 0);
  if (attempt > 1 || (attempt && task.status !== "running")) parts.push(`attempt ${attempt}`);
  if (!task.in_git) parts.push("no branch");
  if (task.after_title && !task.waiting && !task.attempts && task.status !== "running") parts.push(`after ${numberOf(task.after_task) || task.after_title}`);
  return parts.join(", ");
}

// A finger has no "over the card": its buttons are large, below the rest of the card.
const byFinger = matchMedia("(hover: none), (pointer: coarse)");

function movesHtml(task) {
  const moves = movesOf(task);
  if (!moves.length) return "";
  // In the head there is room for one word or four icons.
  const words = byFinger.matches || moves.length === 1;
  return `<div class="moves">${moves.map((m) => `<button class="btn small${words ? "" : " icon-only"}" type="button" data-key="${m.move}" data-move="${m.move}" title="${m.title || m.label}"${words ? "" : ` aria-label="${m.label}"`}>${icon(m.icon)}${words ? `<span>${m.label}</span>` : ""}</button>`).join("")}</div>`;
}

function cardHtml(task) {
  const live = task.status === "running" && liveOf(task.id);
  const marks = marksOf(task);
  const more = marks.length - MOST_MARKS;
  const moves = movesHtml(task);
  const isNew = task.new && ["done", "attention"].includes(task.status);
  const waiting = live && live.waiting;
  const foot = footText(task);
  const button = task.status === "running"
    ? `<button class="btn small icon-only" type="button" data-key="pause" data-move="pause" aria-label="Pause" title="Stop this task now and put it on hold; its branch keeps its progress. The other tasks go on."${live && live.pausing ? " disabled" : ""}>${icon("pause")}</button>`
    : task.paused ? `<button class="btn small" type="button" data-key="resume" data-move="resume" title="Back to the top of its priority in the queue; starts the queue if it is not running">${icon("play")}Resume</button>` : "";
  const figures = task.status === "running" || task.status === "done" || task.attempts
    ? `<span class="figures"><span title="Time worked, without the waits">${workedText(task)}</span>${costText(task)}</span>` : "";
  return `<article class="card ${projectClass(task.project_dir)} is-${task.status}${waiting ? " waiting" : ""}" data-id="${esc(task.id)}" draggable="${task.status !== "drafting"}" tabindex="0" aria-label="${esc(numbered(task.id, task.title))}">
    <header class="card-head"><i class="sq"></i><span class="truncate" title="${esc(task.project_dir)}">${esc(projectOf(task.project_dir).name)}</span>${isNew ? '<span class="new" title="Finished since you last opened it">new</span>' : ""}${byFinger.matches ? "" : moves}<span class="num">${esc(numberOf(task.id))}</span>${priorityBars(task.priority)}</header>
    <div class="card-body">
      <h3 class="card-title" title="${esc(task.title)}">${esc(task.title)}</h3>
      ${marks.slice(0, MOST_MARKS).map(markHtml).join("")}
      ${more > 0 ? `<p class="hint">${more} more</p>` : ""}
      ${live ? stepsBar(live.steps) : ""}
      ${foot || figures || button ? `<footer class="card-foot"><span class="truncate" title="${esc(foot)}">${esc(foot)}</span>${figures}${button}</footer>` : ""}
      ${byFinger.matches ? moves : ""}
    </div>
  </article>`;
}

// --- the columns -------------------------------------------------------------------------

const COLUMNS = [["hold", "On hold"], ["queued", "Queue"], ["running", "Running"], ["attention", "Needs attention"], ["done", "Done"]];

// Done has many cards on an old board; the rest shows when I ask for it.
const DONE_AT_FIRST = 40;
let allDone = false;

const byLast = (a, b) => (b.finished_at || b.updated_at) - (a.finished_at || a.updated_at);

function cardsOf(status) {
  const cards = state.tasks.filter((t) => column(t) === status && isShown(t));
  return ["attention", "done"].includes(status) ? cards.sort(byLast) : cards;
}

function buildBoard() {
  const list = (status, priority) => `<div class="cards" data-status="${status}"${priority ? ` data-priority="${priority}"` : ""}></div>`;
  $("#board").innerHTML = `<div class="columns">${COLUMNS.map(([status, name]) => `<section class="col col-${status}" data-col="${status}" aria-label="${name}">
    <header class="col-head"><i class="dot"></i><h2>${name}</h2><span class="col-group" aria-hidden="true"></span><span class="count"></span></header>
    <div class="col-body">${status !== "queued" ? list(status) : `<div class="col-empty"></div>${[1, 2, 3].map((p) => `<div class="group" data-group="${p}"><h3>${PRIORITY_NAMES[p]}</h3>${list(status, p)}</div>`).join("")}`}</div>
  </section>`).join("")}</div><div class="board-nothing" hidden></div>`;
}

function renderBoard() {
  if (dragged) return; // the cards stand still under the mouse; dragend draws them
  const board = $("#board");
  let shown = 0;
  const counts = {};
  for (const [status] of COLUMNS) {
    const col = $(`[data-col="${status}"]`, board);
    const cards = cardsOf(status);
    counts[status] = cards.length;
    shown += cards.length;
    col.classList.toggle("none", !cards.length);
    $(".count", col).textContent = cards.length || "";
    if (status === "queued") {
      for (const p of [1, 2, 3]) setChildren($(`[data-priority="${p}"]`, col), cards.filter((t) => t.priority === p).map((t) => [t.id, cardHtml(t)]));
      renderGroups(col, cards);
    } else {
      const rest = status === "done" && !allDone && cards.length > DONE_AT_FIRST + 5 ? cards.length - DONE_AT_FIRST : 0;
      const items = (rest ? cards.slice(0, DONE_AT_FIRST) : cards).map((t) => [t.id, cardHtml(t)]);
      if (rest) items.push(["more", `<button class="btn small show-more" type="button" data-more>Show ${rest} older</button>`]);
      setChildren($(".cards", col), items);
    }
  }
  const nothing = $(".board-nothing", board);
  nothing.hidden = shown > 0 || !isNarrowed();
  board.classList.toggle("nothing", !nothing.hidden);
  if (!nothing.hidden) setHtml(nothing, nothingFoundHtml());
  for (const card of $$(".card", board)) card.classList.toggle("open", card.dataset.id === openTaskId);
  renderColTabs(counts);
  steadyPulses(board);
  showTimes(board);
}

// The name of the first priority group that has cards stands on the line of the
// column's name, so its first card is as high as those of the other columns. The
// groups before it have their place over that line, only during a drag; the empty
// ones after the last card show only then too.
function renderGroups(col, cards) {
  const has = [1, 2, 3].map((p) => cards.some((t) => t.priority === p));
  const first = has.indexOf(true);
  const last = has.lastIndexOf(true);
  $$(".group", col).forEach((group, i) => {
    group.className = `group${i === first ? " first" : ""}${first > 0 && i < first ? ` ahead ahead-${i + 1}-of-${first}` : ""}${i > last ? " after" : ""}`;
  });
  $(".col-group", col).textContent = first < 0 ? "" : PRIORITY_NAMES[first + 1];
  const empty = $(".col-empty", col);
  empty.hidden = first >= 0;
  if (!empty.hidden) {
    setHtml(empty, isNarrowed() ? '<p class="hint">Nothing here fits.</p>'
      : `<p>The queue is empty. Add a task, and Claude works on it while you are away.</p>
        <button class="btn small" type="button" data-new="queued">${icon("plus")}New task</button>`);
  }
}

// --- the columns on the phone: one at a time -------------------------------------------------

function renderColTabs(counts) {
  const now = memory.get("column", "queued");
  setHtml($("#col-tabs"), COLUMNS.map(([status, name]) => `<button type="button" data-key="tab-${status}" data-col-tab="${status}" class="is-${status}" aria-current="${status === now}"><i class="dot"></i>${name}<span class="count">${counts[status] || ""}</span></button>`).join(""));
}

function showColumn(status, smooth = true) {
  const board = $("#board");
  const col = $(`[data-col="${status}"]`, board);
  board.scrollTo({ left: col.offsetLeft - (board.clientWidth - col.offsetWidth) / 2, behavior: smooth ? gliding() : "instant" });
}

// A filter counts the tasks of all columns, but the phone shows one: when nothing in it
// fits, the first column with a task that does comes into sight.
function showFitting() {
  if (!isPhone() || !isNarrowed() || cardsOf(memory.get("column", "queued")).length) return;
  const fitting = COLUMNS.find(([status]) => cardsOf(status).length);
  if (fitting) showColumn(fitting[0]);
}

function markColumn(status) {
  memory.set("column", status);
  for (const tab of $$("[data-col-tab]")) {
    const now = tab.dataset.colTab === status;
    tab.setAttribute("aria-current", now);
    if (now) {
      const box = $("#col-tabs");
      box.scrollTo({ left: tab.offsetLeft - (box.clientWidth - tab.offsetWidth) / 2, behavior: gliding() });
    }
  }
}

function setupColumns() {
  const board = $("#board");
  $("#col-tabs").addEventListener("click", (e) => {
    const tab = e.target.closest("[data-col-tab]");
    if (tab) showColumn(tab.dataset.colTab);
  });
  let timer = null;
  board.addEventListener("scroll", () => {
    if (!isPhone()) return;
    clearTimeout(timer);
    timer = setTimeout(() => {
      const middle = board.scrollLeft + board.clientWidth / 2;
      const near = $$(".col", board).reduce((best, col) => {
        const off = Math.abs(col.offsetLeft + col.offsetWidth / 2 - middle);
        return off < best.off ? { off, status: col.dataset.col } : best;
      }, { off: Infinity });
      if (near.status && near.status !== memory.get("column", "queued")) markColumn(near.status);
    }, 80);
  });
  addEventListener("resize", () => { if (isPhone() && view === "board") showColumn(memory.get("column", "queued"), false); });
}

function enterBoard() {
  if (isPhone()) requestAnimationFrame(() => { showColumn(memory.get("column", "queued"), false); markColumn(memory.get("column", "queued")); });
}

// "6 queued" in the header.
function goToQueue() {
  showView("board");
  if (isPhone()) showColumn("queued");
  const card = $(".col-queued .card");
  if (card) card.focus();
}

// --- actions on a task ----------------------------------------------------------------------------

const pauseTask = (id) => act(taskAction(id, { action: "pause" }), "Pausing: the task goes on hold in a few seconds.");

// The service says what happened: the queue started, the task starts next to
// the running ones, or why not. When it may change the same files as a running
// task, nothing has happened yet, and I decide.
// A task on hold stays there until it goes on: the service queues it then.
async function runTaskNow(id, confirmed = []) {
  const result = await act(taskAction(id, { action: "run-now", confirmed }));
  if (!result) return null;
  if (!result.overlap) {
    toast(result.message);
    return result;
  }
  const choice = await askOverlap(result.task, result.overlap);
  if (choice === "now") return runTaskNow(id, [...confirmed, ...result.overlap.map((o) => o.task_id)]);
  if (choice) {
    // In this order: in the queue without it, the task could start at once.
    const held = taskById(id)?.status === "hold";
    const set = await act(api("PATCH", taskPath(id), { after_task: choice }), held ? "" : "It now starts after that task.");
    if (set && held) return act(taskAction(id, { action: "queue" }), "It now starts after that task.");
    return set;
  }
  return null;
}

// Ask whether to start `task` next to the running tasks in `overlap`:
// {with, task_id, files}, without files when they are not known. Gives "now",
// the id of the task to start after, or "" for Cancel.
function askOverlap(task, overlap) {
  const dialog = $("#overlap-dialog");
  const known = overlap.some((o) => o.files.length);
  $("#overlap-title").textContent = known ? "Start a task that changes the same files?" : "Start it without knowing its files?";
  const about = overlap.map((o) => {
    const name = `"${esc(after(o))}"`;
    if (!o.files.length) return `<p>${name} is running in the same repository. The board cannot tell whether the two change the same files.</p>`;
    const more = o.files.length - 5;
    return `<p>${name} is running and probably changes the same ${o.files.length === 1 ? "file" : "files"}:</p>
      <ul>${o.files.slice(0, 5).map((f) => `<li class="mono">${esc(f)}</li>`).join("")}${more > 0 ? `<li>and ${more} more</li>` : ""}</ul>`;
  });
  const one = overlap.length === 1;
  $("#overlap-body").innerHTML = `<p><strong>${esc(numbered(task.id, task.title))}</strong></p>${about.join("")}
    <p class="hint"><b>Start now</b>: each task works on its own branch, so nothing breaks, but merging both may give a conflict to resolve.</p>
    <p class="hint">${task.fixed
    ? "It cannot be set to start after another task any more, because it has run before."
    : `<b>${one ? "Start after it" : "Start after ..."}</b>: it waits until that task is done and starts from its branch.`}</p>`;
  $("#overlap-after").innerHTML = task.fixed ? "" : overlap.map((o) => `<button class="btn" value="${esc(o.task_id)}" type="submit">${one ? "Start after it" : `Start after ${esc(after(o))}`}</button>`).join("");
  dialog.returnValue = "";
  dialog.showModal();
  return new Promise((resolve) => {
    dialog.addEventListener("close", () => resolve(dialog.returnValue), { once: true });
  });
}

async function resumeTask(id) {
  const result = await act(taskAction(id, { action: "resume" }));
  if (!result) return null;
  const busy = state.runner.state !== "idle" && !result.started;
  toast(result.started ? "Resumed: at the top of its priority; the queue started."
    : busy ? "Back at the top of its priority: it starts when a running task makes room."
      : "Back at the top of its priority.");
  return result;
}

function siblings(task) {
  return state.tasks.filter((t) => t.status === task.status && t.priority === task.priority).sort((a, b) => a.position - b.position);
}

async function moveTask(id, how) {
  const task = taskById(id);
  if (!task) return null;
  if (["top", "resume", "queue", "retry", "redraft"].includes(how) && !(await mayStart([id]))) return null;
  if (how === "top") return act(taskAction(id, { action: "run-next" }), "Moved to the top of the queue, with High priority.");
  if (how === "pause") return pauseTask(id);
  if (how === "resume") return resumeTask(id);
  if (how === "hold") return act(taskAction(id, { action: "hold" }), "Put on hold.");
  if (how === "queue") return act(taskAction(id, { action: "queue" }), "Added to the queue.");
  if (how === "retry") return act(taskAction(id, { action: "retry" }), "Back in the queue.");
  if (how === "redraft") return act(taskAction(id, { action: "redraft" }), "Claude is writing the prompt again.");
  if (how === "write" || how === "answer") return doAction(id, how);
  const move = (priority, index) => act(api("POST", taskPath(id, "/move"), { status: "queued", priority, index }));
  const list = siblings(task);
  const index = list.findIndex((t) => t.id === id);
  // Over the next task that is shown, else nothing would seem to happen.
  if (how === "up") {
    const over = list.findLastIndex((t, i) => i < index && isShown(t));
    if (over >= 0) return move(task.priority, over);
    if (task.priority > 1) return move(task.priority - 1);
    toast("It is the first one already.");
  }
  if (how === "down") {
    const over = list.findIndex((t, i) => i > index && isShown(t));
    if (over >= 0) return move(task.priority, over);
    if (task.priority < 3) return move(task.priority + 1, 0);
    toast("It is the last one already.");
  }
  return null;
}

// --- dragging ----------------------------------------------------------------------------------------

let dragged = null; // the task whose card is dragged

// What dropping a card on a column does: {column: hint}.
function placesFor(task) {
  if (task.status === "running") return { hold: "Pause" };
  if (task.status === "hold" && (task.blocking || task.draft_error)) return { hold: "" };
  const places = { hold: task.status === "hold" ? "" : "Put on hold", queued: ["done", "attention"].includes(task.status) ? "Run again" : "" };
  if (["queued", "hold"].includes(task.status) && !task.waiting) places.running = "Run now";
  return places;
}

// Where a card dropped at this place goes: its list and the card that it goes before.
function dropPlace(e) {
  const col = e.target.closest && e.target.closest(".col.accepts");
  if (!col) return null;
  const status = col.dataset.col;
  if (status === "running" || dragged.status === "running") return { col, status };
  const distance = (el) => {
    const box = el.getBoundingClientRect();
    return Math.max(box.top - e.clientY, e.clientY - box.bottom, 0) + (box.height && e.clientX >= box.left && e.clientX <= box.right ? 0 : 1);
  };
  const lists = $$(".cards", col).filter((list) => list.offsetParent);
  const list = lists.reduce((best, l) => (distance(l.closest(".group") || l) < distance(best.closest(".group") || best) ? l : best));
  const cards = $$(".card", list).filter((c) => c.dataset.id !== dragged.id);
  const next = cards.find((c) => {
    const box = c.getBoundingClientRect();
    return e.clientY < box.top + box.height / 2;
  });
  return { col, status, list, next, last: cards[cards.length - 1] };
}

// The place among all tasks of the group, also those that a filter hides. In On hold
// the order is by priority first, and a card there keeps its own.
function dropBody({ status, list, next, last }) {
  const priority = status === "queued" ? Number(list.dataset.priority) : dragged.priority;
  const all = state.tasks.filter((t) => t.status === status && t.id !== dragged.id);
  const place = next ? all.findIndex((t) => t.id === next.dataset.id)
    : last ? all.findIndex((t) => t.id === last.dataset.id) + 1 : all.length;
  const before = place < 0 ? all : all.slice(0, place);
  return { status, priority, index: before.filter((t) => t.priority === priority).length };
}

function showDropLine(place) {
  $$(".col.over").forEach((c) => c.classList.toggle("over", Boolean(place) && c === place.col));
  if (place) place.col.classList.add("over");
  let line = $(".drop-line");
  if (!place || !place.list) {
    if (line) line.remove();
    return;
  }
  if (!line) line = element('<div class="drop-line"></div>');
  if (line.parentElement !== place.list) place.list.append(line);
  const top = place.next ? place.next.offsetTop - 5 : place.last ? place.last.offsetTop + place.last.offsetHeight + 3 : 2;
  line.style.top = `${top}px`;
}

async function dropped(task, place) {
  if (task.status === "running") return pauseTask(task.id);
  const now = place.status === "running";
  const body = now ? null : dropBody(place); // before a question: then nothing is dragged
  if ((now || (place.status === "queued" && task.status !== "queued")) && !(await mayStart([task.id]))) return null;
  return now ? runTaskNow(task.id) : act(api("POST", taskPath(task.id, "/move"), body));
}

function setupDragging() {
  const board = $("#board");
  board.addEventListener("dragstart", (e) => {
    const card = e.target.closest && e.target.closest(".card[draggable='true']");
    if (!card) return;
    const task = taskById(card.dataset.id);
    const places = placesFor(task);
    e.dataTransfer.effectAllowed = "move";
    e.dataTransfer.setData("text/plain", numbered(task.id, task.title));
    dragged = task;
    // The browser takes its picture of the card first.
    setTimeout(() => {
      if (!dragged) return;
      card.classList.add("dragging");
      board.classList.add("dragging");
      for (const col of $$(".col", board)) {
        const hint = places[col.dataset.col];
        col.classList.toggle("accepts", hint !== undefined);
        $(".col-head", col).dataset.hint = hint || "";
      }
    });
  });
  board.addEventListener("dragover", (e) => {
    if (!dragged) return;
    const place = dropPlace(e);
    if (place) e.preventDefault();
    showDropLine(place);
  });
  board.addEventListener("dragleave", (e) => { if (dragged && !board.contains(e.relatedTarget)) showDropLine(null); });
  board.addEventListener("drop", (e) => {
    const place = dragged && dropPlace(e);
    if (!place) return;
    e.preventDefault();
    const task = dragged;
    dropped(task, { ...place, ...(place.list && { list: place.list }) });
  });
  board.addEventListener("dragend", () => {
    dragged = null;
    showDropLine(null);
    board.classList.remove("dragging");
    $$(".card.dragging", board).forEach((c) => c.classList.remove("dragging"));
    $$(".col.accepts", board).forEach((c) => c.classList.remove("accepts"));
    renderBoard();
  });
}

// --- setting up ------------------------------------------------------------------------------------------

function setupBoard() {
  buildBoard();
  const board = $("#board");
  board.addEventListener("click", (e) => {
    const card = e.target.closest(".card");
    const move = e.target.closest("[data-move]");
    if (move) {
      moveTask(card.dataset.id, move.dataset.move);
    } else if (card) {
      const mark = e.target.closest("[data-tab]");
      openTask(card.dataset.id, mark ? mark.dataset.tab : "overview");
    } else if (e.target.closest("[data-more]")) {
      allDone = true;
      renderBoard();
    } else if (openTaskId && !e.target.closest("button")) {
      closeTask(); // a click on the empty board
    }
  });
  board.addEventListener("keydown", (e) => {
    if (!e.target.classList.contains("card")) return;
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      openTask(e.target.dataset.id);
      return;
    }
    const card = cardBeside(e.target, e.key);
    if (!card) return;
    e.preventDefault();
    card.focus();
  });
  byFinger.addEventListener("change", () => { if (state) VIEWS[view].render(); });
  setupColumns();
  setupDragging();
}

// The arrow keys go from card to card, and to the column beside.
function cardBeside(card, key) {
  if (!["ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight"].includes(key)) return null;
  const col = card.closest(".col");
  const cards = $$(".card", col);
  const at = cards.indexOf(card);
  if (key === "ArrowUp" || key === "ArrowDown") return cards[at + (key === "ArrowUp" ? -1 : 1)];
  const cols = $$("#board .col");
  const step = key === "ArrowLeft" ? -1 : 1;
  for (let i = cols.indexOf(col) + step; cols[i]; i += step) {
    const others = $$(".card", cols[i]);
    if (others.length) return others[Math.min(at, others.length - 1)];
  }
  return null;
}

VIEWS.board = { title: "Board", render: renderBoard, enter: enterBoard, setup: setupBoard, search: true };
