const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const { words } = require('./dom');

const SOURCE = fs.readFileSync(path.join(__dirname, '../src/js/bar.js'), 'utf8');

class Element {
  constructor() {
    this.children = []; this.text = ''; this.className = ''; this.listeners = {}; this.attributes = {};
    this.hidden = false; this.value = ''; this.classList = { add() {}, remove() {}, toggle() {} };
  }
  set innerHTML(_) { throw new Error('Captured text reached HTML parsing'); }
  set textContent(value) { this.children = []; this.text = String(value); }
  get textContent() { return this.text + this.children.map(child => child.textContent ?? child).join(''); }
  append(...children) { this.children.push(...children); }
  prepend(...children) { this.children.unshift(...children); }
  replaceChildren(...children) { this.text = ''; this.children = children; }
  setAttribute(name, value) { this.attributes[name] = value; }
  addEventListener(name, run) { this.listeners[name] = run; }
  focus() {} select() {} scrollIntoView() {} remove() {}
  getBoundingClientRect() { return { height: 72 }; }
}

const walk = node => [node, ...(node.children || []).flatMap(walk)];
const tick = () => new Promise(resolve => setImmediate(resolve));
const capsule = (id, title = 'Preview ' + id) => ({ ok: true, data: { markdown: 'MD', json: '{}',
  items: [{ id, title, timestamp: 1767000000, app_name: 'Chrome', url: '', excerpt: 'Excerpt' }] } });

function load({ api, writeText = async () => {}, language = 'en' }) {
  const elements = {};
  const root = new Element();
  // Elements created later with an id are found through the tree, as in a page.
  const byId = id => {
    if (id === 'bar-feedback' || id === 'bar-access') {
      return walk(elements['bar-capsule'] || root).find(node => node.id === id) || null;
    }
    return (elements[id] ??= new Element());
  };
  byId('bar-capsule').hidden = true;
  const sent = [];
  const listeners = {};
  const bar = vm.runInNewContext(`${SOURCE};Bar`, {
    ...words(language),
    document: { getElementById: byId, createElement: () => new Element(),
      addEventListener: (name, run) => { listeners[name] = run; } },
    window: { omni: { api, on: (name, run) => { listeners[name] = run; }, send: (...args) => sent.push(args),
      listAgents: async () => [{ id: 'cursor', name: 'Cursor', installed: true }, { id: 'other', name: '' }],
      agentConfiguration: async (id, token) => `${id} ${token}` } },
    navigator: { clipboard: { writeText } },
    ResizeObserver: class { observe() {} },
  });
  return { bar, byId, sent, share: id => listeners['share-capture'](id),
    key: key => listeners.keydown({ key, preventDefault() {} }),
    click(text) {
      const node = [...walk(byId('bar-capsule')), ...walk(byId('bar-message'))].find(item => item.text === text && item.listeners.click);
      assert.ok(node, `no button “${text}”`);
      node.listeners.click();
    } };
}

test('sharing requests exactly one preview with no search, history, key or clipboard side effects', async () => {
  const calls = [], writes = [];
  const ui = load({ writeText: async text => writes.push(text), api: async (...args) => { calls.push(args); return capsule(2); } });
  for (const id of [0, -1, 1.5, '2', undefined, [1, 2]]) await ui.share(id);
  assert.deepEqual(calls, []);
  await ui.share(2);
  assert.deepEqual(JSON.parse(JSON.stringify(calls)), [['POST', '/api/capsules', { capture_ids: [2] }]]);
  assert.deepEqual(writes, []);
  ui.click('Copy as JSON'); await tick();
  ui.click('Copy as Markdown'); await tick();
  assert.deepEqual(writes, ['{}', 'MD']);
  assert.doesNotMatch(SOURCE, /localStorage|\/api\/search|\/api\/visual|\/api\/recall|openUrl/);
});

test('the preview treats captured markup as untrusted text', async () => {
  const payload = '<img src=x onerror=alert(1)>';
  const ui = load({ api: async () => capsule(1, payload) });
  await ui.share(1);
  assert.ok(ui.byId('bar-capsule').textContent.includes(payload));
  assert.doesNotMatch(SOURCE, /innerHTML|insertAdjacentHTML|outerHTML|document\.write/);
});

