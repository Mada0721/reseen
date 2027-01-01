/** Runs the real service worker against a small in-memory Chrome. */
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const ROOT = path.join(__dirname, '..');

function load(settings, granted = () => true, answer = { ok: true }, language = 'en-US', clock = Date) {
  const local = { apiToken: 'key', ...settings };
  const session = {};
  const scripts = new Map();
  const sent = [];
  const paths = [];
  const listeners = {};
  const event = name => ({ addListener: listener => { listeners[name] = listener; } });
  const area = store => ({
    get: async query => (typeof query === 'string'
      ? (query in store ? { [query]: structuredClone(store[query]) } : {})
      : { ...query, ...Object.fromEntries(Object.entries(store).filter(([key]) => key in query)) }),
    set: async values => { Object.assign(store, structuredClone(values)); },
  });
  const context = vm.createContext({
    URL, AbortSignal, console, structuredClone, Date: clock,
    fetch: async (url, options) => {
      sent.push(JSON.parse(options.body));
      paths.push(new URL(url).pathname);
      return { ok: true, status: 200, json: async () => answer };
    },
    chrome: {
      i18n: { getUILanguage: () => language },
      runtime: { id: 'self', getURL: name => 'chrome-extension://self/' + name,
        onInstalled: event('installed'), onStartup: event('startup'), onMessage: event('message') },
      permissions: { onAdded: event('added'), onRemoved: event('removed'),
        contains: async ({ origins }) => origins.every(granted) },
      storage: { local: area(local), session: area(session), onChanged: event('changed') },
      scripting: {
        getRegisteredContentScripts: async () => [...scripts.values()],
        registerContentScripts: async ([script]) => { scripts.set(script.id, script); },
        updateContentScripts: async ([script]) => { scripts.set(script.id, script); },
        unregisterContentScripts: async () => { scripts.clear(); },
      },
    },
  });
  context.importScripts = (...files) => files.forEach(file =>
    vm.runInContext(fs.readFileSync(path.join(ROOT, file), 'utf8'), context));
  context.importScripts('background.js');
  const message = (body, sender) => new Promise(resolve => {
    if (listeners.message(body, { id: 'self', ...sender }, resolve) !== true) resolve(undefined);
  });
  return { local, scripts, sent, paths, listeners, message };
}

module.exports = { load };
