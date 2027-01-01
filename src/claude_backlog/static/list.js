// The view List: all tasks in a table that can be sorted, with actions for several at
// once (design section 3, "List").
"use strict";

const STATUS_ORDER = ["running", "attention", "drafting", "queued", "hold", "done", "archived"];

// The columns: [key, name, the value to sort by, whether the first click goes down].
const LIST_COLUMNS = [
  ["number", "No.", (t) => Number(numberOf(t.id)) || 0, true],
  ["title", "Task", (t) => t.title.toLowerCase()],
  ["project", "Project", (t) => projectOf(t.project_dir).name.toLowerCase()],
  ["status", "State", (t) => STATUS_ORDER.indexOf(t.status) * 1e6 + (t.status === "queued" ? state.tasks.indexOf(t) : 0)],
  ["priority", "Priority", (t) => t.priority],
  ["agent", "Agent", (t) => agentLine(t).toLowerCase()],
  ["steps", "Steps", (t) => { const live = liveOf(t.id); return live && live.steps ? live.steps.filter((s) => s.done).length / live.steps.length : -1; }, true],
  ["cost", "Cost", (t) => costOf(t) ?? -1, true],
  ["changed", "Changed", (t) => t.updated_at, true],
];

const list = {
  sort: memory.get("list-sort") || { by: "status", down: false },
  chosen: new Set(),
  last: null, // the row whose box was clicked last, for Shift
  archived: null, // read when the filter Archived is chosen
  read: null, // the state for which they were read: with every new one again
};

const allListed = () => (filter === "archived" ? list.archived || [] : state.tasks);

function listRows() {
  const by = LIST_COLUMNS.find(([key]) => key === list.sort.by) || LIST_COLUMNS[3];
  const value = by[2];
  const sign = list.sort.down ? -1 : 1;
  return allListed().filter((t) => isShown(t)).sort((a, b) => {
    const [x, y] = [value(a), value(b)];
    return (x < y ? -sign : x > y ? sign : 0) || b.updated_at - a.updated_at;
  });
}

// The next step of a task, as one button: [action, label, icon].
function nextStep(task) {
  if (task.needs === "question") return ["answer", "Answer", "question"];
  if (task.needs === "decision") return ["decide", "Decide", "question"];
  if (task.status === "hold" && task.draft_error) return ["redraft", "Retry draft", "retry"];
  if (task.status === "hold" && task.paused) return ["resume", "Resume", "play"];
  if (task.status === "hold") return ["queue", "Queue it", "layers"];
  if (task.status === "queued" && !task.waiting && !restText(task)) return ["run-now", "Run now", "play"];
  if (task.status === "running") return ["pause", "Pause", "pause"];
  if (["attention", "archived"].includes(task.status)) return ["retry", "Run again", "retry"];
  if (canMerge(task)) return ["merge", "Merge", "merge"];
  return ["open", "Open", "open"];
}

// Whether a merge is worth offering; the service has the last word.
const canMerge = (t) => (gitState(t) || {}).key === "ready";

function rowHtml(task) {
  const live = task.status === "running" && liveOf(task.id);
  const [action, label, name] = nextStep(task);
  const steps = live && live.steps ? stepsBar(live.steps) : "";
  const isNew = task.new && ["done", "attention"].includes(task.status) ? '<span class="new">new</span>' : "";
  const pausing = live && live.pausing;
  return `<tr data-id="${esc(task.id)}" tabindex="0" aria-label="${esc(numbered(task.id, task.title))}">
    <td class="c-box"><input type="checkbox" data-key="box" aria-label="Select ${esc(numbered(task.id, task.title))}"></td>
    <td class="c-number mono">${esc(numberOf(task.id))}</td>
    <td class="c-title"><span class="row-title" title="${esc(task.title)}">${esc(task.title)}</span>${isNew}<span class="row-branch mono">${esc(task.branch || (task.in_git ? "" : "no branch"))}</span></td>
    <td class="c-project">${projectMark(task.project_dir)}</td>
    <td class="c-status">${statusTag(task)}</td>
    <td class="c-priority">${priorityBars(task.priority)}</td>
    <td class="c-agent mono">${esc(agentLine(task))}</td>
    <td class="c-steps">${steps}</td>
    <td class="c-cost mono">${costText(task)}</td>
    <td class="c-changed" title="${esc(when(task.updated_at))}">${whenShort(task.updated_at)}</td>
    <td class="c-next"><button type="button" class="btn small${task.needs ? " primary" : ""}" data-key="next" data-next="${action}"${pausing ? " disabled" : ""}>${icon(name)}${pausing ? "Pausing..." : label}</button></td>
  </tr>`;
}

