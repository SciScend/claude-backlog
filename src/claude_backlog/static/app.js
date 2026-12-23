// claude-backlog board. Plain JavaScript, no build step.
"use strict";

window.addEventListener("error", (e) => {
  const line = document.getElementById("status-line");
  if (line) line.textContent = `The board hit an error: ${e.message}`;
});

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

let state = null;
let openTaskId = null;
let openTab = "overview";
let detail = null;
let logState = { run: null, offset: 0, text: "" };
const tailCache = {}; // task id -> the last lines of its log
const waitCache = {}; // task id -> what nightshift is waiting for, or null
const workedCache = {}; // task id -> {worked, at}: seconds worked, without the waits, at server time "at"

// --- helpers ----------------------------------------------------------------

// "53. Title": the number is the last part of the id, the one the command
// line and the branch names show too.
function numbered(id, title) {
  const number = /-(\d+)$/.exec(id || "");
  return number ? `${number[1]}. ${title}` : title;
}

function esc(text) {
  return String(text ?? "").replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  })[c]);
}

async function api(method, path, body) {
  const options = { method, headers: {} };
  if (body !== undefined) {
    options.headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(body);
  }
  const response = await fetch(path, options);
  const type = response.headers.get("content-type") || "";
  const data = type.includes("json") ? await response.json() : await response.text();
  if (!response.ok) {
    throw new Error((data && data.error) || data || `HTTP ${response.status}`);
  }
  return data;
}

function toast(message, ms = 3500) {
  const el = $("#toast");
  el.textContent = message;
  el.hidden = false;
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => { el.hidden = true; }, ms);
}

