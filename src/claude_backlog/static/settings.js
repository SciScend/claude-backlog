// The view Settings: one page of cards, and beside them what the settings mean at this
// moment (design section 3, "Settings").
"use strict";

const TEXT_SETTINGS = ["default_agent", "decision_mode", "on_return", "model", "effort", "draft_model", "draft_effort", "tailscale_login", "push_url", "prompt_template"];
const NUMBER_SETTINGS = ["keep", "budget", "window_limit", "window_margin", "week_margin", "window_near_points", "week_near_points", "codex_reserve", "away_minutes", "max_windows", "parallel"];
const SWITCH_SETTINGS = ["away_enabled", "resume_session"];

// Here "" is a value (Claude Code's own default), and in the form "" is always "Default".
const EMPTY_IS_VALUE = { draft_model: "claude-code", draft_effort: "claude-code" };

const ALL_SETTINGS = [...TEXT_SETTINGS, ...NUMBER_SETTINGS, ...SWITCH_SETTINGS, "project_roots", "push_events"];

let filledWith = null; // the settings that the form was filled with
let filledOwn = {}; // and of them the values of their own, as in settingsInForm()
let filledText = {}; // what each field has when it is not changed
const justSaved = new Set(); // the settings to fill again although they are what was sent

const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);

// The value of its own that a setting has, or null: it follows the default in the code.
// The template always has its text: an empty one means no template.
function ownSetting(name) {
  const value = state.settings[name];
  if (name === "prompt_template") return value;
  const own = !state.settings_saved || state.settings_saved.includes(name);
  if (own && name === "push_events") return value; // none of them is a value too
  if (!own || value == null || (Array.isArray(value) && !value.length)) return null;
  return value === "" && !EMPTY_IS_VALUE[name] ? null : value;
}

// A value of ownSetting() as its field has it.
function fieldText(name, value) {
  if (value === null) return "";
  if (name === "push_events") return value.join(" ") || "none";
  if (value === "" && EMPTY_IS_VALUE[name]) return EMPTY_IS_VALUE[name];
  if (name === "window_limit") return String(windowKept(value)); // the field is "keep for me"
  return name === "project_roots" ? value.join("\n") : String(value);
}

function fillField(name, value) {
  // The model must be in the list before it can be chosen; the agent is filled before it.
  const field = $("#settings-form")[name];
  if (name === "model" || name === "draft_model") {
    forgetModels(field);
    fillSettingsModels();
  }
  field.value = fieldText(name, value);
  filledText[name] = field.value;
}

// Whether something else is in the field than it was filled with. A number that is typed
// by half reads as empty.
function typedOver(name) {
  const field = $("#settings-form")[name];
  return field.value !== filledText[name] || Boolean(field.validity && field.validity.badInput);
}

// What an empty field stands for, in the field itself. nameDefaults() does it for model
// and effort, whose default is that of Claude Code.
function nameSettingDefaults() {
  const form = $("#settings-form");
  for (const [name, value] of Object.entries(state.setting_defaults || {})) {
    const field = form[name];
    if (!field || ["keep", "window_limit", "model", "effort", "prompt_template", "tailscale_login", "push_url", "push_events"].includes(name)) continue;
    if (field.options) {
      const option = [...field.options].find((o) => o.value === String(value));
      nameDefault(field, option ? option.textContent : value);
    } else {
      field.placeholder = `Default (${Array.isArray(value) ? value.join(", ") : value})`;
    }
  }
}

// The slider goes to 8; the field beside it takes more.
function slideParallel(value) {
  const range = $("#parallel-range");
  range.value = Math.min(8, Number(value) || 1);
  range.style.setProperty("--at", `${((range.value - range.min) / (range.max - range.min)) * 100}%`);
}

function fillSettings() {
  filledOwn = Object.fromEntries(ALL_SETTINGS.map((name) => [name, ownSetting(name)]));
  for (const name of ALL_SETTINGS) fillField(name, filledOwn[name]);
  justSaved.clear();
  nameSettingDefaults();
  $("#settings-error").hidden = true;
  filledWith = state.settings;
}

