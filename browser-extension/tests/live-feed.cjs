/**
 * The whole chain on the public YouTube site, without an account: a real browser with a new
 * profile, the real extension, an isolated service on its own port.
 *
 *   RESEEN_TEST_PORT=47971 node browser-extension/tests/live-feed.cjs [chrome|edge] [folder for the report]
 *
 * X refuses browsers without a window. Its page is replaced by one with the same structure and
 * the answers its image server gives, and is counted apart. The site access that a person grants
 * in the popup is written in a copy of the manifest. Nothing is signed in and the profile is removed.
 */
const { spawn } = require('node:child_process');
const crypto = require('node:crypto');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');

const ROOT = path.resolve(__dirname, '../..');
const PORT = Number(process.env.RESEEN_TEST_PORT || 0);
const BROWSERS = {
  chrome: 'C:/Program Files/Google/Chrome/Application/chrome.exe',
  edge: 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',
};
const PAGES = ['https://www.youtube.com/results?search_query=NASA+Artemis',
  'https://www.youtube.com/watch?v=dQw4w9WgXcQ', 'https://www.youtube.com/@NASA/videos',
  'https://www.youtube.com/results?search_query=Banksy'];
const step = text => process.stderr.write(new Date().toISOString().slice(11, 19) + ' ' + text + '\n');
const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));
async function until(check, ms = 60000) {
  for (const end = Date.now() + ms; Date.now() < end; await sleep(200)) {
    const value = await Promise.resolve().then(check).catch(() => null);
    if (value) return value;
  }
  throw new Error('Timed out: ' + check);
}

/** Resolves when this process has ended, after asking it to stop, or after stopping it. */
async function end(process, ask, ms) {
  if (process.exitCode !== null || process.signalCode !== null) return;
  const ended = new Promise(resolve => process.once('exit', resolve));
  const timer = setTimeout(() => process.kill(), ms);
  ask();
  await ended;
  clearTimeout(timer);
}

// ── Isolated service ─────────────────────────────────────────────────────────
class Service {
  constructor(folder) { this.folder = folder; this.key = crypto.randomBytes(36).toString('base64url'); }
  async start() {
    const python = process.env.RESEEN_PYTHON || path.join(ROOT, '.venv/Scripts/python.exe');
    this.process = spawn(python, [path.join(ROOT, 'daemon/main.py')], { cwd: ROOT, windowsHide: true,
      stdio: ['pipe', 'ignore', 'ignore'],
      env: { ...process.env, RESEEN_DATA: this.folder, RESEEN_LAUNCH: 'stdin', HF_HUB_OFFLINE: '1' } });
    this.process.stdin.write(JSON.stringify({ key: this.key }) + '\n');
    await until(async () => (await this.ask('/api/status')).capture_enabled === false, 90000);
  }
  /** The window is gone: the service stops by itself. */
  stop() { return end(this.process, () => this.process.stdin.end(), 15000); }
  async ask(route, body, method = body ? 'POST' : 'GET') {
    const response = await fetch(`http://127.0.0.1:${PORT}${route}`, { method,
      headers: { Authorization: `Bearer ${this.key}`, 'Content-Type': 'application/json' },
      body: body && JSON.stringify(body) });
    if (!response.ok) throw new Error(route + ' ' + response.status);
    return response.json();
  }
  /** Saved items with their picture and the page they were seen on. */
  async saved() {
    const { captures } = await this.ask('/api/captures?limit=1000');
    return Promise.all(captures.map(async row => {
      const full = await this.ask('/api/captures/' + row.id);
      return { ...full, metadata: JSON.parse(full.source_metadata) };
    }));
  }
  async picture(id) {
    const response = await fetch(`http://127.0.0.1:${PORT}/api/captures/${id}/thumbnail`,
      { headers: { Authorization: `Bearer ${this.key}` } });
    return response.ok ? `data:${response.headers.get('content-type')};base64,` +
      Buffer.from(await response.arrayBuffer()).toString('base64') : null;
  }
}

