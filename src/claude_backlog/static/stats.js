// The view Statistics: how the 5-hour windows were used and what the tasks cost
// (design section 3, "Statistics"). All figures come from the service.
"use strict";

const PERIODS = [[7, "7 days"], [30, "30 days"], [90, "90 days"], [0, "All"]];

const OUTCOME_NAMES = {
  done: "Finished", running: "Running now", windows: "Windows used up", attention: "Did not finish", limit: "Week used up",
  budget: "Weekly budget or model limit reached", "window-budget": "5-hour budget spent", "usage-unknown": "Usage not readable",
  "week-ended": "The week ended", deferred: "Goes on later", interrupted: "Stopped", paused: "Paused",
  asked: "Stopped to ask you", error: "Internal error",
};

// Why nothing more was started before a window's reset (design section 5).
const START_REASONS = {
  "": "A task could have started: more parallel tasks would have used it",
  "queue-empty": "There was no other task in the queue", "not-running": "The queue was off",
  resting: "The tasks left waited for another task or for their budget", stopping: "The queue was stopping",
  "no-pool": "The usage could not be read or the week was used up", folder: "The next task works in the same folder as a running one",
  "same-files": "The next task may change the same files as a running one", "files-unknown": "The files of the next task were not known",
  "limit-wait": "A running task waited at a limit", "too-many": "As many tasks ran as can run together",
};

const stats = {
  days: memory.get("stats-days", 30),
  measure: memory.get("stats-measure") || "cost",
  data: null, // the last answer of /api/stats
  of: "", // for which period and project it is
  key: "", // for which ones it was asked for last
  read: 0, // when that was
  busy: false,
  error: "", // why it could not be read then
  whole: new Set(), // the tables that show all their rows
};

const hours = (seconds) => (seconds >= 36000 ? `${Math.round(seconds / 3600)}h` : roughly(seconds));

// Attempts from before their cost or time was recorded: the sum is not known, not 0.
const noneKnown = (g, key) => g.attempts > 0 && g[`${key}_missing`] === g.attempts;
const known = (g, key, text) => (noneKnown(g, key) ? "-" : text(g[key]));

const MEASURES = {
  cost: { name: "Cost", of: (g) => (noneKnown(g, "cost") ? null : g.cost), text: money, tick: (v) => `$${v.toLocaleString("en-US")}` },
  worked: { name: "Time worked", of: (g) => (noneKnown(g, "worked") ? null : g.worked / 3600), text: (v) => hours(v * 3600), tick: (v) => `${v}h` },
  finished: { name: "Tasks finished", of: (g) => g.finished, text: (v) => String(v), tick: String },
};

// --- reading it -------------------------------------------------------------------------------

const statsKey = () => `${stats.days}/${project || ""}`;

async function readStats(force = false) {
  const key = statsKey();
  // A running task changes the figures; they are read again every quarter of a minute.
  if (stats.busy || (!force && key === stats.key && Date.now() - stats.read < 15000)) return;
  stats.busy = true;
  $(".stats-view").classList.add("reading");
  try {
    const params = new URLSearchParams();
    if (stats.days) params.set("days", stats.days);
    if (project) params.set("project", project);
    stats.data = await api("GET", `/api/stats?${params}`);
    stats.of = key;
    stats.error = "";
  } catch (err) {
    stats.error = err.message;
  }
  stats.busy = false;
  stats.key = key;
  stats.read = Date.now();
  $(".stats-view").classList.remove("reading");
  if (view !== "stats") return;
  drawStats();
  if (key !== statsKey()) readStats(); // I chose another one meanwhile
}

function renderStats() {
  const root = $(".stats-view");
  if (!$(".stats-bar", root)) root.innerHTML = '<div class="stats-bar"></div><div class="stats"></div>';
  setHtml($(".stats-bar", root), `<div class="group-buttons" role="group" aria-label="Period">${PERIODS.map(([days, name]) => `<button type="button" data-key="days-${days}" data-days="${days}" aria-pressed="${days === stats.days}">${name}</button>`).join("")}</div>
    <span class="stats-for">${project ? `${projectMark(project)}<button type="button" class="link" data-key="stats-all" data-stats-all>Show all projects</button>` : "All projects"}</span>
    <a class="link" href="#what-it-costs" data-about>What the cost is</a>`);
  drawStats();
  readStats();
}

// --- drawing -------------------------------------------------------------------------------------

