// claude-backlog board. Plain JavaScript, no build step: classic scripts that
// share their names, loaded in the order of index.html. This one has what the
// others use: the state, requests, texts, icons, drawing and messages.
"use strict";

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

let state = null; // the last answer of /api/state
let view = "board";
let search = "";
let filter = "all";
let project = null; // the chosen project's folder, or null for all

// The views, filled by their scripts: {title, render, enter, leave, search, strip}.
const VIEWS = {};

// What this browser remembers. Private windows may refuse it.
const memory = {
  get(key, fallback = null) {
    try { return JSON.parse(localStorage.getItem(`backlog.${key}`)) ?? fallback; } catch (err) { return fallback; }
  },
  set(key, value) {
    try {
      if (value == null) localStorage.removeItem(`backlog.${key}`);
      else localStorage.setItem(`backlog.${key}`, JSON.stringify(value));
    } catch (err) { /* private mode */ }
  },
};

// How a scroll that a script starts goes: at once when the system asks for less motion.
const gliding = () => (matchMedia("(prefers-reduced-motion: reduce)").matches ? "instant" : "smooth");

const isPhone = () => matchMedia("(max-width: 860px)").matches;

// --- texts ------------------------------------------------------------------

function esc(text) {
  return String(text ?? "").replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  })[c]);
}

function plural(n, word) {
  return `${n} ${word}${n === 1 ? "" : "s"}`;
}

const capital = (text) => text.replace(/^./, (c) => c.toUpperCase());
const lower = (text) => text.replace(/^./, (c) => c.toLowerCase());
// With one full stop at the end, so that another sentence can follow.
const sentence = (text) => text.replace(/[.\s]*$/, ".");

// The number of a task: the last part of its id, the one that the command line
// and the names of the branches show too.
function numberOf(id) {
  const number = /-(\d+)$/.exec(id || "");
  return number ? number[1] : "";
}

function numbered(id, title) {
  const number = numberOf(id);
  return number ? `${number}. ${title}` : title;
}

