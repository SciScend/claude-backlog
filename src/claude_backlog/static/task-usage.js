// The tab Usage of a task: what it may use, will probably use and used (design
// section 3, "The task's Usage tab").
"use strict";

const openAttempts = new Set(); // the attempts whose details are open
let openWhy = null; // the value whose explanation is open
const whyTexts = {}; // key -> the explanation of a value

function resetTaskUsage() {
  openAttempts.clear();
  openWhy = null;
}

const ESTIMATE = "An estimate: it includes what you used while the task worked.";
const USAGE_NOT_HOURS = "Usage, not hours: 1 is 100% of a window. Tasks stop at the part kept for you, so this can spread over more windows.";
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
  const live = liveOf(task.id);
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
    <div class="bar"><span class="fill ${part >= 100 ? "over" : part >= 85 ? "high" : ""}" style="width: ${part}%"></span></div>
    ${why(key, esc(text), explanation)}</div>`;
}

function taskLimitsHtml(task) {
  if (task.status === "archived") return "";
  const { agent, windows, agents, has_window: hasWindow } = detail.usage;
  const most = Number(task.max_windows || state.settings.max_windows);
  const change = limitsLink("Change in Settings");
  if (!canStillRun(task)) {
    return `<h3>Limits</h3><div class="limit-end"><span>Limits if it runs again: ${pct1(task.budget ?? state.settings.budget)} of a week, ${plural(most, "window")}, ${task.use_leftover ? "uses" : "does not use"} what you leave unused</span>${change}</div>`;
  }
  const used = usedThisWeek(task);
  const either = agentOf(task) === "either";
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
  const either = agentOf(task) === "either";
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
  if (running) worked = `${done.missing ? "at least " : ""}<span data-worked="${esc(task.id)}" data-plus="${done.value || 0}"></span>`;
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
      ? workedPlace(task.id)
      : cell("worked", r.worked, duration, NO_TIME);
    const inWindow = windowed.has(r.agent || "claude") ? cell("window", r.window_spent, windowCell, missing)
      : cell("window", null, null, "This plan has no 5-hour window.");
    const open = openAttempts.has(r.id);
    const unknown = !live && r.worked == null && r.window_spent == null && r.spent == null;
    return `<tr data-attempt="${r.id}"${unknown ? ' class="unknown"' : ""}><td><button type="button" class="open-attempt" aria-expanded="${open}" data-key="attempt-${r.id}">${esc(when(r.started_at))}</button></td>
      <td data-label="worked">${worked}</td>${windowed.size ? `<td data-label="5-hour window">${inWindow}</td>` : ""}
      <td data-label="week">${cell("week", r.spent, (v) => `~${pct1(v)}`, missing)}</td>
      <td>${esc(resultOf(r))}</td><td>${logButton(r)}</td></tr>
      ${open || whyLine(`a${r.id}-`) ? `<tr class="attempt-more"><td colspan="6">${open ? `<p>${capital(attemptDetails(r, true))}</p>` : ""}${whyLine(`a${r.id}-`)}</td></tr>` : ""}`;
  }).join("");
  return `<h3>Attempts</h3><table class="attempts"><thead><tr><th>Started</th><th>Worked</th>${windowed.size ? "<th>5-hour window</th>" : ""}<th>Week</th><th>Result</th><th></th></tr></thead><tbody>${rows}</tbody></table>`;
}

// Only the parts that changed are drawn again, so what is opened or focused stays.
function renderTaskUsage(body) {
  const task = detail.task;
  const limits = ["limits", taskLimitsHtml(task)];
  const used = ["used", usedHtml(task)];
  const parts = [...(canStillRun(task) ? [limits, used] : [used, limits]), ["attempts", attemptsHtml(task)]].filter(([, html]) => html);
  const active = document.activeElement;
  const key = body.contains(active) && active.dataset.key;
  const order = parts.map(([name]) => name).join(" ");
  let box = $("#task-usage", body);
  if (!box || box.dataset.id !== task.id || box.dataset.order !== order) {
    body.drawn = null;
    body.innerHTML = `<div id="task-usage" data-id="${esc(task.id)}" data-order="${order}">${parts.map(([name]) => `<section class="part" data-part="${name}"></section>`).join("")}</div>`;
    box = $("#task-usage", body);
  }
  for (const [name, html] of parts) {
    const section = $(`[data-part="${name}"]`, box);
    if (section.drawn === html) continue;
    section.innerHTML = html;
    section.drawn = html;
  }
  showTimes(box);
  if (document.activeElement === active) return;
  if (key) {
    const again = $(`[data-key="${key}"]`, body);
    if (again) again.focus();
  }
}

// A click in the tab; true when it was for something of its own.
function usageClick(target) {
  const log = target.closest("[data-log]");
  if (log) {
    chooseRun(Number(log.dataset.log));
    showTab("log");
    return true;
  }
  const explained = target.closest("[data-why]");
  if (explained) {
    openWhy = openWhy === explained.dataset.why ? null : explained.dataset.why;
    renderPanel();
    return true;
  }
  const attempt = target.closest("[data-attempt]");
  if (attempt) {
    const id = Number(attempt.dataset.attempt);
    if (!openAttempts.delete(id)) openAttempts.add(id);
    renderPanel();
    return true;
  }
  return false;
}
