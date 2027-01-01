'use strict';
/**
 * Pictures of the real application for the guides, on an invented day. Never on a real memory.
 *
 *     python tests/demo_data.py FOLDER
 *     electron tests/screenshots.cjs FOLDER docs/images [en|fr]
 *
 * The windows stay transparent and out of the way. Capture is off in the invented day.
 */
const { app, BrowserWindow, nativeTheme, globalShortcut } = require('electron');
const fs = require('fs');
const os = require('os');
const path = require('path');

const [data, out, language = 'en'] = process.argv.slice(2).filter(part => !part.startsWith('--') && !part.endsWith('.cjs'));
const settings = data && path.join(data, 'config.json');
if (!out || !fs.existsSync(settings)) { console.error('Give the folder made by demo_data.py, then the folder of the pictures.'); process.exit(2); }
if (['.reseen', '.omnimind'].some(name => path.resolve(data) === path.join(os.homedir(), name)) || JSON.parse(fs.readFileSync(settings, 'utf8')).capture_enabled !== false) {
  console.error('This is not an invented day.'); process.exit(2);
}
process.env.RESEEN_DATA = path.resolve(data);
process.env.RESEEN_LANGUAGE = language;
app.setPath('userData', fs.mkdtempSync(path.join(os.tmpdir(), 'memory-pictures-')));
app.commandLine.appendSwitch('force-device-scale-factor', '2');
nativeTheme.themeSource = 'light';
globalShortcut.register = () => true;   // leave the keyboard to the person

const show = BrowserWindow.prototype.showInactive;
BrowserWindow.prototype.show = BrowserWindow.prototype.showInactive = function quietly() {
  this.setOpacity(0); this.setIgnoreMouseEvents(true); show.call(this);
};
BrowserWindow.prototype.focus = () => {};

const wait = ms => new Promise(done => setTimeout(done, ms));
const page = name => BrowserWindow.getAllWindows().find(window => window.webContents.getURL().includes(name));
async function until(check, what, limit = 90000) {
  for (const end = Date.now() + limit; Date.now() < end; await wait(300)) { try { if (await check()) return; } catch { /* still loading */ } }
  throw new Error(`Never happened: ${what}`);
}
const run = (window, code) => window.webContents.executeJavaScript(code, true);
async function picture(window, name) {
  await until(() => run(window, `[...document.images].every(image => !image.offsetParent || image.loading === 'lazy' && image.getBoundingClientRect().top > innerHeight || image.complete)`), 'the pictures');
  await wait(1200);   // the end of the transitions
  fs.mkdirSync(pictures, { recursive: true });
  const image = await window.webContents.capturePage();
  fs.writeFileSync(path.join(pictures, `${name}.png`), image.toPNG());
  console.log(name, image.getSize());
}
async function search(window, words) {
  await run(window, `(() => { const box = document.getElementById('search-input'); box.value = ${JSON.stringify(words)};
    box.dispatchEvent(new Event('input', { bubbles: true })); box.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true })); })()`);
  await until(() => run(window, `document.getElementById('search-state-results').style.display !== 'none' && document.querySelectorAll('#results-grid > *').length > 0`), `results for ${words}`);
}

const pictures = path.resolve(out);
process.chdir(path.join(__dirname, '..', 'ui'));
require('../ui/main.js');
app.whenReady().then(async () => {
  let code = 0;
  try {
    await until(() => page('index.html'), 'the search window');
    const memory = page('index.html');
    memory.showInactive();
    await until(() => run(memory, `!document.getElementById('privacy-indicator').title.startsWith('Connect')`), 'the service');
    await search(memory, language === 'fr' ? 'vélo 120 km' : 'electric bike 120 km');
    await picture(memory, 'search');
    await run(memory, `document.querySelector('#results-grid [role=option], #results-grid > *').click()`);
    await wait(1500);
    await picture(memory, 'result');
    await run(memory, `document.querySelector('[data-view=timeline]').click()`);
    await wait(1500);
    await run(memory, `document.getElementById('tl-prev').click()`);   // the invented day is yesterday
    await wait(2500);
    await picture(memory, 'timeline');
  } catch (error) { console.error(error); code = 1; }
  process.exitCode = code;
  app.quit();
});
