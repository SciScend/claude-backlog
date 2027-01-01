// The view Inbox: what waits for me, one item for each task at the left, its details
// and actions at the right (design section 3, "Inbox").
"use strict";

const NEED_ORDER = ["question", "failed", "windows", "draft", "decision"];
const NEED_TONES = { question: "amber", failed: "rose", windows: "amber", draft: "rose", decision: "amber" };

const inbox = {
  chosen: null, // the key of the item at the right
  at: 0, // its place, for the next one after an action
  detail: null, // the answer of /api/tasks/{id} for it
  settled: [], // the decisions settled lately
  activity: null, // what a failed task did last
  read: null, // the state for which the details were read
};

// The tasks that wait for me, in the order of the list.
function inboxOrder() {
  return state.tasks.filter((t) => t.needs && inProject(t))
    .sort((a, b) => NEED_ORDER.indexOf(a.needs) - NEED_ORDER.indexOf(b.needs) || a.priority - b.priority || b.updated_at - a.updated_at);
}

// All items: {key, id, group, tone, kind, title, text}. The group is a part of the
// key: a task that no longer waits is another item, so the next one gets chosen.
function inboxItems() {
  const waiting = inboxOrder().filter(matchesSearch).map((t) => ({
    key: `waiting/${t.id}`, id: t.id, task: t, group: "waiting", tone: NEED_TONES[t.needs], kind: NEED_NAMES[t.needs], title: t.title,
    text: t.needs === "question" ? openQuestions(t).filter((q) => q.blocking).map((q) => q.question)[0]
      : t.needs === "decision" ? t.decision : t.draft_error || capital(t.note || "it did not finish"),
  }));
  const later = state.tasks.filter((t) => !t.needs && ["queued", "hold"].includes(t.status) && openQuestions(t).length && inProject(t) && matchesSearch(t))
    .map((t) => ({ key: `later/${t.id}`, id: t.id, task: t, group: "later", tone: "plum", kind: plural(openQuestions(t).length, "question"), title: t.title, text: openQuestions(t)[0].question }));
  // What is left to merge: a stack is one item, that of its last task.
  const merge = state.tasks.filter((t) => !t.needs && isUnmerged(t) && inProject(t) && matchesSearch(t))
    .map((t) => ({ t, git: gitState(t), name: projectOf(t.project_dir).name, stack: stackOf(t) }))
    .sort((a, b) => TO_MERGE.indexOf(a.git.key) - TO_MERGE.indexOf(b.git.key) || a.name.localeCompare(b.name) || a.t.finished_at - b.t.finished_at)
    .map(({ t, git, stack }) => ({ key: `merge/${t.id}`, id: t.id, task: t, group: "merge", tone: git.key === "update" ? "amber" : git.key === "ready" ? "sage" : "", kind: git.text, title: t.title,
      text: `${plural(t.commits, "commit")} for ${t.base_branch || "the base branch"}${stack.length ? `, with the work of ${stack.map((o) => numberOf(o.id)).join(", ")}` : ""}` }));
  const words = search.toLowerCase().split(/\s+/).filter(Boolean);
  const settled = inbox.settled.filter((s) => (!project || s.project_dir === project)
      && fits(`${numberOf(s.task_id)} ${s.title} ${s.text} ${projectOf(s.project_dir).name}`.toLowerCase(), words))
    .map((s) => ({ key: `settled/${s.task_id}/${s.key}`, id: s.task_id, group: "settled", tone: "", kind: "Settled", title: s.title, text: s.text, settled: s }));
  return [...waiting, ...merge, ...later, ...settled];
}

const INBOX_GROUPS = { waiting: "", merge: "To merge", later: "Can also be answered", settled: "Recently settled" };

function inboxItemHtml(item) {
  const dir = item.task ? item.task.project_dir : item.settled.project_dir;
  const when_ = item.settled ? whenShort(item.settled.at) : "";
  return `<li><button type="button" class="item ${projectClass(dir)} in-${item.group}" data-item="${esc(item.key)}" data-key="item-${esc(item.key)}" aria-current="${item.key === inbox.chosen}">
    <span class="item-top"><i class="sq"></i><span class="truncate">${esc(projectOf(dir).name)}</span><span class="num">${esc(numberOf(item.id))}</span>${item.group === "settled" ? `<span class="item-when">${when_}</span>` : `<span class="tag${item.tone ? ` tone-${item.tone}` : ""}">${esc(item.kind)}</span>`}</span>
    <span class="item-title">${esc(item.title)}</span>
    <span class="item-text">${esc(item.text || "")}</span></button></li>`;
}