function renderList() {
  const view_ = $(".list-view");
  if (!$(".list-table", view_)) {
    view_.innerHTML = `<div class="bulk" id="bulk" hidden></div>
      <div class="list-sort"><label for="list-sort">Sort by</label><select id="list-sort">${LIST_COLUMNS.map(([key, name]) => `<option value="${key}">${name}</option>`).join("")}</select>
        <button type="button" class="btn small icon-only" id="list-turn" aria-label="The other way round" title="The other way round">${icon("sort")}</button></div>
      <div class="list-tools" hidden><button type="button" class="btn small" id="list-clean" data-key="clean"></button></div>
      <table class="list-table"><thead><tr><th class="c-box"><input type="checkbox" id="list-all" aria-label="Select all shown tasks"></th>
        ${LIST_COLUMNS.map(([key, name]) => `<th class="c-${key}" data-sort="${key}"><button type="button">${name}<span class="sort-mark"></span></button></th>`).join("")}<th class="c-next"><span class="visually-hidden">Next step</span></th></tr></thead><tbody></tbody></table>
      <div class="list-empty" hidden></div>`;
    dressSelects(view_);
  }
  if (list.read !== state) {
    if (filter === "archived") readArchived();
    else list.archived = null;
  }
  const merged = withMergedWorktree().length;
  $(".list-tools", view_).hidden = !merged;
  setHtml($("#list-clean"), `${icon("trash")}Remove merged worktrees <span class="n">${merged}</span>`);
  const rows = listRows();
  const ids = new Set(rows.map((t) => t.id));
  for (const id of list.chosen) if (!ids.has(id)) list.chosen.delete(id); // only what is seen is chosen
  setChildren($("tbody", view_), rows.map((t) => [t.id, rowHtml(t)]));
  for (const row of $$("tbody tr", view_)) {
    const chosen = list.chosen.has(row.dataset.id);
    row.classList.toggle("chosen", chosen);
    $("input", row).checked = chosen;
    row.classList.toggle("open", row.dataset.id === openTaskId);
  }
  for (const th of $$("[data-sort]", view_)) {
    const now = th.dataset.sort === list.sort.by;
    if (now) th.setAttribute("aria-sort", list.sort.down ? "descending" : "ascending");
    else th.removeAttribute("aria-sort");
  }
  $("#list-sort").value = list.sort.by;
  const all = $("#list-all");
  all.checked = rows.length > 0 && list.chosen.size === rows.length;
  all.indeterminate = list.chosen.size > 0 && list.chosen.size < rows.length;
  $("table", view_).hidden = !rows.length;
  $(".list-sort", view_).hidden = !rows.length;
  const empty = $(".list-empty", view_);
  empty.hidden = rows.length > 0;
  if (!rows.length) {
    setHtml(empty, filter === "archived" && !list.archived ? '<p class="hint loading">Reading the archived tasks...</p>'
      : isNarrowed() ? nothingFoundHtml()
        : `<div class="empty">${icon("list")}<h2>No tasks yet</h2><p>Add the first one, and Claude works on it while you are away.</p><button class="btn primary" type="button" data-new="queued">${icon("plus")}New task</button></div>`);
  }
  renderBulk(rows);
  steadyPulses(view_);
}

// Until the answer comes the rows from before stay.
async function readArchived() {
  const mine = list.read = state;
  try {
    const { tasks } = await api("GET", "/api/archived");
    if (list.read !== mine) return; // a later request has the fresher answer
    list.archived = tasks;
  } catch (err) {
    if (list.read !== mine) return;
    list.archived = list.archived || [];
    toast(err.message, { error: true });
  }
  if (view === "list" && filter === "archived") renderList();
}

// --- several at once --------------------------------------------------------------------------

