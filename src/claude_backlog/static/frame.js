// The frame around the views: the menu with the limits, the header, the bar for
// warnings and the strip with the filters (design section 3, "The menu" and "The
// header").
"use strict";

// --- small menus -----------------------------------------------------------------

const lowWindow = matchMedia("(max-height: 480px)"); // the whole left panel scrolls (style.css)
let closeMenu = null; // closes the menu that is open

// A button that opens a menu under it. `fill` draws the menu each time, `closed` runs
// before it goes.
function setupMenu(button, menu, fill, closed) {
  button.addEventListener("click", (e) => {
    e.stopPropagation();
    const open = menu.hidden;
    if (closeMenu) closeMenu();
    if (!open || !state) return;
    menu.hidden = false;
    if (fill) fill();
    button.setAttribute("aria-expanded", "true");
    const first = $("input, button:not(:disabled)", menu);
    if (first) first.focus({ preventScroll: true });
    closeMenu = (focus = false) => {
      if (closed) closed();
      menu.hidden = true;
      button.setAttribute("aria-expanded", "false");
      closeMenu = null;
      if (focus) button.focus();
    };
  });
  menu.addEventListener("keydown", (e) => {
    if (e.key === "Escape" || e.key === "Tab") {
      if (e.key === "Escape") e.stopPropagation(); // the task's panel stays open
      if (closeMenu && (e.key === "Escape" || !$("input", menu))) closeMenu(true);
      return;
    }
    const step = { ArrowDown: 1, ArrowUp: -1 }[e.key];
    if (!step || e.target.tagName === "INPUT") return;
    e.preventDefault();
    const items = $$("button:not(:disabled)", menu);
    const at = items.indexOf(document.activeElement);
    items[(at + step + items.length) % items.length].focus();
  });
}

// --- the menu ------------------------------------------------------------------------

function renderSwitcher() {
  const chosen = project && projectOf(project);
  setHtml($("#project-button"), chosen
    ? `<span class="${projectClass(project)}"><i class="sq"></i></span><span class="truncate">${esc(chosen.name)}</span>${icon("down-small")}`
    : `${icon("folder")}<span class="truncate">All projects</span>${icon("down-small")}`);
  $("#project-button").title = project || "";
}

// How well the typed text fits a name, null when it does not: its characters must be in
// the name in this order. A character that follows the one before it counts most, then
// the beginning of the name, then that of a word. The best way to place them counts.
function fuzzyScore(name, typed) {
  const chars = [...name.normalize("NFC")];
  const lower = chars.map((c) => c.toLowerCase());
  const atStart = (i) => /[^\p{L}\p{N}\p{M}]/u.test(chars[i - 1]) || (/\p{Lu}/u.test(chars[i]) && /\p{Ll}/u.test(chars[i - 1]));
  const worth = chars.map((_, i) => (i === 0 ? 5 : atStart(i) ? 4 : 0));
  // For each place in the name: the best score with the last typed character there.
  let scores = null;
  for (const wanted of typed.normalize("NFC").toLowerCase().replace(/\s+/g, "")) {
    let before = scores ? -Infinity : 0; // the best place for the character before this one
    const last = scores;
    scores = lower.map((c, i) => {
      if (last && i) before = Math.max(before, last[i - 1]);
      return c === wanted ? Math.max(before + worth[i], last && i ? last[i - 1] + 6 : -Infinity) : -Infinity;
    });
  }
  const best = scores ? Math.max(...scores) : 0;
  return best === -Infinity ? null : best;
}

// The projects for the typed text, the best first. A whole name comes before a longer one;
// what is equal keeps its order.
function projectsFor(typed) {
  const whole = (p) => p.name.toLowerCase() === typed.toLowerCase();
  return state.projects.map((p) => ({ p, score: fuzzyScore(p.name, typed) })).filter(({ score }) => score !== null)
    .sort((a, b) => b.score - a.score || whole(b.p) - whole(a.p)).map(({ p }) => p);
}

const typedProject = () => $("#project-find").value.trim();
let markedProject = ""; // the folder of the marked row, "" for all projects

function projectMenuHtml(typed) {
  const item = (dir, label, count, title) => `<button type="button" class="menu-item" role="option" tabindex="-1" data-project="${esc(dir || "")}" aria-selected="${dir === project}" title="${esc(title)}">${label}${dir === project ? icon("tick") : ""}${count ? `<span class="count">${count}</span>` : ""}</button>`;
  const row = (p) => item(p.dir, `<span class="${projectClass(p.dir)}"><i class="sq"></i></span><span class="truncate">${esc(p.name)}</span>`,
    p.open, p.dir);
  if (typed) return projectsFor(typed).map(row).join("");
  const group = (name, projects) => (projects.length ? `<div role="group" aria-label="${name}"><p class="menu-label" role="presentation">${name}</p>${projects.map(row).join("")}</div>` : "");
  return item(null, `${icon("folder")}<span class="truncate">All projects</span>`, 0, "")
    + group("Active", state.projects.filter((p) => p.open)) + group("Idle", state.projects.filter((p) => !p.open));
}

const projectRows = () => $$("[data-project]", $("#project-list"));

// Draws the rows alone: the field keeps its text and the focus.
function drawProjects() {
  const typed = typedProject();
  setHtml($("#project-list"), projectMenuHtml(typed));
  const none = projectRows().length ? "" : "No project found.";
  if ($("#project-none").textContent !== none) $("#project-none").textContent = none; // it is read out
  markProject(markedProject);
}

// Marks the row of `dir`, or the first one when it is not there.
function markProject(dir) {
  const rows = projectRows();
  const marked = rows.find((row) => row.dataset.project === dir) || rows[0];
  markedProject = marked ? marked.dataset.project : "";
  rows.forEach((row, i) => {
    row.id = `project-row-${i}`;
    row.classList.toggle("active", row === marked);
  });
  if (marked) $("#project-find").setAttribute("aria-activedescendant", marked.id);
  else $("#project-find").removeAttribute("aria-activedescendant");
}

function showMarkedProject() {
  const rows = projectRows();
  const at = rows.findIndex((row) => row.dataset.project === markedProject);
  if (at > 0) rows[at].scrollIntoView({ block: "nearest" });
  else $("#project-list").scrollTop = 0;
}

// What is marked before a key moves it: the chosen project, or the best match.
function startProjects() {
  markedProject = typedProject() ? "" : project || "";
  drawProjects();
  showMarkedProject();
}

