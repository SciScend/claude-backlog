// Puts the board together: the address, reading the state, live updates and the
// keys. The last script of the page.
"use strict";

// --- the address: #/view or #/view/task ------------------------------------------------

const VIEW_NAMES = ["board", "list", "inbox", "live", "stats", "settings"];

const addressOf = (name, id) => `#/${name}${id ? `/${encodeURIComponent(id)}` : ""}`;

function readAddress() {
  const [name, id] = location.hash.replace(/^#\/?/, "").split("/");
  return { name: VIEW_NAMES.includes(name) ? name : "board", id: id ? decodeURIComponent(id) : null };
}

// Follows the address, after a click on a link, Back or a reload.
async function route() {
  const { name, id } = readAddress();
  if (name !== view && VIEWS[view].leave && !(await VIEWS[view].leave())) {
    history.replaceState(history.state, "", addressOf(view, openTaskId));
    return;
  }
  if (openTaskId && id !== openTaskId && !(await mayLeaveTask())) {
    history.replaceState(history.state, "", addressOf(view, openTaskId));
    return;
  }
  if (name !== view) enterView(name);
  if (id && id !== openTaskId) showTask(id);
  if (!id && openTaskId) hideTask();
}

function showView(name) {
  openSide(false);
  if (name === view && !openTaskId) return;
  location.hash = addressOf(name);
}

function enterView(name) {
  view = name;
  // Done and Archived are filters of the list only.
  if (FILTERS_OF[name] && !FILTERS_OF[name].includes(filter)) filter = "all";
  for (const section of $$(".view")) section.hidden = section.dataset.view !== name;
  for (const link of $$("#nav a")) {
    if (link.dataset.view === name) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
  $("#view-title").textContent = VIEWS[name].title;
  $("#app").classList.toggle("no-search", !VIEWS[name].search);
  document.title = `${VIEWS[name].title} - claude-backlog`;
  if (!state) return;
  renderFrame();
  VIEWS[name].render();
  if (VIEWS[name].enter) VIEWS[name].enter();
}

// --- reading the state -----------------------------------------------------------------------

function render() {
  renderFrame();
  VIEWS[view].render();
  if (openTaskId) renderPanel();
}

let lost = false; // the last request did not reach the service
let asked = 0;

async function refresh() {
  const mine = ++asked;
  try {
    const data = await api("GET", "/api/state");
    if (mine !== asked) return; // a later request has the fresher answer
    data.receivedAt = Date.now();
    splitRunning(data);
    const first = !state;
    state = data;
    lost = false;
    if (project && !state.projects.some((p) => p.dir === project)) project = null;
    render();
    if (first && VIEWS[view].enter) VIEWS[view].enter();
    if (openTaskId) loadDetail();
  } catch (err) {
    lost = true;
    showLost(err.unanswered ? "The board cannot reach the service. Is it running?" : `The board cannot read its state: ${err.message}`);
  }
}

// Between two readings of the state: what the running tasks do. It is small, so it
// can be asked for every few seconds.
async function readLive() {
  if (!state || lost || document.visibilityState !== "visible" || !(state.runner.tasks || []).length) return;
  try {
    const before = state;
    const data = await api("GET", "/api/live");
    if (state !== before) return; // the whole state came meanwhile
    const ids = (runner) => (runner.tasks || []).map((r) => r.task_id).join();
    if (ids(data.runner) !== ids(state.runner) || data.runner.state !== state.runner.state) {
      refresh();
      return;
    }
    state.runner = data.runner;
    state.now = data.now;
    state.receivedAt = Date.now();
    render();
  } catch (err) { /* the next refresh says what is wrong */ }
}

function listen() {
  const source = new EventSource("/api/events");
  let timer = null;
  source.addEventListener("change", () => {
    clearTimeout(timer);
    timer = setTimeout(refresh, 150);
  });
  source.addEventListener("open", () => { if (lost) refresh(); });
  source.addEventListener("error", () => {
    lost = true;
    showLost("Connection to the service lost; reconnecting...");
  });
}

// --- the keys ------------------------------------------------------------------------------------

const inField = (el) => el.closest && el.closest("input, textarea, .select, [contenteditable]");

const KEYS = [["N", "New task"], ["1 - 6", "Board, List, Inbox, Live runs, Statistics, Settings"],
  ["/", "Search"], ["Ctrl K", "Find a task or an action"], ["Arrow keys", "From card to card, from item to item"],
  ["Enter", "Open what has the focus"], ["Esc", "Close the panel, a menu or a form"], ["?", "This list"]];

function showKeys() {
  const dialog = element(`<dialog class="ask"><form method="dialog"><h2>Keys</h2>
    <dl class="keys">${KEYS.map(([key, text]) => `<dt><kbd>${key}</kbd></dt><dd>${text}</dd>`).join("")}</dl>
    <div class="actions"><button class="btn primary" type="submit">Close</button></div></form></dialog>`);
  document.body.append(dialog);
  dialog.addEventListener("close", () => dropDialog(dialog));
  dialog.showModal();
}

function setupKeys() {
  document.addEventListener("keydown", (e) => {
    if ((e.ctrlKey || e.metaKey) && !e.altKey && !e.shiftKey && e.key.toLowerCase() === "k") {
      e.preventDefault();
      if (state) openPalette();
      return;
    }
    if (e.ctrlKey || e.metaKey || e.altKey || $("dialog[open]")) return;
    if (e.key === "Escape") {
      e.preventDefault(); // else it also closes the question that it opens
      if (closeMenu) closeMenu(true);
      else if ($("#app").classList.contains("side-open")) openSide(false);
      else if (openTaskId) closeTask();
      return;
    }
    if (inField(e.target) || !state) return;
    if (/^[1-6]$/.test(e.key)) showView(VIEW_NAMES[Number(e.key) - 1]);
    else if (e.key === "n" || e.key === "N") openNewTask("queued");
    else if (e.key === "/" && VIEWS[view].search) searching(true);
    else if (e.key === "/") openPalette(); // these views have nothing to narrow
    else if (e.key === "?") showKeys();
    else return;
    e.preventDefault();
  });
}

// --- start --------------------------------------------------------------------------------------------

project = memory.get("project");
placeIcons();
dressSelects();
setupFrame();
setupPanel();
setupNewTask();
setupPalette();
for (const name of VIEW_NAMES) if (VIEWS[name].setup) VIEWS[name].setup();
setupKeys();
enterView(readAddress().name);
addEventListener("hashchange", route);
$("#nav").addEventListener("click", () => openSide(false));
refresh().then(route);
listen();
setInterval(refresh, 60000);
setInterval(readLive, 4000);
// The clocks tick without a refresh.
setInterval(() => { if (state) showTimes(); }, 1000);
