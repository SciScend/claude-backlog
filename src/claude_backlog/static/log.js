// What an attempt did, row by row (from the service's activity, which comes from
// nightshift's events), its full log, and the note to a running task. The tab Log of
// the panel and the view Live runs draw the same rows (design section 3).
"use strict";

// --- reading the activity ----------------------------------------------------------------

// The actions of one attempt, read a piece at a time. `items`: what was done, said
// and waited for, in order; an action has its end once that is known.
class Activity {
  constructor(id, run = null, fromStart = false) {
    this.id = id;
    this.run = run; // null: the last attempt
    this.offset = fromStart ? -1 : 0;
    this.items = [];
    this.open = new Map(); // the actions that have not ended, by their id
    this.known = false;
    this.cut = false; // the beginning of a long file was left out
    this.running = false;
    this.read = false; // whether an answer has come
    this.busy = false;
  }

  // Asks for what is new; true when something is.
  async update() {
    if (this.busy) return false;
    this.busy = true;
    const before = this.items.length;
    let changed = !this.read;
    try {
      let more = true;
      while (more) {
        const params = new URLSearchParams({ offset: this.offset });
        if (this.run) params.set("run", this.run);
        const data = await api("GET", `${taskPath(this.id, "/activity")}?${params}`);
        if (this.run && data.run !== this.run) break;
        if (!this.run) this.run = data.run;
        if (data.cut) this.cut = true;
        changed = changed || this.running !== data.running || data.rows.length > 0;
        this.known = data.known;
        this.running = data.running;
        this.offset = data.offset;
        for (const row of data.rows) this.add(row);
        more = data.more;
      }
      this.read = true;
    } finally {
      this.busy = false;
    }
    return changed || this.items.length !== before;
  }

  add(row) {
    if (row.event === "action") {
      const item = { kind: "action", time: row.time, tool: row.tool || "tool", target: row.target || "", agent: row.agent, took: null, failed: false };
      this.items.push(item);
      if (row.id) this.open.set(row.id, item);
    } else if (row.event === "action-end") {
      const item = this.open.get(row.id);
      if (!item) return; // it began before the part that was read
      item.took = Math.max(0, row.time - item.time);
      item.failed = Boolean(row.failed);
      this.open.delete(row.id);
    } else {
      this.items.push({ kind: row.event, time: row.time, text: row.text, agent: row.agent, reason: row.reason, until: row.until });
    }
  }
}

// --- drawing it -------------------------------------------------------------------------------

const ACTIVITY_FILTERS = {
  all: ["All", () => true],
  changes: ["Changes", (i) => i.kind === "action" && isChange(i.tool)],
  commands: ["Commands", (i) => i.kind === "action" && i.tool === "Bash"],
  failed: ["Failed", (i) => i.kind === "action" && i.failed],
};

// live: the attempt runs. last: nothing came after this item.
function activityRow(item, live, last = false) {
  const time = `<time datetime="${new Date(item.time * 1000).toISOString()}">${clockTime(item.time, true)}</time>`;
  if (item.kind === "action") {
    const works = live && item.took == null;
    const end = item.failed ? '<span class="tag tone-rose">failed</span>' : works ? '<i class="dot pulse"></i>' : "";
    const kind = isChange(item.tool) ? " is-change" : item.tool === "Bash" ? " is-command" : "";
    return `<li class="act${item.failed ? " failed" : ""}${item.agent ? " by-agent" : ""}"${item.agent ? ' title="Done by an agent that the task started"' : ""}>${time}<span class="tool${kind}">${esc(toolName(item.tool))}</span><span class="target" title="${esc(item.target)}">${esc(item.target)}</span><span class="took">${end}${item.took != null && item.took >= 1 ? roughly(item.took) : ""}</span></li>`;
  }
  if (item.kind === "say") return `<li class="say${item.agent ? " by-agent" : ""}">${time}<p>${esc(item.text)}</p></li>`;
  const text = { session: "A session started", "resume-failed": "The previous session could not be continued, so a new one started",
    wait: `Waits${item.until ? ` until ${when(item.until)}` : ""}${WAIT_REASONS[item.reason] ? `, ${WAIT_REASONS[item.reason]}` : ""}`,
    // A wait also ends when the attempt is stopped during it: then nothing comes after it.
    "wait-end": last && !live ? "Stopped while it waited" : "Goes on" }[item.kind];
  return `<li class="event">${time}<p>${esc(text)}</p></li>`;
}

// The last `most` items that the filter lets through, as [[key, html], ...].
function activityRows(activity, most, only = "all") {
  const test = ACTIVITY_FILTERS[only][1];
  const found = [];
  for (let i = activity.items.length - 1; i >= 0 && found.length < most; i--) {
    if (test(activity.items[i])) found.push([String(i), activityRow(activity.items[i], activity.running, i === activity.items.length - 1)]);
  }
  return found.reverse();
}

// --- the tab Log ---------------------------------------------------------------------------------

const MOST_ROWS = 400;