// The list lies over the page, so that the left panel does not scroll for it. It ends in
// the part of the window that is seen: the keyboard of a phone covers the rest.
function placeProjects() {
  if ($("#project-menu").hidden) return;
  const box = $("#project-box");
  const field = $("#switcher").getBoundingClientRect();
  const top = field.bottom + 4;
  const end = Math.min(innerHeight, visualViewport.offsetTop + visualViewport.height);
  box.style.left = `${field.left}px`;
  box.style.top = `${top}px`;
  box.style.width = `${field.width}px`;
  box.style.maxHeight = `${Math.max(110, Math.min(420, end - top - 8))}px`;
}

function setupSwitcher() {
  const menu = $("#project-menu");
  const input = $("#project-find");
  const list = $("#project-list");
  setupMenu($("#project-button"), menu, () => {
    input.value = "";
    $("#switcher").scrollIntoView({ block: "nearest" });
    // The panel does not scroll now (style.css); the place of its scrollbar stays.
    for (const panel of [$("#side"), $(".side-top")]) {
      panel.classList.toggle("had-bar", panel.offsetWidth - panel.clientWidth > 1); // 1: its border
      panel.classList.add("held");
    }
    $("#project-box").showPopover();
    placeProjects();
    startProjects();
  }, () => {
    $("#project-box").hidePopover();
    for (const panel of [$("#side"), $(".side-top")]) panel.classList.remove("held", "had-bar");
  });
  addEventListener("resize", placeProjects);
  for (const name of ["resize", "scroll"]) visualViewport.addEventListener(name, placeProjects);
  $("#side").addEventListener("transitionend", placeProjects); // on the phone it slides in
  input.addEventListener("input", startProjects);
  $("#project-close").addEventListener("click", () => closeMenu(true));
  input.addEventListener("keydown", (e) => {
    if (e.isComposing || e.ctrlKey || e.metaKey || e.altKey) return;
    const step = { ArrowDown: 1, ArrowUp: -1 }[e.key];
    const rows = projectRows();
    if (step && rows.length) {
      const at = rows.findIndex((row) => row.dataset.project === markedProject);
      markProject(rows[(at + step + rows.length) % rows.length].dataset.project);
      showMarkedProject();
    } else if (e.key === "Enter" && rows.length) chooseProject(markedProject);
    else if (e.key === "Tab") closeMenu(true); // and goes on from the button
    if (step || e.key === "Enter") e.preventDefault();
  });
  list.addEventListener("mousedown", (e) => e.preventDefault()); // the focus stays in the field
  list.addEventListener("mousemove", (e) => {
    const row = e.target.closest("[data-project]");
    if (!row || !(e.movementX || e.movementY)) return;
    markProject(row.dataset.project);
  });
  list.addEventListener("click", (e) => {
    const row = e.target.closest("[data-project]");
    if (row) chooseProject(row.dataset.project);
  });
}

function chooseProject(dir) {
  project = dir || null;
  memory.set("project", project);
  if (closeMenu) closeMenu(true);
  narrowed();
}

// What runs now, in words: next to how many tasks may run at once (`most`).
function parallelLine(most) {
  const running = state.runner.tasks || [];
  const waiting = running.filter((r) => r.waiting).length;
  const working = running.length - waiting;
  const parts = [working || !waiting ? `${working || "None"} running` : "", waiting ? `${waiting} waiting for a limit` : ""];
  // The number was lowered, or Run now on a task added to it.
  if (running.length > most) parts.push(most === 1 ? "no new one until they end" : `no new one until fewer than ${most} run`);
  return parts.filter(Boolean).join(", ");
}

// "Parallel tasks": the number with its two buttons, and what runs now under it.
function renderParallel() {
  const most = limitShown("parallel");
  const unsaved = "parallel" in proposed || "parallel" in saving;
  const number = $("#parallel-now");
  if (number.textContent !== String(most)) number.textContent = most; // it is read out when it changes
  number.classList.toggle("unsaved", unsaved);
  number.title = unsaved ? "Not saved yet" : "How many tasks the queue runs at once";
  for (const button of $$("[data-parallel-step]")) {
    // Not `disabled`: the button that has the focus would lose it.
    button.setAttribute("aria-disabled", parallelAfter(Number(button.dataset.parallelStep)) === most);
  }
  $("#parallel-line").textContent = parallelLine(most);
}

function renderMenu() {
  $("#version").textContent = `version ${state.version}`;
  renderSwitcher();
  if (!$("#project-menu").hidden) drawProjects();
  const waiting = state.tasks.filter((t) => t.needs).length;
  $("#inbox-badge").hidden = !waiting;
  $("#inbox-badge").textContent = waiting;
  $("#inbox-badge").title = `${plural(waiting, "task")} waiting for you`;
  const working = (state.runner.tasks || []).length;
  $("#live-dot").hidden = !working;
  $("#live-dot").classList.toggle("pulse", (state.runner.tasks || []).some((r) => !r.waiting));
  $("#live-dot").title = `${plural(working, "task")} running`;
  steadyPulses($("#nav"));
  $("#menu-status").innerHTML = statusLine();
  renderParallel();
  renderUsage();
  renderCodexUsage();
  setHtml($("#spend"), `<span>Cost today <strong>${money(state.spend.today)}</strong></span><span>7 days <strong>${money(state.spend.week)}</strong></span>`);
}

// --- what a control of the menu says next to itself ---------------------------------------

// A change in the menu is confirmed in a balloon at its control, and so is an error
// (design section 3, "The menu"). One for each control, by its key: the name of the
// setting, or "away".
const CONTROLS = { window_limit: "5 hours", keep: "Week", parallel: "Parallel tasks", away: "Start when away" };
const balloons = {}; // {el, at, error, timer}
const held = {}; // what a save said while its control was being changed again
const sentLast = {}; // the number of the last change that was sent

// What is told of a change: the lines, for how many milliseconds, and the reason of an error.
const saidFor = (ms, ...lines) => ({ lines: lines.filter(Boolean), ms });
const notSaved = (reason) => ({ lines: ["Not saved", reason], ms: 6000, error: reason });

// Can it be seen: not in the closed menu of the phone, nor behind a dialog.
function onScreen(el) {
  if ($("dialog[open]") || !el.getClientRects().length) return false;
  if (el.closest("#side") && isPhone() && !$("#app").classList.contains("side-open")) return false;
  const { top, bottom } = el.getBoundingClientRect();
  const scrolled = el.closest(lowWindow.matches ? "#side" : ".side-top");
  const box = scrolled ? scrolled.getBoundingClientRect() : { top: 0, bottom: innerHeight };
  return bottom >= box.top && top <= box.bottom;
}