// ── Browser, driven through a private pipe ───────────────────────────────────
class Browser {
  constructor(name, folder) {
    this.process = spawn(BROWSERS[name], ['--headless=new', '--remote-debugging-pipe',
      '--enable-unsafe-extension-debugging', '--no-first-run', '--no-default-browser-check', '--disable-sync',
      '--mute-audio', '--window-size=1440,1000', '--lang=en-US', '--user-data-dir=' + path.join(folder, 'profile'),
      'about:blank'], { stdio: ['ignore', 'ignore', 'ignore', 'pipe', 'pipe'], windowsHide: true });
    this.waiting = new Map();
    this.listeners = new Set();
    this.count = 0;
    let text = '';
    this.process.stdio[4].setEncoding('utf8').on('data', part => {
      const messages = (text + part).split('\0');
      text = messages.pop();
      for (const message of messages.map(JSON.parse)) {
        const call = this.waiting.get(message.id);
        this.waiting.delete(message.id);
        if (!call) this.listeners.forEach(listener => listener(message));
        else if (message.error) call.reject(new Error(call.method + ': ' + message.error.message));
        else call.resolve(message.result);
      }
    });
  }
  send(method, params = {}, sessionId) {
    const id = ++this.count;
    this.process.stdio[3].write(JSON.stringify({ id, method, params, sessionId }) + '\0');
    return new Promise((resolve, reject) => {
      this.waiting.set(id, { resolve, reject, method });
      setTimeout(() => reject(new Error(method + ': no answer')), 30000).unref();
    });
  }
  async attach(targetId) {
    const { sessionId } = await this.send('Target.attachToTarget', { targetId, flatten: true });
    const call = (method, params) => this.send(method, params, sessionId);
    return { call, sessionId, targetId, on: (method, react) => this.listeners.add(message => {
      if (message.sessionId === sessionId && message.method === method) react(message.params);
    }), async run(expression) {
      const { result, exceptionDetails } = await call('Runtime.evaluate',
        { expression, awaitPromise: true, returnByValue: true });
      if (exceptionDetails) throw new Error(exceptionDetails.exception?.description || exceptionDetails.text);
      return result.value;
    } };
  }
  async open(url) {
    const { targetId } = await this.send('Target.createTarget', { url: 'about:blank' });
    const page = await this.attach(targetId);
    await page.call('Emulation.setFocusEmulationEnabled', { enabled: true });
    await page.call('Performance.enable');
    await page.call('Page.enable');
    if (url) await page.call('Page.navigate', { url });
    return page;
  }
  async worker(id) {
    return this.attach((await until(async () => (await this.send('Target.getTargets')).targetInfos
      .find(target => target.type === 'service_worker' && target.url.includes(id)))).targetId);
  }
  close() { return end(this.process, () => this.send('Browser.close').catch(() => {}), 10000); }
}

// ── What a person sees, read without any code of the extension ───────────────
const LOOK = `(() => {
  const cards = new Map();
  for (const img of document.querySelectorAll('a[href*="/watch?v="] img, a[href*="/shorts/"] img')) {
    const id = /[?&/](?:v=|shorts\\/)([\\w-]{11})/.exec(img.closest('a').href)?.[1];
    if (!id || id === new URL(location.href).searchParams.get('v') || !/ytimg\\.com\\/(?:vi|an)/.test(img.src)) continue;
    const { left, top, right, bottom, width, height } = img.getBoundingClientRect();
    const shown = Math.max(0, Math.min(bottom, innerHeight) - Math.max(top, 0)) *
      Math.max(0, Math.min(right, innerWidth) - Math.max(left, 0));
    const middle = document.elementFromPoint((left + right) / 2, Math.max(0, Math.min(innerHeight - 1, (top + bottom) / 2)));
    if (width < 64 || shown < width * height / 2 || !middle?.closest('a')) continue;
    cards.set(id, { id, whole: shown > width * height - 1 && img.complete && img.naturalWidth > 0,
      box: { x: left + scrollX, y: top + scrollY, width, height } });
  }
  return [...cards.values()];
})()`;

/** Same picture? Correlation of two images reduced to 24 by 14 grey points, 1 when identical.
 * What the shield painted black on the saved one is left out. */
