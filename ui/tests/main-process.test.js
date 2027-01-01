// main.js itself, with a pretend Electron: windows, shortcuts and the service are recorded, never opened.
const test = require('node:test');
const assert = require('node:assert/strict');
const { EventEmitter } = require('node:events');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');

const { openDocument } = require('../open-document');

const FILE = path.join(__dirname, '../main.js');
const PORT = 47891;
const settle = async () => { for (let i = 0; i < 12; i += 1) await new Promise(resolve => setImmediate(resolve)); };

async function start({ data = fs.mkdtempSync(path.join(os.tmpdir(), 'omni-main-')), memory = false, args = [], taken = [], answers = [{ answer: 'ours' }], settings = {}, reply = {}, packaged = false, choose = () => 0, chosen = '', profiles = [] } = {}) {
  if (memory) fs.writeFileSync(path.join(data, 'reseen.db'), '');
  for (const folder of profiles) fs.mkdirSync(path.join(data, folder), { recursive: true });
  const windows = [], services = [], requests = [], dialogs = [], timers = [], keys = {}, relaunched = [], streams = [];
  let menu = [], clock = 0;

  class Window extends EventEmitter {
    static fromWebContents(contents) { return windows.find(window => window.webContents === contents); }
    constructor(options) {
      super();
      Object.assign(this, { options, visible: options.show !== false, sent: [], focused: false, gone: false });
      this.webContents = Object.assign(new EventEmitter(), { id: windows.length + 1, mainFrame: {}, reload: () => { this.reloads = (this.reloads || 0) + 1; }, openDevTools() {},
        setWindowOpenHandler() {}, send: (...message) => this.sent.push(message) });
      windows.push(this);
    }
    loadFile(file) { this.page = path.basename(file); }
    show() { this.visible = true; }
    showInactive() { this.visible = true; }
    hide() { this.visible = false; }
    focus() { this.focused = true; }
    isVisible() { return this.visible; }
    isFocused() { return this.focused; }
    isMinimized() { return false; }
    isMaximized() { return this.maximized === true; }
    maximize() { this.maximized = true; }
    setTitleBarOverlay() {}
    getNormalBounds() { const { x, y, width, height } = this.options; return { x, y, width, height }; }
    minimize() { this.focused = false; this.emit('blur'); }
    isDestroyed() { return this.gone; }
    setBounds(bounds) { Object.assign(this.options, bounds); }
    setShape() {}
    setAlwaysOnTop() {}
    close() { if (this.gone) return; this.gone = true; this.emit('closed'); }
  }
  const app = Object.assign(new EventEmitter(), { isPackaged: packaged, setPath: (name, folder) => { app[name] = folder; }, setAppUserModelId: name => { app.named = name; },
    setLoginItemSettings: wanted => { app.login = wanted; }, getLoginItemSettings: () => ({ openAtLogin: false }), exit() {}, requestSingleInstanceLock: () => true, getLocale: () => 'en-US',
    getAppMetrics: () => [], getPath: () => data, whenReady: () => ({ then: run => { app.ready = run; } }), quit: () => { app.left = true; },
    relaunch: options => relaunched.push(options.args) });
  const ipc = new Map();
  const electron = { app, BrowserWindow: Window,
    globalShortcut: { register: (key, run) => { if (taken.includes(key)) return false; keys[key] = run; return true; },
      unregister: key => { delete keys[key]; }, unregisterAll() {} },
    Tray: class extends EventEmitter { setToolTip() {} setContextMenu(items) { menu = items; } }, Menu: { buildFromTemplate: items => items },
    ipcMain: { on: (name, run) => ipc.set(name, run), handle: (name, run) => ipc.set(name, run) },
    screen: {
      on: (name, fn) => { app.resize = area => { electron.screen.getPrimaryDisplay = () => ({ workArea: area }); fn(); }; },
      getDisplayMatching: () => electron.screen.getPrimaryDisplay(),
      getPrimaryDisplay: () => ({ workAreaSize: { width: 1920, height: 1080 }, workArea: { x: 0, y: 0, width: 1920, height: 1080 } }) },
    shell: { openPath: async file => { app.opened = file; return ''; }, showItemInFolder: file => { app.revealed = file; } }, nativeImage: {}, nativeTheme: new EventEmitter(), dialog: { showMessageBox: async (...given) => { const options = given.at(-1); dialogs.push(options); return { response: choose(options) }; },
      showSaveDialog: async () => ({ filePath: chosen, canceled: !chosen }), showOpenDialog: async () => ({ filePaths: [chosen], canceled: !chosen }) },
    session: { defaultSession: { clearCache: async () => {}, webRequest: { onBeforeSendHeaders: (_filter, run) => { app.headers = run; } } } } };
  const modules = {
    electron,
    child_process: { spawnSync() {}, spawn() {
      const child = Object.assign(new EventEmitter(), { pid: 500 + services.length, lines: [], stdout: new EventEmitter(), stderr: new EventEmitter(),
        stdin: { writable: true, on() {}, end() {}, write: line => child.lines.push(JSON.parse(line)) } });
      services.push(child);
      return child;
    } },
    './open-document': { openDocument: (file, page, viewer, openPath) => openDocument(file, page, viewer, openPath, (program, args, { shell }) => {
      app.started = [program, args, shell];
      const child = Object.assign(new EventEmitter(), { unref() {} });
      setImmediate(() => child.emit('spawn'));
      return child;
    }) },
    './service-port': { portWatch(port, pid) {
      assert.deepEqual([port, pid], [PORT, services.at(-1).pid]);
      return async () => (answers.length > 1 ? answers.shift() : answers[0]);
    } },
    http: { get: (_url, options, run) => { const stream = Object.assign(new EventEmitter(), { options, run, setTimeout() {} }); streams.push(stream); return stream; } },
  };
  const fetch = async (url, options) => {
    requests.push({ url: url.replace(`http://127.0.0.1:${PORT}`, ''), ...options });
    const found = reply[requests.at(-1).url] ?? settings;
    const { status, body } = typeof found === 'function' ? found(options) : { status: 200, body: found };
    return { ok: status < 300, status, headers: { get: () => 'application/json' }, json: async () => body };
  };
  const environment = { ...process.env, RESEEN_DATA: data };
  delete environment.RESEEN_LANGUAGE;
  const context = { argv: ['electron', '.', ...args], env: environment, platform: 'win32', pid: 1, exit() {}, execPath: 'electron', resourcesPath: data };
  const source = fs.readFileSync(FILE, 'utf8');
  new Function('require', 'process', '__dirname', 'fetch', 'setTimeout', 'setInterval', 'clearInterval', 'Date', 'console', source)(
    name => modules[name] || require(name.startsWith('.') ? path.join(path.dirname(FILE), name) : name), context, path.dirname(FILE), fetch,
    run => { timers.push(run); return timers.length; }, () => ({ unref() {} }), () => {}, class extends Date { static now() { return clock; } }, { log() {}, warn() {}, error() {} });
  app.ready();
  await settle();
  const page = name => windows.find(window => window.page === name && !window.gone);
  const ui = { app, data, page, nativeTheme: electron.nativeTheme, services, requests, dialogs, keys, relaunched, streams, menu: () => menu.map(item => item.label).filter(Boolean),
    call: (name, window, ...values) => ipc.get(name)({ sender: window.webContents, senderFrame: window.webContents.mainFrame }, ...values),
    async wait(ms = 300) { clock += ms; const due = timers.splice(0); due.forEach(run => run()); await settle(); } };
  return ui;
}