// Over the control, or under it without room there, inside the menu or the window.
function placeBalloon({ el, at }) {
  const gap = 6;
  const control = at.getBoundingClientRect();
  const side = at.closest("#side");
  const { left, right } = side ? side.getBoundingClientRect() : { left: 0, right: innerWidth };
  el.style.maxWidth = `${Math.min(300, right - left - 2 * gap)}px`;
  const { offsetWidth: width, offsetHeight: height } = el;
  const middle = (control.left + control.right) / 2;
  const over = control.top - gap - height;
  el.style.left = `${Math.max(left + gap, Math.min(right - gap - width, middle - width / 2))}px`;
  el.style.top = `${over >= gap ? over : Math.min(control.bottom + gap, innerHeight - gap - height)}px`;
}

function dropBalloon(key) {
  if (!balloons[key]) return;
  clearTimeout(balloons[key].timer);
  balloons[key].el.remove();
  delete balloons[key];
}

const errorAway = (key, reason) => toast(`${CONTROLS[key]}: not saved. ${reason}`, { error: true });

// `at` gives the element that the balloon belongs to.
function showBalloon(key, at, { lines, ms, error }) {
  dropBalloon(key);
  const place = at();
  if (!onScreen(place)) {
    if (error) errorAway(key, error);
    return;
  }
  const el = element(`<div class="balloon${error ? " error" : ""}">${icon(error ? "cross" : "tick-circle")}<div>${lines.map((line) => `<p>${esc(line)}</p>`).join("")}</div></div>`);
  $("#balloons").append(el);
  balloons[key] = { el, at: place, error, timer: setTimeout(() => dropBalloon(key), ms) };
  placeBalloon(balloons[key]);
}

// Keeps the balloons at their controls, after a drawing, a scroll or a new size. One whose
// control is gone goes too; an error must not get lost.
function placeBalloons() {
  for (const [key, balloon] of Object.entries(balloons)) {
    if (onScreen(balloon.at)) {
      placeBalloon(balloon);
      continue;
    }
    dropBalloon(key);
    if (balloon.error) errorAway(key, balloon.error);
  }
}

const beingChanged = (key) => key in proposed || Boolean(drag && drag.key === key);

function showHeld(key) {
  if (!held[key] || beingChanged(key)) return;
  const { at, told } = held[key];
  delete held[key];
  showBalloon(key, at, told);
}

// Waits for a save and tells at the control how it went; gives whether it worked.
// `told` makes what is said when it did. Only the last change of a control has a word.
async function tellAt(key, at, saved, told) {
  const mine = sentLast[key] = (sentLast[key] || 0) + 1;
  delete held[key];
  dropBalloon(key);
  let result;
  let worked = true;
  try {
    await saved;
    result = told();
  } catch (err) {
    worked = false;
    result = notSaved(err.message);
  }
  if (sentLast[key] === mine) {
    held[key] = { at, told: result };
    showHeld(key);
  }
  return worked;
}

function setupBalloons() {
  addEventListener("resize", placeBalloons);
  document.addEventListener("scroll", placeBalloons, true);
}

// --- usage: the two bars and "keep for me" ----------------------------------------------

// When a "keep for me" set by hand leaves less than this many points of the week, the
// tasks get almost nothing until the weekly reset.
const LITTLE_ROOM = 10;

const littleRoom = (keep) => 100 - Number(keep) < LITTLE_ROOM;

// What is kept for the user now, in percent, and whether they set it by hand. Automatic
// is nightshift's plan; without a reading of the usage its value is not known (null).
function keepNow() {
  const { settings: s, usage } = state;
  if (s.keep != null) return { value: s.keep, manual: true };
  const sh = usage.usage && usage.usage.shares;
  return { value: sh && sh.mode === "auto" ? sh.kept : null, manual: false };
}

const keepPct = ({ value, manual }) => (value == null ? "-" : manual ? pct1(value) : pct0(value));
const keepHow = ({ manual }) => (manual ? "Set by you until the weekly reset" : "Automatic, goes down about 14% a day");

// The ceiling of the 5 hours with the settings `s`: on automatic it is the service's.
const windowCeiling = (s = state.settings) => s.window_limit ?? state.window_ceiling;
const windowByHand = () => state.settings.window_limit != null;
const windowHow = ({ manual }) => (manual ? "Set by you until you go back to automatic" : "Automatic, the next task waits while the usage is ahead of the clock");

// How much of the time of the 5 hours has passed, in percent: nightshift's figure, moved
// on evenly to the reset. Null without an open window.
function clockNow() {
  const { usage } = state.usage;
  const { clock, clock_at: at } = (usage && usage.next_task) || {};
  const resets = usage && usage.five_hour_resets;
  if (clock == null || !resets || nowSeconds() >= resets) return null;
  return clock + (100 - clock) * Math.min(1, Math.max(0, (nowSeconds() - at) / (resets - at)));
}

// The same for the week, which holds no task: from the reset alone.
function weekClockNow() {
  const resets = state.usage.usage && state.usage.usage.weekly_resets;
  if (!resets || nowSeconds() >= resets) return null;
  return Math.max(0, 100 - ((resets - nowSeconds()) / (7 * 86400)) * 100);
}

// What the clock of the 5 hours holds, for each agent's pool: {line, why}.
function clockWaits() {
  if (windowByHand()) return [];
  return Object.entries(state.runner.clock_held || {}).map(([agent, { code, starts_at: at, used, clock }]) => {
    const codex = agent === "codex";
    const next = codex ? "Next Codex task" : "Next task";
    if (code !== "ahead") return { line: `${next} waits for the usage`, why: `The ${codex ? "Codex " : ""}usage cannot be read now. It is asked for again every minute` };
    const pct = pct0(used) === pct0(clock) ? pct1 : pct0;
    return { line: `${next} starts at about ${when(at)}`, why: `${pct(used)} of the 5 hours ${codex ? "of Codex " : ""}is used, but only ${pct(clock)} of their time has passed` };
  });
}

// The value of the common limit `key` that holds now.
const limitNow = (key) => (key === "keep" ? keepNow().value : key === "window_limit" ? windowCeiling() : state.settings[key]);

// The limits the user moved with a handle, by the name of the setting: the values that
// are not sent yet, those on their way to the service, and the drag that is going on.
const proposed = {};
const saving = {}; // {value}, an object of its own for each save
let drag = null; // {key, x, width, from, before}

// Where the handle of `key` belongs without a new move, and where it is now.
const limitSet = (key) => (saving[key] ? saving[key].value : limitNow(key));
const limitShown = (key) => proposed[key] ?? limitSet(key);

// How much of the 5 hours is kept for the user with the ceiling `limit`, and the other
// way round. The setting is the ceiling, the page shows what is kept.
const windowKept = (limit) => Number((100 - limit).toFixed(4));

