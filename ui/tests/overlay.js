const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const { Element, words } = require('./dom');

const source = name => fs.readFileSync(path.join(__dirname, '../src/js', name), 'utf8');

function open(language = 'en') {
  const nodes = {}, listeners = [], done = [], timers = [], events = {};
  const node = id => (nodes[id] ||= new Element());
  for (const id of ['detail-panel']) node(id).style.display = 'none';
  node('detail-confirm').hidden = true;
  const module = undefined, nothing = new Proxy({}, { get: () => () => {} });
  const context = vm.createContext({ ...words(language), console, performance, JSON, Date, URL, setInterval() {}, clearTimeout() {}, setTimeout: (run, ms) => timers.push({ run, ms }), Event,
    requestAnimationFrame() {}, localStorage: { getItem: () => null, setItem() {}, removeItem() {} },
    document: { getElementById: node, createElement: tag => new Element(tag),
      createTextNode: text => Object.assign(new Element('#text'), { own: text }), querySelectorAll: () => [], querySelector: () => null,
      addEventListener: (name, run, first) => listeners.push({ name, run, first }) },
    window: { addEventListener() {}, omni: { on: (name, run) => { events[name] = run; }, hideOverlay: () => done.push('closed') } },
    API: { getStatus: async () => null, getCapture: () => new Promise(() => {}), recordView() {},
      getAround: async () => null }, Timeline: nothing, Resume: nothing,
    Onboarding: nothing });
  node('search-input').select = () => {};
  vm.runInContext(`${source('search.js')};${source('exports.js')};${source('saved-text.js')};${source('app.js')};this.One = Detail;this.Results = Search;`, context);
  listeners.filter(item => item.name === 'DOMContentLoaded').forEach(item => item.run());
  return { context, node, done, timers, events, page: name => listeners.filter(item => item.name === name).forEach(item => item.run()), key(key, modifiers = {}) {
    let stopped = false;
    const event = { key, ...modifiers, preventDefault() {}, stopImmediatePropagation() { stopped = true; } };
    for (const item of listeners.filter(({ name }) => name === 'keydown').sort((a, b) => Boolean(b.first) - Boolean(a.first))) if (!stopped) item.run(event);
    return stopped;
  } };
}

module.exports = { open, source };