async function act(promise, done) {
  try {
    const result = await promise;
    if (done) toast(done);
    await refresh();
    return result;
  } catch (err) {
    toast(err.message);
    return null;
  }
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

function clock(seconds) {
  seconds = Math.max(0, Math.floor(seconds));
  const h = Math.floor(seconds / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  const s = seconds % 60;
  return `${h}:${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
}

// Time left until a reset, as the Claude Code statusline shows it: "1d20h", "2h05m", "53m".
function left(seconds) {
  const min = Math.max(0, Math.ceil(seconds / 60));
  const h = Math.floor(min / 60);
  if (h >= 24) return `${Math.floor(h / 24)}d${String(h % 24).padStart(2, "0")}h`;
  return h ? `${h}h${String(min % 60).padStart(2, "0")}m` : `${min}m`;
}

// Time left for the header's bars: "3d 20h", "1h 33m", "12m".
function leftLong(seconds) {
  return left(seconds).replace(/([dh])(?=\d)/, "$1 ");
}

function when(ts) {
  if (!ts) return "";
  const d = new Date(ts * 1000);
  const today = new Date();
  const time = d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  if (d.toDateString() === today.toDateString()) return time;
  return `${d.toLocaleDateString([], { weekday: "short", day: "numeric", month: "short" })} ${time}`;
}

function draftRetryText(task) {
  // A usage limit stopped the draft: the service tries again after the reset.
  return `Claude writes it again by itself at ${when(task.draft_retry_at)}.`;
}

function nowSeconds() {
  // The server's clock, so durations agree with what it records.
  return state ? state.now + (Date.now() - state.receivedAt) / 1000 : Date.now() / 1000;
}

// --- rendering --------------------------------------------------------------

function render() {
  renderHeader();
  renderBoard();
  if (openTaskId) renderPanel();
}

// Percentages. One that comes from splitting the usage between the user and the
// tasks is an estimate: a "~" goes before it (design section 3, "Header").
const pct1 = (v) => `${Math.round(Number(v) * 10) / 10}%`;

// A percentage for the header and the overview: whole points.
const pct0 = (v) => `${Math.round(Number(v))}%`;

// --- usage: the two bars and "keep for me" (design section 3, "Header") ------

const isActive = (t) => ["queued", "running", "hold", "drafting"].includes(t.status);

// When "keep for me" leaves less than this many points of the week, the tasks
// get almost nothing until the user's share shrinks.
const LITTLE_ROOM = 10;

const littleRoom = (reserve) => 100 - Number(reserve) < LITTLE_ROOM;

// The ceiling the user moved with the mark and has not saved yet, by the name
// of the setting, and the drag that is going on.
const proposed = {};
let drag = null; // {key, x, width, from, before}

// The marks that are handles: their settings, and how a value is read out.
const MARKS = { window_limit: "in 5 hours" };

// One bar: the window's usage, from where it is alarming, and the reset.
function renderBar(name, pct, resets, limit, hover) {
  const row = $(`.meter-row[data-bar="${name}"]`);
  const known = pct != null;
  $(".meter-pct", row).textContent = known ? pct0(pct) : "-";
  const fill = $(".meter-fill", row);
  fill.style.width = known ? `${Math.min(100, pct)}%` : "0";
  fill.classList.toggle("over", known && limit != null && pct >= limit);
  $(".meter-reset", row).textContent = known && resets ? `resets in ${leftLong(resets - nowSeconds())}` : "";
  row.title = hover;
}

// The handle of the common ceiling `key`, with its value while it is dragged.
function renderHandle(key, hover) {
  const mark = $(`[data-mark="${key}"]`);
  const value = proposed[key] ?? state.settings[key];
  const text = `Never above ${pct1(value)}`;
  mark.hidden = false;
  mark.style.left = `${value}%`;
  mark.classList.toggle("unsaved", key in proposed);
  mark.title = key in proposed ? `${text}: not saved yet.` : hover;
  mark.setAttribute("aria-valuenow", value);
  mark.setAttribute("aria-valuetext", text);
  const bubble = $(".meter-value", mark.parentElement);
  bubble.hidden = !(drag && drag.key === key);
  bubble.style.left = `${value}%`;
  bubble.textContent = text;
}

// Where the tasks stop in the week now, from the shares nightshift reports:
// all that is not kept for the user, less the margin. Null when not known.
function weekStop(sh) {
  return sh ? Math.max(0, sh.ceiling - state.settings.week_margin) : null;
}

// The mark on the week's bar. It only shows where the tasks stop.
function renderWeekStop(sh) {
  const mark = $(".meter-stop");
  const stop = weekStop(sh);
  mark.hidden = stop == null;
  if (mark.hidden) return;
  // An estimate while something is kept: it depends on the split.
  const at = sh.kept > 0 ? `~${pct0(stop)}` : pct1(stop);
  const text = sh.kept >= 0.5 ? `The tasks stop at ${at} now, because ~${pct0(sh.kept)} is kept for you.`
    : `The tasks stop at ${at} now; nothing more is kept for you.`;
  mark.style.left = `${stop}%`;
  mark.title = text;
  mark.setAttribute("aria-label", text);
}

// How the week is split, and what time still allows when that is less than
// the rest of the week.
function weekHover(u) {
  const sh = u && u.shares;
  if (!sh) return "";
  let text = `You ~${pct0(sh.mine)}, tasks ~${pct0(sh.tasks)}.`;
  if (sh.max_by_reset != null && sh.max_by_reset < 100 - u.weekly_pct) {
    text += ` At most ~${pct0(sh.max_by_reset)} more can be used before the reset.`;
  }
  return text;
}

function renderUsage() {
  const { usage, settings: s } = state;
  const u = usage.usage;
  const sh = u && u.shares;
  for (const key of Object.keys(proposed)) {
    if (proposed[key] === s[key] && !(drag && drag.key === key)) delete proposed[key];
  }
  const from5 = Math.max(0, s.window_limit - s.window_margin);
  renderBar("window", u ? u.five_hour_pct : null, u && u.five_hour_resets, s.window_limit, "");
  renderHandle("window_limit",
    s.window_limit >= 100 ? "Never above 100%: no ceiling."
      : `Never above ${pct1(s.window_limit)}: the tasks begin to stop at ${pct1(from5)}.`);
  renderBar("week", u ? u.weekly_pct : null, u && u.weekly_resets, weekStop(sh), weekHover(u));
  renderWeekStop(sh);
  const problem = $("#meter-problem");
  problem.hidden = Boolean(u);
  problem.textContent = usage.error ? `Usage unknown: ${usage.error}` : "Reading usage...";

  $('[data-limit-open="reserve"] strong').textContent = pct1(s.reserve);
  $("#reserve-left").textContent = !sh || !(s.reserve > 0) ? ""
    : sh.kept >= 0.5 ? `, ~${pct0(sh.kept)} left` : ", used up";
  renderMarksForm();
  renderLimitWarning();
}

// The warning shows only while "keep for me" is being changed.
function renderLimitWarning() {
  if (drag) return; // the header keeps its height during a drag
  const form = $('form[data-limit="reserve"]');
  const value = form.value.value !== "" ? form.value.value : state.settings.reserve;
  $("#limit-warning").hidden = form.hidden || !littleRoom(value);
}

function editLimit(key, open, focus = true) {
  const form = $(`form[data-limit="${key}"]`);
  const button = $(`[data-limit-open="${key}"]`);
  form.hidden = !open;
  button.hidden = open;
  if (open) {
    form.value.value = state.settings[key];
    form.value.select();
  } else if (focus) {
    button.focus();
  }
  renderLimitWarning();
  setHeaderHeight();
}

// What the board says after a limit is saved. Call it before saving: it
// compares the new value with the old one.
function limitSaved(key, value) {
  if (key === "reserve") return `${pct1(value)} of the week is kept for you.`;
  return value >= 100 ? "The 5 hours have no ceiling." : `No task works with the 5 hours above ${pct1(value)}.`;
}

// More room does not start a queue that has stopped.
function runNowHint(changes) {
  const room = Object.entries(changes).some(([key, value]) => (
    key === "reserve" ? value < state.settings[key] : value > state.settings[key]));
  const waits = state.runner.state === "idle" && state.tasks.some((t) => t.status === "queued");
  return room && waits ? " Press Run now to go on with the queue." : "";
}

async function saveLimit(key) {
  const form = $(`form[data-limit="${key}"]`);
  if (!form.reportValidity()) return;
  const value = Number(form.value.value);
  if (value !== state.settings[key]) {
    const changes = { [key]: value };
    if (!(await act(api("PUT", "/api/settings", changes), limitSaved(key, value) + runNowHint(changes)))) return;
  }
  editLimit(key, false);
}

function setupLimits() {
  for (const button of $$("[data-limit-open]")) {
    button.addEventListener("click", () => { if (state) editLimit(button.dataset.limitOpen, true); });
  }
  for (const form of $$("form[data-limit]")) {
    const key = form.dataset.limit;
    form.addEventListener("submit", (e) => { e.preventDefault(); saveLimit(key); });
    form.addEventListener("input", () => { renderLimitWarning(); setHeaderHeight(); });
    form.addEventListener("keydown", (e) => {
      if (e.key !== "Escape") return;
      e.stopPropagation(); // the task panel stays open
      editLimit(key, false);
    });
  }
}

// --- the handle on the 5-hour bar: it proposes a ceiling, Save confirms it ---

// The proposal, in the place of the setting below the bars. It appears
// when the mark is released.
function renderMarksForm() {
  const form = $("#marks-form");
  const keys = Object.keys(MARKS).filter((key) => key in proposed);
  if (keys.length) {
    $("span", form).textContent = `Never above ${keys.map((key) => `${pct1(proposed[key])} ${MARKS[key]}`).join(", ")}`;
  }
  if (drag || form.hidden === !keys.length) return;
  if (keys.length) {
    for (const other of $$("form[data-limit]")) {
      if (!other.hidden) editLimit(other.dataset.limit, false, false);
    }
  }
  const focused = form.contains(document.activeElement);
  form.hidden = !keys.length;
  $(".limits").classList.toggle("covered", keys.length > 0);
  if (focused) $(`[data-mark="${form.dataset.last}"]`).focus();
}

function propose(key, value) {
  proposed[key] = value;
  $("#marks-form").dataset.last = key;
  renderUsage();
  setHeaderHeight();
}

function cancelMarks() {
  drag = null;
  for (const key of Object.keys(proposed)) delete proposed[key];
  renderUsage();
  setHeaderHeight();
}

async function saveMarks() {
  const changes = { ...proposed };
  const keys = Object.keys(changes);
  if (drag || !keys.length) return;
  const done = keys.map((key) => limitSaved(key, changes[key])).join(" ") + runNowHint(changes);
  // The proposal goes away when the board is drawn with the saved value.
  await act(api("PUT", "/api/settings", changes), done);
  setHeaderHeight();
}

// Whole percents. The setting itself may have a fraction (from Settings), and
// the mark can be put back on it.
function markValue(key, raw) {
  const old = state.settings[key];
  return Math.abs(raw - old) < 0.5 ? old : Math.min(100, Math.max(1, Math.round(raw)));
}

function setupMarks() {
  for (const mark of $$("[data-mark]")) setupMark(mark, mark.dataset.mark);
  const form = $("#marks-form");
  form.addEventListener("submit", (e) => { e.preventDefault(); saveMarks(); });
  $('button[type="button"]', form).addEventListener("click", cancelMarks);
  form.addEventListener("keydown", (e) => {
    if (e.key !== "Escape") return;
    e.stopPropagation(); // the task panel stays open
    cancelMarks();
  });
}

function setupMark(mark, key) {
  mark.addEventListener("pointerdown", (e) => {
    if (e.button !== 0 || drag) return;
    mark.setPointerCapture(e.pointerId);
    drag = {
      key, x: e.clientX, width: mark.parentElement.getBoundingClientRect().width,
      from: proposed[key] ?? state.settings[key], before: proposed[key],
    };
    renderUsage(); // shows the value
  });
  mark.addEventListener("pointermove", (e) => {
    if (!drag || drag.key !== key) return;
    const value = markValue(key, drag.from + ((e.clientX - drag.x) / drag.width) * 100);
    if (value !== (proposed[key] ?? state.settings[key])) propose(key, value);
  });
  // The browser took the pointer away: as if the mark was not moved.
  mark.addEventListener("pointercancel", () => {
    if (!drag || drag.key !== key) return;
    if (drag.before === undefined) delete proposed[key];
    else proposed[key] = drag.before;
  });
  // The end of every drag, also of a cancelled one.
  mark.addEventListener("lostpointercapture", () => {
    if (!drag || drag.key !== key) return;
    drag = null;
    renderUsage();
    setHeaderHeight();
  });
  mark.addEventListener("keydown", (e) => {
    if (e.ctrlKey || e.altKey || e.metaKey) return;
    if (e.key === "Escape" && (drag || Object.keys(proposed).length)) {
      e.stopPropagation(); // the task panel stays open
      cancelMarks();
    } else if (e.key === "Enter") {
      saveMarks();
    }
    const step = { ArrowLeft: -1, ArrowDown: -1, ArrowRight: 1, ArrowUp: 1 }[e.key];
    if (!step) return;
    e.preventDefault();
    if (drag) return;
    const value = proposed[key] ?? state.settings[key];
    propose(key, Math.min(100, Math.max(1, step > 0 ? Math.floor(value) + 1 : Math.ceil(value) - 1)));
  });
}

function setHeaderHeight() {
  document.documentElement.style.setProperty("--header-height", `${$(".top").offsetHeight}px`);
}

// "~4% of 25%": what a task used is an estimate (design section 4), its
// budget is exact.
function ofBudget(task, used) {
  return `${used == null ? "-" : `~${pct1(used)}`} of ${pct1(task.budget ?? state.settings.budget)}`;
}

// Codex's own pool (design section 15): one line under the bars, shown only
// when its usage can be read (Codex is signed in) or a task uses it. Its
// plan may have no 5-hour window.
function renderCodexUsage() {
  const line = $("#codex-meter-text");
  const cu = state.codex_usage;
  const used = state.tasks.some((t) => isActive(t) && (t.agent || state.settings.default_agent || "claude") !== "claude");
  line.hidden = !cu || !(cu.usage || used);
  if (line.hidden) return;
  if (cu.usage) {
    const u = cu.usage;
    const part = (name, pct, resets) => (pct == null ? ""
      : `${name} <strong>${pct0(pct)}</strong>${resets ? ` (resets in ${leftLong(resets - nowSeconds())})` : ""}`);
    line.innerHTML = `Codex: ${[part("5 hours", u.five_hour_pct, u.five_hour_resets),
      part("this week", u.weekly_pct, u.weekly_resets)].filter(Boolean).join(", ")}`;
  } else {
    line.textContent = cu.error ? `Codex usage unknown: ${cu.error}` : "Reading Codex usage...";
  }
}

function renderHeader() {
  const { settings, runner, presence, warnings } = state;
  renderUsage();
  renderCodexUsage();

  const busy = runner.state !== "idle";
  $("#run-now").textContent = busy && runner.trigger === "away" ? "Keep running when I am back" : "Run now";
  $("#run-now").disabled = busy && runner.trigger !== "away";
  $("#run-menu-btn").disabled = busy && runner.trigger !== "away";
  $("#stop-wrap").hidden = !busy;
  $("#stop").disabled = runner.state === "stopping";
  const several = (runner.tasks || []).length > 1;
  $("#stop").textContent = runner.stop_mode === "after"
    ? (several ? "Stopping after these tasks" : "Stopping after this task")
    : (several ? "Stop after these tasks" : "Stop after this task");

  $("#status-line").innerHTML = statusLine();
  $("#status-line").classList.toggle("busy", busy);
  $("#away-toggle").checked = settings.away_enabled;
  let away = `Start when I am away (after ${settings.away_minutes} min of screensaver)`;
  if (presence && !presence.detector && presence.read_at) away = "Start when I am away (not available on this desktop)";
  $("#away-label").textContent = away;

  const box = $("#warnings");
  box.hidden = !warnings.length;
  box.innerHTML = warnings.map((w) => `<p>${esc(w)}</p>`).join("");
  setHeaderHeight();
}

function statusLine() {
  const { runner, tasks } = state;
  const byId = Object.fromEntries(tasks.map((t) => [t.id, t]));
  if (runner.state !== "idle") {
    const working = (runner.tasks || []).map((r) => byId[r.task_id]).filter(Boolean);
    const why = runner.trigger === "away" ? "because you are away" : "with Run now";
    const names = working.map((t) => {
      const wait = waitOf(t.id);
      return `<span class="live">${esc(numbered(t.id, t.title))}</span>${wait ? ` (${esc(waitShort(wait))})` : ""}`;
    });
    let line = names.length
      ? `Working on ${names.length > 1 ? `${names.slice(0, -1).join(", ")} and ${names[names.length - 1]}` : names[0]}, started ${why}.`
      : `Starting the queue ${why}.`;
    if (runner.paused_until && !names.length && runner.pause_reason === "budget") line = `The tasks left have spent their budgets; the first tries again ${when(runner.paused_until)}.`;
    else if (runner.paused_until && !names.length) line = `Weekly usage could not be read; trying again at ${when(runner.paused_until)}.`;
    else if (runner.paused_until && runner.pause_reason !== "budget") line += ` Weekly usage could not be read; no new task before ${when(runner.paused_until)}.`;
    if (runner.until) line += ` No new task after ${when(runner.until)}.`;
    if (runner.stop_mode === "after") line += working.length > 1 ? " Stops after these tasks." : " Stops after this task.";
    if (runner.stop_mode === "now") line += " Stopping now.";
    return line;
  }
  const queued = tasks.filter((t) => t.status === "queued").length;
  let line = queued ? `Idle. ${queued} task${queued === 1 ? "" : "s"} in the queue.` : "Idle. The queue is empty.";
  if (runner.last_stop) line += ` Last run stopped ${when(runner.last_stop.at)}: ${esc(runner.last_stop.reason)}.`;
  return line;
}

// The column a card shows in: a drafting task shows where it will go.
function column(task) {
  return task.status === "drafting" ? task.draft_target || "queued" : task.status;
}

function plural(n, word) {
  return `${n} ${word}${n === 1 ? "" : "s"}`;
}

// Small line icons: the move buttons on phone cards, the tick of a step.
const ICON_PATHS = {
  top: "M3 3h10M8 13V6.5M4.5 10 8 6.5l3.5 3.5",
  up: "M8 13V3.5M4 7.5l4-4 4 4",
  down: "M8 3v9.5M4 8.5l4 4 4-4",
  hold: "M6 3.5v9M10 3.5v9",
  queue: "M5 3.5 11.5 8 5 12.5z",
  tick: "M3.5 8.5l3 3 6-7",
  retry: "M12.5 8A4.5 4.5 0 1 1 11.2 4.8M12 2.5v2.8H9.2",
};

function icon(name) {
  return `<svg class="icon" viewBox="0 0 16 16" aria-hidden="true"><path d="${ICON_PATHS[name]}"/></svg>`;
}

function ticket(task) {
  const meta = [`<span>${esc(task.project_name)}</span>`];
  if (task.status === "drafting") meta.unshift('<span class="drafting-mark">Claude is writing the prompt</span>');
  if (task.blocking) meta.push(`<span class="warn">${plural(task.blocking, "question")} to answer before it can run</span>`);
  else if (task.questions && task.questions.length && !["done", "archived", "drafting"].includes(task.status)) {
    const open = task.questions.filter((q) => !q.answer).length;
    if (open) meta.push(`<span>${plural(open, "question")} from Claude</span>`);
  }
  const mark = agentMark(task);
  if (mark) meta.push(mark);
  if (task.model) meta.push(`<span>${esc(task.model)}</span>`);
  if (task.effort) meta.push(`<span>effort ${esc(task.effort)}</span>`);
  if (!task.in_git) meta.push("<span>runs in place, no branch</span>");
  if (task.attempts && task.status !== "done") meta.push(`<span>attempt ${task.attempts}</span>`);
  if (task.waiting) meta.push(`<span class="warn">waits for ${esc(numbered(task.after_task, task.after_title))}</span>`);
  else if (task.after_title && !task.attempts) meta.push(`<span>after ${esc(numbered(task.after_task, task.after_title))}</span>`);
  if (task.status === "done") {
    meta.push(`<span>done ${when(task.finished_at)}</span>`);
    if (task.commits) meta.push(`<span>${task.commits} commit${task.commits === 1 ? "" : "s"}</span>`);
    const decisions = `${plural(task.decisions, "decision")} for you`;
    if (task.decisions && task.decisions_tab) meta.push(`<button type="button" class="link" data-decisions>${decisions}</button>`);
    else if (task.decisions) meta.push(`<span>${decisions}</span>`);
  }
  if (task.merged) meta.push("<span>merged</span>");
  if (task.included_in) meta.push(`<span>in the branch of ${esc(numbered(task.included_in.task_id, task.included_in.with))}</span>`);
  for (const c of task.conflicts || []) meta.push(`<span class="warn">merge conflict with ${esc(numbered(c.task_id, c.with))}</span>`);
  // Left out by the queue because of a running task of the same repository.
  const held = heldBy(task);
  for (const o of held) meta.push(`<span class="warn">waits for ${esc(numbered(o.task_id, o.with))} (${o.files.length ? "same files" : "files unknown"})</span>`);
  for (const o of task.overlaps || []) if (!held.some((h) => h.task_id === o.task_id)) meta.push(`<span class="warn">may change the same files as ${esc(numbered(o.task_id, o.with))}</span>`);
  const movable = task.status === "queued" || task.status === "hold";
  let moves = "";
  if (task.status === "queued") {
    moves = `<div class="moves">
      <button class="btn small" data-move="top">${icon("top")}Top</button>
      <button class="btn small" data-move="up">${icon("up")}Up</button>
      <button class="btn small" data-move="down">${icon("down")}Down</button>
      <button class="btn small" data-move="hold">${icon("hold")}Hold</button></div>`;
  } else if (task.status === "hold" && task.draft_error) {
    moves = `<div class="moves"><button class="btn small" data-move="redraft">${icon("retry")}Retry the draft</button>
      <button class="btn small" data-move="write">Write it myself</button></div>`;
  } else if (task.status === "hold" && task.blocking) {
    moves = `<div class="moves"><button class="btn small" data-move="answer">Answer</button></div>`;
  } else if (task.status === "hold" && task.paused) {
    moves = `<div class="moves always"><button class="btn small" data-move="resume" title="Back to the top of the queue; starts the queue if it is not running">${icon("queue")}Resume</button></div>`;
  } else if (task.status === "hold") {
    moves = `<div class="moves"><button class="btn small" data-move="queue">${icon("queue")}Queue it</button></div>`;
  } else if (task.status === "attention" || task.status === "done") {
    moves = `<div class="moves"><button class="btn small" data-move="retry">${icon("retry")}Run again</button></div>`;
  }
  const isNew = task.new && (task.status === "done" || task.status === "attention");
  return `<article class="ticket ${task.status}${task.paused ? " paused" : ""}" data-id="${esc(task.id)}"
      draggable="${movable || task.status === "done" || task.status === "attention"}" tabindex="0">
    <div class="title">${esc(numbered(task.id, task.title))}${isNew ? '<span class="new" title="Finished since you last opened it">new</span>' : ""}</div>
    <div class="meta">${meta.join("")}</div>
    ${restText(task) ? `<div class="note">${esc(restText(task))}</div>` : task.note && task.status !== "done" ? `<div class="note">${esc(task.note)}</div>` : ""}
    ${task.draft_error ? `<div class="note">${esc(task.draft_error)}${task.draft_retry_at ? `<br>${esc(draftRetryText(task))}` : ""}</div>` : ""}
    ${moves}
  </article>`;
}

// The running tasks that the queue makes a queued task wait for.
function heldBy(task) {
  return (task.status === "queued" && !task.waiting && (state.runner.held || {})[task.id]) || [];
}

// What a running task has used, against its budget.
function spentText(task, run) {
  if (!run || run.week_spent == null) return "";
  return `this week ${ofBudget(task, run.week_spent)}`;
}

// Which limit a queued task waits for, and when it tries again.
function restText(task) {
  if (task.status !== "queued") return "";
  if (task.rest_until && task.rest_until > nowSeconds()) {
    return `Weekly budget spent; tries again ${when(task.rest_until)}`;
  }
  // The second form is from before 2026-12-23, in notes that are kept.
  if (/^(the week is used up|weekly ceiling reached)/.test(task.note || "")) {
    return `The week is used up; goes on after the reset with Run now${state.settings.away_enabled ? ", or when you are away" : ""}`;
  }
  return "";
}

const WAIT_REASONS = { weekly: "for the weekly reset", "5-hour": "for the 5-hour reset", "window-limit": "5-hour ceiling reached", "usage-endpoint": "until the usage can be read again", reserve: "the rest of the week is kept for you now" };

// nightshift sleeping out a limit: "Waiting until Tue 1 Dec 08:00, for the weekly reset".
function waitText(wait) {
  if (!wait) return "";
  const reason = WAIT_REASONS[wait.reason] || "";
  if (wait.until <= nowSeconds()) return `Waiting ${reason}`.trim();
  return `Waiting until ${when(wait.until)}${reason ? `, ${reason}` : ""}`;
}

// For the status line: "waiting until 02:20, 1h32m left".
function waitShort(wait) {
  if (wait.until <= nowSeconds()) return "waiting, about to go on";
  return `waiting until ${when(wait.until)}, ${left(wait.until - nowSeconds())} left`;
}

// What a running task waits for: from its log (polled every few seconds),
// or from the state until the log has been read.
function waitOf(taskId) {
  if (taskId in waitCache) return waitCache[taskId];
  const run = ((state && state.runner.tasks) || []).find((r) => r.task_id === taskId);
  return (run && run.waiting) || null;
}

// How long a running task has worked, without the waits: it stands still
// while nightshift waits and goes on when the wait ends. From the same
// source as waitOf, so the two agree.
function workedOf(taskId, since) {
  let worked = workedCache[taskId];
  if (!(taskId in waitCache)) {
    const run = ((state && state.runner.tasks) || []).find((r) => r.task_id === taskId);
    worked = run && run.worked != null ? { worked: run.worked, at: run.worked_at } : null;
  }
  if (!worked) return nowSeconds() - since;
  if (waitOf(taskId)) return worked.worked;
  return worked.worked + Math.max(0, nowSeconds() - worked.at);
}

// The big line of a running card: how long it has worked, or, while
// nightshift sleeps out a limit, how long until it goes on.
function bigLine(taskId, since) {
  const wait = waitOf(taskId);
  if (!wait) return clock(workedOf(taskId, since));
  if (wait.until <= nowSeconds()) return "Going on";
  return `Goes on in ${left(wait.until - nowSeconds())}`;
}

function showWait(taskId) {
  const wait = waitOf(taskId);
  const el = $(`.wait[data-wait="${CSS.escape(taskId)}"]`);
  if (!el) return;
  el.textContent = waitText(wait);
  el.title = wait ? wait.line : "";
  const card = el.closest(".ticket");
  card.classList.toggle("waiting", Boolean(wait));
  const big = $(".clock", card);
  if (big) big.textContent = bigLine(taskId, Number(big.dataset.since));
  const worked = $(".worked", card);
  if (worked) worked.textContent = wait ? `worked ${duration(workedOf(taskId, Number(big.dataset.since)))}` : "";
  for (const el of $$(`[data-worked="${CSS.escape(taskId)}"]`)) {
    el.textContent = duration(Number(el.dataset.plus) + workedOf(taskId, Number(el.dataset.since)));
  }
  $("#status-line").innerHTML = statusLine();
}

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

function runningTicket(task) {
  const run = (state.runner.tasks || []).find((r) => r.task_id === task.id);
  const started = run && run.started_at ? run.started_at : task.updated_at;
  const spent = spentText(task, run);
  const wait = waitOf(task.id);
  const pausing = run && run.pausing;
  return `<article class="ticket running${wait ? " waiting" : ""}" data-id="${esc(task.id)}" tabindex="0">
    <div class="light"></div>
    <div class="inner">
      <div class="title">${esc(numbered(task.id, task.title))}</div>
      <div class="clock" data-since="${started}">${esc(bigLine(task.id, started))}</div>
      <div class="wait" data-wait="${esc(task.id)}" title="${esc(wait ? wait.line : "")}">${esc(waitText(wait))}</div>
      ${stepsBar(run && run.steps)}
      <div class="meta"><span class="worked">${wait ? `worked ${duration(workedOf(task.id, started))}` : ""}</span><span>${esc(task.project_name)}</span><span>attempt ${task.attempts + 1}</span>
        ${agentMark(task)}
        ${spent ? `<span>${esc(spent)}</span>` : ""}
        ${task.branch ? `<span>${esc(task.branch)}</span>` : ""}</div>
      <div class="tail" data-tail="${esc(task.id)}">${esc(tailCache[task.id] || "")}</div>
      <div class="moves always"><button class="btn small" data-move="pause" ${pausing ? "disabled" : ""}
        title="Stop this task now and put it on hold; its branch keeps its progress. The other tasks go on.">${icon("hold")}${pausing ? "Pausing..." : "Pause"}</button></div>
    </div>
  </article>`;
}

function renderBoard() {
  const tasks = state.tasks;
  const counts = { queue: 0, hold: 0, running: 0, done: 0, attention: 0 };
  for (const list of $$(".list[data-status]")) {
    const status = list.dataset.status;
    const priority = Number(list.dataset.priority || 0);
    const items = tasks.filter((t) => column(t) === status && (status !== "queued" || t.priority === priority));
    if (status === "done") items.sort((a, b) => (b.finished_at || 0) - (a.finished_at || 0));
    if (status === "attention") items.sort((a, b) => (b.finished_at || b.updated_at) - (a.finished_at || a.updated_at));
    list.innerHTML = items.map(ticket).join("");
  }
  const running = tasks.filter((t) => t.status === "running");
  $("#running-list").innerHTML = running.map(runningTicket).join("");
  // The pulses count from when the page was opened, not from this drawing of the
  // board, so they do not jump.
  for (const el of $$(".steps-bar .now")) for (const pulse of el.getAnimations()) pulse.startTime = 0;
  for (const t of tasks) {
    const col = column(t);
    if (col === "queued") counts.queue++;
    else if (col in counts) counts[col]++;
  }
  for (const el of $$("[data-count]")) {
    const key = el.dataset.count;
    let n = counts[key];
    if (key === "done" && el.closest(".tabs")) n = counts.done + counts.attention;
    el.textContent = n ? String(n) : "";
  }
  $("#queue-empty").hidden = counts.queue > 0;
  $(".col-queue").classList.toggle("is-empty", counts.queue === 0);
  placeGroupLabels();
  for (const t of running) pollTail(t.id);
}

// On the desktop the name of the first priority group that has cards stands on
// the line of the column's name, so its first card is as high as those of the
// other columns. The empty groups before it show only during a drag, over that line.
function placeGroupLabels() {
  const groups = $$(".col-queue .group");
  const first = groups.findIndex((g) => $(".ticket", g));
  groups.forEach((g, i) => {
    g.classList.toggle("first", i === first);
    g.classList.toggle("ahead", i < first);
  });
  $(".col-queue").classList.toggle("two-ahead", first === 2);
  $("#first-group").textContent = first < 0 ? "" : $("h3", groups[first]).textContent;
}

const tailBusy = new Set();

async function pollTail(taskId) {
  if (tailBusy.has(taskId)) return;
  tailBusy.add(taskId);
  try {
    const data = await api("GET", `/api/tasks/${encodeURIComponent(taskId)}/log`);
    const lines = data.text.trimEnd().split("\n").slice(-8).join("\n");
    tailCache[taskId] = lines;
    waitCache[taskId] = data.running ? data.waiting || null : null;
    workedCache[taskId] = data.running && data.worked != null ? { worked: data.worked, at: data.worked_at } : null;
    const el = $(`.tail[data-tail="${CSS.escape(taskId)}"]`);
    if (el) el.textContent = lines;
    showWait(taskId);
  } catch (err) { /* the next refresh tries again */ }
  tailBusy.delete(taskId);
}

// Clocks on the running ticket tick every second without a refresh.
setInterval(() => {
  for (const el of $$(".wait[data-wait]")) showWait(el.dataset.wait);
}, 1000);

setInterval(() => {
  if (!state || document.visibilityState !== "visible") return;
  for (const t of state.tasks) if (t.status === "running") pollTail(t.id);
}, 5000);

// --- moving tasks -----------------------------------------------------------

async function pauseTask(id) {
  return act(api("POST", `/api/tasks/${encodeURIComponent(id)}/action`, { action: "pause" }),
    "Pausing: the task goes on hold in a few seconds.");
}

// The service says what happened: the queue started, the task starts next to
// the running ones, or why not. When it may change the same files as a running
// task, nothing has happened yet, and I decide.
async function runTaskNow(id, confirmed = []) {
  const path = `/api/tasks/${encodeURIComponent(id)}`;
  const result = await act(api("POST", `${path}/action`, { action: "run-now", confirmed }));
  if (!result) return null;
  if (!result.overlap) {
    toast(result.message, Math.max(3500, result.message.length * 60));
    return result;
  }
  const choice = await askOverlap(result.task, result.overlap);
  if (choice === "now") return runTaskNow(id, [...confirmed, ...result.overlap.map((o) => o.task_id)]);
  if (choice) return act(api("PATCH", path, { after_task: choice }), "It now starts after that task.");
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
    const name = `"${esc(numbered(o.task_id, o.with))}"`;
    if (!o.files.length) return `<p>${name} is running in the same repository. The board cannot tell whether the two change the same files.</p>`;
    const more = o.files.length - 5;
    return `<p>${name} is running and probably changes the same ${o.files.length === 1 ? "file" : "files"}:</p>
      <ul>${o.files.slice(0, 5).map((f) => `<li class="mono">${esc(f)}</li>`).join("")}${more > 0 ? `<li>and ${more} more</li>` : ""}</ul>`;
  });
  const one = overlap.length === 1;
  $("#overlap-body").innerHTML = `<p class="for-project">${esc(numbered(task.id, task.title))}</p>${about.join("")}
    <p class="hint"><b>Start now</b>: each task works on its own branch, so nothing breaks, but merging both may give a conflict to resolve.</p>
    <p class="hint">${task.attempts
      ? "It cannot be set to start after another task any more, because it has run before."
      : `<b>${one ? "Start after it" : "Start after ..."}</b>: it waits until that task is done and starts from its branch.`}</p>`;
  $("#overlap-after").innerHTML = task.attempts ? "" : overlap.map((o) =>
    `<button class="btn" value="${esc(o.task_id)}" type="submit">${one ? "Start after it" : `Start after ${esc(numbered(o.task_id, o.with))}`}</button>`).join("");
  dialog.returnValue = "";
  dialog.showModal();
  return new Promise((resolve) => {
    dialog.addEventListener("close", () => resolve(dialog.returnValue), { once: true });
  });
}

async function resumeTask(id) {
  const result = await act(api("POST", `/api/tasks/${encodeURIComponent(id)}/action`, { action: "resume" }));
  if (!result) return null;
  const busy = state.runner.state !== "idle" && !result.started;
  toast(result.started ? "Resumed: the queue started with this task."
    : busy ? "Back at the top of the queue: it starts when a running task makes room."
    : "Back at the top of the queue.");
  return result;
}

function siblings(task) {
  return state.tasks
    .filter((t) => t.status === task.status && t.priority === task.priority)
    .sort((a, b) => a.position - b.position);
}

async function moveTask(id, how) {
  const task = state.tasks.find((t) => t.id === id);
  if (!task) return;
  if (how === "top") return act(api("POST", `/api/tasks/${id}/action`, { action: "run-next" }), "Moved to the top of the queue.");
  if (how === "pause") return pauseTask(id);
  if (how === "resume") return resumeTask(id);
  if (how === "hold") return act(api("POST", `/api/tasks/${id}/action`, { action: "hold" }), "Put on hold.");
  if (how === "queue") return act(api("POST", `/api/tasks/${id}/action`, { action: "queue" }), "Added to the queue.");
  if (how === "retry") return act(api("POST", `/api/tasks/${id}/action`, { action: "retry" }), "Back in the queue.");
  if (how === "redraft") return act(api("POST", `/api/tasks/${id}/action`, { action: "redraft" }), "Claude is writing the prompt again.");
  if (how === "write") return openTask(id, "edit");
  if (how === "answer") return openTask(id);
  const list = siblings(task);
  const index = list.findIndex((t) => t.id === id);
  if (how === "up") {
    if (index > 0) return act(api("POST", `/api/tasks/${id}/move`, { status: "queued", priority: task.priority, index: index - 1 }));
    if (task.priority > 1) return act(api("POST", `/api/tasks/${id}/move`, { status: "queued", priority: task.priority - 1 }));
  }
  if (how === "down") {
    if (index < list.length - 1) return act(api("POST", `/api/tasks/${id}/move`, { status: "queued", priority: task.priority, index: index + 1 }));
    if (task.priority < 3) return act(api("POST", `/api/tasks/${id}/move`, { status: "queued", priority: task.priority + 1, index: 0 }));
  }
  return null;
}

let dragId = null;

function setupDragAndDrop() {
  const board = $("#board");
  board.addEventListener("dragstart", (e) => {
    const card = e.target.closest(".ticket[draggable='true']");
    if (!card) return;
    dragId = card.dataset.id;
    card.classList.add("dragging");
    document.body.classList.add("dragging");
    e.dataTransfer.effectAllowed = "move";
    e.dataTransfer.setData("text/plain", dragId);
  });
  board.addEventListener("dragend", (e) => {
    const card = e.target.closest(".ticket");
    if (card) card.classList.remove("dragging");
    document.body.classList.remove("dragging");
    $$(".list.over").forEach((l) => l.classList.remove("over"));
    dragId = null;
  });
  board.addEventListener("dragover", (e) => {
    const list = e.target.closest(".list.drop");
    if (!list || !dragId) return;
    e.preventDefault();
    $$(".list.over").forEach((l) => l !== list && l.classList.remove("over"));
    list.classList.add("over");
  });
  board.addEventListener("drop", (e) => {
    const list = e.target.closest(".list.drop");
    if (!list || !dragId) return;
    e.preventDefault();
    list.classList.remove("over");
    const cards = $$(".ticket", list).filter((c) => c.dataset.id !== dragId);
    let index = cards.length;
    for (let i = 0; i < cards.length; i++) {
      const box = cards[i].getBoundingClientRect();
      if (e.clientY < box.top + box.height / 2) { index = i; break; }
    }
    const body = { status: list.dataset.status, priority: Number(list.dataset.priority), index };
    act(api("POST", `/api/tasks/${dragId}/move`, body));
  });
}

// --- choosing a model --------------------------------------------------------

// The aliases `claude --model` takes; each one means the latest version.
const MODEL_ALIASES = ["opus", "sonnet", "haiku", "fable"];
const MODEL_NOTES = { fable: " (some plans need usage credits for it)" };

function defaultModelLabel() {
  const model = state.settings.model;
  return model ? `Default (${model})` : "Default";
}

// Puts a list of models in front of a model input; "Other" shows the input
// for a full model name. Call again after changing the input's value.
function modelPicker(input, defaultLabel) {
  let select = input.previousElementSibling;
  if (!select || !select.classList.contains("model-select")) {
    select = document.createElement("select");
    select.className = "model-select";
    input.before(select);
    select.addEventListener("change", () => {
      const other = select.value === "other";
      input.hidden = !other;
      if (!other) return void (input.value = select.value);
      if (MODEL_ALIASES.includes(input.value)) input.value = "";
      input.focus();
    });
  }
  const value = input.value.trim();
  const known = !value || MODEL_ALIASES.includes(value);
  select.innerHTML = [
    `<option value="">${esc(defaultLabel)}</option>`,
    ...MODEL_ALIASES.map((a) => `<option value="${a}">${a[0].toUpperCase()}${a.slice(1)}, latest${MODEL_NOTES[a] || ""}</option>`),
    '<option value="other">Other: type a full model name</option>',
  ].join("");
  select.value = known ? value : "other";
  select.disabled = input.disabled;
  input.hidden = known;
  input.placeholder = "Full model name";
}

// --- resizing the dialogs and the panel -------------------------------------

// The dialogs are dragged by any edge or corner, the panel by its left edge.
// The size is kept in --w and --h, so the limits and the phone layout stay in
// the style sheet. A dialog is centered: it grows on both sides, by twice the
// drag, and so the dragged edge follows the pointer.
function setupResizing() {
  for (const box of $$("dialog.sheet")) {
    for (const edge of ["n", "s", "w", "e", "nw", "ne", "sw", "se"]) addResizeHandle(box, edge, 2);
  }
  addResizeHandle($("#panel"), "w", 1);
}

// `edge` names the sides the handle moves, as in the CSS cursors.
function addResizeHandle(box, edge, factor) {
  const signX = edge.includes("e") ? 1 : edge.includes("w") ? -1 : 0;
  const signY = edge.includes("s") ? 1 : edge.includes("n") ? -1 : 0;
  const sized = box.querySelector(":scope > form") || box;  // what --h applies to
  const handle = document.createElement("div");
  handle.className = `resize-handle ${edge}`;
  handle.setAttribute("aria-hidden", "true");
  box.append(handle);
  let start = null;
  // Keep the focus and the selection where they are.
  handle.addEventListener("mousedown", (e) => e.preventDefault());
  handle.addEventListener("pointerdown", (e) => {
    if (e.button !== 0) return;
    handle.setPointerCapture(e.pointerId);
    start = {
      x: e.clientX, y: e.clientY, moved: false,
      w: box.getBoundingClientRect().width, h: sized.getBoundingClientRect().height,
    };
  });
  handle.addEventListener("pointermove", (e) => {
    if (!start) return;
    const dw = signX * factor * (e.clientX - start.x);
    const dh = signY * factor * (e.clientY - start.y);
    if (!dw && !dh && !start.moved) return;
    start.moved = true;
    // Both are set, so an edge keeps the other dimension as it was. CSS
    // ignores a negative size.
    box.style.setProperty("--w", `${Math.max(0, start.w + dw)}px`);
    box.style.setProperty("--h", `${Math.max(0, start.h + dh)}px`);
    box.classList.add("resized");
  });
  handle.addEventListener("lostpointercapture", () => { start = null; });
}

// --- the detail panel -------------------------------------------------------

async function openTask(id, tab) {
  openTaskId = id;
  openTab = tab || "overview";
  logState = { run: null, offset: 0, text: "" };
  openAttempts.clear();
  openWhy = null;
  $("#panel").hidden = false;
  fitPage();
  await loadDetail();
  const task = state.tasks.find((t) => t.id === id);
  if (task && task.new) api("POST", `/api/tasks/${id}/action`, { action: "seen" }).catch(() => {});
}

function closePanel() {
  openTaskId = null;
  detail = null;
  $("#panel").hidden = true;
  fitPage();
}

// Hides the page's scrollbar while the panel is open and keeps its width free,
// so that the board does not move. The width is measured with the scrollbar
// shown: it is 0 when the page is short or the scrollbars lie over it.
function fitPage() {
  const page = document.documentElement;
  page.classList.remove("panel-open");
  if ($("#panel").hidden) return;
  const width = Math.max(0, window.innerWidth - page.clientWidth);
  page.style.setProperty("--page-scrollbar", `${width}px`);
  page.classList.add("panel-open");
}

async function loadDetail() {
  if (!openTaskId) return;
  try {
    detail = await api("GET", `/api/tasks/${encodeURIComponent(openTaskId)}`);
  } catch (err) {
    toast(err.message);
    closePanel();
    return;
  }
  renderPanel();
}

function renderPanel() {
  if (!detail) return;
  const task = detail.task;
  $("#panel-title").textContent = numbered(task.id, task.title);
  const found = detail.decisions;
  if (openTab === "decisions" && !found && task.id === openTaskId) openTab = "overview";
  $('#panel-tabs [data-tab="decisions"]').hidden = !found;
  $("#decisions-count").textContent = (found && openDecisions().length) || "";
  for (const b of $$("#panel-tabs button")) {
    const active = b.dataset.tab === openTab;
    // On a very narrow screen the tabs scroll.
    if (active && !b.classList.contains("active")) b.scrollIntoView({ block: "nearest", inline: "nearest" });
    b.classList.toggle("active", active);
  }
  const body = $("#panel-body");
  if (openTab === "overview") {
    // Keep answers being typed when the panel is drawn again.
    const typed = $$("[data-q]", body).filter((el) => el.value !== el.defaultValue)
      .map((el) => [el.dataset.q, el.value]);
    const focused = document.activeElement && document.activeElement.dataset ? document.activeElement.dataset.q : undefined;
    body.innerHTML = overviewHtml();
    for (const [q, value] of typed) {
      const el = $(`[data-q="${q}"]`, body);
      if (el) el.value = value;
    }
    if (focused !== undefined) { const el = $(`[data-q="${focused}"]`, body); if (el) el.focus(); }
  }
  if (openTab === "edit" && !body.querySelector("#edit-form[data-id='" + CSS.escape(task.id) + "']")) {
    body.innerHTML = editHtml();
    modelPicker($("#edit-form").model, defaultModelLabel());
  }
  if (openTab === "log") renderLog(body);
  if (openTab === "changes") renderChanges(body);
  if (openTab === "usage") renderTaskUsage(body);
  if (openTab === "decisions" && found) renderDecisions(body);
}

function showTab(name) {
  openTab = name;
  $("#panel-body").innerHTML = "";
  renderPanel();
}

const STATUS_NAMES = { drafting: "Claude is writing the prompt", hold: "On hold", queued: "In the queue", running: "Running", done: "Done", attention: "Needs attention", archived: "Archived" };

const ACTION_STYLES = { delete: " danger", merge: " primary", "run-now": " work" };

// Run now on a queued task: disabled, with the reason, when it cannot start now.
function runNowAttrs() {
  const problem = detail.run_now_problem;
  if (problem) return ` disabled title="Cannot start now: ${esc(problem)}"`;
  return ' title="Starts at once, also next to the tasks that run; starts the queue if it is not running"';
}

function overviewHtml() {
  const { task, commits } = detail;
  const merge = detail.merge;
  const actions = [];
  if (merge && merge.ok) actions.push(["merge", `Merge into ${merge.base}`]);
  if (task.status === "queued") actions.push(["run-now", "Run now"], ["run-next", "Run next"], ["hold", "Put on hold"]);
  if (task.status === "hold" && task.draft_error) actions.push(["redraft", "Retry the draft"], ["write", "Write it myself"]);
  else if (task.status === "hold" && task.paused) actions.push(["resume", "Resume"], ["queue", "Add to the queue"]);
  else if (task.status === "hold") actions.push(["queue", "Add to the queue"], ["run-next", "Run next"]);
  if (task.status === "running") actions.push(["pause", "Pause"]);
  if (task.status === "done" || task.status === "attention") actions.push(["retry", "Run again"]);
  if (detail.session_kept && task.status !== "running") actions.push(["fresh", "Start fresh"]);
  if (!["running", "archived", "drafting"].includes(task.status)) actions.push(["archive", "Archive"]);
  if (task.status !== "running") actions.push(["delete", "Delete"]);
  const parts = [];
  const after = task.after_title
    ? `<p>${task.waiting ? "Waits for" : "Starts after"} "${esc(numbered(task.after_task, task.after_title))}"${task.attempts ? "" : ": its branch starts from that task's branch, unless that one is merged already"}.</p>`
    : "";
  const limit = limitReached(task);
  const note = limit ? limit.note : task.note;
  const open = detail.decisions ? openDecisions().length : 0;
  const agentName = AGENT_NAMES[task.agent || state.settings.default_agent] || "Claude";
  const agentNow = task.current_agent && (task.agent || state.settings.default_agent) === "either" ? `, now ${AGENT_NAMES[task.current_agent]}` : "";
  parts.push(`<section><p>${esc(STATUS_NAMES[task.status])}, ${esc(task.priority_name)} priority. Project <span class="mono">${esc(task.project_dir)}</span>. Agent: ${esc(agentName)}${esc(agentNow)}.</p>
    ${open ? `<p><button type="button" class="link" data-open-tab="decisions">${plural(open, "decision")} for you</button></p>` : ""}
    ${after}
    ${limit ? `<p${task.status === "running" ? "" : ' class="note-box"'}>${esc(limit.text)}${limit.usage ? `${/[.]$/.test(limit.text) ? "" : "."} ${usageLink()}` : ""}</p>` : ""}
    ${note ? `<p class="note-box">${esc(note)}</p>` : ""}
    ${task.status === "drafting" ? '<p class="drafting-mark">Claude is writing the prompt from your description. This usually takes 10 to 20 seconds.</p>' : ""}
    ${task.draft_error ? `<p class="note-box">${esc(task.draft_error)}<br>${task.draft_retry_at ? `${esc(draftRetryText(task))} Or retry the draft now, or write the prompt yourself.` : "Retry the draft, or write the prompt yourself."}</p>` : ""}
    <div class="actions-bar">${actions.map(([a, label]) => `<button class="btn small${ACTION_STYLES[a] || ""}" data-action="${a}"${a === "run-now" ? runNowAttrs() : ""}>${esc(label)}</button>`).join("")}</div></section>`);
  if (task.questions && task.questions.length && task.status !== "running") parts.push(questionsHtml(task));
  parts.push(overlapsHtml(task));
  if (task.description && (task.status === "drafting" || task.draft_error)) {
    parts.push(`<section><h3>Your description</h3><pre>${esc(task.description)}</pre></section>`);
  }
  if (detail.summary_html) parts.push(`<section><h3>What Claude reports (SUMMARY.md)</h3><div class="summary">${detail.summary_html}</div></section>`);
  if (task.branch) {
    parts.push(`<section><h3>Branch</h3>
      <p><span class="mono">${esc(task.branch)}</span>, from ${esc(task.base_ref || task.base_branch || "")} at <span class="mono">${esc((task.base_commit || "").slice(0, 10))}</span>. ${commits.length} commit${commits.length === 1 ? "" : "s"}.</p>
      ${task.base_ref ? `<p class="hint">That is the branch of "${esc(task.after_title ? numbered(task.after_task, task.after_title) : task.after_task || "")}", not merged into ${esc(task.base_branch || "the base branch")} when this task started, so merging this branch brings in that task's work too.</p>` : ""}
      ${task.worktree ? `<p>Worktree: <span class="mono">${esc(task.worktree)}</span></p>` : ""}
      ${mergeHintHtml(merge)}
      ${detail.merge_command ? `<div class="copy"><code>${esc(detail.merge_command)}</code><button class="btn small" data-copy="${esc(detail.merge_command)}">Copy</button></div>` : ""}
      ${task.merged ? `<p>Merged into ${esc(task.base_branch || "the base branch")}.</p>` : ""}
      ${task.status !== "running" && task.status !== "queued" ? '<p><button class="btn small danger" data-action="delete-branch">Delete the branch</button></p>' : ""}
    </section>`);
    parts.push(mergeCheckHtml(task));
  } else if (!task.in_git) {
    parts.push("<section><p class=\"hint\">This folder is not a git repository, so the task runs in the folder itself, without a branch.</p></section>");
  }
  parts.push(stepsHtml(task));
  if (detail.state_md) parts.push(`<section><h3>Progress notes (STATE.md)</h3><pre>${esc(detail.state_md)}</pre></section>`);
  parts.push(`<section><p class="hint">Task files: <span class="mono">${esc(detail.task_dir)}</span></p></section>`);
  return parts.join("");
}

// --- the task's Decisions tab (design section 3) -----------------------------

const openDecisions = () => detail.decisions.questions.filter((q) => !q.settled);

// The html of the questions and choices comes from the service, which renders
// the summary without raw HTML.
function decisionsHtml() {
  const { lead, questions, choices } = detail.decisions;
  const item = (q) => `<li class="decision${q.settled ? " settled" : ""}">
    ${q.number ? `<span class="decision-number">${esc(q.number)}.</span>` : ""}
    <div class="summary" id="decision-${esc(q.key)}">${q.html}</div>
    <button type="button" class="btn small" data-settle="${esc(q.key)}" data-settled="${!q.settled}" data-key="${esc(q.key)}" aria-describedby="decision-${esc(q.key)}">${q.settled ? "Open again" : "Mark as settled"}</button></li>`;
  const list = (title, items) => (items.length ? `<section><h3>${title}</h3><ul class="decisions">${items.map(item).join("")}</ul></section>` : "");
  const open = openDecisions();
  return [
    lead ? `<section><div class="summary">${lead}</div></section>` : "",
    open.length ? "" : '<section><p class="hint">Nothing waits for you here.</p></section>',
    list("Decisions for you", open),
    list("Settled", questions.filter((q) => q.settled)),
    choices ? `<section class="choices"><h3>Choices made</h3><div class="summary">${choices}</div></section>` : "",
  ].join("");
}

// Drawn again only when something changed, so a selection and the focus stay.
function renderDecisions(body) {
  const html = decisionsHtml();
  const { id } = detail.task;
  const box = $("#task-decisions", body);
  if (box && box.dataset.id === id && box.drawn === html) return;
  const active = document.activeElement;
  const key = box && box.dataset.id === id && box.contains(active) && active.dataset.key;
  body.innerHTML = `<div id="task-decisions" data-id="${esc(id)}">${html}</div>`;
  $("#task-decisions", body).drawn = html;
  // The settled question moves; the page does not scroll after it.
  const again = key && $(`[data-key="${key}"]`, body);
  if (again) again.focus({ preventScroll: true });
}

async function settleDecision(button) {
  const { settle: key, settled } = button.dataset;
  const result = await act(api("POST", `/api/tasks/${encodeURIComponent(openTaskId)}/action`,
    { action: "settle", key, settled: settled === "true" }));
  if (!result) loadDetail(); // the summary changed meanwhile
}

// The task's list of steps, as it stands in its notes, and the hint that the
// task does not keep it.
function stepsHtml(task) {
  const { steps, steps_note: note } = detail;
  const running = task.status === "running";
  if (!steps && !note && !running) return "";
  const now = steps && running ? currentStepOf(steps) : -1;
  const items = (steps || []).map((s, i) => {
    const [kind, says] = s.done ? ["done", "Done"] : i === now ? ["now", "Now"] : ["open", "Open"];
    return `<li class="${kind}"><span class="step-mark" role="img" aria-label="${says}">${s.done ? icon("tick") : ""}</span><span>${esc(s.name)}</span></li>`;
  });
  return `<section><h3>Steps</h3>
    ${steps ? `<ol class="steps-list">${items.join("")}</ol>` : running ? "<p>No steps yet</p>" : ""}
    ${note ? `<p class="hint">${esc(note)}</p>` : ""}</section>`;
}

function usageLink() {
  return '<button type="button" class="link" data-open-tab="usage">Usage</button>';
}

// The notes of a task that a limit of its own or of the week stopped.
const LIMIT_NOTE = /^(?:Not finished after \d+ five-hour windows?[.] Run again to continue[.]|weekly budget spent|the week is used up|weekly ceiling reached[^;]*)(; )?/;

// What a task waits for or was stopped by, in the words of its card, and what
// its note says besides; null when there is no such thing. "usage": it is a
// limit, which the Usage tab explains.
function limitReached(task) {
  if (detail.waiting) return { text: waitText(detail.waiting), note: task.note, usage: detail.waiting.reason !== "usage-endpoint" };
  if (!["queued", "hold", "attention"].includes(task.status)) return null;
  const match = LIMIT_NOTE.exec(task.note || "");
  const text = restText(task);
  if (text) return { text, note: match ? task.note.slice(match[0].length) : task.note, usage: true };
  return match ? { text: task.note, note: "", usage: true } : null;
}

// Why "Merge into <base>" is not offered; a conflict is explained in the merge check.
function mergeHintHtml(merge) {
  if (!merge) return "";
  if (merge.ok) return `<p class="hint">Merge into ${esc(merge.base)} (above) merges this branch in your project folder, with a merge commit and your git hooks. Nothing is pushed.</p>`;
  if (merge.code === "conflict") return "";
  return `<p class="hint">To merge from the board: ${esc(merge.reason)} Or use the command below.</p>`;
}

function fileList(files) {
  return files.map((f) => `<span class="mono">${esc(f)}</span>`).join(", ");
}

// Which branches this one would conflict with, and the follow-up tasks
// that resolve a conflict ("Update with Claude", "Combine with Claude").
function mergeCheckHtml(task) {
  const parts = [];
  if (task.included_in) {
    parts.push(`<p>This branch is part of the branch of "${esc(numbered(task.included_in.task_id, task.included_in.with))}": merging that one brings this work in too.</p>`);
  }
  const followers = task.followers || [];
  const canResolve = task.status === "done" && !followers.length;
  const isDone = (id) => state.tasks.some((t) => t.id === id && t.status === "done");
  for (const c of task.conflicts || []) {
    if (c.task_id) {
      parts.push(`<div class="note-box"><p>This branch and the branch of "${esc(numbered(c.task_id, c.with))}" both change ${fileList(c.files)}, so merging both would conflict.</p>
        ${canResolve && isDone(c.task_id) ? `<button class="btn small" data-resolve="${esc(c.task_id)}">Combine with Claude</button>` : ""}</div>`);
    } else {
      parts.push(`<div class="note-box"><p>Merging this branch into ${esc(c.with)} would conflict in ${fileList(c.files)}: ${esc(c.with)} has changed since the task started.</p>
        ${canResolve ? '<button class="btn small" data-resolve="">Update with Claude</button>' : ""}</div>`);
    }
  }
  if (task.conflicts && task.conflicts.length) {
    parts.push(followers.length
      ? `<p class="hint">"${esc(numbered(followers[0].task_id, followers[0].with))}" builds on this branch; merge that one once it is done.</p>`
      : `<p class="hint">The task itself finished; only merging needs care. ${task.status === "done"
        ? "Update with Claude queues a task that starts from this branch, merges the newer branch into it, resolves the conflicts and runs the checks; Combine with Claude does the same with the other task's branch. You then merge that task's branch, which brings this one in. Or merge one branch first and resolve the rest by hand."
        : "Merge one branch first and resolve the rest by hand, or run this task again."}</p>`);
  }
  return parts.length ? `<section><h3>Merge check</h3>${parts.join("")}</section>` : "";
}

// Before a task starts: other unmerged tasks that change the files its prompt names.
function overlapsHtml(task) {
  const held = heldBy(task);
  const others = (task.overlaps || []).filter((o) => !held.some((h) => h.task_id === o.task_id));
  if (!held.length && !others.length) return "";
  const statusOf = (id) => (state.tasks.find((t) => t.id === id) || {}).status;
  // "Start after" is fixed once a task has run.
  const button = (o) => (task.attempts ? "" : `<button class="btn small" data-start-after="${esc(o.task_id)}">Start after it</button>`);
  const boxes = held.map((o) => {
    const more = o.files.length - 5;
    const why = o.files.length
      ? `both change ${fileList(o.files.slice(0, 5))}${more > 0 ? ` and ${more} more` : ""}`
      : "the board cannot tell whether the two change the same files";
    return `<div class="note-box"><p>The queue starts this task when "${esc(numbered(o.task_id, o.with))}" has ended: ${why}. Run now can start it before that.</p>${button(o)}</div>`;
  }).concat(others.map((o) => {
    const started = ["running", "done", "attention"].includes(statusOf(o.task_id));
    return `<div class="note-box"><p>The prompt names ${fileList(o.files)}, which "${esc(numbered(o.task_id, o.with))}" ${started ? "changes" : "names"} too. That task runs first, and this one would start without its work, so the two branches may conflict when both are merged.</p>${button(o)}</div>`;
  }));
  return `<section><h3>Same files as other tasks</h3>
    ${boxes.join("")}
    ${task.attempts ? "" : '<p class="hint">Start after it: this task waits for that one and starts from its branch, so merging this one brings in both. Leave it as it is if the tasks change different parts of these files.</p>'}</section>`;
}

// Claude's questions, each with what the prompt assumes and an answer field.
function questionsHtml(task) {
  const held = task.status === "hold" && task.blocking;
  return `<section class="questions"><h3>Claude's questions</h3>
    <p class="hint">${held
      ? "The task waits on hold until the questions marked as blocking are answered."
      : "The prompt already assumes an answer. Answer the ones you care about; the answers are added to the prompt."}</p>
    ${task.questions.map((q, i) => `<label class="question">
      <span>${esc(q.question)}${q.blocking ? ' <span class="tag-block">blocking</span>' : ""}</span>
      ${q.assumption ? `<small class="hint">Assumed: ${esc(q.assumption)}</small>` : ""}
      <input data-q="${i}" value="${esc(q.answer || "")}" placeholder="Your answer (optional)" autocomplete="off"></label>`).join("")}
    <div class="actions-bar"><button class="btn small" data-answers="save">Save answers</button>
      ${held ? '<button class="btn small primary" data-answers="queue">Save answers and queue it</button>' : ""}</div>
  </section>`;
}

async function mergeBranch() {
  const { task, commits, merge } = detail;
  const count = commits.length === 1 ? "1 commit" : `${commits.length} commits`;
  if (!confirm(`Merge ${task.branch} into ${merge.base}?\n\n${count} of this branch come into ${merge.base} in ${task.repo_root}, with a merge commit. Nothing is pushed.`)) return;
  const tip = commits.length ? commits[0].sha : null;
  const result = await act(api("POST", `/api/tasks/${encodeURIComponent(openTaskId)}/action`, { action: "merge", tip }));
  if (result) toast(`Merged into ${result.base} (${result.commit}). Archive the task to remove its worktree.`);
  loadDetail();
}

async function saveAnswers(queue) {
  const answers = {};
  const task = detail.task;
  for (const el of $$("[data-q]")) {
    const value = el.value.trim();
    if (value !== (task.questions[Number(el.dataset.q)].answer || "")) answers[el.dataset.q] = value;
  }
  const id = encodeURIComponent(openTaskId);
  try {
    if (Object.keys(answers).length) await api("POST", `/api/tasks/${id}/answers`, { answers });
    if (queue) await api("POST", `/api/tasks/${id}/action`, { action: "queue" });
    toast(queue ? "Saved and added to the queue." : Object.keys(answers).length ? "Answers saved in the prompt." : "Nothing changed.");
  } catch (err) {
    toast(err.message);
  }
  $("#panel-body").innerHTML = "";
  await refresh();
  await loadDetail();
}

const AGENT_NAMES = { claude: "Claude", codex: "Codex", either: "Either" };

// A small mark on a card that is not done by the default agent, Claude
// (design section 15): "Codex", or "Either" with the agent it uses now.
function agentMark(t) {
  const chosen = t.agent || state.settings.default_agent || "claude";
  if (chosen === "claude") return "";
  const now = chosen === "either" && t.current_agent ? ` (${AGENT_NAMES[t.current_agent]})` : "";
  return `<span class="agent-mark" title="Done by ${esc(AGENT_NAMES[chosen])}${esc(now)}">${esc(AGENT_NAMES[chosen])}${esc(now)}</span>`;
}

function editHtml() {
  const t = detail.task;
  const locked = t.status === "running";
  const drafting = t.status === "drafting";
  const fixed = t.attempts > 0;
  // A failed draft: start from the template with the description in it.
  const prompt = t.prompt || (t.description ? templateWith(t.description) : "");
  const opt = (value, label, current) => `<option value="${value}"${String(current ?? "") === value ? " selected" : ""}>${label}</option>`;
  return `<form id="edit-form" data-id="${esc(t.id)}" class="edit">
    ${locked ? '<p class="note-box">The task is running; stop it to edit this. Its limits are in its Usage tab and can change at any time. ' + usageLink() + "</p>" : ""}
    ${drafting ? '<p class="note-box">Claude is writing the prompt. It can be edited once the draft is done.</p>' : ""}
    <label>Title <input name="title" value="${esc(t.title)}" ${locked || drafting ? "disabled" : ""}></label>
    <label>Prompt <textarea name="prompt" rows="16" ${locked || drafting ? "disabled" : ""}>${esc(prompt)}</textarea></label>
    <label>Project folder <input name="project_dir" value="${esc(t.project_dir)}" ${locked || fixed ? "disabled" : ""}>
      ${fixed ? '<small class="hint">Fixed once the task has run, because its branch depends on it.</small>' : ""}</label>
    <label>Start after <select name="after_task" ${locked || fixed ? "disabled" : ""}>
      ${opt("", t.in_git ? `No, start from ${esc(t.base_branch || "the current branch")}` : "No", t.after_task)}
      ${afterChoices(t.repo_root || t.project_dir, t.id, t.after_task).map((o) => opt(esc(o.id), esc(o.label), t.after_task)).join("")}
    </select></label>
    <div class="row">
      <label>Priority <select name="priority" ${locked ? "disabled" : ""}>${opt("1", "High", t.priority)}${opt("2", "Normal", t.priority)}${opt("3", "Low", t.priority)}</select></label>
      <label>Model <input name="model" value="${esc(t.model || "")}" placeholder="Default" ${locked ? "disabled" : ""}></label>
      <label>Effort <select name="effort" ${locked ? "disabled" : ""}>${opt("", "Default", t.effort)}${["low", "medium", "high", "xhigh", "max"].map((e) => opt(e, e, t.effort)).join("")}</select></label>
      <label>Continue the previous session <select name="resume_session" title="Whether a later attempt of the task continues the Claude session its previous attempt left (its agents too), or starts a new one; Default is the setting in Settings, Queue" ${locked ? "disabled" : ""}>${opt("", `Default (${state.settings.resume_session ? "yes" : "no"})`, t.resume_session)}${opt("1", "Yes", t.resume_session)}${opt("0", "No", t.resume_session)}</select></label>
      <label>Agent <select name="agent" title="Who does the task: Claude Code, OpenAI's Codex CLI, or either, whichever has usage left. Another agent starts a new session." ${locked ? "disabled" : ""}>${opt("", `Default (${esc(AGENT_NAMES[state.settings.default_agent] || "Claude")})`, t.agent)}${Object.entries(AGENT_NAMES).map(([v, l]) => opt(v, l, t.agent)).join("")}</select></label>
    </div>
    <p class="form-error" id="edit-error" hidden></p>
    <div class="actions"><button class="btn primary" type="submit" ${locked ? "disabled" : ""}>Save changes</button></div>
  </form>`;
}

// The tasks of the same repository (or folder) a task can start after.
function afterChoices(root, exceptId, current) {
  const sameRepo = (t) => (t.repo_root || t.project_dir) === root;
  const list = state.tasks.filter((t) => t.id !== exceptId && sameRepo(t));
  const names = { hold: "on hold", queued: "queued", running: "running", done: "done", attention: "needs attention" };
  const choices = list.map((t) => ({ id: t.id, label: `${numbered(t.id, t.title)} (${names[t.status] || t.status})` }));
  if (current && !choices.some((c) => c.id === current)) choices.push({ id: current, label: current });
  return choices;
}

async function renderLog(body) {
  if (!body.querySelector(".log")) {
    body.innerHTML = `<p class="hint" id="log-hint"><span id="log-which"></span><select id="log-run" aria-label="Attempt" hidden></select><span id="log-live"></span></p>
      <pre class="log" id="log"></pre>`;
    $("#log-run").addEventListener("change", (e) => {
      logState = { run: Number(e.target.value), offset: 0, text: "" };
      $("#log").textContent = "";
      pollLog();
    });
  }
  await pollLog();
}

// Which attempt the log is of; with several, a select of them.
function showLogHint(data) {
  const runs = detail ? detail.runs : [];
  const several = runs.length > 1;
  const select = $("#log-run");
  select.hidden = !several;
  $("#log-which").textContent = !data.run ? "The task has not run yet." : several ? "Attempt " : `Attempt log ${data.run}`;
  $("#log-live").textContent = !data.run ? "" : several ? (data.running ? " live" : "") : `${data.running ? ", live" : ""}.`;
  if (!several) return;
  const html = runs.map((r) => `<option value="${r.id}">${esc(when(r.started_at))}, ${esc(resultOf(r))}</option>`).join("");
  if (select.drawn !== html) {
    select.innerHTML = html;
    select.drawn = html;
  }
  select.value = String(data.run);
}

async function pollLog() {
  if (!openTaskId || openTab !== "log") return;
  const params = new URLSearchParams();
  const asked = logState;
  const from = asked.offset;
  if (asked.run) params.set("run", asked.run);
  if (from) params.set("offset", from);
  try {
    const data = await api("GET", `/api/tasks/${encodeURIComponent(openTaskId)}/log?${params}`);
    // Another attempt was chosen, or another answer was faster.
    if (logState !== asked || asked.offset !== from) return;
    logState.run = data.run;
    logState.text += data.text;
    logState.offset = data.offset;
    logState.running = data.running;
    const el = $("#log");
    if (!el) return;
    const atBottom = el.scrollTop + el.clientHeight >= el.scrollHeight - 30;
    el.textContent = logState.text || "No log yet.";
    if (atBottom) el.scrollTop = el.scrollHeight;
    showLogHint(data);
  } catch (err) { /* try again on the next tick */ }
}

setInterval(() => { if (logState.running) pollLog(); }, 2000);

// --- the task's Usage tab (design section 3) ---------------------------------

const openAttempts = new Set(); // the attempts whose details are open
let openWhy = null; // the value whose explanation is open
const whyTexts = {}; // key -> the explanation of a value

const ESTIMATE = "An estimate: it includes what you used while the task worked.";
const USAGE_NOT_HOURS = "Usage, not hours: 1 is 100% of a window. Tasks stop at the common ceiling, so this can spread over more windows.";
const NOT_RECORDED = "Not known: the attempt is from before this was recorded, or nightshift's figures could not be read.";
const NOT_REPORTED = "Not known yet: nightshift has not reported it.";
const NO_TIME = "Not known: its waits were not recorded, or the computer slept during it.";
const FORECAST_RANGE = "About 3 of 5 tasks should end inside this range. It is learned from finished tasks only, so it is too low for long tasks.";
const SOME_MISSING = "What at least one attempt used is not known, so it was more.";

// A value with an explanation: a tooltip, and a click or a tap writes it below.
function why(key, label, text) {
  whyTexts[key] = text;
  return `<button type="button" class="why" data-why="${key}" data-key="why-${key}" title="${esc(text)}" aria-expanded="${openWhy === key}">${label}</button>`;
}

// The explanation that is open, when it belongs to a value of this part.
function whyLine(part) {
  return openWhy && openWhy.startsWith(part) && whyTexts[openWhy]
    ? `<p class="hint why-text">${esc(whyTexts[openWhy])}</p>` : "";
}

// What a task used of its agent's week, over all its attempts, or null when
// that is not known.
function usedThisWeek(task) {
  const live = (state.runner.tasks || []).find((r) => r.task_id === task.id);
  if (live && live.week_spent != null) return live.week_spent;
  const cache = detail.usage.agent === "codex" ? state.codex_usage : state.usage;
  const runs = cache && cache.usage && cache.usage.runs;
  if (!runs) return null;
  return Object.values(runs).filter((r) => r && r.key === task.id)
    .reduce((total, r) => total + (Number(r.week_spent) || 0), 0);
}

const canStillRun = (task) => !["done", "archived"].includes(task.status);

function limitRow(key, name, used, limit, text, explanation) {
  const part = used == null ? 0 : Math.min(100, (100 * used) / limit);
  return `<div class="limit-row"><span>${esc(name)}</span>
    <div class="meter-track"><div class="meter-fill${part >= 100 ? " over" : ""}" style="width: ${part}%"></div></div>
    ${why(key, esc(text), explanation)}</div>`;
}

function taskLimitsHtml(task) {
  if (task.status === "archived") return "";
  const { agent, windows, agents, has_window: hasWindow } = detail.usage;
  const most = Number(task.max_windows || state.settings.max_windows);
  const change = '<button class="btn small" type="button" data-limits="open" data-key="limits">Change</button>';
  if (!canStillRun(task)) {
    return `<h3>Limits</h3><div class="limit-end"><span>Limits if it runs again: ${pct1(task.budget ?? state.settings.budget)} of a week, ${plural(most, "window")}, ${task.use_leftover ? "uses" : "does not use"} what you leave unused</span>${change}</div>`;
  }
  const used = usedThisWeek(task);
  const either = (task.agent || state.settings.default_agent) === "either";
  const named = agent !== "claude" || either || agents.some((a) => a.agent !== agent);
  const counts = hasWindow
    ? "A window counts when it is over for the task and the task got at least half of it; smaller parts are added up. Run again starts a new count."
    : "This plan has no 5-hour window: every 5 hours of work count as one. Run again starts a new count.";
  return `<h3>Limits</h3>
    ${limitRow("limit-week", `This week${named ? `, ${AGENT_NAMES[agent]}` : ""}`, used, task.budget ?? state.settings.budget, ofBudget(task, used), used == null ? "Not known: the usage could not be read." : ESTIMATE)}
    ${limitRow("limit-windows", "Counted 5-hour windows", windows, most, `${windows} of ${most}`, counts)}
    ${whyLine("limit-")}
    ${task.status === "attention" && windows >= most ? "<p>The windows are used up. Run again starts a new count.</p>" : ""}
    <div class="limit-end"><span>Uses what you leave unused: ${task.use_leftover ? "yes" : "no"}</span>${change}</div>`;
}

function limitsFormHtml(task) {
  return `<h3>Limits</h3><form id="limits-form" data-id="${esc(task.id)}" novalidate>
    <label>Weekly budget, % <input name="budget" type="number" min="0.1" max="100" step="any" value="${esc(task.budget ?? "")}" placeholder="Default (${esc(pct1(state.settings.budget))})"></label>
    <label>Max 5-hour windows <input name="max_windows" type="number" min="1" step="1" value="${esc(task.max_windows || "")}" placeholder="Default (${esc(state.settings.max_windows)})"></label>
    <label class="inline"><input name="use_leftover" type="checkbox" ${task.use_leftover ? "checked" : ""}> Use what I leave unused</label>
    <div class="limits-actions"><button class="btn small primary" type="submit">Save</button>
      <button class="btn small ghost" type="button" data-limits="close">Cancel</button></div>
    <small class="hint">An empty field is the default: ${esc(pct1(state.settings.budget))} of a week, ${esc(plural(Number(state.settings.max_windows), "window"))}.</small>
  </form>`;
}

function closeLimits() {
  $("#limits-form").remove();
  renderPanel();
  const change = $('[data-limits="open"]');
  if (change) change.focus();
}

async function saveLimits(form) {
  if (!form.reportValidity()) return;
  // Only what was changed here: the rest may have changed elsewhere meanwhile.
  const changes = {};
  for (const input of [form.budget, form.max_windows]) {
    if (input.value !== input.defaultValue) changes[input.name] = input.value;
  }
  const leftover = form.use_leftover;
  if (leftover.checked !== leftover.defaultChecked) changes.use_leftover = leftover.checked;
  if (Object.keys(changes).length
      && !(await act(api("PATCH", `/api/tasks/${encodeURIComponent(form.dataset.id)}`, changes), "Limits saved."))) return;
  if (!form.isConnected) return;
  form.remove(); // so that drawing the panel again does not keep it
  await loadDetail();
  const change = $('[data-limits="open"]');
  if (change) change.focus();
}

// A percent of a window or a week: whole points, below 1 with a decimal.
const points = (v) => (v < 1 ? Math.round(v * 10) / 10 : Math.round(v));

// "~34%" of a 5-hour window, or above that "~3.1 windows".
const windowCell = (v) => (points(v) > 100 ? `~${(v / 100).toFixed(1)} windows` : `~${points(v)}%`);

// The figures of one agent: a line of values, or "" when none is known.
function usedParts(a, weekInLimits) {
  const parts = [];
  const add = (name, total, text, explanation) => {
    const label = total.value == null ? "-" : `${total.missing ? "at least " : ""}${text(total.value)[0]}`;
    const about = total.value == null ? NOT_RECORDED : `${explanation}${total.missing ? ` ${SOME_MISSING}` : ""}`;
    parts.push({ known: total.value != null, html: `<span>${why(`used-${a.agent}-${name}`, label, about)} ${total.value == null ? text(0)[1] : text(total.value)[1]}</span>` });
  };
  if (a.has_window) {
    add("window", a.window, (v) => (points(v) > 100 ? [`~${(v / 100).toFixed(1)}`, "full 5-hour windows"] : [`~${points(v)}%`, "of a 5-hour window"]), USAGE_NOT_HOURS);
  }
  if (!weekInLimits) add("week", a.week, (v) => [`~${pct1(v)}`, "of a week"], ESTIMATE);
  return parts.some((p) => p.known) ? parts.map((p) => p.html).join("") : "";
}

// "~10-25%" or "~0.6-1.8", and of what it is.
function rangeText(r) {
  const unit = r.unit === "windows" ? "" : "%";
  return [`~${r.low === r.high ? r.low : `${r.low}-${r.high}`}${unit}`, { window: "of a 5-hour window", windows: "full 5-hour windows", week: "of a week" }[r.unit]];
}

// Before the first start: what the task will probably use.
function forecastHtml(task) {
  const f = detail.usage.forecast;
  if (!f) return '<h3>Used</h3><p class="hint">It never ran.</p>';
  const whose = f.agent === "claude" ? "" : `${AGENT_NAMES[f.agent]} `;
  let text = "No forecast yet: no attempt has recorded how much of the limits its tokens were.";
  if (f.tasks < f.needed) text = `No forecast yet: it needs ${f.needed} finished ${whose}tasks with recorded usage, there ${f.tasks === 1 ? "is" : "are"} ${f.tasks}.`;
  if (!f.range) return `<h3>Forecast</h3><p>${text}</p>`;
  const [range, of] = rangeText(f.range);
  const either = (task.agent || state.settings.default_agent) === "either";
  return `<h3>Forecast</h3><p>${either ? `With ${AGENT_NAMES[f.agent]} it will` : "Will"} probably use ${why("used-forecast", range, FORECAST_RANGE)} ${of} (from ${f.tasks} finished ${whose}tasks${f.own ? `, ${f.own} of this project` : ""}).</p>${whyLine("used-")}`;
}

// What was forecast at the first start, and whether it came true.
function expectedHtml() {
  const e = detail.usage.expected;
  if (!e) return "";
  const [range, of] = rangeText(e);
  // Next to a percent of a window the unit is clear.
  const used = detail.usage.agents[0].window.value;
  const clear = e.unit === "window" && used != null && points(used) <= 100;
  let result = { less: "less than expected", within: "within the range", more: "more than expected" }[e.result];
  if (!e.finished) result = { within: "within the range so far", more: "already more so far" }[e.result];
  return `<p>Expected ${why("used-expected", range, FORECAST_RANGE)}${clear ? "" : ` ${of}`}${result ? `: ${result}` : ""}${result && e.later ? ", up to the first time it was done" : ""}</p>`;
}

function usedHtml(task) {
  const { runs, usage } = detail;
  if (!runs.length) return forecastHtml(task);
  const running = runs.find((r) => r.ended_at == null);
  const done = usage.worked;
  let worked = "";
  if (running) worked = `${done.missing ? "at least " : ""}<span data-worked="${esc(task.id)}" data-since="${running.started_at}" data-plus="${done.value || 0}">${duration((done.value || 0) + workedOf(task.id, running.started_at))}</span>`;
  else if (done.value != null) worked = `${done.missing ? "at least " : ""}${duration(done.value)}`;
  const several = usage.agents.length > 1;
  const lines = usage.agents.map((a) => {
    // The same figure as in Limits, when Limits shows one. Next to another
    // agent it stays when it is all there is to say of this one.
    const same = a.this_week && a.agent === usage.agent && canStillRun(task) && usedThisWeek(task) != null
      && (a.has_window || !several);
    const parts = usedParts(a, same);
    return parts && `<div class="used-line">${several ? `<span>${AGENT_NAMES[a.agent]}:</span>` : ""}${parts}</div>`;
  });
  if (!worked && !lines.some(Boolean)) return `<h3>Used</h3><p class="hint">What it used was not recorded: it ran before that was kept.</p>`;
  const time = `<span>Worked ${done.missing ? why("used-worked", worked || "-", NO_TIME) : worked}</span>`;
  const figures = several ? `<div class="used-line">${time}</div>${lines.join("")}`
    : `<div class="used-line">${time}${lines[0].replace(/^<div class="used-line">|<[/]div>$/g, "")}</div>`;
  return `<h3>Used</h3>${figures}${expectedHtml()}${whyLine("used-")}`;
}

const resultOf = (r) => (r.ended_at == null ? "running" : r.result || "-");

// The exit code, session and (when asked for) agent of an attempt.
function attemptDetails(r, withAgent) {
  const parts = [];
  if (r.ended_at != null) parts.push(`exit code ${r.exit_code ?? why(`a${r.id}-exit`, "-", "None: the service stopped while the attempt ran.")}`);
  const note = r.session_note ? (r.session === "continued" ? `Continued the session ${r.session_note}.` : `Started a new session: ${r.session_note}.`) : "";
  parts.push(`session ${!r.session ? why(`a${r.id}-session`, "-", "Not recorded for an attempt from this long ago.") : note ? why(`a${r.id}-session`, esc(r.session), note) : esc(r.session)}`);
  if (withAgent) parts.push(`agent ${esc(AGENT_NAMES[r.agent || "claude"] || r.agent)}`);
  return parts.join(", ");
}

function logButton(r) {
  return `<button class="btn small" type="button" data-log="${r.id}" data-key="log-${r.id}">Log</button>`;
}

function attemptsHtml(task) {
  const { runs, usage } = detail;
  if (!runs.length) return "";
  if (runs.length === 1) {
    const r = runs[0];
    return `<h3>Attempt</h3><div class="limit-end"><span>Started ${esc(when(r.started_at))}, ${esc(resultOf(r))}, ${attemptDetails(r, (r.agent || "claude") !== "claude")}</span>${logButton(r)}</div>${whyLine(`a${r.id}-`)}`;
  }
  const windowed = new Set(usage.agents.filter((a) => a.has_window).map((a) => a.agent));
  const rows = runs.map((r) => {
    const live = r.ended_at == null;
    const cell = (name, value, text, reason) => (value == null ? why(`a${r.id}-${name}`, "-", reason) : text(value));
    const missing = live ? NOT_REPORTED : NOT_RECORDED;
    const worked = live
      ? `<span data-worked="${esc(task.id)}" data-since="${r.started_at}" data-plus="0">${duration(workedOf(task.id, r.started_at))}</span>`
      : cell("worked", r.worked, duration, NO_TIME);
    const inWindow = windowed.has(r.agent || "claude") ? cell("window", r.window_spent, windowCell, missing)
      : cell("window", null, null, "This plan has no 5-hour window.");
    const open = openAttempts.has(r.id);
    const unknown = !live && r.worked == null && r.window_spent == null && r.spent == null;
    return `<tr data-attempt="${r.id}"${unknown ? ' class="unknown"' : ""}><td><button type="button" class="open-attempt" aria-expanded="${open}" data-key="attempt-${r.id}">${esc(when(r.started_at))}</button></td>
      <td data-label="worked">${worked}</td>${windowed.size ? `<td data-label="5-hour window">${inWindow}</td>` : ""}
      <td data-label="week">${cell("week", r.spent, (v) => `~${pct1(v)}`, missing)}</td>
      <td>${esc(resultOf(r))}</td><td>${logButton(r)}</td></tr>
      ${open || whyLine(`a${r.id}-`) ? `<tr class="attempt-more"><td colspan="6">${open ? `<p>${attemptDetails(r, true).replace(/^./, (c) => c.toUpperCase())}</p>` : ""}${whyLine(`a${r.id}-`)}</td></tr>` : ""}`;
  }).join("");
  return `<h3>Attempts</h3><table class="attempts"><thead><tr><th>Started</th><th>Worked</th>${windowed.size ? "<th>5-hour window</th>" : ""}<th>Week</th><th>Result</th><th></th></tr></thead><tbody>${rows}</tbody></table>`;
}

// Only the parts that changed are drawn again, never the limits while they are
// being edited, so what is typed, opened or focused stays.
function renderTaskUsage(body) {
  const task = detail.task;
  const limits = ["limits", taskLimitsHtml(task)];
  const used = ["used", usedHtml(task)];
  const parts = [...(canStillRun(task) ? [limits, used] : [used, limits]), ["attempts", attemptsHtml(task)]].filter(([, html]) => html);
  const active = document.activeElement;
  const key = body.contains(active) && active.dataset.key;
  const form = $("#limits-form", body);
  const editing = form && form.dataset.id === task.id && limits[1] ? form.parentElement : null;
  const order = parts.map(([name]) => name).join(" ");
  let box = $("#task-usage", body);
  if (!box || box.dataset.id !== task.id || box.dataset.order !== order) {
    body.innerHTML = `<div id="task-usage" data-id="${esc(task.id)}" data-order="${order}">${parts.map(([name]) => `<section data-part="${name}"></section>`).join("")}</div>`;
    box = $("#task-usage", body);
    if (editing) $('[data-part="limits"]', box).replaceWith(editing);
  }
  for (const [name, html] of parts) {
    const section = $(`[data-part="${name}"]`, box);
    if (section === editing || section.drawn === html) continue;
    section.innerHTML = html;
    section.drawn = html;
  }
  if (document.activeElement === active) return;
  if (editing && editing.contains(active)) active.focus();
  else if (key) {
    const again = $(`[data-key="${key}"]`, body);
    if (again) again.focus();
  }
}

// A click in the tab; true when it was for something of its own.
function usageClick(target) {
  const limits = target.closest("[data-limits]");
  if (limits && limits.dataset.limits === "close") {
    closeLimits();
    return true;
  }
  if (limits) {
    const section = $('[data-part="limits"]');
    section.innerHTML = limitsFormHtml(detail.task);
    section.drawn = null;
    $("#limits-form").budget.focus();
    return true;
  }
  const explained = target.closest("[data-why]");
  if (explained) {
    openWhy = openWhy === explained.dataset.why ? null : explained.dataset.why;
    renderPanel();
    return true;
  }
  const attempt = target.closest("[data-attempt]");
  if (attempt && !target.closest("[data-log]")) {
    const id = Number(attempt.dataset.attempt);
    if (!openAttempts.delete(id)) openAttempts.add(id);
    renderPanel();
    return true;
  }
  return false;
}

async function renderChanges(body) {
  const { task, files } = detail;
  if (!task.branch) {
    body.innerHTML = `<p class="hint">${task.in_git ? "No branch yet: the task has not run." : "Not a git repository, so there is no branch to compare."}</p>`;
    return;
  }
  const rows = files.map((f) => `<tr><td class="mono">${esc(f.file)}</td><td>${f.added ?? "bin"}</td><td>${f.removed ?? ""}</td></tr>`).join("");
  body.innerHTML = `<section><h3>${files.length} file${files.length === 1 ? "" : "s"} changed</h3>
    ${files.length ? `<table><tr><th>File</th><th>Added</th><th>Removed</th></tr>${rows}</table>` : ""}</section>
    <section><h3>Diff</h3><pre class="diff" id="diff">Loading...</pre></section>`;
  try {
    const text = await api("GET", `/api/tasks/${encodeURIComponent(task.id)}/diff`);
    $("#diff").innerHTML = text ? text.split("\n").map((line) => {
      let cls = "";
      if (line.startsWith("+") && !line.startsWith("+++")) cls = "add";
      else if (line.startsWith("-") && !line.startsWith("---")) cls = "del";
      else if (line.startsWith("@@")) cls = "hunk";
      return cls ? `<span class="${cls}">${esc(line)}</span>` : esc(line);
    }).join("\n") : "No changes yet.";
  } catch (err) {
    $("#diff").textContent = err.message;
  }
}

function setupPanel() {
  // The page can get or lose its scrollbar while the panel is open.
  window.addEventListener("resize", fitPage);
  new ResizeObserver(fitPage).observe(document.body);
  $("#panel-close").addEventListener("click", closePanel);
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && !$("#panel").hidden && !document.querySelector("dialog[open]")) closePanel();
  });
  $("#panel-tabs").addEventListener("click", (e) => {
    const b = e.target.closest("button[data-tab]");
    if (!b) return;
    showTab(b.dataset.tab);
  });
  $("#panel-body").addEventListener("click", async (e) => {
    const action = e.target.closest("[data-action]");
    const copy = e.target.closest("[data-copy]");
    const log = e.target.closest("[data-log]");
    const link = e.target.closest("[data-open-tab]");
    if (link) return showTab(link.dataset.openTab);
    if (openTab === "usage" && usageClick(e.target)) return;
    const settle = e.target.closest("[data-settle]");
    if (settle) return settleDecision(settle);
    const answers = e.target.closest("[data-answers]");
    if (answers) return saveAnswers(answers.dataset.answers === "queue");
    const resolve = e.target.closest("[data-resolve]");
    if (resolve) {
      const result = await act(api("POST", `/api/tasks/${encodeURIComponent(openTaskId)}/action`,
        { action: "resolve", with: resolve.dataset.resolve || null }));
      if (result) toast(`Queued "${numbered(result.task.id, result.task.title)}".`);
      return loadDetail();
    }
    const startAfter = e.target.closest("[data-start-after]");
    if (startAfter) {
      await act(api("PATCH", `/api/tasks/${encodeURIComponent(openTaskId)}`, { after_task: startAfter.dataset.startAfter }),
        "It now starts after that task.");
      return loadDetail();
    }
    if (copy) {
      try { await navigator.clipboard.writeText(copy.dataset.copy); toast("Copied."); }
      catch (err) { toast("Copy failed; select the text instead."); }
    }
    if (log) {
      logState = { run: Number(log.dataset.log), offset: 0, text: "" };
      showTab("log");
    }
    if (!action) return;
    const name = action.dataset.action;
    if (name === "write") {
      showTab("edit");
      selectHint($("#edit-form").prompt);
      return;
    }
    if (name === "merge") return mergeBranch();
    if (name === "pause" || name === "resume") {
      if (await (name === "pause" ? pauseTask : resumeTask)(openTaskId)) loadDetail();
      return;
    }
    if (name === "run-now") {
      if (await runTaskNow(openTaskId)) loadDetail();
      return;
    }
    if (name === "delete" && !confirm("Delete this task? Its branch is kept; the task and its history are removed.")) return;
    if (name === "delete-branch" && !confirm("Delete the branch and its worktree? Commits that are not merged are lost.")) return;
    const messages = { redraft: "Claude is writing the prompt again.", "run-next": "Runs next.", hold: "Put on hold.", queue: "Added to the queue.", retry: "Back in the queue.", fresh: "The next attempt starts a new session.", archive: "Archived.", delete: "Deleted.", "delete-branch": "Branch deleted." };
    const result = await act(api("POST", `/api/tasks/${encodeURIComponent(openTaskId)}/action`, { action: name }), messages[name]);
    if (!result) return;
    if (name === "delete" || name === "archive") closePanel();
    else loadDetail();
  });
  $("#panel-body").addEventListener("keydown", (e) => {
    if (e.key === "Escape" && e.target.closest("#limits-form")) {
      e.stopPropagation(); // only the form closes, not the panel
      closeLimits();
      return;
    }
    if (e.key === "Enter" && e.target.matches("[data-q]")) {
      e.preventDefault();
      saveAnswers(false);
    }
  });
  $("#panel-body").addEventListener("submit", async (e) => {
    if (e.target.id === "limits-form") {
      e.preventDefault();
      saveLimits(e.target);
      return;
    }
    if (e.target.id !== "edit-form") return;
    e.preventDefault();
    const form = new FormData(e.target);
    const changes = {};
    for (const [k, v] of form.entries()) {
      const before = detail.task[k];
      if (String(before ?? "") !== String(v)) changes[k] = v;
    }
    if (!Object.keys(changes).length) return toast("Nothing changed.");
    const problem = "prompt" in changes ? templateProblem(changes.prompt) : "";
    if (problem) {
      const box = $("#edit-error");
      box.textContent = problem;
      box.hidden = false;
      return;
    }
    try {
      await api("PATCH", `/api/tasks/${encodeURIComponent(openTaskId)}`, changes);
      toast("Saved.");
      $("#panel-body").innerHTML = "";
      // The saved task first: refresh() draws the panel again, and from the
      // old detail it would put the old values back into the form.
      await loadDetail();
      await refresh();
    } catch (err) {
      const box = $("#edit-error");
      box.textContent = err.message;
      box.hidden = false;
    }
  });
}

// --- new task ---------------------------------------------------------------

// The form has two steps: 1, what to do (project, description and the
// task's settings), then Add, and Claude writes the prompt in the
// background; 2, only with "Write it myself": the prompt and the title.
const newTask = { project: null };

function showStep(step) {
  for (const el of $$("#new-form [data-step]")) el.hidden = el.dataset.step !== String(step);
  for (const li of $$("#new-form [data-step-mark]")) {
    li.classList.toggle("current", li.dataset.stepMark === String(step));
    li.classList.toggle("done", Number(li.dataset.stepMark) < step);
  }
  $("#new-error").hidden = true;
}

function currentStep() {
  return $('#new-form .sheet-body[data-step="2"]').hidden ? 1 : 2;
}

async function openNewTask(status) {
  const form = $("#new-form");
  form.reset();
  newTask.project = null;
  form.status.value = status || "queued";
  modelPicker(form.model, defaultModelLabel());
  updateSubmitLabel();
  $("#project-info").textContent = "";
  $("#base-branch-wrap").hidden = true;
  resetCommit("", false);
  showStep(1);
  let last = "";
  try { last = localStorage.getItem("backlog.lastProject") || ""; } catch (err) { /* private mode */ }
  form.project_dir.value = last;
  $("#new-dialog").showModal();
  if (last) {
    checkProject();
    form.description.focus();
  } else {
    form.project_dir.focus();
  }
  loadProjects();
}

function updateSubmitLabel() {
  const hold = $("#new-form").status.value === "hold";
  for (const id of ["#new-add", "#new-submit"]) $(id).textContent = hold ? "Put on hold" : "Add to the queue";
}

// Unsaved work in the form, so closing it asks first.
function formHasWork() {
  const form = $("#new-form");
  const prompt = form.prompt.value.trim();
  const untouched = ["", (state.settings.prompt_template || "").trim()];
  return Boolean(form.description.value.trim()) || !untouched.includes(prompt);
}

// --- the project folder picker ---

const picker = { projects: [], folders: new Map(), items: [], active: -1, seq: 0, home: "" };

// The path as it is shown: the home folder as ~.
function tilde(path) {
  const home = picker.home;
  if (home && (path === home || path.startsWith(home + "/"))) return "~" + path.slice(home.length);
  return path;
}

function baseName(path) {
  const parts = path.replace(/\/+$/, "").split("/");
  return parts.pop() || "/";
}

function parentPath(path) {
  const trimmed = path.replace(/\/+$/, "");
  return trimmed.slice(0, trimmed.lastIndexOf("/")) || "/";
}

async function loadProjects() {
  try {
    const data = await api("GET", "/api/projects");
    picker.home = data.home || "";
    picker.projects = [
      ...data.recent.map((path) => ({ path, group: "Recent" })),
      ...data.folders.map((path) => ({ path, group: "Projects" })),
    ];
  } catch (err) { picker.projects = []; }
  picker.folders.clear();
  if (!$("#picker-pop").hidden) renderPicker();
}

function subfolders(dir) {
  if (!picker.folders.has(dir)) {
    picker.folders.set(dir, api("GET", `/api/folders?path=${encodeURIComponent(dir)}`)
      .then((data) => data.folders).catch(() => []));
  }
  return picker.folders.get(dir);
}

// Typing a path browses its folder; anything else filters the projects.
async function pickerItems(query) {
  if (query.startsWith("/") || query.startsWith("~")) {
    const cut = query.lastIndexOf("/");
    const dir = cut >= 0 ? query.slice(0, cut + 1) : query + "/";
    const prefix = cut >= 0 ? query.slice(cut + 1).toLowerCase() : "";
    const folders = await subfolders(dir);
    return {
      browsing: true,
      prefix,
      items: folders
        .filter((f) => baseName(f.path).toLowerCase().startsWith(prefix))
        .map((f) => ({ path: f.path, project: f.project, group: `Folders in ${tilde(dir)}` })),
    };
  }
  const words = query.toLowerCase().split(/\s+/).filter(Boolean);
  const items = picker.projects.filter((p) => words.every((w) => p.path.toLowerCase().includes(w)));
  if (words.length) {
    // Folders whose own name matches come first.
    const named = (p) => baseName(p.path).toLowerCase().includes(words[0]);
    items.sort((a, b) => named(b) - named(a));
    for (const item of items) item.group = "Matching projects";
  }
  return { browsing: false, prefix: query, items: items.slice(0, 200) };
}

async function renderPicker(keepActive) {
  const input = $("#project-input");
  const seq = ++picker.seq;
  const found = await pickerItems(input.value.trim());
  if (seq !== picker.seq) return;
  picker.items = found.items;
  picker.browsing = found.browsing;
  if (!keepActive) picker.active = found.items.length && found.prefix ? 0 : -1;
  const pop = $("#picker-pop");
  const list = $("#picker-list");
  let group = null;
  let html = "";
  found.items.forEach((item, i) => {
    if (item.group !== group) {
      group = item.group;
      html += `<li class="picker-group" role="presentation">${esc(group)}</li>`;
    }
    html += `<li role="option" id="pick-${i}" data-index="${i}"
        aria-selected="${i === picker.active}" class="${i === picker.active ? "active" : ""}">
      <span class="name">${esc(baseName(item.path))}</span>
      <span class="where">${esc(tilde(parentPath(item.path)))}</span>
      ${item.project ? '<span class="tag">project</span>' : ""}</li>`;
  });
  if (!found.items.length) {
    html = `<li class="picker-empty" role="presentation">${found.browsing
      ? "No folders here."
      : picker.projects.length ? "No project matches." : "No projects found yet. Type a path, for example /home/ or ~/."}</li>`;
  }
  list.innerHTML = html;
  list.classList.toggle("browsing", found.browsing);
  pop.hidden = false;
  input.setAttribute("aria-expanded", "true");
  if (picker.active >= 0) {
    input.setAttribute("aria-activedescendant", `pick-${picker.active}`);
    $(`#pick-${picker.active}`).scrollIntoView({ block: "nearest" });
  } else {
    input.removeAttribute("aria-activedescendant");
  }
}

function closePicker() {
  picker.seq++;
  $("#picker-pop").hidden = true;
  $("#project-input").setAttribute("aria-expanded", "false");
}

function choosePath(path) {
  const input = $("#project-input");
  input.value = path;
  closePicker();
  checkProject();
  $("#new-form").description.focus();
}

function setupPicker() {
  const input = $("#project-input");
  const list = $("#picker-list");
  input.addEventListener("focus", () => renderPicker());
  input.addEventListener("input", () => renderPicker());
  input.addEventListener("blur", () => {
    closePicker();
    if (input.value.trim() !== (newTask.project || "")) checkProject();
  });
  input.addEventListener("keydown", (e) => {
    const open = !$("#picker-pop").hidden;
    const n = picker.items.length;
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      if (!open) return renderPicker();
      if (!n) return;
      const step = e.key === "ArrowDown" ? 1 : -1;
      picker.active = picker.active < 0 ? (step > 0 ? 0 : n - 1) : Math.min(n - 1, Math.max(0, picker.active + step));
      renderPicker(true);
    } else if (e.key === "Enter") {
      e.preventDefault();
      if (open && picker.active >= 0) return choosePath(picker.items[picker.active].path);
      closePicker();
      checkProject();
    } else if (e.key === "Tab" && open && picker.browsing && picker.active >= 0 && !e.shiftKey) {
      e.preventDefault();
      const path = picker.items[picker.active].path;
      input.value = (input.value.trim().startsWith("~") ? tilde(path) : path) + "/";
      renderPicker();
    } else if (e.key === "Escape" && open) {
      e.preventDefault();
      e.stopPropagation();
      closePicker();
    }
  });
  // Keep the focus in the field while clicking the list.
  list.addEventListener("mousedown", (e) => e.preventDefault());
  list.addEventListener("click", (e) => {
    const li = e.target.closest("li[data-index]");
    if (li) choosePath(picker.items[Number(li.dataset.index)].path);
  });
}

