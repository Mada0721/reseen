const test = require('node:test');
const assert = require('node:assert/strict');
const { load } = require('./dom');
const { authorizeApiRequest } = require('../ipc-policy');

const settle = async () => { for (let i = 0; i < 4; i += 1) await new Promise(resolve => setImmediate(resolve)); };
const omni = { listAgents: async () => [], agentConfiguration: async () => '', shortcutState: async () => ({}) };
const PATH = '/api/settings/privacy/recovery-key';

async function page(protectedByPassword, renewing = false) {
  const copied = [];
  const { $ } = load('settings-extra.js', '0', { omni, setInterval() {},
    navigator: { clipboard: { writeText: async text => copied.push(text) } },
    API: { getSettings: async () => ({}), getStatus: async () => null, request: async (method, path, body) => {
      if (path.endsWith('/password')) return { set: protectedByPassword, renewing };
      if (path !== PATH) return null;
      return (method === 'GET' ? !protectedByPassword : body.current === 'right') ? { key: 'KEY' } : null;
    } } });
  await settle();
  return { $, copied, async click() { $('btn-recovery-key').dispatch('click'); await settle(); } };
}

test('without a password, the recovery key is copied at once', async () => {
  const { $, copied, click } = await page(false);
  assert.equal($('recovery-current').hidden, true);
  await click();
  assert.deepEqual(copied, ['KEY']);
});

test('with a password, the recovery key needs it, and it does not stay in the page', async () => {
  const { $, copied, click } = await page(true);
  assert.equal($('recovery-current').hidden, false);
  $('recovery-current').value = 'wrong';
  await click();
  assert.deepEqual(copied, []);
  assert.match($('recovery-key-status').textContent, /Check the current password/);
  $('recovery-current').value = 'right';
  await click();
  assert.deepEqual(copied, ['KEY']);
  assert.equal($('recovery-current').value, '');
});

test('while the key is being replaced, no recovery key is copied', async () => {
  const { $, copied, click } = await page(true, true);
  $('recovery-current').value = 'right';
  await click();
  assert.deepEqual(copied, []);
  assert.match($('recovery-key-status').textContent, /not ready yet/);
});

test('only the settings may ask for the recovery key', () => {
  for (const surface of ['overlay', 'bar', 'pill', 'settings', 'prompt']) {
    for (const method of ['GET', 'POST']) assert.equal(authorizeApiRequest(surface, method, PATH), surface === 'settings', surface);
  }
});

test('a program that has no name of its own is told apart in the question', async () => {
  const ask = async once => {
    const { $ } = load('prompt.js', '0', { omni: { promptAnswer() {}, promptState: async () => ({ kind: 'program',
      question: { name: 'cmd', path: 'C:\\cmd.exe', key: 'Helper', grant_id: 1, once } }) } });
    await settle();
    return $('program-text').textContent;
  };
  assert.match(await ask(true), /only for this time/);
  assert.doesNotMatch(await ask(false), /only for this time/);
});
