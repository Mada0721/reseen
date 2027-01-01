/**
 * Items of real public pages, without an account, in a browser without a window and with a new profile.
 *
 *   node tests/measure/recovery/sites/live.cjs chrome|edge [report.json] [part of an address]
 *
 * A banner is refused when it offers to; nothing is accepted, no block is worked around: a page that
 * refuses is reported as such. What the extension sends stays on this computer, in a small server of
 * the test. The links a person could see are counted by the page itself, without the extension's code.
 */
const fs = require('node:fs');
const { session, settled, on } = require('./measure.cjs');
const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));

const PAGES = [
  ['news', 'fr', 'https://www.lemonde.fr/'], ['news', 'en', 'https://www.bbc.com/news'], ['news', 'fr', 'https://www.franceinfo.fr/'],
  ['news', 'en', 'https://www.theguardian.com/international'], ['news', 'en', 'https://www.npr.org/'], ['news', 'fr', 'https://www.rfi.fr/fr/'], ['links', 'fr', 'https://linuxfr.org/'],
  ['library', 'en', 'https://openlibrary.org/search?q=lighthouse'], ['links', 'en', 'https://news.ycombinator.com/'], ['links', 'en', 'https://lobste.rs/'],
  ['forum', 'en', 'https://meta.discourse.org/latest'], ['forum', 'fr', 'https://forum.ubuntu-fr.org/'],
  ['questions', 'en', 'https://stackoverflow.com/questions'], ['shop', 'fr', 'https://www.ikea.com/fr/fr/cat/tasses-et-mugs-18868/'],
  ['shop', 'en', 'https://books.toscrape.com/'], ['shop', 'fr', 'https://www.decathlon.fr/tous-les-sports/randonnee-trekking/sac-a-dos-randonnee'],
  ['recipes', 'fr', 'https://www.marmiton.org/recettes/recherche.aspx?aqt=soupe'], ['search', 'fr', 'https://fr.wikipedia.org/w/index.php?search=phare+breton&ns0=1&fulltext=1'],
  ['search', 'en', 'https://duckduckgo.com/html/?q=lighthouse+keeper'], ['video', 'fr', 'https://www.dailymotion.com/fr'], ['video', 'en', 'https://vimeo.com/channels/staffpicks'],
  ['social', 'en', 'https://mastodon.social/explore'], ['photos', 'en', 'https://www.flickr.com/explore'], ['code', 'en', 'https://github.com/trending'],
  ['films', 'fr', 'https://www.allocine.fr/film/aucinema/'], ['refused by its terms', 'en', 'https://www.reddit.com/r/lighthouse/'],
];
const REFUSE = /^(?:reject(?: all)?(?: cookies)?|refuse(?: all)?|decline(?: all)?|no,? thank(?:s| you)|i do not agree|i disagree|only (?:necessary|essential)(?: cookies)?|necessary cookies only|tout refuser|refuser(?: tout)?|tout rejeter|continuer sans accepter.*|refuser les cookies|je refuse|uniquement les cookies (?:essentiels|n[ée]cessaires))[\s→>]*$/i;

