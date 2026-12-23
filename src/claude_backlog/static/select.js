// The one dropdown of the board (design section 3, "The look"). A <select> stays in the
// form with its name, value and "change" events, but hidden: a button stands for it and
// opens a menu of its options that covers the button.
//
// In the HTML: data-note on an option is a second line, a disabled option is a heading,
// and <optgroup data-more> shows its options only after a click on its label.
"use strict";

let openSelect = null; // the menu that is open: { select, button, menu, rows, active, ... }
let menuCount = 0;

const selectButtons = new WeakMap(); // select -> its button

// Gives every select in `root` its button. For what is drawn later: setHtml does it.
function dressSelects(root = document) {
  for (const select of $$("select", root)) if (!selectButtons.has(select)) dressSelect(select);
}

function dressSelect(select) {
  const button = document.createElement("button");
  button.type = "button";
  button.className = `select ${select.className}`.trim();
  button.setAttribute("role", "combobox");
  button.setAttribute("aria-haspopup", "listbox");
  button.setAttribute("aria-expanded", "false");
  button.setAttribute("aria-label", selectLabel(select));
  if (select.dataset.key) button.dataset.key = select.dataset.key; // see keepFocus
  if (select.id) {
    button.id = `${select.id}-button`;
    for (const label of $$(`label[for="${CSS.escape(select.id)}"]`)) label.htmlFor = button.id;
  }
  selectButtons.set(select, button);
  // The scripts set the value as in any form; the button follows.
  const { get, set } = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, "value");
  Object.defineProperty(select, "value", {
    configurable: true,
    get: () => get.call(select),
    set: (value) => { set.call(select, value); showChosen(select); },
  });
  new MutationObserver(() => showChosen(select)).observe(select, {
    attributes: true, attributeFilter: ["disabled"], childList: true, characterData: true, subtree: true,
  });
  select.hidden = true;
  select.before(button);
  showChosen(select);
  button.addEventListener("click", () => {
    // The press that closed the menu, on the label of its field, does not open it again.
    if (performance.now() - (button.closedAt || -1000) > 300) openMenuOf(select);
  });
  button.addEventListener("keydown", (e) => selectKey(e, select));
}

function selectLabel(select) {
  const own = select.getAttribute("aria-label");
  if (own || !select.labels[0]) return own || "";
  const label = select.labels[0].cloneNode(true);
  for (const el of $$("select, button, small", label)) el.remove();
  return label.textContent.trim();
}

function showChosen(select) {
  const button = selectButtons.get(select);
  const option = select.selectedOptions[0];
  const text = option ? option.textContent.trim() : "";
  if (button.textContent !== text) button.textContent = text;
  button.title = select.title || text;
  button.disabled = select.disabled;
}

document.addEventListener("reset", (e) => {
  // The event comes before the fields change.
  queueMicrotask(() => { for (const select of $$("select", e.target)) if (selectButtons.has(select)) showChosen(select); });
});

// Whether a menu is open for a field in `box`, which must then not be drawn again: that
// waits until the menu closes.
function menuHolds(box) {
  if (!openSelect || !box.contains(openSelect.select)) return false;
  openSelect.held = true;
  return true;
}

// --- the menu --------------------------------------------------------------------

function openMenuOf(select) {
  if (openSelect) openSelect.menu.hidePopover();
  const button = selectButtons.get(select);
  if (select.disabled) return;
  const menu = element(`<div class="menu select-menu" popover="auto" role="listbox" id="select-menu-${++menuCount}"></div>`);
  menu.setAttribute("aria-label", button.getAttribute("aria-label"));
  // Outside of an open dialog nothing can be clicked.
  (button.closest("dialog") || document.body).append(menu);
  const resized = new ResizeObserver(() => placeMenu());
  openSelect = { select, button, menu, resized, rows: [], active: -1, typed: "", typedAt: 0, openedAt: performance.now() };
  // A chosen option that is folded away is shown at once.
  openSelect.more = Boolean(select.selectedOptions[0]?.closest("optgroup[data-more]"));
  menu.addEventListener("beforetoggle", (e) => { if (e.newState === "closed") menuClosed(menu); });
  menu.addEventListener("toggle", (e) => { if (e.newState === "closed") menu.remove(); });
  menu.addEventListener("mousedown", (e) => e.preventDefault()); // the focus stays in the field
  menu.addEventListener("mousemove", (e) => {
    const row = e.target.closest("[data-row]");
    if (row && (e.movementX || e.movementY)) setActive(Number(row.dataset.row), false);
  });
  menu.addEventListener("click", (e) => {
    const row = e.target.closest("[data-row]");
    // The second half of a double click on the field is no choice.
    if (!row || (e.detail > 1 && performance.now() - openSelect.openedAt < 500)) return;
    chooseSelectRow(Number(row.dataset.row));
  });
  button.focus({ preventScroll: true });
  button.setAttribute("aria-expanded", "true");
  button.setAttribute("aria-controls", menu.id);
  drawMenu();
  menu.showPopover();
  resized.observe(button);
  placeMenu();
  setActive(Math.max(0, openSelect.rows.findIndex((row) => row.chosen)));
}

function menuClosed(menu) {
  if (!openSelect || openSelect.menu !== menu) return;
  const { button, resized, held } = openSelect;
  openSelect = null;
  resized.disconnect();
  button.closedAt = performance.now();
  button.setAttribute("aria-expanded", "false");
  for (const name of ["aria-controls", "aria-activedescendant"]) button.removeAttribute(name);
  if (held) setTimeout(() => { if (state) render(); }); // what waited for the menu
}

