// The view Settings: one page of cards, and beside them what the settings mean at this
// moment (design section 3, "Settings").
"use strict";

const TEXT_SETTINGS = ["default_agent", "on_return", "model", "effort", "draft_model", "draft_effort", "tailscale_login", "prompt_template"];
const NUMBER_SETTINGS = ["keep", "budget", "window_limit", "window_margin", "week_margin", "codex_reserve", "away_minutes", "max_windows", "parallel"];
const SWITCH_SETTINGS = ["away_enabled", "resume_session"];

let filledWith = null; // the settings that the form was filled with

// The slider goes to 8; the field beside it takes more.
function slideParallel(value) {
  const range = $("#parallel-range");
  range.value = Math.min(8, Number(value) || 1);
  range.style.setProperty("--at", `${((range.value - range.min) / (range.max - range.min)) * 100}%`);
}

function fillSettings() {
  const form = $("#settings-form");
  const s = state.settings;
  for (const field of [form.model, form.draft_model]) forgetModels(field);
  fillSettingsModels(s);
  for (const name of [...TEXT_SETTINGS, ...NUMBER_SETTINGS]) form[name].value = s[name];
  for (const name of SWITCH_SETTINGS) form[name].checked = s[name];
  form.project_roots.value = s.project_roots.join("\n");
  slideParallel(s.parallel);
  $("#settings-error").hidden = true;
  filledWith = s;
}

// The lists of models; `s` are the settings that are saved. The prompts are always
// written by Claude.
function fillSettingsModels(s) {
  const form = $("#settings-form");
  fillModels(form.model, form.default_agent.value, s.model);
  fillModels(form.draft_model, "claude", s.draft_model);
}

// The settings as they are in the form.
function settingsInForm() {
  const form = $("#settings-form");
  const values = {};
  for (const name of TEXT_SETTINGS) values[name] = form[name].value.replace(/\r\n/g, "\n");
  for (const name of NUMBER_SETTINGS) values[name] = form[name].value === "" ? null : Number(form[name].value);
  for (const name of SWITCH_SETTINGS) values[name] = form[name].checked;
  values.project_roots = form.project_roots.value.split("\n").map((s) => s.trim()).filter(Boolean);
  return values;
}

// What was changed here and is not saved.
function settingsChanges() {
  if (!filledWith) return {};
  const values = settingsInForm();
  return Object.fromEntries(Object.entries(values).filter(([name, value]) => JSON.stringify(value) !== JSON.stringify(filledWith[name])));
}

const settingsDirty = () => Object.keys(settingsChanges()).length > 0;

function renderSettings() {
  // The settings changed elsewhere, such as with the mark in the menu: the form
  // follows, but what I changed in it and did not save stays.
  if (filledWith !== state.settings) {
    const mine = settingsChanges();
    fillSettings();
    const form = $("#settings-form");
    for (const [name, value] of Object.entries(mine)) {
      if (SWITCH_SETTINGS.includes(name)) form[name].checked = value;
      else form[name].value = name === "project_roots" ? value.join("\n") : value ?? "";
    }
    if ("parallel" in mine) slideParallel(mine.parallel);
  }
  const p = state.presence;
  $("#presence-info").textContent = !p ? "" : p.detector
    ? `Detected: ${p.detector}. ${p.away_seconds ? `The screensaver has been on for ${roughly(p.away_seconds)}.` : "The screensaver is off."}`
    : p.read_at ? "No screensaver could be detected on this desktop, so starting when away does not work here." : "";
  showSettingsChanges();
}

function showSettingsChanges() {
  const count = Object.keys(settingsChanges()).length;
  const form = $("#settings-form");
  fillSettingsModels(filledWith);
  nameDefaults(form, {}, state.claude[""], agentNow(form.default_agent.value));
  nameDefault(form.draft_model, state.claude[""].model);
  $("#save-bar").hidden = !count;
  $("#save-what").textContent = `${plural(count, "setting")} changed`;
  $("#settings-limit-warning").hidden = form.keep.value === "" || !littleRoom(form.keep.value);
  const byHand = form.keep.value !== "";
  const how = keepHow({ manual: byHand });
  $("#keep-how").textContent = `Keep for me: ${how[0].toLowerCase()}${how.slice(1)}${!byHand && keepNow().value != null && !keepNow().manual ? `: ${keepPct(keepNow())} now` : ""}.`;
  $("#settings-keep-auto").hidden = !byHand;
  setHtml($("#in-effect"), inEffectHtml(count > 0));
}

// The same for the week, with the settings `s`. The automatic value is nightshift's: it is
// known only while it holds.
function weekInWords(s) {
  const kept = s.keep != null ? { value: s.keep, manual: true } : state.settings.keep == null ? keepNow() : { value: null };
  if (kept.value == null) return "What is kept for you goes down about 14% a day. How much it is now is not known yet.";
  const stop = `The tasks stop at ${kept.manual ? pct1(Math.max(0, 100 - kept.value - s.week_margin)) : pct0(Math.max(0, 100 - kept.value - s.week_margin))}`;
  return kept.value > 0 ? `${stop}, because ${keepPct(kept)} is kept for you${kept.manual ? " until the weekly reset" : " now"}.`
    : `${stop}; nothing is kept for you${kept.manual ? " until the weekly reset" : " now"}.`;
}