function drawStats() {
  const box = $(".stats");
  const { data } = stats;
  const error = stats.key === statsKey() ? stats.error : "";
  // Figures of another period or project are only for the moment until the answer comes.
  if (!data || (error && stats.of !== stats.key)) {
    setChildren(box, [["none", error ? `<div class="empty">${icon("chart")}<h2>The statistics cannot be read</h2><p>${esc(error)}</p></div>` : '<p class="hint loading">Adding up...</p>']]);
    return;
  }
  const old = ["old", error && `<p class="line tone-amber" role="status">${icon("alert")}<span>These figures are old, they cannot be read now: ${esc(error)}</span></p>`];
  if (!data.totals.attempts && !data.windows.length && !data.weeks.length) {
    const some = state.tasks.length && (stats.days || project);
    setChildren(box, [old, ["none", `<div class="empty">${icon("chart")}<h2>${some ? "Nothing ran in this time" : "Nothing to count yet"}</h2><p>${some ? "Choose a longer period or another project." : "How the 5-hour windows were used, and what the tasks cost and how long they worked, will be here after the first one has run."}</p></div>`]].filter(([, html]) => html));
    return;
  }
  setChildren(box, [
    old,
    // First the 5-hour windows and how they fill the week, then what the tasks cost.
    ...data.weeks.map((w) => [`week-${w.agent}`, weekHtml(w, data.weeks.length > 1)]),
    ...["claude", "codex"].map((agent) => [`windows-${agent}`, windowsHtml(agent, data)]),
    ["extra", extraHtml(data.extra)],
    ["totals", totalsHtml(data)],
    ["days", daysHtml(data)],
    ["projects", project ? "" : groupsHtml("projects", "By project", data.projects, (g) => projectMark(g.project_dir), data.totals)],
    ["models", groupsHtml("models", data.agents.length > 1 ? "By model and agent" : "By model", data.models, (g) => `<span class="mono">${esc((g.model || "unknown model").replace(/^claude-/, ""))}</span>${data.agents.length > 1 ? ` <span class="hint">${esc(AGENT_NAMES[g.agent] || g.agent)}</span>` : ""}`, data.totals,
      data.agents.length > 1 ? data.agents.map((g) => ({ ...g, name: `All of ${AGENT_NAMES[g.agent] || g.agent}` })) : [])],
    ["outcomes", groupsHtml("outcomes", "By result of the attempt", data.outcomes, (g) => esc(OUTCOME_NAMES[g.outcome] || g.outcome || "Unknown"), data.totals)],
    ["tasks", topTasksHtml(data.tasks)],
    ["about", aboutHtml(data.totals)],
  ].filter(([, html]) => html), moveNow);
}

function totalsHtml({ totals, before, days }) {
  const tile = (name, value, old, note) => `<div class="figure"><span class="figure-name">${name}</span><strong>${value}</strong><small>${old == null ? note || (days ? `nothing in the ${days} days before` : "since the first attempt") : `${old} in the ${days} days before`}</small></div>`;
  const was = (key, text) => (before ? (noneKnown(before, key) ? "not recorded" : text(before[key])) : null);
  return `<section class="figures-row" aria-label="In all">
    ${tile("Cost", known(totals, "cost", money), was("cost", money))}
    ${tile("Time worked", known(totals, "worked", hours), was("worked", hours))}
    ${tile("Tasks finished", totals.finished, was("finished", String))}
    ${tile("Cost of a finished task, median", money(totals.cost_per_task), before && before.cost_per_task != null ? money(before.cost_per_task) : before && noneKnown(before, "cost") ? "not recorded" : null)}
  </section>`;
}

const FIVE_HOURS = 5 * 3600;
const dateOf = (ts) => new Date(ts * 1000).toLocaleDateString("en-GB", { weekday: "short", day: "numeric", month: "short" });

// How full a window was, as a step of one color; the last one means that it was used up.
const FULLNESS = [[50, "under 50%"], [75, "50-74%"], [100, "75-99%"], [Infinity, "100%"]];
const fullnessOf = (pct) => FULLNESS.findIndex(([below]) => Math.round(pct) < below);

// How far through the day a time is, in percent: by the clock, also on a day of 23 or 25 hours.
function clockPlace(ts) {
  const d = new Date(ts * 1000);
  return Number((((d.getHours() * 60 + d.getMinutes()) / 1440) * 100).toFixed(2));
}

// It moves on without a new drawing of the card, which would close the table under it.
function moveNow() {
  $$(".stats .now-line").forEach((line) => { line.style.left = `${clockPlace(nowSeconds())}%`; });
}