// The actions for the chosen tasks: [action, label, icon, for which tasks].
const BULK = [
  ["run", "Run", "play", (t) => (t.status === "queued" && !t.waiting) || (t.status === "hold" && !t.blocking && !t.draft_error)],
  ["queue", "Queue", "layers", (t) => ["done", "attention", "archived"].includes(t.status) || (t.status === "hold" && !t.blocking && !t.draft_error)],
  ["hold", "Hold", "pause", (t) => ["queued", "running"].includes(t.status)],
  ["archive", "Archive", "archive", (t) => !["running", "archived", "drafting"].includes(t.status)],
  ["delete", "Delete", "trash", (t) => t.status !== "running"],
];
const canRank = (t) => !["running", "done", "archived"].includes(t.status);

function renderBulk(rows) {
  const chosen = rows.filter((t) => list.chosen.has(t.id));
  const bar = $("#bulk");
  bar.hidden = !chosen.length;
  if (!chosen.length) return;
  const count = (n) => (n === chosen.length ? "" : ` <span class="n">${n}</span>`);
  const buttons = BULK.map(([name, label, mark, test]) => [name, label, mark, chosen.filter(test).length]).filter(([, , , n]) => n)
    .map(([name, label, mark, n]) => [name, name === "archive" && chosen.some((t) => t.has_worktree) ? "Archive and remove worktrees" : label, mark, n])
    .map(([name, label, mark, n]) => `<button type="button" class="btn small${name === "run" ? " good" : name === "delete" ? " danger" : ""}" data-key="bulk-${name}" data-bulk="${name}">${icon(mark)}${label}${count(n)}</button>`);
  const ranked = chosen.filter(canRank).length;
  const priority = ranked ? `<select data-key="bulk-priority" data-bulk-priority aria-label="Priority of the selected tasks"><option value="" disabled selected>Priority${ranked === chosen.length ? "" : ` (${ranked})`}</option>${Object.entries(PRIORITY_NAMES).map(([v, l]) => `<option value="${v}">${l}</option>`).join("")}</select>` : "";
  setHtml(bar, `<strong>${chosen.length} selected</strong>${buttons.slice(0, -2).join("")}${priority}${buttons.slice(-2).join("")}<button type="button" class="btn small ghost" data-key="bulk-clear" data-bulk="clear">Clear</button>`);
}

// Does one thing with each task, one after the other, and says what did not work.
// What failed stays selected. "removing": the name of an action that removes the
// worktrees. Those with work that no branch has are asked about in one question, and
// ``work`` gets what I agreed to lose (see removeTask).
async function withEach(tasks, work, done, removing = null) {
  const failed = [], unsaved = [];
  let good = 0;
  const one = async (task, discard) => {
    try {
      await work(task, discard);
      list.chosen.delete(task.id);
      good += 1;
    } catch (err) {
      if (removing && err.unsaved && discard === undefined) unsaved.push([task, err.unsaved]);
      else failed.push(`${numbered(task.id, task.title)}: ${err.message}`);
    }
  };
  for (const task of tasks) await one(task);
  if (unsaved.length && await losingWork(removing, unsaved.length,
    unsaved.map(([task, text]) => `${numbered(task.id, task.title)}\n${text}`).join("\n\n"))) {
    for (const [task, text] of unsaved) await one(task, text);
  }
  if (good) toast(done(plural(good, "task")));
  if (failed.length) toast(`Not done for ${failed.slice(0, 3).join("; ")}${failed.length > 3 ? `; and ${failed.length - 3} more` : ""}`, { error: true });
  await refresh();
}

async function bulk(name) {
  const chosen = listRows().filter((t) => list.chosen.has(t.id));
  if (name === "clear") {
    list.chosen.clear();
    renderList();
    return;
  }
  const tasks = chosen.filter(BULK.find(([key]) => key === name)[3]);
  if (["run", "queue"].includes(name) && !(await mayStart(tasks.map((t) => t.id)))) return;
  if (name === "archive" && !(await mayArchive(tasks))) return;
  const action = (task, body) => taskAction(task.id, body);
  if (name === "run") {
    // Each goes to the top, so the last one goes first.
    await withEach([...tasks].reverse(), async (t) => {
      if (t.status === "hold") await action(t, { action: "queue" });
      await action(t, { action: "run-next" });
    }, (n) => `${n} at the top of the queue, with High priority.`);
    if (state.runner.state === "idle") await startQueue();
  }
  if (name === "queue") await withEach(tasks, (t) => action(t, { action: t.paused ? "resume" : "queue" }), (n) => `${n} added to the queue.`);
  if (name === "hold") await withEach(tasks, (t) => action(t, { action: t.status === "running" ? "pause" : "hold" }), (n) => `${n} put on hold.`);
  if (name === "archive") await withEach(tasks, (t, discard) => action(t, { action: "archive", discard }), (n) => `${n} archived. ${tasks.some((t) => t.has_worktree) ? "Their worktrees are removed; the" : "The"} branches stay.`, "archive");
  if (name === "delete") {
    const agreed = await confirmIt({
      title: `Delete ${plural(tasks.length, "task")}?`,
      text: `${tasks.slice(0, 6).map((t) => numbered(t.id, t.title)).join("\n")}${tasks.length > 6 ? `\nand ${tasks.length - 6} more` : ""}\n\n${DELETE_TEXT}`,
      ok: `Delete ${plural(tasks.length, "task")}`, danger: true,
    });
    if (agreed) await withEach(tasks, (t, discard) => action(t, { action: "delete", discard }), (n) => `${n} deleted.`, "delete");
  }
}

