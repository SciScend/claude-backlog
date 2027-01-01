// The form New task: the project folder picker, "Commit now", and the prompt written by
// hand (design section 3, "New task form").
"use strict";

// --- choosing a model --------------------------------------------------------

// The aliases `claude --model` takes; each one means the latest version.
const MODEL_ALIASES = ["opus", "sonnet", "haiku", "fable"];

// An alias in lower case, as the service stores it; tasks from before may differ.
const modelName = (name) => (MODEL_ALIASES.includes(name.toLowerCase()) ? name.toLowerCase() : name);

const claudeDefaults = (dir) => state.claude[dir] || state.claude[""];

// Is the model `name`, chosen in a form for the agent `chosenFor`, one of `agent`? By the
// same rule as the service (catalog.py): another agent does not get it.
function modelBelongs(name, agent, chosenFor) {
  const lower = name.toLowerCase();
  const owner = state.models.codex.some((m) => m.value === modelName(name)) ? "codex"
    : ["claude", ...MODEL_ALIASES].some((part) => lower.includes(part)) ? "claude"
      : chosenFor === "codex" ? "codex" : "claude";
  return owner === agent;
}

// The model of a task's own that holds for the agent that does it now, or "".
function ownModel(task) {
  const model = task.model || "";
  return model && modelBelongs(model, agentNow(task.agent, task.current_agent), agentOf(task)) ? model : "";
}

// The model and effort that hold where none is chosen: those of `settings`, and
// where these are empty Claude Code's own, `claude`; "" when it is not known.
// `chosen` is the model that is chosen, since the effort depends on it.
function defaultsOf(settings, claude, agent, chosen) {
  const own = agent === "claude" ? claude : { model: null, efforts: {} };
  const usual = settings.model && modelBelongs(settings.model, agent, settings.default_agent) ? settings.model : "";
  const model = usual || own.model || "";
  return { model, effort: settings.effort || own.efforts[modelName(chosen || model)] || "" };
}

const defaultLabel = (value) => (value ? `Default (${value})` : "Default");

// Says in the fields for model and effort of a form what "Default" is there.
function nameDefaults(form, settings, claude, agent) {
  const defaults = defaultsOf(settings, claude, agent, form.model.value.trim());
  for (const [select, value] of [[form.model, defaults.model], [form.effort, defaults.effort]]) {
    nameDefault(select, value);
  }
}

function nameDefault(select, value) {
  const option = select.options[0];
  if (option.textContent !== defaultLabel(value)) option.textContent = defaultLabel(value);
}

// The options of a model field: Default, the current models, and the older ones under
// "More models". `kept` are names that stay although they are not in the list; `stored`
// is what is saved, in its own spelling. `extra` is one more choice: [value, name].
function modelOptions(models, stored, kept, extra) {
  const option = (value, name, note = "") => `<option value="${esc(value)}"${note ? ` data-note="${esc(note)}"` : ""}${value === stored ? " selected" : ""}>${esc(name)}</option>`;
  const listed = (more) => models.filter((m) => m.more === more)
    .map((m) => option(m.value === modelName(stored) ? stored : m.value, m.name, m.note)).join("");
  const older = listed(true);
  return option("", "Default") + (extra ? option(...extra) : "") + kept.map((name) => option(name, `${name} (not in the list)`)).join("")
    + listed(false) + (older ? `<optgroup label="More models" data-more>${older}</optgroup>` : "");
}

// Puts the models of `agent` in a model field (for "either" those of Claude), with
// `stored`, the saved model, chosen at first. Call it at every drawing: it does something
// only when the agent or the lists changed. What is chosen stays, but a model that the
// new agent does not have becomes Default, until the first agent is chosen again.
function fillModels(select, agent, stored = "", extra = null) {
  const kind = agent === "codex" ? "codex" : "claude";
  const models = state.models[kind];
  const key = JSON.stringify([kind, models, stored]);
  const last = select.filled;
  if (last && last.key === key) return;
  const listed = (name) => (extra && extra[0] === name) || models.some((m) => m.value === modelName(name));
  const filled = { key, kind, first: last ? last.first : kind, dropped: last ? last.dropped : "" };
  let value = last ? select.value : stored;
  if (last && last.kind !== kind) {
    const wanted = value || last.dropped;
    value = listed(wanted) || (kind === filled.first && wanted === stored) ? wanted : "";
    filled.dropped = value ? "" : wanted;
  }
  select.innerHTML = modelOptions(models, stored, [...new Set([stored, value])].filter((name) => name && !listed(name)), extra);
  select.value = value;
  select.filled = filled;
}

// The next fillModels starts anew, with what is saved.
function forgetModels(select) { select.filled = null; }

// --- resizing the form --------------------------------------------------------

