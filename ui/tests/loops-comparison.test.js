const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const { words, Element } = require('./dom');
const { authorizeApiRequest } = require('../ipc-policy');

function load(file, name, { answer = {}, language = 'en' } = {}) {
  const nodes = {}, copied = [], calls = [];
  const context = {
    ...words(language), Intl, Blob, URL,
    document: { getElementById: id => (nodes[id] ??= new Element()), addEventListener() {} },
    Search: { selection: () => ({ query: 'bike', results: [{ id: 5, timestamp: 1, url: 'https://shop.test/1' }] }) },
    navigator: { clipboard: { writeText: async text => copied.push(text) } },
    setTimeout() {}, clearTimeout() {},
    API: { request: async (...call) => { calls.push(call); return answer; } },
  };
  const module = vm.runInNewContext(`${fs.readFileSync(path.join(__dirname, `../src/js/${file}.js`), 'utf8')}\n${name}`, context);
  return { module, nodes, copied, calls };
}
const rows = [{ capture_id: 5, name: '=HYPERLINK("x") | a', site: 'shop.test', url: 'https://shop.test/1', seen: 1,
  price: { amount: 55.5, currency: 'EUR', text: '55,50 € only', capture_id: 9 }, rating: null }];

test('only an explicit export of search results reads page data or writes to the clipboard', async () => {
  const ui = load('exports', 'Exports', { answer: { rows } });
  ui.module.init();
  const menu = ui.nodes.exports;
  menu.open = true;
  menu.dispatch('toggle');
  assert.equal(ui.nodes['export-pages'].hidden, true);
  ui.nodes['view-search'].classList.add('active');
  menu.dispatch('toggle');
  assert.equal(ui.nodes['export-pages'].hidden, false);
  assert.deepEqual(ui.calls, []);
  assert.deepEqual(ui.copied, []);
  await ui.nodes['export-pages'].listeners.click[0]();
  assert.equal(menu.open, false);
  assert.deepEqual(JSON.parse(JSON.stringify(ui.calls)), [['POST', '/api/comparison', { capture_ids: [5] }]]);
  assert.equal(ui.copied[0], ui.module.markdown(rows));
  await ui.nodes['export-search'].listeners.click[0]();
  assert.ok(ui.copied[1].includes('https://shop.test/1'));
  assert.equal(ui.nodes['export-status'].textContent, 'Copied');
});

test('exports keep the link and never hand a formula to a spreadsheet', () => {
  const english = load('exports', 'Exports').module;
  assert.equal(english.csv(rows).split('\r\n')[1].startsWith(`"'=HYPERLINK(""x"") | a","shop.test","€55.50",""`), true);
  assert.match(english.csv(rows), /"https:\/\/shop\.test\/1"$/);
  assert.match(english.markdown(rows), /\\\| a \| shop\.test/);
  assert.match(load('exports', 'Exports', { language: 'fr' }).module.csv(rows), /^"Page";"Site"/);
});

test('the control screen tells gaps, exclusions and limits', () => {
  const context = { ...words(), document: { getElementById: id => (context.nodes[id] ??= new Element()), createElement: tag => new Element(tag), querySelector: () => null }, nodes: {}, API: {}, showSection() {} };
  const overview = vm.runInNewContext(`${fs.readFileSync(path.join(__dirname, '../src/js/settings-overview.js'), 'utf8')}\nOverview`, context);
  overview.render({ capturing: false, private_mode: true, captures: 2, first: 0, last: 7200, gaps: [{ from: 0, to: 7200 }], apps: [{ name: 'chrome', captures: 2 }],
    excluded_apps: 1, excluded_sites: 3, storage_mb: 11, limit_gb: 10, retention_days: 0, oldest: 0 });
  const text = context.nodes['overview-body'].textContent;
  for (const part of [/private mode is on/, /2 captures today/, /Chrome \(2\)/, / – /, /1 blocked app, 3 words/, /11 MB of 10 GB/, /No time limit/]) assert.match(text, part);
});

test('only the window that needs them can call the new routes', () => {
  assert.equal(authorizeApiRequest('overlay', 'GET', '/api/loops'), false);
  assert.ok(authorizeApiRequest('overlay', 'POST', '/api/comparison'));
  assert.ok(authorizeApiRequest('settings', 'GET', '/api/coverage'));
  for (const surface of ['bar', 'pill', 'settings']) assert.equal(authorizeApiRequest(surface, 'GET', '/api/loops'), false);
});