test('the window kept under the former name is found again, until the new one was used', async () => {
  const used = async (...profiles) => path.basename((await start({ packaged: true, profiles })).app.userData);
  assert.equal(await used(), 'Reseen');
  assert.equal(await used('OmniMind', 'Reseen'), 'OmniMind');   // Electron already made the new folder, still empty
  assert.equal(await used('OmniMind', 'Reseen/Local State'), 'Reseen');
});

test('Windows draws the window buttons for the theme of the app, not for its own', async () => {
  const told = async appearance => {
    const data = fs.mkdtempSync(path.join(os.tmpdir(), 'omni-main-'));
    if (appearance) fs.writeFileSync(path.join(data, 'config.json'), JSON.stringify({ appearance }));
    return (await start({ data })).nativeTheme.themeSource;
  };
  assert.deepEqual([await told(), await told('light'), await told('dark'), await told('system')], ['light', 'light', 'dark', 'system']);
});

test('whoever starts the app sees its window, and only Windows at the sign-in starts it in silence', async () => {
  const shown = async options => { const ui = await start(options); ui.page('index.html').emit('ready-to-show'); return ui.page('index.html').visible; };
  assert.equal(await shown({}), true);
  assert.equal(await shown({ memory: true }), true);
  assert.equal(await shown({ memory: true, args: ['--hidden'] }), false);
  const ui = await start({ memory: true });
  ui.call('toggle-startup', ui.page('settings.html') || (ui.call('open-settings', ui.page('index.html')), ui.page('settings.html')), true);
  assert.equal(ui.app.login.args.at(-1), '--hidden');
});

