// Shows the synthetic feeds in Chromium, off screen, with the real extension loaded from its
// files. Run by run.py: electron feed.cjs <folder holding plan.json>. No outside connection.
//
// What differs from an installed copy: the address of the memory (a local sink on another port,
// so that a real memory is never contacted), site permission granted in the manifest instead of
// through the browser's question, and what Electron lacks or answers differently (see ADAPTER).
const { app, BrowserWindow, session: sessions } = require('electron');
const fs = require('node:fs');
const http = require('node:http');
const path = require('node:path');

const folder = path.resolve(process.argv[process.argv.length - 1]);
const plan = JSON.parse(fs.readFileSync(path.join(folder, 'plan.json'), 'utf8'));
const source = path.resolve(__dirname, '../../../browser-extension');
const REAL = '127.0.0.1:47891', SINK = '127.0.0.1:' + plan.port;
const note = (...words) => fs.appendFileSync(path.join(folder, 'progress.txt'), Date.now() + ' ' + words.join(' ') + '\n');
const fail = error => { fs.writeFileSync(path.join(folder, 'error.txt'), String(error?.stack || error)); app.exit(1); };
setTimeout(() => fail('The feeds did not finish in time'), plan.limit * 1000);
process.on('unhandledRejection', error => {
  // A page that was just closed may still owe an answer. Anything else is a real failure.
  if (/Render frame was disposed/.test(String(error))) note(error);
  else fail(error);
});
app.setPath('userData', path.join(folder, 'profile'));
app.commandLine.appendSwitch('disable-background-networking');
app.commandLine.appendSwitch('host-resolver-rules', 'MAP * ~NOTFOUND , EXCLUDE 127.0.0.1');
app.commandLine.appendSwitch('lang', 'en-US');
app.on('window-all-closed', () => {});

const ADAPTER = `// A window without a tab strip calls its only tab inactive.
if (chrome.permissions) {
  const listen = chrome.runtime.onMessage.addListener.bind(chrome.runtime.onMessage);
  chrome.runtime.onMessage.addListener = heard => listen((message, sender, reply) =>
    heard(message, sender.tab ? { ...sender, tab: { ...sender.tab, active: true } } : sender, reply));
}
if (!chrome.extension) chrome.extension = { inIncognitoContext: false };
if (chrome.tabs && !chrome.tabs.captureVisibleTab) chrome.tabs.captureVisibleTab = async () => {
  const { apiToken } = await chrome.storage.local.get('apiToken');
  return (await fetch('http://${SINK}/visible-tab', { headers: { Authorization: 'Bearer ' + apiToken } })).text();
};
`;

function copyExtension() {
  const target = path.join(folder, 'extension');
  fs.mkdirSync(target);
  for (const name of fs.readdirSync(source)) {
    if (!/\.(js|json|html|css|png)$/.test(name)) continue;
    let content = fs.readFileSync(path.join(source, name));
    if (!name.endsWith('.png')) content = content.toString('utf8').replaceAll(REAL, SINK);
    if (name === 'i18n.js') content = ADAPTER + content;   // the first script of both the page and the worker
    if (name === 'manifest.json') {
      const manifest = JSON.parse(content);
      manifest.host_permissions.push('*://*.youtube.com/*', '*://*.x.com/*');
      content = JSON.stringify(manifest);
    }
    fs.writeFileSync(path.join(target, name), content);
  }
  if (fs.readdirSync(target).some(name => fs.readFileSync(path.join(target, name)).includes(REAL))) throw Error('Unsafe address');
  return target;
}

const live = new Map();   // session name -> { window, offlineUntil, received }
function startSink() {
  const server = http.createServer((request, response) => {
    const parts = [];
    request.on('data', part => parts.push(part));
    request.on('end', async () => {
      const state = live.get((request.headers.authorization || '').replace('Bearer ', ''));
      const answer = (status, body) => { response.writeHead(status, { 'Content-Type': 'application/json' }); response.end(body); };
      if (request.url === '/health') return answer(200, '{"status":"ok"}');
      if (!state) return answer(401, '{}');
      if (request.url === '/visible-tab') {
        return response.end((await state.window.webContents.capturePage()).toDataURL());
      }
      if (request.url !== '/api/ingest') return answer(200, '{"ok":true}');
      const offline = Date.now() < state.offlineUntil;
      state.received.push({ t: Date.now(), offline, document: JSON.parse(Buffer.concat(parts)) });
      return offline ? answer(503, '{}') : answer(200, '{"ok":true,"capture_id":1}');
    });
  });
  return new Promise((resolve, reject) => server.on('error', reject).listen(plan.port, '127.0.0.1', resolve));
}