// The form is dragged by any edge or corner.
// The size is kept in --w and --h, so the limits and the phone layout stay in
// the style sheet. A dialog is centered: it grows on both sides, by twice the
// drag, and so the dragged edge follows the pointer.
function setupResizing() {
  for (const box of $$("dialog.sheet")) {
    for (const edge of ["n", "s", "w", "e", "nw", "ne", "sw", "se"]) addResizeHandle(box, edge, 2);
  }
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

// --- new task ---------------------------------------------------------------

// The form has two steps: 1, what to do (project, description and the
// task's settings), then Add, and Claude writes the prompt in the
// background; 2, only with "Write it myself": the prompt and the title.
// claude: its defaults in the project. git: what /api/project-info said of its repository.
// gone: what I chose in "Start from" is no longer there, and I have not been told yet.
// adding: an Add is under way. written: the prompt that "Write it myself" last built, and
// the description it was built from.
const newTask = { project: null, claude: null, git: null, gone: false, adding: false, written: null };

function showStep(step) {
  for (const el of $$("#new-form [data-step]")) el.hidden = el.dataset.step !== String(step);
  for (const li of $$("#new-form [data-step-mark]")) {
    li.classList.toggle("current", li.dataset.stepMark === String(step));
    li.classList.toggle("done", Number(li.dataset.stepMark) < step);
  }
  $("#new-error").hidden = true;
}

async function openNewTask(status) {
  const form = $("#new-form");
  form.reset();
  newTask.project = null;
  newTask.claude = null;
  newTask.gone = false;
  newTask.written = null;
  $("#prompt-changed").hidden = true;
  delete $("#base-branch").dataset.path; // a new form starts from the main branch
  form.status.value = status || "queued";
  forgetModels(form.model);
  nameNewDefaults();
  const s = state.settings;
  form.budget.placeholder = defaultLabel(pct1(s.budget));
  form.max_windows.placeholder = defaultLabel(s.max_windows);
  form.agent.options[0].textContent = defaultLabel(AGENT_NAMES[s.default_agent]);
  form.decision_mode.options[0].textContent = defaultLabel(DECISION_NAMES[s.decision_mode]);
  form.resume_session.options[0].textContent = defaultLabel(s.resume_session ? "on" : "off");
  updateSubmitLabel();
  $("#project-info").textContent = "";
  $("#base-branch-wrap").hidden = true;
  resetCommit("", false);
  showStep(1);
  // The project that the board shows, else the last one a task was added for.
  const last = project || memory.get("last-project", "");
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

// What "Default" is in the form, for the chosen project, agent and model.
function nameNewDefaults() {
  const form = $("#new-form");
  fillModels(form.model, form.agent.value || state.settings.default_agent);
  nameDefaults(form, state.settings, newTask.claude || state.claude[""], agentNow(form.agent.value));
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

UNSAVED.new = { what: () => ($("#new-dialog").open && formHasWork() ? "The new task is not added." : "") };

// --- the project folder picker ---

const picker = { projects: [], folders: new Map(), items: [], active: -1, seq: 0, home: "" };

// The path as it is shown: the home folder as ~.
function tilde(path) {
  const home = picker.home;
  if (home && (path === home || path.startsWith(home + "/"))) return "~" + path.slice(home.length);
  return path;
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
  const open = root ? state.tasks.filter((t) => t.repo_root === root && !t.merged) : [];
  box.hidden = !open.length;
  if (!open.length) return;
  box.textContent = `${open.length === 1 ? "1 task of this project is" : `${open.length} tasks of this project are`} not merged yet: `
    + open.map((t) => `${numbered(t.id, t.title)} (${STATUS_NAMES[t.status].toLowerCase()})`).join(", ")
    + ". The new task starts without their work: if it changes the same files as one of them, choose \"after\" that task in Start from.";
}

// Shows what kind of folder the project is; returns whether it exists, and null when
// that cannot be told.
async function checkProject() {
  const form = $("#new-form");
  const path = form.project_dir.value.trim();
  const info = $("#project-info");
  const wrap = $("#base-branch-wrap");
  if (path !== newTask.project) {
    newTask.claude = null;
    newTask.gone = false;
    nameNewDefaults();
  }
  newTask.project = path;
  info.className = "hint";
  resetCommit(path, false);
  $("#for-project").textContent = path ? `Project: ${tilde(path)}` : "";
  showUnmerged(null);
  if (!path) { info.textContent = ""; wrap.hidden = true; return false; }
  try {
    const data = await api("GET", `/api/project-info?path=${encodeURIComponent(path)}`);
    if (form.project_dir.value.trim() !== path) return data.exists;
    newTask.claude = data.claude || null;
    nameNewDefaults();
    if (!data.exists) {
      info.textContent = "This folder does not exist.";
      info.className = "hint warn-text";
      wrap.hidden = true;
      return false;
    }
    if (!data.git) {
      info.textContent = "Not a git repository: the task will run in this folder itself, without a branch.";
      info.className = "hint warn-text";
      wrap.hidden = true;
      return true;
    }
    const select = $("#base-branch");
    const after = afterChoices(data.root, null, null);
    // The list is drawn again at every check: what I chose in it stays.
    const chosen = select.dataset.path === path ? select.value : "";
    select.innerHTML = `<optgroup label="Branch">${data.branches.map((b) => `<option value="${esc(b)}"${b === data.base ? " selected" : ""}>${esc(b)}</option>`).join("")}</optgroup>`
      + (after.length ? `<optgroup label="After a task (its branch, once it is done)">${after.map((o) => `<option value="after:${esc(o.id)}">${esc(o.label)}</option>`).join("")}</optgroup>` : "");
    select.dataset.path = path;
    if (chosen) {
      if ([...data.branches, ...after.map((o) => `after:${o.id}`)].includes(chosen)) select.value = chosen;
      else newTask.gone = true;
    }
    wrap.hidden = !data.branches.length && !after.length;
    newTask.git = data;
    showStartsFrom();
    showUnmerged(data.root);
    if (data.dirty) resetCommit(path, true);
    return true;
  } catch (err) {
    info.textContent = err.message;
    return null;
  }
}

// The line under the folder of a git repository: it names what is chosen in "Start from".
function showStartsFrom() {
  const { branch, base, dirty } = newTask.git;
  const chosen = $("#base-branch").value;
  const after = chosen.startsWith("after:") ? chosen.slice("after:".length) : "";
  const task = after && taskById(after);
  const from = after ? `the branch of "${task ? numbered(task.id, task.title) : after}", once that task is done`
    : chosen || base || "the current commit";
  const other = branch && chosen && !after && chosen !== branch;
  const info = $("#project-info");
  info.textContent = `Git repository. The task gets its own branch, starting from ${from}.`
    + (other ? ` ${branch} is checked out. Its commits are not part of this task unless you choose it in Start from.` : "")
    + (dirty ? " It has uncommitted changes: they are not part of the task's starting point, and merging the task's branch later can conflict with them." : "");
  info.className = dirty ? "hint warn-text" : "hint";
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
  const found = await checkProject();
  if (!found) {
    showError(found === null ? $("#project-info").textContent : "The project folder does not exist.");
    form.project_dir.focus();
    return false;
  }
  if (newTask.gone) {
    newTask.gone = false;
    showError("What you chose in Start from is no longer there. Choose again, or press the button once more to start from what it shows now.");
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
  const description = form.description.value.trim();
  // A prompt that is still as it was built follows the description; mine stays.
  if (!form.prompt.value.trim() || form.prompt.value === newTask.written?.prompt) {
    form.prompt.value = templateWith(description);
    newTask.written = { description, prompt: form.prompt.value };
  }
  $("#prompt-changed").hidden = newTask.written?.description === description;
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
    memory.set("last-project", data.project_dir);
    $("#new-dialog").close();
    toast(message);
    await refresh();
  } catch (err) {
    showError(err.message);
  }
}

// One Add at a time: a second click, while the first is under way, does nothing.
async function addOnce(add) {
  if (newTask.adding) return;
  const busy = (on) => {
    newTask.adding = on;
    for (const id of ["#new-add", "#new-submit"]) $(id).disabled = on;
  };
  busy(true);
  try {
    await add();
  } finally {
    busy(false);
  }
}

// Add from step 1: Claude writes the prompt in the background.
const addDescribed = () => addOnce(async () => {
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
});

// Add from step 2: the prompt written by hand.
const addTask = () => addOnce(async () => {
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
});

function setupNewTask() {
  const form = $("#new-form");
  const dialog = $("#new-dialog");
  setupPicker();
  setupCommit();
  setupResizing();
  $("#new-add").addEventListener("click", addDescribed);
  $("#write-myself").addEventListener("click", writeMyself);
  $("#base-branch").addEventListener("change", () => { newTask.gone = false; showStartsFrom(); });
  $("#back").addEventListener("click", () => { showStep(1); form.description.focus(); });
  $("#new-submit").addEventListener("click", addTask);
  for (const radio of form.querySelectorAll('input[name="status"]')) radio.addEventListener("change", updateSubmitLabel);
  for (const event of ["input", "change"]) {
    form.addEventListener(event, (e) => {
      if ([form.model, form.agent].includes(e.target)) nameNewDefaults();
    });
  }
  form.addEventListener("keydown", (e) => {
    // Enter in a one-line field must not close the form.
    if (e.key === "Enter" && e.target.matches("input:not([type=radio])")) e.preventDefault();
    if (e.key === "Enter" && e.target.id === "commit-message") commitChanges();
  });
  // The answer comes later than the event, so closing always waits for it.
  const discard = async (e) => {
    e.preventDefault();
    if (!formHasWork() || await confirmIt({ title: "Discard this task?", text: "What you wrote in the form is lost.", ok: "Discard", danger: true })) dialog.close();
  };
  dialog.addEventListener("cancel", (e) => {
    if (!$("#picker-pop").hidden) { e.preventDefault(); closePicker(); return; }
    discard(e);
  });
  for (const button of $$('#new-form button[value="cancel"]')) button.addEventListener("click", discard);
}