function renderInbox() {
  const root = $(".inbox-view");
  if (!$(".inbox-list", root)) {
    root.innerHTML = `<div class="inbox-list"><p class="inbox-none" hidden></p>${Object.entries(INBOX_GROUPS).map(([name, title]) => `<div class="inbox-group" data-inbox-group="${name}">${title ? `<h2>${title}</h2>` : ""}<ul></ul></div>`).join("")}</div>
      <div class="inbox-detail" id="inbox-detail" tabindex="-1"></div>`;
  }
  readInbox();
  const items = inboxItems();
  chooseNext(items);
  for (const name of Object.keys(INBOX_GROUPS)) {
    const group = $(`[data-inbox-group="${name}"]`, root);
    const own = items.filter((i) => i.group === name);
    group.hidden = !own.length;
    setChildren($("ul", group), own.map((i) => [i.key, inboxItemHtml(i)]));
  }
  const none = $(".inbox-none", root);
  none.hidden = items.some((i) => i.group === "waiting");
  if (!none.hidden) none.textContent = isNarrowed() ? "Nothing that waits for you fits." : "Nothing waits for you.";
  root.classList.toggle("none", !items.length);
  drawInboxDetail(items);
}

// Keeps the chosen item; when it is gone (it was solved), the one that took its place. One
// that I am answering stays at the right all the same.
function chooseNext(items) {
  const at = items.findIndex((i) => i.key === inbox.chosen);
  if (at >= 0) {
    inbox.at = at;
    return;
  }
  if (UNSAVED.inbox.what()) return;
  const waiting = items.filter((i) => i.group !== "settled");
  const next = waiting[Math.min(inbox.at, waiting.length - 1)] || null;
  inbox.chosen = next && next.key;
  inbox.detail = null;
  inbox.activity = null;
  if (next) readInboxDetail(next.id);
}

async function chooseItem(key, move) {
  if (key !== inbox.chosen || !inbox.detail) {
    if (!(await mayGoOn(["inbox"]))) return;
    inbox.chosen = key;
    inbox.detail = null;
    inbox.activity = null;
    renderInbox();
    const item = inboxItems().find((i) => i.key === key);
    if (item) readInboxDetail(item.id);
  }
  $("#inbox-detail").scrollTop = 0;
  if (move && isPhone()) $("#inbox-detail").scrollIntoView({ block: "start" });
}

// The details are read again with each new state, not with each drawing.
async function readInbox() {
  if (inbox.read === state) return;
  inbox.read = state;
  try {
    const { settled } = await api("GET", "/api/settled");
    if (JSON.stringify(settled) !== JSON.stringify(inbox.settled)) {
      inbox.settled = settled;
      if (view === "inbox") renderInbox();
    }
  } catch (err) { /* the next state tries again */ }
  const item = inboxItems().find((i) => i.key === inbox.chosen);
  if (item) readInboxDetail(item.id);
}

async function readInboxDetail(id) {
  const key = inbox.chosen;
  try {
    const found = await api("GET", taskPath(id));
    if (key !== inbox.chosen) return;
    inbox.detail = found;
    if (["failed", "windows"].includes(found.task.needs) && !inbox.activity) {
      inbox.activity = new Activity(id);
      const { activity } = inbox;
      activity.update().then(() => { if (inbox.activity === activity && view === "inbox") drawInboxDetail(inboxItems()); }).catch(() => {});
    }
  } catch (err) {
    return; // it was deleted meanwhile; the next state says so
  }
  if (view === "inbox") drawInboxDetail(inboxItems());
}

// --- the details -----------------------------------------------------------------------------

