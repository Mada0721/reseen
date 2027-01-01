// Runs inside the synthetic page, as the site's own script would. Scrolls like a person and
// keeps an independent record of what was really displayed. It never talks to the extension.
(() => {
  const { session, layout } = window.__measure;
  delete window.__measure;
  const feed = document.getElementById('feed');
  const items = new Map([...feed.children].filter(node => node.dataset.k === undefined)
    .map((node, i) => [node, [...session.cards, ...session.brief][i].id]));
  const now = () => performance.timeOrigin + performance.now();
  const wait = ms => new Promise(resolve => setTimeout(resolve, ms));
  const log = { seen: [], moves: [], events: [] };
  window.__log = log;

  // 1: at least half of the words are displayed. 2: the whole picture is displayed.
  function share(node) {
    if (!node) return 0;
    const box = node.getBoundingClientRect();
    if (!box.width || !box.height) return 0;
    const width = Math.min(innerWidth, box.right) - Math.max(0, box.left);
    const height = Math.min(innerHeight, box.bottom) - Math.max(0, box.top);
    if (width <= 0 || height <= 0) return 0;
    const x = Math.max(0, box.left) + width / 2, y = Math.max(0, box.top) + height / 2;
    for (const [dx, dy] of [[0, 0], [0, -.4], [0, .4]]) {
      const hit = document.elementFromPoint(x + dx * width, y + dy * height);
      if (!hit || !(node.contains(hit) || hit.contains(node) && hit !== document.body && feed.contains(hit) && hit !== feed)) return 0;
    }
    return width * height / (box.width * box.height);
  }
  let last = '';
  function look() {
    const seen = {};
    if (document.visibilityState === 'visible') {
      for (const [node, id] of items) {
        const box = node.getBoundingClientRect();
        if (box.bottom < 0 || box.top > innerHeight) continue;
        const flags = (share(node.querySelector(layout.words)) >= 0.5 ? 1 : 0) +
          (share(node.querySelector(layout.picture)) >= 0.98 ? 2 : 0);
        if (flags) seen[id] = (seen[id] || 0) | flags;
      }
    }
    const text = JSON.stringify(seen);
    if (text !== last) log.seen.push([now(), seen]);
    last = text;
  }
  setInterval(look, 40);

  async function glide(to) {
    const from = scrollY, start = now(), ms = Math.abs(to - from) / session.speed * 1000;
    log.moves.push([start, start + ms]);
    while (now() - start < ms) {
      scrollTo(0, from + (to - from) * (now() - start) / ms);
      await new Promise(resolve => requestAnimationFrame(resolve));
    }
    scrollTo(0, to);
  }
  const nodeOf = id => [...items].find(([, value]) => value === id)?.[0];
  const inView = id => share(nodeOf(id)?.querySelector(layout.words)) >= 0.5;

  window.__go = async () => {
    await Promise.race([wait(3000), Promise.all([...document.images].map(image => image.decode().catch(() => {})))]);
    await wait(400);
    look();
    const cards = [...items.keys()].slice(0, session.cards.length);
    const tallest = Math.max(...cards.map(node => node.getBoundingClientRect().height));
    const step = Math.max(160, innerHeight - layout.header - tallest - 24);
    const end = cards.reduce((most, node) => Math.max(most, node.getBoundingClientRect().bottom + scrollY), 0) - innerHeight + 16;
    let swapped = !session.swap, recycled = !session.recycle;
    for (let at = 0, i = 0; ; at = Math.min(at + step, end), i++) {
      if (i) await glide(at);
      if (session.offline && i === 1) {   // the memory stops answering for a moment
        log.events.push([now(), 'offline']);
        await fetch('/__offline?ms=1200');
      }
      const dwell = session.dwell[i % session.dwell.length];
      await wait(dwell * .55);
      if (!swapped && session.swap.every(inView)) {
        const [a, b] = session.swap.map(nodeOf);
        const gap = document.createElement('i');
        a.replaceWith(gap); b.replaceWith(a); gap.replaceWith(b);
        swapped = true;
        log.events.push([now(), 'reordered']);
        look();
        await wait(700);
      }
      if (!recycled && inView(session.recycle.from)) {
        const node = nodeOf(session.recycle.from);
        const model = document.createElement('template');
        model.innerHTML = session.recycle.html;
        layout.recycle(node, model.content.firstElementChild);
        items.set(node, session.recycle.to.id);
        recycled = true;
        log.events.push([now(), 'recycled']);
        await Promise.all([...node.querySelectorAll('img')].map(image => image.decode().catch(() => {})));
        look();
        await wait(1100);
      }
      await wait(dwell * .45);
      if (at >= end) break;
    }
    if (session.brief.length) await glide(document.documentElement.scrollHeight - innerHeight);
    await wait(500);
    look();
    log.events.push([now(), swapped && recycled ? 'done' : 'incomplete']);
    return log;
  };
})();