test('a late response cannot replace a selection or reopen a hidden preview', async () => {
  const pending = {};
  const ui = load({ api: (_, __, body) => new Promise(resolve => { pending[body.capture_ids[0]] = resolve; }) });
  const first = ui.share(1);
  const second = ui.share(2);
  pending[2](capsule(2)); await second;
  pending[1](capsule(1)); await first;
  const panel = ui.byId('bar-capsule');
  assert.match(panel.textContent, /Preview 2/);
  assert.doesNotMatch(panel.textContent, /Preview 1/);
  ui.key('Escape');
  assert.deepEqual(ui.sent, [['hide-bar']]);
  assert.equal(panel.textContent, '');
  const third = ui.share(3);
  await ui.share(0);
  pending[3](capsule(3)); await third;
  assert.equal(panel.hidden, true);
  assert.equal(panel.textContent, '');
});

test('private, deleted, unexpected and multiple captures are never shown', async () => {
  for (const items of [[], capsule(5).data.items, [...capsule(4).data.items, ...capsule(5).data.items]]) {
    const ui = load({ api: async () => ({ ok: true, data: { items } }) });
    await ui.share(4);
    assert.equal(ui.byId('bar-capsule').hidden, true);
    assert.match(ui.byId('bar-message').textContent, /private or have been deleted/);
  }
});

test('a failed preview can be retried without another search', async () => {
  let calls = 0;
  const ui = load({ api: async () => ++calls > 1 ? capsule(4) : { ok: false } });
  await ui.share(4);
  assert.match(ui.byId('bar-message').textContent, /Try again/);
  ui.click('Try again'); await tick();
  assert.match(ui.byId('bar-capsule').textContent, /Preview 4/);
});

async function withCapsule(writeText, revokeOk = true) {
  const calls = [];
  const ui = load({ writeText, api: async (method, url, body) => {
    calls.push([method, url, body]);
    if (url === '/api/capsules') return capsule(4);
    if (method === 'DELETE') return { ok: revokeOk, status: revokeOk ? 200 : 500 };
    return { ok: true, data: { id: 9, token: 'oma_key', source_ids: [4], expires_at: Date.now() / 1000 + 3600 } };
  } });
  await ui.share(4);
  return { ui, calls };
}

test('temporary access copies its configuration, defaults to one hour and can be revoked at once', async () => {
  const copied = [];
  const { ui, calls } = await withCapsule(async text => { copied.push(text); });
  ui.click('Create access'); await tick();
  const [, , body] = calls.find(([, url]) => url === '/api/capsules/handoff');
  assert.deepEqual([[...body.capture_ids], body.seconds], [[4], 3600]);
  assert.match(copied[0], /^(cursor|other) oma_key$/);
  assert.ok(!ui.byId('bar-capsule').textContent.includes('oma_key'));
  ui.click('Cut access'); await tick();
  assert.deepEqual(calls.at(-1).slice(0, 2), ['DELETE', '/api/capsules/handoff/9']);
  assert.equal(ui.bar.state().grants.length, 0);
});

test('a failed copy revokes the access, or keeps it visible when revocation fails', async () => {
  const fail = async () => { throw new Error('denied'); };
  const first = await withCapsule(fail);
  first.ui.click('Create access'); await tick();
  assert.equal(first.calls.at(-1)[0], 'DELETE');
  assert.equal(first.ui.bar.state().grants.length, 0);
  const second = await withCapsule(fail, false);
  second.ui.click('Create access'); await tick();
  assert.equal(second.ui.bar.state().grants.length, 1);
});

test('a key received after close or for an unexpected source is revoked before clipboard access', async () => {
  for (const hide of [true, false]) {
    const revoked = [], writes = [];
    let finish;
    const ui = load({ api: async (method, path) => {
      if (path === '/api/capsules') return capsule(4);
      if (method === 'DELETE') { revoked.push(path); return { ok: true }; }
      return new Promise(resolve => { finish = resolve; });
    }, writeText: async value => writes.push(value) });
    await ui.share(4);
    ui.click('Create access');
    if (hide) await ui.share(0);
    finish({ ok: true, data: { token: 'secret', source_ids: hide ? [4] : [5], id: 8 } });
    await tick();
    assert.deepEqual(writes, []);
    assert.deepEqual(revoked, ['/api/capsules/handoff/8']);
  }
});