// The windows on a clock, a row for each of the last 7 days (and of this week, which can
// touch 8), in the time zone of the browser like every time on the page. A window over
// midnight goes on in the next row.
function timelineHtml(week) {
  const now = nowSeconds();
  const weekStart = week.resets_at - 7 * 86400;
  // An early reset ends a window when the next one begins.
  const windows = week.windows.map((w, i, all) => {
    const start = w.resets_at - FIVE_HOURS;
    const next = all[i + 1];
    const end = next ? Math.min(w.resets_at, next.resets_at - FIVE_HOURS) : w.resets_at;
    // A reading can be a point over the limit.
    return { ...w, five_hour_pct: Math.min(100, w.five_hour_pct), start, end, open: !next && w.open, cut: end < w.resets_at - 60 };
  });
  const midnight = (ts, days = 0) => {
    const d = new Date(ts * 1000);
    return new Date(d.getFullYear(), d.getMonth(), d.getDate() + days).getTime() / 1000;
  };
  const first = Math.max(Math.min(midnight(now, -6), midnight(weekStart)), midnight(windows[0].start));
  const days = [];
  for (let day = first; day <= now; day = midnight(day, 1)) days.push({ start: day, end: midnight(day, 1), parts: [] });
  windows.forEach((w, i) => {
    const parts = days.filter((d) => w.start < d.end && w.end > d.start).map((d) => {
      const left = w.start <= d.start ? 0 : clockPlace(w.start);
      const right = w.end >= d.end ? 100 : clockPlace(w.end);
      return { day: d, left, width: Math.max(0, right - left), before: w.start < d.start, after: w.end > d.end };
    });
    // The percent stands once, on the longer part.
    const main = parts.reduce((most, p) => (most && most.width >= p.width ? most : p), null);
    const tip = [`${pct0(w.five_hour_pct)} used${w.open ? " so far" : ""}`, `${dateOf(w.start)} ${clockTime(w.start)} to ${midnight(w.start) === midnight(w.end) ? "" : `${dateOf(w.end)} `}${clockTime(w.end)}`,
      w.cut && "Cut short by an early reset", w.weekly_pct != null && `The week was at ${pct0(w.weekly_pct)}`].filter(Boolean).join("\n");
    for (const p of parts) {
      p.day.parts.push(`<i class="window full-${fullnessOf(w.five_hour_pct)}${p === main ? " main" : ""}${p.before ? " before" : ""}${p.after ? " after" : ""}" data-window="${i}" data-tip="${esc(tip)}" style="left:${p.left}%;width:${p.width.toFixed(2)}%">${p === main ? `<b>${pct0(w.five_hour_pct)}</b>` : ""}</i>`);
    }
  });
  // Before the first recorded window nothing is known, which is not the same as nothing used.
  const unknown = week.since && windows[0].start === week.since;
  const unread = (d) => (unknown && d.start < windows[0].start ? `<i class="is-unknown" style="width:${windows[0].start >= d.end ? 100 : clockPlace(windows[0].start)}%"></i>` : "");
  const rows = days.map((d) => `<div class="day-row${now < d.end ? " today" : ""}"><span class="day-name">${esc(new Date(d.start * 1000).toLocaleDateString("en-GB", { weekday: "short", day: "numeric" }))}</span><div class="day-track">${unread(d)}${d.parts.join("")}${weekStart >= d.start && weekStart < d.end ? `<span class="week-line" style="left:${clockPlace(weekStart)}%"></span>` : ""}${now < d.end ? '<span class="now-line"></span>' : ""}</div></div>`);

  // The time without a window, since the week or the record of it began.
  const from = Math.max(weekStart, week.since || 0);
  const covered = windows.reduce((sum, w) => sum + Math.max(0, Math.min(w.end, now) - Math.max(w.start, from)), 0);
  const all = now - from;
  const free = Math.max(0, all - covered);
  const table = [...windows].reverse().map((w) => `<tr><th scope="row">${esc(`${dateOf(w.start)} ${clockTime(w.start)}`)}</th><td>${w.open ? "goes on" : clockTime(w.end)}</td><td>${pct0(w.five_hour_pct)}</td><td>${w.weekly_pct == null ? "-" : pct0(w.weekly_pct)}</td></tr>`);
  return `<div class="timeline"><div class="plot" tabindex="0" role="group" data-key="plot-week-${week.agent}" aria-label="When each window was open and how much of it was used: the arrow keys go through the windows">${rows.join("")}
      <div class="day-hours" aria-hidden="true">${[0, 6, 12, 18, 24].map((h) => `<span style="left:${(h / 24) * 100}%">${String(h).padStart(2, "0")}:00</span>`).join("")}</div></div>
    <div class="timeline-foot"><ul class="timeline-key">${FULLNESS.map(([, name], i) => `<li><i class="full-${i}"></i>${name}</li>`).join("")}${unknown ? '<li><i class="is-unknown"></i>not recorded</li>' : ""}${weekStart >= first ? '<li><i class="week-line"></i>the week began</li>' : ""}</ul>
      ${all >= 3600 ? `<span class="hint">No window was open for ${hours(free)} of the ${hours(all)} ${week.since ? "recorded this week" : "of this week"} (${pct0((free / all) * 100)}).</span>` : ""}</div></div>
    <details class="figures-table"><summary>As a table</summary><div class="table-place"><table class="numbers"><thead><tr><th scope="col">Began</th><th scope="col">Ended</th><th scope="col">Used</th><th scope="col">The week then</th></tr></thead><tbody>${table.join("")}</tbody></table></div></details>`;
}