// The handles, by their settings: the least value (the most is 100), how a value
// is read out, and whether the value is measured from the right end of the bar. `kept`
// gives what is kept for the user, where the value is not that itself.
const MARKS = {
  window_limit: { min: 1, text: (value) => `Keep for me ${pct1(windowKept(value))}`, kept: windowKept },
  keep: { min: 0, text: (value) => `Keep for me ${pct1(value)}`, fromRight: true },
};

// The same two limits have an automatic mode: what holds now, as a text and whether the user
// set it by hand, how it is told, and their button and text under the bar.
const AUTOMATIC = {
  window_limit: {
    now: () => ({ manual: windowByHand(), text: MARKS.window_limit.text(windowCeiling()) }),
    how: windowHow, button: "#window-auto", text: "#window-now",
  },
  keep: {
    now: () => ({ manual: keepNow().manual, text: `Keep for me ${keepPct(keepNow())}` }),
    how: keepHow, button: "#keep-auto", text: "#keep-now",
  },
};

// From a value to its place on the bar in percent, and back.
const markPlace = (key, value) => (MARKS[key].fromRight ? 100 - value : value);

// The color of every bar of a usage limit, by its used percentage alone: green at 0,
// amber at 50, red at 100. It names the variables of the theme, so it changes with it.
function limitColor(pct) {
  const used = Math.min(100, Math.max(0, pct || 0));
  return used <= 50 ? `color-mix(in srgb, var(--limit-mid) ${used * 2}%, var(--limit-low))`
    : `color-mix(in srgb, var(--limit-full) ${(used - 50) * 2}%, var(--limit-mid))`;
}

// One bar: the window's usage and the reset.
function renderBar(name, pct, resets) {
  const row = $(`.meter-row[data-bar="${name}"]`);
  const known = pct != null;
  $(".meter-pct", row).textContent = known ? pct0(pct) : "-";
  const fill = $(".meter-fill", row);
  fill.style.width = known ? `${Math.min(100, pct)}%` : "0";
  fill.style.backgroundColor = limitColor(pct);
  const reset = $(".meter-reset", row);
  const over = resets <= nowSeconds(); // the percentage is from before it
  reset.textContent = known && resets ? (over ? `reset was ${whenShort(resets)}` : `resets in ${left(resets - nowSeconds())}`) : "";
  reset.title = known && resets && !over ? `Resets ${when(resets)}` : "";
}

// The handle of the common limit `key`, with its value until that is saved.
function renderHandle(key, hover) {
  const mark = $(`[data-mark="${key}"]`);
  const value = limitShown(key);
  const unsaved = key in proposed || key in saving;
  const bubble = $(".meter-value", mark.parentElement);
  mark.hidden = value == null;
  bubble.hidden = mark.hidden || !(unsaved || (drag && drag.key === key));
  if (mark.hidden) return;
  const { manual, text: now } = AUTOMATIC[key].now();
  const text = unsaved ? MARKS[key].text(value) : now;
  const place = markPlace(key, value);
  mark.style.left = `${place}%`;
  mark.classList.toggle("unsaved", unsaved);
  mark.classList.toggle("manual", manual);
  mark.title = unsaved ? `${text}: not saved yet.` : hover;
  mark.setAttribute("aria-valuenow", Math.round((MARKS[key].kept ? MARKS[key].kept(value) : value) * 10) / 10);
  mark.setAttribute("aria-valuetext", unsaved ? text : `${text}, ${manual ? "set by you" : "automatic"}`);
  // It stays inside the menu at both ends of the bar.
  bubble.style.left = `${Math.min(74, Math.max(26, place))}%`;
  bubble.textContent = text;
}

// The stripes at the end of a bar are what is kept now. The element is as
// long as the bar and this cuts it, so its ends are as round as those of the bar.
const keptCut = (value) => `inset(0 0 0 ${100 - value}%)`;

function renderStripes(name, kept) {
  const row = $(`.meter-row[data-bar="${name}"]`);
  const zone = $(".kept", row);
  zone.hidden = !kept;
  if (kept) zone.style.clipPath = keptCut(kept);
  // The text of the week is under the bars, not in its row.
  $(".kept-sign", name === "week" ? $("#keep-now") : row).hidden = zone.hidden;
}

// The mark at the part of a window's time that has passed; null hides it.
function renderClock(mark, clock, title) {
  mark.hidden = clock == null;
  if (mark.hidden) return;
  mark.style.left = `${clock}%`;
  mark.title = title;
  mark.setAttribute("aria-label", title);
}

// "Keep for me" on the week's bar and under it: the stripes, the handle where they begin,
// the clock, the one number, and the way back to automatic.
function renderKept() {
  const kept = keepNow();
  renderStripes("week", kept.value);
  const clock = weekClockNow();
  renderClock($("#week-clock"), clock, `${pct0(clock)} of the time of the week has passed.`);
  renderHandle("keep", keepHow(kept));
  const now = $("#keep-now");
  $("strong", now).textContent = keepPct(kept);
  now.title = keepHow(kept);
  $("#keep-auto").hidden = !kept.manual;
}

// The same for "5 hours", and when the next task starts.
function renderWindow() {
  const manual = windowByHand();
  const kept = windowKept(windowCeiling());
  renderStripes("window", kept);
  renderHandle("window_limit", `${windowLimitText()} ${windowHow({ manual })}. Drag it to change what is kept.`);
  const clock = clockNow();
  renderClock($("#clock-mark"), clock, `${pct0(clock)} of the time of the 5 hours has passed.${manual ? "" : " The next task starts when not more than that is used."}`);
  const now = $("#window-now");
  $("strong", now).textContent = pct1(kept);
  now.title = windowHow({ manual });
  $("#window-auto").hidden = !manual;
  const waits = clockWaits();
  $("#clock-held").hidden = !waits.length;
  setHtml($("#clock-held"), waits.map(({ line, why }) => `<p title="${esc(why)}.">${esc(line)}</p>`).join(""));
}

function windowLimitText() {
  const ceiling = windowCeiling();
  return ceiling >= 100 ? "Keep for me 0%: the tasks may use the whole window."
    : `Keep for me ${pct1(windowKept(ceiling))}: the tasks begin to stop at ${pct1(Math.max(0, ceiling - state.settings.window_margin))}.`;
}

// Of which time figures are that cannot be read again now: "from 14:05, 2h 01m ago".
const usageFrom = ({ value_at: at }) => (at ? `from ${when(at)}, ${roughly(nowSeconds() - at)} ago` : "old");
const isOld = (usage) => Boolean(usage.usage && usage.error);

