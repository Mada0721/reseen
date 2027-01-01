const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const { words } = require('./dom');

const SOURCE = fs.readFileSync(path.join(__dirname, '../src/js/settings-visual.js'), 'utf8');
const tick = () => new Promise(resolve => setImmediate(resolve));
const MB = 1024 * 1024;

function load(server) {
  const nodes = {};
  const node = id => (nodes[id] ??= { addEventListener(name, run) { this[name] = run; } });
  const calls = [];
  vm.runInNewContext(SOURCE, {
    ...words(),
    document: { getElementById: node }, setTimeout: () => 1, clearTimeout() {},
    API: {
      async request(method, url, body) {
        calls.push([method, url, body?.action]);
        if (body?.action === 'download') server.model.download.state = 'downloading';
        return server;
      },
      async updateSettings(change) { calls.push(['PATCH', change.visual_search_enabled]); server.enabled = change.visual_search_enabled; return {}; },
    },
  });
  return { nodes, calls };
}

const server = (extra = {}) => ({ enabled: false, message: 'Prête.', indexed: 0, pending: 0,
  model: { ready: false, download: { state: 'idle', downloaded_bytes: 0, total_bytes: 412 * MB, error: null } }, ...extra });

test('the model is downloaded only after a click, and its size is stated first', async () => {
  const ui = load(server());
  await tick();
  assert.deepEqual(ui.calls, [['GET', '/api/visual/status', undefined]]);
  assert.match(ui.nodes['visual-status'].textContent, /412 MB/);
  await ui.nodes['btn-visual'].click(); await tick();
  assert.ok(ui.calls.some(call => call[1] === '/api/visual/model' && call[2] === 'download'));
  assert.equal(ui.nodes['btn-visual'].textContent, 'Cancel');
  assert.equal(ui.nodes['visual-progress'].hidden, false);
});

test('an installed model is enabled and disabled without any download', async () => {
  const ui = load(server({ model: { ready: true, download: { state: 'idle' } }, indexed: 2 }));
  await tick();
  assert.equal(ui.nodes['btn-visual'].textContent, 'Turn on');
  await ui.nodes['btn-visual'].click(); await tick();
  assert.match(ui.nodes['visual-status'].textContent, /2 pictures ready/);
  await ui.nodes['btn-visual'].click(); await tick();
  assert.equal(ui.nodes['btn-visual'].textContent, 'Turn on');
  assert.equal(ui.calls.some(call => call[1] === '/api/visual/model'), false);
});
