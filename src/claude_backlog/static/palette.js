// Cmd/Ctrl+K: finds an action, a view, a project or a task as I type (design section 3,
// "Cmd/Ctrl+K and the keys").
"use strict";

const MOST_FOUND = 8;

const palette = { items: [], active: 0, archived: [] };

// Everything that can be done from here: {group, icon, name, more, words, go}.
function paletteActions() {
  const { runner, settings } = state;
  const busy = runner.state !== "idle";
  const waiting = inboxOrder().length;
  const run = mayKeepRunning(runner) ? [{ icon: "play", name: "Keep running when I am back", words: "run", go: startQueue }]
    : busy ? [] : [{ icon: "play", name: "Run now", more: "Start the queue", words: "start queue", go: startQueue }];
  const stop = !busy || runner.stop_mode ? [] : [{ icon: "stop", name: $("#stop-label").textContent, words: "stop end", go: stopAfter }];
  const actions = [
    { icon: "plus", name: "New task", more: "N", words: "add create", go: () => openNewTask("queued") },
    ...run, ...stop,
    ...(waiting ? [{ icon: "inbox", name: "Open the first item of the Inbox", more: plural(waiting, "task"), words: "answer decide next", go: openFirstItem }] : []),
    ...(withMergedWorktree().length ? [{ icon: "trash", name: "Remove merged worktrees", words: "clean up disk space folders", go: removeMergedWorktrees }] : []),
    { icon: "clock", name: settings.away_enabled ? "Start when I am away: turn it off" : "Start when I am away: turn it on", words: "away screensaver automatic", go: toggleAway },
    { icon: themeNow() === "dark" ? "sun" : "moon", name: `Change to the ${themeNow() === "dark" ? "light" : "dark"} theme`, words: "theme colors", go: switchTheme },
    { icon: "keyboard", name: "Show the keys", more: "?", words: "keyboard shortcuts help", go: showKeys },
  ];
  const icons = { board: "board", list: "list", inbox: "inbox", live: "terminal", stats: "chart", settings: "sliders" };
  const views = VIEW_NAMES.map((name, i) => ({ icon: icons[name], name: `Go to ${VIEWS[name].title}`, more: String(i + 1), words: "view open", go: () => showView(name) }));
  const projects = state.projects.length < 2 ? [] : [
    ...(project ? [{ icon: "folder", name: "All projects", words: "project", go: () => chooseProject(null) }] : []),
    ...state.projects.filter((p) => p.dir !== project).map((p) => ({ dir: p.dir, name: p.name, more: p.open ? plural(p.open, "open task") : "nothing open", words: "project only", go: () => chooseProject(p.dir) }))];
  return [...actions.map((a) => ({ group: "Actions", ...a })), ...projects.map((a) => ({ group: "Show only one project", ...a })), ...views.map((a) => ({ group: "Views", ...a }))];
}

const fits = (text, words) => words.every((w) => text.includes(w));

// The tasks for these words, the best first: by number, by the beginning of the title,
// then what runs or waits before what is done.
function paletteTasks(words) {
  const order = ["running", "attention", "hold", "queued", "drafting", "done", "archived"];
  const all = words.length ? [...state.tasks, ...palette.archived] : state.tasks.filter((t) => t.status === "running" || t.needs);
  const first = (words[0] || "").replace(/^#/, "");
  const rank = (t) => (numberOf(t.id) === first ? 0 : t.title.toLowerCase().startsWith(first) ? 1 : 2) * 10 + order.indexOf(t.status);
  return all.filter((t) => fits(`${numberOf(t.id)} #${numberOf(t.id)} ${t.title} ${projectOf(t.project_dir).name} ${t.branch || ""}`.toLowerCase(), words))
    .sort((a, b) => rank(a) - rank(b)).slice(0, words.length ? MOST_FOUND : 5)
    .map((t) => ({ group: "Tasks", task: t, go: () => openTask(t.id) }));
}

function renderPalette() {
  const words = $("#palette-input").value.toLowerCase().split(/\s+/).filter(Boolean);
  const tasks = paletteTasks(words);
  const actions = paletteActions().filter((a) => fits(`${a.name} ${a.words || ""}`.toLowerCase(), words));
  // Without words the actions come first; what I type is most often a task.
  palette.items = words.length ? [...tasks, ...actions] : [...actions.filter((a) => a.group === "Actions"), ...tasks, ...actions.filter((a) => a.group !== "Actions")];
  palette.active = Math.min(palette.active, Math.max(0, palette.items.length - 1));
  let group = "";
  const html = palette.items.map((item, i) => {
    const head = item.group === group ? "" : `<div class="palette-group" role="presentation">${item.group}</div>`;
    group = item.group;
    const at = `class="palette-item" role="option" id="found-${i}" data-found="${i}" aria-selected="${i === palette.active}"`;
    if (item.task) {
      const t = item.task;
      return `${head}<div ${at}><span class="${projectClass(t.project_dir)}"><i class="sq"></i></span><span class="num">${esc(numberOf(t.id))}</span><span class="name truncate">${esc(t.title)}</span><span class="more">${STATUS_NAMES[t.status]}</span></div>`;
    }
    const mark = item.dir ? `<span class="${projectClass(item.dir)}"><i class="sq"></i></span>` : icon(item.icon);
    return `${head}<div ${at}>${mark}<span class="name truncate">${esc(item.name)}</span>${item.more ? `<span class="more">${item.more.length < 2 ? `<kbd>${item.more}</kbd>` : esc(item.more)}</span>` : ""}</div>`;
  });
  $("#palette-list").innerHTML = html.join("") || '<p class="palette-empty">Nothing found.</p>';
  showFound();
}

function showFound() {
  for (const el of $$("[data-found]")) el.setAttribute("aria-selected", Number(el.dataset.found) === palette.active);
  const now = $(`#found-${palette.active}`);
  if (now) {
    now.scrollIntoView({ block: "nearest" });
    $("#palette-input").setAttribute("aria-activedescendant", now.id);
  }
}

function openPalette() {
  const dialog = $("#palette");
  if (dialog.open) {
    dialog.close();
    return;
  }
  if ($("dialog[open]")) return; // not over a form or a question
  if (closeMenu) closeMenu();
  $("#palette-input").value = "";
  palette.active = 0;
  renderPalette();
  dialog.showModal();
  $("#palette-list").scrollTop = 0;
  api("GET", "/api/archived").then((data) => {
    palette.archived = data.tasks;
    if (dialog.open && $("#palette-input").value) renderPalette();
  }).catch(() => {});
}

function chooseFound(index) {
  const item = palette.items[index];
  if (!item) return;
  $("#palette").close();
  openSide(false);
  item.go();
}

function setupPalette() {
  const dialog = $("#palette");
  const input = $("#palette-input");
  $("#palette-open").addEventListener("click", () => { if (state) openPalette(); });
  input.addEventListener("input", () => {
    palette.active = 0;
    renderPalette();
  });
  dialog.addEventListener("keydown", (e) => {
    const step = { ArrowDown: 1, ArrowUp: -1 }[e.key];
    if (step && palette.items.length) {
      e.preventDefault();
      palette.active = (palette.active + step + palette.items.length) % palette.items.length;
      showFound();
    } else if (e.key === "Enter") {
      e.preventDefault();
      chooseFound(palette.active);
    }
  });
  dialog.addEventListener("click", (e) => {
    const item = e.target.closest("[data-found]");
    if (item) chooseFound(Number(item.dataset.found));
    else if (e.target === dialog) dialog.close(); // beside the field
  });
}