function drawInboxDetail(items) {
  const box = $("#inbox-detail");
  const item = items.find((i) => i.key === inbox.chosen);
  if (!item && UNSAVED.inbox.what()) return;
  if (!item) {
    setChildren(box, [["empty", items.length || isNarrowed()
      ? `<div class="empty">${icon("inbox")}<h2>${isNarrowed() ? "Nothing here fits" : "All clear"}</h2><p>${isNarrowed() ? "Nothing that waits for you fits the search or the project." : "Nothing waits for you. The tasks go on without you."}</p>${isNarrowed() ? '<button class="btn" type="button" data-show-all>Show all</button>' : ""}</div>`
      : `<div class="empty">${icon("inbox")}<h2>All clear</h2><p>Questions about a task, tasks that did not finish and decisions they leave for you come here. Nothing waits now, and nothing here ever stops the other tasks.</p></div>`]]);
    return;
  }
  const { detail: found } = inbox;
  const dir = item.task ? item.task.project_dir : item.settled.project_dir;
  const head = `<header class="inbox-head ${projectClass(dir)}"><div class="inbox-head-line"><button type="button" class="btn small ghost inbox-back" data-inbox-back>${icon("up")}Back to the list</button><span class="tag${item.tone ? ` tone-${item.tone}` : ""}">${esc(item.kind)}</span>${projectMark(dir)}<span class="num mono">${esc(numberOf(item.id))}</span>
      <button type="button" class="btn small" data-key="inbox-open" data-action="open">${icon("open")}Open task</button></div>
    <h2>${esc(item.title)}</h2></header>`;
  if (!found || found.task.id !== item.id) {
    setChildren(box, [["head", head], ["loading", '<p class="hint loading">Loading...</p>']]);
    return;
  }
  drawWithAnswers(box, [["head", head], ...sections(item.settled ? settledParts(item.settled) : item.group === "merge" ? mergeParts(item.task, found) : inboxParts(item.task, found))]);
}

UNSAVED.inbox = {
  id: () => inbox.detail && inbox.detail.task.id,
  what: () => (inbox.detail && answersTyped($("#inbox-detail")) ? `An answer in the Inbox, to "${inbox.detail.task.title}", is not saved.` : ""),
  drop() {
    dropAnswers($("#inbox-detail"));
    if (view === "inbox") renderInbox();
  },
  save: () => saveAnswers(inbox.detail.task, $("#inbox-detail .questions"), false),
};

const inboxButton = (name, label, css = "") => `<button type="button" class="btn${css}" data-key="inbox-${name}" data-action="${name}">${icon(ACTION_ICONS[name])}${esc(label)}</button>`;

function inboxParts(task, found) {
  const own = found.task;
  const buttons = (...list) => `<div class="actions start">${list.filter(Boolean).join("")}</div>`;
  if (task.needs === "decision") {
    const { merge } = found;
    const [, open] = decisionsParts(found);
    const report = found.summary_html ? `<details><summary>The whole report</summary><div class="summary">${found.summary_html}</div></details>` : "";
    return [
      open || ["open", ""],
      ["hint", `<p class="hint">The task is done; these questions stop nothing. Mark them as settled once you have dealt with them.</p>${buttons(
        merge && merge.ok && inboxButton("merge", `Merge into ${merge.base}`, " primary"), inboxButton("retry-note", "Run again with a note"))}`],
      ["report", report],
    ];
  }
  if (task.needs === "failed" || task.needs === "windows") {
    const limit = limitReached(found);
    const last = inbox.activity ? activityRows(inbox.activity, 6) : [];
    return [
      ["why", `<p class="line tone-${NEED_TONES[task.needs]}">${icon(task.needs === "failed" ? "cross" : "clock")}<span>${esc(capital(own.note || "it did not finish"))}</span></p>
        ${limit && limit.usage ? `<p class="hint">Its branch and its notes are kept: when it runs again it goes on from there, with a new count of windows.</p>` : '<p class="hint">Its branch and its notes are kept: when it runs again it goes on from there.</p>'}
        ${buttons(inboxButton("retry", "Run again", " primary"), inboxButton("retry-note", "Run again with a note"), inboxButton("archive", removalLabel("archive", task)))}`],
      ["report", found.summary_html ? `<h3>What the task reports</h3><div class="summary">${found.summary_html}</div>` : ""],
      ["last", last.length ? `<div class="part-head"><h3>What it did last</h3><button type="button" class="link" data-key="inbox-log" data-inbox-tab="log">Open the log</button></div><ol class="activity boxed">${last.map(([, html]) => html).join("")}</ol>` : ""],
      ["steps", stepsHtml(found)],
      ["state", own.status === "attention" && found.state_md ? `<details><summary>Progress notes of the task (STATE.md)</summary><pre class="text">${esc(found.state_md)}</pre></details>` : ""],
    ];
  }
  const description = own.description ? `<h3>Your description</h3><pre class="text">${esc(own.description)}</pre>` : "";
  if (task.needs === "draft") {
    return [
      ["why", `<p class="line tone-rose">${icon("alert")}<span>Claude could not write the prompt: ${esc(own.draft_error || "")}</span></p>
        ${buttons(inboxButton("redraft", "Retry the draft", " primary"), inboxButton("write", "Write it myself"), inboxButton("archive", removalLabel("archive", task)))}`],
      ["description", description],
    ];
  }
  if (askedNow(own).length) {
    return [["questions", questionsHtml(own)], ["steps", stepsHtml(found)],
      ["state", found.state_md ? `<details><summary>Progress notes of the task (STATE.md)</summary><pre class="text">${esc(found.state_md)}</pre></details>` : ""]];
  }
  return [["questions", questionsHtml(own)], ["description", description], ["prompt", promptHtml(own).replaceAll("data-open-tab", "data-inbox-tab")]];
}

