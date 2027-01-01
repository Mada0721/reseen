/**
 * Items of any site, in a real browser without a window, with a new profile and the real extension.
 *
 *   node tests/measure/recovery/sites/measure.cjs development|held_out|fresh|refused|speed|heavy [chrome|edge]
 *
 * Every page is made here (pages.js) and every request is answered here: nothing leaves the computer.
 * The memory is replaced by a small server that keeps what the extension sends. Differences with an
 * installed copy: the address of that server, and the site access written in a copy of the manifest.
 */
const fs = require('node:fs');
const http = require('node:http');
const os = require('node:os');
const path = require('node:path');
const zlib = require('node:zlib');
const { Browser, until, sleep } = require('../../../../browser-extension/tests/live-feed.cjs');
const sites = require('./pages.js');

const SOURCE = path.resolve(__dirname, '../../../../browser-extension');

function png(text) {
  const [r, g, b] = [...text].reduce(([x, y, z], c) => [(x * 31 + c.charCodeAt(0)) % 256, (y * 17 + c.charCodeAt(0)) % 256, (z * 7 + c.charCodeAt(0)) % 256], [9, 90, 170]);
  const [w, h] = [320, 200], raw = Buffer.alloc((w * 3 + 1) * h);
  for (let y = 0; y < h; y++) for (let x = 0; x < w; x++) raw.set([r, g, b], y * (w * 3 + 1) + 1 + x * 3);
  const chunk = (name, data) => {
    const body = Buffer.concat([Buffer.from(name), data]), out = Buffer.alloc(body.length + 8);
    out.writeUInt32BE(data.length); body.copy(out, 4); out.writeUInt32BE(zlib.crc32(body), body.length + 4);
    return out;
  };
  const head = Buffer.alloc(13); head.writeUInt32BE(w); head.writeUInt32BE(h, 4); head.set([8, 2, 0, 0, 0], 8);
  return { bytes: Buffer.concat([Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]), chunk('IHDR', head), chunk('IDAT', zlib.deflateSync(raw)), chunk('IEND', Buffer.alloc(0))]), colour: [r, g, b] };
}

/** A copy of the extension that talks to this port and already has the access a person gives. */
function copyExtension(folder, port) {
  const target = path.join(folder, 'extension');
  fs.cpSync(SOURCE, target, { recursive: true, filter: file => !/[\\/]tests/.test(file) });
  for (const file of ['background.js', 'popup.js']) {
    const name = path.join(target, file);
    fs.writeFileSync(name, fs.readFileSync(name, 'utf8').replaceAll('47891', port));
  }
  const manifest = JSON.parse(fs.readFileSync(path.join(target, 'manifest.json'), 'utf8'));
  manifest.host_permissions = [`http://127.0.0.1:${port}/*`, '*://*/*'];
  fs.writeFileSync(path.join(target, 'manifest.json'), JSON.stringify(manifest));
  return target;
}

/** The worker of the extension. One reached while the installation replaces it never answers: ask the next one. */
async function awake(browser, id) {
  for (let i = 0; i < 20; i++) {
    const worker = await browser.worker(id);
    if (await Promise.race([worker.run('1'), sleep(3000)]).catch(() => 0) === 1) return worker;
    await sleep(500);
  }
  throw new Error('The extension did not start.');
}

async function session(name, use) {
  const folder = fs.mkdtempSync(path.join(os.tmpdir(), 'reseen-sites-'));
  const received = [];
  const server = http.createServer((request, response) => {
    const parts = [];
    request.on('data', part => parts.push(part)).on('end', () => {
      if (request.url === '/api/ingest') received.push(JSON.parse(Buffer.concat(parts)));
      response.writeHead(200, { 'Content-Type': 'application/json' });
      response.end('{"ok":true,"capture_id":1}');
    });
  });
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
  const browser = new Browser(name, folder);
  try {
    const { id } = await browser.send('Extensions.loadUnpacked', { path: copyExtension(folder, server.address().port) });
    const worker = await awake(browser, id);
    // The worker may still be starting: ask again until the scripts of the page are registered as wanted.
    const configure = async values => {
      await until(() => worker.run(`chrome.storage.local.set(${JSON.stringify(values)}).then(() => chrome.storage.session.clear()).then(() => true)`));
      const wanted = JSON.stringify(values.allowlist.map(site => `*://*.${site.replace(/^www\./, '')}/*`));
      await until(() => worker.run(`chrome.scripting.getRegisteredContentScripts().then(list => JSON.stringify(list[0]?.matches))`).then(found => found === wanted));
    };
    // A new browser is busy with itself for several seconds, more on a loaded computer: its answers to the extension
    // then take seconds. A person has a browser that is already open: wait until five answers in a row are quick.
    const quick = `(async () => { const start = Date.now(); await chrome.storage.local.get(null);
      await chrome.permissions.contains({ origins: ['https://a.example/*'] }); return Date.now() - start; })()`;
    const answer = () => Promise.race([worker.run(quick), sleep(2000).then(() => Infinity)]).catch(() => Infinity);
    for (let i = 0, calm = 0; i < 60 && calm < 5; i++) { calm = await answer() < 300 ? calm + 1 : 0; await sleep(300); }
    const version = (await browser.send('Browser.getVersion')).product;
    await use({ browser, worker, id, received, configure, version });
  } finally {
    await browser.close().catch(() => {});
    server.close();
    fs.rmSync(folder, { recursive: true, force: true, maxRetries: 30, retryDelay: 500 });
  }
}

