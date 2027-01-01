const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const { words } = require('./dom');
const path = require('node:path');

const source = fs.readFileSync(path.join(__dirname, '../src/js/settings-app.js'), 'utf8');

function element(extra = {}) {
  const handlers = {};
  return {
    value: '', checked: false, disabled: false, textContent: '',
    classList: { toggle() {} },
    addEventListener(name, handler) { handlers[name] = handler; },
    async fire(name) { await handlers[name]?.(); },
    ...extra,
  };
}

async function loadSettingsUi(apiUpdate) {
  const toggle = element({ dataset: { key: 'event_capture_enabled' } });
  const status = element();
  const sent = [];
  const api = {
    getSettings: async () => ({ event_capture_enabled: true, blacklisted_apps: [], blacklisted_urls: [] }),
    getStatus: async () => null,
    getPrivacyZones: async () => [],
    updateSettings: apiUpdate,
    request: async () => null,
  };
  const document = {
    querySelectorAll(selector) {
      return selector === 'input[type="checkbox"][data-key]' ? [toggle] : [];
    },
    querySelector() { return null; },
    getElementById(id) { return id === 'settings-save-status' ? status : null; },
    addEventListener() {},
  };
  vm.runInNewContext(source, {
    ...words(),
    document, API: api, window: { omni: { send: (...args) => sent.push(args), on() {} } },
    location: { hash: '' },
    alert() {}, confirm() { return false; },
  });
  await new Promise(resolve => setImmediate(resolve));
  return { toggle, status, sent };
}

test('a failed save restores the capture control', async () => {
  const ui = await loadSettingsUi(async () => null);
  assert.equal(ui.toggle.checked, true);
  ui.toggle.checked = false;
  await ui.toggle.fire('change');
  assert.equal(ui.toggle.checked, true);
  assert.equal(ui.toggle.disabled, false);
  assert.match(ui.status.textContent, /could not be saved/);
  assert.deepEqual(ui.sent, []);
});

test('the capture control reflects the persisted value', async () => {
  const ui = await loadSettingsUi(async () => ({ updated: true }));
  ui.toggle.checked = false;
  await ui.toggle.fire('change');
  assert.equal(ui.toggle.checked, false);
  assert.deepEqual(ui.sent, []);
});

test('lowering the storage limit below what is used asks first', async () => {
  const slider = element({ value: '10' });
  const saved = [];
  let agree = false, asked = 0;
  vm.runInNewContext(source, {
    ...words(),
    document: {
      querySelectorAll: () => [],
      querySelector: selector => (selector.includes('max_storage_gb') ? slider : null),
      getElementById: () => null, addEventListener() {},
    },
    API: {
      getSettings: async () => ({ max_storage_gb: 10, blacklisted_apps: [], blacklisted_urls: [] }),
      getStatus: async () => ({ storage_mb: 5000 }), getPrivacyZones: async () => [],
      updateSettings: async change => { saved.push(change.max_storage_gb); return { updated: true }; },
      request: async () => null,
    },
    window: { omni: { send() {}, on() {} } }, location: { hash: '' },
    alert() {}, confirm() { asked += 1; return agree; },
  });
  await new Promise(resolve => setImmediate(resolve));
  slider.value = '20'; await slider.fire('change');
  assert.deepEqual([saved, asked], [[20], 0]);
  slider.value = '2'; await slider.fire('change');
  assert.deepEqual([saved, asked, slider.value], [[20], 1, 20]);
  agree = true; slider.value = '2'; await slider.fire('change');
  assert.deepEqual([saved, asked], [[20, 2], 2]);
});