const COMPARE = `async (saved, screens) => {
  const small = async source => {
    const img = new Image();
    img.src = source;
    await img.decode();
    const context = Object.assign(document.createElement('canvas'), { width: 24, height: 14 }).getContext('2d');
    context.drawImage(img, 0, 0, 24, 14);
    const { data } = context.getImageData(0, 0, 24, 14);
    return Array.from({ length: 336 }, (_, i) => data[4 * i] + data[4 * i + 1] + data[4 * i + 2]);
  };
  const alike = (left, right) => {
    const used = [...left.keys()].filter(i => left[i] > 6);
    const centre = list => { const mean = used.reduce((sum, i) => sum + list[i], 0) / used.length; return used.map(i => list[i] - mean); };
    const [a, b] = [centre(left), centre(right)];
    return a.reduce((sum, v, i) => sum + v * b[i], 0) / (Math.hypot(...a) * Math.hypot(...b) || 1);
  };
  const screen = await Promise.all(screens.map(small));
  return Promise.all(saved.map(async source => { const left = await small(source); return screen.map(right => alike(left, right)); }));
}`;

const X_PAGE = `<!doctype html><title>Home / X</title><style>body{margin:0;font:16px sans-serif}article{width:500px;padding:10px}
[data-testid=tweetPhoto]{position:relative;width:480px;height:270px}[data-testid=tweetPhoto] div{position:absolute;inset:0;background-size:cover;background-position:center}
[data-testid=tweetPhoto] img{position:absolute;inset:0;width:100%;height:100%;opacity:0;z-index:-1}</style>` + [1, 2].map(n => `
<article data-testid="tweet"><a href="/studio/status/10${n}"><time>1h</time></a><div data-testid="tweetText">Workshop picture</div>
<a href="/studio/status/10${n}/photo/1"><div data-testid="tweetPhoto"><div style='background-image:url("https://pbs.twimg.com/media/p${n}?format=jpg&name=small")'></div>
<img src="https://pbs.twimg.com/media/p${n}?format=jpg&amp;name=small"></div></a></article>`).join('');