function renderUsage() {
  const { usage } = state;
  const u = usage.usage;
  renderBar("window", u ? u.five_hour_pct : null, u && u.five_hour_resets);
  renderWindow();
  renderBar("week", u ? u.weekly_pct : null, u && u.weekly_resets);
  renderKept();
  const problem = $("#meter-problem");
  problem.hidden = Boolean(u) && !usage.error;
  problem.textContent = isOld(usage) ? `These figures are ${usageFrom(usage)}. The usage cannot be read now: ${usage.error}`
    : usage.error ? `Usage unknown: ${usage.error}` : "Reading usage...";

  renderLimitWarning();
  renderUsageLine(u);
}

// The same two bars on the phone, under the header: only to see.
function renderUsageLine(u) {
  const marks = (keep, clock) => `<i class="half-mark"></i>${keep ? `<span class="kept" style="clip-path:${keptCut(keep)}"></span>` : ""}${clock == null ? "" : `<span class="clock" style="left:${clock}%"></span>`}`;
  const part = (name, pct, mark) => `<span>${name}<span class="bar"><span class="fill" style="width:${Math.min(100, pct || 0)}%;background-color:${limitColor(pct)}"></span>${mark}</span><strong>${pct == null ? "-" : pct0(pct)}</strong></span>`;
  setHtml($("#usage-line"), part("5 hours", u && u.five_hour_pct, marks(windowKept(windowCeiling()), clockNow()))
    + part("Week", u && u.weekly_pct, marks(keepNow().value, weekClockNow())) + (isOld(state.usage) ? '<em class="old">old</em>' : ""));
  // The label takes the place of what is in the button, so it has the figures too.
  const said = (name, pct) => `${name} ${pct == null ? "not known" : pct0(pct)}`;
  $("#usage-line").setAttribute("aria-label", `Usage: ${said("5 hours", u && u.five_hour_pct)}, ${said("week", u && u.weekly_pct)}${isOld(state.usage) ? `, ${usageFrom(state.usage)}` : ""}. Open the menu`);
}

// The warning shows while "keep for me" is being changed. A handle saves at once, so
// after it the warning stays for as long as its value holds.
let keepMoved = null; // the last value that the handle saved

function renderLimitWarning() {
  if (drag) return; // nothing moves during a drag
  const moved = state.settings.keep === keepMoved ? keepMoved : null;
  const value = proposed.keep ?? saving.keep?.value ?? moved;
  $("#limit-warning").hidden = value == null || !littleRoom(value);
}

// What the balloon says after a limit is saved from the menu. Call it before saving: it
// compares the new value with the old one.
function limitSaved(key, value) {
  const text = key === "parallel" ? (value === 1 ? "One at a time" : `Up to ${value} at once`) : MARKS[key].text(value);
  const more = givesRoom({ [key]: value });
  if (key in AUTOMATIC) return saidFor(more ? 4000 : 3000, text, more ? RUN_NOW : AUTOMATIC[key].how({ manual: true }));
  return saidFor(more ? 4000 : 1000, text, more && RUN_NOW);
}

// The settings that give the tasks more room, by the direction in which they do.
const ROOM_UP = ["window_limit", "budget", "max_windows", "parallel"];
const ROOM_DOWN = ["keep", "window_margin", "week_margin", "codex_reserve"];

const RUN_NOW = "Press Run now to go on with the queue";

// Do these changes give the tasks more room while the queue has stopped with tasks in it?
// More room does not start it.
function givesRoom(changes) {
  const room = Object.entries(changes).some(([key, value]) => value != null
    && ((ROOM_UP.includes(key) && value > limitNow(key)) || (ROOM_DOWN.includes(key) && value < limitNow(key))));
  return room && state.runner.state === "idle" && state.tasks.some((t) => t.status === "queued");
}

const runNowHint = (changes) => (givesRoom(changes) ? ` ${RUN_NOW}.` : "");

// The saves of the menu go one after the other: the last change is the one that holds.
let lastSave = Promise.resolve();

function putLimits(changes) {
  const save = lastSave.then(() => api("PUT", "/api/settings", changes));
  lastSave = save.catch(() => {}); // whoever asked for it says what is wrong
  return save;
}

// Where the balloon of a limit belongs. Without a known value there is no handle.
const limitPlace = (key) => [$(`[data-mark="${key}"]`), $(AUTOMATIC[key].button), $(AUTOMATIC[key].text)].find((el) => !el.hidden);

// "Back to automatic", in the menu. The new value comes with the state of the board.
async function backToAutomatic(key) {
  const { button, text, how, now } = AUTOMATIC[key];
  const saved = putLimits({ [key]: null }).then(async () => {
    const before = state;
    await refresh();
    if (state === before) await refresh(); // another reading came in between
    if (state === before) state.settings[key] = null; // the service does not answer now
    renderUsage();
    // The button is gone; the focus stays next to it, when it is not elsewhere by now.
    if ([document.body, $(button)].includes(document.activeElement)) $(text).focus();
  });
  await tellAt(key, () => limitPlace(key), saved, () => saidFor(3000, now().text, how(now())));
}

function setupLimits() {
  for (const [key, { button }] of Object.entries(AUTOMATIC)) $(button).addEventListener("click", () => backToAutomatic(key));
}

// --- the handles on the bars: a move saves by itself ---

// How long after the last arrow key, or click on a button of "Parallel tasks", the value
// is saved, in milliseconds.
const SAVE_REST = 1000;
const restTimers = {}; // by the name of the setting

function renderProposed() {
  renderParallel();
  renderUsage();
  placeBalloons(); // the warning under the bars moves them
}

function propose(key, value) {
  proposed[key] = value;
  dropBalloon(key); // the new value takes its place
  renderProposed();
}

function saveAfterRest(key) {
  clearTimeout(restTimers[key]);
  restTimers[key] = setTimeout(() => saveMark(key), SAVE_REST);
}

// Back to the last value that was saved, or is being saved.
function cancelMark(key) {
  clearTimeout(restTimers[key]);
  if (drag && drag.key === key) drag = null;
  delete proposed[key];
  renderProposed();
  showHeld(key);
}

const placeOf = (key) => () => (key === "parallel" ? $("#parallel-step") : limitPlace(key));

// Saves where the handle, or the number of parallel tasks, was left. The same place is no
// change: saving the automatic value would set it by hand.
async function saveMark(key) {
  if (drag && drag.key === key) return;
  if (!(key in proposed)) {
    showHeld(key);
    return;
  }
  clearTimeout(restTimers[key]);
  const value = proposed[key];
  delete proposed[key];
  if (value === limitSet(key)) {
    renderProposed();
    showHeld(key);
    return;
  }
  const done = limitSaved(key, value);
  const mine = { value };
  saving[key] = mine;
  renderProposed();
  const saved = putLimits({ [key]: value }).then(() => {
    // Before the board is read again: the handle must not go back until then.
    state.settings[key] = value;
    if (key === "keep") keepMoved = value;
  }).finally(() => {
    if (saving[key] === mine) delete saving[key];
    renderProposed();
  });
  if (await tellAt(key, placeOf(key), saved, () => done)) await refresh();
}