// What the settings mean now, in words. With changes in the form: what they would
// mean after Save.
function inEffectHtml(dirty) {
  const s = { ...state.settings, ...settingsInForm() };
  const rows = [];
  const stop = Math.max(0, s.window_limit - s.window_margin);
  rows.push(["5 hours", s.window_limit >= 100 ? "The tasks may use a window to its end: there is no ceiling."
    : `The tasks begin to stop at ${pct1(stop)}, so that no window goes above ${pct1(s.window_limit)}.`]);
  rows.push(["This week", weekInWords(s)]);
  rows.push(["Parallel tasks", s.parallel === 1 ? "One task runs at a time. Run now on a task can add up to 2."
    : `Up to ${s.parallel} tasks run at once. Run now on a task can add up to 2.`]);
  // Model and effort from here, else from Claude Code's own settings.
  const start = defaultsOf(s, state.claude[""], s.default_agent === "either" ? "claude" : s.default_agent);
  rows.push(["A new task", `${s.default_agent === "claude" ? "Claude" : AGENT_NAMES[s.default_agent]}${start.model ? ` with ${start.model}` : ""}${start.effort ? `, ${start.effort} effort` : ""}: at most ${plural(s.max_windows || 0, "window")} and ${pct1(s.budget)} of a week.`]);
  rows.push(["When you are away", !s.away_enabled ? "Nothing starts by itself; only Run now does."
    : `The queue starts after ${plural(s.away_minutes || 0, "minute")} of screensaver. When you come back, ${s.on_return === "stop" ? "the task stops and goes on next time" : "the task that runs is finished"}.`]);
  rows.push(["Codex", `${pct1(s.codex_reserve)} of its week is kept for you.`]);
  return `<div class="part-head"><h2>${dirty ? "In effect after Save" : "In effect now"}</h2>
      <button type="button" class="btn small" data-key="copy-settings" data-copy-settings title="The settings that are saved, for a note or another computer">${icon("copy")}Copy as JSON</button></div>
    <dl>${rows.map(([name, text]) => `<dt>${name}</dt><dd>${esc(text)}</dd>`).join("")}</dl>`;
}

async function loadPhone() {
  const form = $("#settings-form");
  const box = $("#phone-info");
  try {
    const info = await api("GET", "/api/phone");
    if (!info.backend) {
      box.innerHTML = '<p class="hint">Tailscale is not installed or not running. Install it on this computer and your phone, log in to the same account, then run <span class="mono">claude-backlog install --phone</span>.</p>';
    } else if (info.backend !== "Running") {
      box.innerHTML = `<p class="hint">Tailscale is ${esc(info.backend.toLowerCase())}. Start it with <span class="mono">tailscale up</span>, then run <span class="mono">claude-backlog install --phone</span>.</p>`;
    } else {
      if (info.login) form.tailscale_login.placeholder = info.login;
      box.innerHTML = `<p class="hint">On your phone, open <a href="${esc(info.url)}">${esc(info.url)}</a> (after <span class="mono">claude-backlog install --phone</span>) and add it to the home screen.</p>
        <img src="/api/phone/qr.svg" alt="QR code of the phone address" width="168" height="168">`;
    }
  } catch (err) {
    box.innerHTML = `<p class="hint">${esc(err.message)}</p>`;
  }
}

async function saveSettings() {
  const form = $("#settings-form");
  const error = $("#settings-error");
  error.hidden = true;
  if (!form.reportValidity()) return; // it goes to the field and says why
  const changes = settingsChanges();
  if (!Object.keys(changes).length) return;
  const hint = runNowHint(changes);
  try {
    await api("PUT", "/api/settings", changes);
    filledWith = null; // the form takes what is saved, also when the service tidied it
    toast(`Settings saved.${hint}`);
    await refresh();
  } catch (err) {
    error.textContent = err.message;
    error.hidden = false;
  }
}

async function leaveSettings() {
  if (settingsDirty() && !(await confirmIt({ title: "Discard the changes?", text: `${plural(Object.keys(settingsChanges()).length, "setting")} changed and not saved.`, ok: "Discard", danger: true }))) return false;
  filledWith = null;
  return true;
}

function setupSettings() {
  const form = $("#settings-form");
  form.addEventListener("input", (e) => {
    if (e.target.id === "parallel-range") form.parallel.value = e.target.value;
    if (["parallel", "parallel-range"].includes(e.target.id)) slideParallel(e.target.value);
    showSettingsChanges();
  });
  form.addEventListener("change", showSettingsChanges);
  form.addEventListener("submit", (e) => {
    e.preventDefault();
    saveSettings();
  });
  form.addEventListener("keydown", (e) => {
    // Enter in a field must not save the whole page.
    if (e.key === "Enter" && e.target.matches("input")) e.preventDefault();
  });
  $("#settings-discard").addEventListener("click", () => {
    fillSettings();
    showSettingsChanges();
  });
  $("#settings-keep-auto").addEventListener("click", () => {
    form.keep.value = "";
    form.keep.focus();
    showSettingsChanges();
  });
  $("#template-reset").addEventListener("click", () => {
    form.prompt_template.value = state.default_prompt_template;
    showSettingsChanges();
  });
  $("#in-effect").addEventListener("click", (e) => {
    if (e.target.closest("[data-copy-settings]")) copyText(JSON.stringify(state.settings, null, 2), "Settings copied");
  });
  addEventListener("beforeunload", (e) => { if (view === "settings" && settingsDirty()) e.preventDefault(); });
}

VIEWS.settings = { title: "Settings", render: renderSettings, enter: loadPhone, leave: leaveSettings, setup: setupSettings };