test('it is an ordinary window: in the taskbar, resizable, and still there when another one is used', async () => {
  const ui = await start({ memory: true });
  const main = ui.page('index.html');
  for (const window of [main, (ui.call('open-settings', main), ui.page('settings.html'))]) {
    const { frame, transparent, alwaysOnTop, skipTaskbar, resizable, icon } = window.options;
    assert.deepEqual([frame, transparent, alwaysOnTop, skipTaskbar, resizable], [undefined, undefined, undefined, undefined, undefined]);
    assert.match(icon, /icon\.ico$/);
  }
  assert.ok(ui.app.named);
  main.emit('ready-to-show');
  main.focused = false;
  main.emit('blur');
  assert.equal(main.visible, true);
  ui.keys['Control+Shift+Space']();      // behind another window: it comes forward
  assert.deepEqual([main.visible, main.focused], [true, true]);
  ui.keys['Control+Shift+Space']();
  assert.equal(main.visible, false);
});

test('closing puts the window away, and the next start finds its size and place again', async () => {
  const ui = await start({ memory: true });
  const main = ui.page('index.html');
  main.emit('ready-to-show');
  main.setBounds({ x: 40, y: 50, width: 1300, height: 800 });
  main.maximized = true;
  let kept = false;
  main.emit('close', { preventDefault: () => { kept = true; } });
  assert.deepEqual([kept, main.visible], [true, false]);
  const again = await start({ memory: true, data: ui.data });
  const next = again.page('index.html');
  assert.deepEqual(['x', 'y', 'width', 'height'].map(key => next.options[key]), [40, 50, 1300, 800]);
  next.emit('ready-to-show');
  assert.equal(next.maximized, true);
  again.app.isQuitting = true;
  next.emit('close', { preventDefault: () => assert.fail('quitting must close it') });
});

test('each start of the service has its own key, sent to nobody before the port is known to be ours', async () => {
  const ui = await start({ answers: [{ answer: 'none' }, { answer: 'other' }, { answer: 'ours' }] });
  const main = ui.page('index.html');
  const headers = () => { let sent; ui.app.headers({ webContentsId: main.webContents.id, method: 'GET', url: `http://127.0.0.1:${PORT}/api/captures/1/image`, requestHeaders: {} }, result => { sent = result.requestHeaders; }); return sent.Authorization; };
  assert.equal((await ui.call('api-request', main, { method: 'GET', path: '/api/status' })).ok, false);
  await ui.wait();
  assert.deepEqual([ui.requests.length, ui.streams.length, headers()], [0, 0, undefined]);
  await ui.wait();
  const first = `Bearer ${ui.services[0].lines[0].key}`;
  assert.equal((await ui.call('api-request', main, { method: 'GET', path: '/api/status' })).ok, true);
  assert.deepEqual([ui.requests.at(-1).headers.Authorization, ui.streams[0].options.headers.Authorization, headers()], [first, first, first]);

  ui.menu();   // Settings restarts the service
  ui.app.emit('second-instance');
  const settingsWindow = (ui.call('open-settings', main), ui.page('settings.html'));
  const restarted = ui.call('restart-daemon', settingsWindow);
  assert.equal(headers(), undefined);
  await ui.wait(1500);
  assert.deepEqual(await restarted, { ok: true });
  const second = `Bearer ${ui.services[1].lines[0].key}`;
  assert.notEqual(second, first);
  assert.equal(headers(), second);
  ui.services[1].emit('exit', 0);
  assert.equal(headers(), undefined);
});