// The week that goes on, in 5-hour windows: of the tasks and of everything else.
function weekHtml(week, both) {
  const about = (n) => (n == null ? "-" : `~${n >= 20 ? Math.round(n) : Number(n.toFixed(1))}`);
  const tile = (name, value, note) => `<div class="figure"><span class="figure-name">${name}</span><strong>${value}</strong><small>${note}</small></div>`;
  const average = week.average == null ? null : pct0(week.average);
  const row = (w, name) => `<tr><th scope="row">${name}</th><td>${w.since ? "at least " : ""}${w.count}</td><td>${w.average == null ? "-" : pct0(w.average)}</td><td>${w.weekly_pct == null ? "-" : pct0(w.weekly_pct)}</td></tr>`;
  const name = `5-hour windows this week${both ? `, ${AGENT_NAMES[week.agent]}` : ""}`;
  return `<section class="card-box stat"><header class="stat-head"><h2>${name}</h2><span class="hint">Everything you use, not only the tasks. The week resets ${esc(when(week.resets_at))}.</span></header>
    <div class="figures-row">
      ${tile("Windows so far", `${week.since ? "at least " : ""}${week.count}`, average ? `${average} used on average` : "the first one goes on")}
      ${tile("As full windows", about(week.full), week.weekly_pct == null ? "the week is not known" : `${pct0(week.weekly_pct)} of the week is used`)}
      ${tile("A week fits, if full", about(week.fit_full), week.window_cost ? `one takes ~${Number(week.window_cost.toFixed(1))}% of the week` : "not known yet")}
      ${tile(`A week fits${average ? `, at ${average}` : ""}`, about(week.fit_average), average ? "used as much as until now" : "known after the first window")}
    </div>
    ${timelineHtml(week)}
    ${week.since ? `<p class="hint">The windows before ${esc(`${dateOf(week.since)} ${clockTime(week.since)}`)} were not recorded. The figure in full windows has them, because it comes from the percent of the week.</p>` : ""}
    ${week.earlier.length ? `<details class="figures-table"><summary>The weeks before</summary><div class="table-place"><table class="numbers"><thead><tr><th scope="col">Reset</th><th scope="col">Windows</th><th scope="col">Used on average</th><th scope="col">Of the week</th></tr></thead><tbody>${week.earlier.map((w) => row(w, esc(when(w.resets_at)))).join("")}</tbody></table></div></details>` : ""}</section>`;
}

// Round steps of a scale: about four up to the largest value.
function scaleOf(most) {
  const rough = Math.max(most, 1e-9) / 4;
  const ten = 10 ** Math.floor(Math.log10(rough));
  const step = [1, 2, 2.5, 5, 10].map((n) => n * ten).find((s) => s >= rough);
  const count = Math.max(1, Math.ceil(most / step - 1e-9));
  return Array.from({ length: count + 1 }, (_, i) => Number((i * step).toPrecision(12)));
}

const dayOf = (iso) => new Date(`${iso}T12:00:00`);
const dayName = (iso, long) => dayOf(iso).toLocaleDateString("en-GB", { ...(long && { weekday: "short" }), day: "numeric", month: "short" });