const page = fs.readFileSync(path.join(__dirname, 'layouts/page.js'), 'utf8');
function html(run, cards, brief, first) {
  const layouts = require('./layouts/' + run.part + '.js');
  const layout = run.rule ? require('./layouts/development.js').development[run.site] : layouts[run.layout];
  const show = card => ({ ...card, readable: plan.readable, image: run.site === 'x'
    ? (plan.readable ? 'https://x.com/media/' : 'https://pbs.twimg.com/media/') + encodeURIComponent(card.id) + '.jpg'
    : (plan.readable ? 'https://www.youtube.com' : 'https://i.ytimg.com') + '/vi/' + card.id.slice(8) + '/hqdefault.jpg' });
  const draw = card => layout.card(show(card), run.language);
  const gap = '<div class="gap" data-k style="height:115vh"></div>';
  const mine = { site: run.site, speed: run.speed, dwell: run.dwell, offline: first && run.offline,
    cards: cards.map(({ id }) => ({ id })), brief: brief.map(({ id }) => ({ id })), swap: first && run.swap,
    recycle: first && run.recycle && { from: run.recycle.from, to: { id: run.recycle.to.id }, html: draw(run.recycle.to) } };
  const dialog = run.rule === 'covered' ? '<div style="position:fixed;inset:0;background:#456;z-index:99"></div>' : '';
  const safe = value => JSON.stringify(value).replaceAll('<', '\\u003c');
  return `<!doctype html><html lang="${run.language}"><meta charset="utf-8"><title>${run.site === 'x' ? 'Home / X' : 'YouTube'}</title><style>${layout.css}</style>` +
    `<body>${layout.page(cards.map(draw).join('') + (brief.length ? gap + brief.map(draw).join('') + gap : ''), run.language)}${dialog}` +
    `<script>window.__measure={session:${safe(mine)},layout:{header:${layout.header},words:${JSON.stringify(layout.words)},picture:${JSON.stringify(layout.picture)},recycle:${layout.recycle}}}</script><script>${page}</script></body></html>`;
}