function drawMenu() {
  const { select, menu } = openSelect;
  const rows = [];
  const rowHtml = (row, name, note) => {
    rows.push({ ...row, name });
    const i = rows.length - 1;
    return `<div class="select-row" role="option" id="${menu.id}-${i}" data-row="${i}" aria-selected="${Boolean(row.chosen)}">
      <span class="select-name">${esc(name)}${note ? `<small>${esc(note)}</small>` : ""}</span>${row.chosen ? icon("tick") : row.more ? icon("down-small") : ""}</div>`;
  };
  const optionHtml = (option) => {
    const name = option.textContent.trim();
    if (option.disabled) return `<div class="menu-label" role="presentation">${esc(name)}</div>`;
    return rowHtml({ value: option.value, chosen: option.selected }, name, option.dataset.note);
  };
  menu.innerHTML = Array.from(select.children, (el) => {
    if (el.tagName !== "OPTGROUP") return optionHtml(el);
    if ("more" in el.dataset && !openSelect.more) return rowHtml({ more: true }, el.label);
    return `<div role="group" aria-label="${esc(el.label)}"><div class="menu-label" role="presentation">${esc(el.label)}</div>${Array.from(el.children, optionHtml).join("")}</div>`;
  }).join("");
  openSelect.rows = rows;
}

// Over the field, at least as wide, and inside the window.
function placeMenu() {
  if (!openSelect) return;
  const { button, menu } = openSelect;
  const field = button.getBoundingClientRect();
  if (!field.width) return void menu.hidePopover(); // the field is gone
  const edge = 8;
  const width = document.documentElement.clientWidth;
  menu.style.minWidth = `${Math.min(field.width, width - 2 * edge)}px`;
  menu.style.maxWidth = `${Math.min(Math.max(field.width, 380), width - 2 * edge)}px`;
  // The space to the edge of the window gives way to a field that is nearer to it.
  const inside = (from, to, size, room) => {
    const last = Math.min(room, Math.max(room - edge, to)) - size;
    return Math.max(0, Math.min(edge, from), Math.min(from, last));
  };
  menu.style.left = `${inside(field.left, field.right, menu.offsetWidth, width)}px`;
  menu.style.top = `${inside(field.top, field.bottom, menu.offsetHeight, innerHeight)}px`;
}

addEventListener("resize", placeMenu);
document.addEventListener("scroll", (e) => { if (openSelect && !openSelect.menu.contains(e.target)) placeMenu(); }, true);

function setActive(i, byKey = true) {
  const { menu, button, rows } = openSelect;
  if (!rows[i]) return;
  openSelect.active = i;
  menu.classList.toggle("by-key", byKey);
  for (const row of $$("[data-row]", menu)) row.classList.toggle("active", Number(row.dataset.row) === i);
  const row = $(`[data-row="${i}"]`, menu);
  button.setAttribute("aria-activedescendant", row.id);
  if (!byKey) return;
  if (i === 0) menu.scrollTop = 0; // with the heading above it
  else row.scrollIntoView({ block: "nearest" });
}

function chooseSelectRow(i) {
  const { select, menu, rows } = openSelect;
  const row = rows[i];
  if (!row) return;
  if (row.more) {
    openSelect.more = true;
    drawMenu();
    placeMenu();
    setActive(i); // the first of those that it stood for
    return;
  }
  menu.hidePopover();
  // The options may have changed while the menu was open.
  if (row.value === select.value || ![...select.options].some((o) => o.value === row.value)) return;
  select.value = row.value;
  for (const name of ["input", "change"]) select.dispatchEvent(new Event(name, { bubbles: true }));
}

// --- the keys --------------------------------------------------------------------

function selectKey(e, select) {
  if (e.ctrlKey || e.metaKey || e.isComposing) return;
  const letter = e.key.length === 1 && !e.altKey;
  if (!openSelect) {
    if (!letter && !["ArrowDown", "ArrowUp", "Enter", "Home", "End"].includes(e.key)) return;
    e.preventDefault();
    e.stopPropagation();
    openMenuOf(select);
    if (openSelect && (e.key === "Home" || e.key === "End" || (letter && e.key !== " "))) menuKey(e.key);
    return;
  }
  if (e.key === "Tab") {
    // As in a native one: takes what is marked, and goes on.
    if (openSelect.rows[openSelect.active]?.more) openSelect.menu.hidePopover();
    else chooseSelectRow(openSelect.active);
    return;
  }
  if (e.key === "Shift" || e.key === "Alt") return;
  e.preventDefault();
  e.stopPropagation(); // Escape leaves the dialog or the panel behind it open
  if (e.altKey && e.key === "ArrowUp") chooseSelectRow(openSelect.active);
  else menuKey(e.key);
}

function menuKey(key) {
  const { rows, active, menu } = openSelect;
  const last = rows.length - 1;
  const typing = openSelect.typed && performance.now() - openSelect.typedAt < 700;
  const to = { ArrowDown: active + 1, ArrowUp: active - 1, PageDown: active + 10, PageUp: active - 10, Home: 0, End: last }[key];
  if (to != null) setActive(Math.max(0, Math.min(last, to)));
  else if (key === "Escape") menu.hidePopover();
  else if (key === "Enter" || (key === " " && !typing)) chooseSelectRow(active);
  else if (key.length === 1) typeInMenu(key.toLowerCase(), typing);
}

// The first letters of a name go to it; the same letter again goes to the next one.
function typeInMenu(letter, typing) {
  const { rows, active } = openSelect;
  const typed = (typing ? openSelect.typed : "") + letter;
  openSelect.typed = typed;
  openSelect.typedAt = performance.now();
  const same = [...typed].every((c) => c === letter);
  const text = same ? letter : typed;
  const from = same ? active + 1 : active;
  for (let i = 0; i < rows.length; i++) {
    const at = (from + i) % rows.length;
    if (rows[at].name.toLowerCase().startsWith(text)) return void setActive(at);
  }
}
