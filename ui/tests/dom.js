// The few parts of the DOM these screens use. innerHTML is kept as a string, never parsed.
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

/** The real I18n, t and tn of a window, in one language. */
function words(language = 'en') {
  const source = fs.readFileSync(path.join(__dirname, '../src/js/i18n.js'), 'utf8');
  return vm.runInNewContext(`${source}\n({ I18n, t, tn })`, { Intl, Date,
    window: { OMNI_LOCALES: { fr: require('../src/js/locales/fr.js') }, omni: { getAppearance: () => ({ language }) } },
    document: {} });
}

class Element {
  constructor(tag = 'div') {
    this.tag = tag;
    this.children = [];
    this.own = '';
    this.html = '';
    this.value = '';
    this.hidden = false;
    this.dataset = {};
    this.attributes = {};
    this.listeners = {};
    this.classes = new Set();
    this.style = { setProperty(name, value) { this[name] = value; } };
    const classes = this.classes;
    this.classList = {
      add: name => classes.add(name),
      remove: name => classes.delete(name),
      contains: name => classes.has(name),
      toggle: (name, on) => (on ? classes.add(name) : classes.delete(name)),
    };
  }
  set className(value) { this.classes.clear(); value.split(' ').filter(Boolean).forEach(name => this.classes.add(name)); }
  get className() { return [...this.classes].join(' '); }
  set textContent(value) { this.own = String(value); this.children = []; }
  get textContent() { return this.own + this.children.map(child => child.textContent).join(''); }
  set innerHTML(value) { this.html = value; this.children = []; }
  get innerHTML() { return this.html; }
  append(...children) { this.children.push(...children); }
  prepend(...children) { this.children.unshift(...children); }
  replaceChildren(...children) { this.own = ''; this.children = children; }
  setAttribute(name, value) { this.attributes[name] = value; }
  removeAttribute(name) { delete this.attributes[name]; delete this[name]; }
  toDataURL() { return 'data:image/jpeg;base64,TESTIMAGE'; }
  addEventListener(name, listener) { (this.listeners[name] ||= []).push(listener); }
  dispatch(name, event = {}) { (this.listeners[name] || []).forEach(listener => listener({ preventDefault() {}, ...event })); }
  querySelectorAll() { return []; }
  querySelector() { return null; }
  getBoundingClientRect() { return { left: 0, top: 0, width: 1000, height: 60 }; }
  get clientWidth() { return 740; }
  get clientHeight() { return 330; }
  scrollTo() {}
  scrollIntoView() {}
  focus() {}
  click() { this.dispatch('click'); }
  remove() {}
  setPointerCapture() {}
  decode() { return Promise.resolve(); }
  getContext() {
    this.drawn = [];
    return { setTransform() {}, fillRect() {}, save() {}, restore() {}, beginPath() {}, rect() {}, clip() {}, drawImage() {},
      measureText: text => ({ width: text.length * 7 }), fillText: text => this.drawn.push(text) };
  }
}

/** Runs one UI module with every element id answered on demand. */
function load(file, name, globals = {}) {
  const elements = {};
  const frames = [];
  const document = {
    createElement: tag => new Element(tag),
    createTextNode: text => Object.assign(new Element('#text'), { own: text }),
    getElementById: id => (elements[id] ||= new Element()),
    querySelectorAll: () => [],
    querySelector: () => null,
    addEventListener() {},
  };
  const context = {
    document, Date, performance, setTimeout, clearTimeout, console, Image: Element,
    createImageBitmap: async () => ({ width: 240, height: 135, close() {} }),
    localStorage: { getItem: () => null, setItem() {}, removeItem() {} },
    requestAnimationFrame: callback => frames.push(callback),
    cancelAnimationFrame() {},
    matchMedia: () => ({ matches: false }),
    addEventListener() {},
    getComputedStyle: () => ({ getPropertyValue: () => '#000' }),
    ...globals,
  };
  context.window = context;
  Object.assign(context, words());
  const source = fs.readFileSync(path.join(__dirname, '../src/js', file), 'utf8');
  return {
    module: vm.runInNewContext(`${source}\n${name}`, context),
    $: document.getElementById,
    /** Runs the frames asked so far, at a given time. */
    frame(now) { const due = frames.splice(0); due.forEach(callback => callback(now)); return due.length; },
  };
}

module.exports = { Element, load, words };