// Columns with a scale. `columns`: {value, label, tip}, the value null when it is not
// known. `line`: a limit {value, name}.
function columnsHtml({ name, columns, ticks, tick, line, css = "" }) {
  const top = ticks[ticks.length - 1];
  // About six names under the columns, the last one always; a phone shows every second.
  const every = Math.max(1, Math.ceil(columns.length / 6));
  const place = (v) => `${(v / top) * 100}%`;
  return `<div class="chart ${css}${columns.length < 12 ? " few" : ""}"><div class="plot" tabindex="0" role="group" data-key="plot-${esc(name)}" aria-label="${esc(name)}: the arrow keys go through the columns">
    ${ticks.map((v) => `<span class="tick" style="bottom:${place(v)}"><b>${esc(tick(v))}</b></span>`).join("")}
    ${line ? `<span class="limit-line" style="bottom:${place(line.value)}"><b>${esc(line.name)}</b></span>` : ""}
    <div class="columns-row">${columns.map((c, i) => `<div class="column" data-tip="${esc(c.tip)}"><i style="height:${c.value == null ? "2px" : place(c.value)}"${c.value == null ? ' class="unknown"' : c.value ? "" : ' class="zero"'}></i>${(columns.length - 1 - i) % every ? "" : `<span class="column-name${((columns.length - 1 - i) / every) % 2 ? " second" : ""}">${esc(c.label)}</span>`}</div>`).join("")}</div>
  </div></div>`;
}

function daysHtml({ series, unit }) {
  const measure = MEASURES[stats.measure];
  const values = series.map(measure.of);
  let ticks = scaleOf(Math.max(...values));
  if (stats.measure === "finished") ticks = [...new Set(ticks.map(Math.ceil))];
  if (ticks.length < 2) ticks = [0, 1];
  const label = (d) => `${unit === "week" ? "Week of " : ""}${dayName(d.date, unit !== "week")}`;
  const missing = (d) => (d.cost_missing ? `\n${plural(d.cost_missing, "attempt")} without a known cost` : "");
  const columns = series.map((d, i) => ({ value: values[i], label: dayName(d.date),
    tip: `${values[i] == null ? "Not recorded" : measure.text(values[i])}\n${label(d)}\n${plural(d.attempts, "attempt")}, ${plural(d.finished, "task")} finished${missing(d)}` }));
  const rows = [...series].reverse().map((d) => `<tr><th scope="row">${label(d)}</th><td>${known(d, "cost", money)}</td><td>${known(d, "worked", roughly)}</td><td>${d.attempts}</td><td>${d.finished}</td></tr>`);
  return `<section class="card-box stat"><header class="stat-head"><h2>${measure.name} ${unit === "week" ? "by week" : "by day"}</h2>
      <div class="group-buttons" role="group" aria-label="What the columns show">${Object.entries(MEASURES).map(([key, m]) => `<button type="button" data-key="measure-${key}" data-measure="${key}" aria-pressed="${key === stats.measure}">${m.name}</button>`).join("")}</div></header>
    ${columnsHtml({ name: `${measure.name} ${unit === "week" ? "by week" : "by day"}`, columns, ticks, tick: measure.tick })}
    <details class="figures-table"><summary>As a table</summary><div class="table-place"><table class="numbers"><thead><tr><th scope="col">${unit === "week" ? "Week" : "Day"}</th><th scope="col">Cost</th><th scope="col">Worked</th><th scope="col">Attempts</th><th scope="col">Finished</th></tr></thead><tbody>${rows.join("")}</tbody></table></div></details></section>`;
}

const FIRST_ROWS = 8;

// A table of groups with a bar for the cost of each. `more`: groups of another kind
// under them, with names of their own.
function groupsHtml(key, title, groups, nameOf, totals, more = []) {
  if (!groups.length) return "";
  const most = Math.max(...groups.map((g) => g.cost), 1e-9);
  const all = stats.whole.has(key) || groups.length <= FIRST_ROWS + 1;
  const shown = all ? groups : groups.slice(0, FIRST_ROWS);
  const row = (g, name, css) => {
    const share = totals.cost ? ` title="${pct0((g.cost / totals.cost) * 100)} of the cost"` : "";
    return `<tr${css}${share}><th scope="row">${name}</th><td class="bar-cell">${css ? "" : `<span class="bar"><i class="fill" style="width:${(g.cost / most) * 100}%"></i></span>`}</td><td>${known(g, "cost", money)}</td><td>${known(g, "worked", hours)}</td><td>${g.attempts}</td></tr>`;
  };
  const rows = [...shown.map((g) => row(g, nameOf(g), "")), ...more.map((g, i) => row(g, esc(g.name), ` class="sum${i ? "" : " first"}"`))];
  return `<section class="card-box stat half"><h2>${title}</h2>
    <table class="numbers bars"><thead><tr><td></td><td class="bar-cell"></td><th scope="col">Cost</th><th scope="col">Worked</th><th scope="col">Attempts</th></tr></thead><tbody>${rows.join("")}</tbody></table>
    ${groups.length > FIRST_ROWS + 1 ? `<div><button type="button" class="btn small" data-key="whole-${key}" data-whole-table="${key}">${all ? "Show fewer" : `Show all ${groups.length}`}</button></div>` : ""}</section>`;
}