/** Links with a real title that are on screen, outside menus, as written in the page. */
const LOOK = `[...document.querySelectorAll('a[href]')].filter(a => {
  const text = (a.innerText || '').trim().replace(/\\s+/g, ' '), box = a.getBoundingClientRect(), url = new URL(a.href);
  if (text.length < 25 || !/^https?:$/.test(url.protocol) || a.closest('nav, footer, [role=navigation], [role=dialog], dialog')) return false;
  if (url.pathname === location.pathname && url.search === location.search) return false;
  if ([...a.parentElement.childNodes].some(n => n.nodeType === 3 && n.nodeValue.trim().length > 40)) return false;
  if (box.width < 10 || box.top < 0 || box.bottom > innerHeight || box.left < 0 || box.right > innerWidth) return false;
  const hit = document.elementFromPoint(box.left + box.width / 2, box.top + box.height / 2);
  return hit && (a.contains(hit) || hit.contains(a) && hit !== document.body && hit.parentElement !== document.body);
}).map(a => [a.href, (a.innerText || '').trim().replace(/\\s+/g, ' ').slice(0, 80)])`;
const bare = href => { const url = new URL(href); const named = [...url.searchParams.values()].find(value => /^https?:\/\//.test(value));
  return named && url.pathname.length < 5 ? bare(named) : url.hostname.replace(/^www\./, '') + url.pathname.replace(/\/ref=.*/, '').replace(/\/$/, '') + (/[?&](?:id|t|p|v|query)=([^&]+)/.exec(url.search)?.[0].slice(1) || ''); };

async function main() {
  const [name = 'chrome', report, only = ''] = process.argv.slice(2);
  const rows = [], save = () => report && fs.writeFileSync(report, JSON.stringify(rows, null, 1));
  await session(name, async ({ browser, received, configure, version, id }) => {
    console.error(version);
    for (const [kind, language, url] of PAGES.filter(page => page[2].includes(only))) {
      const row = { kind, language, url };
      rows.push(row);
      received.length = 0;
      await configure({ ...on, allowlist: [new URL(url).hostname], blocklist: [] });
      const page = await browser.open();
      let status = 0;
      page.on('Network.responseReceived', ({ response, type }) => { if (type === 'Document' && !status) status = response.status; });
      try {
        await page.call('Network.enable');
        await page.call('Page.navigate', { url });
        await sleep(5000);
        const button = `[...document.querySelectorAll('button, a, [role=button]')].find(node => ${REFUSE}.test(node.innerText.trim()) && node.getClientRects().length)`;
        const refuse = `(() => { const no = ${button}; no?.click(); return no ? 'refused' : 'none found'; })()`;
        row.banner = await page.run(refuse);
        // Some banners are a page of their own, in a frame.
        for (const frame of (await browser.send('Target.getTargets')).targetInfos.filter(target => target.type === 'iframe')) {
          if (row.banner === 'refused') break;
          row.banner = await browser.attach(frame.targetId).then(inner => inner.run(refuse)).catch(() => row.banner);
        }
        for (let i = 0; i < 20 && row.banner !== 'refused'; i++) { await sleep(150); if (i === 10) row.banner = await page.run(refuse); }
        await sleep(2500);
        row.secret_field = await page.run(`Boolean(document.querySelector('input[type="password"], input[autocomplete^="cc-"]'))`);
        await page.call('Profiler.enable');
        await page.call('Profiler.start');
        const seen = new Map();
        for (let i = 0; i < 7; i++) {
          await sleep(1300);
          for (const [href, text] of await page.run(LOOK)) seen.set(bare(href), text);
          await sleep(500);
          await page.run('scrollBy(0, innerHeight * 0.7)');
        }
        await settled(received);
        const { profile } = await page.call('Profiler.stop');
        const nodes = new Map(profile.nodes.map(node => [node.id, node])), ours = new Set();
        const visit = (node, inside) => { const mine = inside || node.callFrame.url.includes(id); if (mine) ours.add(node.id); for (const child of node.children || []) visit(nodes.get(child), mine); };
        visit(profile.nodes[0], false);
        const spent = profile.samples.reduce((sum, node, i) => sum + (ours.has(node) ? profile.timeDeltas[i] : 0), 0) / 1000;
        const items = received.filter(doc => doc.metadata.exposure), linked = items.filter(doc => doc.metadata.link !== 'page');
        const kept = new Set(linked.map(doc => bare(doc.url)));
        const missed = [...seen].filter(([key]) => !kept.has(key));
        Object.assign(row, { status, title: (await page.run('document.title')).slice(0, 60), links_seen: seen.size, of_them_kept: seen.size - missed.length, items: linked.length,
          without_link: items.length - linked.length, pictures: linked.filter(doc => doc.feed_picture).length, ms: Math.round(spent),
          missed: missed.slice(0, 12), examples: linked.map(doc => [doc.title.slice(0, 90), doc.url]) , vague: items.filter(doc => doc.metadata.link === 'page').slice(0, 5).map(doc => doc.content.slice(0, 160)) });
      } catch (error) { row.error = String(error).slice(0, 200); }
      console.error([kind, language, url, status, row.banner, `seen ${row.links_seen} kept ${row.of_them_kept} items ${row.items} page-only ${row.without_link} pictures ${row.pictures} ${row.ms} ms`, row.secret_field ? 'has a password field' : '', row.error || ''].join(' | '));
      await browser.send('Target.closeTarget', { targetId: page.targetId });
      save();
    }
  });
  save();
}

main().catch(error => { console.error(error); process.exitCode = 1; });
