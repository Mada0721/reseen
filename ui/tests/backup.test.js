const test = require('node:test');
const assert = require('node:assert/strict');
const { load } = require('./dom');

const settle = async () => { for (let i = 0; i < 6; i += 1) await new Promise(resolve => setImmediate(resolve)); };
const IDLE = { state: 'idle', at_start: null, password: false, can_restore: false };
const SECRET = 'AAAAAAA-BBBBBBB';

async function open(state, { save = {}, restore = {}, file = 'mine.reseen', hash = '' } = {}) {
  const asked = [], timers = [];
  let answer = state;
  const page = load('settings-backup.js', 'Backup', { location: { hash }, setTimeout: run => timers.push(run), clearTimeout() {},
    API: { request: async () => answer },
    omni: { saveMemory: async password => { asked.push(['save', password]); return save; }, chooseMemory: async () => file,
      restoreMemory: async secret => { asked.push(['restore', secret]); return restore; } } });
  await settle();
  return Object.assign(page, { asked, answer: value => { answer = value; }, status: () => page.$('backup-status').textContent,
    async click(id) { page.$(id).dispatch('click'); await settle(); },
    async submit() { page.$('restore-form').dispatch('submit'); await settle(); },
    async next(value) { answer = value; timers.splice(0).forEach(run => run()); await settle(); } });
}

test('without a password, nothing is saved before the person says the recovery key is safe', async () => {
  const page = await open(IDLE, { save: { error: '' } });
  assert.match(page.$('backup-opens').textContent, /Only your recovery key/);
  await page.click('btn-backup');
  assert.deepEqual(page.asked, []);
  assert.match(page.status(), /Without it, nobody can open the copy/);
  page.$('backup-sure').checked = true;
  page.answer({ ...IDLE, state: 'saving', done: 5, total: 20 });
  await page.click('btn-backup');
  assert.deepEqual(page.asked, [['save', '']]);
  assert.deepEqual([page.$('backup-progress').hidden, page.$('backup-progress').value, page.$('btn-backup').disabled], [false, 5, true]);
  await page.next({ ...IDLE, state: 'saved', result: { path: 'D:\\copies\\mine.reseen', bytes: 2 * 1048576, counts: { captures: 31 } } });
  assert.equal(page.status(), 'Copy saved and checked: mine.reseen, 31 captures, 2 MB.');
  assert.deepEqual([page.$('backup-progress').hidden, page.$('btn-backup').disabled], [true, false]);
});

test('with a password, it is asked instead, and it leaves the page once used', async () => {
  const page = await open({ ...IDLE, password: true }, { save: { error: '' } });
  assert.deepEqual([page.$('backup-sure-row').hidden, page.$('recovery-current').hidden], [true, false]);
  assert.match(page.$('backup-opens').textContent, /password or your recovery key/);
  await page.click('btn-backup');
  assert.deepEqual(page.asked, []);
  page.$('recovery-current').value = 'right';
  await page.click('btn-backup');
  assert.deepEqual(page.asked, [['save', 'right']]);
  assert.equal(page.$('recovery-current').value, '');
});

test('a memory only returns to an empty one, and the secret does not stay in the page', async () => {
  const full = await open(IDLE, { hash: '#restore' });
  assert.equal(full.$('restore-row').hidden, true);
  assert.match(full.status(), /already a memory here/);
  const page = await open({ ...IDLE, can_restore: true }, { restore: { error: '' } });
  assert.deepEqual([page.$('restore-row').hidden, page.$('backup-row').hidden], [false, true]);
  await page.click('btn-restore');
  assert.match(page.status(), /mine\.reseen/);
  await page.submit();
  assert.deepEqual(page.asked, []);   // nothing typed
  page.$('restore-secret').value = ` ${SECRET} `;
  page.answer({ ...IDLE, can_restore: true, state: 'restoring', done: 0, total: 0 });
  await page.submit();
  assert.deepEqual(page.asked, [['restore', SECRET]]);
  assert.equal(page.$('restore-secret').value, '');
  await page.next({ ...IDLE, can_restore: true, state: 'ready', result: {} });
  assert.match(page.status(), /restarts with your memory/);
  await page.next(null);   // the service is away
  await page.next({ ...IDLE, at_start: 'not-empty' });
  assert.match(page.status(), /Nothing was brought back/);
});

test('a service that is slow to answer is asked again, and the return is still offered', async () => {
  const page = await open(null, { hash: '#restore' });
  assert.equal(page.status(), '');
  await page.next(null);
  await page.next({ ...IDLE, can_restore: true });
  assert.equal(page.$('restore-row').hidden, false);
  assert.equal(page.status(), '');
});

test('every refusal of the service has its sentence, for the copy and for the return', async () => {
  const seen = new Set();
  for (const code of ['wrong-key', 'place', 'exists', 'not-empty', 'renewing', 'busy', 'damaged', 'newer', 'no-room', 'silent', 'failed']) {
    const saving = await open(IDLE, { save: { error: code } });
    saving.$('backup-sure').checked = true;
    await saving.click('btn-backup');
    const back = await open({ ...IDLE, can_restore: true }, { restore: { error: code } });
    await back.click('btn-restore');
    back.$('restore-secret').value = SECRET;
    await back.submit();
    for (const page of [saving, back]) {
      assert.ok(page.status() && page.status() !== code, code);
      assert.ok(page.$('backup-status').classes.has('error'), code);
    }
    seen.add(back.status());
  }
  assert.equal(seen.size, 11);
});