// A task to merge: what merging it does, the button for it, and the report.
function mergeParts(task, found) {
  const { merge } = found;
  const key = (gitState(task) || {}).key;
  const [follower] = task.followers || [];
  return [
    ["why", `${gitStateHtml(task)}${stackHtml(task)}${mergeHintHtml(merge)}
      ${key === "update" && follower ? `<p class="hint">"${esc(numbered(follower.task_id, follower.with))}" builds on this branch; merge that one once it is done.</p>` : ""}
      <div class="actions start">${merge && merge.ok ? inboxButton("merge", `Merge into ${merge.base}`, " primary") : ""}${key === "update" && !follower ? inboxButton("resolve", "Update with Claude", " primary") : ""}${inboxButton("changes", "See the changes")}</div>`],
    ["report", found.summary_html ? `<h3>What the task reports</h3><div class="summary">${found.summary_html}</div>` : ""],
  ];
}

function settledParts(item) {
  return [["text", `<p>${esc(item.text)}</p><p class="hint">Settled ${esc(when(item.at))}. It leaves this list two weeks after that; the task keeps it in its tab Decisions.</p>
    <div class="actions start"><button type="button" class="btn" data-key="unsettle" data-unsettle="${esc(item.key)}">${icon("retry")}Open again</button></div>`]];
}

// --- setting up ----------------------------------------------------------------------------------

async function openFirstItem() {
  const [first] = inboxOrder();
  if (!first || !(await mayGoOn(["inbox"]))) return;
  inbox.chosen = `waiting/${first.id}`;
  inbox.detail = null;
  inbox.activity = null;
  if (view === "inbox") {
    renderInbox();
    readInboxDetail(first.id);
  } else {
    inbox.read = null;
    showView("inbox");
  }
}

function setupInbox() {
  const root = $(".inbox-view");
  root.addEventListener("click", async (e) => {
    const button = e.target.closest("[data-item]");
    if (button) return void chooseItem(button.dataset.item, true);
    if (e.target.closest("[data-inbox-back]")) return void root.scrollTo({ top: 0 });
    if (inbox.detail && questionsClick(e, inbox.detail.task)) return undefined;
    const item = inboxItems().find((i) => i.key === inbox.chosen) || (inbox.detail && { id: inbox.detail.task.id });
    if (!item) return undefined;
    const settle = e.target.closest("[data-settle]");
    if (settle) return void settleDecision(item.id, settle);
    const again = e.target.closest("[data-unsettle]");
    if (again) {
      again.disabled = true;
      const opened = await act(taskAction(item.id, { action: "settle", key: again.dataset.unsettle, settled: false }), "Open again.");
      return opened ? void chooseItem(`waiting/${item.id}`) : undefined;
    }
    const tab = e.target.closest("[data-inbox-tab]");
    if (tab) return void openTask(item.id, tab.dataset.inboxTab);
    const other = e.target.closest("[data-other]");
    if (other) return void openTask(other.dataset.other);
    const action = e.target.closest("[data-action]");
    if (action) return void doAction(item.id, action.dataset.action);
    const usage = e.target.closest("[data-open-tab]");
    if (usage) openTask(item.id, usage.dataset.openTab);
    return undefined;
  });
  root.addEventListener("input", (e) => { if (e.target.matches("[data-q]")) markChosen(root); });
  root.addEventListener("keydown", async (e) => {
    const button = e.target.closest("[data-item]");
    const step = { ArrowDown: 1, ArrowUp: -1 }[e.key];
    if (button && step) {
      const all = $$("[data-item]", root);
      const next = all[all.indexOf(button) + step];
      if (!next) return;
      e.preventDefault();
      const key = next.dataset.item;
      await chooseItem(key, false);
      if (inbox.chosen === key) $(`[data-item="${CSS.escape(key)}"]`, root).focus();
    } else if (e.key === "Enter" && e.target.matches("[data-q]") && inbox.detail) {
      e.preventDefault();
      saveAnswers(inbox.detail.task, e.target.closest(".questions"), false);
    }
  });
}

VIEWS.inbox = { title: "Inbox", render: renderInbox, setup: setupInbox, search: true };