function topTasksHtml(tasks) {
  if (!tasks.length) return "";
  const most = tasks[0].cost;
  const rows = tasks.map((t) => `<tr data-task="${esc(t.task_id)}"><th scope="row"><button type="button" class="task-name" data-key="top-${esc(t.task_id)}"><span class="${projectClass(t.project_dir)}" title="${esc(projectOf(t.project_dir).name)}"><i class="sq"></i></span><span class="mono">${esc(numberOf(t.task_id))}</span><span class="truncate" title="${esc(t.title)}">${esc(t.title)}</span></button></th>
    <td class="bar-cell"><span class="bar"><i class="fill" style="width:${(t.cost / most) * 100}%"></i></span></td><td>${money(t.cost)}</td><td>${hours(t.worked)}</td><td>${t.attempts}</td></tr>`);
  return `<section class="card-box stat half wide-names"><h2>The most expensive tasks</h2>
    <table class="numbers bars"><thead><tr><td></td><td class="bar-cell"></td><th scope="col">Cost</th><th scope="col">Worked</th><th scope="col">Attempts</th></tr></thead><tbody>${rows.join("")}</tbody></table></section>`;
}

// --- the 5-hour windows ------------------------------------------------------------------------------

const MINUTES = [["worked", "A task worked"], ["waited", "All tasks waited"], ["idle", "Nothing ran"], ["unknown", "Not known"]];

// Something was left when a window ended this many points under the ceiling.
const LEFT_OVER = 10;

function windowsHtml(agent, data) {
  const windows = data.windows.filter((w) => w.agent === agent);
  if (!windows.length) return "";
  const reason = (w) => (w.could_start == null ? "Not known" : START_REASONS[w.could_start ? "" : w.could_start_code] || w.could_start_code || "Not known");
  const minutes = (w) => MINUTES.filter(([key]) => w[`minutes_${key}`] >= 1).map(([key, name]) => `${name.toLowerCase()} ${roughly(w[`minutes_${key}`] * 60)}`).join(", ");
  const limit = windows[windows.length - 1].window_limit;
  const columns = windows.map((w) => ({ value: w.five_hour_pct, label: whenShort(w.resets_at).includes(":") ? "today" : whenShort(w.resets_at),
    tip: `${w.five_hour_pct == null ? "Not known" : `${pct0(w.five_hour_pct)} used`}\nReset ${when(w.resets_at)}${w.window_limit ? `, ${pct0(windowKept(w.window_limit))} kept for you` : ""}\n${capital(minutes(w))}\n${reason(w)}` }));
  const known = windows.filter((w) => w.five_hour_pct != null);
  const average = known.length ? known.reduce((sum, w) => sum + w.five_hour_pct, 0) / known.length : null;
  const sums = MINUTES.map(([key, name]) => [key, name, windows.reduce((sum, w) => sum + (w[`minutes_${key}`] || 0), 0)]);
  const total = sums.reduce((sum, [, , n]) => sum + n, 0) || 1;
  const left = known.filter((w) => w.five_hour_pct < (w.window_limit ?? 100) - LEFT_OVER);
  const counts = new Map();
  for (const w of left) counts.set(reason(w), (counts.get(reason(w)) || 0) + 1);
  const reasons = [...counts].sort((a, b) => b[1] - a[1]);
  const rows = [...windows].reverse().map((w) => `<tr><th scope="row">${esc(when(w.resets_at))}</th><td>${w.five_hour_pct == null ? "-" : pct0(w.five_hour_pct)}</td>${MINUTES.map(([key]) => `<td>${roughly((w[`minutes_${key}`] || 0) * 60)}</td>`).join("")}<td class="text">${esc(reason(w))}</td></tr>`);
  const both = data.windows.some((w) => w.agent !== agent);
  const name = `5-hour windows${both ? `, ${AGENT_NAMES[agent]}` : ""}`;
  return `<section class="card-box stat"><header class="stat-head"><h2>${name}</h2><span class="hint">${plural(windows.length, "window")} in which the queue ran${average == null ? "" : `, ${pct0(average)} used on average`}. The limits are common to all projects.</span></header>
    ${columnsHtml({ name: "How much of each window was used at its reset", columns, ticks: [0, 25, 50, 75, 100], tick: (v) => `${v}%`, line: limit && limit < 100 ? { value: limit, name: `kept for you above ${pct0(limit)}` } : null, css: "low" })}
    <div class="stat-parts">
      <div><h3>How their time was spent</h3>
        <div class="parts-bar" role="img" aria-label="${esc(sums.map(([, n, m]) => `${n}: ${pct0((m / total) * 100)}`).join(", "))}">${sums.filter(([, , n]) => n / total > 0.002).map(([key, , n]) => `<i class="is-${key}" style="flex-grow:${n}"></i>`).join("")}</div>
        <ul class="parts-key">${sums.filter(([, , n]) => n).map(([key, n, m]) => `<li><i class="is-${key}"></i>${n}<strong>${pct0((m / total) * 100)}</strong><span class="hint">${hours(m * 60)}</span></li>`).join("")}</ul></div>
      ${reasons.length ? `<div><h3>Why the rest was not used</h3><p class="hint">${plural(left.length, "window")} ended more than ${LEFT_OVER} points under what the tasks may use. At the end of them:</p>
        <ul class="reasons">${reasons.map(([text, n]) => `<li><strong>${n}</strong>${esc(text)}</li>`).join("")}</ul></div>` : ""}
    </div>
    <details class="figures-table"><summary>As a table</summary><div class="table-place"><table class="numbers"><thead><tr><th scope="col">Reset</th><th scope="col">Used</th><th scope="col">Worked</th><th scope="col">Waited</th><th scope="col">Nothing ran</th><th scope="col">Not known</th><th scope="col" class="text">At the end of it</th></tr></thead><tbody>${rows.join("")}</tbody></table></div></details></section>`;
}

