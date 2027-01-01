/**
 * From the page to the memory: items of sites without rules of their own go through the real service,
 * with an empty temporary memory, and are found again with their own address and picture.
 *
 *   RESEEN_TEST_PORT=47985 node tests/measure/recovery/sites/service.cjs [chrome|edge]
 */
const fs = require('node:fs'), os = require('node:os'), path = require('node:path');
const { Browser, Service, until, sleep } = require('../../../../browser-extension/tests/live-feed.cjs');
const { awake, tab, read, copyExtension, on, png } = require('./measure.cjs');
const sites = require('./pages.js');
const PORT = Number(process.env.RESEEN_TEST_PORT || 0);

async function main() {
  if (!PORT || PORT === 47891) throw new Error('Set RESEEN_TEST_PORT to a free port, never the one of the installed app.');
  const folder = fs.mkdtempSync(path.join(os.tmpdir(), 'reseen-sites-')), data = path.join(folder, 'data');
  fs.mkdirSync(data);
  fs.writeFileSync(path.join(data, 'config.json'), JSON.stringify({ api_port: PORT, capture_enabled: false, event_capture_enabled: false,
    clipboard_enabled: false, connector_file_enabled: false, visual_search_enabled: false, feed_pictures_enabled: true }));
  const service = new Service(data), browser = new Browser(process.argv[2] || 'chrome', folder), report = {};
  try {
    await service.start();
    const { key } = await service.ask('/api/settings/privacy/extension-key');
    const { id } = await browser.send('Extensions.loadUnpacked', { path: copyExtension(folder, PORT) });
    const worker = await awake(browser, id);
    let paired = false;
    worker.run(`fetch('http://127.0.0.1:${PORT}/api/ingest/pair-check', { method: 'POST', headers: { Authorization: 'Bearer ${key}' } }).then(r => r.status)`)
      .then(status => { paired = status === 200; }, () => {});
    const question = await until(async () => (await service.ask('/api/agents/programs')).questions[0]);
    await service.ask('/api/agents/programs/' + question.id, { allowed: true });
    await until(() => paired);
    const chosen = ['news grid', 'shop grid', 'forum table', 'two equal links'].map(kind => [kind, sites.development[kind]]);
    await worker.run(`chrome.storage.local.set(${JSON.stringify({ ...on, apiToken: key, allowlist: chosen.map(([, site]) => site.host), blocklist: [] })})`);
    await until(() => worker.run('chrome.scripting.getRegisteredContentScripts().then(list => list[0].matches.length)').then(count => count === chosen.length));
    let html = '';
    const page = await tab(browser, () => html), all = [];
    for (const [kind, site] of chosen) {
      const built = sites.build(kind, site);
      html = built.html;
      all.push([kind, site, built]);
      await page.call('Page.navigate', { url: 'https://' + site.host + '/list' });
      await read(page, 2000);
      await sleep(3000);
    }
    const saved = await service.saved();   // The page itself is stored too, as one document: only its items are counted.
    for (const [kind, site, { items }] of all) {
      const row = report[kind] = { items: items.length, stored: 0, own_address: 0, picture: 0, right_picture: 0, found: 0, twice: 0 };
      for (const item of items) {
        const mine = saved.filter(entry => entry.metadata.exposure && entry.metadata.domain === site.host && entry.ocr_text.includes(item.mark));
        if (!mine.length) continue;
        row.stored++;
        if (mine.length > 1) row.twice++;
        if (item.url && mine[0].url === item.url && mine[0].metadata.item_key === 'web:' + item.url) row.own_address++;
        const picture = await service.picture(mine[0].id);
        if (picture) {
          row.picture++;
          const got = await page.run(`(async () => { const i = new Image(); i.src = ${JSON.stringify(picture)}; await i.decode();
            const c = document.createElement('canvas').getContext('2d'); c.drawImage(i, 0, 0); return [...c.getImageData(15, 15, 1, 1).data].slice(0, 3); })()`);
          if (got.every((value, i) => Math.abs(value - png(item.mark).colour[i]) < 14)) row.right_picture++;
        }
        const { results } = await service.ask('/api/search', { query: item.mark, mode: 'text', limit: 5 });
        if (results.some(hit => hit.url === mine[0].url)) row.found++;
      }
    }
  } finally {
    await browser.close().catch(() => {});
    await service.stop();
    fs.rmSync(folder, { recursive: true, force: true, maxRetries: 30, retryDelay: 500 });
  }
  console.log(JSON.stringify(report, null, 1));
}

main().catch(error => { console.error(error); process.exitCode = 1; });