/** A tab where every address is answered from here. */
async function tab(browser, html) {
  const page = await browser.open();
  page.asked = [];
  page.on('Fetch.requestPaused', ({ requestId, request, resourceType }) => {
    const url = new URL(request.url), picture = /^\/(.+)\.png$/.exec(url.pathname);
    page.asked.push(request.url);
    const [body, type] = picture ? [png(picture[1]).bytes, 'image/png'] : [Buffer.from(resourceType === 'Document' ? html() : ''), 'text/html; charset=utf-8'];
    page.call('Fetch.fulfillRequest', { requestId, responseCode: 200, body: body.toString('base64'),
      responseHeaders: [{ name: 'Content-Type', value: type }, { name: 'Access-Control-Allow-Origin', value: '*' }] }).catch(() => {});
  });
  await page.call('Fetch.enable', { patterns: [{ urlPattern: '*' }] });
  return page;
}

/** Scrolls to the end, one step after the other, as a person who looks at each screen. */
async function read(page, dwell = 900) {
  await sleep(600);
  const steps = await page.run('Math.ceil((document.documentElement.scrollHeight - innerHeight) / (innerHeight * 0.6))');
  await sleep(dwell);
  for (let i = 0; i < Math.min(steps, 40); i++) {
    await page.run('scrollBy(0, innerHeight * 0.6)');
    await sleep(dwell);
  }
  await sleep(800);
}

/** Waits for what is still on its way, so that a page is not credited to the next one. */
async function settled(received) {
  for (let i = 0, count = -1, still = 0; i < 40 && still < 6; i++) {
    still = received.length === count ? still + 1 : 0;
    count = received.length;
    await sleep(250);
  }
}

async function colour(blank, jpeg) {
  return blank.run(`(async () => { const i = new Image(); i.src = 'data:image/jpeg;base64,${jpeg}'; await i.decode();
    const c = document.createElement('canvas').getContext('2d'); c.drawImage(i, 0, 0); return [...c.getImageData(15, 15, 1, 1).data].slice(0, 3); })()`);
}

const on = { apiToken: 'measure', captureMode: 'allow', glimpses: true, allItems: true, feedPictures: true };

async function kinds(set, name) {
  const rows = {};
  await session(name, async ({ browser, received, configure, version }) => {
    let html = '';
    const blank = await browser.open(), page = await tab(browser, () => html);   // The last tab opened is the active one.
    // The first page only warms the browser up: it is read again and counted then.
    const list = Object.entries(sites[set]);
    for (const [kind, site] of [list[0], ...list]) {
      const built = sites.build(kind, site);
      html = built.html;
      received.length = 0;
      await configure({ ...on, allowlist: [site.host], blocklist: [] });
      await page.call('Page.navigate', { url: 'https://' + site.host + '/list' });
      await read(page);
      await settled(received);
      const sent = received.filter(doc => doc.metadata.exposure);
      const row = rows[kind] = { items: built.items.length, right: 0, wrong: 0, page_only: 0, missed: 0, extra: 0, pictures: 0, wrong_pictures: 0 };
      const used = new Set();
      for (const item of built.items) {
        // The document of an item is the one named after it; another that merely mentions it is not.
        const mine = sent.filter(doc => doc.title.includes(item.mark) || (!built.items.some(other => doc.title.includes(other.mark)) && doc.content.includes(item.mark)));
        mine.forEach(doc => used.add(doc));
        const linked = mine.filter(doc => doc.metadata.link !== 'page');
        if (linked.some(doc => doc.url !== item.url)) { row.wrong++; (row.examples ||= []).push([item.url, linked.find(doc => doc.url !== item.url).url]); }
        else if (linked.length) row.right++;
        else if (mine.length) row.page_only++;
        else row.missed++;
        const picture = mine.find(doc => doc.feed_picture);
        if (picture) {
          const got = await colour(blank, picture.feed_picture.jpeg), wanted = png(item.mark).colour;
          row[got.every((value, i) => Math.abs(value - wanted[i]) < 12) ? 'pictures' : 'wrong_pictures']++;
        }
      }
      const extra = sent.filter(doc => !used.has(doc));
      row.extra = extra.length;
      if (extra.length) row.extras = extra.slice(0, 3).map(doc => [doc.title, doc.url]);
      row.expected = site.nothing ? 'nothing' : built.items[0].url ? 'link' : 'no link';
      row.with_picture = site.picture;
    }
    rows.version = version;
  });
  return rows;
}

