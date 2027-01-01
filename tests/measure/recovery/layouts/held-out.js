// FROZEN with held_out.py. Page layouts used by the held-out part only. Synthetic pages with the
// element names the two sites use, original styling and no copied content.
const esc = text => text.replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' })[c]);
const link = url => url.replace(/^https:\/\/[^/]+/, '');
const seconds = text => 100 + [...text].reduce((sum, c) => sum + c.charCodeAt(0), 0) % 900;
const time = n => Math.floor(n / 60) + ':' + String(n % 60).padStart(2, '0');

const tube = 'body{margin:0;font:14px Roboto,Arial,sans-serif;background:#fff;color:#0f0f0f}a{color:inherit;text-decoration:none}' +
  'header{position:sticky;top:0;height:56px;background:#fff;border-bottom:1px solid #eee;z-index:9;display:flex;align-items:center;padding:0 24px;gap:40px}' +
  'header i{width:38%;height:36px;border:1px solid #ccc;border-radius:20px}.pic{position:relative;display:block;border-radius:12px;overflow:hidden;background:#ddd}' +
  '.pic img{display:block;width:100%;aspect-ratio:16/9;object-fit:cover}.long{position:absolute;right:6px;bottom:6px;background:#000c;color:#fff;font-size:12px;padding:1px 4px;border-radius:4px}' +
  'h3{margin:0;font-size:16px;font-weight:500;line-height:22px}h3 a{display:block}.by{color:#606060;font-size:13px;line-height:19px}';
const lockup = (c, order) => `<yt-lockup-view-model><a class="pic yt-lockup-view-model__content-image" href="${link(c.url)}"><img src="${c.image}" alt=""><span class="long">${time(seconds(c.id))}</span></a>` +
  `<div class="about"><h3><a class="yt-lockup-metadata-view-model__title" href="${link(c.url)}"><span>${esc(c.title)}</span></a></h3><div class="by">${order[seconds(c.id) % order.length]}</div></div></yt-lockup-view-model>`;
const channels = { en: ['Hollow Oak · 12K views · 3 days ago', 'Plain Table · 840 views · 1 year ago', 'North Room · 2.1M views · 5 hours ago'],
  fr: ['Chêne creux · 12 k vues · il y a 3 jours', 'Table nue · 840 vues · il y a 1 an', 'Chambre nord · 2,1 M de vues · il y a 5 heures'] };
const swapInside = (node, next) => { node.replaceChildren(...next.childNodes); };

const people = ['Ines Marlow', 'Tom Arden', 'Lea Fontbrune', 'Noor Vale', 'Ugo Perrin'];
const post = extra => (c, language) => {
  const who = c.url.split('/')[3], n = seconds(c.id);
  const picture = c.picture[0] === 'plain' && n % 3 ? '' : `<a class="shot" href="${link(c.url)}/photo/1"><div data-testid="tweetPhoto" aria-label="Image">` +
    (c.readable ? `<img alt="Image" src="${c.image}" class="plain">` : `<div class="back" style="background-image:url('${c.image}')"></div><img alt="Image" src="${c.image}" class="ghost">`) + '</div></a>';
  const quoted = extra && c.title && c.role !== 'target' && n % 2 ? `<div class="quote" role="link"><b>${people[(n + 1) % 5]}</b> @oldharbour<div data-testid="tweetText"><span>${language === 'fr' ? 'Je garde ça pour plus tard.' : 'Keeping this for later.'}</span></div></div>` : '';
  return `<div class="cell"><article data-testid="tweet" tabindex="0"><div class="face"></div><div class="body"><div class="who"><b>${people[n % 5]}</b> <span>@${who}</span> · <a href="${link(c.url)}"><time datetime="2026-01-01T00:00:00Z">${n % 23 + 1} h</time></a></div>` +
    (c.title ? `<div data-testid="tweetText" dir="auto"><span>${esc(c.title)}</span></div>` : '') + picture + quoted +
    `<div class="acts"><span>${n % 40}</span><span>${n % 90}</span><span>${n}</span></div></div></article></div>`;
};
const social = ink => `body{margin:0;font:15px/20px "Segoe UI",Arial,sans-serif;background:${ink.page};color:${ink.text}}a{color:inherit;text-decoration:none}` +
  `.three{display:grid;grid-template-columns:${ink.columns};max-width:1265px;margin:auto}nav,aside{padding:12px 18px}nav p,aside p{margin:0 0 22px;color:${ink.quiet}}main{border:1px solid ${ink.line};border-width:0 1px}` +
  `header{position:sticky;top:0;height:53px;background:${ink.page};border-bottom:1px solid ${ink.line};z-index:9;font-weight:700;line-height:53px;padding-left:16px}` +
  `article{display:flex;gap:10px;padding:12px 16px;border-bottom:1px solid ${ink.line}}.face{flex:0 0 40px;height:40px;border-radius:50%;background:${ink.line}}.body{flex:1;min-width:0}.who span,.acts,time{color:${ink.quiet}}` +
  `[data-testid=tweetPhoto]{position:relative;margin-top:10px;border:1px solid ${ink.line};border-radius:16px;overflow:hidden;aspect-ratio:16/9;max-height:${ink.tall}}.back{position:absolute;inset:0;background-size:cover;background-position:center}` +
  `.ghost{position:absolute;inset:0;width:100%;height:100%;opacity:0;z-index:-1}.plain{display:block;width:100%;height:100%;object-fit:cover}.shot{display:block}.acts{display:flex;gap:90px;margin-top:10px;font-size:13px}.quote{border:1px solid ${ink.line};border-radius:12px;padding:10px;margin-top:10px}`;