// The tasks of the repository that are not merged yet: a new task starts
// without their work, so it should start after one it shares files with.
function showUnmerged(root) {
  const box = $("#unmerged");
  const names = { hold: "on hold", queued: "queued", running: "running", done: "done", attention: "needs attention", drafting: "drafting" };
  const open = root ? state.tasks.filter((t) => t.repo_root === root && !t.merged) : [];
  box.hidden = !open.length;
  if (!open.length) return;
  box.textContent = `${open.length === 1 ? "1 task of this project is" : `${open.length} tasks of this project are`} not merged yet: `
    + open.map((t) => `${numbered(t.id, t.title)} (${names[t.status] || t.status})`).join(", ")
    + ". The new task starts without their work: if it changes the same files as one of them, choose \"after\" that task in Start from.";
}

// Shows what kind of folder the project is; returns whether it exists.
async function checkProject() {
  const form = $("#new-form");
  const path = form.project_dir.value.trim();
  const info = $("#project-info");
  const wrap = $("#base-branch-wrap");
  newTask.project = path;
  info.className = "hint";
  resetCommit(path, false);
  $("#for-project").textContent = path ? `Project: ${tilde(path)}` : "";
  showUnmerged(null);
  if (!path) { info.textContent = ""; wrap.hidden = true; return false; }
  try {
    const data = await api("GET", `/api/project-info?path=${encodeURIComponent(path)}`);
    if (form.project_dir.value.trim() !== path) return data.exists;
    if (!data.exists) {
      info.textContent = "This folder does not exist.";
      info.className = "hint warn";
      wrap.hidden = true;
      return false;
    }
    if (!data.git) {
      info.textContent = "Not a git repository: the task will run in this folder itself, without a branch.";
      info.className = "hint warn";
      wrap.hidden = true;
      return true;
    }
    const select = $("#base-branch");
    const after = afterChoices(data.root, null, null);
    select.innerHTML = `<optgroup label="Branch">${data.branches.map((b) => `<option value="${esc(b)}"${b === data.branch ? " selected" : ""}>${esc(b)}</option>`).join("")}</optgroup>`
      + (after.length ? `<optgroup label="After a task (its branch, once it is done)">${after.map((o) => `<option value="after:${esc(o.id)}">${esc(o.label)}</option>`).join("")}</optgroup>` : "");
    wrap.hidden = !data.branches.length && !after.length;
    info.textContent = `Git repository. The task gets its own branch, starting from ${data.branch || "the current commit"}.`;
    showUnmerged(data.root);
    if (data.dirty) {
      info.textContent += " It has uncommitted changes: they are not part of the task's starting point, and merging the task's branch later can conflict with them.";
      info.className = "hint warn";
      resetCommit(path, true);
    }
    return true;
  } catch (err) {
    info.textContent = err.message;
    return false;
  }
}