test('a port held by another program is explained once, and never receives the key', async () => {
  const ui = await start({ answers: [{ answer: 'other', name: 'stranger.exe' }] });
  for (let i = 0; i < 60; i += 1) await ui.wait();
  assert.equal(ui.dialogs.length, 1);
  assert.match(ui.dialogs[0].detail, /stranger\.exe/);
  assert.deepEqual([ui.requests.length, ui.streams.length], [0, 0]);
  assert.deepEqual(ui.relaunched, [['.']]);
});

test('one search window, no floating overlay, and sharing clears the selected capture on blur', async () => {
  const ui = await start();
  const main = ui.page('index.html');
  assert.equal(ui.page('topbar.html'), undefined);
  assert.ok(ui.menu().includes('Timeline'));
  ui.keys['Control+Shift+Space']();
  assert.equal(main.visible, true);
  ui.call('share-capture', main, -1);
  assert.equal(ui.page('bar.html'), undefined);
  ui.call('share-capture', main, 12);
  const share = ui.page('bar.html');
  share.webContents.emit('did-finish-load');
  assert.deepEqual(share.sent.at(-1), ['share-capture', 12]);
  const request = { method: 'POST', path: '/api/capsules', body: { capture_ids: [13] } };
  assert.equal((await ui.call('api-request', share, request)).status, 403);
  share.emit('blur');
  assert.equal(share.visible, false);
  assert.deepEqual(share.sent.at(-1), ['share-capture', 0]);
  request.body.capture_ids = [12];
  assert.equal((await ui.call('api-request', share, request)).status, 403);
});

test('Alt+P stays with other apps until enabled', async () => {
  const ui = await start({ taken: ['Alt+Space'] });
  assert.deepEqual(Object.keys(ui.keys), ['Control+Shift+Space']);
  assert.ok(ui.menu().includes('Search my memory (Alt+Space is used by another app)'));
  ui.call('open-settings', ui.page('index.html'));
  const settings = ui.page('settings.html');
  assert.deepEqual(ui.call('shortcut-state', settings), { 'Alt+Space': false, 'Control+Shift+Space': true });
  const choose = wanted => ui.call('extra-shortcuts', settings, wanted);
  await ui.call('extra-shortcuts', ui.page('index.html'), true);   // only Settings may
  assert.deepEqual(Object.keys(ui.keys), ['Control+Shift+Space']);
  await choose(true);
  assert.deepEqual(Object.keys(ui.keys).sort(), ['Alt+P', 'Control+Shift+Space']);
  await choose(false);
  assert.deepEqual(Object.keys(ui.keys), ['Control+Shift+Space']);
  await choose(true);
  assert.ok((await start({ data: ui.data })).keys['Alt+P']);   // remembered at the next start
});

test('a program question closed without an answer is refused, under the exact name the service gave', async () => {
  const id = 'Zk3_-aB9';
  const reply = { '/api/agents/programs': { questions: [{ id, name: 'agent', path: 'C:\\agent.exe', key: 'k', grant_id: 1 }] } };
  const ui = await start({ reply });
  const say = type => ui.streams[0].run(Object.assign(new EventEmitter(), { statusCode: 200, on(name, run) { if (name === 'data') run(`data: ${JSON.stringify({ type })}\n`); } }));
  say('connected');
  await settle();
  ui.page('prompt.html').close();
  await settle();
  const answers = () => ui.requests.filter(request => request.method === 'POST').map(({ url, body }) => [url, JSON.parse(body)]);
  assert.deepEqual(answers(), [[`/api/agents/programs/${id}`, { allowed: false }]]);

  await ui.wait();   // the next question
  await ui.call('prompt-answer', ui.page('prompt.html'), true);
  await settle();
  assert.deepEqual(answers().at(-1), [`/api/agents/programs/${id}`, { allowed: true }]);
  assert.equal(answers().length, 2);   // closing after an answer adds nothing

  const strange = await start({ reply: { '/api/agents/programs': { questions: [{ id: '../../settings/purge', name: 'x' }] } } });
  strange.streams[0].run(Object.assign(new EventEmitter(), { statusCode: 200, on(name, run) { if (name === 'data') run('data: {"type":"connected"}\n'); } }));
  await settle();
  assert.equal(strange.page('prompt.html'), undefined);
});

