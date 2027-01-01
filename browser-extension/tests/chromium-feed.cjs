// Run with the project's Electron binary. Every resource, including HTTPS, is synthetic.
const { app, BrowserWindow, nativeImage, session } = require('electron');
const fs = require('node:fs');
const path = require('node:path');
const assert = require('node:assert/strict');
const os = require('node:os');

const fixture = process.env.RESEEN_TEST_SCENES;
const profile = fs.mkdtempSync(path.join(fixture || os.tmpdir(), 'reseen-replay-'));
const report = path.resolve(__dirname, '../../tests/audit-chromium-feed.log');
fs.writeFileSync(report, 'Starting Chromium replay');
setTimeout(() => {
  fs.writeFileSync(report, 'Chromium replay timed out');
  app.exit(1);
}, 20000).unref();
app.setPath('userData', profile);
app.commandLine.appendSwitch('disable-background-networking');
const cards = [
  ['11111111111', '#00bb33'], ['22222222222', '#aa0044'], ['33333333333', '#0077cc'],
];
const html = '<!doctype html><style>body{display:flex}ytd-rich-item-renderer{display:block;width:232px}a,img{display:block;width:220px}a{font:18px sans-serif}</style>' +
  cards.map(([id], i) => '<ytd-rich-item-renderer><a href="/watch?v=' + id + '"><img src="' +
    'https://i.ytimg.com/vi/' + id + '/pic.png"></a>' +
    '<a id="video-title" href="/watch?v=' + id + '">Same title for all three</a></ytd-rich-item-renderer>').join('');

async function run() {
  let shown = 0;
  const isolated = session.fromPartition('replay');
  isolated.protocol.handle('https', request => {
    const url = new URL(request.url);
    if (url.pathname === '/feed') return new Response(html, { headers: { 'Content-Type': 'text/html' } });
    const card = cards.find(([id]) => url.pathname.includes(id));
    if (!card) return new Response('', { status: 404 });
    // The third picture is shown by the page, then refused to the script that reads it again.
    if (card === cards[2] && shown++) return new Response('', { status: 403 });
    if (fixture && cards.indexOf(card) < 2) {
      return new Response(fs.readFileSync(path.join(fixture, card[0] + '.png')),
        { headers: { 'Content-Type': 'image/png', 'Access-Control-Allow-Origin': '*' } });
    }
    const [r, g, b] = [1, 3, 5].map(at => parseInt(card[1].slice(at, at + 2), 16));
    const png = nativeImage.createFromBitmap(Buffer.alloc(220 * 120 * 4, Buffer.from([b, g, r, 255])), { width: 220, height: 120 }).toPNG();
    return new Response(png, { headers: { 'Content-Type': 'image/png',
      'Access-Control-Allow-Origin': '*' } });
  });
  const window = new BrowserWindow({ show: false, width: 900, height: 500,
    webPreferences: { session: isolated, backgroundThrottling: false, sandbox: true } });
  const js = code => window.webContents.executeJavaScript(code);
  try {
    await window.loadURL('https://www.youtube.com/feed');
    await js(`(async () => {
      await Promise.all([...document.images].map(img => img.decode()));
      document.hasFocus = () => true;
      window.sent = [];
      window.OmniExtract = { hasSecretField: () => false };
      window.OmniText = { t: key => key };
      window.chrome.storage = { local: { get: async () => ({ captureMode:'allow', allowlist:['youtube.com'],
        glimpses:true, feedPictures:true }) }, onChanged: { addListener() {} } };
      window.chrome.extension = { inIncognitoContext: false };
      window.chrome.runtime = { sendMessage: async message => { sent.push(message); return {ok:true}; } };
      window.setInterval = fn => { window.sample = fn; };
    })()`);
    for (const script of ['capture-policy.js', 'glimpses.js']) {
      await js(fs.readFileSync(path.join(__dirname, '..', script), 'utf8'));
    }
    await js('OmniGlimpses.start()');
    const result = await js(`(async () => {
      const frame = () => new Promise(resolve => requestAnimationFrame(resolve));
      for (let i=0; i<5; i++) await frame();
      sample();
      document.body.insertBefore(document.body.children[1], document.body.children[0]);
      await frame();
      sample();
      await frame();
      sample();
      while (sent.length < 3) await frame();   // Pictures are read before their items leave.
      const rows = [];
      for (const { document: doc } of sent) {
        const pic = doc.feed_picture;
        if (!pic) { rows.push([doc.url, null, null]); continue; }
        const img = new Image();
        img.src = 'data:image/jpeg;base64,' + pic.jpeg;
        await img.decode();
        const ctx = document.createElement('canvas').getContext('2d');
        ctx.drawImage(img, 0, 0);
        const [r,g] = ctx.getImageData(5,5,1,1).data;
        rows.push([doc.url, r > g ? 'red' : 'green', pic.bounds.left]);
      }
      return rows.sort();
    })()`);
    // The picture of a Short is a link as well, with a badge. The words saved are those of the title.
    const short = await js(`(async () => {
      const link = 'href="/shorts/44444444444" class="shortsLockupViewModelHostEndpoint"';
      document.body.insertAdjacentHTML('afterbegin', '<ytm-shorts-lockup-view-model><a aria-hidden="true" ' + link +
        '><div style="width:120px;height:160px">New</div></a><h3><a ' + link + '>Falling for five seconds</a></h3></ytm-shorts-lockup-view-model>');
      for (let i=0; i<8; i++) { await new Promise(resolve => setTimeout(resolve, 60)); sample(); }
      const added = sent.filter(({ document: doc }) => doc.url.endsWith('44444444444')).map(({ document: doc }) => doc.content);
      sent.length = 3;
      return added;
    })()`);
    assert.deepEqual(short, ['YouTube recommendation\nFalling for five seconds']);
    const expected = cards.map(([id], i) => ['https://www.youtube.com/watch?v=' + id,
      ['green', 'red', null][i], [240, 8, null][i]]);
    if (!fixture) assert.deepEqual(result, expected);
    else {
      const positions = rows => rows.map(([url, , left]) => [url, left]);
      assert.deepEqual(positions(result), positions(expected));
      const worker = require('./worker').load({ captureMode: 'allow', allowlist: ['youtube.com'],
        glimpses: true, feedPictures: true });
      for (const message of await js('sent')) {
        const reply = await worker.message(message, {
          url: 'https://www.youtube.com/feed', tab: { id: 1, active: true }, frameId: 0 });
        assert.equal(reply.ok, true);
      }
      assert.equal(worker.sent.length, 3);
      fs.writeFileSync(path.join(fixture, 'messages.json'), JSON.stringify(worker.sent));
    }
    fs.writeFileSync(report, 'PASS ' + JSON.stringify(result));
  } finally { window.destroy(); }
}

app.whenReady().then(run).then(() => app.exit(0), error => {
  fs.writeFileSync(report, error.stack || String(error));
  app.exit(1);
});
