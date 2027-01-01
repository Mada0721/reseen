const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const { load } = require('./worker.js');
const policy = require('../capture-policy.js');

const on = { captureMode: 'allow', allowlist: ['youtube.com', 'x.com'], glimpses: true };
const youtube = 'https://www.youtube.com/watch?v=ABCDEFGHIJK';
const target = 'https://www.youtube.com/watch?v=12345678901';
const from = url => ({ url, tab: { id: 1, active: true }, frameId: 0 });

// Drive real observer callbacks, content script and service worker with a synthetic virtual feed.
async function replay(url, href, words, deliver, language = 'en-US') {
  const locale = vm.createContext({ navigator: { language } });
  vm.runInContext(fs.readFileSync(path.join(__dirname, '../i18n.js'), 'utf8'), locale);
  let now = 1767100000000;
  const worker = load(on, () => true, undefined, language, { now: () => now });
  let changed, observe;
  const node = {
    href, isConnected: true, innerText: words,
    contains: elem => elem === node, closest: () => node,
    getBoundingClientRect: () => ({ top: 10, bottom: 60, left: 10, right: 210, width: 200, height: 50 }),
    querySelector: query => query === 'time' ? { closest: () => node } : node,
  };
  const document = {
    documentElement: { nodeType: 1, matches: () => false, querySelectorAll: () => [node] },
    visibilityState: 'visible', hasFocus: () => true, elementFromPoint: () => node,
  };
  const pending = [];
  let step;
  const context = vm.createContext({
    URL, Date: { now: () => now }, location: new URL(url), document, innerWidth: 800, innerHeight: 600,
    OmniText: locale.OmniText, OmniPolicy: policy, OmniExtract: { hasSecretField: () => false },
    chrome: { extension: { inIncognitoContext: false },
      storage: { local: { get: async () => worker.local }, onChanged: { addListener(fn) { changed = fn; } } },
      runtime: { sendMessage: message => {
        const send = () => worker.message(message, from(url));
        const reply = deliver ? deliver(message, send) : send();
        pending.push(reply.catch(() => {}));
        return reply;
      } } },
    IntersectionObserver: class {
      constructor(notify) { this.notify = notify; observe = item => this.observe(item); }
      disconnect() {}
      observe(item) { this.notify([{ target: item, isIntersecting: true }]); }
    },
    MutationObserver: class { observe() {} disconnect() {} },
    clearInterval() {}, setInterval(run) { step = run; },
  });
  vm.runInContext(fs.readFileSync(path.join(__dirname, '../glimpses.js'), 'utf8'), context);
  context.OmniGlimpses.start();
  await new Promise(resolve => setImmediate(resolve));
  return { node, document, worker, context, changed, step, observe, async sample(ms = 250) {
    now += ms;
    step();
    // A picture is read before its item is sent.
    for (let i = 0; i < 2; i++) {
      await new Promise(resolve => setImmediate(resolve));
      await Promise.all(pending.splice(0));
    }
    await new Promise(resolve => setImmediate(resolve));
  } };
}

module.exports = { replay, on, target, youtube, from, policy, load };