const inRange = (key, value) => Math.min(100, Math.max(MARKS[key].min, value));

// Whole percents. The value that holds may have a fraction (automatic, or from Settings),
// and the mark can be put back on it.
function markValue(key, raw) {
  const old = limitSet(key);
  return Math.abs(raw - old) < 0.5 ? old : inRange(key, Math.round(raw));
}

function setupMark(mark, key) {
  mark.addEventListener("pointerdown", (e) => {
    if (e.button !== 0 || drag || !state) return;
    mark.setPointerCapture(e.pointerId);
    clearTimeout(restTimers[key]); // the release saves
    drag = {
      key, x: e.clientX, width: mark.parentElement.getBoundingClientRect().width,
      from: limitShown(key), before: proposed[key],
    };
    dropBalloon(key);
    renderUsage(); // shows the value
  });
  mark.addEventListener("pointermove", (e) => {
    if (!drag || drag.key !== key) return;
    const place = markPlace(key, drag.from) + ((e.clientX - drag.x) / drag.width) * 100;
    const value = markValue(key, markPlace(key, place));
    if (value !== limitShown(key)) propose(key, value);
  });
  // The browser took the pointer away: as if the mark was not moved.
  mark.addEventListener("pointercancel", () => {
    if (!drag || drag.key !== key) return;
    if (drag.before === undefined) delete proposed[key];
    else proposed[key] = drag.before;
  });
  // The end of every drag, also of one that the browser took away.
  mark.addEventListener("lostpointercapture", () => {
    if (!drag || drag.key !== key) return;
    drag = null;
    renderUsage();
    saveMark(key);
  });
  mark.addEventListener("blur", () => saveMark(key));
  mark.addEventListener("keydown", (e) => {
    if (e.ctrlKey || e.altKey || e.metaKey) return;
    if (e.key === "Escape" && ((drag && drag.key === key) || key in proposed)) {
      e.stopPropagation(); // the task's panel stays open
      cancelMark(key);
    } else if (e.key === "Enter") {
      saveMark(key);
    }
    // Left and right move the mark that way; up and down raise and lower what is kept.
    const right = MARKS[key].fromRight ? -1 : 1;
    const up = MARKS[key].kept ? -1 : 1;
    const step = { ArrowLeft: -right, ArrowRight: right, ArrowDown: -up, ArrowUp: up }[e.key];
    if (!step) return;
    e.preventDefault();
    if (drag) return;
    // From the number that is shown, and back to it: the automatic value has a fraction.
    const old = limitSet(key);
    const number = key === "keep" && !(key in saving) && !keepNow().manual ? Math.round(old) : old;
    const from = limitShown(key) === old ? number : proposed[key];
    const value = inRange(key, step > 0 ? Math.floor(from) + 1 : Math.ceil(from) - 1);
    propose(key, value === number ? old : value);
    saveAfterRest(key);
  });
}

// --- the buttons of "Parallel tasks": they save like the arrow keys on a handle ---

// The most that [+] gives, as the slider in Settings: its field takes more.
const MOST_PARALLEL = 8;

// The number after one more step. One above the most, from Settings, can only go down.
function parallelAfter(step) {
  const now = limitShown("parallel");
  return Math.min(Math.max(now, MOST_PARALLEL), Math.max(1, now + step));
}

function setupParallel() {
  for (const button of $$("[data-parallel-step]")) {
    button.addEventListener("click", () => {
      if (!state) return;
      const value = parallelAfter(Number(button.dataset.parallelStep));
      if (value === limitShown("parallel")) return;
      propose("parallel", value);
      saveAfterRest("parallel");
    });
  }
  $("#parallel-step").addEventListener("keydown", (e) => {
    if (e.key !== "Escape" || !("parallel" in proposed)) return;
    e.stopPropagation(); // the task's panel stays open
    cancelMark("parallel");
  });
}

// Codex's own pool (design section 15): one line under the bars, shown only
// when its usage can be read (Codex is signed in) or a task uses it. Its
// plan may have no 5-hour window.
function renderCodexUsage() {
  const line = $("#codex-line");
  const cu = state.codex_usage;
  const used = state.tasks.some((t) => isActive(t) && agentOf(t) !== "claude");
  line.hidden = !cu || !(cu.usage || used);
  if (line.hidden) return;
  if (cu.usage) {
    const u = cu.usage;
    const part = (name, pct, resets) => (pct == null ? ""
      : `<span${resets > nowSeconds() ? ` title="Resets in ${left(resets - nowSeconds())}, ${esc(when(resets))}"` : ""}>${name} <strong>${pct0(pct)}</strong></span>`);
    setHtml(line, `Codex: ${[part("5h", u.five_hour_pct, u.five_hour_resets),
      part("week", u.weekly_pct, u.weekly_resets)].filter(Boolean).join(", ")}${isOld(cu) ? `, ${esc(usageFrom(cu))}. It cannot be read now: ${esc(cu.error)}` : ""}`);
  } else {
    setHtml(line, esc(cu.error ? `Codex usage unknown: ${cu.error}` : "Reading Codex usage..."));
  }
}

// --- the theme ------------------------------------------------------------------------

const systemTheme = matchMedia("(prefers-color-scheme: light)");
const themeNow = () => document.documentElement.dataset.theme;

function showTheme(theme) {
  document.documentElement.dataset.theme = theme;
  const other = theme === "dark" ? "light" : "dark";
  $('meta[name="theme-color"]').content = getComputedStyle(document.documentElement).getPropertyValue("--surface").trim();
  for (const button of $$("[data-theme-toggle]")) {
    setHtml(button, `${icon(other === "light" ? "sun" : "moon")}${capital(other)}`);
    button.title = `Change to the ${other} theme`;
  }
}

function switchTheme() {
  const theme = themeNow() === "dark" ? "light" : "dark";
  const system = systemTheme.matches ? "light" : "dark";
  // The system's theme is no choice of its own: the page follows it again. It is
  // written without JSON, for the first script of the page.
  try {
    if (theme === system) localStorage.removeItem("backlog.theme");
    else localStorage.setItem("backlog.theme", theme);
  } catch (err) { /* private mode */ }
  showTheme(theme);
}

function setupTheme() {
  showTheme(themeNow());
  for (const button of $$("[data-theme-toggle]")) button.addEventListener("click", switchTheme);
  systemTheme.addEventListener("change", () => {
    let chosen = null;
    try { chosen = localStorage.getItem("backlog.theme"); } catch (err) { /* private mode */ }
    if (!chosen) showTheme(systemTheme.matches ? "light" : "dark");
  });
}