function duration(seconds) {
  seconds = Math.max(0, Math.floor(seconds));
  const h = Math.floor(seconds / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  const s = seconds % 60;
  if (h) return `${h}h ${String(m).padStart(2, "0")}m`;
  if (m) return `${m}m ${String(s).padStart(2, "0")}s`;
  return `${s}s`;
}

// Without the seconds, for what does not count up: "2h 05m", "12m", "40s".
function roughly(seconds) {
  const text = duration(seconds);
  return /^\d+m /.test(text) ? text.split(" ")[0] : text;
}

// Time left until a reset: "1d 20h", "2h 05m", "53m".
function left(seconds) {
  const min = Math.max(0, Math.ceil(seconds / 60));
  const h = Math.floor(min / 60);
  if (h >= 24) return `${Math.floor(h / 24)}d ${String(h % 24).padStart(2, "0")}h`;
  return h ? `${h}h ${String(min % 60).padStart(2, "0")}m` : `${min}m`;
}

function clockTime(ts, seconds = false) {
  return new Date(ts * 1000).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit", ...(seconds && { second: "2-digit" }), hourCycle: "h23" });
}

function when(ts) {
  if (!ts) return "";
  const d = new Date(ts * 1000);
  if (d.toDateString() === new Date().toDateString()) return clockTime(ts);
  return `${d.toLocaleDateString("en-GB", { weekday: "short", day: "numeric", month: "short" })} ${clockTime(ts)}`;
}

// Shorter, for a card and a table: the time today, else the day.
function whenShort(ts) {
  if (!ts) return "";
  const d = new Date(ts * 1000);
  const now = new Date();
  if (d.toDateString() === now.toDateString()) return clockTime(ts);
  return d.toLocaleDateString("en-GB", { day: "numeric", month: "short", ...(d.getFullYear() !== now.getFullYear() && { year: "numeric" }) });
}

function nowSeconds() {
  // The server's clock, so durations agree with what it records.
  return state ? state.now + (Date.now() - state.receivedAt) / 1000 : Date.now() / 1000;
}

// Percentages. One that comes from splitting the usage between the user and the
// tasks is an estimate: a "~" goes before it (design section 3, "The menu").
const pct1 = (v) => `${Math.round(Number(v) * 10) / 10}%`;
const pct0 = (v) => `${Math.round(Number(v))}%`;

// "~4% of 25%": what a task used is an estimate (design section 4), its
// budget is exact.
function ofBudget(task, used) {
  return `${used == null ? "-" : `~${pct1(used)}`} of ${pct1(task.budget ?? state.settings.budget)}`;
}

function money(value) {
  if (value == null) return "-";
  if (value >= 1000) return `$${Math.round(value).toLocaleString("en-US")}`;
  return `$${value.toFixed(2)}`;
}

// --- icons ------------------------------------------------------------------

// Lines on a grid of 16 by 16.
const ICONS = {
  bolt: "M9 1.8 3.4 9h4L6.9 14.2 12.6 7h-4z",
  board: "M2.5 2.5h4.2v4.2H2.5zM9.3 2.5h4.2v4.2H9.3zM2.5 9.3h4.2v4.2H2.5zM9.3 9.3h4.2v4.2H9.3z",
  list: "M6 4h7.5M6 8h7.5M6 12h7.5M2.8 4h.01M2.8 8h.01M2.8 12h.01",
  inbox: "M2 9.2 3.8 3.5h8.4L14 9.2v3.3H2zM2 9.2h3.4l1 1.8h3.2l1-1.8H14",
  terminal: "M3 4.5 6.5 8 3 11.5M8 12h5",
  chart: "M3 13.5V9M8 13.5v-11M13 13.5V6",
  sliders: "M2.5 5h5M11 5h2.5M2.5 11H5M8.5 11h5M9.2 3.2v3.6M6.8 9.2v3.6",
  menu: "M2.5 4.5h11M2.5 8h11M2.5 11.5h11",
  close: "M4 4l8 8M12 4l-8 8",
  search: "M11.2 7.1a4.1 4.1 0 1 1-8.2 0 4.1 4.1 0 0 1 8.2 0zM10.1 10.1l3.4 3.4",
  plus: "M8 3v10M3 8h10",
  minus: "M3 8h10",
  play: "M5 3.4 12 8l-7 4.6z",
  stop: "M4 4h8v8H4z",
  pause: "M5.8 3.5v9M10.2 3.5v9",
  "down-small": "M4.5 6.2 8 9.8l3.5-3.6",
  tick: "M3.5 8.5l3 3 6-7",
  "tick-circle": "M14 8A6 6 0 1 1 2 8a6 6 0 0 1 12 0zM5.4 8.2l1.8 1.8 3.4-3.8",
  alert: "M8 2.4 14.3 13H1.7zM8 6.6v3M8 11.3h.01",
  cross: "M14 8A6 6 0 1 1 2 8a6 6 0 0 1 12 0zM6 6l4 4M10 6l-4 4",
  question: "M14 8A6 6 0 1 1 2 8a6 6 0 0 1 12 0zM6.3 6.4a1.75 1.75 0 1 1 2.5 1.6c-.5.3-.8.6-.8 1.2M8 11.2h.01",
  clock: "M14 8A6 6 0 1 1 2 8a6 6 0 0 1 12 0zM8 4.6V8l2.3 1.5",
  lock: "M3.8 7.2h8.4v6H3.8zM5.4 7.2V5.1a2.6 2.6 0 0 1 5.2 0v2.1",
  branch: "M4.5 5.6v4.8M6 4a1.5 1.5 0 1 1-3 0 1.5 1.5 0 0 1 3 0zM6 12a1.5 1.5 0 1 1-3 0 1.5 1.5 0 0 1 3 0zM13 5.2a1.5 1.5 0 1 1-3 0 1.5 1.5 0 0 1 3 0zM11.5 6.7c0 2-1.3 2.7-3.2 3L6 10.6",
  folder: "M2 4h4l1.4 1.6H14v6.9H2z",
  sun: "M10.8 8a2.8 2.8 0 1 1-5.6 0 2.8 2.8 0 0 1 5.6 0zM8 1.8v1.4M8 12.8v1.4M1.8 8h1.4M12.8 8h1.4M3.6 3.6l1 1M11.4 11.4l1 1M12.4 3.6l-1 1M4.6 11.4l-1 1",
  moon: "M13.4 9.6A5.6 5.6 0 1 1 6.4 2.6a4.6 4.6 0 0 0 7 7z",
  top: "M3 3h10M8 13V6.5M4.5 10 8 6.5l3.5 3.5",
  up: "M8 13V3.5M4 7.5l4-4 4 4",
  down: "M8 3v9.5M4 8.5l4 4 4-4",
  retry: "M12.8 8.2A4.8 4.8 0 1 1 11.4 4.7M12.3 2.4v2.8H9.4",
  merge: "M4.5 5.6v4.8M6 4a1.5 1.5 0 1 1-3 0 1.5 1.5 0 0 1 3 0zM6 12a1.5 1.5 0 1 1-3 0 1.5 1.5 0 0 1 3 0zM13.2 9.6a1.5 1.5 0 1 1-3 0 1.5 1.5 0 0 1 3 0zM4.7 5.8c.6 2.4 2.7 3.6 5.4 3.7",
  trash: "M3 4.5h10M6.2 4.5V2.8h3.6v1.7M4.4 4.5l.6 8.7h6l.6-8.7M6.8 7v3.7M9.2 7v3.7",
  archive: "M2.2 3.2h11.6v3H2.2zM3.4 6.2v6.6h9.2V6.2M6.4 9h3.2",
  copy: "M6 6h7v7H6zM10 6V3H3v7h3",
  pencil: "M3 13l.7-2.9L11 2.8l2.2 2.2-7.3 7.3zM9.6 4.2l2.2 2.2",
  spark: "M8 2l1.3 4.7L14 8l-4.7 1.3L8 14l-1.3-4.7L2 8l4.7-1.3z",
  layers: "M8 2.4 14 5.4 8 8.4 2 5.4zM2.6 8.2 8 10.9l5.4-2.7M2.6 10.9 8 13.6l5.4-2.7",
  note: "M3 2.8h10v7.4L10.2 13H3zM5.4 5.8h5.2M5.4 8.4h3",
  open: "M9.5 3H13v3.5M13 3 7.8 8.2M7 4H3.2v8.8H12V9",
  more: "M3.5 8h.01M8 8h.01M12.5 8h.01",
  sort: "M5 3v10M2.8 10.8 5 13l2.2-2.2M11 13V3M8.8 5.2 11 3l2.2 2.2",
  keyboard: "M1.8 4h12.4v8H1.8zM4.4 6.6h.01M7 6.6h.01M9.4 6.6h.01M11.8 6.6h.01M5 9.4h6",
};

function icon(name, label = "") {
  return `<svg class="icon" viewBox="0 0 16 16" ${label ? `role="img" aria-label="${esc(label)}"` : 'aria-hidden="true"'}><path d="${ICONS[name]}"/></svg>`;
}

// The icons that index.html only names.
function placeIcons(root = document) {
  for (const el of $$("[data-icon]", root)) {
    el.insertAdjacentHTML("afterbegin", icon(el.dataset.icon));
    if (el.tagName === "SPAN" && el.className === "") el.replaceWith(...el.childNodes);
    else el.removeAttribute("data-icon");
  }
}

// --- requests ----------------------------------------------------------------

async function api(method, path, body) {
  const options = { method, headers: {} };
  if (body !== undefined) {
    options.headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(body);
  }
  let response, data;
  try {
    response = await fetch(path, options);
    const type = response.headers.get("content-type") || "";
    data = type.includes("json") ? await response.json() : await response.text();
  } catch (err) {
    if (!(err instanceof TypeError)) throw err;
    // The browser's own words are "Failed to fetch".
    throw Object.assign(new Error("The service does not answer. Is it running?"), { unanswered: true });
  }
  if (!response.ok) {
    const error = new Error((data && data.error) || data || `HTTP ${response.status}`);
    error.status = response.status; // none when no answer came
    error.unsaved = data && data.unsaved; // work that would be lost, see removeTask
    throw error;
  }
  return data;
}

const taskPath = (id, rest = "") => `/api/tasks/${encodeURIComponent(id)}${rest}`;
const taskAction = (id, body) => api("POST", taskPath(id, "/action"), body);

// Waits for a change, says what happened, and draws the board again. Null when it
// did not work.
async function act(promise, done) {
  try {
    const result = await promise;
    if (done) toast(done);
    await refresh();
    return result;
  } catch (err) {
    toast(err.message, { error: true });
    return null;
  }
}

function toast(message, { error = false } = {}) {
  const box = $("#toasts");
  // Above an open dialog, which is over everything else on the page.
  const dialog = $("dialog[open]");
  (dialog || document.body).append(box);
  const el = document.createElement("div");
  el.className = `toast${error ? " error" : ""}`;
  el.innerHTML = `${icon(error ? "cross" : "tick-circle")}<span>${esc(message)}</span>`;
  box.append(el);
  while (box.children.length > 3) box.firstElementChild.remove();
  setTimeout(() => el.remove(), Math.max(error ? 7000 : 3500, message.length * 65));
}

async function copyText(text, what = "Copied") {
  try {
    await navigator.clipboard.writeText(text);
    toast(`${what}.`);
  } catch (err) {
    toast("Copying did not work; select the text instead.", { error: true });
  }
}

// --- drawing -----------------------------------------------------------------

function element(html) {
  const template = document.createElement("template");
  template.innerHTML = html;
  return template.content.firstElementChild;
}

// Runs `draw`, and gives the focus back to the element with the same data-key
// when its own one was replaced, with the caret where it was.
function keepFocus(root, draw) {
  const active = document.activeElement;
  const caret = active && [active.selectionStart, active.selectionEnd]; // not in every kind of field
  const inside = active && active !== document.body && root.contains(active);
  const key = inside && (active.closest("[data-key]") || {}).dataset;
  const card = inside && active.closest("[data-id]");
  draw();
  const now = document.activeElement;
  if (!inside || (now && now !== document.body)) return;
  const scope = (card && $(`[data-id="${CSS.escape(card.dataset.id)}"]`, root)) || root;
  // An element that was only moved has lost the focus too.
  const again = active.isConnected ? active : (key && $(`[data-key="${CSS.escape(key.key)}"]`, scope)) || (scope !== root && scope);
  if (!again) return;
  again.focus({ preventScroll: true });
  if (caret[0] != null && again.selectionStart != null) again.setSelectionRange(...caret);
}

// Sets the content of a box when it is another one than the last time.
function setHtml(box, html) {
  if (box.drawn === html || menuHolds(box)) return false;
  keepFocus(box, () => {
    box.innerHTML = html;
    dressSelects(box);
  });
  box.drawn = html;
  return true;
}

// Makes the children of a box those of `items`, [[id, html], ...]: only what
// changed is replaced, so what I click, select or scroll stays. "then" does what else is
// a part of the drawing.
function setChildren(box, items, then = () => {}) {
  keepFocus(box, () => {
    const ids = new Set(items.map(([id]) => id));
    // First, so that what stays need not be moved.
    for (const el of Array.from(box.children)) if (!ids.has(el.dataset.child)) el.remove();
    const old = new Map(Array.from(box.children, (el) => [el.dataset.child, el]));
    let next = box.firstElementChild;
    for (const [id, html] of items) {
      let el = old.get(id);
      old.delete(id);
      if (!el || el.drawn !== html) {
        const fresh = element(html);
        fresh.dataset.child = id;
        fresh.drawn = html;
        if (el) {
          if (next === el) next = fresh;
          el.replaceWith(fresh);
        }
        el = fresh;
      }
      if (el === next) next = next.nextElementSibling;
      else box.insertBefore(el, next);
    }
    then();
  });
}

// --- questions in a dialog -----------------------------------------------------

let dialogNumber = 0;

// Opens a dialog that a script makes. A screen reader calls it by its heading.
function askDialog(html) {
  const dialog = element(html);
  const heading = $("h2", dialog);
  heading.id = `dialog-heading-${++dialogNumber}`;
  dialog.setAttribute("aria-labelledby", heading.id);
  document.body.append(dialog);
  dialog.showModal();
  return dialog;
}

// Takes a dialog that a script made off the page, but not the messages, which may be in it.
function dropDialog(dialog) {
  if (dialog.contains($("#toasts"))) document.body.append($("#toasts"));
  dialog.remove();
}

// Asks before something that cannot be undone or that others notice. Gives
// whether I agreed.
// "careful": the keyboard is on Cancel, so that a second Enter does not agree.
// "save": the name of a third choice, which has the keyboard; it gives "save".
function confirmIt({ title, text, ok, danger = false, careful = false, save = "" }) {
  const dialog = askDialog(`<dialog class="ask"><form method="dialog">
    <h2>${esc(title)}</h2><p>${esc(text)}</p>
    <div class="actions"><button class="btn ghost" value="" type="submit"${careful ? " autofocus" : ""}>Cancel</button>
      <button class="btn ${danger ? "danger" : "primary"}" value="ok" type="submit"${careful || save ? "" : " autofocus"}>${esc(ok)}</button>
      ${save ? `<button class="btn primary" value="save" type="submit" autofocus>${esc(save)}</button>` : ""}</div>
  </form></dialog>`);
  return new Promise((resolve) => {
    dialog.addEventListener("close", () => {
      resolve(dialog.returnValue === "save" ? "save" : dialog.returnValue === "ok");
      dropDialog(dialog);
    }, { once: true });
  });
}

// --- what is not saved ---------------------------------------------------------

// The one list of what I typed or changed and did not save or send, by the place where
// it is; the scripts of the places fill it. what(): a sentence about it, or "" for
// nothing. drop(): forgets it. save(): saves it, and gives whether that worked; a place
// without it can only be left.
const UNSAVED = {};

const unsavedIn = (places) => places.map((name) => UNSAVED[name]).filter((place) => place && place.what());

// Asks before what is not saved in these places is dropped; true when I may go on.
// "toSave": something is about to start that should have it, so Save is a choice too.
async function mayGoOn(places, toSave = false) {
  const left = unsavedIn(places);
  if (!left.length) return true;
  const choice = await confirmIt({
    title: toSave ? "Save the changes first?" : "Discard the changes?",
    text: left.map((place) => place.what()).join(" "),
    ok: "Discard", danger: true, save: toSave ? "Save" : "",
  });
  if (!choice) return false;
  for (const place of left) {
    if (choice !== "save") place.drop();
    else if (!(await place.save())) return false;
  }
  return true;
}

// The places that can have something unsaved of these tasks.
const placesOf = (ids) => ["task", "inbox"].filter((name) => UNSAVED[name] && ids.includes(UNSAVED[name].id()));

// Nothing starts while a change of it is not saved: this comes before a task goes to the
// queue or runs, and before the queue does. "except": the place whose own button it was.
const mayStart = (ids, except = "") => mayGoOn(placesOf(ids).filter((name) => name !== except), true);
const mayStartQueue = () => mayGoOn([...placesOf(state.tasks.filter((t) => t.status === "queued").map((t) => t.id)), "settings"], true);

// Closing or reloading the page drops everything.
addEventListener("beforeunload", (e) => { if (unsavedIn(Object.keys(UNSAVED)).length) e.preventDefault(); });

// --- the tasks -----------------------------------------------------------------

const AGENT_NAMES = { claude: "Claude", codex: "Codex", either: "Either" };
const DECISION_NAMES = { auto: "Decide itself", ask: "Stop and ask me" };
const PRIORITY_NAMES = { 1: "High", 2: "Normal", 3: "Low" };
const STATUS_NAMES = {
  drafting: "Writing the prompt", hold: "On hold", queued: "In the queue", running: "Running",
  attention: "Needs attention", done: "Done", archived: "Archived",
};
const STATUS_TONES = { drafting: "plum", running: "brand", attention: "amber", done: "sage" };
const NEED_NAMES = { question: "Question", failed: "Failed", windows: "Windows used up", draft: "Draft failed", decision: "Decision" };

const taskById = (id) => state.tasks.find((t) => t.id === id);
// The questions with which the task itself stopped, while some have no answer:
// [question, its number]. Those of the draft are not among them.
function askedNow(task) {
  const asked = (task.questions || []).map((q, i) => [q, i]).filter(([q]) => q.asked);
  const open = asked.find(([q]) => !q.answer);
  return open ? asked.filter(([q]) => q.asked === open[0].asked) : [];
}

// The questions that still wait for me: neither answered nor accepted with their assumption.
const openQuestions = (task) => (task.questions || []).filter((q) => !q.answer && !q.accepted);

const liveOf = (id) => ((state && state.runner.tasks) || []).find((r) => r.task_id === id);
const isActive = (t) => ["queued", "running", "hold", "drafting"].includes(t.status);
const agentOf = (t) => t.agent || state.settings.default_agent || "claude";

// The agent that does the next attempt of a task of `agent` ("" is the setting):
// for "either" the one it uses now.
function agentNow(agent, current) {
  const usual = state.settings.default_agent;
  return [agent || usual, current, usual].find((a) => a === "claude" || a === "codex") || "claude";
}

const projectOf = (dir) => state.projects.find((p) => p.dir === dir)
  || { dir, name: baseName(dir), color: null, open: 0, tasks: 0 };

// The classes that give an element the color of a project.
function projectClass(dir) {
  const { color } = projectOf(dir);
  return color == null ? "p" : `p p${color}${color >= 7 ? " striped" : ""}`;
}

function projectMark(dir) {
  const { name } = projectOf(dir);
  return `<span class="project-mark ${projectClass(dir)}" title="${esc(dir)}"><i class="sq"></i><span class="truncate">${esc(name)}</span></span>`;
}

function priorityBars(priority) {
  const name = PRIORITY_NAMES[priority];
  return `<span class="prio ${name.toLowerCase()}" role="img" aria-label="${name} priority" title="${name} priority"><i></i><i></i><i></i></span>`;
}

function statusTag(task) {
  const tone = STATUS_TONES[task.status];
  return `<span class="tag${tone ? ` tone-${tone}` : ""}"><i class="dot"></i>${STATUS_NAMES[task.status]}</span>`;
}

// The path of a folder's name and of the folder above it.
function baseName(path) {
  return path.replace(/\/+$/, "").split("/").pop() || "/";
}

function parentPath(path) {
  const trimmed = path.replace(/\/+$/, "");
  return trimmed.slice(0, trimmed.lastIndexOf("/")) || "/";
}

// The column a card shows in: a drafting task shows where it will go.
function column(task) {
  return task.status === "drafting" ? task.draft_target || "queued" : task.status;
}

// The running tasks that the queue makes a queued task wait for.
function heldBy(task) {
  return (task.status === "queued" && !task.waiting && (state.runner.held || {})[task.id]) || [];
}

// What a task that starts after another one waits for.
const waitsFor = (t) => `waits for ${numbered(t.after_task, t.after_title)}${t.waits_in_vain ? ", which was archived before it was done" : ""}`;
const isBlocked = (t) => Boolean(t.waiting || heldBy(t).length || (t.status === "hold" && t.blocking));

// Finished work that is still only on its own branch, not even in that of another task.
// A deleted branch cannot be merged any more.
// What became of the work of a done task, in one state: {key, text}. The first that is
// true (design section 6, "From done to merged"). null: there is no branch to speak of.
function gitState(t) {
  if (t.status !== "done") return null;
  if (t.merged) return { key: "merged", text: `Merged into ${t.merged_into || t.base_branch || "the base branch"}` };
  if (!t.branch || t.branch_deleted) return null;
  if (!t.commits) return { key: "none", text: "No commits" };
  if (t.included_in) return { key: "included", text: `Included in ${numberOf(t.included_in.task_id) || t.included_in.with}` };
  if ((t.conflicts || []).some((c) => !c.task_id)) return { key: "update", text: "Needs update" };
  if (t.unchecked) return { key: "unknown", text: "Not merged" };
  return { key: "ready", text: "Ready to merge" };
}
const TO_MERGE = ["ready", "update", "unknown"];
const isUnmerged = (t) => TO_MERGE.includes((gitState(t) || {}).key);
// The tasks whose work comes along when this one is merged, in the order they ended.
const stackOf = (t) => state.tasks.filter((o) => o.included_in && o.included_in.task_id === t.id).sort((a, b) => a.finished_at - b.finished_at);

const FILTERS = {
  all: ["All", () => true],
  active: ["Active", (t) => ["drafting", "queued", "running"].includes(t.status)],
  needs: ["Needs you", (t) => Boolean(t.needs)],
  blocked: ["Blocked", isBlocked],
  unmerged: ["Not merged", isUnmerged],
  done: ["Done", (t) => t.status === "done"],
  archived: ["Archived", (t) => t.status === "archived"],
};

function matchesSearch(task) {
  const words = search.toLowerCase().split(/\s+/).filter(Boolean);
  if (!words.length) return true;
  const text = [numberOf(task.id), task.id, task.title, projectOf(task.project_dir).name, task.branch, task.model,
    task.last_model, agentOf(task), task.note].join("\n").toLowerCase();
  // A word that is only a number means the task with it.
  return words.every((w) => (/^#?\d+$/.test(w) ? numberOf(task.id).startsWith(w.replace("#", "")) || task.title.toLowerCase().includes(w) : text.includes(w)));
}

const inProject = (task) => !project || task.project_dir === project;
const isShown = (task, name = filter) => inProject(task) && FILTERS[name][1](task) && matchesSearch(task);
const isNarrowed = () => Boolean(search.trim() || project || filter !== "all");

// The time worked, of all attempts or of the one that runs, without the waits: it
// stands still while nightshift waits.
function workedNow(id) {
  const live = liveOf(id);
  if (!live || !live.started_at) return null;
  if (live.worked == null) return nowSeconds() - live.started_at;
  return live.worked + (live.waiting ? 0 : Math.max(0, nowSeconds() - live.worked_at));
}

// A place for the time worked, which showTimes fills every second. `plus`: the
// seconds of the earlier attempts.
function workedPlace(id, plus = 0) {
  return `<span data-worked="${esc(id)}" data-plus="${plus}"></span>`;
}

function showTimes(root = document) {
  for (const el of $$("[data-worked]", root)) {
    const worked = workedNow(el.dataset.worked);
    if (worked != null) el.textContent = duration(worked + Number(el.dataset.plus));
  }
  for (const el of $$("[data-until]", root)) {
    const rest = Number(el.dataset.until) - nowSeconds();
    el.textContent = rest > 0 ? `goes on in ${left(rest)}` : "about to go on";
  }
}

// The working time of all attempts of a task; with a running one it counts.
function workedText(task) {
  if (task.status === "running" && liveOf(task.id)) return workedPlace(task.id, task.worked_before || 0);
  return task.worked == null ? "" : roughly(task.worked);
}

// What all attempts of a task cost, with the last figure of the running one.
function costOf(task) {
  const live = task.status === "running" && liveOf(task.id);
  if (live && live.cost != null) return (task.cost_before || 0) + live.cost;
  return task.cost;
}

// Splits what a card says of a running task into its earlier attempts and the one
// that runs: that part goes on between two readings of the state (GET /api/live).
function splitRunning(data) {
  for (const live of data.runner.tasks || []) {
    const task = data.tasks.find((t) => t.id === live.task_id);
    if (!task) continue;
    task.worked_before = Math.max(0, (task.worked || 0) - (live.worked || 0));
    task.cost_before = Math.max(0, (task.cost || 0) - (live.cost || 0));
  }
}

const API_PRICES = "What the task cost at the prices of the API. It is not a bill.";

function costTitle(task) {
  const parts = [API_PRICES];
  if (task.cost_missing) parts.push(`${plural(task.cost_missing, "attempt")} with an unknown cost ${task.cost_missing === 1 ? "is" : "are"} not in it.`);
  if (!task.cost_exact) parts.push("A part of it is an estimate from the tokens.");
  return parts.join(" ");
}

function costText(task) {
  const cost = costOf(task);
  return cost == null ? "" : `<span class="cost" title="${esc(costTitle(task))}">${money(cost)}</span>`;
}

// --- texts about limits -----------------------------------------------------------

const WAIT_REASONS = { weekly: "for the weekly reset", "5-hour": "for the 5-hour reset", "window-limit": "the rest of the 5 hours is kept for you", "usage-endpoint": "until the usage can be read again", reserve: "the rest of the week is kept for you now" };

// nightshift sleeping out a limit: "Waiting until Tue 1 Dec 08:00, for the weekly reset".
function waitText(wait) {
  if (!wait) return "";
  const reason = WAIT_REASONS[wait.reason] || "";
  if (wait.until <= nowSeconds()) return `Waiting ${reason}`.trim();
  return `Waiting until ${when(wait.until)}${reason ? `, ${reason}` : ""}`;
}

// Which limit a queued task waits for, and when it tries again.
function restText(task) {
  if (task.status !== "queued") return "";
  if (task.rest_until && task.rest_until > nowSeconds()) return `Weekly budget or model limit reached; tries again ${when(task.rest_until)}`;
  // The second form is from before 2026-12-23, in notes that are kept.
  if (/^(the week is used up|weekly ceiling reached)/.test(task.note || "")) {
    return `The week is used up; goes on after the reset with Run now${state.settings.away_enabled ? ", or when you are away" : ""}`;
  }
  return "";
}

function draftRetryText(task) {
  // A usage limit stopped the draft: the service tries again after the reset.
  return `Claude writes it again by itself at ${when(task.draft_retry_at)}.`;
}

// --- the steps of a task --------------------------------------------------------------

// The current step of a list: the first open one, or -1 when all are done.
const currentStepOf = (steps) => steps.findIndex((s) => !s.done);

// How far a running task is: a segment for each step, and "3 of 6".
function stepsBar(steps) {
  if (!steps) return "";
  const now = currentStepOf(steps);
  const at = now < 0 ? steps.length : now + 1;
  const name = now < 0 ? "" : steps[now].name;
  const label = now < 0 ? `All ${at} steps are done` : `Step ${at} of ${steps.length}${name ? `: ${name}` : ""}`;
  const segments = steps.map((s, i) => `<i${s.done ? ' class="done"' : i === now ? ' class="now"' : ""}></i>`);
  return `<div class="steps" title="${esc(label)}"><span class="steps-bar" role="img" aria-label="${esc(label)}">${segments.join("")}</span><span aria-hidden="true">${at} of ${steps.length}</span></div>`;
}

// The pulses count from when the page was opened, not from this drawing of it, so
// they do not jump.
function steadyPulses(root) {
  for (const el of $$(".steps-bar .now, .dot.pulse", root)) for (const pulse of el.getAnimations()) pulse.startTime = 0;
}

// --- actions of a session -----------------------------------------------------------------

const isChange = (tool) => ["Edit", "Write", "MultiEdit", "NotebookEdit"].includes(tool);

// "mcp__docs__find" is the tool "find" of the server "docs".
function toolName(tool) {
  const mcp = /^mcp__(.+?)__(.+)$/.exec(tool);
  return mcp ? `${mcp[1]}: ${mcp[2]}` : tool;
}
