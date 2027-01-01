// Synthetic pages of many kinds of sites, with what each item must lead to. Original words and drawing;
// only the way sites build their lists is imitated. `development` was used while writing the rules.
// `held_out` was written before its first run; what that run missed then changed the rules.
// `fresh` was written after those changes, and its first run changed nothing: it is the figure to quote.
const THINGS = {
  en: ['lighthouse', 'bicycle', 'telescope', 'orchard', 'violin', 'glacier', 'windmill', 'harbour', 'compass', 'greenhouse', 'tramway', 'beehive', 'quarry', 'lantern', 'canyon', 'sawmill'],
  fr: ['phare', 'vélo', 'télescope', 'verger', 'violon', 'glacier', 'moulin', 'port', 'compas', 'serre', 'tramway', 'ruche', 'carrière', 'lanterne', 'canyon', 'scierie'],
};
const ENDS = {
  en: ['reopens after ten years of work', 'draws visitors from three valleys', 'gets a second life by the river', 'keeps its oldest secret', 'wins the prize of the village'],
  fr: ['rouvre après dix ans de travaux', 'attire les curieux de trois vallées', 'trouve une seconde vie au bord de l’eau', 'garde son plus vieux secret', 'remporte le prix du village'],
};
const FILL = {
  en: 'People who live nearby came early in the morning to see it, and most of them stayed until the evening.',
  fr: 'Les habitants du quartier sont venus tôt le matin pour le voir, et la plupart sont restés jusqu’au soir.',
};
const capital = text => text[0].toUpperCase() + text.slice(1);
const slug = text => text.normalize('NFD').replace(/[\u0300-\u036f’]/g, '').toLowerCase().replace(/[^a-z0-9]+/g, '-');

/** n items with a title nobody else has, a number, a slug, a colour. */
function make(n, language, seed) {
  return Array.from({ length: n }, (_, i) => {
    const thing = THINGS[language][(i * 5 + seed) % 16], end = ENDS[language][(i + seed) % 5];
    const mark = String.fromCharCode(65 + (i % 26)) + (seed * 100 + i + 11);
    const title = language === 'fr' ? `Le ${thing} ${mark} ${end}` : `The ${thing} ${mark} ${end}`;
    return { i, mark, title, short: capital(thing) + ' ' + mark, slug: slug(title), id: 48210000 + seed * 1000 + i * 7, fill: FILL[language] };
  });
}

const BASE = 'body{margin:0;font:15px/21px Arial,sans-serif;color:#222}a{color:#124}img{display:block;background:#ddd}h1,h2,h3,h4{margin:4px 0;line-height:1.25}ul,ol{list-style:none;margin:0;padding:0}p{margin:4px 0}' +
  'header.top{height:60px;background:#eee;padding:10px 30px}nav a{margin-right:14px}main{max-width:1100px;margin:auto}footer{background:#333;color:#fff;padding:20px}footer a{color:#fff;display:block}';
const chrome = (language, inner) => `<header class="top"><nav><ul><li><a href="/">${language === 'fr' ? 'Accueil du journal en ligne' : 'Home of the online paper'}</a></li><li><a href="/world-news-of-the-day">${language === 'fr' ? 'Toute l’actualité du monde' : 'All the news of the world'}</a></li></ul></nav></header>` +
  `<main>${inner}</main><footer><ul><li><a href="/legal/terms-of-use">${language === 'fr' ? 'Conditions générales d’utilisation du site' : 'General terms of use of this site'}</a></li><li><a href="/legal/privacy-policy-page">${language === 'fr' ? 'Politique de protection des données' : 'Policy for the protection of data'}</a></li></ul></footer>`;
const img = (item, size, extra = '') => `<img src="https://img.pictures-cdn.example/${item.mark}.png" style="width:${size[0]}px;height:${size[1]}px" alt="" ${extra}>`;

