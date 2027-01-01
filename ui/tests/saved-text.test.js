// The text of a capture is arranged to be read, and loses nothing that says something.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { blocks } = require('../src/js/saved-text');
const { open } = require('./overlay');

const PAGE = `Home
Products
☰
Support
Sign in
Home
How the battery was measured
The headphones play for forty hours on
one charge, and five minutes of charge give
three more hours.
349,00 €
Add to basket

You can send them back within 30 days if they do not suit you.`;

test('sentences are joined, menus stay together, and repeated or empty lines leave', () => {
  const found = blocks(PAGE);
  assert.deepEqual(found.map(({ kind }) => kind), ['menu', 'title', 'text', 'menu', 'text']);
  assert.deepEqual(found[0].lines, ['Home', 'Products', 'Support', 'Sign in']);
  assert.deepEqual(found[1].lines, ['How the battery was measured']);
  assert.deepEqual(found[2].lines, ['The headphones play for forty hours on one charge, and five minutes of charge give three more hours.']);
  assert.deepEqual(found[3].lines, ['349,00 €', 'Add to basket']);
});

test('a short line alone above a paragraph is its title, and every word of the page is still there', () => {
  assert.equal(blocks('Returns and refunds\nYou can send them back within 30 days if they do not suit you.')[0].kind, 'title');
  const words = value => new Set(value.match(/[\p{L}\p{N}]+/gu));
  const shown = words(blocks(PAGE).flatMap(({ lines }) => lines).join(' '));
  for (const word of words(PAGE)) assert.ok(shown.has(word), word);
  assert.deepEqual(blocks(''), []);
});

test('what matches the search comes first, and the captured text is one click away', async () => {
  const ui = open();
  ui.context.API.getCapture = async () => ({ id: 4, timestamp: 1000, source: 'browser', app_name: 'Browser', window_title: 'Shop', url: 'https://shop.test/', ocr_text: PAGE, tags: [] });
  ui.context.window.omni.openUrl = async () => true;
  ui.context.One.show(4, undefined, [], { passage: 'three more hours.', words: ['hours'] });
  await new Promise(resolve => setImmediate(resolve));
  const text = ui.node('detail-text');
  assert.match(text.children[0].textContent, /What matches your search.*three more hours/);
  ui.node('text-raw').dispatch('click');
  assert.equal(text.textContent, PAGE);
});

test('the top buttons of a capture are cut out of the area that moves the window', () => {
  const css = fs.readFileSync(path.join(__dirname, '../src/css/overlay.css'), 'utf8');
  assert.match(css, /\.detail-header :is\(button[^{]*\{ -webkit-app-region: no-drag; \}/);
});
