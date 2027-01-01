const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const { Element, words } = require('./dom');

const all = node => [node, ...node.children.flatMap(all)];
const settle = () => new Promise(resolve => setImmediate(resolve));
const OFF = { capture_enabled: false, private_mode: false, total_captures: 0 };
const PAGE = { id: 7, app_name: 'chrome', window_title: 'Tarte aux abricots - Google Chrome', ocr_text: 'Une recette simple : abricots, sucre et patience infinie' };

function load({ saved = {}, settings = { retention_days: 30, auto_purge: true }, captures = [PAGE], accept = true } = {}) {
  const store = { 'reseen.onboarding': JSON.stringify(saved) };
  const nodes = { onboarding: new Element(), 'search-input': new Element(), 'search-state-empty': new Element() };
  nodes.onboarding.hidden = true;   // as in the page
  const calls = [], timers = [];
  const context = vm.createContext({
    ...words(), console,
    document: { getElementById: id => nodes[id] || null, createElement: tag => new Element(tag) },
    localStorage: { getItem: key => store[key] ?? null, setItem: (key, value) => { store[key] = value; } },
    setTimeout: run => timers.push(run), clearTimeout() {}, Event: class { constructor(type) { this.type = type; } },
    window: { omni: { openSettings: section => calls.push(section), lookBehind: () => calls.push('look'), openLanguageSettings: () => calls.push('windows settings') },
      addEventListener() {} },
    Search: { focus() {} }, Detail: { show: id => calls.push(`open ${id}`) },
    API: { getSettings: async () => settings, getCaptureThumbnailUrl: id => `thumb/${id}`,
      updateSettings: async change => { calls.push(change); return accept ? { updated: true } : null; },
      togglePrivateMode: async () => ({ private_mode: false }),
      request: async () => ({ captures }) },
  });
  nodes['search-input'].dispatchEvent = event => calls.push(`${event.type} ${nodes['search-input'].value}`);
  vm.runInContext(`${fs.readFileSync(path.join(__dirname, '../src/js/onboarding.js'), 'utf8')};this.api = Onboarding;`, context);
  const root = nodes.onboarding;
  const button = text => all(root).find(node => node.tag === 'button' && node.textContent === text);
  return { api: context.api, root, calls, timers, button,
    async click(text) { button(text).dispatch('click', { target: button(text) }); await settle(); },
    async update(status) { context.api.update(status); await settle(); } };
}

test('one click turns the capture on, and the first capture becomes the first search', async () => {
  const ui = load();
  await ui.update(OFF);
  assert.match(ui.root.textContent, /stays on this computer\. Captures are deleted after 30 days\. You can pause/);
  assert.equal(ui.calls.some(call => typeof call === 'object'), false);   // nothing before the click
  await ui.click('Remember my screen');
  assert.deepEqual(JSON.parse(JSON.stringify(ui.calls.filter(call => typeof call === 'object'))), [{ capture_enabled: true }]);
  assert.equal(ui.calls.at(-1), 'look');
  assert.match(ui.root.textContent, /looking at your screen/);
  await ui.update({ ...OFF, capture_enabled: true, total_captures: 1 });
  assert.match(ui.root.textContent, /Here is what Reseen just saw.*Tarte aux abricots/);
  await ui.click('Search “abricots”');
  assert.equal(ui.calls.at(-1), 'input abricots');
  ui.api.mark('searched');
  await ui.click('Prepare the configuration');
  assert.equal(ui.calls.at(-1), 'mcp');
  ui.api.mark('agent');
  assert.equal(ui.root.hidden, true);
});

test('the promise follows the real settings', async () => {
  for (const [settings, text] of [[{ retention_days: 7, auto_purge: true }, /after 7 days/], [{ retention_days: 1, auto_purge: true }, /after 1 day\./],
    [{ retention_days: 30, auto_purge: false }, /kept until you delete them/], [{ retention_days: 0, auto_purge: true }, /kept until you delete them/]]) {
    const ui = load({ settings });
    await ui.update(OFF);
    assert.match(ui.root.textContent, text);
  }
  const silent = load({ settings: null });
  await silent.update(OFF);
  assert.equal(silent.root.hidden, true);   // no promise it cannot keep
});

test('a refusal, private mode and a silent screen are explained', async () => {
  const refused = load({ accept: false });
  await refused.update(OFF);
  await refused.click('Remember my screen');
  assert.match(refused.root.textContent, /not remembered yet/);
  assert.ok(refused.button('Remember my screen'));
  assert.equal(refused.calls.includes('look'), false);

  const hidden = load();
  await hidden.update({ ...OFF, private_mode: true });
  await hidden.click('Remember my screen');
  assert.match(hidden.root.textContent, /Private mode is on/);
  await hidden.click('Turn off private mode');
  assert.match(hidden.root.textContent, /looking at your screen/);
  hidden.timers.at(-1)();
  assert.match(hidden.root.textContent, /Nothing captured yet.*this window stays in view/);
});

test('a capture without a word to search is shown without promising a result', async () => {
  const ui = load({ saved: { began: true }, captures: [{ id: 3, app_name: 'paint', window_title: '', ocr_text: '12 34' }] });
  await ui.update({ ...OFF, capture_enabled: true, total_captures: 1 });
  assert.match(ui.root.textContent, /no text to search/);
  assert.ok(ui.button('Search'));
});

test('someone who already has a memory is led to its return, and the welcome leaves the front', async () => {
  const ui = load();
  await ui.update(OFF);
  await ui.click('I already have a memory');
  assert.deepEqual(ui.calls.slice(-1), ['restore']);
  await ui.update({ ...OFF, capture_enabled: true });
  assert.equal(ui.button('I already have a memory'), undefined);   // only before anything is remembered
});

test('hiding the help is remembered, and an older memory never shows it', async () => {
  const ui = load();
  await ui.update(null);
  assert.equal(ui.root.hidden, true);
  await ui.update(OFF);
  await ui.click('Hide this help');
  assert.equal(ui.root.hidden, true);
  const old = load();
  await old.update({ ...OFF, capture_enabled: true, total_captures: 5000 });
  assert.ok(old.button('Prepare the configuration'));
});

test('a Windows that reads no text is explained, then the welcome goes on', async () => {
  const ui = load();
  await ui.update({ ...OFF, can_read: false });
  assert.match(ui.root.textContent, /cannot read the text of your screen/);
  await ui.click('Open the Windows settings');
  assert.equal(ui.calls.at(-1), 'windows settings');
  await ui.update({ ...OFF, can_read: true });
  assert.ok(ui.button('Remember my screen'));
});
