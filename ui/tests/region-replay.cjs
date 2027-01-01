// Run using Electron. Local fixture only, no connection to the running daemon.
const { app, BrowserWindow, session } = require('electron');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const report = path.resolve(__dirname, '../../tests/audit-region-electron.log');
app.setPath('userData', fs.mkdtempSync(path.join(require('node:os').tmpdir(), 'reseen-region-')));
app.commandLine.appendSwitch('disable-background-networking');
const finish = error => {
  fs.writeFileSync(report, error ? String(error.stack || error) : 'OK');
  app.exit(error ? 1 : 0);
};
setTimeout(() => finish('Timeout'), 25000).unref();
async function run() {
  const local = session.fromPartition('region-test');
  local.protocol.handle('http', () => new Response(
    '<svg xmlns="http://www.w3.org/2000/svg" width="1600" height="900"><rect width="100%" height="100%" fill="blue"/></svg>',
    { headers: { 'Content-Type': 'image/svg+xml' } }));
  const win = new BrowserWindow({ show: false, width: 900, height: 640,
    webPreferences: { session: local, backgroundThrottling: false, sandbox: true,
      preload: path.join(__dirname, 'region-preload.cjs') } });
  const web = win.webContents;
  const js = code => web.executeJavaScript(code);
  await win.loadFile(path.resolve(__dirname, '../src/index.html'));
  await js('Detail.show(18)');
  await js('new Promise(resolve => { const wait = () => document.querySelector("#region-start:enabled") ? resolve(true) : requestAnimationFrame(wait); wait() })');
  await js('document.querySelector("#region-start").click()');
  await js('Promise.all(document.getAnimations().filter(a => a.effect.getTiming().iterations === 1).map(a => a.finished.catch(() => {}))).then(() => true)');
  const bounds = await js('document.querySelector("#region-frame").getBoundingClientRect().toJSON()');
  assert.ok(bounds.width > 400 && Math.abs(bounds.width / bounds.height - 16/9) < .01, JSON.stringify(bounds));
  web.debugger.attach();
  for (const [type, x, y] of [['mousePressed', .75, .1], ['mouseMoved', .95, .4], ['mouseReleased', .95, .4]]) {
    await web.debugger.sendCommand('Input.dispatchMouseEvent', { type, x: bounds.x + x * bounds.width,
      y: bounds.y + y * bounds.height, button: 'left', buttons: type === 'mouseReleased' ? 0 : 1, clickCount: 1 });
  }
  await js('document.querySelector("#region-find").click()');
  await new Promise(resolve => setTimeout(resolve, 200));
  const request = await js('window.omni.request()');
  assert.equal(request?.capture_id, 18, await js('document.querySelector("#region-box")?.outerHTML || "closed"'));
  assert.ok(request.box.every((v, i) => Math.abs(v - [1200, 90, 1520, 360][i]) < 5), JSON.stringify(request));
  assert.ok(!request.jpeg);
  assert.equal(await js('document.querySelector("#region-example").hidden'), false);
  await js('document.querySelector(".result-card").click()');
  await js('new Promise(resolve => { const wait = () => document.querySelector("#area-hint:not([hidden])") ? resolve(true) : requestAnimationFrame(wait); wait() })');
  const ratio = await js('document.querySelector("#area-hint").offsetWidth / document.querySelector("#region-frame").offsetWidth');
  assert.ok(Math.abs(ratio - .5) < .01, String(ratio));
  assert.equal(await js('document.querySelector("#area-hint").title'), 'Zone ressemblante');
  const action = async index => {
    await js('document.querySelector("#detail-refine").children[' + index + '].click()');
    await js('new Promise(resolve => { const wait = () => document.querySelector(".result-card") && document.querySelector("#detail-panel").style.display === "none" ? resolve(true) : requestAnimationFrame(wait); wait() })');
    return js('window.omni.request()');
  };
  assert.equal(await js('document.querySelector("#detail-refine button").textContent'), 'Chercher avant');
  const earlier = await action(0);
  assert.equal(earlier.end_ts, 199);
  assert.deepEqual(earlier.box, request.box);
  await js('document.querySelector(".result-card").click()');
  await js('new Promise(resolve => { const wait = () => document.querySelector("#detail-refine button") ? resolve(true) : requestAnimationFrame(wait); wait() })');
  const without = await action(2);
  assert.equal(without.end_ts, 199);
  assert.deepEqual(without.exclude_sites, ['youtube.com']);
  assert.equal(await js('document.querySelector("#image-refinements").children.length'), 2);
  await js('document.querySelector("#image-refinements button").click()');
  const restored = await js('window.omni.request()');
  assert.ok(restored.end_ts > 200);
  assert.deepEqual(restored.exclude_sites, ['youtube.com']);
  win.destroy();
}
app.whenReady().then(run).then(() => finish(), finish);