// --- committing the project's changes first ("Commit now") ---

const commitNow = { path: "", busy: false };

// Shows the "Commit now" button for a repository with changes, closed.
function resetCommit(path, dirty) {
  commitNow.path = dirty ? path : "";
  $("#uncommitted").hidden = !dirty;
  $("#commit-open").hidden = false;
  $("#commit-box").hidden = true;
  $("#commit-message").value = "";
  $("#commit-error").hidden = true;
  updateCommitButton();
}

function updateCommitButton() {
  $("#commit-submit").disabled = commitNow.busy || !$("#commit-message").value.trim();
}

function showCommitError(message) {
  const box = $("#commit-error");
  box.textContent = message;
  box.hidden = !message;
}

async function loadChanges() {
  const path = commitNow.path;
  const data = await api("GET", `/api/project-changes?path=${encodeURIComponent(path)}`);
  if (path !== commitNow.path) return;
  $("#commit-where").textContent = data.branch
    ? `"Commit all changes" commits these on ${data.branch}, in ${tilde(data.root)}. Files that .gitignore lists stay out.`
    : "The repository has no branch checked out (a detached HEAD), so there is no branch to commit on.";
  const more = data.total - data.files.length;
  $("#changed-files").innerHTML = data.files.map((f) => `<li title="${esc(f.path)}"><span class="status">${esc(f.status)}</span> ${esc(f.path)}</li>`).join("")
    + (more > 0 ? `<li class="more">and ${more} more</li>` : "")
    + (data.total ? "" : '<li class="more">No uncommitted changes are left.</li>');
}