// The settings may have changed elsewhere, such as with the mark in the menu: those fields
// follow, but the text of a field that I changed stays as I typed it.
function followSettings() {
  for (const name of ALL_SETTINGS) {
    const own = ownSetting(name);
    if (same(own, filledOwn[name]) && !justSaved.has(name)) continue;
    const mine = typedOver(name);
    filledOwn[name] = own;
    if (mine) filledText[name] = fieldText(name, own);
    else fillField(name, own);
  }
  justSaved.clear();
  filledWith = state.settings;
}

// The lists of models, for the agent that is chosen in the form. The prompts are always
// written by Claude.
function fillSettingsModels() {
  const form = $("#settings-form");
  fillModels(form.model, settingsAfterSave().default_agent, fieldText("model", filledOwn.model));
  fillModels(form.draft_model, "claude", fieldText("draft_model", filledOwn.draft_model),
    [EMPTY_IS_VALUE.draft_model, "Claude Code's default"]);
}

// The boxes show the hidden field "push_events": the names of the events, "none", or empty
// for the default.
const pushBoxes = () => [...$("#push-events").querySelectorAll('input[type="checkbox"]')];

function showPushEvents(events) {
  for (const box of pushBoxes()) box.checked = (events || []).includes(box.value);
}

function readPushEvents() {
  const chosen = pushBoxes().filter((box) => box.checked).map((box) => box.value);
  const usual = (state.setting_defaults || {}).push_events;
  $("#settings-form").push_events.value = same(chosen, usual) ? "" : fieldText("push_events", chosen);
}

// The topic that is saved, for the phone. `pushShown` is the address it was read for.
let pushShown = null;

async function showPush() {
  const url = state.settings.push_url || "";
  if (url === pushShown) return;
  pushShown = url;
  let info = { topic: null };
  try {
    if (url) info = await api("GET", "/api/push");
  } catch (err) {
    pushShown = null;
    sayPush(err.message);
    return;
  }
  if (url !== pushShown) return; // changed again meanwhile
  const { topic, link, qr } = info;
  $("#push-phone").hidden = !topic;
  $("#push-topic").textContent = topic || "";
  if (!topic) return;
  $("#push-link").setAttribute("href", link);
  $("#push-qr").setAttribute("src", `data:image/svg+xml,${encodeURIComponent(qr)}`);
}

// Set up is for a board without an address, New name for the one that is saved. An address
// that is typed is only saved or tested.
function showPushButtons() {
  const saved = Boolean(state.settings.push_url);
  const typed = $("#settings-form").push_url.value !== (state.settings.push_url || "");
  $("#push-setup").hidden = saved || typed;
  $("#push-new").hidden = !saved || typed;
  $("#push-test").hidden = !saved && !typed;
}

function sayPush(text) {
  $("#push-said").textContent = text;
  $("#push-said").hidden = !text;
}

async function makePush(e) {
  const again = Boolean(state.settings.push_url);
  if (again && !(await confirmIt({ title: "Use a new name?", ok: "New name",
    text: "The messages go to the new name at once. On the phone, scan the new code and remove the old topic." }))) return;
  const button = e.target.closest("button");
  button.disabled = true;
  try {
    await api("POST", "/api/push/setup", {});
    sayPush(again ? "The name is new. Scan the code again on the phone." : "It is on. Do the steps on the phone, then send a test.");
    await refresh();
  } catch (err) {
    sayPush(err.message);
  }
  button.disabled = false;
}

async function sendPushTest() {
  const button = $("#push-test");
  button.disabled = true;
  sayPush("Sending...");
  try {
    await api("POST", "/api/push/test", { url: $("#settings-form").push_url.value });
    sayPush("Sent. It should be on your phone in a moment.");
  } catch (err) {
    sayPush(err.message);
  }
  button.disabled = false;
}

