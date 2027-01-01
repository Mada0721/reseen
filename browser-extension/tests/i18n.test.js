const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const text = require('../i18n.js');
const { load } = require('./worker.js');

const ROOT = path.join(__dirname, '..');
const read = file => fs.readFileSync(path.join(ROOT, file), 'utf8');
const SCRIPTS = fs.readdirSync(ROOT).filter(file => file.endsWith('.js') && file !== 'i18n.js');
const html = read('popup.html');
const tidy = value => value.trim().replace(/\s+/g, ' ');

/** Words of the popup file: its text and its labels. */
function htmlTexts() {
  const body = html.slice(html.indexOf('<body>')).replace(/<script[\s\S]*?<\/script>/g, '');
  return [...body.split(/<[^>]*>/), ...[...body.matchAll(/aria-label="([^"]*)"/g)].map(match => match[1])]
    .map(tidy).filter(value => value && value !== 'Reseen');
}

const scriptTexts = SCRIPTS.flatMap(file => [...read(file).matchAll(/\bt\('((?:[^'\\]|\\.)*)'/g)].map(match => match[1]));
const holes = value => (value.match(/\{\w+\}/g) || []).sort();

/** The language file as a browser in this language loads it. */
function inBrowser(globals) {
  const context = vm.createContext(globals);
  vm.runInContext(read('i18n.js'), context);
  return context.OmniText;
}

test('every text has a French translation with the same placeholders, and none is left over', () => {
  const used = new Set([...htmlTexts(), ...scriptTexts]);
  assert.ok(used.has('Save this page') && used.has('YouTube recommendation') && used.has('X post by @{author}'), 'the texts are found');
  for (const key of used) assert.ok(Object.hasOwn(text.FRENCH, key), `no French for: ${key}`);
  for (const [key, french] of Object.entries(text.FRENCH)) {
    assert.ok(used.has(key), `unused: ${key}`);
    assert.deepEqual(holes(french), holes(key), key);
    assert.doesNotMatch(key + french, /—|'/, `dash or straight apostrophe: ${key}`);
  }
});

test('no French is left outside the dictionary', () => {
  // Only the policy keeps French words: they match the addresses of French sign-in and payment pages.
  const french = /[à-öø-ÿœ]|\b(?:le|les|des|une|vous|votre|sur|dans|pour|est|sont|aucune?|projet|enregistr\w*|r[ée]glages?|vu)\b/i;
  for (const file of [...SCRIPTS, 'popup.html', 'manifest.json']) {
    const source = read(file);
    source.split('\n').forEach((line, index) => assert.doesNotMatch(line, french, `${file}:${index + 1}`));
  }
});

test('the browser language decides, English otherwise', () => {
  const browser = language => inBrowser({ chrome: { i18n: { getUILanguage: () => language } } });
  for (const name of ['fr', 'fr-FR', 'fr-CA']) assert.equal(browser(name).t('Allow'), 'Autoriser', name);
  for (const name of ['en-US', 'de', 'fy', 'fro', '']) assert.equal(browser(name).t('Allow'), 'Allow', name);
  assert.equal(inBrowser({}).t('Allow'), 'Allow');
  assert.equal(inBrowser({ navigator: { language: 'fr-BE' } }).t('Allow'), 'Autoriser');
  assert.equal(browser('en').t('Allow {site}', { site: 'a.com' }), 'Allow a.com');
  assert.equal(browser('fr').t('Allow {site}', { site: 'a.com' }), 'Autoriser a.com');
});

test('the popup page is translated at load', () => {
  const page = language => {
    const nodes = htmlTexts().map(value => ({ nodeValue: `\n  ${value}\n` }));
    const label = { value: 'Allowed and excluded sites', getAttribute() { return this.value; },
      setAttribute(_, value) { this.value = value; } };
    let index = -1;
    const document = { documentElement: {}, body: {}, querySelectorAll: () => [label],
      createTreeWalker: () => ({ nextNode: () => { index += 1; return index < nodes.length; },
        get currentNode() { return nodes[index]; } }) };
    inBrowser({ navigator: { language } }).translatePage(document);
    return { lang: document.documentElement.lang, label: label.value, words: nodes.map(node => tidy(node.nodeValue)) };
  };
  const english = page('en-GB');
  assert.equal(english.lang, 'en');
  assert.deepEqual(english.words, htmlTexts());
  const french = page('fr-FR');
  assert.equal(french.lang, 'fr');
  assert.equal(french.label, 'Sites autorisés et exclus');
  assert.deepEqual(french.words, htmlTexts().map(value => text.FRENCH[value]));
  assert.match(html, /<html lang="en">/);
});

test('the language file is loaded first everywhere words are shown', async () => {
  const lists = SCRIPTS.flatMap(file => [...read(file).matchAll(/(?:files|js): \[([^\]]*)\]|importScripts\(([^)]*)\)/g)]
    .map(match => ({ file, names: [...(match[1] ?? match[2]).matchAll(/'([^']+)'/g)].map(name => name[1]) })));
  assert.equal(lists.length, 5);
  const showing = lists.filter(({ names }) => names.some(name => /\bOmniText\b/.test(read(name))));
  assert.equal(showing.length, 4);
  for (const { file, names } of showing) assert.equal(names[0], 'i18n.js', `${file}: ${names}`);
  for (const { names } of lists) for (const name of names) assert.ok(fs.existsSync(path.join(ROOT, name)), name);
  assert.deepEqual([...html.matchAll(/<script src="([^"]+)"/g)].map(match => match[1]),
    ['i18n.js', 'capture-policy.js', 'regions.js', 'popup.js']);

  const worker = load({ captureMode: 'allow', allowlist: ['a.com'] });
  await worker.listeners.installed();
  assert.deepEqual([...worker.scripts.get('reseen-auto').js],
    ['i18n.js', 'capture-policy.js', 'extract.js', 'glimpses.js', 'content.js']);
});

test('the popup wears the colours of the application, light by default', () => {
  const colours = part => Object.fromEntries([...part.matchAll(/--([\w-]+):\s*([^;]+);/g)].map(match => [match[1], match[2].trim()]));
  const themes = source => {
    const [light, dark] = source.split(':root[data-theme="dark"]');
    return [colours(light.slice(light.indexOf(':root'))), colours(dark.slice(0, dark.indexOf('}')))];
  };
  const application = themes(fs.readFileSync(path.join(ROOT, '../ui/src/css/design-system.css'), 'utf8'));
  const popup = themes(html);
  popup.forEach((theme, index) => {
    assert.ok(Object.keys(theme).length > 15);
    for (const [name, value] of Object.entries(theme)) assert.equal(value, application[index][name], name);
    // A colour that changes in the dark there must change here too.
    for (const name of Object.keys(popup[0])) assert.equal(name in theme, name in application[index], name);
  });
  const used = [...html.matchAll(/var\(--([\w-]+)\)/g)].map(match => match[1]);
  for (const name of used) assert.ok(name in popup[0], name);
  assert.doesNotMatch(html.slice(html.indexOf('* { box-sizing')), /#[0-9a-f]{6}\b/i, 'every other colour goes through the palette');
});

test('the popup follows the theme of the application and remembers it', async () => {
  const source = read('popup.js');
  const dress = source.slice(source.indexOf('function dress'), source.indexOf('try { dress('));
  const theme = (choice, systemDark) => {
    const document = { documentElement: { dataset: {} } };
    vm.runInNewContext(`${dress}; dress(choice)`, { document, choice, matchMedia: () => ({ matches: systemDark }) });
    return document.documentElement.dataset.theme;
  };
  assert.equal(theme(null, true), 'light');
  assert.equal(theme('light', true), 'light');
  assert.equal(theme('dark', false), 'dark');
  assert.equal(theme('system', true), 'dark');
  assert.equal(theme('system', false), 'light');
  assert.match(source, /localStorage\.setItem\('appearance'/);
});
