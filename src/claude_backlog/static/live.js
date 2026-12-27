// The view Live runs: the running tasks side by side, with their steps and what they
// do (design section 3, "Live runs").
"use strict";

const LIVE_ROWS = 60;

const activities = new Map(); // the activity of each running task, by its run

function tileHtml(task, live) {
  const agent = live.agent && live.agent !== "claude" ? AGENT_NAMES[live.agent] : "";
  const step = live.steps ? live.steps[currentStepOf(live.steps)] : null;
  const works = !live.waiting;
  return `<div class="tile-top">
    <header class="tile-head"><i class="sq"></i><span class="truncate" title="${esc(task.project_dir)}">${esc(projectOf(task.project_dir).name)}</span><span class="num">${esc(numberOf(task.id))}</span>${priorityBars(task.priority)}</header>
    <div class="tile-title"><i class="dot${works ? " pulse" : ""}" title="${works ? "Working" : "Waiting"}"></i><h2 title="${esc(task.title)}">${esc(task.title)}</h2>
      <button type="button" class="btn small icon-only" data-key="pause" data-tile="pause" aria-label="Pause" title="Stop this task now and put it on hold; its branch keeps its progress. The other tasks go on."${live.pausing ? " disabled" : ""}>${icon("pause")}</button>
      <button type="button" class="btn small" data-key="open" data-tile="open">Open task</button></div>
    <p class="tile-facts mono"><span class="truncate" title="${esc(task.branch || "")}">${esc(task.branch || "no branch")}</span>${agent ? `<span>${agent}</span>` : ""}<span title="Time worked in this attempt, without the waits">${workedPlace(task.id)}</span>${costText(task)}${live.week_spent == null ? "" : `<span title="The part of the week that the task has used, of its budget. An estimate.">${ofBudget(task, live.week_spent)}</span>`}</p>
    ${live.waiting ? `<p class="tile-wait">${icon("clock")}<span>${esc(waitText(live.waiting))}</span>${live.waiting.until ? `<strong data-until="${live.waiting.until}"></strong>` : ""}</p>` : ""}
    <div class="tile-steps${works ? "" : " waiting"}">${live.steps ? `${stepsBar(live.steps)}<p class="truncate">${esc(live.pausing ? "Pausing..." : step ? step.name : "All steps are done")}</p>` : `<p class="hint">${live.pausing ? "Pausing..." : "No steps yet: the task writes them at the start."}</p>`}</div>
  </div>`;
}

// Why nothing starts in a free place, or what could: {text, button}.
function freePlace(free) {
  const { runner } = state;
  const queued = state.tasks.filter((t) => t.status === "queued");
  const ready = queued.filter((t) => !t.waiting && !restText(t) && !heldBy(t).length);
  const start = `<button type="button" class="btn good" data-free="start">${icon("play")}Run now</button>`;
  const add = `<button type="button" class="btn" data-new="queued">${icon("plus")}New task</button>`;
  const place = plural(free, "free place");
  if (!queued.length) return { title: `${place}, and the queue is empty`, text: "Add a task, and Claude works on it while you are away.", button: add };
  if (runner.state === "idle") {
    const last = runner.last_stop ? `The last run stopped ${when(runner.last_stop.at)}: ${runner.last_stop.reason}. ` : "";
    if (ready.length) return { title: "The queue does not run", text: `${last}${plural(ready.length, "task")} can start${free > 1 ? `, ${free} at once` : ""}.`, button: start };
  }
  if (runner.stop_mode === "now") return { title: place, text: "The queue is stopping now." };
  if (runner.stop_mode === "after") return { title: place, text: "Nothing new starts: the queue stops after what runs now." };
  if (runner.until && runner.until < nowSeconds()) return { title: place, text: `Nothing new starts after ${when(runner.until)}.` };
  if (runner.paused_until) {
    return { title: place, text: runner.pause_reason === "budget" ? `The tasks left wait for their weekly budget or model limit. The first tries again ${when(runner.paused_until)}.` : `The weekly usage could not be read. It tries again at ${when(runner.paused_until)}.` };
  }
  if (!ready.length) {
    const why = queued.slice(0, 3).map((t) => {
      const [first] = heldBy(t);
      const reason = t.waiting ? waitsFor(t) : first ? `waits for ${after(first)}, ${first.files.length ? "which changes the same files" : "because its files are not known"}` : lower(restText(t));
      return `${numbered(t.id, t.title)}: ${reason}.`;
    });
    return { title: `${place}, and nothing in the queue can start`, text: why.join("\n"), button: add };
  }
  const waits = clockWaits();
  if (waits.length) return { title: place, text: waits.map(({ line, why }) => `${line}. ${why}.`).join("\n") };
  return { title: place, text: `${plural(ready.length, "task")} can start. The next one does when there is room under the limits.` };
}