async function openCommit() {
  $("#commit-open").hidden = true;
  $("#commit-box").hidden = false;
  showCommitError("");
  $("#commit-where").textContent = "Reading the changes...";
  $("#changed-files").innerHTML = "";
  $("#commit-message").focus();
  try {
    await loadChanges();
  } catch (err) {
    showCommitError(err.message);
  }
}

function closeCommit() {
  $("#commit-box").hidden = true;
  $("#commit-open").hidden = false;
  showCommitError("");
  $("#commit-open").focus();
}

async function commitChanges() {
  const message = $("#commit-message").value.trim();
  if (!message || commitNow.busy) return;
  const button = $("#commit-submit");
  commitNow.busy = true;
  updateCommitButton();
  button.textContent = "Committing...";
  showCommitError("");
  try {
    const result = await api("POST", "/api/project-commit", { path: commitNow.path, message });
    toast(`Committed ${result.commit} on ${result.branch}.`);
    commitNow.busy = false;
    await checkProject();  // the warning goes away; the branch starts from the new commit
  } catch (err) {
    showCommitError(err.message);
    loadChanges().catch(() => {});
  } finally {
    commitNow.busy = false;
    button.textContent = "Commit all changes";
    updateCommitButton();
  }
}

function setupCommit() {
  $("#commit-open").addEventListener("click", openCommit);
  $("#commit-cancel").addEventListener("click", closeCommit);
  $("#commit-submit").addEventListener("click", commitChanges);
  $("#commit-message").addEventListener("input", updateCommitButton);
}