let logTab = null; // what the tab shows

// The text of the full log. offset: where the next piece of it begins, 0 for the end of the
// log and -1 for its start. cut: its beginning was left out. toStart: I asked for that.
const noText = () => ({ text: "", offset: 0, cut: false, toStart: false, textRun: null, textRunning: false });

// run: the attempt that I chose, null for the newest. shown: the attempt whose rows and
// text these are.
function resetLog() {
  logTab = { run: null, shown: null, full: false, only: "all", rows: MOST_ROWS, activity: null, ...noText() };
}

function chooseRun(run) {
  logTab.run = run;
  showRun(run);
}

// Another attempt begins anew, also when it is the next one of a task that I watch.
function showRun(run) {
  if (logTab.shown === run) return;
  Object.assign(logTab, { shown: run, rows: MOST_ROWS, activity: null, ...noText() });
  $("#log-box")?.replaceChildren();
}

// An attempt from before the actions were recorded has only its log.
const showsFull = () => logTab.full || Boolean(logTab.activity && logTab.activity.read && !logTab.activity.known);

function renderLog(body) {
  const { runs, task } = detail;
  if (!runs.length) {
    setHtml(body, `<div class="empty">${icon("terminal")}<p>The task has not run yet. What it does will be shown here while it runs.</p></div>`);
    return;
  }
  if (!$("#log-tab", body)) {
    body.drawn = null;
    body.innerHTML = '<div class="log-tab" id="log-tab"><div class="log-bar" id="log-bar"></div><div class="log-box" id="log-box" tabindex="0" aria-label="What the attempt did"></div><div id="note-place"></div></div>';
  }
  const run = runs.find((r) => r.id === logTab.run) || runs[0];
  showRun(run.id);
  const full = showsFull();
  const none = logTab.activity && logTab.activity.read && !logTab.activity.known;
  const pressed = (on) => `aria-pressed="${on}"`;
  setHtml($("#log-bar"), `${runs.length > 1 ? `<select id="log-run" data-key="log-run" aria-label="Attempt">${runs.map((r) => `<option value="${r.id}"${r === run ? " selected" : ""}>${esc(when(r.started_at))}, ${esc(resultOf(r))}</option>`).join("")}</select>`
    : `<span class="hint">Started ${esc(when(run.started_at))}, ${esc(resultOf(run))}</span>`}
    <div class="group-buttons" role="group" aria-label="What to show">
      <button type="button" data-key="log-activity" data-log-full="" ${pressed(!full)}${none ? ' disabled title="This attempt ran before its actions were recorded"' : ""}>Activity</button>
      <button type="button" data-key="log-full" data-log-full="1" ${pressed(full)}>Full log</button></div>
    ${full ? "" : `<div class="group-buttons quiet" role="group" aria-label="Which actions">${Object.entries(ACTIVITY_FILTERS).map(([name, [label]]) => `<button type="button" data-key="only-${name}" data-log-only="${name}" ${pressed(logTab.only === name)}>${label}</button>`).join("")}</div>`}`);
  drawLog();
  renderNote(task);
  readLog();
}

function drawLog() {
  const box = $("#log-box");
  if (!box) return;
  const following = box.scrollTop + box.clientHeight >= box.scrollHeight - 40 || !box.firstElementChild;
  if (showsFull()) {
    let pre = $(".log", box);
    if (!pre) {
      box.replaceChildren(element('<div class="activity-head"></div>'), element('<pre class="log"></pre>'));
      pre = $(".log", box);
    }
    setHtml($(".activity-head", box), logTab.cut ? '<p class="hint">The log is long: its beginning is not here. <button type="button" class="btn small" data-key="log-whole" data-log-whole>Show it from the start</button></p>' : "");
    const text = logTab.text || (logTab.textRun ? "No log yet." : "Reading the log...");
    if (pre.textContent !== text) pre.textContent = text;
  } else {
    let list = $(".activity", box);
    if (!list) {
      box.replaceChildren(element('<div class="activity-head"></div>'), element('<ol class="activity"></ol>'));
      list = $(".activity", box);
    }
    const { activity } = logTab;
    const rows = activity ? activityRows(activity, logTab.rows, logTab.only) : [];
    const matching = activity ? activity.items.filter(ACTIVITY_FILTERS[logTab.only][1]).length : 0;
    const head = !activity || !activity.read ? '<p class="hint loading">Reading what it did...</p>'
      : !rows.length ? `<p class="hint">${activity.items.length ? "Nothing of this kind." : "Nothing yet."}</p>`
        : matching > rows.length ? `<button type="button" class="btn small" data-log-more>Show ${Math.min(MOST_ROWS, matching - rows.length)} earlier</button>`
          : activity.cut ? '<button type="button" class="btn small" data-log-start>Show it from the start</button>' : "";
    setHtml($(".activity-head", box), head);
    setChildren(list, rows);
    steadyPulses(list);
  }
  if (showsFull() && logTab.toStart) {
    box.scrollTop = 0;
    if (logTab.text) logTab.toStart = false;
  } else if (following) {
    box.scrollTop = box.scrollHeight;
  }
}