const wall = words => (feed, language) => `<div class="three"><nav>${words[language].map(word => `<p>${word}</p>`).join('')}</nav><main><header>${words[language][0]}</header><div id="feed">${feed}</div></main><aside><p>${words[language][1]}</p></aside></div>`;
const menu = { en: ['For you', 'Explore', 'Lists', 'Bookmarks'], fr: ['Pour vous', 'Explorer', 'Listes', 'Signets'] };

module.exports = {
  shelf: {
    header: 57, words: 'h3', picture: '.pic img', recycle: swapInside,
    css: tube + '#feed{display:grid;grid-template-columns:repeat(4,1fr);gap:36px 16px;padding:20px 24px 20px 96px}.about{padding-top:10px}yt-lockup-view-model{display:block}.gap{grid-column:1/-1}',
    page: feed => `<header>☰ <i></i></header><div id="feed">${feed}</div>`,
    card: (c, language) => `<ytd-rich-item-renderer>${lockup(c, channels[language])}</ytd-rich-item-renderer>`,
  },
  results: {
    header: 57, words: 'h3', picture: '.pic img', recycle: swapInside,
    css: tube + '#feed{padding:18px 90px 18px 180px;max-width:1180px}ytd-video-renderer{display:flex;gap:16px;margin-bottom:16px}.pic{flex:0 0 380px}h3{font-size:18px;line-height:26px;font-weight:400}.note{color:#606060;margin-top:14px;font-size:12px}',
    page: feed => `<header>☰ <i></i></header><div id="feed">${feed}</div>`,
    card: (c, language) => `<ytd-video-renderer><a id="thumbnail" class="pic" href="${link(c.url)}&pp=abc"><img src="${c.image}" alt=""><span class="long">${time(seconds(c.id))}</span></a><div><h3><a id="video-title" href="${link(c.url)}&pp=abc">${esc(c.title)}</a></h3><div class="by">${channels[language][seconds(c.id) % 3]}</div><div class="note">…</div></div></ytd-video-renderer>`,
  },
  beside: {
    header: 57, words: 'h3', picture: '.pic img', recycle: swapInside,
    css: tube + '.two{display:grid;grid-template-columns:1fr 402px;gap:24px;padding:24px 24px 0 80px}.player{height:520px;border-radius:12px;background:linear-gradient(120deg,#223,#546)}.two p{color:#606060}yt-lockup-view-model{display:flex;gap:8px;margin-bottom:10px}.pic{flex:0 0 168px;border-radius:8px}h3{font-size:14px;line-height:20px}.by{font-size:12px}',
    page: (feed, language) => `<header>☰ <i></i></header><div class="two"><div><div class="player"></div><p>${language === 'fr' ? 'Vidéo en cours de lecture' : 'Now playing'}</p></div><div id="feed">${feed}</div></div>`,
    card: (c, language) => lockup(c, channels[language]),
  },
  timeline: { header: 54, words: '[data-testid=tweetText]', picture: '[data-testid=tweetPhoto]', recycle: swapInside,
    css: social({ page: '#fff', text: '#0f1419', quiet: '#536471', line: '#eff3f4', columns: '240px 600px 1fr', tall: '510px' }), page: wall(menu), card: post(false) },
  night: { header: 54, words: '[data-testid=tweetText]', picture: '[data-testid=tweetPhoto]', recycle: swapInside,
    css: social({ page: '#000', text: '#e7e9ea', quiet: '#71767b', line: '#2f3336', columns: '88px 600px 1fr', tall: '420px' }), page: wall(menu), card: post(false) },
  quotes: { header: 54, words: '[data-testid=tweetText]', picture: '[data-testid=tweetPhoto]', recycle: swapInside,
    css: social({ page: '#f7f9f9', text: '#0f1419', quiet: '#536471', line: '#dfe5e8', columns: '1fr 560px 320px', tall: '330px' }), page: wall(menu), card: post(true) },
};