function renderLive() {
  const root = $(".live-view");
  if (!$(".tiles", root)) root.innerHTML = '<div class="tiles"></div>';
  const running = (state.runner.tasks || []).map((live) => [taskById(live.task_id), live]).filter(([t]) => t);
  const shown = running.filter(([t]) => inProject(t) && matchesSearch(t));
  const items = shown.map(([t]) => [t.id, `<article class="tile ${projectClass(t.project_dir)}" data-id="${esc(t.id)}" aria-label="${esc(numbered(t.id, t.title))}"><div class="tile-place"></div><div class="tile-log" tabindex="0" aria-label="What it does"><ol class="activity"></ol></div></article>`]);
  const free = Math.max(0, state.settings.parallel - running.length);
  if (free) items.push(["free", '<section class="tile free"></section>']);
  if (!shown.length && running.length) items.unshift(["nothing", `<section class="tile free"><div class="empty">${icon("search")}<h2>No running task fits</h2><button class="btn" type="button" data-show-all>Show all tasks</button></div></section>`]);
  const tiles = $(".tiles", root);
  setChildren(tiles, items);
  tiles.classList.toggle("one", items.length === 1);
  tiles.classList.toggle("many", items.length > 2);
  for (const [task, live] of shown) {
    const tile = $(`[data-id="${CSS.escape(task.id)}"]`, tiles);
    setHtml($(".tile-place", tile), tileHtml(task, live));
    drawActivity(tile, live);
  }
  if (free) {
    const { title, text, button = "" } = freePlace(free);
    setHtml($(".tile.free:last-child", tiles), `<div class="empty">${icon("terminal")}<h2>${esc(title)}</h2><p>${esc(text)}</p>${button}</div>`);
  }
  for (const run of activities.keys()) if (!running.some(([, live]) => live.run_key === run)) activities.delete(run);
  steadyPulses(tiles);
  showTimes(tiles);
}

// The last rows; the box follows them while it stands at its end.
function drawActivity(tile, live) {
  const box = $(".tile-log", tile);
  const following = box.scrollTop + box.clientHeight >= box.scrollHeight - 40;
  const activity = activities.get(live.run_key);
  const list = $(".activity", box);
  const rows = activity ? activityRows(activity, LIVE_ROWS) : [];
  setChildren(list, rows.length ? rows : [["none", `<li class="none">${activity && activity.read ? "Nothing done yet." : "Reading what it did..."}</li>`]]);
  steadyPulses(list);
  if (following) box.scrollTop = box.scrollHeight;
}

async function readActivities() {
  if (view !== "live" || !state || document.visibilityState !== "visible") return;
  await Promise.all((state.runner.tasks || []).map(async (live) => {
    if (!activities.has(live.run_key)) activities.set(live.run_key, new Activity(live.task_id));
    const activity = activities.get(live.run_key);
    try {
      if (!(await activity.update()) || view !== "live") return;
    } catch (err) {
      return; // the next turn tries again
    }
    const tile = $(`.live-view [data-id="${CSS.escape(live.task_id)}"]`);
    if (tile && activities.get(live.run_key) === activity) drawActivity(tile, live);
  }));
}

setInterval(readActivities, 2000);

function setupLive() {
  $(".live-view").addEventListener("click", (e) => {
    if (e.target.closest("[data-free]")) return void startQueue();
    const tile = e.target.closest(".tile[data-id]");
    const button = e.target.closest("[data-tile]");
    if (!tile || !button) return undefined;
    if (button.dataset.tile === "pause") pauseTask(tile.dataset.id);
    else openTask(tile.dataset.id, "log");
    return undefined;
  });
}

VIEWS.live = { title: "Live runs", render: renderLive, enter: readActivities, setup: setupLive, search: true };