test('the overlay stays fully reachable when display scaling or origin changes', async () => {
  const ui = await start();
  ui.app.resize({ x: -720, y: 30, width: 720, height: 510 });
  const { x, y, width, height } = ui.page('index.html').options;
  assert.ok(x >= -720 && x + width <= 0);
  assert.ok(y >= 30 && y + height <= 540);
});

test('starting the installed app again brings the search back without reloading it', async () => {
  const ui = await start({ memory: true, packaged: true });
  const main = ui.page('index.html');
  ui.app.emit('second-instance');
  assert.deepEqual([main.visible, main.reloads, main.sent.at(-1)], [true, undefined, ['focus-search', undefined]]);
});

test('the original of a file comes from the service, is shown or opened at its page, and nothing that runs is opened', async () => {
  const says = (id, answer) => ({ [`/api/captures/${id}/original`]: answer });
  const pdf = 'C:\\Papers\\été 1.pdf', edge = 'C:\\Program Files\\Edge\\msedge.exe';
  const ui = await start({ reply: { ...says(1, { state: 'same', path: pdf, opens: true, viewer: edge }),
    ...says(2, { state: 'missing', others: [{ id: 9, title: 'b.pdf', folder: 'Old', path: 'C:\\secret' }, { id: 'x' }] }),
    ...says(3, { state: 'changed', path: 'C:\\Papers\\tool.exe', opens: true }), ...says(4, { state: 'same', path: '\\\\server\\a.pdf', opens: true }),
    ...says(5, { state: '' }), ...says(6, { state: 'same', path: 'C:\\Papers\\note.txt', opens: true, viewer: '' }) } });
  const main = ui.page('index.html');
  const ask = (...words) => ui.call('original-file', main, ...words);
  const { others, ...first } = await ask(1);
  assert.deepEqual([first, others], [{ state: 'same', opens: true }, []]);   // the page never learns the path
  assert.deepEqual((await ask(2)).others, [{ id: 9, title: 'b.pdf', folder: 'Old' }]);
  assert.equal(ui.app.revealed, undefined);
  await ask(1, 'show');
  assert.equal(ui.app.revealed, pdf);
  assert.equal((await ask(1, 'open', 3)).opened, true);
  assert.deepEqual(ui.app.started, [edge, ['file:///C:/Papers/%C3%A9t%C3%A9%201.pdf#page=3'], false]);
  assert.equal((await ask(6, 'open', 3)).opened, true);
  assert.equal(ui.app.opened, 'C:\\Papers\\note.txt');
  for (const id of [3, 4, 5, '1', -1]) assert.notEqual((await ask(id, 'open', 1)).opened, true);
  assert.equal(ui.app.opened, 'C:\\Papers\\note.txt');
  ui.call('open-settings', main);
  assert.equal((await ui.call('original-file', ui.page('settings.html'), 1, 'open', 1)).state, '');
});

const stops = async (code, said, options = {}) => {
  const ui = await start({ memory: true, ...options });
  ui.services[0].stdout?.emit('data', '');
  ui.services[0].stderr.emit('data', Buffer.from(said));
  ui.services[0].emit('exit', code);
  await ui.wait(3000);
  return ui;
};