// --- extra tasks near the end of a window ---------------------------------------------------------------

function extraLine(a) {
  if (!a.windows) return "Nothing has been recorded so far.";
  const count = a.list.length;
  let text = `Last ${a.days === 1 ? "day" : `${a.days} days`}: ${plural(a.windows, "window")} with tasks. `;
  if (!count) return `${text}Extra tasks would have started in none.`;
  text += `Extra tasks would have started in ${count}`;
  if (a.unknown === count) return `${text}, but what was left at the reset is not known.`;
  text += ` and saved ~${pct1(a.saved)} of the week`;
  if (a.list.some((w) => w.result === "moved")) text += ` (~${pct1(a.moved)} more only moved forward)`;
  return `${text}${a.unknown ? `; ${a.unknown} of them not known` : ""}.`;
}

function extraHtml(agents) {
  if (!agents.length) return "";
  const result = { saved: "saved", moved: "moved forward", unknown: "not known" };
  const each = agents.map((a) => {
    const line = `${agents.length > 1 ? `${AGENT_NAMES[a.agent]}. ` : ""}${esc(extraLine(a))}`;
    if (!a.list.length) return `<p>${line}</p>`;
    const rows = a.list.map((w) => `<tr><th scope="row">${esc(when(w.at))}</th><td>${pct0(w.usage)}</td><td>${w.left == null ? "-" : pct0(w.left)}</td><td>${w.gain == null ? result.unknown : `~${pct1(w.gain)} ${result[w.result]}`}</td></tr>`);
    return `<p>${line}</p><details class="figures-table"><summary>These windows</summary><div class="table-place"><table class="numbers"><thead><tr><th scope="col">Extra task at</th><th scope="col">5 hours used then</th><th scope="col">Left at the reset</th><th scope="col">Of the week</th></tr></thead><tbody>${rows.join("")}</tbody></table></div></details>`;
  });
  return `<section class="card-box stat"><h2>Extra tasks near the end of a window</h2>
    <p class="hint">A trial that only counts: what would have been gained if one more task had started when much of a window was going to stay unused. No task is started.</p>${each.join("")}</section>`;
}

