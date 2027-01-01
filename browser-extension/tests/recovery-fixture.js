// Fixed synthetic corpus. The expected destination is never sent as a search clue.
const { replay, youtube } = require('./feed');

async function corpus() {
  const rows = [];
  for (const language of ['en', 'fr']) {
    for (const kind of ['post', 'recommendation']) {
      const fr = language === 'fr';
      const colors = fr ? ['rouge', 'orange', 'bleu', 'vert', 'violet'] : ['red', 'orange', 'blue', 'green', 'purple'];
      const objects = fr ? ['moteur', 'bateau', 'robot', 'logo', 'avion'] : ['motor', 'boat', 'robot', 'logo', 'plane'];
      const isPost = kind === 'post';
      for (const color of colors) for (const object of objects) {
        const n = rows.length + 1;
        const url = isPost ? 'https://x.com/studio/status/' + (10000 + n)
          : 'https://www.youtube.com/watch?v=' + String(n).padStart(11, '0');
        const setting = isPost ? (fr ? 'jardin' : 'garden') : (fr ? 'atelier' : 'workshop');
        const clue = fr ? color + ' ' + setting + ' ' + object : object + ' ' + setting + ' ' + color;
        const title = fr
          ? 'Fabriquer un ' + object + ' ' + color + ' dans ' + (isPost ? 'le ' : 'l’') + setting
          : 'Building a ' + color + ' ' + object + ' in the ' + setting;
        let attempts = 0;
        const offline = n % 5 === 0;
        const feed = await replay(isPost ? 'https://x.com/home' : youtube, url + (isPost ? '?s=12' : '&list=demo'),
          title, (_, send) => ++attempts === 1 && offline ? Promise.resolve({ ok: false, reason: 'unavailable' }) : send(), language);
        await feed.sample();
        await feed.sample();
        await feed.sample(1000);
        rows.push({ language, kind, url, clue, offline, attempts, documents: feed.worker.sent });
      }
    }
  }
  return rows;
}

if (require.main === module) corpus().then(rows => process.stdout.write(JSON.stringify(rows)));
module.exports = { corpus };