/** kind of site -> { host, path, language, build(items) -> { html, css, links: item -> expected address or null, picture } } */
const development = {
  'code projects': { host: 'code.example', language: 'en', picture: false, title: 'short', link: x => `/marin${x.i}/${x.mark}-tool`,
    css: 'article{border:1px solid #ccc;padding:14px;margin:8px}',
    card: x => `<article><div><a href="/login?return_to=x">Star</a></div><h2><a href="/marin${x.i}/${x.mark}-tool">marin${x.i} / ${x.mark}-tool</a></h2><p>${x.fill}</p><div><span>Rust</span> <a href="/marin${x.i}/${x.mark}-tool/stargazers">${x.i + 3},412</a> <a href="/marin${x.i}/${x.mark}-tool/forks">${x.i + 201}</a> Built by <a href="/ugo${x.i % 3}"><img src="https://img.pictures-cdn.example/face.png" style="width:20px;height:20px"></a></div></article>`,
    wrap: s => `<h1>Trending</h1><div>${s}</div>` },
  'links with comments': { host: 'talk.example', language: 'en', picture: false, link: x => `https://site${x.i}.other.example/${x.slug}`,
    css: 'li.s{padding:10px 0}li li{display:inline}',
    card: x => `<li class="s"><div><a href="/login">${x.i + 22}</a></div><div><h2><a href="https://site${x.i}.other.example/${x.slug}">${x.title}</a></h2><ul><li><a href="/t/crafts">crafts</a></li><li><a href="/t/rivers">rivers</a></li></ul> <a href="/domains/site${x.i}.example">site${x.i}.example</a><div><a href="/~ann${x.i}">ann${x.i}</a> <time datetime="2026-12-30">5 hours ago</time> | <a href="/s/${x.mark}ab/${x.slug.replace(/-/g, '_')}">${x.i + 2} comments</a></div></div><div><a href="/s/${x.mark}ab/${x.slug.replace(/-/g, '_')}">${x.i + 2}</a></div></li>`,
    wrap: s => `<ol>${s}</ol>` },
  'news grid': { host: 'www.daily-paper.example', language: 'en', picture: true, link: x => `/2026/12/${x.slug}`,
    css: '.g{display:grid;grid-template-columns:repeat(3,1fr);gap:20px}',
    card: x => `<article><a href="/2026/12/${x.slug}">${img(x, [320, 180])}</a><a href="/culture">Culture</a><h3><a href="/2026/12/${x.slug}?utm_source=home">${x.title}</a></h3><p>${x.fill}</p><time datetime="2026-12-30">30 December</time><input readonly value="embed" style="opacity:0;height:12px"></article>`,
    wrap: s => `<h1>Latest</h1><div class="g">${s}</div>` },
  'blog': { host: 'carnet-de-route.example', language: 'fr', picture: false, link: x => `/${x.slug}/`,
    css: '.p{margin:30px 0;padding:20px;border:1px solid #ccc}',
    card: x => `<div class="p"><h2><a href="/${x.slug}/">${x.title}</a></h2><p>Publié le <a href="/${x.slug}/"><time datetime="2026-12-01">1 décembre 2026</time></a> par <a href="/author/lea-fontbrune">Léa Fontbrune</a></p><p>${x.fill}</p><p><a href="/${x.slug}/#more">Lire la suite</a> · <a href="/category/balades-en-foret">Balades en forêt</a> · <a href="/${x.slug}/#comments">3 commentaires</a></p></div>`,
    wrap: s => s },
  'forum table': { host: 'forum.workshop.example', language: 'en', picture: false, link: x => `/viewtopic.php?f=7&t=${x.id}`,
    css: 'table{width:100%;border-collapse:collapse}td{padding:10px;border-bottom:1px solid #ccc}',
    card: x => `<tr><td><a href="./viewtopic.php?f=7&amp;t=${x.id}&amp;sid=0af3">${x.title}</a><br>by <a href="./memberlist.php?mode=viewprofile&amp;u=${x.i % 3 + 50}">ugo${x.i % 3}</a></td><td>${x.i + 2}</td><td>by <a href="./memberlist.php?mode=viewprofile&amp;u=${90 + x.i}">vale${x.i}</a> <a href="./viewtopic.php?p=${x.id * 3}#p${x.id * 3}">Tue Dec 30</a></td></tr>`,
    wrap: s => `<table><tbody>${s}</tbody></table>` },
  'shop grid': { host: 'www.blue-mugs.example', language: 'en', picture: true, title: 'short', link: x => `/p/${x.mark}-${x.id}`,
    css: '.g{display:grid;grid-template-columns:repeat(4,1fr);gap:16px}.c{position:relative;border:1px solid #ddd;padding:10px}.c .t::after{content:"";position:absolute;inset:0}',
    card: x => `<div class="c">${img(x, [220, 220])}<div><a class="t" href="/p/${x.mark}-${x.id}?ref=grid&color=red">${x.short}</a></div><div>${x.i + 12}.90 €</div><button>Add</button></div>`,
    wrap: s => `<div class="g">${s}</div>` },
  'link list': { host: 'links.example', language: 'en', picture: false, link: x => `https://site${x.i}.other.example/${x.slug}`,
    css: 'td{padding:2px 6px}.s{color:#777;font-size:12px}',
    card: x => `<tr><td>${x.i + 1}.</td><td><a href="vote?id=${x.id}">▲</a></td><td><a href="https://site${x.i}.other.example/${x.slug}">${x.title}</a> (<a href="from?site=site${x.i}.example">site${x.i}.example</a>)</td></tr><tr class="s"><td colspan="2"></td><td>${x.i + 40} points by <a href="user?id=ann${x.i}">ann${x.i}</a> <a href="item?id=${x.id}">${x.i + 1} hours ago</a> | <a href="hide?id=${x.id}">hide</a> | <a href="item?id=${x.id}">${x.i + 3} comments</a></td></tr><tr style="height:5px"></tr>`,
    wrap: s => `<table><tbody>${s}</tbody></table>` },
  'social posts': { host: 'town.example', language: 'fr', picture: true, link: x => `/@marin${x.i % 4}/${x.id}`,
    css: 'article{border-bottom:1px solid #ccc;padding:14px;width:560px}.q{border:1px solid #bbb;padding:8px}',
    card: x => `<div><article><a href="/@marin${x.i % 4}"><img src="https://img.pictures-cdn.example/face.png" style="width:46px;height:46px"></a><a href="/@marin${x.i % 4}"><strong>Marin ${x.i % 4}</strong></a> <a href="/@marin${x.i % 4}/${x.id}"><time datetime="2026-12-30">${x.i + 1} h</time></a><div><p>${x.title}. ${x.fill} <a href="/tags/promenade">#promenade</a></p></div>` +
      (x.i % 3 === 0 ? `<a href="https://site.other.example/${x.id}-un-article"><div><strong>Un article ailleurs sur le même sujet</strong></div></a>` : `<div>${img(x, [480, 270])}</div>`) +
      (x.i % 4 === 1 ? `<blockquote class="q"><a href="/@autre">Autre</a> <a href="/@autre/99${x.id}"><time datetime="2026-12-29">29 déc.</time></a><p>Une phrase citée dans la publication.</p></blockquote>` : '') +
      `<button>Répondre</button></article></div>`, wrap: s => `<div>${s}</div>` },
  'search results': { host: 'search.example', language: 'fr', picture: false, link: x => `https://site${x.i}.other.example/${x.slug}`,
    css: '.r{margin:22px 0;width:640px}',
    card: x => `<div class="r"><div><a href="/l/?uddg=${encodeURIComponent(`https://site${x.i}.other.example/${x.slug}`)}&rut=1f">site${x.i}.other.example</a></div><h2><a href="/l/?uddg=${encodeURIComponent(`https://site${x.i}.other.example/${x.slug}`)}&rut=1f">${x.title}</a></h2><div>${x.fill}</div></div>`, wrap: s => s },
  'article with links in its text': { host: 'long-read.example', language: 'en', picture: false, link: () => null,
    css: 'article{width:640px}p{margin:16px 0}',
    card: x => `<p>${x.title}. ${x.fill} It was first told in <a href="/2024/older-story-${x.id}">an older story about the same place</a>, then forgotten. ${x.fill}</p>`, wrap: s => `<article><h1>A long read</h1>${s}</article>`, nothing: true },
  'two equal links': { host: 'compare.example', language: 'en', picture: false, link: () => null,
    css: '.d{border:1px solid #ccc;padding:12px;margin:14px 0}',
    card: x => `<div class="d"><p>${x.title}. ${x.fill}</p><p><a href="/a/first-option-${x.id}">The first option to read about</a> or <a href="/b/other-option-${x.id}">the other option to read about</a></p></div>`, wrap: s => s },
};

const held_out = {
  'news home with sections': { host: 'www.le-courrier.example', language: 'fr', picture: true, link: x => `/${['monde', 'sport', 'culture'][x.i % 3]}/article/2026/12/30/${x.slug}_${x.id}_3210.html`,
    css: '.s{border-top:3px solid #222;margin:26px 0;padding-top:8px}.r{display:flex;gap:18px}.r>div{flex:1}.h{font-size:19px}',
    card(x) { const u = this.link(x); return `<div><a href="${u}">${img(x, [330, 190])}<h3 class="h">${x.title}</h3><p>${x.fill}</p></a></div>`; },
    wrap(s, cards) { let out = ''; for (let i = 0; i < cards.length; i += 3) out += `<section class="s"><h2><a href="/rubrique-${i}-a-la-une/">Rubrique numéro ${i}</a></h2><div class="r">${cards.slice(i, i + 3).join('')}</div></section>`; return out; } },
  'hero with related stories': { host: 'news.valley.example', language: 'en', picture: false, link: x => `/news/articles/c${x.id}xyo`,
    css: '.p{padding:14px 0;border-bottom:1px solid #ddd}.p ul{padding-left:20px}',
    card(x, all) { return x.i % 3 ? '' : `<div class="p"><h2><a href="${this.link(x)}">${x.title}</a></h2><p>${x.fill}</p><ul>${all.slice(x.i + 1, x.i + 3).map(y => `<li><a href="${this.link(y)}?at_medium=related">${y.title}</a></li>`).join('')}</ul></div>`; }, wrap: s => s },
  'shop rows': { host: 'www.big-store.example', language: 'fr', picture: true, link: x => `/${x.slug}/dp/B0${x.id}`,
    css: '.i{display:flex;gap:20px;padding:16px;border-bottom:1px solid #ddd}.sw img{width:26px;height:26px;display:inline-block}',
    card: x => `<div role="listitem"><div class="i"><div><a href="/${x.slug}/dp/B0${x.id}/ref=sr_1_${x.i}?crid=2X&dib=ey&keywords=phare&sr=8-${x.i}">${img(x, [200, 200])}</a></div><div><a href="/${x.slug}/dp/B0${x.id}/ref=sr_1_${x.i}?crid=2X&dib=ey&keywords=phare&sr=8-${x.i}"><h2>${x.title}</h2></a><div><a href="/${x.slug}/dp/B0${x.id}/ref=sr_1_${x.i}?keywords=phare#customerReviews">4,${x.i % 9} sur 5</a></div><div class="sw"><a href="/${x.slug}-rouge/dp/B0${x.id + 1}/ref=cs_1"><img src="https://img.pictures-cdn.example/r.png"></a><a href="/${x.slug}-bleu/dp/B0${x.id + 2}/ref=cs_2"><img src="https://img.pictures-cdn.example/b.png"></a></div><p>19,90 €</p><button>Ajouter au panier</button></div></div></div>`, wrap: s => `<div>${s}</div>` },
  'marketplace list': { host: 'www.second-hand.example', language: 'en', picture: true, link: x => `/itm/${x.id}1234`,
    css: 'li.k{display:flex;gap:14px;padding:12px 0}',
    card: x => `<li class="k"><div><a href="/itm/${x.id}1234?_trkparms=a&hash=item3b&var=0">${img(x, [170, 170])}</a></div><div><a href="/itm/${x.id}1234?_trkparms=a&hash=item3b&var=0"><span>${x.title}</span></a><p>Pre-owned · <a href="/str/old-things-shop-${x.i % 2}">Old Things Shop ${x.i % 2}</a></p><p>£${x.i + 4}.00 · 3 watchers</p></div></li>`, wrap: s => `<ul>${s}</ul>` },
  'forum topics': { host: 'talk.garden.example', language: 'fr', picture: false, link: x => `/t/${x.slug}/${x.id}`,
    css: 'table{width:100%}td{padding:12px;border-bottom:1px solid #ddd}td img{width:25px;height:25px;display:inline-block}',
    card: x => `<tr><td><span role="heading" aria-level="2"><a href="/t/${x.slug}/${x.id}">${x.title}</a></span><div><a href="/c/potager-et-verger/${5 + x.i % 2}">Potager et verger</a> <a href="/tag/semis">semis</a></div></td><td><a href="/u/lea${x.i}"><img src="https://img.pictures-cdn.example/f.png"></a><a href="/u/noor"><img src="https://img.pictures-cdn.example/f.png"></a></td><td><a href="/t/${x.slug}/${x.id}/1">${x.i + 5}</a></td><td>${x.i * 30}</td><td><a href="/t/${x.slug}/${x.id}/${x.i + 6}"><span>${x.i + 1} j</span></a></td></tr>`, wrap: s => `<table><tbody>${s}</tbody></table>` },
  'questions': { host: 'ask.makers.example', language: 'en', picture: false, link: x => `/questions/${x.id}/${x.slug}`,
    css: '.q{display:flex;gap:16px;border-top:1px solid #ddd;padding:14px}.tags li{display:inline-block;margin-right:6px}',
    card: x => `<div class="q" id="question-summary-${x.id}"><div><span>${x.i}</span> votes<br><span>2</span> answers</div><div><h3><a href="/questions/${x.id}/${x.slug}">${x.title}</a></h3><div>${x.fill}</div><ul class="tags"><li><a href="/questions/tagged/wood">wood</a></li><li><a href="/questions/tagged/varnish-and-oil">varnish-and-oil</a></li></ul><div><a href="/users/${x.id + 5}/ines-marlow">Ines Marlow ${x.i}</a> <a href="/questions/${x.id}/${x.slug}/?lastactivity">asked ${x.i + 1} mins ago</a></div></div></div>`, wrap: s => s },
  'video grid': { host: 'tube.coop.example', language: 'fr', picture: true, link: x => `/w/k${x.id}Zq`,
    css: '.g{display:grid;grid-template-columns:repeat(4,1fr);gap:14px}my-miniature{display:block}.w{position:relative}.d{position:absolute;right:4px;bottom:4px;background:#000;color:#fff;font-size:12px}',
    card: x => `<my-miniature><a href="/w/k${x.id}Zq" title="${x.title}"><div class="w">${img(x, [250, 140])}<div class="d">12:${10 + x.i}</div></div></a><div><a href="/c/chaine_des_bois_${x.i % 3}/videos">Chaîne des bois ${x.i % 3}</a><a href="/w/k${x.id}Zq"><span>${x.title}</span></a><div>il y a ${x.i + 2} jours · ${x.i}00 vues</div></div></my-miniature>`, wrap: s => `<div class="g">${s}</div>` },
  'recipes, card is a link': { host: 'www.soup-of-the-day.example', language: 'en', picture: true, link: x => `/recipes/${x.slug}`,
    css: '.g{display:flex;flex-wrap:wrap;gap:16px}a.c{display:block;width:250px;text-decoration:none;border-radius:10px;overflow:hidden;border:1px solid #eee}',
    card: x => `<a class="c" href="/recipes/${x.slug}">${img(x, [250, 170])}<div><span>${x.title}</span><div>★★★★☆ ${x.i + 20} ratings</div></div></a>`, wrap: s => `<div class="g">${s}</div>` },
  'jobs': { host: 'www.emplois.example', language: 'fr', picture: false, link: x => `/offre/${x.id}`,
    css: 'li.j{border:1px solid #ddd;margin:12px 0;padding:14px}',
    card: x => `<li class="j"><div><div><h2><a href="/offre/${x.id}?origin=liste&position=${x.i}">${x.title}</a></h2><a href="/entreprise/atelier-du-bois-${x.i % 3}">Atelier du bois et des forêts ${x.i % 3}</a><p>Rennes (35) · CDI</p></div><p>${x.fill}</p><p>Publiée il y a ${x.i + 1} jours</p><a href="/offre/${x.id}?origin=liste&position=${x.i}">Voir l’offre</a></div></li>`, wrap: s => `<ul>${s}</ul>` },
  'homes with several photos': { host: 'homes.example', language: 'en', picture: false, link: x => `/for-sale/details/${x.id}/`,
    css: '.l{display:flex;border:1px solid #ddd;margin:14px 0}.ph{display:flex;width:330px;overflow:hidden}.ph img{flex:none}',
    card: x => `<div class="l" data-testid="listing"><div class="ph"><a href="/for-sale/details/${x.id}/">${img(x, [330, 220])}</a><a href="/for-sale/details/${x.id}/"><img src="https://img.pictures-cdn.example/k.png" style="width:330px;height:220px"></a></div><div><a href="/for-sale/details/${x.id}/"><h2>£${x.i + 2}00,000</h2><p>${x.title}</p></a><p>${x.fill}</p><a href="/agents/north-room-${x.i % 2}">North Room Estates ${x.i % 2}</a><a href="tel:0123">Call</a></div></div>`, wrap: s => s },
  'encyclopedia results': { host: 'fr.savoir.example', language: 'fr', picture: false, link: x => `/wiki/${x.slug.replace(/-/g, '_')}`,
    css: 'li.m{margin:18px 0}',
    card: x => `<li class="m"><div><a href="/wiki/${x.slug.replace(/-/g, '_')}">${x.title}</a></div><div>… ${x.fill} …</div><div>${x.i + 3} Kio (${x.i}00 mots) - 12 mai 2026 à 10:0${x.i % 10}</div></li>`, wrap: s => `<ul>${s}</ul>` },
  'events table': { host: 'agenda.town.example', language: 'en', picture: false, link: x => `/events/${x.id}-${x.slug}`,
    css: 'table{width:100%}td{padding:12px;border-bottom:1px solid #eee}',
    card: x => `<tr><td>${x.i + 1} Jan<br>19:00</td><td><a href="/events/${x.id}-${x.slug}">${x.title}</a><div>${x.fill}</div></td><td><a href="/venues/old-harbour-hall-${x.i % 2}">Old Harbour Hall ${x.i % 2}</a></td><td><a href="/tickets/${x.id}">Tickets</a></td></tr>`, wrap: s => `<table><tbody>${s}</tbody></table>` },
  'photo wall': { host: 'photos.example', language: 'fr', picture: true, link: x => `/photos/marin${x.i}/${x.id}99`,
    css: '.w{display:flex;flex-wrap:wrap;gap:6px}figure{margin:0}',
    card: x => `<figure><a href="/photos/marin${x.i}/${x.id}99/in/explore">${img(x, [260, 190])}</a><figcaption><a href="/photos/marin${x.i}/${x.id}99/in/explore">${x.title}</a> par <a href="/photos/marin${x.i}/">Marin ${x.i}</a></figcaption></figure>`, wrap: s => `<div class="w">${s}</div>` },
  'episodes, only a button is a link': { host: 'radio.example', language: 'en', picture: false, link: x => `/episodes/${x.id}`,
    css: '.e{border-bottom:1px solid #ddd;padding:16px}',
    card: x => `<div class="e"><h3>${x.title}</h3><p>${x.fill}</p><a href="/episodes/${x.id}">Listen</a> <a href="/subscribe-to-the-show">Subscribe</a></div>`, wrap: s => s },
  'answers without a page': { host: 'blog.river.example', language: 'fr', picture: false, link: () => null,
    css: '.a{border-left:3px solid #ccc;padding:10px;margin:14px 0}',
    card: x => `<div class="a"><p><a href="https://site${x.i}.other.example/">Lecteur ${x.i}</a> · <a href="#comment-${x.id}">le 3 mai à 10 h</a></p><p>${x.title}. ${x.fill}</p><a href="#respond">Répondre</a></div>`, wrap: s => s },
  'posts dated in letters': { host: 'plaza.example', language: 'en', picture: true, link: x => `/profile/ann${x.i}.plaza.example/post/3k${x.id}ab`,
    css: '.o{border-bottom:1px solid #ddd;padding:12px;width:580px}',
    card: x => `<div class="o"><div><a href="/profile/ann${x.i}.plaza.example">${`<img src="https://img.pictures-cdn.example/f.png" style="width:42px;height:42px">`}</a><a href="/profile/ann${x.i}.plaza.example">Ann ${x.i} @ann${x.i}.plaza.example</a> · <a href="/profile/ann${x.i}.plaza.example/post/3k${x.id}ab">${x.i + 1}h</a></div><div>${x.title}. ${x.fill}</div>${img(x, [500, 280])}<div><button>Reply</button></div></div>`, wrap: s => `<div>${s}</div>` },
};

/** Pages where nothing may be taken, each for its reason. */
const refused = {
  'an ordinary page, to compare': { host: 'www.daily-paper.example', path: '/', items: 'news grid' },
  'sign in': { host: 'www.daily-paper.example', path: '/login', items: 'news grid' },
  'password on the page': { host: 'www.daily-paper.example', path: '/', items: 'news grid', extra: '<form><input type="text"><input type="password"></form>' },
  'long form': { host: 'www.daily-paper.example', path: '/', items: 'news grid', extra: '<form><input type="text"><input type="email"><textarea></textarea></form>' },
  'details that cannot be changed': { host: 'www.daily-paper.example', path: '/', items: 'news grid', extra: '<form><input readonly value="Ann"><input readonly value="Fielding"><input readonly value="1 Harbour Street"></form>' },
  'my orders': { host: 'www.big-store.example', path: '/orders', items: 'news grid' },
  'account': { host: 'www.big-store.example', path: '/my-account/home', items: 'news grid' },
  'mail': { host: 'mail.example.org', path: '/', items: 'news grid' },
  'bank': { host: 'www.my-bank.example', path: '/', items: 'news grid' },
  'not allowed': { host: 'elsewhere.example.net', path: '/', items: 'news grid', allowed: false },
  'LinkedIn': { host: 'www.linkedin.com', path: '/feed/', items: 'social posts' },
  'Reddit': { host: 'www.reddit.com', path: '/', items: 'social posts' },
  'only menus': { host: 'www.daily-paper.example', path: '/', none: true },
};

function build(kind, page, count = 12, seed = 1) {
  const items = make(count, page.language, seed);
  const cards = items.map(item => page.card(item, items));
  return { html: `<!doctype html><html lang="${page.language}"><meta charset="utf-8"><title>${kind}</title><style>${BASE}${page.css}</style><body>${chrome(page.language, page.wrap(cards.join(''), cards))}</body></html>`,
    items: items.map(item => { const link = page.link(item); return { mark: item.mark, title: page.title === 'short' ? item.short : item.title, url: link && new URL(link, 'https://' + page.host).href }; }) };
}

const fresh = {
  'press releases': { host: 'www.county-press.example', language: 'en', picture: false, link: x => `/releases/detail/${x.id}`,
    css: 'dl{width:800px}dt{color:#666}dd{margin:0 0 20px}',
    card: x => `<div><dt>${x.i + 1} December 2026</dt><dd><a href="/releases/detail/${x.id}">${x.title}</a><br><a href="/releases/pdf/${x.id}.pdf">PDF</a></dd></div>`, wrap: s => `<dl>${s}</dl>` },
  'podcast tiles': { host: 'ecoute.example', language: 'fr', picture: true, title: 'short', link: x => `/emission/${x.slug}`,
    css: '[role=list]{display:flex;flex-wrap:wrap;gap:14px}[role=listitem]{width:190px}',
    card: x => `<div role="listitem"><a href="/emission/${x.slug}">${img(x, [190, 190])}</a><button>Écouter</button><div><a href="/emission/${x.slug}">${x.short}</a></div><div><a href="/chaine/radio-du-port">Radio du port</a></div></div>`, wrap: s => `<div role="list">${s}</div>` },
  'cars for sale': { host: 'autos.example', language: 'fr', picture: true, link: x => `/annonce-${x.id}.html`,
    css: '.r{display:flex;gap:16px;border:1px solid #ccc;margin:10px;padding:10px}',
    card: x => `<div class="r"><div>${img(x, [240, 160])}</div><div><div><a href="/annonce-${x.id}.html#photos">8 photos</a></div><h2><a href="/annonce-${x.id}.html">${x.title}</a></h2><ul><li>2019</li><li>64 000 km</li><li>Essence</li></ul><strong>${x.i + 11} 900 €</strong> <a href="/financement?prix=${x.i + 11}900">Estimer un financement</a> <a href="/garage/garage-du-port">Garage du port</a></div></div>`, wrap: s => s },
  'library catalogue': { host: 'catalogue.library.example', language: 'en', picture: false, link: x => `/record/${x.id}`,
    css: 'li{padding:12px 0}label{margin-right:8px}',
    card: x => `<li><label><input type="checkbox"> ${x.i + 1}</label><a href="/record/${x.id}">${x.title}</a> / <a href="/search?author=Ann+Fielding">Ann Fielding</a>, <a href="/search?author=Lou+Marsh">Lou Marsh</a><div>Published 1987, 212 pages. <a href="/record/${x.id}/holdings">3 copies</a> <a href="/list/add?id=${x.id}">Add to my list</a></div></li>`, wrap: s => `<ol>${s}</ol>` },
  'sideways film rows': { host: 'cinema.example', language: 'en', picture: true, title: 'short', link: x => `/title/tt${x.id}`,
    css: '.w{display:flex;overflow:hidden;gap:10px;margin:20px 0}.w>div{flex:0 0 200px}',
    card: x => (x.i % 4 === 0 ? `${x.i ? '</div>' : ''}<h2>Row ${x.i / 4 + 1}</h2><div class="w">` : '') + `<div><a href="/title/tt${x.id}?ref_=row_${x.i}" aria-label="${x.short}">${img(x, [200, 290])}</a><div>★ 7.${x.i % 9}</div><a href="/title/tt${x.id}?ref_=t_${x.i}"><span>${x.short}</span></a><button>Trailer</button></div>`, wrap: s => s + '</div>' },
  'research papers': { host: 'papers.example', language: 'en', picture: false, link: x => `/abs/${x.id}`,
    css: '.p{margin:18px 0}',
    card: x => `<div class="p"><p><a href="/abs/${x.id}">papers:${x.id}</a> [<a href="/pdf/${x.id}">pdf</a>, <a href="/ps/${x.id}">ps</a>]</p><p><strong>${x.title}</strong></p><p>Authors: <a href="/a/fielding_a">Ann Fielding</a>, <a href="/a/marsh_l">Lou Marsh</a></p><p>${x.fill}</p></div>`, wrap: s => `<div>${s}</div>` },
  'messages of a group': { host: 'club.example', language: 'fr', picture: false, link: x => `/groupes/voile/publications/${x.id}`,
    css: '[role=feed]{width:600px}[role=article]{border:1px solid #ccc;margin:12px 0;padding:12px}',
    card: x => `<div role="article"><h3><a href="/membres/ugo-${x.i % 3}">Ugo ${x.i % 3}</a></h3><a href="/groupes/voile/publications/${x.id}?origine=fil">${x.i + 1} h</a><div>${x.title}. ${x.fill}</div><div><button>Répondre</button> <a href="/groupes/voile/publications/${x.id}#reponses">${x.i} réponses</a></div></div>`, wrap: s => `<div role="feed">${s}</div>` },
  'timetable of talks': { host: 'talks.example', language: 'en', picture: false, link: x => `/2026/schedule/event/${x.slug}/`,
    css: 'section{display:grid;grid-template-columns:90px 1fr;border-top:1px solid #aaa;padding:12px}',
    card: x => `<section><div>1${x.i % 10}:30</div><div><a href="/2026/schedule/event/${x.slug}/"><h4>${x.title}</h4><p>${x.fill}</p></a><a href="/2026/speaker/ann-fielding">Ann Fielding</a> · <a href="/2026/schedule/room/main-hall-of-the-harbour">Main hall of the harbour</a></div></section>`, wrap: s => `<div>${s}</div>` },
};

module.exports = { development, held_out, fresh, refused, build, chrome, BASE };
