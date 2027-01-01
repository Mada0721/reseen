const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { open, source } = require('./overlay');

test('Escape goes back one step at a time, and never closes the window', () => {
  const ui = open();
  ui.context.One.show(4);
  assert.equal(ui.key('Escape'), true);
  assert.deepEqual([ui.node('detail-panel').style.display, ui.done.length], ['none', 0]);
  ui.key('Escape');
  assert.deepEqual(ui.done, []);
});

test('no global Escape takes the key from the page', () => {
  assert.doesNotMatch(fs.readFileSync(path.join(__dirname, '../main.js'), 'utf8'), /'Escape'/);
});

test('nearby moments follow the selected capture, including ties, and treat titles as text', async () => {
  const { context: { API, One }, node } = open();
  const viewed = [];
  let previous;
  const tick = () => new Promise(resolve => setImmediate(resolve));
  API.recordView = id => viewed.push(id);
  API.getCapture = id => id === 1 ? new Promise(resolve => { previous = resolve; })
    : Promise.resolve({ id, timestamp: 1000, window_title: 'Selected ' + id });
  API.getAround = async id => ({ before: id > 1 ? { id: id - 1, timestamp: 1000, title: '<b>' + (id - 1) } : null,
    after: id < 3 ? { id: id + 1, timestamp: 1000, title: '<b>' + (id + 1) } : null });
  One.show(1);
  One.show(2);
  await tick();
  previous({ id: 1, timestamp: 1000 });
  await tick();
  assert.deepEqual(viewed, [2]);
  const nav = node('detail-nearby');
  assert.match(nav.textContent, /Before.*<b>1After.*<b>3/);
  assert.equal(nav.children[0].children[1].html, '');
  nav.children[1].dispatch('click');
  await tick();
  assert.deepEqual(viewed, [2, 3]);
  assert.equal(nav.children.length, 2);   // Before, and the way to the Timeline
  assert.match(node('detail-panel').innerHTML, /Selected 3/);
  One.show(1);
  One.hide();
  previous({ id: 1, timestamp: 1000 });
  await tick();
  assert.deepEqual(viewed, [2, 3]);
});

test('keyboard access reaches the same two views on AZERTY and Escape dismisses exports first', () => {
  const ui = open();
  ui.key('é', { code: 'Digit2', altKey: true });
  assert.equal(ui.node('view-timeline').classList.contains('active'), true);
  ui.node('exports').open = true;
  assert.equal(ui.key('Escape'), true);
  assert.equal(ui.node('exports').open, false);
  assert.equal(ui.done.length, 0);
  ui.key('k', { ctrlKey: true });
  assert.equal(ui.node('view-search').classList.contains('active'), true);
  assert.equal(ui.node('view-timeline').classList.contains('active'), false);
  ui.key('3', { altKey: true });
  assert.equal(ui.node('view-timeline').classList.contains('active'), true);
  ui.key('1', { altKey: true });
  assert.equal(ui.node('view-search').classList.contains('active'), true);
});

test('home opens Search, with one optional Continue card and manual Timeline', () => {
  const html = fs.readFileSync(path.join(__dirname, '../src/index.html'), 'utf8');
  assert.deepEqual([...html.matchAll(/data-view="([^"]+)"/g)].map(m => m[1]), ['search', 'timeline']);
  assert.match(html, /id="view-search" class="view active"/);
  assert.match(html, /id="continue-work"[^>]+hidden/);
  assert.match(html, /id="resume-card"/);
  assert.doesNotMatch(html, /command-palette|data-mode|film-replay|id="comparison"|surfacing|idle-return/);
  for (const [, file] of html.matchAll(/<script src="js\/(.*?)"/g)) assert.ok(source(file).length);
});

test('the inspector shares only the displayed capture ID, never its title, text, URL or the query', async () => {
  const { context: { window, document, API, One }, node } = open();
  const sent = [];
  let restored = false;
  const previous = { focus() { restored = true; } };
  document.activeElement = previous;
  window.omni.send = (...args) => sent.push(args);
  API.getCapture = async id => ({ id, timestamp: 1000, window_title: 'Private', ocr_text: 'sample', url: 'https://test.invalid' });
  API.getMoments = async () => null;
  One.show(7);
  await new Promise(resolve => setImmediate(resolve));
  assert.match(node('detail-panel').innerHTML, /id="detail-share">Share with an agent/);
  assert.equal(node('workspace').inert, true);
  assert.deepEqual(sent, []);
  node('detail-share').dispatch('click');
  assert.deepEqual(sent, [['share-capture', 7]]);
  One.hide();
  assert.equal(node('workspace').inert, false);
  assert.equal(restored, true);
  node('detail-share').dispatch('click');
  assert.equal(sent.length, 1);
});