// --- the header ---------------------------------------------------------------------------

function renderHeader() {
  const { settings, runner, presence } = state;
  const count = (test) => state.tasks.filter(test).length;
  const running = count((t) => t.status === "running");
  const waiting = count((t) => t.needs);
  const queued = count((t) => t.status === "queued");
  const chip = (go, tone, mark, n, word, title) => (n ? `<a class="chip${tone}" href="#/${go}" data-chip="${word}" title="${esc(title)}">${mark}<span>${n}<span class="word"> ${word}</span></span></a>` : "");
  setHtml($("#chips"),
    chip("live", " tone-brand", '<i class="dot pulse"></i>', running, "running", `${plural(running, "task")} running: open Live runs`)
    + chip("inbox", " tone-amber", icon("alert"), waiting, "needs you", `${plural(waiting, "task")} waiting for you: open the Inbox`)
    + chip("board", "", icon("layers"), queued, "queued", `${plural(queued, "task")} in the queue: go to it on the board`));
  steadyPulses($("#chips"));

  const works = !(presence && !presence.detector && presence.read_at);
  const away = `Start the queue when you are away (after ${settings.away_minutes} min of screensaver)${settings.away_enabled ? ": on" : ": off"}.${works ? "" : " This desktop does not say when you are away."}`;
  for (const button of $$("[data-away]")) {
    button.setAttribute("aria-pressed", settings.away_enabled);
    button.title = away;
  }

  const busy = runner.state !== "idle";
  const several = (runner.tasks || []).length > 1;
  const keep = mayKeepRunning(runner);
  $("#run-split").hidden = busy && !keep;
  // With less room it is in the menu of Stop.
  $("#run-controls").classList.toggle("keeping", keep);
  $("#keep-running").hidden = !keep;
  $("#run-now-label").textContent = keep ? "Keep running" : "Run now";
  $("#run-now").title = keep ? `${runner.stop_mode ? "Go on after this task, and do" : "Do"} not stop when you come back` : "Start the queue: until it is empty or a limit is reached";
  $("#run-menu-btn").hidden = busy;
  $("#stop-split").hidden = !busy;
  $("#stop").disabled = runner.state === "stopping" || runner.stop_mode === "after";
  // The phone has room for the first word only.
  const [stop, rest] = runner.stop_mode === "now" ? ["Stopping", " now"] : [runner.stop_mode === "after" ? "Stopping" : "Stop", several ? " after these tasks" : " after this task"];
  setHtml($("#stop-label"), `${stop}<span class="word">${rest}</span>`);
  $("#stop").setAttribute("aria-label", stop + rest);
  $("#stop-menu-btn").disabled = runner.stop_mode === "now";
}

function renderNotices() {
  if (lost) return; // the bar of showLost stays until an answer comes
  const box = $("#notices");
  const { warnings } = state;
  box.hidden = !warnings.length;
  box.className = `notices${memory.get("notices-folded") ? " folded" : ""}`;
  const folded = box.classList.contains("folded");
  const fold = `<button class="link" type="button" data-fold>${folded ? (warnings.length > 1 ? `Show all ${warnings.length}` : "Show") : "Fold"}</button>`;
  setHtml(box, warnings.map((w, i) => `<div class="notice">${icon("alert")}<p>${esc(w)}</p>${i ? "" : fold}</div>`).join(""));
}

// The bar that says that nothing on the page is fresh.
function showLost(message) {
  const box = $("#notices");
  box.hidden = false;
  box.className = "notices lost";
  setHtml(box, `<div class="notice">${icon("alert")}<p>${esc(message)}</p></div>`);
}

const FILTERS_OF = { board: ["all", "active", "needs", "blocked", "unmerged"], list: ["all", "active", "needs", "blocked", "unmerged", "done", "archived"] };

function renderStrip() {
  const names = FILTERS_OF[view];
  $("#strip").hidden = !names;
  if (!names) return;
  setHtml($("#filters"), names.map((name) => {
    const [label, test] = FILTERS[name];
    // The archived tasks are read only when they are asked for.
    const n = name === "archived" ? "" : state.tasks.filter((t) => inProject(t) && test(t)).length;
    const shown = ["needs", "blocked", "unmerged"].includes(name) && n ? ` <span class="n">${n}</span>` : "";
    return `<button class="filter" type="button" data-key="filter-${name}" data-filter="${name}" aria-pressed="${filter === name}">${label}${shown}</button>`;
  }).join(""));
  setHtml($("#status-line"), statusLine());
  $("#status-line").title = $("#status-line").textContent;
}

function statusLine() {
  const { runner, tasks } = state;
  if (runner.state !== "idle") {
    const working = (runner.tasks || []).map((r) => taskById(r.task_id)).filter(Boolean);
    const by = runner.trigger === "away" ? "because you are away" : "with Run now";
    const names = working.map((t) => `<span class="live">${esc(numberOf(t.id) || t.title)}</span>${liveOf(t.id).waiting ? " (at a limit)" : ""}`);
    let line = names.length
      ? `Working on ${names.length > 1 ? `${names.slice(0, -1).join(", ")} and ${names[names.length - 1]}` : names[0]}, started ${by}.`
      : `Starting the queue ${by}.`;
    if (runner.paused_until && !names.length && runner.pause_reason === "budget") line = `The tasks left wait for their weekly budget or model limit; the first tries again ${when(runner.paused_until)}.`;
    else if (runner.paused_until && !names.length) line = `Weekly usage could not be read; trying again at ${when(runner.paused_until)}.`;
    else if (runner.paused_until && runner.pause_reason !== "budget") line += ` Weekly usage could not be read; no new task before ${when(runner.paused_until)}.`;
    const waits = clockWaits().map((wait) => `${esc(wait.line)}: ${esc(lower(wait.why))}.`);
    if (waits.length) line = [...(names.length || runner.paused_until ? [line] : []), ...waits].join(" ");
    if (runner.until) line += ` No new task after ${when(runner.until)}.`;
    if (runner.stop_mode === "after") line += working.length > 1 ? " Stops after these tasks." : " Stops after this task.";
    if (runner.stop_mode === "now") line += " Stopping now.";
    return line;
  }
  const queued = tasks.filter((t) => t.status === "queued").length;
  let line = queued ? `Idle. ${plural(queued, "task")} in the queue.` : "Idle. The queue is empty.";
  if (runner.last_stop) line += ` Last run stopped ${when(runner.last_stop.at)}: ${esc(runner.last_stop.reason)}.`;
  return line;
}

// The search, a filter or the project changed.
function narrowed() {
  renderFrame();
  VIEWS[view].render();
  if (view === "board") showFitting();
}