async function projectReady() {
  const form = $("#new-form");
  if (!form.project_dir.value.trim()) {
    showError("Choose the project folder first.");
    form.project_dir.focus();
    return false;
  }
  if (!(await checkProject())) {
    showError("The project folder does not exist.");
    form.project_dir.focus();
    return false;
  }
  return true;
}

function showError(message) {
  const box = $("#new-error");
  box.textContent = message;
  box.hidden = !message;
}

// Focus the prompt with its first hint selected, so typing replaces it.
function selectHint(field) {
  const hint = field.value.match(/^<.*>$/m);
  if (!hint) return field.focus();
  // Selecting before focusing makes the browser scroll the hint into view.
  field.blur();
  field.setSelectionRange(hint.index, hint.index + hint[0].length);
  field.focus();
}

// --- writing the prompt ---

// The prompt template with the description in place of its first hint.
function templateWith(description) {
  const template = state.settings.prompt_template || "";
  let text = template ? template.trimEnd() + "\n" : "";
  description = (description || "").trim();
  if (description) {
    const hint = text.match(/^<.*>$/m);
    text = hint ? text.replace(hint[0], () => description) : `${description}\n${text ? "\n" + text : ""}`;
  }
  return text;
}

async function writeMyself() {
  const form = $("#new-form");
  showError("");
  if (!(await projectReady())) return;
  if (!form.prompt.value.trim()) form.prompt.value = templateWith(form.description.value);
  showStep(2);
  selectHint(form.prompt);
}