// The settings as they are in the form; null is an empty field: the default.
function settingsInForm() {
  const form = $("#settings-form");
  const values = {};
  for (const name of TEXT_SETTINGS) {
    const value = form[name].value.replace(/\r\n/g, "\n");
    values[name] = name === "prompt_template" ? value : value === "" ? null : value === EMPTY_IS_VALUE[name] ? "" : value;
  }
  for (const name of NUMBER_SETTINGS) values[name] = form[name].value === "" ? null : Number(form[name].value);
  if (values.window_limit !== null) values.window_limit = windowKept(values.window_limit);
  for (const name of SWITCH_SETTINGS) values[name] = form[name].value === "" ? null : form[name].value === "true";
  const roots = form.project_roots.value.split("\n").map((s) => s.trim()).filter(Boolean);
  values.project_roots = roots.length ? roots : null;
  const events = form.push_events.value;
  values.push_events = events === "" ? null : events.split(" ").filter((event) => event !== "none");
  return values;
}

// The same with the defaults in place of the empty fields. "Keep for me" and the ceiling
// of the 5 hours stay null: their default is automatic.
function settingsAfterSave() {
  const defaults = state.setting_defaults || state.settings;
  const values = settingsInForm();
  return Object.fromEntries(Object.entries(values).map(([name, value]) => [name, value ?? defaults[name] ?? null]));
}

// What was changed here and is not saved.
function settingsChanges() {
  if (!filledWith) return {};
  const values = settingsInForm();
  return Object.fromEntries(Object.entries(values).filter(([name, value]) => !same(value, filledOwn[name])));
}

UNSAVED.settings = {
  what() {
    const n = Object.keys(settingsChanges()).length;
    return n ? `${plural(n, "setting")} changed and not saved.` : "";
  },
  drop() {
    fillSettings();
    showSettingsChanges();
  },
  save: () => saveSettings(),
};

function renderSettings() {
  if (!filledWith) fillSettings();
  else if (filledWith !== state.settings) followSettings();
  const p = state.presence;
  $("#presence-info").textContent = !p ? "" : p.detector
    ? `Detected: ${p.detector}. ${p.away_seconds ? `The screensaver has been on for ${roughly(p.away_seconds)}.` : "The screensaver is off."}`
    : p.read_at ? "No screensaver could be detected on this desktop, so starting when away does not work here." : "";
  showSettingsChanges();
  showPush();
}