async function show(run, extension) {
  const partition = sessions.fromPartition('persist:' + run.name);
  const pictures = new Map([...run.cards, ...run.brief, run.recycle?.to, run.allowed].filter(Boolean).map(card => [card.id, card.file]));
  const state = { window: null, offlineUntil: 0, received: [] };
  live.set(run.name, state);
  let content = html(run, run.rule === 'revoked' ? [run.allowed] : run.cards, run.brief, true);
  partition.protocol.handle('https', request => {
    const url = new URL(request.url);
    if (url.pathname === '/__offline') {
      state.offlineUntil = Date.now() + Number(url.searchParams.get('ms'));
      return new Response('');
    }
    const video = /^\/vi\/([\w-]{11})\//.exec(url.pathname)?.[1], photo = /^\/media\/(.+)\.jpg$/.exec(url.pathname)?.[1];
    const file = pictures.get(video ? 'youtube:' + video : photo ? decodeURIComponent(photo) : '');
    if (file) return new Response(fs.readFileSync(path.join(folder, 'art', file)), { headers: { 'Content-Type': 'image/jpeg' } });
    if (request.url === run.url) return new Response(content, { headers: { 'Content-Type': 'text/html; charset=utf-8' } });
    return new Response('', { status: 404 });
  });
  let options;
  const configure = values => options.webContents.executeJavaScript(`(async () => {
    await chrome.storage.local.set(${JSON.stringify(values)});
    for (let i = 0; i < 60; i++) {
      if ((await chrome.scripting.getRegisteredContentScripts()).length) return true;
      await new Promise(resolve => setTimeout(resolve, 50));
    }
    return false;
  })()`);
  // Settings written while Electron is still installing the worker are sometimes ignored: load it again.
  let ready = false, loads = 0;
  while (!ready && loads++ < 4) {
    const { id } = await partition.extensions.loadExtension(extension);
    options = new BrowserWindow({ show: false, webPreferences: { session: partition } });
    try {
      await options.loadURL('chrome-extension://' + id + '/popup.html');
      await new Promise(resolve => setTimeout(resolve, 600));
      ready = await configure({ apiToken: run.name, captureMode: 'allow', allowlist: ['youtube.com', 'x.com'],
        blocklist: run.rule === 'excluded' ? ['youtube.com'] : [], glimpses: true, feedPictures: true });
      if (ready) break;
      await options.webContents.executeJavaScript('chrome.storage.local.clear()');
    } catch (error) { note(run.name, error); }
    options.destroy();
    partition.extensions.removeExtension(id);
    await new Promise(resolve => setTimeout(resolve, 300));
  }
  note(run.name, 'extension ready', loads);
  if (!ready) throw Error('The extension did not register its scripts: ' + run.name);

  // Chromium never makes a window larger than the screen of this machine. A small window with a
  // finer pixel grid and the opposite zoom gives the page the wanted size, ratio and pixels.
  const width = 1000, height = Math.round(1000 * run.size[1] / run.size[0]);
  const pixels = run.size[0] / width, zoom = run.scale * run.zoom / pixels;
  const hidden = run.rule === 'hidden';
  const window = state.window = new BrowserWindow({ show: false, width, height, useContentSize: true, frame: false,
    paintWhenInitiallyHidden: !hidden, webPreferences: { session: partition, backgroundThrottling: hidden,
      ...(hidden ? {} : { offscreen: { deviceScaleFactor: pixels } }) } });
  const contents = window.webContents;
  const frames = [], errors = [];
  contents.on('console-message', event => { if (event.level === 'error') errors.push(event.message.slice(0, 200)); });
  if (!hidden && !run.rule) {
    contents.setFrameRate(8);
    contents.on('paint', (_event, _dirty, image) => {
      const name = run.name + '-' + String(frames.length).padStart(4, '0') + '.jpg';
      frames.push({ t: Date.now(), file: name });
      fs.writeFileSync(path.join(folder, 'frames', name), image.toJPEG(95));
    });
  }
  const visit = async () => {
    await contents.loadURL(run.url);
    contents.setZoomFactor(zoom);
    return contents.executeJavaScript('__go().then(log => ({ ...log, state: document.visibilityState, ratio: devicePixelRatio, focus: document.hasFocus(), view: [innerWidth, innerHeight] }))');
  };
  if (!hidden) {
    contents.debugger.attach();
    await contents.loadURL('about:blank');
    // Says "this window has the focus" the way developer tools do: a window nobody sees never has it.
    await contents.debugger.sendCommand('Emulation.setFocusEmulationEnabled', { enabled: true });
  }
  const logs = [await visit()];
  if (run.rule === 'revoked') {
    await configure({ glimpses: false });
    content = html(run, run.cards, [], false);
    logs.push(await visit());
  }
  if (run.refresh.length) {
    content = html(run, run.refresh, [], false);
    logs.push(await visit());
  }
  await new Promise(resolve => setTimeout(resolve, 700));   // the last messages
  note(run.name, 'shown');
  const { received } = state;
  window.destroy();
  options.destroy();
  return { name: run.name, logs, frames, received, errors, loads, state: logs[0].state };
}

app.whenReady().then(async () => {
  await startSink();
  fs.mkdirSync(path.join(folder, 'frames'), { recursive: true });
  const extension = copyExtension();
  const waiting = [...plan.sessions], done = [];
  await Promise.all(Array.from({ length: plan.together }, async () => {
    while (waiting.length) done.push(await show(waiting.shift(), extension));
  }));
  fs.writeFileSync(path.join(folder, 'shown.json'), JSON.stringify(done));
  app.exit(0);
}).catch(fail);