// Why the prompt cannot be added yet, or "" when it can.
function templateProblem(prompt) {
  const template = state.settings.prompt_template || "";
  const lines = template.split("\n").map((l) => l.trim());
  const hints = new Set(lines.filter((l) => /^<.*>$/.test(l)));
  const headings = new Set(lines.filter((l) => l.startsWith("#")));
  const left = prompt.split("\n").map((l) => l.trim());
  const unchanged = left.filter((l) => hints.has(l));
  if (unchanged.length) {
    const n = unchanged.length;
    return `${n} ${n === 1 ? "hint" : "hints"} from the template ${n === 1 ? "is" : "are"} still there. Replace or delete each line in <angle brackets>.`;
  }
  if (!left.some((l) => l && !headings.has(l))) return "Write the task in the prompt.";
  return "";
}

// The task's settings from the form, ready to send.
function formData() {
  const form = $("#new-form");
  const data = Object.fromEntries(new FormData(form).entries());
  for (const k of Object.keys(data)) if (data[k] === "") delete data[k];
  data.use_leftover = form.use_leftover.checked;
  if ($("#base-branch-wrap").hidden) delete data.base_branch;
  if ((data.base_branch || "").startsWith("after:")) {
    data.after_task = data.base_branch.slice("after:".length);
    delete data.base_branch;
  }
  return data;
}