async function readLog() {
  if (openTab !== "log" || !detail || !logTab) return;
  const tab = logTab;
  const id = openTaskId;
  const run = tab.shown;
  const same = () => tab === logTab && run === tab.shown && id === openTaskId && openTab === "log";
  try {
    if (!tab.activity) tab.activity = new Activity(id, run);
    const { activity } = tab;
    const changed = await activity.update();
    if (!same() || activity !== tab.activity) return;
    if (showsFull()) await readFullLog(tab, id);
    if (!same()) return;
    if (changed && !activity.known) renderPanel(); // there is only the full log
    else if (changed || showsFull()) drawLog();
  } catch (err) { /* the next turn tries again */ }
}

// Reads the log to its end, a piece at a time. What I choose meanwhile (another attempt,
// the start of the log) begins anew here.
async function readFullLog(tab, id) {
  if (tab.reading) return;
  tab.reading = true;
  try {
    for (let more = true; more && tab === logTab;) {
      const { shown: run, offset } = tab;
      const params = new URLSearchParams({ run });
      if (offset) params.set("offset", offset);
      const data = await api("GET", `${taskPath(id, "/log")}?${params}`);
      if (run !== tab.shown || offset !== tab.offset) continue;
      tab.text += data.text;
      tab.offset = data.offset;
      tab.cut = tab.cut || data.cut;
      tab.textRun = data.run;
      tab.textRunning = data.running;
      more = data.more;
    }
  } finally {
    tab.reading = false;
  }
  if (tab === logTab && openTab === "log" && showsFull()) drawLog();
}

setInterval(() => {
  if (openTab === "log" && document.visibilityState === "visible" && logTab && logTab.activity && (logTab.activity.running || logTab.textRunning)) readLog();
}, 2000);

// A click in the tab; true when it was for something of its own.
function logClick(target) {
  const on = (name) => target.closest(`[data-${name}]`);
  const full = on("log-full");
  if (full) logTab.full = Boolean(full.dataset.logFull);
  const only = on("log-only");
  if (only) Object.assign(logTab, { only: only.dataset.logOnly, rows: MOST_ROWS });
  if (on("log-more")) logTab.rows += MOST_ROWS;
  const start = on("log-start");
  if (start) logTab.activity = new Activity(openTaskId, logTab.shown, true);
  const whole = on("log-whole");
  if (whole) Object.assign(logTab, noText(), { offset: -1, toStart: true });
  if (!full && !only && !on("log-more") && !start && !whole) return false;
  if (full || only) {
    const box = $("#log-box");
    box.replaceChildren(); // the other list begins at its end
  }
  renderPanel();
  return true;
}

document.addEventListener("change", (e) => {
  if (e.target.id !== "log-run") return;
  chooseRun(Number(e.target.value));
  renderPanel();
});

// --- a note to the task that runs ------------------------------------------------------------------

const NOTE_FORM = `<form id="note-form" class="note-form"><label for="note-text">Note to the task</label>
    <div class="note-line"><textarea id="note-text" name="text" rows="2" placeholder="For example: keep the old route as an alias."></textarea>
    <button class="btn" type="submit">Send</button></div>
    <small class="hint" id="note-hint"></small></form>`;

// The form is the same all the time, since I may be typing in it; only the hint changes.
// When the task ends it stays as long as there is something in it.
function renderNote(task) {
  const running = task.status === "running";
  if (!running && !UNSAVED.note.what()) return void setHtml($("#note-place"), "");
  setHtml($("#note-place"), NOTE_FORM);
  const last = detail.notes[detail.notes.length - 1];
  setHtml($("#note-hint"), running
    ? `${last ? `Your last note, ${esc(when(last.at))}: ${last.read ? "the task has read it" : "not read yet"}. ` : ""}The task reads it when it finishes the step it is at.`
    : "The task is not running now, so the note cannot be sent. You can copy it, for example into Run again with a note.");
  $("#note-form button").disabled = !running || sendingNotes.has(task.id);
  return undefined;
}

UNSAVED.note = {
  what: () => (openTaskId && $("#note-text") && $("#note-text").value.trim() ? "A note to the task is not sent." : ""),
  drop() { $("#note-text").value = ""; },
};

const sendingNotes = new Set(); // the tasks that a note is on its way to

async function sendNote(form) {
  const text = form.text.value.trim();
  if (!text) {
    form.text.focus();
    return;
  }
  const id = openTaskId;
  if (sendingNotes.has(id)) return; // a second click
  sendingNotes.add(id);
  const button = form.querySelector("button");
  button.disabled = true;
  const result = await act(api("POST", taskPath(id, "/note"), { text }), "Sent. The task reads it when it finishes the step it is at.");
  sendingNotes.delete(id);
  button.disabled = false;
  if (!result) return;
  if (form.text.value.trim() === text) form.text.value = ""; // not what I typed meanwhile
  loadDetail();
}