test('a service that cannot start names the true cause, and the port only when it is the port', async () => {
  for (const [code, said, title, detail] of [
    [1, 'RuntimeError: Reseen database version 9 is newer than supported version 6', /newer version/, /Install the latest version/],
    [78, 'The memory stays closed: This Windows account cannot open the memory. Save your recovery key', /is locked/, /This Windows account.*recovery-key\.txt/s],
    [78, 'The memory stays closed: memory.key is missing. Save your recovery key', /is locked/, /missing or damaged.*recovery-key\.txt/s],
    [78, 'The memory stays closed: recovery-key.txt does not open this memory', /is locked/, /does not open it/],
    [1, 'sqlcipher3.dbapi2.DatabaseError: file is not a database', /is damaged/, /left as it is/],
    [3, '', /stopped/, /using port 47891/],
    [1, 'ValueError: something else', /stopped/, /Your memories stay on this computer/],
  ]) {
    const ui = await stops(code, said, { choose: ({ buttons }) => (buttons?.length || 1) - 1 });
    assert.equal(ui.dialogs.length, 1);
    assert.match(ui.dialogs[0].message, title);
    assert.match(ui.dialogs[0].detail, detail);
    if (code !== 3) assert.doesNotMatch(ui.dialogs[0].detail, /port/);
    assert.equal(ui.services.length, 1);
    assert.ok(fs.existsSync(path.join(ui.data, 'reseen.db')));
  }
});

test('a damaged memory is put aside whole, only when asked, then its copy is asked for', async () => {
  const said = 'DatabaseError: database disk image is malformed';
  const data = fs.mkdtempSync(path.join(os.tmpdir(), 'omni-aside-'));
  const ui = await stops(1, said, { data, choose: () => 0 });
  await ui.wait();
  const aside = fs.readdirSync(path.dirname(data)).filter(name => name.startsWith(`${path.basename(data)}-damaged-`));
  assert.equal(aside.length, 1);
  assert.ok(fs.existsSync(path.join(path.dirname(data), aside[0], 'reseen.db')));
  assert.deepEqual(fs.readdirSync(data), []);
  assert.equal(ui.services.length, 2);
  assert.ok(ui.page('settings.html'));
});

const COPY = 'D:\\copies\\mine.reseen';
async function settingsOf(options) {
  const ui = await start({ memory: true, ...options });
  ui.call('open-settings', ui.page('index.html'));
  return Object.assign(ui, { settings: ui.page('settings.html'), posts: () => ui.requests.filter(({ method }) => method === 'POST').map(({ url, body }) => [url, JSON.parse(body)]) });
}

test('the copy goes where the person pointed, and no page can name a path', async () => {
  let ui = await settingsOf({ chosen: '' });
  assert.deepEqual(await ui.call('save-memory', ui.settings, ''), { canceled: true });
  ui = await settingsOf({ chosen: 'D:\\copies\\mine', reply: { '/api/backup': () => ({ status: 202, body: {} }) } });
  assert.deepEqual(await ui.call('save-memory', ui.settings, 'secret'), { error: '' });
  assert.deepEqual(ui.posts(), [['/api/backup', { path: COPY, current: 'secret', replace: false }]]);
  assert.deepEqual(await ui.call('save-memory', ui.page('index.html'), ''), { error: 'failed' });
  assert.deepEqual(await ui.call('restore-memory', ui.settings, 'KEY'), { error: 'failed' });   // no file was chosen
  const request = { method: 'POST', path: '/api/backup', body: { path: 'C:\\anything.reseen' } };
  assert.equal((await ui.call('api-request', ui.settings, request)).status, 403);
  request.path = '/api/backup/restore';
  assert.equal((await ui.call('api-request', ui.settings, request)).status, 403);
  assert.equal(ui.posts().length, 1);
  const existing = path.join(fs.mkdtempSync(path.join(os.tmpdir(), 'omni-copy-')), 'a.reseen');
  fs.writeFileSync(existing, '');
  ui = await settingsOf({ chosen: existing, reply: { '/api/backup': () => ({ status: 507, body: { detail: 'no-room' } }) } });
  assert.deepEqual(await ui.call('save-memory', ui.settings, ''), { error: 'no-room' });
  assert.equal(ui.posts()[0][1].replace, true);   // Windows asked already
});

