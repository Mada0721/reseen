const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { scriptKeys, pageKeys, scripts, pages, read } = require('./language-keys');
const { LANGUAGES, readChoice, resolve, translate } = require('../appearance');
const fr = require('../src/js/locales/fr.js');

// Names, addresses and code that read the same in every language.
const NEUTRAL = /^(Reseen|Ctrl(\+K)?|Alt|GET|POST|Electron|Python 3\.12|FastAPI|SQLite FTS5|ONNX Runtime|Model Context Protocol|claude_desktop_config\.json|https?:.*|\/api\/.*|\{ "mcpServers".*)$/;
// Keys chosen at run time: t(variable).
const CHOSEN = ['Space', 'Turn on private mode', 'File Explorer', 'Browser', 'Projects', 'Sites', 'Repositories', 'Tickets',
  'Email addresses', 'Files', 'Screen', 'Agent notes', 'Folders', '15 minutes', '1 hour', '24 hours', 'Last week', 'Last month',
  'This morning', 'Yesterday', 'Today', 'Other', 'Reseen — Settings', 'Search and read captures', 'Read approved memories', 'Propose memories for review', 'Save agent-attributed notes', 'Inferred from sources',
  'Directly stated in sources', 'Confirmed by me', 'active', 'retracted', 'Accept', 'Reject', 'project', 'decision', 'commitment', 'question',
  'recommendation', 'post', 'hypothesis', 'episode', 'memory', 'code', 'web', 'design', 'document', 'meeting', 'email', 'chat', 'terminal', 'video', 'database', 'finance', 'calendar', 'git', 'social', 'reading', 'ai', 'image', 'link', 'date', 'data', 'config', 'commerce',
  'text match', 'semantic match', 'marked useful',
  '{name} searched your captures', '{name} read the list of recent captures', '{name} read the summary of the day',
  '{name} asked a question', '{name} read your approved memories', '{name} proposed a memory', '{name} proposed a correction', '{name} saved a note',
  '{name} connected', '{name} made another request', '{name} was refused'];
const keys = [...new Set([...pageKeys(), ...scriptKeys(), ...CHOSEN])].filter(key => !NEUTRAL.test(key));

test('every text of the interface has a French translation with the same values', () => {
  assert.deepEqual(keys.filter(key => !(key in fr)), []);
  const names = text => (text.match(/\{\w+\}/g) || []).sort().join();
  assert.deepEqual(Object.entries(fr).filter(([key, value]) => !value || names(key) !== names(value)), []);
});

test('the French catalog holds no text that nothing uses', () => {
  assert.deepEqual(Object.keys(fr).filter(key => !keys.includes(key)), []);
});

test('the source texts are English', () => {
  const french = /[àâçèêëîïôùûœ]|(?<!D)é/i;
  assert.deepEqual(keys.filter(key => key !== 'Français' && french.test(key)), []);
  for (const name of scripts()) {
    const code = read(`js/${name}`).replace(/\/\*[\s\S]*?\*\/|\/\/.*$/gm, '').replace(/variants = \{[^}]*\}|\.replace\('[^']*', '[^']*'\)/g, '');
    assert.doesNotMatch(code, french, name);
    assert.doesNotMatch(code, /'fr-FR'(?! \})|toLocale\w*String\(\[\]/, name);
  }
});

test('every page loads the languages, then the translator, before its own scripts', () => {
  for (const name of pages()) {
    const loaded = [...read(name).matchAll(/<script src="([^"]+)"/g)].map(match => match[1]);
    assert.deepEqual(loaded.slice(0, 2), ['js/locales/fr.js', 'js/i18n.js'], name);
  }
});

test('the language follows Windows unless one is chosen, and light is the default', () => {
  const system = { locale: 'fr-CA', dark: true };
  assert.deepEqual(resolve({}, system), { language: 'fr', theme: 'light' });
  assert.deepEqual(resolve({ language: 'auto', appearance: 'system' }, system), { language: 'fr', theme: 'dark' });
  assert.deepEqual(resolve({ language: 'en', appearance: 'dark' }, system), { language: 'en', theme: 'dark' });
  assert.deepEqual(resolve({ language: 'xx' }, { locale: 'de-DE', dark: true }), { language: 'en', theme: 'light' });
  assert.equal(resolve({ appearance: 'light' }, system).theme, 'light');
  assert.deepEqual(LANGUAGES, ['en', 'fr']);
  assert.equal(translate('fr', 'The background service stopped (code {code}).', { code: 3 }), 'Le service local s’est arrêté (code 3).');
  assert.equal(translate('en', 'Close'), 'Close');
});

test('a missing or broken configuration keeps the defaults', () => {
  const file = path.join(fs.mkdtempSync(path.join(os.tmpdir(), 'omni-')), 'config.json');
  assert.deepEqual(resolve(readChoice(file), { locale: 'en-US', dark: true }), { language: 'en', theme: 'light' });
  fs.writeFileSync(file, '{');
  assert.deepEqual(resolve(readChoice(file), { locale: 'en-US', dark: true }), { language: 'en', theme: 'light' });
});

test('plural, dates and durations follow the language', () => {
  const { words } = require('./dom');
  const en = words('en'), french = words('fr');
  assert.equal(en.tn(0, '{n} result', '{n} results'), '0 results');
  assert.equal(french.tn(0, '{n} result', '{n} results'), '0 résultat');
  assert.equal(french.tn(2, '{n} result', '{n} results'), '2 résultats');
  assert.equal(en.I18n.duration(95), '1h 35m');
  assert.equal(french.I18n.duration(95), '1 h 35 min');
  assert.match(french.I18n.date(1767000000, { month: 'long' }), /décembre/);
  assert.match(en.I18n.date(1767000000, { month: 'long' }), /December/);
  // A value is data: braces in it are never filled in again.
  assert.equal(en.t('Search “{query}”', { query: '{n} $&' }), 'Search “{n} $&”');
});