async function createTask(data, message) {
  try {
    await api("POST", "/api/tasks", data);
    try { localStorage.setItem("backlog.lastProject", data.project_dir); } catch (err) { /* private mode */ }
    $("#new-dialog").close();
    toast(message);
    await refresh();
  } catch (err) {
    showError(err.message);
  }
}

// Add from step 1: Claude writes the prompt in the background.
async function addDescribed() {
  const form = $("#new-form");
  showError("");
  if (!(await projectReady())) return;
  const data = formData();
  delete data.prompt;
  delete data.title;
  if (!data.description) {
    showError("Describe the task first, in a few sentences.");
    form.description.focus();
    return;
  }
  await createTask(data, "Added. Claude is writing the prompt.");
}

// Add from step 2: the prompt written by hand.
async function addTask() {
  const form = $("#new-form");
  const data = formData();
  delete data.description;
  const problem = templateProblem(data.prompt || "");
  if (problem) {
    showError(problem);
    selectHint(form.prompt);
    return;
  }
  await createTask(data, data.status === "hold" ? "Put on hold." : "Added to the queue.");
}

function setupNewTask() {
  for (const b of $$("[data-new]")) b.addEventListener("click", () => openNewTask(b.dataset.new));
  const form = $("#new-form");
  const dialog = $("#new-dialog");
  setupPicker();
  setupCommit();
  $("#new-add").addEventListener("click", addDescribed);
  $("#write-myself").addEventListener("click", writeMyself);
  $("#back").addEventListener("click", () => { showStep(1); form.description.focus(); });
  $("#new-submit").addEventListener("click", addTask);
  for (const radio of form.querySelectorAll('input[name="status"]')) radio.addEventListener("change", updateSubmitLabel);
  form.addEventListener("keydown", (e) => {
    // Enter in a one-line field must not close the form.
    if (e.key === "Enter" && e.target.matches("input:not([type=radio])")) e.preventDefault();
    if (e.key === "Enter" && e.target.id === "commit-message") commitChanges();
  });
  const discard = (e) => {
    if (formHasWork() && !confirm("Close the form and discard this task?")) e.preventDefault();
  };
  dialog.addEventListener("cancel", (e) => {
    if (!$("#picker-pop").hidden) { e.preventDefault(); closePicker(); return; }
    discard(e);
  });
  $('#new-form button[value="cancel"]').addEventListener("click", discard);
}

// --- settings ---------------------------------------------------------------

async function openSettings() {
  const form = $("#settings-form");
  const s = state.settings;
  form.reserve.value = s.reserve;
  form.budget.value = s.budget;
  form.window_limit.value = s.window_limit;
  form.window_margin.value = s.window_margin;
  form.week_margin.value = s.week_margin;
  form.codex_reserve.value = s.codex_reserve;
  form.default_agent.value = s.default_agent;
  form.away_enabled.checked = s.away_enabled;
  form.away_minutes.value = s.away_minutes;
  form.on_return.value = s.on_return;
  form.model.value = s.model;
  modelPicker(form.model, "Claude's default");
  form.effort.value = s.effort;
  form.draft_model.value = s.draft_model;
  form.draft_effort.value = s.draft_effort;
  form.max_windows.value = s.max_windows;
  form.parallel.value = s.parallel;
  form.resume_session.checked = s.resume_session;
  form.project_roots.value = s.project_roots.join("\n");
  form.tailscale_login.value = s.tailscale_login;
  form.prompt_template.value = s.prompt_template;
  $("#settings-error").hidden = true;
  showSettingsTab("usage");
  renderSettingsWarning();
  const p = state.presence;
  $("#presence-info").textContent = !p ? "" : p.detector
    ? `Detected: ${p.detector}. ${p.away_seconds ? `The screensaver has been on for ${duration(p.away_seconds)}.` : "The screensaver is off."}`
    : "No screensaver could be detected on this desktop, so starting when away does not work here.";
  $("#settings-dialog").showModal();
  loadExtraTasks();
  const phone = $("#phone-info");
  phone.textContent = "Checking Tailscale...";
  try {
    const info = await api("GET", "/api/phone");
    if (!info.backend) {
      phone.innerHTML = '<p class="hint">Tailscale is not installed or not running. Install it on this computer and your phone, log in to the same account, then run <span class="mono">claude-backlog install --phone</span>.</p>';
    } else if (info.backend !== "Running") {
      phone.innerHTML = `<p class="hint">Tailscale is ${esc(info.backend.toLowerCase())}. Start it with <span class="mono">tailscale up</span>, then run <span class="mono">claude-backlog install --phone</span>.</p>`;
    } else {
      if (!form.tailscale_login.value && info.login) form.tailscale_login.placeholder = info.login;
      phone.innerHTML = `<p>On your phone, open <a href="${esc(info.url)}">${esc(info.url)}</a> (after <span class="mono">claude-backlog install --phone</span>) and add it to the home screen.</p>
        <img src="/api/phone/qr.svg" alt="QR code of the phone address" width="168" height="168">`;
    }
  } catch (err) { phone.textContent = err.message; }
}

// What extra tasks near the end of a 5-hour window would have saved (design
// section 5, "Extra tasks near the end of a window"). Nothing starts them.
async function loadExtraTasks() {
  const box = $("#extra-tasks");
  try {
    const { agents } = await api("GET", "/api/extra-tasks");
    box.innerHTML = agents.map((a) => extraTasks(a, agents.length > 1)).join("");
  } catch (err) { box.innerHTML = `<p>${esc(err.message)}</p>`; }
}

function extraTasks(a, named) {
  const line = (named ? `${esc(AGENT_NAMES[a.agent])}. ` : "") + extraTasksLine(a);
  if (!a.list.length) return `<p>${line}</p>`;
  const result = { saved: "saved", moved: "moved forward", unknown: "not known" };
  const rows = a.list.map((w) => `<tr><td>${esc(when(w.at))}</td><td>${pct0(w.usage)}</td>
    <td>${w.left == null ? "not known" : pct0(w.left)}</td>
    <td>${w.gain == null ? result.unknown : `~${pct1(w.gain)} ${result[w.result]}`}</td></tr>`).join("");
  return `<details><summary><span>${line}</span></summary>
    <table><thead><tr><th>Extra task at</th><th>5 hours used then</th><th>Left at the reset</th><th>Of the week</th></tr></thead>
    <tbody>${rows}</tbody></table></details>`;
}

function extraTasksLine(a) {
  if (!a.windows) return "Nothing has been recorded so far.";
  const count = a.list.length;
  let text = `Last ${a.days === 1 ? "day" : `${a.days} days`}: ${plural(a.windows, "window")} with tasks. `;
  if (!count) return `${text}Extra tasks would have started in none.`;
  text += `Extra tasks would have started in ${count}`;
  if (a.unknown === count) return `${text}, but what was left at the reset is not known.`;
  text += ` and saved ~${pct1(a.saved)} of the week`;
  if (a.list.some((w) => w.result === "moved")) text += ` (~${pct1(a.moved)} more only moved forward)`;
  if (a.unknown) text += `. What ${a.unknown} of them would have saved is not known`;
  return `${text}.`;
}

function renderSettingsWarning() {
  const form = $("#settings-form");
  $("#settings-limit-warning").hidden = !littleRoom(form.reserve.value);
}

function showSettingsTab(name) {
  for (const b of $$("#settings-tabs [data-stab]")) {
    b.classList.toggle("active", b.dataset.stab === name);
    b.setAttribute("aria-selected", b.dataset.stab === name ? "true" : "false");
  }
  for (const page of $$("#settings-form [data-stab-page]")) page.hidden = page.dataset.stabPage !== name;
}

function setupSettings() {
  $("#open-settings").addEventListener("click", openSettings);
  $("#settings-tabs").addEventListener("click", (e) => {
    const b = e.target.closest("[data-stab]");
    if (b) showSettingsTab(b.dataset.stab);
  });
  $("#settings-form").addEventListener("input", (e) => {
    if (e.target.name === "reserve") renderSettingsWarning();
  });
  $("#settings-save").addEventListener("click", async () => {
    const form = $("#settings-form");
    // A field that is not valid may be on another tab: open that tab first.
    const bad = form.querySelector(":invalid:not(fieldset)");
    if (bad) showSettingsTab(bad.closest("[data-stab-page]").dataset.stabPage);
    if (!form.reportValidity()) return;
    const changes = {
      reserve: Number(form.reserve.value),
      budget: Number(form.budget.value),
      window_limit: Number(form.window_limit.value),
      window_margin: Number(form.window_margin.value),
      week_margin: Number(form.week_margin.value),
      codex_reserve: Number(form.codex_reserve.value),
      default_agent: form.default_agent.value,
      away_enabled: form.away_enabled.checked,
      away_minutes: Number(form.away_minutes.value),
      on_return: form.on_return.value,
      model: form.model.value,
      effort: form.effort.value,
      draft_model: form.draft_model.value,
      draft_effort: form.draft_effort.value,
      max_windows: Number(form.max_windows.value),
      parallel: Number(form.parallel.value),
      resume_session: form.resume_session.checked,
      project_roots: form.project_roots.value.split("\n").map((s) => s.trim()).filter(Boolean),
      tailscale_login: form.tailscale_login.value,
      prompt_template: form.prompt_template.value,
    };
    try {
      await api("PUT", "/api/settings", changes);
      $("#settings-dialog").close();
      toast("Settings saved.");
      await refresh();
    } catch (err) {
      const box = $("#settings-error");
      box.textContent = err.message;
      box.hidden = false;
    }
  });
  $("#template-reset").addEventListener("click", () => {
    $("#settings-form").prompt_template.value = state.default_prompt_template;
  });
  setupLimits();
  setupMarks();
  $("#away-toggle").addEventListener("change", (e) => {
    const on = e.target.checked;
    act(api("PUT", "/api/settings", { away_enabled: on }), on ? "Starts by itself when you are away." : "Starts only when you press Run now.");
  });
}

// --- run controls -----------------------------------------------------------

function setupRunControls() {
  $("#run-now").addEventListener("click", () => {
    const keep = state.runner.state !== "idle";
    act(api("POST", "/api/run", {}), keep ? "It keeps running when you come back." : "Started.");
  });
  $("#run-menu-btn").addEventListener("click", (e) => {
    e.stopPropagation();
    $("#run-menu").hidden = !$("#run-menu").hidden;
  });
  document.addEventListener("click", (e) => {
    if (!e.target.closest(".split")) $("#run-menu").hidden = true;
  });
  $("#run-until-go").addEventListener("click", () => {
    const until = $("#run-until").value;
    if (!until) return toast("Pick a time first.");
    $("#run-menu").hidden = true;
    act(api("POST", "/api/run", { until }), `Started. No new task after ${until}.`);
  });
  $("#stop").addEventListener("click", () => act(api("POST", "/api/stop", { now: false }), "Stops after this task."));
  $("#stop-now").addEventListener("click", () => {
    if (!confirm("Stop the running task now? It goes back to the queue and continues from its notes next time.")) return;
    act(api("POST", "/api/stop", { now: true }), "Stopping now.");
  });
}

// --- board events, tabs, live updates ---------------------------------------

function setupBoard() {
  $("#board").addEventListener("click", (e) => {
    const move = e.target.closest("[data-move]");
    const card = e.target.closest(".ticket");
    if (move && card) {
      e.stopPropagation();
      moveTask(card.dataset.id, move.dataset.move);
      return;
    }
    if (card) openTask(card.dataset.id, e.target.closest("[data-decisions]") ? "decisions" : "overview");
  });
  $("#board").addEventListener("keydown", (e) => {
    const card = e.target.closest(".ticket");
    if (card && (e.key === "Enter" || e.key === " ") && e.target === card) {
      e.preventDefault();
      openTask(card.dataset.id);
    }
  });
  $("#tabs").addEventListener("click", (e) => {
    const b = e.target.closest("button[data-col]");
    if (!b) return;
    for (const t of $$("#tabs button")) t.classList.toggle("active", t === b);
    for (const c of $$(".col")) c.classList.toggle("active", c.dataset.col === b.dataset.col);
    try { localStorage.setItem("backlog.tab", b.dataset.col); } catch (err) { /* private mode */ }
  });
  try {
    const tab = localStorage.getItem("backlog.tab");
    const button = tab && $(`#tabs button[data-col="${tab}"]`);
    if (button) button.click();
  } catch (err) { /* private mode */ }
}

async function refresh() {
  try {
    const data = await api("GET", "/api/state");
    data.receivedAt = Date.now();
    state = data;
    render();
    if (openTaskId && openTab !== "edit") loadDetail();
  } catch (err) {
    $("#status-line").textContent = `The board cannot reach the service: ${err.message}`;
  }
}

function listen() {
  const source = new EventSource("/api/events");
  let timer = null;
  source.addEventListener("change", () => {
    clearTimeout(timer);
    timer = setTimeout(refresh, 150);
  });
  source.onerror = () => {
    $("#status-line").textContent = "Connection to the service lost; reconnecting...";
  };
}

setupDragAndDrop();
setupResizing();
setupPanel();
setupNewTask();
setupSettings();
setupRunControls();
setupBoard();
refresh();
listen();
setInterval(refresh, 60000);
