// Page layouts of the development part. Other structure and styling than the held-out ones.
const esc = text => text.replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' })[c]);
const link = url => url.replace(/^https:\/\/[^/]+/, '');
const recycle = (node, next) => { node.replaceChildren(...next.childNodes); };

const rich = {
  header: 60, words: '#video-title-link', picture: '#thumbnail img', recycle,
  css: 'body{margin:0;background:#0f0f0f;color:#f1f1f1;font:14px Arial,sans-serif}a{color:inherit;text-decoration:none}header{position:sticky;top:0;height:60px;background:#0f0f0f;z-index:5}' +
    '#feed{display:grid;grid-template-columns:repeat(3,1fr);gap:28px 14px;padding:10px 40px}ytd-rich-item-renderer{display:block}#thumbnail{display:block}#thumbnail img{display:block;width:100%;aspect-ratio:16/9;object-fit:cover}' +
    '#video-title-link{display:block;margin:10px 0 4px;font-size:16px;font-weight:700;line-height:22px}p{margin:0;color:#aaa}.gap{grid-column:1/-1}',
  page: feed => `<header></header><div id="feed">${feed}</div>`,
  card: (c, language) => `<ytd-rich-item-renderer><a id="thumbnail" href="${link(c.url)}"><img src="${c.image}" alt=""></a><a id="video-title-link" href="${link(c.url)}">${esc(c.title)}</a><p>${language === 'fr' ? 'Atelier du coin · 3 k vues' : 'Corner Workshop · 3K views'}</p></ytd-rich-item-renderer>`,
};
const plain = {
  header: 50, words: '[data-testid=tweetText]', picture: '[data-testid=tweetPhoto]', recycle,
  css: 'body{margin:0;background:#15202b;color:#f7f9f9;font:16px/22px Arial,sans-serif}a{color:inherit;text-decoration:none}header{position:sticky;top:0;height:50px;background:#15202b;z-index:5}' +
    '#feed{width:640px;margin:0 auto}article{padding:14px;border-bottom:1px solid #38444d}.who{color:#8b98a5;margin-bottom:6px}[data-testid=tweetPhoto]{position:relative;margin-top:12px;height:300px;overflow:hidden}' +
    '.back{position:absolute;inset:0;background-size:cover;background-position:center}.ghost{position:absolute;inset:0;width:100%;height:100%;opacity:0;z-index:-1}.plain{width:100%;height:100%;object-fit:cover;display:block}',
  page: feed => `<header></header><div id="feed">${feed}</div>`,
  card: c => `<div><article data-testid="tweet"><div class="who">@${c.url.split('/')[3]} · <a href="${link(c.url)}"><time>2 h</time></a></div>` +
    (c.title ? `<div data-testid="tweetText">${esc(c.title)}</div>` : '') +
    `<a href="${link(c.url)}/photo/1"><div data-testid="tweetPhoto">${c.readable ? `<img alt="Image" class="plain" src="${c.image}">` : `<div class="back" style="background-image:url('${c.image}')"></div><img alt="Image" class="ghost" src="${c.image}">`}</div></a></article></div>`,
};
module.exports = { rich, plain, development: { youtube: rich, x: plain } };