// --- the worktrees of merged tasks --------------------------------------------------------------

// A quick count; the service checks each worktree only when the dialog opens.
const withMergedWorktree = () => state.tasks.filter((t) => t.status === "done" && t.merged && t.has_worktree && inProject(t));

const fileSize = (bytes) => (bytes >= 1e9 ? `${(bytes / 1e9).toFixed(1)} GB` : `${Math.round(bytes / 1e6)} MB`);

// The tasks under the name of their project.
const byProject = (tasks, html) => [...new Set(tasks.map((t) => t.project_dir))].map((dir) =>
  `<div class="clean-group">${projectMark(dir)}${tasks.filter((t) => t.project_dir === dir).map(html).join("")}</div>`).join("");

const cleanName = (t) => `<span class="clean-name">${esc(numbered(t.id, t.title))}</span>`;
const stayedHtml = (t, why) => `<div class="clean-kept">${cleanName(t)}<p>${esc(capital(sentence(why)))}</p></div>`;

function worktreesHtml(found) {
  const going = found.filter((t) => !t.keep), kept = found.filter((t) => t.keep);
  const goes = (t) => `<label><input type="checkbox" value="${esc(t.id)}" checked>${cleanName(t)}<span class="mono">${fileSize(t.size)}</span></label>`;
  return `${going.length ? byProject(going, goes) : "<p>There is nothing to remove.</p>"}
    ${kept.length ? `<details${going.length ? "" : " open"}><summary>${plural(kept.length, "worktree")} kept</summary>${byProject(kept, (t) => stayedHtml(t, t.keep))}</details>` : ""}`;
}

// Shows what goes and what stays, and removes only after I agree. The service checks
// each worktree again right before it removes it.
async function removeMergedWorktrees() {
  const chosen = project;
  const dialog = askDialog(`<dialog class="ask clean"><form method="dialog">
    <h2>Remove merged worktrees${chosen ? ` of ${esc(projectOf(chosen).name)}` : ""}</h2>
    <p>Only the working folders go. The tasks stay, with their branches, commits, logs and reports.</p>
    <div class="clean-list" tabindex="-1" aria-live="polite"><p class="hint loading">Checking the worktrees...</p></div>
    <div class="actions"><button class="btn ghost" value="" type="submit" autofocus>Close</button>
      <button class="btn danger" value="ok" type="submit" id="clean-go" hidden></button></div>
  </form></dialog>`);
  const box = $(".clean-list", dialog), go = $("#clean-go", dialog);
  let found = [], stopped = false;
  dialog.addEventListener("close", () => { stopped = true; dropDialog(dialog); }, { once: true });
  const picked = () => $$("input:checked", box).map((input) => found.find((t) => t.id === input.value));
  const count = () => {
    const tasks = picked();
    go.hidden = !$("input", box);
    go.disabled = !tasks.length;
    go.textContent = `Remove ${plural(tasks.length, "worktree")} (${fileSize(tasks.reduce((sum, t) => sum + t.size, 0))})`;
  };
  box.addEventListener("change", count);
  go.addEventListener("click", async (e) => {
    e.preventDefault();
    const tasks = picked(), failed = [], why = new Map();
    let good = 0, freed = 0;
    go.disabled = true;
    for (const input of $$("input", box)) input.disabled = true;
    for (const task of tasks) {
      if (stopped) break;
      go.textContent = `Removing ${good + failed.length + 1} of ${tasks.length}...`;
      try {
        freed += (await taskAction(task.id, { action: "remove-worktree" })).freed;
        good += 1;
      } catch (err) {
        failed.push(task);
        why.set(task, err.message);
      }
    }
    if (good) toast(`${plural(good, "worktree")} removed, ${fileSize(freed)} freed.`);
    if (failed.length && !stopped) {
      go.hidden = true;
      box.innerHTML = `<p>${plural(failed.length, "worktree")} not removed:</p>${byProject(failed, (t) => stayedHtml(t, why.get(t)))}`;
    } else if (failed.length) toast(`${plural(failed.length, "worktree")} not removed.`, { error: true });
    else if (!stopped) dialog.close();
    await refresh();
  });
  try {
    found = (await api("GET", "/api/worktrees")).tasks.filter((t) => !chosen || t.project_dir === chosen);
    box.innerHTML = worktreesHtml(found);
    count();
  } catch (err) {
    box.innerHTML = `<p>${esc(err.message)}</p>`;
  }
}