async function main() {
  if (!PORT || PORT === 47891) throw new Error('Set RESEEN_TEST_PORT to a free port, never the one of the installed app.');
  const name = process.argv[2] || 'chrome';
  const output = process.argv[3];
  const folder = fs.mkdtempSync(path.join(os.tmpdir(), 'reseen-live-'));
  const data = path.join(folder, 'data'), extension = path.join(folder, 'extension');
  fs.mkdirSync(data);
  fs.writeFileSync(path.join(data, 'config.json'), JSON.stringify({ api_port: PORT, capture_enabled: false,
    event_capture_enabled: false, clipboard_enabled: false, connector_file_enabled: false,
    visual_search_enabled: true, feed_pictures_enabled: true }));
  fs.cpSync(path.join(__dirname, '..'), extension, { recursive: true, filter: file => !/[\\/]tests/.test(file) });
  for (const file of ['background.js', 'popup.js']) {
    const target = path.join(extension, file);
    fs.writeFileSync(target, fs.readFileSync(target, 'utf8').replaceAll('47891', PORT));
  }
  const manifest = JSON.parse(fs.readFileSync(path.join(extension, 'manifest.json'), 'utf8'));
  manifest.host_permissions = [`http://127.0.0.1:${PORT}/*`, '*://*.youtube.com/*', '*://*.x.com/*'];
  fs.writeFileSync(path.join(extension, 'manifest.json'), JSON.stringify(manifest));

  const service = new Service(data);
  const browser = new Browser(name, folder);
  const report = { browser: (await browser.send('Browser.getVersion')).product };
  try {
    step('service');
    await service.start();
    const { key } = await service.ask('/api/settings/privacy/extension-key');
    const { id } = await browser.send('Extensions.loadUnpacked', { path: extension });
    const worker = await browser.worker(id);
    const configure = values => worker.run(`chrome.storage.local.set(${JSON.stringify(values)})`);
    await configure({ apiToken: key, captureMode: 'allow', allowlist: ['youtube.com', 'x.com'], glimpses: true, feedPictures: true });
    await until(() => worker.run('chrome.scripting.getRegisteredContentScripts().then(list => list.length)'));

    step('consent question');
    // The app asks once which browser may use the pairing key: answered here with the key of the app.
    worker.run(`fetch('http://127.0.0.1:${PORT}/api/ingest/pair-check', { method: 'POST', headers: { Authorization: 'Bearer ${key}' } }).then(r => r.status)`)
      .then(status => { report.paired = status === 200; }, () => {});
    const question = await until(async () => (await service.ask('/api/agents/programs')).questions[0]);
    report.program = question.name || question.program || Object.keys(question).join();
    await service.ask('/api/agents/programs/' + question.id, { allowed: true });
    await until(() => report.paired);

    // The most private answer to the consent question of the site.
    const page = await browser.open(PAGES[0]);
    await until(() => page.run('document.querySelectorAll("a#video-title").length > 2'));
    await sleep(3000);
    report.consent = await page.run(`(() => { const no = [...document.querySelectorAll('button')]
      .find(button => button.innerText.trim() === 'Reject all'); no?.click(); return no ? 'refused' : 'not asked'; })()`);
    await sleep(4000);

    step('feeds');
    const seen = new Map();
    const look = async where => {
      for (const card of await page.run(LOOK)) {
        const known = seen.get(card.id) || { id: card.id, where };
        if (card.whole && !known.screen) {
          const shot = await page.call('Page.captureScreenshot', { format: 'jpeg', clip: { ...card.box, scale: 1 } });
          // The list can move while it loads: the reference must still be this card.
          const after = (await page.run(LOOK)).find(other => other.id === card.id);
          if (after?.whole && Math.abs(after.box.y - card.box.y) + Math.abs(after.box.x - card.box.x) < 1) known.screen = shot.data;
          else known.moved = true;
        }
        seen.set(card.id, known);
      }
    };
    // Time spent in the extension inside the page, drawing included.
    await page.call('Profiler.enable');
    await page.call('Profiler.start');
    const from = Date.now();
    for (const url of PAGES) {
      await page.call('Page.navigate', { url });
      await sleep(6000);
      for (let step = 0; step < 4; step++) {
        await look(url);
        await sleep(1500);
        await page.run('scrollBy({ top: innerHeight * 0.7, behavior: "smooth" })');
        await sleep(1500);
      }
    }
    await sleep(3000);
    const { profile } = await page.call('Profiler.stop');
    const nodes = new Map(profile.nodes.map(node => [node.id, node])), ours = new Set();
    const visit = (node, inside) => {
      const mine = inside || node.callFrame.url.includes(id);
      if (mine) ours.add(node.id);
      for (const child of node.children || []) visit(nodes.get(child), mine);
    };
    visit(profile.nodes[0], false);
    const spent = profile.samples.reduce((sum, node, i) => sum + (ours.has(node) ? profile.timeDeltas[i] : 0), 0) / 1000;
    const first = await service.saved();
    const pictures = first.filter(row => row.image_path).length;
    report.cost = { page_ms: Math.round(spent), seconds: Math.round((Date.now() - from) / 1000), saved: first.length, pictures,
      ms_per_saved: Math.round(spent / first.length * 10) / 10 };

    step('restart');
    // The service stops, cards appear, the service comes back.
    await service.stop();
    await page.run('scrollBy(0, innerHeight * 3)');
    await sleep(1500);
    await sleep(1000);
    const during = (await page.run(LOOK)).map(card => card.id).filter(card => !first.some(row => row.metadata.item_key === 'youtube:' + card));
    const started = Date.now();
    await service.start();
    report.restart_ms = Date.now() - started;
    await sleep(13000);   // A card still on screen is tried again every ten seconds.
    const back = await service.saved();
    report.restart = { kept_before: first.length, still_there: first.filter(row => back.some(other => other.id === row.id)).length,
      cards_during_stop: during.length, recovered: during.filter(card => back.some(row => row.metadata.item_key === 'youtube:' + card)).length };

    step('lost replies');
    // The answer of the service is lost after it saved.
    let lost = 0;
    worker.on('Fetch.requestPaused', async ({ requestId, responseStatusCode }) => {
      if (responseStatusCode === 200 && lost++ < 100) await worker.call('Fetch.failRequest', { requestId, errorReason: 'ConnectionReset' });
      else await worker.call('Fetch.continueRequest', { requestId });
    });
    await worker.call('Fetch.enable', { patterns: [{ urlPattern: `http://127.0.0.1:${PORT}/api/ingest`, requestStage: 'Response' }] });
    await page.run('scrollBy(0, innerHeight * 3)');
    await sleep(3000);
    await worker.call('Fetch.disable');
    await sleep(6000);
    const rows = await service.saved();
    const moments = rows.map(row => row.metadata.item_key + ' ' + row.timestamp);
    report.lost_replies = { lost, saved_meanwhile: rows.length - back.length, duplicates: moments.length - new Set(moments).size };

    step('comparison');
    // Links, pictures, and the right picture for each link.
    const cards = [...seen.values()];
    const row = card => rows.find(item => item.metadata.item_key === 'youtube:' + card.id && item.image_path) ||
      rows.find(item => item.metadata.item_key === 'youtube:' + card.id);
    const pictured = [];
    for (const card of cards.filter(item => item.screen)) {
      const item = row(card);
      const picture = item?.image_path && await service.picture(item.id);
      if (picture) pictured.push({ card, item, picture });
    }
    const blank = await browser.open();
    const scores = await blank.run(`(${COMPARE})(${JSON.stringify(pictured.map(pair => pair.picture))},
      ${JSON.stringify(pictured.map(pair => 'data:image/jpeg;base64,' + pair.card.screen))})`);
    const wrong = scores.map((line, i) => [line.indexOf(Math.max(...line)), i, line[i]]).filter(([best, i, own]) => best !== i && own < 0.9);
    report.cards = { visible: cards.length, links: cards.filter(row).length, wholly_visible: cards.filter(card => card.screen).length,
      moved_while_measured: cards.filter(card => card.moved && !card.screen).length,
      pictures: pictured.length, right_picture: pictured.length - wrong.length,
      lowest_match: Math.min(...scores.map((line, i) => Math.round(line[i] * 100) / 100)),
      right_address: cards.filter(card => row(card)?.url === 'https://www.youtube.com/watch?v=' + card.id).length };
    report.by_page = Object.fromEntries(PAGES.map(url => {
      const some = cards.filter(card => card.where === url);
      return [url, { visible: some.length, links: some.filter(row).length, whole: some.filter(card => card.screen).length,
        pictures: some.filter(card => pictured.some(pair => pair.card === card)).length }];
    }));
    report.missed = cards.filter(card => !row(card)).map(card => card.id + ' ' + card.where);
    report.without_picture = cards.filter(card => card.screen && row(card) && !row(card).image_path).map(card => card.id + ' ' + card.where);
    report.pages = [...new Set(rows.map(item => JSON.stringify(item.metadata.seen_on || null)))].map(text => JSON.parse(text));
    // Look at the doubtful pairs: the site may have changed a picture between the two readings.
    if (output) for (const [, i] of wrong) {
      fs.mkdirSync(output, { recursive: true });
      const { card, picture } = pictured[i];
      fs.writeFileSync(path.join(output, card.id + '-screen.jpg'), Buffer.from(card.screen, 'base64'));
      fs.writeFileSync(path.join(output, card.id + '-saved.webp'), Buffer.from(picture.split(',')[1], 'base64'));
    }
    report.words_on_pictures = rows.filter(item => item.image_path && item.ocr_text.split('\n').length > 2).length;

    step('search');
    // Search by title words and by a fragment of what was on screen, then forget.
    const sample = pictured.slice(0, 20);
    let byWords = 0, byPicture = 0;
    for (const { item, card } of sample) {
      const { results } = await service.ask('/api/recall/search', { query: item.ocr_text.split('\n')[1].split(' ').slice(0, 6).join(' '), limit: 5 });
      byWords += results.some(hit => hit.url === item.url);
    }
    await until(async () => (await service.ask('/api/visual/status')).pending === 0, Number(process.env.RESEEN_WAIT_INDEX || 120000)).catch(() => {});
    for (const { item, card } of sample) {
      const { results } = await service.ask('/api/visual/similar', { jpeg: card.screen });
      byPicture += results[0]?.url === item.url;
    }
    report.visual_index = await service.ask('/api/visual/status').then(({ state, indexed, pending }) => ({ state, indexed, pending }));
    report.search = { asked: sample.length, by_words_in_5: byWords, by_picture_first: byPicture };
    if (sample[0]) {
      const { item } = sample[0];
      for (const other of rows.filter(entry => entry.url === item.url)) await service.ask('/api/captures/' + other.id, undefined, 'DELETE');
      const { results } = await service.ask('/api/recall/search', { query: item.ocr_text.split('\n')[1], limit: 20 });
      report.deleted = { found_again: results.some(hit => hit.url === item.url), file_left: fs.existsSync(item.image_path) };
    }

    step('withdrawal');
    // Permission withdrawn: nothing more arrives.
    await configure({ glimpses: false, feedPictures: false });
    const before = (await service.saved()).length;
    await page.run('scrollTo(0, 0)');
    await sleep(4000);
    report.after_withdrawal = (await service.saved()).length - before;

    step('X replay');
    // X: its page structure and the answers of its image server, replayed.
    await configure({ glimpses: true, feedPictures: true });
    const colours = ['#00bb33', '#aa0044'];
    const images = await Promise.all(colours.map(colour => blank.run(`(() => { const c = document.createElement('canvas');
      c.width = 680; c.height = 383; const p = c.getContext('2d'); p.fillStyle = '${colour}'; p.fillRect(0, 0, 680, 383);
      return c.toDataURL('image/jpeg').split(',')[1]; })()`)));
    const x = await browser.open();
    x.on('Fetch.requestPaused', ({ requestId, request }) => {
      const url = new URL(request.url), photo = /^\/media\/p(\d)$/.exec(url.pathname);
      x.call('Fetch.fulfillRequest', url.hostname === 'pbs.twimg.com' && photo
        ? { requestId, responseCode: 200, body: images[photo[1] - 1], responseHeaders: [{ name: 'Content-Type', value: 'image/jpeg' },
          { name: 'Access-Control-Allow-Origin', value: request.headers.Origin || '*' }, { name: 'Vary', value: 'origin' }] }
        : { requestId, responseCode: 200, body: Buffer.from(url.pathname === '/home' ? X_PAGE : '').toString('base64'),
          responseHeaders: [{ name: 'Content-Type', value: 'text/html' }] });
    });
    await x.call('Fetch.enable', { patterns: [{ urlPattern: '*' }] });
    await x.call('Page.navigate', { url: 'https://x.com/home' });
    await sleep(4000);
    const posts = (await service.saved()).filter(item => item.metadata.exposure === 'post');
    const tint = await Promise.all(posts.map(async item => item.image_path && blank.run(`(async () => { const i = new Image();
      i.src = ${JSON.stringify(await service.picture(item.id))}; await i.decode(); const p = document.createElement('canvas').getContext('2d');
      p.drawImage(i, 0, 0); const [r, g] = p.getImageData(20, 20, 1, 1).data; return g > r ? '101' : '102'; })()`)));
    report.x_replay = { posts: 2, links: posts.length, right_picture: posts.filter((item, i) => item.url.endsWith('/' + tint[i])).length };

    console.log(JSON.stringify(report, null, 1));
    if (output) {
      fs.mkdirSync(output, { recursive: true });
      fs.writeFileSync(path.join(output, `live-feed-${name}.json`), JSON.stringify(report, null, 1));
    }
  } finally {
    await browser.close().catch(() => {});
    if (service.process) await service.stop();
    fs.rmSync(folder, { recursive: true, force: true, maxRetries: 10, retryDelay: 300 });
  }
}

if (require.main === module) main().catch(error => { console.error(error); process.exitCode = 1; });
else module.exports = { Browser, Service, until, sleep, ROOT, COMPARE };