function setSearch(text) {
  search = text;
  $("#search-clear").hidden = !text;
  if (!state) return;
  VIEWS[view].render();
}

function chooseFilter(name) {
  filter = name;
  narrowed();
}

// Back to everything: from an empty view.
function showEverything() {
  $("#search-input").value = "";
  filter = "all";
  project = null;
  memory.set("project", null);
  setSearch("");
  narrowed();
}

// What an empty view says when it is empty only because of the search or a filter.
function nothingFoundHtml() {
  const by = [search.trim() && `the search "${search.trim()}"`, filter !== "all" && FILTERS[filter] && `the filter ${FILTERS[filter][0]}`,
    project && `the project ${projectOf(project).name}`].filter(Boolean).join(" and ");
  return `<div class="empty">${icon("search")}<h2>No task fits</h2><p>Nothing fits ${esc(by)}.</p>
    <button class="btn" type="button" data-show-all>Show all tasks</button></div>`;
}

function searching(open) {
  $("#app").classList.toggle("searching", open);
  if (open) $("#search-input").focus();
}

function setupHeader() {
  const input = $("#search-input");
  input.addEventListener("input", () => setSearch(input.value));
  input.addEventListener("keydown", (e) => {
    if (e.key !== "Escape") return;
    e.stopPropagation(); // the task's panel stays open
    input.value = "";
    setSearch("");
    searching(false);
    input.blur();
  });
  input.addEventListener("blur", () => { if (!input.value) searching(false); });
  $("#search-clear").addEventListener("click", () => {
    input.value = "";
    setSearch("");
    input.focus();
  });
  $("#search-open").addEventListener("click", () => searching(true));
  $("#filters").addEventListener("click", (e) => {
    const button = e.target.closest("[data-filter]");
    if (button) chooseFilter(button.dataset.filter);
  });
  $("#notices").addEventListener("click", (e) => {
    if (!e.target.closest("[data-fold]")) return;
    memory.set("notices-folded", !memory.get("notices-folded"));
    renderNotices();
  });
  $("#chips").addEventListener("click", (e) => {
    const chip = e.target.closest('[data-chip="queued"]');
    if (!chip) return;
    e.preventDefault();
    goToQueue();
  });
  for (const button of $$("[data-away]")) button.addEventListener("click", () => { if (state) toggleAway(button); });
  setupRunControls();
}

// `button`: the one that was pressed, which has the balloon. Without it, from Cmd/Ctrl+K,
// the answer is a message.
async function toggleAway(button = null) {
  const on = !state.settings.away_enabled;
  const saved = api("PUT", "/api/settings", { away_enabled: on });
  if (!button) {
    dropBalloon("away"); // it may say the opposite
    await act(saved, on ? "The queue will start when you are away." : "The queue will not start by itself.");
    return;
  }
  const shown = saved.then(() => {
    state.settings.away_enabled = on; // before the board is read again
    renderHeader();
  });
  if (await tellAt("away", () => button, shown, () => saidFor(1000, on ? "On" : "Off"))) await refresh();
}

// --- run controls ----------------------------------------------------------------------------

// Says so instead of starting a run that would end at once.
function queueIsEmpty() {
  if (state.runner.state !== "idle" || state.tasks.some((t) => t.status === "queued")) return false;
  toast("The queue is empty: add a task first.");
  return true;
}

// A run that started because I was away can become mine, also after "Stop after this
// task", but not when it is being stopped now.
const mayKeepRunning = (runner) => runner.state !== "idle" && runner.trigger === "away" && runner.stop_mode !== "now";

// Run now and Keep running. The service says what happened, or why nothing starts.
async function startQueue(options = {}) {
  if (queueIsEmpty() || !(await mayStartQueue())) return;
  const result = await act(api("POST", "/api/run", options));
  if (result) toast(result.message, { error: !result.running });
}

const stopAfter = () => act(api("POST", "/api/stop", { now: false }),
  (state.runner.tasks || []).length > 1 ? "It stops after these tasks." : "It stops after this task.");

async function stopNow() {
  const several = (state.runner.tasks || []).length > 1;
  const agreed = await confirmIt({
    title: several ? "Stop the running tasks now?" : "Stop the running task now?",
    text: several ? "They go back to the queue and continue from their notes next time." : "It goes back to the queue and continues from its notes next time.",
    ok: "Stop now", danger: true,
  });
  if (agreed) act(api("POST", "/api/stop", { now: true }), "Stopping now.");
}

function setupRunControls() {
  setupMenu($("#run-menu-btn"), $("#run-menu"));
  setupMenu($("#stop-menu-btn"), $("#stop-menu"));
  $("#run-now").addEventListener("click", () => { if (state) startQueue(); });
  const runUntil = () => {
    const until = $("#run-until").value;
    if (!until) {
      toast("Pick a time first.", { error: true });
      return;
    }
    closeMenu(true);
    startQueue({ until });
  };
  $("#run-until-go").addEventListener("click", runUntil);
  $("#run-until").addEventListener("keydown", (e) => { if (e.key === "Enter") runUntil(); });
  $("#stop").addEventListener("click", stopAfter);
  $("#keep-running").addEventListener("click", () => { closeMenu(); startQueue(); });
  $("#stop-now").addEventListener("click", () => { closeMenu(); stopNow(); });
}

// --- the whole frame ----------------------------------------------------------------------------

function renderFrame() {
  renderMenu();
  renderHeader();
  renderNotices();
  renderStrip();
  placeBalloons();
}

// The menu on the phone.
function openSide(open) {
  $("#app").classList.toggle("side-open", open);
  $("#side-back").hidden = !open;
  if (open) $(".side-close").focus();
  else if ($("#side").contains(document.activeElement)) $(".menu-open").focus();
  placeBalloons();
}

function setupFrame() {
  setupTheme();
  setupBalloons();
  setupLimits();
  setupParallel();
  for (const mark of $$("[data-mark]")) setupMark(mark, mark.dataset.mark);
  setupHeader();
  setupSwitcher();
  // A phone has no such keys; the button says what it does there.
  const keys = /Mac|iP(hone|ad)/.test(navigator.platform) ? "Cmd K" : "Ctrl K";
  $("#palette-open").innerHTML = `<span class="key-name">${keys}</span><span class="word">${icon("search")}Find</span>`;
  document.addEventListener("click", (e) => {
    if (closeMenu && !e.target.closest(".menu, .menu-find")) closeMenu();
    const side = e.target.closest("[data-side]");
    if (side) openSide(side.dataset.side === "open");
    if (e.target.closest("[data-show-all]")) showEverything();
    const fresh = e.target.closest("[data-new]");
    if (fresh && state) openNewTask(fresh.dataset.new);
  });
}