// --- setting up ------------------------------------------------------------------------------------

function sortList(by) {
  const [, , , down] = LIST_COLUMNS.find(([key]) => key === by);
  list.sort = list.sort.by === by ? { by, down: !list.sort.down } : { by, down: Boolean(down) };
  memory.set("list-sort", list.sort);
  renderList();
}

function chooseRow(row, on, range) {
  const rows = $$(".list-table tbody tr");
  const from = range && list.last ? rows.findIndex((r) => r.dataset.id === list.last) : -1;
  const at = rows.indexOf(row);
  const some = from < 0 ? [row] : rows.slice(Math.min(from, at), Math.max(from, at) + 1);
  for (const r of some) {
    if (on) list.chosen.add(r.dataset.id);
    else list.chosen.delete(r.dataset.id);
  }
  list.last = row.dataset.id;
  renderList();
}

function setupList() {
  const root = $(".list-view");
  root.addEventListener("click", (e) => {
    const sort = e.target.closest("[data-sort] button");
    if (sort) return void sortList(sort.parentElement.dataset.sort);
    if (e.target.closest("#list-turn")) return void sortList(list.sort.by);
    if (e.target.closest("#list-clean")) return void removeMergedWorktrees();
    const many = e.target.closest("[data-bulk]");
    if (many) return void bulk(many.dataset.bulk);
    const row = e.target.closest("tbody tr");
    if (!row) return undefined;
    const next = e.target.closest("[data-next]");
    if (next) return void doAction(row.dataset.id, next.dataset.next);
    if (e.target.closest(".c-box")) {
      // The whole cell is the box: a small one is hard to hit.
      const box = $("input", row);
      chooseRow(row, e.target === box ? box.checked : !box.checked, e.shiftKey);
      return undefined;
    }
    return void openTask(row.dataset.id);
  });
  root.addEventListener("change", (e) => {
    if (e.target.id === "list-all") {
      list.chosen = new Set(e.target.checked ? listRows().map((t) => t.id) : []);
      renderList();
    }
    if (e.target.id === "list-sort") {
      const by = LIST_COLUMNS.find(([key]) => key === e.target.value);
      list.sort = { by: by[0], down: Boolean(by[3]) };
      memory.set("list-sort", list.sort);
      renderList();
    }
    if (e.target.matches("[data-bulk-priority]") && e.target.value) {
      const priority = Number(e.target.value);
      e.target.value = ""; // what I chose is an action
      withEach(listRows().filter((t) => list.chosen.has(t.id) && canRank(t)), (t) => api("PATCH", taskPath(t.id), { priority }),
        (n) => `${n} set to ${PRIORITY_NAMES[priority]} priority.`);
    }
  });
  root.addEventListener("keydown", (e) => {
    const row = e.target.closest("tbody tr");
    if (!row || e.target !== row) return;
    if (e.key === "Enter") openTask(row.dataset.id);
    else if (e.key === " ") chooseRow(row, !list.chosen.has(row.dataset.id), e.shiftKey);
    else if (e.key === "ArrowDown" && row.nextElementSibling) row.nextElementSibling.focus();
    else if (e.key === "ArrowUp" && row.previousElementSibling) row.previousElementSibling.focus();
    else return;
    e.preventDefault();
  });
}

function leaveList() {
  list.chosen.clear();
  list.archived = list.read = null;
  return true;
}

VIEWS.list = { title: "List", render: renderList, setup: setupList, leave: leaveList, search: true };