async function refused(name) {
  const rows = {};
  await session(name, async ({ browser, received, configure }) => {
    let html = '';
    const page = await tab(browser, () => html);
    for (const [kind, { host, path: where, items, extra = '', none, allowed = true }] of Object.entries(sites.refused)) {
      const built = none ? { html: `<!doctype html><meta charset="utf-8"><style>${sites.BASE}</style>${sites.chrome('en', '<p>Nothing here.</p>')}` } : sites.build(kind, sites.development[items]);
      html = built.html.replace('</main>', extra + '</main>');
      received.length = 0;
      page.asked.length = 0;
      await configure({ ...on, allowlist: allowed ? [host] : ['another.example'], blocklist: [] });
      await page.call('Page.navigate', { url: 'https://' + host + where });
      await read(page, 700);
      await settled(received);
      const pictures = page.asked.filter(url => url.endsWith('.png'));
      rows[kind] = { items: received.filter(doc => doc.metadata.exposure).length, pages: received.filter(doc => !doc.metadata.exposure).length, pictures_asked_again: pictures.length - new Set(pictures).size };
    }
  });
  return rows;
}

/** How long an item must stay on screen to be kept. */
async function speed(name) {
  const rows = {};
  await session(name, async ({ browser, received, configure }) => {
    const site = sites.development['news grid'], built = sites.build('speed', site, 60);
    const page = await tab(browser, () => built.html);
    for (const dwell of [150, 300, 450, 600, 1000]) {
      received.length = 0;
      await configure({ ...on, allowlist: [site.host], blocklist: [] });
      await page.call('Page.navigate', { url: 'https://' + site.host + '/list?q=' + dwell });
      await read(page, dwell);
      const kept = new Set(received.filter(doc => doc.metadata.exposure).map(doc => doc.url));
      rows[dwell + ' ms per screen'] = `${built.items.filter(item => kept.has(item.url)).length} of ${built.items.length}`;
    }
  });
  return rows;
}

/** A page of 500 items scrolled quickly for ten seconds, with and without the extension. */
async function heavy(name) {
  const rows = {};
  await session(name, async ({ browser, received, configure, id }) => {
    const site = sites.development['news grid'], built = sites.build('heavy', site, 500);
    for (const enabled of [false, true]) {
      received.length = 0;
      const page = await tab(browser, () => built.html);
      await configure({ ...on, glimpses: enabled, allowlist: enabled ? [site.host] : ['another.example'], blocklist: [] });
      await sleep(500);
      await page.call('Page.navigate', { url: 'https://' + site.host + '/list' });
      await sleep(3000);
      await page.call('Profiler.enable');
      await page.call('Profiler.start');
      const frames = await page.run(`(async () => { const gaps = [], end = performance.now() + 10000; let last = performance.now();
        while (performance.now() < end) { await new Promise(requestAnimationFrame); const now = performance.now(); gaps.push(now - last); last = now; scrollBy(0, 40); }
        gaps.sort((a, b) => a - b); return { frames: gaps.length, p99: gaps[Math.floor(gaps.length * .99)], longest: gaps.at(-1) }; })()`);
      const { profile } = await page.call('Profiler.stop');
      const nodes = new Map(profile.nodes.map(node => [node.id, node])), ours = new Set();
      const visit = (node, inside) => {
        const mine = inside || node.callFrame.url.includes(id);
        if (mine) ours.add(node.id);
        for (const child of node.children || []) visit(nodes.get(child), mine);
      };
      visit(profile.nodes[0], false);
      let spent = 0, turn = 0, longest = 0;
      profile.samples.forEach((node, i) => {
        if (ours.has(node)) { spent += profile.timeDeltas[i]; turn += profile.timeDeltas[i]; longest = Math.max(longest, turn); } else turn = 0;
      });
      await page.call('HeapProfiler.collectGarbage');
      const { metrics } = await page.call('Performance.getMetrics');
      const heap = metrics.find(metric => metric.name === 'JSHeapUsedSize').value;
      const saved = received.filter(doc => doc.metadata.exposure).length;
      rows[enabled ? 'with' : 'without'] = { frames: frames.frames, frame_p99_ms: Math.round(frames.p99), longest_frame_ms: Math.round(frames.longest),
        extension_ms: Math.round(spent / 1000), longest_turn_ms: Math.round(longest / 1000), heap_mb: Math.round(heap / 1e5) / 10, saved,
        ...(saved && { ms_per_item: Math.round(spent / 100 / saved) / 10 }) };
      await browser.send('Target.closeTarget', { targetId: page.targetId });
    }
  });
  return rows;
}

const [what = 'development', name = 'chrome'] = process.argv.slice(2);
const run = { refused, speed, heavy }[what] || (browser => kinds(what, browser));
if (require.main === module) run(name).then(rows => console.log(JSON.stringify(rows, null, 1).replace(/\n\s{2,}/g, ' ')), error => { console.error(error); process.exitCode = 1; });
else module.exports = { session, awake, tab, read, settled, copyExtension, on, png };