test('an open file is written only after its warning, where the person pointed', async () => {
  const file = path.join(fs.mkdtempSync(path.join(os.tmpdir(), 'omni-open-')), 'mine');
  const reply = { '/api/open-memory/export': options => ({ status: 200, body: options.method === 'GET' ? { observations: 12, claims: 3 } : {} }),
    '/api/open-memory/export?project_id=7': { observations: 2, claims: 0 },
    '/api/open-memory': { state: 'done', result: { observations: 12, claims: 3 } } };
  let ui = await settingsOf({ chosen: file, reply, choose: () => 1 });
  assert.deepEqual(await ui.call('save-open-memory', ui.page('index.html'), null), { canceled: true });
  assert.match(ui.dialogs[0].message, /not be encrypted/);
  assert.match(ui.dialogs[0].detail, /12 captures and 3 approved memories[\s\S]*cannot take it back[\s\S]*Settings, Privacy/);
  assert.deepEqual([ui.dialogs[0].defaultId, ui.posts()], [1, []]);
  ui = await settingsOf({ chosen: '', reply });
  assert.deepEqual(await ui.call('save-open-memory', ui.page('index.html'), null), { canceled: true });
  assert.deepEqual(ui.posts(), []);
  ui = await settingsOf({ chosen: file, reply });
  assert.deepEqual(await ui.call('save-open-memory', ui.settings, 7), { result: { observations: 12, claims: 3 }, saved: 'mine.jsonl' });
  assert.deepEqual(ui.posts(), [['/api/open-memory/export', { path: `${file}.jsonl`, project_id: 7, replace: false }]]);
  for (const wrong of [undefined, '7', -1, { path: 'C:\\a.jsonl' }]) assert.deepEqual(await ui.call('save-open-memory', ui.settings, wrong), { error: 'failed' });
  assert.equal(ui.posts().length, 1);
});

test('an open file comes in only after what it would add is shown', async () => {
  const found = { observations: 4, claims: 2, already_here: 1, deleted_here: 3, excluded: 1, too_old: 0, claims_left_out: 1 };
  const reply = { '/api/open-memory/look': found, '/api/open-memory/import': {}, '/api/open-memory': { state: 'done', result: found } };
  let ui = await settingsOf({ chosen: 'D:\\a.jsonl', reply, choose: () => 1 });
  assert.deepEqual(await ui.call('bring-open-memory', ui.page('index.html')), { canceled: true });
  assert.match(ui.dialogs[0].detail, /not brought back: 3[\s\S]*retention time: 2[\s\S]*No agent/);
  assert.deepEqual(ui.posts().map(([url]) => url), ['/api/open-memory/look']);
  assert.deepEqual(await ui.call('bring-open-memory', ui.settings), { error: 'failed' });
  ui = await settingsOf({ chosen: 'D:\\a.jsonl', reply });
  assert.equal((await ui.call('bring-open-memory', ui.page('index.html'))).result.observations, 4);
  ui = await settingsOf({ chosen: 'D:\\a.jsonl', reply: { '/api/open-memory/look': () => ({ status: 422, body: { detail: 'newer' } }) } });
  assert.deepEqual(await ui.call('bring-open-memory', ui.page('index.html')), { error: 'newer' });
  assert.equal(ui.dialogs.length, 0);
});

test('a memory comes back with either secret, the service restarts, and the search shows it', async () => {
  let step = 'restoring';
  const ui = await settingsOf({ chosen: COPY, reply: {
    '/api/backup': () => ({ status: 200, body: step === 'back' ? { state: 'idle', at_start: 'restored' } : { state: step, result: { expired: 3 } } }),
    '/api/backup/restore': ({ body }) => (JSON.parse(body).password === 'word' ? { status: 202, body: {} } : { status: 403, body: { detail: 'wrong-key' } }) } });
  assert.equal(await ui.call('choose-memory', ui.settings), 'mine.reseen');   // a name, not a path
  assert.deepEqual(await ui.call('restore-memory', ui.settings, 'bad'), { error: 'wrong-key' });
  await ui.wait();
  assert.equal(ui.services.length, 1);
  assert.deepEqual(await ui.call('restore-memory', ui.settings, 'word'), { error: '' });
  await ui.wait();
  assert.equal(ui.services.length, 1);   // not before it is ready
  step = 'ready';
  await ui.wait();
  step = 'back';
  for (let i = 0; i < 4; i += 1) await ui.wait(1500);
  assert.equal(ui.services.length, 2);
  assert.equal(ui.settings.gone, true);
  assert.equal(ui.page('index.html').visible, true);
  assert.match(ui.dialogs[0].detail, /^3 captures had passed the time/);
});