function showSettingsChanges() {
  const count = Object.keys(settingsChanges()).length;
  const form = $("#settings-form");
  const after = settingsAfterSave();
  slideParallel(after.parallel);
  showPushEvents(after.push_events);
  showPushButtons();
  fillSettingsModels();
  nameSettingDefaults();
  nameDefaults(form, {}, state.claude[""], agentNow(after.default_agent));
  $("#save-bar").hidden = !count;
  $("#save-what").textContent = `${plural(count, "setting")} changed`;
  $("#settings-limit-warning").hidden = form.keep.value === "" || !littleRoom(form.keep.value);
  const windowSet = form.window_limit.value !== "";
  $("#window-how").textContent = `5 hours: ${lower(windowHow({ manual: windowSet }))}.`;
  $("#settings-window-auto").hidden = !windowSet;
  const byHand = form.keep.value !== "";
  const how = keepHow({ manual: byHand });
  $("#keep-how").textContent = `Week: ${lower(how)}${!byHand && keepNow().value != null && !keepNow().manual ? `: ${keepPct(keepNow())} now` : ""}.`;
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
  const s = { ...state.settings, ...settingsAfterSave() };
  const rows = [];
  const ceiling = windowCeiling(s);
  const stop = Math.max(0, ceiling - s.window_margin);
  rows.push(["5 hours", ceiling >= 100 ? "The tasks may use a window to its end: nothing is kept for you."
    : `The tasks begin to stop at ${pct1(stop)}, because ${pct1(windowKept(ceiling))} of each window is kept for you.${s.window_limit == null ? " The next task waits while more of a window is used than of its time has passed." : ""}`]);
  rows.push(["This week", weekInWords(s)]);
  rows.push(["Parallel tasks", s.parallel === 1 ? "One task runs at a time. Run now on a task can add up to 2."
    : `Up to ${s.parallel} tasks run at once. Run now on a task can add up to 2.`]);
  // Model and effort from here, else from Claude Code's own settings.
  const start = defaultsOf(s, state.claude[""], s.default_agent === "either" ? "claude" : s.default_agent);
  rows.push(["A new task", `${s.default_agent === "claude" ? "Claude" : AGENT_NAMES[s.default_agent]}${start.model ? ` with ${start.model}` : ""}${start.effort ? `, ${start.effort} effort` : ""}: at most ${plural(s.max_windows || 0, "window")} and ${pct1(s.budget)} of a week. ${s.decision_mode === "ask" ? "At an important decision it stops and asks you" : "It decides everything itself"}.`]);
  rows.push(["When you are away", !s.away_enabled ? "Nothing starts by itself; only Run now does."
    : `The queue starts after ${plural(s.away_minutes || 0, "minute")} of screensaver. When you come back, ${s.on_return === "stop" ? "the task stops and goes on next time" : "the task that runs is finished"}.`]);
  rows.push(["Codex", `${pct1(s.codex_reserve)} of its week is kept for you.`]);
  const events = (s.push_events || []).length;
  rows.push(["Messages on the phone", !s.push_url ? "None: they are not set up."
    : events ? `Sent for ${events} of ${pushBoxes().length} events.` : "None: no event is chosen."]);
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

// Gives whether they are saved.
async function saveSettings() {
  const form = $("#settings-form");
  const error = $("#settings-error");
  error.hidden = true;
  if (!form.reportValidity()) return false; // it goes to the field and says why
  const changes = settingsChanges();
  if (!Object.keys(changes).length) return true;
  const texts = Object.fromEntries(Object.keys(changes).map((name) => [name, form[name].value]));
  const after = settingsAfterSave();
  const hint = runNowHint(Object.fromEntries(Object.keys(changes).map((name) => [name, after[name]])));
  try {
    await api("PUT", "/api/settings", changes);
  } catch (err) {
    error.textContent = err.message;
    error.hidden = false;
    return false;
  }
  // The form takes what is saved, also when the service tidied it, but not in a field
  // that I changed again meanwhile.
  for (const [name, value] of Object.entries(changes)) {
    filledOwn[name] = value;
    filledText[name] = texts[name];
    justSaved.add(name);
  }
  toast(`Settings saved.${hint}`);
  await refresh();
  return true;
}

async function leaveSettings() {
  if (!(await mayGoOn(["settings"]))) return false;
  filledWith = null;
  return true;
}

function setupSettings() {
  const form = $("#settings-form");
  form.addEventListener("input", (e) => {
    if (e.target.id === "parallel-range") form.parallel.value = e.target.value;
    if (pushBoxes().includes(e.target)) readPushEvents();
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
  $("#settings-discard").addEventListener("click", UNSAVED.settings.drop);
  $("#settings-window-auto").addEventListener("click", () => {
    form.window_limit.value = "";
    form.window_limit.focus();
    showSettingsChanges();
  });
  $("#settings-keep-auto").addEventListener("click", () => {
    form.keep.value = "";
    form.keep.focus();
    showSettingsChanges();
  });
  $("#push-test").addEventListener("click", sendPushTest);
  for (const id of ["#push-make", "#push-new"]) $(id).addEventListener("click", makePush);
  $("#push-copy").addEventListener("click", () => copyText($("#push-topic").textContent, "Name copied"));
  $("#template-reset").addEventListener("click", () => {
    form.prompt_template.value = state.default_prompt_template;
    showSettingsChanges();
  });
  $("#in-effect").addEventListener("click", (e) => {
    if (e.target.closest("[data-copy-settings]")) copyText(JSON.stringify(state.settings, null, 2), "Settings copied");
  });
}

VIEWS.settings = { title: "Settings", render: renderSettings, enter: loadPhone, leave: leaveSettings, setup: setupSettings };
