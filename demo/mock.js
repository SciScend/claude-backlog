// The live demo's stand-in for the service: it answers what the page asks for, from the
// answers that sample.py saved (answers.js), and plays the queue in the browser. Nothing
// is sent anywhere. The first script of the page; docs/design.md, section 10, "The live
// demo".
"use strict";

(() => {

// --- what the page remembers --------------------------------------------------------

// Only the theme stays, under a name that no real board uses; the rest begins anew.
const THEME = "backlog.theme";
const KEPT_THEME = "claude-backlog-demo.theme";
let browser = null;
try { browser = globalThis.localStorage; } catch (err) { /* private mode */ }
const remembered = new Map();
const guarded = (use) => { try { return use(); } catch (err) { return null; } };
Object.defineProperty(globalThis, "localStorage", { configurable: true, value: {
  getItem: (key) => (key === THEME ? guarded(() => browser.getItem(KEPT_THEME)) : remembered.get(key) ?? null),
  setItem(key, value) {
    if (key === THEME) guarded(() => browser.setItem(KEPT_THEME, value));
    else remembered.set(key, String(value));
  },
  removeItem(key) {
    if (key === THEME) guarded(() => browser.removeItem(KEPT_THEME));
    else remembered.delete(key);
  },
} });

// --- the clock -----------------------------------------------------------------------------

let ahead = 0; // by how much advance() is ahead of the computer's clock, in seconds
const now = () => Date.now() / 1000 + ahead;
const DAY = 86400;

// The saved answers with their times moved to the visit: seconds since 1970, which no
// other number comes near, and the days of the statistics.
function moved(value, by, days) {
  if (typeof value === "number") return value > 1.7e9 && value < 1.9e9 ? value + by : value;
  if (typeof value === "string") {
    if (!/^\d{4}-\d\d-\d\d$/.test(value)) return value;
    return new Date(Date.parse(value) + days * DAY * 1000).toISOString().slice(0, 10);
  }
  if (Array.isArray(value)) return value.map((v) => moved(v, by, days));
  if (value && typeof value === "object") return Object.fromEntries(Object.entries(value).map(([k, v]) => [k, moved(v, by, days)]));
  return value;
}

const copy = (value) => JSON.parse(JSON.stringify(value));

// --- the world -------------------------------------------------------------------------------

class Refused extends Error {
  constructor(message, status = 400) { super(message); this.status = status; }
}
const NOT_HERE = "This is not a part of the demo";

let answers = null; // of the service, as they were built
let state = null; // the answer of /api/state, without the tasks
let runner = null;
let automatic = null; // how much nightshift's plan keeps for the user
let tasks = null; // Map: id -> {task, detail, runs, diff, end, script, at, run}
let nextNumber = 0;
let nextRun = 0;
let extraSlots = new Set(); // the tasks that Run now starts next to the others
let sinceChange = 0;

// Of a finished task, what its last attempt left. The rest of it may be the visitor's.
const RESULT = ["branch", "worktree", "base_commit", "base_ref", "kept_base", "kept_tip", "current_agent",
  "last_model", "last_agent", "last_effort", "last_outcome", "commits", "decisions", "decisions_tab", "decision", "has_worktree"];
const RESULT_DETAIL = ["summary_html", "decisions", "commits", "files", "merge_command", "merge", "files_used", "starts_from", "deleted_branch"];

function begin() {
  if (tasks) return;
  const built = globalThis.DEMO_ANSWERS;
  const today = new Date();
  const days = Math.round((Date.UTC(today.getFullYear(), today.getMonth(), today.getDate()) - built.now * 1000) / (DAY * 1000) + 0.5);
  answers = moved(built, now() - built.now, days);
  state = answers.start.state;
  runner = state.runner;
  automatic = { ...state.usage.usage.shares };
  tasks = new Map();
  for (const [id, { detail, runs, diff }] of Object.entries(answers.start.tasks)) {
    add(id, detail, runs, diff, answers.finished[id], answers.plays[id]);
  }
  for (const live of runner.tasks) {
    const t = tasks.get(live.task_id);
    // The rows that it has already are not to come again.
    const rows = t.runs.get(t.detail.runs[0].id).filter((row) => row.event !== "session");
    t.at = Math.max(t.at, t.script[rows.length - 1][0]);
    t.run = { id: t.detail.runs[0].id, from: 0, worked: live.worked, began: live.started_at, waits: null, stops: null };
  }
  remembered.set("backlog.last-project", JSON.stringify(answers.start.paths["/api/projects"].recent[0]));
}

function add(id, detail, runs, diff, end, play) {
  const number = Number(/\d+$/.exec(id)[0]);
  nextNumber = Math.max(nextNumber, number + 1);
  for (const run of detail.runs) nextRun = Math.max(nextRun, run.id + 1);
  const t = { task: detail.task, detail, diff, end, play, at: play ? play.at : 1, run: null, wrote: null, script: end ? scriptOf(end, play.from) : [],
    runs: new Map(Object.entries(runs).map(([run, { activity }]) => [Number(run), activity.rows])) };
  tasks.set(id, t);
  return t;
}

// All that a task does, each with the part of its work after which it comes, from 0 to 1.
// `from`: the part where the last of its attempts began.
function scriptOf({ detail, runs }, from) {
  return [...detail.runs].reverse().flatMap((run, i, all) => {
    const [start, end] = all.length === 1 ? [0, 1] : i ? [from, 1] : [0, from];
    const part = (time) => start + ((time - run.started_at) / (run.ended_at - run.started_at)) * (end - start);
    return runs[run.id].activity.rows.filter((row) => row.event !== "session").map((row) => [Math.min(1, part(row.time)), row]);
  });
}

const find = (id) => tasks.get(id) || refuse(`no task '${id}'`, 404);
const refuse = (message, status) => { throw new Refused(message, status); };
const all = () => [...tasks.values()];
const onBoard = () => all().filter((t) => t.task.status !== "archived")
  .sort((a, b) => a.task.priority - b.task.priority || a.task.position - b.task.position || a.task.created_at - b.task.created_at);
const withStatus = (status) => onBoard().filter((t) => t.task.status === status);
const sum = (list) => list.reduce((total, n) => total + (n || 0), 0);

// --- the rules of the queue -------------------------------------------------------------------

// What a task waits for, or null: the one that it starts after.
function before(t) {
  const other = t.task.after_task && tasks.get(t.task.after_task);
  if (!other || other.task.status === "done" || other.task.archived_from === "done") return null;
  return other;
}
const openBlocking = (t) => t.task.questions.filter((q) => q.blocking && !q.answer);

function runNowProblem(t) {
  const { status } = t.task;
  if (status === "running") return "the task is running already";
  if (!["queued", "hold"].includes(status)) return "the task is not in the queue or on hold";
  if (status === "hold" && openBlocking(t).length) return "answer the questions that block this task first";
  const other = before(t);
  if (other && other.task.status === "archived") return `the task waits for "${other.task.title}", which was archived before it was done`;
  return other ? `the task waits for "${other.task.title}" to finish first` : null;
}

// Puts a task into a state at a place of its priority; without one, at the end.
function move(t, status, priority = null, index = null) {
  const { task } = t;
  if (!["hold", "queued"].includes(status)) refuse("tasks can only be moved to the queue or on hold");
  if (task.status === "running") refuse("the task is running; stop it first");
  if (task.status === "drafting") refuse("Claude is still writing the prompt; wait for the draft");
  if (status === "queued" && task.status === "hold" && openBlocking(t).length) refuse("answer the questions that block this task first");
  if (["done", "attention", "archived"].includes(task.status)) {
    // A new round: it goes on where it failed, or does all of it again.
    Object.assign(task, { attempts: 0, windows_used: null, finished_at: null, note: null, archived_from: null });
    if (t.at >= 1) t.at = 0;
  }
  if (status === "queued" && task.paused) Object.assign(task, { paused: false, note: null });
  const prio = Number(priority) || task.priority;
  const group = withStatus(status).filter((o) => o !== t && o.task.priority === prio);
  group.splice(index ?? group.length, 0, t);
  Object.assign(task, { status, priority: prio, updated_at: now() });
  group.forEach((o, i) => { o.task.position = i + 1; });
}

// The limit that all tasks wait at, or null.
function limitWait() {
  const { settings, usage: { usage } } = state;
  const ceiling = settings.window_limit ?? state.window_ceiling;
  if (ceiling < 100 && usage.five_hour_pct >= ceiling - settings.window_margin) {
    return { until: usage.five_hour_resets, reason: "window-limit", line: "" };
  }
  if (usage.weekly_pct >= usage.shares.ceiling - settings.week_margin) {
    return { until: usage.shares.changes_at, reason: "reserve", line: "" };
  }
  return null;
}

// What nightshift says of a next task, by the clock of the 5 hours.
const FIVE_HOURS = 5 * 3600;
const LITTLE_USED = 20;
function nextTask() {
  const { five_hour_pct: pct, five_hour_resets: resets } = state.usage.usage;
  const at = now();
  if (at >= resets) return { allowed: true, code: null, clock: null, clock_at: at, starts_at: null };
  const began = resets - FIVE_HOURS;
  const reaches = Math.min(resets, began + (pct / 100) * FIVE_HOURS);
  const allowed = pct < LITTLE_USED || at >= reaches;
  return { allowed, code: allowed ? null : "ahead", clock: ((at - began) / FIVE_HOURS) * 100, clock_at: at, starts_at: allowed ? null : reaches };
}

// The next task waits for the clock, or nothing does any more.
function hold(waits) {
  const { clock, starts_at } = nextTask();
  const was = runner.clock_held.claude;
  if (!waits && !was) return;
  runner.clock_held = waits ? { claude: { code: "ahead", starts_at, used: state.usage.usage.five_hour_pct, clock } } : {};
  if (!waits || !was || was.starts_at !== starts_at) changed();
}

// Starts what may start, or ends the run when nothing is left.
function fill() {
  if (runner.state === "idle") return;
  const running = withStatus("running");
  const ended = runner.stop_mode ? "stopped by you" : runner.until && now() >= runner.until ? "the 'until' time has passed" : null;
  if (!ended) {
    const ready = withStatus("queued").filter((t) => !before(t));
    const wished = ready.filter((t) => extraSlots.has(t.task.id));
    const place = running.length < state.settings.parallel;
    const free = state.settings.window_limit != null || nextTask().allowed;
    // A task that goes on does not wait for the clock.
    const next = wished[0] || (place && ready.find((t) => free || t.detail.session_kept));
    hold(Boolean(place && !next && ready.length));
    if (place && !next && ready.length) return;
    if (next && (wished.length || !running.length || !limitWait())) {
      start(next);
      fill();
      return;
    }
  }
  if (ended) hold(false);
  if (running.length) return;
  const reason = ended || (withStatus("queued").length ? "the tasks left in the queue wait for other tasks" : "the queue is empty");
  Object.assign(runner, { state: "idle", stop_mode: null, stop_cause: null, until: null, last_stop: { reason, at: now(), trigger: runner.trigger } });
  extraSlots = new Set();
  changed();
}

function startQueue(until = null) {
  if (runner.state !== "idle") return false;
  Object.assign(runner, { state: "running", trigger: "run-now", until, started_at: now(), stop_mode: null, stop_cause: null });
  return true;
}

// --- an attempt ----------------------------------------------------------------------------------

const FULL_NAMES = { opus: "claude-opus-5-6", sonnet: "claude-sonnet-5-6", haiku: "claude-haiku-5-5", fable: "claude-fable-5-2" };

function start(t) {
  const { task, detail, end } = t;
  extraSlots.delete(task.id);
  const id = nextRun++;
  const model = task.model || state.settings.model;
  const last = end.detail.runs[0];
  detail.runs.unshift({ ...last, id, task_id: task.id, started_at: now(), ended_at: null, exit_code: null, result: null, worked: null, windows: 1,
    session: detail.session_kept ? "continued" : "fresh", session_note: detail.session_kept ? "of the attempt before" : "the first attempt",
    model: FULL_NAMES[model] || model || last.model, effort: task.effort || state.settings.effort || last.effort,
    log_path: `${detail.task_dir}/logs/${id}.log`, decision_mode: task.decision_mode || state.settings.decision_mode });
  t.runs.set(id, [{ time: now(), event: "session" }]);
  t.run = { id, from: t.at, worked: 0, began: now(), waits: null, stops: null };
  const of = end.detail.task;
  Object.assign(task, { status: "running", note: null, finished_at: null, fixed: true, updated_at: now(), current_agent: "claude",
    branch: of.branch, worktree: of.worktree, base_commit: of.base_commit, base_ref: of.base_ref, merged: false, merged_into: null });
  Object.assign(detail, { summary_html: null, decisions: null, merge: null, deleted_branch: null });
  if (!t.at) Object.assign(detail, { commits: [], files: [], state_md: null }), t.diff = { text: "", cut: false };
  changed();
}

const costOf = (t) => t.play.weight * (t.at - t.run.from); // of the attempt that runs

// The attempt ends; the task goes where the caller says.
function endRun(t, result, code) {
  const [run] = t.detail.runs;
  const weight = costOf(t);
  Object.assign(run, { ended_at: now(), exit_code: code, result, worked: t.run.worked, waited: 0, weight,
    window_spent: weight * answers.rates.window, spent: weight * answers.rates.week });
  Object.assign(t.task, { windows_used: (t.task.windows_used || 0) + 1, updated_at: now(),
    last_model: run.model, last_agent: "claude", last_effort: run.effort, last_outcome: result });
  t.run = null;
}

function finish(t) {
  t.at = 1;
  endRun(t, "done", 0);
  const { task, detail, end } = t;
  const { last_model: model, last_effort: effort } = task;
  for (const key of RESULT) task[key] = copy(end.detail.task[key]);
  for (const key of RESULT_DETAIL) detail[key] = copy(end.detail[key]);
  detail.session_kept = false;
  t.diff = end.diff;
  Object.assign(task, { status: "done", attempts: task.attempts + 1, finished_at: now(), note: null, last_model: model, last_effort: effort });
}

function interrupt(t) {
  const paused = t.run.stops.how === "paused";
  endRun(t, t.run.stops.how, paused ? -130 : 130);
  t.detail.session_kept = true;
  t.task.status = "hold"; // only for move()
  if (!paused) move(t, "queued", null, 0);
  Object.assign(t.task, paused ? { paused: true, note: "paused by you" } : { note: "stopped" });
}

// One second or so of the life of a running task.
function work(t, seconds) {
  const rows = t.runs.get(t.run.id);
  if (t.run.stops) {
    if (now() >= t.run.stops.at) { interrupt(t); changed(); }
    return;
  }
  const wait = limitWait();
  if (Boolean(wait) !== Boolean(t.run.waits)) {
    rows.push(wait ? { time: now(), event: "wait", reason: wait.reason, until: wait.until } : { time: now(), event: "wait-end" });
    changed();
  }
  t.run.waits = wait;
  if (wait) return;
  const from = t.at;
  t.at = Math.min(1, t.at + seconds / t.play.seconds);
  t.run.worked += seconds;
  for (const [part, row] of t.script) if (part > from && part <= t.at) rows.push({ ...row, id: row.id && `${row.id}-${t.run.id}`, time: now() });
  for (const note of t.detail.notes) {
    if (note.read || now() - note.at < 8) continue;
    note.read = true;
    rows.push({ time: now(), event: "action", id: `note-${note.at}`, tool: "Read", target: "NOTES.md" }, { time: now(), event: "action-end", id: `note-${note.at}`, failed: false });
    changed();
  }
  const spent = t.play.weight * (t.at - from);
  const { usage } = state.usage;
  usage.five_hour_pct = Math.min(100, usage.five_hour_pct + spent * answers.rates.window);
  usage.weekly_pct += spent * answers.rates.week;
  state.spend.today += spent;
  state.spend.week += spent;
  keep();
  if (t.play.ticks.some((tick) => tick > from && tick <= t.at)) changed();
  if (t.at >= 1) { finish(t); changed(); }
}

// The shares of the week, after the usage or "keep for me" changed.
function keep() {
  const { settings, usage: { usage } } = state;
  const manual = settings.keep != null;
  const kept = manual ? settings.keep : automatic.kept;
  Object.assign(usage.shares, { week_pct: usage.weekly_pct, tasks: usage.weekly_pct - usage.shares.mine, kept, ceiling: 100 - kept,
    leftover: Math.max(0, 100 - kept - usage.weekly_pct), mode: manual ? "manual" : "auto",
    changes_at: manual ? usage.weekly_resets : automatic.changes_at });
}

function tick(seconds) {
  for (const t of withStatus("running")) work(t, seconds);
  for (const t of withStatus("drafting")) if (now() >= t.wrote) { drafted(t); changed(); }
  fill();
  sinceChange += seconds;
  if (sinceChange >= 10 && withStatus("running").length) changed(); // a new reading of the usage
}

// --- the tasks as the page gets them ------------------------------------------------------------------

function steps(t) {
  const { end, play, at } = t;
  // The task writes its list at the start.
  if (!end || (t.run ? at < 0.03 : !t.detail.runs.length)) return t.end ? null : t.detail.steps;
  return end.detail.steps.map(({ name }, i) => ({ name, done: play.ticks[i] <= at }));
}

// Fills in what follows from the other tasks and from the attempts.
function full(t) {
  const { task, detail, run } = t;
  const other = task.after_task && tasks.get(task.after_task);
  const waiting = Boolean(before(t)) && ["queued", "hold"].includes(task.status);
  const blocking = openBlocking(t).length;
  if (t.end) {
    const costs = detail.runs.map((r) => (r.ended_at ? r.weight : costOf(t)));
    const worked = detail.runs.map((r) => (r.ended_at ? r.worked : run.worked));
    Object.assign(task, { cost: costs.length ? sum(costs) : null, worked: worked.length ? sum(worked) : null });
  }
  const within = t.end && t.end.detail.task.included_in;
  const others = within && tasks.get(within.task_id);
  return Object.assign(task, {
    priority_name: { 1: "high", 2: "normal", 3: "low" }[task.priority],
    after_title: other ? other.task.title : null, waiting, waits_in_vain: waiting && other.task.status === "archived", blocking,
    needs: task.status === "attention" ? (task.last_outcome === "windows" ? "windows" : "failed") : task.status === "hold" && blocking ? "question" : null,
    new: Boolean(task.finished_at && (task.seen_at || 0) < task.finished_at),
    included_in: task.status === "done" && !task.merged && others && others.task.status === "done" ? within : null,
    followers: onBoard().filter((o) => o.task.after_task === task.id).map((o) => ({ task_id: o.task.id, with: o.task.title, status: o.task.status })),
  });
}

function card(t) {
  const { prompt, description, ...rest } = full(t);
  return rest;
}

// The list of the archived ones is told less.
function archivedCard(t) {
  const { after_title, waiting, waits_in_vain, merged, merged_into, conflicts, included_in, unchecked, overlaps, followers, ...rest } = card(t);
  return rest;
}

function live(t) {
  const { task, run } = t;
  const rows = t.runs.get(run.id);
  const last = rows.findLast((row) => row.event === "action");
  const cost = costOf(t);
  return { task_id: task.id, started_at: run.began, run_key: `${task.id}-${run.id}`, pausing: Boolean(run.stops && run.stops.how === "paused"),
    spent: cost * answers.rates.week, cost, week_spent: sum(t.detail.runs.map((r) => (r.ended_at ? r.spent : cost * answers.rates.week))),
    budget: task.budget ?? state.settings.budget, agent: "claude", waiting: run.waits, worked: run.worked, worked_at: now(),
    action: last && !run.waits ? { time: last.time, tool: last.tool, target: last.target, ended: rows.some((r) => r.event === "action-end" && r.id === last.id),
      failed: rows.some((r) => r.event === "action-end" && r.id === last.id && r.failed) } : null,
    steps: steps(t) };
}

const runnerNow = () => ({ ...runner, tasks: withStatus("running").map(live) });

function projects() {
  return state.projects.map((p) => {
    const own = onBoard().filter((t) => t.task.project_dir === p.dir);
    return { ...p, open: own.filter((t) => t.task.status !== "done").length, tasks: own.length };
  }).sort((a, b) => !a.open - !b.open || a.name.localeCompare(b.name));
}

function wholeState() {
  const usage = { ...state.usage, usage: { ...state.usage.usage, next_task: nextTask() } };
  return { ...state, tasks: onBoard().map(card), projects: projects(), runner: runnerNow(), now: now(),
    usage: { ...usage, read_at: now(), value_at: now() } };
}

// What the attempts used, for the tab Usage.
function usageOf(t) {
  const { detail, run, end } = t;
  if (!end || !detail.runs.length) return detail.usage;
  const cost = t.task.cost;
  const found = copy(end.detail.usage);
  found.worked.value = sum(detail.runs.filter((r) => r.ended_at).map((r) => r.worked)) || null;
  found.windows = detail.runs.length;
  Object.assign(found.agents[0].window, { value: cost * answers.rates.window });
  Object.assign(found.agents[0].week, { value: cost * answers.rates.week });
  if (found.expected) {
    const { unit, low, high } = found.expected;
    const value = (cost * answers.rates.window) / (unit === "windows" ? 100 : 1);
    const finished = !run && t.task.status === "done";
    Object.assign(found.expected, { finished, result: value > high ? "more" : finished && value < low ? "less" : "within" });
  }
  return found;
}

function filesUsed(t) {
  if (!t.run) return t.detail.files_used;
  const own = t.runs.get(t.run.id).filter((row) => row.event === "action");
  const files = (tools) => [...new Set(own.filter((row) => tools.includes(row.tool)).map((row) => row.target))];
  const changedFiles = files(["Edit", "Write"]);
  return { changed: changedFiles, read: files(["Read"]).filter((f) => !changedFiles.includes(f)) };
}

function wholeTask(t) {
  const task = full(t);
  const running = t.run && { waiting: t.run.waits, worked: t.run.worked, worked_at: now() };
  const runs = t.detail.runs.map((r) => (r.ended_at ? r : { ...r, weight: costOf(t), spent: costOf(t) * answers.rates.week, window_spent: costOf(t) * answers.rates.window }));
  return { ...t.detail, task, runs, steps: steps(t), usage: usageOf(t), files_used: filesUsed(t), run_now_problem: runNowProblem(t),
    waiting: null, worked: null, worked_at: null, ...running, state_md: t.task.status === "done" && t.end ? t.end.detail.state_md : t.detail.state_md };
}

// --- a new task ------------------------------------------------------------------------------------------

const slug = (text) => text.normalize("NFKD").toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+/, "").slice(0, 32).replace(/-+$/, "") || "task";

function firstLine(text) {
  const headings = state.default_prompt_template.split("\n").filter((line) => line.startsWith("#"));
  const line = text.split("\n").find((l) => l.trim() && !headings.includes(l.trim())) || "";
  return line.replace(/^[#\s]+/, "").trim().slice(0, 80) || "Untitled task";
}

function create(data) {
  const prompt = (data.prompt || "").trim();
  const description = (data.description || "").trim();
  if (!prompt && !description) refuse("the prompt is empty");
  const project = knownProject(data.project_dir);
  const title = (data.title || "").trim() || firstLine(prompt || description);
  const id = `${slug(title)}-${nextNumber}`;
  // The saved task that is there for this, with the new name and the chosen project.
  const from = answers.fresh.detail.task;
  const renamed = (value) => JSON.parse(JSON.stringify(value).replaceAll(from.id, id).replaceAll(from.project_dir, project));
  const t = add(id, renamed(answers.fresh.detail), {}, { text: "", cut: false }, renamed(answers.finished[from.id]), answers.plays[from.id]);
  const chosen = Object.fromEntries(["model", "effort", "max_windows", "agent", "decision_mode", "after_task", "base_branch", "resume_session"].map((key) => [key, data[key] ?? t.task[key]]));
  Object.assign(t.task, chosen, { title, prompt, description: description || null, created_at: now(), updated_at: now(), priority: { high: 1, normal: 2, low: 3 }[data.priority] || Number(data.priority) || 2,
    budget: Number(data.budget) || null, use_leftover: Number(data.use_leftover !== false), written_by: null, written_effort: null });
  t.detail.starts_from = t.task.after_task ? find(t.task.after_task).task.branch || `backlog/${t.task.after_task}` : t.task.base_branch;
  t.detail.written = prompt ? "Written by you" : null;
  const status = data.status === "hold" ? "hold" : "queued";
  move(t, status);
  if (!prompt) {
    Object.assign(t.task, { status: "drafting", draft_target: status });
    t.wrote = now() + 7;
  }
  return t;
}

// Claude has written the prompt from the description.
function drafted(t) {
  const { task, detail } = t;
  task.status = task.draft_target;
  task.prompt = `## Goal\n${task.description}\n\n## Context\nSee \`README.md\` for how the project is built and tested.\n\n`
    + "## Constraints\nNo new dependencies. Nothing else changes.\n\n## Done when\n- The tests of the project pass, with one for the change.\n\n"
    + "(In this demo no agent writes the prompt. In a real board Claude reads the project for it.)\n";
  detail.written = "Written by Sonnet 5.6, low effort";
  move(t, task.draft_target);
}

function knownProject(folder) {
  const path = String(folder || "").trim().replace(/^~(?=\/|$)/, answers.start.paths["/api/projects"].home).replace(/\/+$/, "");
  if (!state.projects.some((p) => p.dir === path)) {
    refuse(`${NOT_HERE}: it cannot see the folders of your computer. Choose ${state.projects.map((p) => p.name).join(", ").replace(/, ([^,]*)$/, " or $1")}.`);
  }
  return path;
}

// --- the actions --------------------------------------------------------------------------------------------

const ACTIONS = {
  "run-next": (t) => move(t, "queued", 1, 0),
  "run-now"(t) {
    const problem = runNowProblem(t);
    if (problem) refuse(problem);
    const running = withStatus("running");
    if (runner.stop_mode) {
      move(t, "queued", 1, 0);
      return { started: false, message: "The task is at the top of the queue, but the queue is stopping: press Run now again when it has stopped." };
    }
    move(t, "queued", 1, 0);
    if (startQueue()) {
      extraSlots.add(t.task.id);
      return { started: true, message: "The queue started with this task." };
    }
    const most = state.settings.parallel + 2;
    if (running.length >= most) {
      return { started: false, message: `The task is at the top of the queue: it starts when the queue has room. ${running.length} tasks run already, the most that Run now allows (2 above "Parallel tasks").` };
    }
    extraSlots.add(t.task.id);
    const beside = running.length === 1 ? `"${running[0].task.title}"` : `${running.length} running tasks`;
    return { started: false, message: `The task starts in a moment${running.length ? `, next to ${beside}. They share the same 5-hour window, so it fills faster.` : "."}` };
  },
  hold: (t) => move(t, "hold"),
  pause(t) {
    if (!t.run) refuse("the task is not running");
    t.run.stops = t.run.stops || { how: "paused", at: now() + 2 };
  },
  resume(t) {
    move(t, "queued", null, 0);
    return { started: startQueue() };
  },
  fresh(t) { t.detail.session_kept = false; },
  queue: (t) => move(t, "queued"),
  retry(t, { note }) {
    move(t, "queued");
    if (String(note || "").trim()) t.detail.notes.push({ at: now(), text: note.trim(), read: false });
  },
  seen(t) { t.task.seen_at = now(); },
  merge(t) {
    const merged = answers.merged[t.task.id];
    if (!t.detail.merge || !merged) refuse("there is nothing to merge: the branch is merged already, or has no commits of its own");
    for (const one of [t, ...all().filter((o) => full(o).included_in?.task_id === t.task.id)]) {
      one.task.merged = true;
      one.task.merged_into = one.task.base_branch;
      one.detail.merge = null;
    }
    return merged;
  },
  archive(t) {
    remove(t);
    Object.assign(t.task, { archived_from: t.task.status, status: "archived", worktree: null, has_worktree: false, updated_at: now() });
  },
  "remove-worktree"(t) {
    const keep = whyKept(t);
    if (keep) refuse(`the worktree is kept: ${keep}`);
    Object.assign(t.task, { worktree: null, has_worktree: false });
    return { freed: WORKTREE_SIZE };
  },
  delete(t) {
    remove(t);
    tasks.delete(t.task.id);
    for (const other of all()) if (other.task.after_task === t.task.id) other.task.after_task = null;
    return { deleted: t.task.id };
  },
  "delete-branch"(t) {
    remove(t);
    Object.assign(t.task, { branch: null, worktree: null, has_worktree: false, base_commit: null, base_ref: null, attempts: 0, windows_used: null, fixed: false });
    Object.assign(t.detail, { merge: null, merge_command: null, deleted_branch: t.task.merged ? "merged" : null });
    if (t.task.merged) return;
    t.at = 0;
    t.task.commits = 0;
    Object.assign(t.detail, { commits: [], files: [] });
    t.diff = { text: "", cut: false };
  },
};

// "Remove merged worktrees": each one of the demo takes as much.
const WORKTREE_SIZE = 38e6;

function whyKept(t) {
  if (t.run) return "it is running";
  if (t.task.status !== "done") return { queued: "it is in the queue", hold: "it is on hold" }[t.task.status] || "it needs attention";
  return t.task.merged ? null : `it is not merged into ${t.task.base_branch}`;
}

const worktrees = () => all().filter((t) => t.task.has_worktree).map((t) => {
  const { id, title, project_dir, repo_root, branch } = t.task;
  const keep = whyKept(t);
  return { id, title, project_dir, repo_root, branch, keep, size: keep ? 0 : WORKTREE_SIZE };
});

function remove(t) {
  if (t.run) refuse("the task is running; stop it first");
}

function act(t, data) {
  const name = String(data.action);
  if (!Object.hasOwn(ACTIONS, name)) refuse(`${NOT_HERE}. In a real board it works.`);
  const more = ACTIONS[name](t, data);
  return more && more.deleted ? more : { task: full(t), ...more };
}

function answer(t, given) {
  if (t.run) refuse("the task is running; stop it first");
  const { questions } = t.task;
  for (const [key, value] of Object.entries(given || {})) {
    if (!questions[key]) refuse(`no question '${key}'`);
    questions[key].answer = String(value || "").trim();
  }
  if (t.task.status === "hold" && questions.length && !openBlocking(t).length) move(t, "queued", null, 0);
}

const EDITABLE = ["title", "prompt", "priority", "model", "effort", "max_windows", "budget", "use_leftover", "resume_session", "base_branch", "after_task", "agent", "decision_mode"];
const NUMBERS = ["priority", "budget", "use_leftover", "resume_session"];

function change(t, data) {
  const { task, detail } = t;
  if (data.project_dir !== undefined) refuse(`${NOT_HERE}: a task stays in its project here.`);
  for (const [key, value] of Object.entries(data)) {
    if (!EDITABLE.includes(key)) refuse(`cannot change ${key}`);
    if (["title", "prompt"].includes(key) && !String(value).trim()) refuse(`the ${key} is empty`);
  }
  if ("prompt" in data && task.prompt.trim() !== data.prompt.trim() && detail.written && !/you$/.test(detail.written)) detail.written += ", edited by you";
  if ("priority" in data && Number(data.priority) !== task.priority) {
    task.position = Math.max(0, ...withStatus(task.status).filter((o) => o.task.priority === Number(data.priority)).map((o) => o.task.position)) + 1;
  }
  for (const [key, value] of Object.entries(data)) task[key] = value === "" || value == null ? null : NUMBERS.includes(key) ? Number(value) : value;
  task.updated_at = now();
}

function saveSettings(data) {
  const { settings, setting_defaults: defaults } = state;
  for (const [key, value] of Object.entries(data)) {
    if (!(key in defaults)) refuse(`unknown setting '${key}'`);
    settings[key] = value ?? defaults[key];
    state.settings_saved = [...new Set([...state.settings_saved, key])].filter((k) => k !== key || value != null).sort();
  }
  keep();
  return { settings };
}

function run(data) {
  const said = (started, running, message) => ({ started, running, message, runner: runnerNow() });
  let until = null;
  if (data.until) {
    const at = new Date();
    at.setHours(...data.until.split(":").map(Number), 0, 0);
    until = at.getTime() / 1000 + (at.getTime() <= Date.now() ? DAY : 0);
  }
  if (runner.stop_mode) return said(false, false, "The queue is stopping. Start it again when it has stopped.");
  if (!startQueue(until)) return said(false, true, "The queue runs already; nothing is changed.");
  return said(true, true, `The queue is started.${until ? ` No new task after ${data.until}.` : ""}`);
}

function stop(data) {
  if (runner.state === "idle") return { stopped: false, runner: runnerNow() };
  Object.assign(runner, { state: "stopping", stop_mode: data.now ? "now" : runner.stop_mode || "after", stop_cause: "you" });
  if (data.now) for (const t of withStatus("running")) t.run.stops = t.run.stops || { how: "interrupted", at: now() + 2 };
  return { stopped: true, runner: runnerNow() };
}

// --- what the page asks for ------------------------------------------------------------------------------------

function activity(t, query) {
  const id = Number(query.get("run")) || (t.detail.runs[0] && t.detail.runs[0].id);
  const rows = t.runs.get(id);
  const offset = Math.max(0, Number(query.get("offset")) || 0);
  return { run: id || null, running: Boolean(t.run && t.run.id === id), rows: (rows || []).slice(offset), offset: rows ? rows.length : 0, more: false, cut: false,
    known: Boolean(rows && rows.length) };
}

// The log has a line for each row of the activity.
function log(t, query) {
  const { run, rows, running } = activity(t, new URLSearchParams({ run: query.get("run") || "" }));
  if (!run) return { run: null, text: "", offset: 0, cut: false, more: false };
  const pad = (n) => String(n).padStart(2, "0");
  const stamp = (time) => {
    const d = new Date(time * 1000);
    return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
  };
  const failed = new Set(rows.filter((row) => row.failed).map((row) => row.id));
  const words = { session: () => "Running: claude -p", say: (row) => row.text, wait: () => "Waiting at a limit", "wait-end": () => "Going on",
    action: (row) => `[${row.tool}] ${row.target}${failed.has(row.id) ? " (failed)" : ""}` };
  const text = rows.filter((row) => words[row.event]).map((row) => `${stamp(row.time)} - INFO - ${words[row.event](row)}\n`).join("");
  const offset = Math.max(0, Number(query.get("offset")) || 0);
  return { run, text: text.slice(offset), offset: text.length, running, cut: false, more: false, waiting: running ? t.run.waits : null,
    worked: running ? t.run.worked : t.detail.runs.find((r) => r.id === run).worked, worked_at: now() };
}

function stats(query) {
  const [days, project] = [query.get("days") || "", query.get("project") || ""];
  const found = Object.entries(answers.start.paths).find(([path]) => {
    const [name, own] = [path.split("?")[0], new URLSearchParams(path.split("?")[1])];
    return name === "/api/stats" && (own.get("days") || "") === days && (own.get("project") || "") === project;
  });
  return found ? found[1] : refuse(`${NOT_HERE}: it has the statistics of the periods that the page offers.`);
}

const noPhone = () => refuse(`${NOT_HERE}: a real board can be opened on your phone through your own Tailscale network, and shows its address and a QR code here.`);
const noPush = () => refuse(`${NOT_HERE}: a real board sends messages to your phone.`);
const noCommit = () => refuse(`${NOT_HERE}: there is no repository here to commit in.`);

// The routes of the service (create_app in server.py), in the same words.
const ROUTES = {
  "GET /api/state": wholeState,
  "GET /api/live": () => ({ runner: runnerNow(), now: now() }),
  "GET /api/stats": ({ query }) => stats(query),
  "GET /api/settled": () => answers.start.paths["/api/settled"],
  "GET /api/archived": () => ({ tasks: all().filter((t) => t.task.status === "archived").sort((a, b) => b.task.updated_at - a.task.updated_at).map(archivedCard) }),
  "GET /api/worktrees": () => ({ tasks: worktrees() }),
  "POST /api/tasks": ({ data }) => ({ task: full(create(data)) }),
  "GET /api/tasks/{task_id}": ({ t }) => wholeTask(t),
  "PATCH /api/tasks/{task_id}": ({ t, data }) => { change(t, data); return { task: full(t) }; },
  "POST /api/tasks/{task_id}/move": ({ t, data }) => { move(t, data.status || "queued", data.priority, data.index); return { task: full(t) }; },
  "POST /api/tasks/{task_id}/action": ({ t, data }) => act(t, data),
  "POST /api/tasks/{task_id}/answers": ({ t, data }) => { answer(t, data.answers); return { task: full(t) }; },
  "GET /api/tasks/{task_id}/diff": ({ t }) => t.diff,
  "GET /api/tasks/{task_id}/log": ({ t, query }) => log(t, query),
  "GET /api/tasks/{task_id}/activity": ({ t, query }) => activity(t, query),
  "POST /api/tasks/{task_id}/note": ({ t, data }) => {
    if (!String(data.text || "").trim()) refuse("the note is empty");
    t.detail.notes.push({ at: now(), text: data.text.trim(), read: false });
    return { notes: t.detail.notes };
  },
  "POST /api/run": ({ data }) => run(data),
  "POST /api/stop": ({ data }) => stop(data),
  "PUT /api/settings": ({ data }) => saveSettings(data),
  "GET /api/projects": () => answers.start.paths["/api/projects"],
  "GET /api/folders": ({ query }) => {
    const { home } = answers.start.paths["/api/projects"];
    const path = query.get("path").replace(/^~/, home).replace(/\/*$/, "/");
    return answers.start.paths[`/api/folders?path=${path}`] || { path, folders: [] };
  },
  "GET /api/project-info": ({ query }) => answers.start.paths[`/api/project-info?path=${knownProject(query.get("path"))}`],
  "GET /api/project-changes": noCommit,
  "POST /api/project-commit": noCommit,
  "GET /api/phone": noPhone,
  "GET /api/push": noPush,
  "POST /api/push/setup": noPush,
  "POST /api/push/test": noPush,
  "GET /api/phone/qr.svg": noPhone,
};

const PATTERNS = Object.entries(ROUTES).map(([name, reply]) => {
  const [method, path] = name.split(" ");
  return { method, reply, path: new RegExp(`^${path.replace("{task_id}", "([^/]+)").replaceAll(".", "\\.")}$`) };
});

function reply(method, address, body) {
  const [path, query] = address.split("?");
  for (const route of PATTERNS) {
    const match = route.method === method && route.path.exec(path);
    if (!match) continue;
    begin();
    const t = match[1] && find(decodeURIComponent(match[1]));
    const found = route.reply({ t, query: new URLSearchParams(query), data: body ? JSON.parse(body) : {} });
    if (method !== "GET") changed();
    return found;
  }
  return refuse(`${NOT_HERE}.`, 404);
}

const fetched = globalThis.fetch;
globalThis.fetch = async (address, options = {}) => {
  if (!String(address).startsWith("/api/")) return fetched.call(globalThis, address, options);
  let status = 200;
  let found;
  try {
    found = reply(options.method || "GET", address, options.body);
  } catch (err) {
    if (!(err instanceof Refused)) throw err;
    status = err.status;
    found = { error: err.message };
  }
  return new Response(JSON.stringify(found), { status, headers: { "Content-Type": "application/json" } });
};

// --- "change" -----------------------------------------------------------------------------------------------------

const listeners = [];
globalThis.EventSource = class {
  addEventListener(type, listener) { if (type === "change") listeners.push(listener); }
  close() {}
};

function changed() {
  sinceChange = 0;
  state.revision += 1;
  for (const listener of listeners) listener(new Event("change"));
}

// Time goes by. A hidden page stands still, so nothing is missed.
let last = Date.now();
setInterval(() => {
  const seconds = Math.min(3, (Date.now() - last) / 1000);
  last = Date.now();
  if (tasks && document.visibilityState === "visible") tick(seconds);
}, 1000);

// For the tests: the routes, and time that goes by at once.
globalThis.demo = {
  routes: Object.keys(ROUTES),
  advance(seconds) {
    begin();
    for (let i = 0; i < seconds; i++) {
      ahead += 1;
      tick(1);
    }
  },
};

document.addEventListener("click", (e) => {
  if (e.target.closest("#demo-note-close")) document.querySelector("#demo-note").remove();
});
})();
