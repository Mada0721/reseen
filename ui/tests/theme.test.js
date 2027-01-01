const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const CSS = path.join(__dirname, '../src/css');
const read = name => fs.readFileSync(path.join(CSS, name), 'utf8');
const system = read('design-system.css');
const block = start => { const from = system.indexOf(start); return system.slice(from, system.indexOf('\n}', from)); };
const tokens = text => Object.fromEntries([...text.matchAll(/--([\w-]+):\s*([^;]+);/g)].map(match => [match[1], match[2].trim()]));
const light = tokens(block(':root {'));
const dark = { ...light, ...tokens(block(':root[data-theme="dark"]')) };

const channels = hex => [1, 3, 5].map(at => parseInt(hex.slice(at, at + 2), 16) / 255)
  .map(value => (value <= 0.03928 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4));
const luminance = hex => { const [r, g, b] = channels(hex); return 0.2126 * r + 0.7152 * g + 0.0722 * b; };
const contrast = (a, b) => { const [high, low] = [luminance(a), luminance(b)].sort((x, y) => y - x); return (high + 0.05) / (low + 0.05); };

test('text stays readable on every surface, in both themes', () => {
  const surfaces = ['bg-base', 'bg-surface', 'bg-surface-2', 'bg-field'];
  const pairs = [...['text-primary', 'text-secondary', 'text-muted', 'text-accent', 'success', 'warning', 'danger', 'info']
    .flatMap(text => surfaces.map(surface => [text, surface])),
  ['text-on-accent', 'accent'], ['text-on-accent', 'accent-mid'],
  ...['1', '2', '3', '4', '5', 'other'].map(tint => ['text-primary', `tint-${tint}`])];
  for (const [name, theme] of [['light', light], ['dark', dark]]) {
    const weak = pairs.map(([text, surface]) => [`${text} on ${surface}`, contrast(theme[text], theme[surface])]).filter(([, value]) => value < 4.5);
    assert.deepEqual(weak, [], name);
  }
});

test('colours live in the shared palette only, and every variable exists', () => {
  const defined = new Set([...system.matchAll(/--([\w-]+):/g)].map(match => match[1]));
  for (const name of fs.readdirSync(CSS)) {
    const css = read(name).replace(/\/\*[\s\S]*?\*\//g, '');
    const own = new Set([...css.matchAll(/--([\w-]+):/g)].map(match => match[1]));
    const unknown = [...css.matchAll(/var\(--([\w-]+)\s*\)/g)].map(match => match[1]).filter(token => !defined.has(token) && !own.has(token) && !['tint', 'bubble-color'].includes(token));   // Set by the scripts.
    assert.deepEqual(unknown, [], name);
    if (name !== 'design-system.css') assert.deepEqual(css.match(/:[^;{]*(#[0-9a-f]{3,8}\b|rgba?\()[^;]*;/gi) || [], [], name);
  }
});

test('every page closes the blocks it opens, in order', () => {
  const src = path.join(__dirname, '../src');
  for (const name of fs.readdirSync(src).filter(file => file.endsWith('.html'))) {
    const open = [];
    const html = fs.readFileSync(path.join(src, name), 'utf8').replace(/<!--[\s\S]*?-->/g, '');
    for (const [, close, tag] of html.matchAll(/<(\/?)(div|section|details|main|nav|label|button|select|header|footer|aside)\b/g)) {
      if (!close) open.push(tag); else assert.equal(open.pop(), tag, `${name}: </${tag}>`);
    }
    assert.deepEqual(open, [], name);
  }
});