function aboutHtml(totals) {
  const notes = [];
  if (totals.estimated) notes.push(`The cost of ${totals.estimated} of these ${plural(totals.attempts, "attempt")} is such an estimate.`);
  if (totals.cost_missing) notes.push(`${plural(totals.cost_missing, "attempt")} without a known cost ${totals.cost_missing === 1 ? "is" : "are"} not in the sums.`);
  if (totals.worked_missing) notes.push(`${plural(totals.worked_missing, "attempt")} without a known time ${totals.worked_missing === 1 ? "is" : "are"} not in the time.`);
  return `<section class="card-box stat" id="what-it-costs" tabindex="-1"><h2>What the cost is</h2>
    <p>The tokens of the attempts at the prices of the API. With a subscription nobody pays this sum: it is a measure for comparing tasks, models and weeks, not a bill.</p>
    <p class="hint">It is exact for a Claude session that ended by itself, and an estimate from the tokens for everything else. ${notes.join(" ")} An attempt counts on the day it ended, a running one today; a task counts as finished on the day it was done. Deleting a task takes its attempts out of here; archiving it does not.</p></section>`;
}

// --- the tooltip of the columns and the windows ---------------------------------------------------------------------------

// What has a tooltip. A window over midnight has two parts, the arrow keys stop once.
const TIPPED = ".column, .window";
const TIP_STOPS = ".column, .window.main";

function showTip(column) {
  hideTip();
  if (!column) return;
  const parts = column.dataset.window ? $$(`[data-window="${column.dataset.window}"]`, column.closest(".plot")) : [column];
  parts.forEach((part) => part.classList.add("on"));
  const [value, ...lines] = column.dataset.tip.split("\n");
  const tip = element(`<div class="tip" role="status"><strong>${esc(value)}</strong>${lines.filter(Boolean).map((l) => `<span>${esc(l)}</span>`).join("")}</div>`);
  document.body.append(tip);
  const bar = ($("i", column) || column).getBoundingClientRect();
  const { offsetWidth: width, offsetHeight: height } = tip;
  tip.style.left = `${Math.max(8, Math.min(innerWidth - width - 8, bar.left + bar.width / 2 - width / 2))}px`;
  tip.style.top = `${bar.top - height - 8 < 8 ? bar.bottom + 8 : bar.top - height - 8}px`;
}

function hideTip() {
  $$(".tip").forEach((tip) => tip.remove());
  $$(".column.on, .window.on").forEach((c) => c.classList.remove("on"));
}

function setupStats() {
  const root = $(".stats-view");
  root.addEventListener("pointermove", (e) => {
    const column = e.target.closest(TIPPED);
    if (column && !column.classList.contains("on")) showTip(column);
    else if (!column) hideTip();
  });
  root.addEventListener("pointerdown", (e) => { if (e.target.closest(TIPPED)) showTip(e.target.closest(TIPPED)); });
  root.addEventListener("pointerleave", hideTip);
  root.addEventListener("scroll", hideTip);
  root.addEventListener("focusout", hideTip);
  root.addEventListener("keydown", (e) => {
    const step = { ArrowLeft: -1, ArrowRight: 1 }[e.key];
    if (!step || !e.target.classList.contains("plot")) return;
    e.preventDefault();
    const columns = $$(TIP_STOPS, e.target);
    const now = columns.findIndex((c) => c.classList.contains("on"));
    showTip(columns[now < 0 ? (step > 0 ? 0 : columns.length - 1) : Math.min(columns.length - 1, Math.max(0, now + step))]);
  });
  root.addEventListener("click", (e) => {
    const on = (name) => e.target.closest(`[data-${name}]`);
    const days = on("days");
    if (days) {
      stats.days = Number(days.dataset.days);
      memory.set("stats-days", stats.days);
      return renderStats();
    }
    const measure = on("measure");
    if (measure) {
      stats.measure = measure.dataset.measure;
      memory.set("stats-measure", stats.measure);
      return drawStats();
    }
    if (on("stats-all")) return chooseProject(null);
    if (on("about")) {
      e.preventDefault();
      const about = $("#what-it-costs");
      if (about) {
        about.scrollIntoView({ block: "nearest", behavior: gliding() });
        about.focus({ preventScroll: true });
      }
      return undefined;
    }
    const table = on("whole-table");
    if (table) {
      const key = table.dataset.wholeTable;
      if (!stats.whole.delete(key)) stats.whole.add(key);
      return drawStats();
    }
    const task = on("task");
    if (task) openTask(task.dataset.task);
    return undefined;
  });
}

function leaveStats() {
  hideTip();
  return true;
}

VIEWS.stats = { title: "Statistics", render: renderStats, setup: setupStats, leave: leaveStats };
