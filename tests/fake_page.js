// A stand-in for the browser, for the tests that run all scripts of the page with node:
// the elements of index.html, their fields and events, the focus, the address and the
// questions in a dialog. It knows what the page uses, and no layout: every box is empty.
"use strict";

(() => {
const VOID = new Set(["br", "col", "hr", "img", "input", "link", "meta", "path"]);
const ENTITIES = { amp: "&", lt: "<", gt: ">", quot: '"', "#39": "'" };
const decoded = (text) => text.replace(/&(amp|lt|gt|quot|#39);/g, (_, name) => ENTITIES[name]);
const camel = (name) => name.replace(/-(\w)/g, (_, c) => c.toUpperCase());
const dashed = (name) => name.replace(/[A-Z]/g, (c) => `-${c.toLowerCase()}`);

class Event {
  constructor(type, more = {}) {
    Object.assign(this, { type, bubbles: false, defaultPrevented: false, stopped: false }, more);
  }
  preventDefault() { this.defaultPrevented = true; }
  stopPropagation() { this.stopped = true; }
}

class Target {
  constructor() { this.listeners = {}; }
  addEventListener(type, run, options = {}) { (this.listeners[type] ||= []).push({ run, once: options.once, capture: options === true }); }
  dispatchEvent(event) {
    event.target ||= this;
    // Only the document has listeners that come first.
    for (const one of document.listeners[event.type] || []) if (one.capture) one.run.call(document, event);
    for (let at = this; at; at = event.bubbles && !event.stopped ? at.parentElement || (at === document ? null : document) : null) {
      for (const one of [...(at.listeners[event.type] || [])]) {
        if (one.once) at.listeners[event.type].splice(at.listeners[event.type].indexOf(one), 1);
        if (!one.capture) one.run.call(at, event);
      }
      if (at === document) break;
    }
    return !event.defaultPrevented;
  }
}

class Text {
  constructor(text) { this.text = text; this.parentElement = null; }
  get textContent() { return this.text; }
}

// --- selectors ------------------------------------------------------------------

function parseSelector(selector) {
  return selector.split(/,(?![^(]*\))/).map((one) => {
    const steps = [];
    let how = " ";
    const token = /\s*([>+])\s*|(\s+)|((?:[\w*-]+)?(?:#[\w-]+|\.[\w-]+|\[[^\]]+\]|:not\([^)]*\)|:[\w-]+)*)/gy;
    one = one.trim();
    while (token.lastIndex < one.length) {
      const m = token.exec(one);
      if (!m || !m[0]) throw new Error(`selector ${selector}`);
      if (m[1]) how = m[1];
      else if (m[2]) how = " ";
      else { steps.push([how, m[3]]); how = " "; }
    }
    return steps;
  });
}

function fitsSimple(el, simple, scope) {
  for (const m of simple.matchAll(/:not\(([^)]*)\)|\[([\w-]+)(?:(\^?=)["']?([^"'\]]*)["']?)?\]|#([\w-]+)|\.([\w-]+)|:([\w-]+)|([\w*-]+)/g)) {
    const [, not, attr, op, value, id, css, pseudo, tag] = m;
    let good;
    if (not !== undefined) good = !el.matches(not);
    else if (attr) good = el.attrs.has(attr) && (!op || (op === "=" ? el.attrs.get(attr) === value : el.attrs.get(attr).startsWith(value)));
    else if (id) good = el.id === id;
    else if (css) good = el.classList.contains(css);
    else if (pseudo === "scope") good = el === scope;
    else if (pseudo === "disabled") good = el.disabled;
    else if (pseudo === "last-child") good = el.parentElement?.lastElementChild === el;
    else if (pseudo) throw new Error(`selector :${pseudo}`);
    else good = tag === "*" || el.localName === tag;
    if (!good) return false;
  }
  return true;
}

function fits_(el, steps, scope, i = steps.length - 1) {
  if (!fitsSimple(el, steps[i][1], scope)) return false;
  if (!i) return true;
  const [how] = steps[i];
  if (how === ">") return Boolean(el.parentElement) && fits_(el.parentElement, steps, scope, i - 1);
  if (how === "+") return Boolean(el.previousElementSibling) && fits_(el.previousElementSibling, steps, scope, i - 1);
  for (let up = el.parentElement; up; up = up.parentElement) if (fits_(up, steps, scope, i - 1)) return true;
  return false;
}

// --- elements ---------------------------------------------------------------------

const FIELDS = new Set(["input", "select", "textarea", "button"]);

class Element extends Target {
  constructor(name) {
    super();
    this.localName = name;
    this.attrs = new Map();
    this.childNodes = [];
    this.parentElement = null;
    Object.assign(this, { typed: null, ticked: null, invalid: false, returnValue: "", scrollTop: 0, scrollHeight: 0,
      clientHeight: 0, clientWidth: 1000, offsetWidth: 0, offsetHeight: 0, offsetTop: 0, caret: 0, caretEnd: 0 });
    this.style = { setProperty() {}, removeProperty() {} };
    this.dataset = new Proxy({}, {
      get: (_, key) => this.attrs.get(`data-${dashed(String(key))}`),
      set: (_, key, value) => { this.attrs.set(`data-${dashed(key)}`, String(value)); return true; },
      has: (_, key) => this.attrs.has(`data-${dashed(String(key))}`),
      deleteProperty: (_, key) => { this.attrs.delete(`data-${dashed(key)}`); return true; },
    });
    const names = () => (this.attrs.get("class") || "").split(/\s+/).filter(Boolean);
    this.classList = {
      contains: (css) => names().includes(css),
      add: (...css) => this.attrs.set("class", [...new Set([...names(), ...css])].join(" ")),
      remove: (...css) => this.attrs.set("class", names().filter((c) => !css.includes(c)).join(" ")),
      toggle: (css, on = !names().includes(css)) => { this.classList[on ? "add" : "remove"](css); return on; },
    };
  }
  get tagName() { return this.localName.toUpperCase(); }
  getAttribute(name) { return this.attrs.get(name) ?? null; }
  setAttribute(name, value) { this.attrs.set(name, String(value)); }
  removeAttribute(name) { this.attrs.delete(name); }
  hasAttribute(name) { return this.attrs.has(name); }

  // the tree
  get children() { return this.childNodes.filter((n) => n instanceof Element); }
  get firstElementChild() { return this.children[0] || null; }
  get lastElementChild() { return this.children.at(-1) || null; }
  beside(step) { const all = this.parentElement?.children || []; return all[all.indexOf(this) + step] || null; }
  get nextElementSibling() { return this.beside(1); }
  get previousElementSibling() { return this.beside(-1); }
  get isConnected() { return this === document.documentElement || Boolean(this.parentElement?.isConnected); }
  contains(el) { for (; el; el = el.parentElement) if (el === this) return true; return false; }
  remove() {
    if (this.contains(document.activeElement)) document.activeElement = document.body;
    const siblings = this.parentElement?.childNodes;
    if (siblings) siblings.splice(siblings.indexOf(this), 1);
    this.parentElement = null;
  }
  put(at, nodes) {
    nodes = nodes.map((n) => (typeof n === "object" ? n : new Text(String(n))));
    const next = this.childNodes[at];
    for (const n of nodes) if (n instanceof Element) n.remove();
    this.childNodes.splice(next ? this.childNodes.indexOf(next) : this.childNodes.length, 0, ...nodes);
    for (const n of nodes) n.parentElement = this;
  }
  append(...nodes) { this.put(this.childNodes.length, nodes); }
  insertBefore(node, next) { this.put(next ? this.childNodes.indexOf(next) : this.childNodes.length, [node]); }
  before(...nodes) { this.parentElement.put(this.parentElement.childNodes.indexOf(this), nodes); }
  replaceWith(...nodes) { this.before(...nodes); this.remove(); }
  replaceChildren(...nodes) {
    for (const el of this.children) el.remove();
    this.childNodes = [];
    this.append(...nodes);
  }
  get textContent() { return this.childNodes.map((n) => n.textContent).join(""); }
  set textContent(text) { this.replaceChildren(...(text === "" ? [] : [String(text)])); }
  set innerHTML(html) { this.replaceChildren(); this.typed = null; parseInto(this, html); }
  insertAdjacentHTML(where, html) {
    const box = new Element("div");
    parseInto(box, html);
    this.put(where === "afterbegin" ? 0 : this.childNodes.length, [...box.childNodes]);
  }

  cloneNode() {
    const copy = make(this.localName);
    for (const [name, value] of this.attrs) copy.attrs.set(name, value);
    copy.append(...this.childNodes.map((n) => (n instanceof Element ? n.cloneNode() : new Text(n.text))));
    return copy;
  }

  // searching
  matches(selector) { return parseSelector(selector).some((steps) => fits_(this, steps, this)); }
  closest(selector) { for (let el = this; el; el = el.parentElement) if (el.matches(selector)) return el; return null; }
  get below() { return this.children.flatMap((el) => [el, ...el.below]); }
  querySelectorAll(selector) {
    const all = parseSelector(selector);
    return this.below.filter((el) => all.some((steps) => fits_(el, steps, this)));
  }
  querySelector(selector) { return this.querySelectorAll(selector)[0] || null; }

  // fields and forms
  get type() { return this.attrs.get("type") || (this.localName === "input" ? "text" : this.localName); }
  set type(value) { this.attrs.set("type", value); }
  get options() { return this.localName === "select" ? this.querySelectorAll("option") : undefined; }
  get selected() { return this.closest("select").selectedOptions[0] === this; }
  get defaultSelected() { return this.attrs.has("selected"); }
  get selectedOptions() {
    const { options } = this;
    const now = this.typed === null ? options.findLast((o) => o.defaultSelected) || options[0] : options.find((o) => o.value === this.typed);
    return now ? [now] : [];
  }
  get defaultValue() { return this.localName === "textarea" ? this.textContent : this.attrs.get("value") ?? ""; }
  set defaultValue(value) { if (this.localName === "textarea") this.textContent = value; else this.attrs.set("value", value); }
  get value() {
    if (this.localName === "option") return this.attrs.get("value") ?? this.textContent;
    if (this.localName === "select") return this.selectedOptions[0]?.value ?? "";
    return this.typed ?? this.defaultValue;
  }
  set value(value) {
    if (this.value !== String(value)) this.caret = this.caretEnd = String(value).length;
    this.typed = String(value);
    this.invalid = false;
  }
  get selectionStart() { return ["text", "textarea"].includes(this.type) ? this.caret : null; }
  get selectionEnd() { return ["text", "textarea"].includes(this.type) ? this.caretEnd : null; }
  setSelectionRange(from, to) { this.caret = from; this.caretEnd = to; }
  select() {}
  get defaultChecked() { return this.attrs.has("checked"); }
  get checked() { return this.ticked ?? this.defaultChecked; }
  set checked(on) { this.ticked = on; }
  get validity() { return { badInput: this.invalid }; }
  get form() { return this.closest("form"); }
  get labels() { const label = this.closest("label"); return label ? [label] : []; }
  get elements() { return this.below.filter((el) => FIELDS.has(el.localName)); }
  reportValidity() { return !this.elements.some((el) => el.invalid); }
  reset() { for (const el of this.elements) { el.typed = null; el.ticked = null; } }

  // the focus, dialogs and what has no meaning here
  focus() { if (this.isConnected) document.activeElement = this; }
  blur() { if (document.activeElement === this) document.activeElement = document.body; }
  click() { return this.disabled || this.dispatchEvent(new Event("click", { bubbles: true })); }
  showModal() { this.open = true; }
  close(value) { if (value !== undefined) this.returnValue = value; this.open = false; this.dispatchEvent(new Event("close")); }
  getBoundingClientRect() { return { left: 0, right: 0, top: 0, bottom: 0, width: 0, height: 0 }; }
  // None for what is not drawn, as in a browser; the style sheets are not read.
  getClientRects() { return this.isConnected && !this.closest("[hidden]") ? [this.getBoundingClientRect()] : []; }
  getAnimations() { return []; }
  scrollIntoView() {}
  showPopover() { this.shown = true; }
  hidePopover() { this.shown = false; }
  scrollTo() {}
}

for (const name of ["id", "name", "title", "placeholder", "htmlFor", "className"]) {
  const attr = { htmlFor: "for", className: "class" }[name] || name;
  Object.defineProperty(Element.prototype, name, { get() { return this.attrs.get(attr) || ""; }, set(value) { this.attrs.set(attr, String(value)); } });
}
for (const name of ["hidden", "disabled", "open"]) {
  Object.defineProperty(Element.prototype, name, { get() { return this.attrs.has(name); }, set(on) { if (on) this.attrs.set(name, ""); else this.attrs.delete(name); } });
}
// form.title is the field with that name, also where an element has a property of the name.
const fieldOf = (nodes, name) => {
  for (const el of nodes) {
    if (el instanceof Text) continue;
    if (FIELDS.has(el.localName) && el.attrs.get("name") === name) return el;
    const found = fieldOf(el.childNodes, name);
    if (found) return found;
  }
  return null;
};
const formPrototype = new Proxy(Object.create(Element.prototype), {
  get(target, key, form) {
    return (typeof key === "string" && fieldOf(form.childNodes || [], key)) || Reflect.get(target, key, form);
  },
});

function make(name) {
  const el = new Element(name);
  if (name === "form") Object.setPrototypeOf(el, formPrototype);
  return el;
}

function parseInto(root, html) {
  const token = /<!--[\s\S]*?-->|<!doctype[^>]*>|<\/([\w-]+)\s*>|<([\w-]+)((?:\s+[\w:-]+(?:="[^"]*"|='[^']*')?)*)\s*(\/?)>|[^<]+|</gi;
  let at = root;
  let m;
  while ((m = token.exec(html))) {
    const [all, end, tag, attrs, closed] = m;
    if (end) {
      let up = at;
      while (up !== root && up.localName !== end.toLowerCase()) up = up.parentElement;
      if (up !== root) at = up.parentElement;
    } else if (tag) {
      const el = make(tag.toLowerCase());
      for (const [, name, , a, b] of attrs.matchAll(/([\w:-]+)(="([^"]*)"|='([^']*)')?/g)) el.attrs.set(name, decoded(a ?? b ?? ""));
      at.childNodes.push(el);
      el.parentElement = at;
      if (["script", "style", "textarea", "title"].includes(el.localName) && !closed) {
        const to = html.toLowerCase().indexOf(`</${el.localName}`, token.lastIndex);
        // The first line break in a textarea is not a part of its text.
        const text = html.slice(token.lastIndex, to).replace(el.localName === "textarea" ? /^\n/ : /^(?!)/, "");
        if (text) el.append(decoded(text));
        token.lastIndex = html.indexOf(">", to) + 1;
      } else if (!closed && !VOID.has(el.localName)) at = el;
    } else if (!all.startsWith("<!")) {
      at.childNodes.push(Object.assign(new Text(decoded(all)), { parentElement: at }));
    }
  }
}

// --- the page and its window ----------------------------------------------------------

class Document extends Target {
  constructor() { super(); this.visibilityState = "visible"; this.title = ""; }
  createElement(name) {
    const el = make(name);
    if (name === "template") el.content = el;
    return el;
  }
  get body() { return this.documentElement.querySelector("body"); }
  querySelector(selector) { return this.querySelectorAll(selector)[0] || null; }
  querySelectorAll(selector) { return this.documentElement.querySelectorAll(selector); }
}

globalThis.document = new Document();
globalThis.Event = Event;
globalThis.HTMLSelectElement = Element;
globalThis.CSS = { escape: (text) => text };
globalThis.matchMedia = () => ({ matches: false, addEventListener() {} });
globalThis.localStorage = { getItem: () => null, setItem() {}, removeItem() {} };
globalThis.getComputedStyle = () => ({ getPropertyValue: () => "" });
globalThis.MutationObserver = globalThis.ResizeObserver = class { observe() {} disconnect() {} };
globalThis.EventSource = class { addEventListener() {} };
globalThis.setInterval = () => 0;
globalThis.innerWidth = 1400;
globalThis.innerHeight = 900;
globalThis.visualViewport = Object.assign(new Target(), { offsetTop: 0, height: 900 });
const windowTarget = new Target();
globalThis.addEventListener = (...args) => windowTarget.addEventListener(...args);
// Closing or reloading the page: true when the browser would ask first.
globalThis.leavingAsks = () => {
  const event = new Event("beforeunload");
  for (const { run } of windowTarget.listeners.beforeunload || []) run(event);
  return event.defaultPrevented;
};
globalThis.location = { hash: "" };
globalThis.history = {
  state: null,
  replaceState(state, _, address) { this.state = state; location.hash = address; },
  pushState(state, _, address) { this.state = state; location.hash = address; },
  back() {},
};

globalThis.openPage = (html) => {
  const box = new Element("div");
  parseInto(box, html);
  const root = box.querySelector("html");
  box.childNodes = [];
  root.parentElement = null;
  document.documentElement = root;
  document.activeElement = document.body;
};
})();
