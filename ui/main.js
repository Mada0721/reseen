/**
 * Reseen — Electron Main Process
 *
 * Single-instance lock prevents duplicate windows.
 * Search, timeline, settings and explicit sharing of a selected capture.
 */
const {
  app, BrowserWindow, globalShortcut, Tray, Menu,
  ipcMain, screen, nativeImage, nativeTheme, session,
} = require('electron');
const path = require('path');
const fs = require('fs');
const os = require('os');
const { spawn, spawnSync } = require('child_process');
const { authorizeApiRequest, authorizeImageRequest, authorizeIpcChannel, safeExternalUrl, safeQuestionId, originalFile } = require('./ipc-policy');
const { portWatch } = require('./service-port');
const { startupCause } = require('./startup-cause');
const { openDocument } = require('./open-document');
const agentClients = require('./agent-clients');
const Appearance = require('./appearance');

// Before its release the program was called OmniMind: what was kept under that name stays where it is.
const sinceBefore = (folder, before, proof = '') => fs.existsSync(before) && !fs.existsSync(path.join(folder, proof)) ? before : folder;
const PROFILE = path.join(app.getPath('appData'), 'Reseen');
if (app.isPackaged || String(app.getPath('userData')).toLowerCase() === PROFILE.toLowerCase()) {   // not when a test chose its own
  // Electron makes the new folder before this line: only what it holds tells whether it was ever used.
  app.setPath('userData', sinceBefore(PROFILE, path.join(app.getPath('appData'), 'OmniMind'), 'Local State'));
}
// Without its own name, Windows shows the icon of Electron in the taskbar.
app.setAppUserModelId('com.reseen.app');

const API_PORT = 47891;
const API_BASE = `http://127.0.0.1:${API_PORT}`;
const DATA_FOLDER = process.env.RESEEN_DATA || sinceBefore(path.join(os.homedir(), '.reseen'), path.join(os.homedir(), '.omnimind'));
const CONFIG_PATH = path.join(DATA_FOLDER, 'config.json');
// Whoever starts Reseen must see it. Only Windows, at the sign-in, asks for silence.
const QUIET_START = '--hidden';
const showAtStart = !process.argv.includes(QUIET_START);
const ICON = path.join(__dirname, 'assets', 'icon.ico');
let appKey = '';           // see startDaemon
let serviceReady = false;  // the process at the port is known to be ours
let memoryPassword = '';   // kept while the app is open, to restart the service
async function apiFetch(url, options = {}) {
  if (!serviceReady) throw new Error('fetch failed');   // the key goes to nobody else
  return fetch(url, { ...options, headers: { ...(options.headers || {}), Authorization: `Bearer ${appKey}` } });
}
const isDev    = process.argv.includes('--dev');

// These options let another program drive the windows, and so read everything.
if (app.isPackaged && process.argv.slice(1).some(arg => /^--?(inspect|remote-debugging|remote-allow|js-flags|load-extension|user-data-dir|host-rules|proxy|disable-web-security)/i.test(arg))) {
  app.exit(1);
  process.exit(1);
}

// ── Single instance lock ──────────────────────────────────────────────────────
// If a second instance tries to start, just focus the overlay and exit.
if (!app.requestSingleInstanceLock()) {
  app.quit();
  process.exit(0);
}

let overlayWindow  = null;
let settingsWindow = null;
let sharedCapture  = null;
let barWindow      = null;
let promptWindow   = null;
let promptState    = null;
let tray           = null;
let daemonProcess  = null;
let trayPrivate    = false;
const shortcuts    = {};      // what each global shortcut answered: true when it is ours
let startMaximized = false;
let barBounds      = { x: 0, y: 0, width: 720, height: 72 };

// ── Language and theme ────────────────────────────────────────────────────────

let appearanceChoice = Appearance.readChoice(CONFIG_PATH);
const appearance = () => Appearance.resolve(
  { ...appearanceChoice, language: process.env.RESEEN_LANGUAGE || appearanceChoice.language },
  { locale: app.getLocale(), dark: nativeTheme.shouldUseDarkColors });
const t = (text, values) => Appearance.translate(appearance().language, text, values);

// Without this, a light window on a dark Windows gets white buttons that stay white under the mouse.
function tellTheme() {
  const source = ['dark', 'system'].includes(appearanceChoice.appearance) ? appearanceChoice.appearance : 'light';
  if (nativeTheme.themeSource !== source) nativeTheme.themeSource = source;
}

function applyAppearance(choice = {}) {
  const { language } = appearance();
  appearanceChoice = { ...appearanceChoice, ...choice };
  tellTheme();
  for (const window of [overlayWindow, barWindow, settingsWindow, promptWindow]) {
    if (!window || window.isDestroyed()) continue;
    if (window === overlayWindow) window.setTitleBarOverlay(titleBar(SEARCH_BAR));
    if (window === settingsWindow) window.setTitleBarOverlay(titleBar(SETTINGS_BAR));
    if (appearance().language !== language) window.webContents.reload();
    else window.webContents.send('appearance-changed', appearance());
  }
  if (tray) updateTrayMenu();
}

function rendererSurface(senderId) {
  for (const [name, window] of [['overlay', overlayWindow], ['bar', barWindow],
    ['settings', settingsWindow], ['prompt', promptWindow]]) {
    if (window && !window.isDestroyed() && window.webContents.id === senderId) return name;
  }
  return null;
}

function ipcAllowed(event, channel) {
  return event.senderFrame === event.sender.mainFrame &&
    authorizeIpcChannel(rendererSurface(event.sender.id), channel);
}

function keepLocalPage(window) {
  window.webContents.on('will-navigate', event => event.preventDefault());
  window.webContents.setWindowOpenHandler(() => ({ action: 'deny' }));
}

// Sections the search window may ask Settings to open.
const SETTINGS_SECTIONS = ['general', 'privacy', 'mcp', 'image-search', 'restore'];

const SEARCH_SHORTCUT = 'Alt+Space';
const SECOND_SEARCH_SHORTCUT = 'Control+Shift+Space';
const BAR_HEIGHT = { min: 72, max: 560 };

// ── Overlay ───────────────────────────────────────────────────────────────────

// Electron uses device-independent pixels. The work area can shrink after
// startup, for example when a desktop session connects at a different scale.
function fittedBounds(preferredWidth, preferredHeight) {
  const area = screen.getPrimaryDisplay().workArea;
  const width = Math.min(preferredWidth, Math.max(1, area.width - 24));
  const height = Math.min(preferredHeight, Math.max(1, area.height - 24));
  return {
    width, height,
    x: area.x + Math.round((area.width - width) / 2),
    y: area.y + Math.round(Math.min(area.height * 0.13, (area.height - height) / 2)),
  };
}

// The colours of --bg-surface and --text-primary in design-system.css.
const titleBar = height => (appearance().theme === 'light' ? { color: '#FFFFFF', symbolColor: '#1A1D23', height }
  : { color: '#16191F', symbolColor: '#F0F1F3', height });
const SEARCH_BAR = 43, SETTINGS_BAR = 32;      // their heights in overlay.css and settings.css

/** An ordinary window: moved, resized, maximized and closed with the buttons of Windows. */
const ordinary = height => ({
  titleBarStyle: 'hidden', titleBarOverlay: titleBar(height), backgroundColor: titleBar(height).color, icon: ICON,
  minWidth: 480, minHeight: 400,
});

// The size and the place the person gave to the window, kept from one start to the next.
const windowFile = () => path.join(app.getPath('userData'), 'window.json');

function savedBounds() {
  // The first time, a share of the screen: neither lost on a large one nor cramped on a laptop.
  const area = screen.getPrimaryDisplay().workArea;
  const fitted = fittedBounds(Math.round(Math.min(1400, Math.max(900, area.width * 0.7))), Math.round(Math.min(900, Math.max(600, area.height * 0.82))));
  try {
    const saved = JSON.parse(fs.readFileSync(windowFile(), 'utf8'));
    if (!['x', 'y', 'width', 'height'].every(key => Number.isSafeInteger(saved[key]))) return fitted;
    return { ...insideScreen(saved), maximized: saved.maximized === true };
  } catch (_) { return fitted; }
}

/** The same bounds, brought back where a screen can show them: one may have been unplugged. */
function insideScreen(bounds) {
  const area = screen.getDisplayMatching(bounds).workArea;
  const width = Math.min(bounds.width, area.width), height = Math.min(bounds.height, area.height);
  return { width, height,
    x: Math.min(Math.max(bounds.x, area.x), area.x + area.width - width),
    y: Math.min(Math.max(bounds.y, area.y), area.y + area.height - height) };
}

function rememberWindow() {
  if (!overlayWindow || overlayWindow.isDestroyed() || overlayWindow.isMinimized()) return;
  try {
    fs.writeFileSync(windowFile(), JSON.stringify({ ...overlayWindow.getNormalBounds(), maximized: overlayWindow.isMaximized() }));
  } catch (error) { console.error('[window]', error.message); }
}

function createOverlay() {
  const { maximized, ...bounds } = savedBounds();
  startMaximized = maximized === true;
  overlayWindow = new BrowserWindow({
    ...bounds,
    ...ordinary(SEARCH_BAR),
    show: false,
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      contextIsolation: true,
      nodeIntegration: false,
      spellcheck: false,   // Its dictionaries would be downloaded.
    },
  });

  overlayWindow.loadFile(path.join(__dirname, 'src', 'index.html'));
  keepLocalPage(overlayWindow);
  // Closing puts the window away. Reseen goes on near the clock, where it can be left.
  overlayWindow.on('close', event => {
    rememberWindow();
    if (app.isQuitting) return;
    event.preventDefault();
    overlayWindow.hide();
  });
  overlayWindow.on('closed', () => { overlayWindow = null; });

  if (isDev) overlayWindow.webContents.openDevTools({ mode: 'detach' });
}

// ── Selected capture sharing ───────────────────────────────────────────────────────────────

function createBar() {
  barWindow = new BrowserWindow({
    ...barBounds,
    frame: false,
    transparent: true,
    alwaysOnTop: true,
    skipTaskbar: true,
    resizable: false,
    show: false,
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      contextIsolation: true,
      nodeIntegration: false,
      spellcheck: false,   // Its dictionaries would be downloaded.
      backgroundThrottling: false,
    },
  });
  barWindow.setAlwaysOnTop(true, 'screen-saver');
  barWindow.loadFile(path.join(__dirname, 'src', 'bar.html'));
  keepLocalPage(barWindow);
  barWindow.on('blur', hideShare);
  barWindow.on('closed', () => { sharedCapture = null; barWindow = null; });
}

/** Hiding a window leaves the keyboard with it on Windows; minimizing gives it back to the previous one. */
function dismiss(window) {
  if (!window?.isVisible()) return;
  if (process.platform === 'win32' && window.isFocused()) window.minimize();
  window.hide();
}

function hideShare() {
  if (!barWindow || !sharedCapture) return;
  sharedCapture = null;
  barWindow.webContents.send('share-capture', 0);
  barWindow.hide();
}

function shareCapture(id) {
  sharedCapture = id;
  if (!barWindow) {
    createBar();
    barWindow.webContents.once('did-finish-load', () => {
      if (sharedCapture) showShare();
    });
  } else if (!barWindow.webContents.isLoading()) showShare();
}

function showShare() {
  barBounds = fittedBounds(720, 560);
  if (barWindow.isMinimized()) barWindow.restore();
  barWindow.setBounds(barBounds);
  barWindow.show();
  barWindow.focus();
  barWindow.webContents.send('share-capture', sharedCapture);
}

// ── Settings ──────────────────────────────────────────────────────────────────

function createSettings(section) {
  const target = SETTINGS_SECTIONS.includes(section) ? section : null;
  if (settingsWindow) {
    if (settingsWindow.isMinimized()) settingsWindow.restore();
    settingsWindow.focus();
    if (target) settingsWindow.webContents.send('show-section', target);
    return;
  }

  settingsWindow = new BrowserWindow({
    ...fittedBounds(960, 720),
    ...ordinary(SETTINGS_BAR),
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      contextIsolation: true,
      nodeIntegration: false,
      spellcheck: false,   // Its dictionaries would be downloaded.
    },
  });

  settingsWindow.loadFile(path.join(__dirname, 'src', 'settings.html'), target ? { hash: target } : {});
  keepLocalPage(settingsWindow);
  settingsWindow.on('closed', () => { settingsWindow = null; });
}

// ── Overlay show/toggle ───────────────────────────────────────────────────────

function showOverlay(tab) {
  if (!overlayWindow || overlayWindow.isDestroyed()) createOverlay();
  bringForward();
  overlayWindow.webContents.send(tab ? 'switch-tab' : 'focus-search', tab || undefined);
}

function bringForward() {
  if (overlayWindow.isMinimized()) overlayWindow.restore();
  if (startMaximized) { startMaximized = false; overlayWindow.maximize(); }
  overlayWindow.show();
  overlayWindow.focus();
}

function toggleOverlay() {
  if (!overlayWindow || overlayWindow.isDestroyed()) {
    createOverlay();
    bringForward();
    overlayWindow.webContents.once('did-finish-load', () => overlayWindow.webContents.send('focus-search'));
    return;
  }
  // Behind another window, it comes to the front. The keys that called it also put it away.
  overlayWindow.isVisible() && overlayWindow.isFocused() ? dismiss(overlayWindow) : showOverlay();
}

// ── Tray ──────────────────────────────────────────────────────────────────────

function createTray() {
  try {
    tray = new Tray(path.join(__dirname, 'assets', 'tray-icon.png'));
  } catch (_) {
    tray = new Tray(nativeImage.createEmpty());
  }
  tray.setToolTip('Reseen');
  tray.on('click', () => showOverlay());   // clicking there already took the keyboard from the window
  updateTrayMenu(false);
}

function updateTrayMenu(isPrivate = trayPrivate) {
  trayPrivate = isPrivate;
  tray.setContextMenu(Menu.buildFromTemplate([
    {
      label: shortcuts[SEARCH_SHORTCUT] ? `${t('Search my memory')}   Alt+${t('Space')}`
        : t('Search my memory (Alt+Space is used by another app)'),
      click: toggleOverlay,
    },
    { type: 'separator' },
    {
      label: isPrivate ? t('Resume capture (private mode is on)') : t('Turn on private mode'),
      click: togglePrivateMode,
    },
    { type: 'separator' },
    { label: t('Timeline'), click: () => showOverlay('timeline') },
    { label: t('Settings'), click: () => createSettings() },
    { type: 'separator' },
    { label: t('Restart Reseen'), click: () => restartApp() },
    { label: t('Quit Reseen'), click: () => app.quit() },
  ]));
}

// ── Shortcuts ─────────────────────────────────────────────────────────────────

async function togglePrivateMode() {
  try {
    const res  = await apiFetch(`${API_BASE}/api/settings/private-mode/toggle`, { method: 'POST' });
    const data = await res.json();
    updateTrayMenu(data.private_mode);
    overlayWindow?.webContents.send('private-mode-changed', data.private_mode);
  } catch (_) {}
}

/** False when another app already has this shortcut: the texts must not promise it then. */
function register(shortcut, run) {
  try { shortcuts[shortcut] = globalShortcut.register(shortcut, run); } catch (_) { shortcuts[shortcut] = false; }
  if (!shortcuts[shortcut]) console.warn(`${shortcut} is used by another app.`);
}

function registerShortcuts() {
  register(SEARCH_SHORTCUT, toggleOverlay);
  register(SECOND_SEARCH_SHORTCUT, toggleOverlay);
  if (fs.existsSync(extraShortcutsFile())) chooseExtraShortcuts(true);
  updateTrayMenu();
}

const EXTRA_SHORTCUTS = { 'Alt+P': togglePrivateMode };
const extraShortcutsFile = () => path.join(app.getPath('userData'), 'extra-shortcuts');   // there when wanted

function chooseExtraShortcuts(wanted) {
  for (const [shortcut, run] of Object.entries(EXTRA_SHORTCUTS)) {
    if (shortcuts[shortcut]) globalShortcut.unregister(shortcut);
    delete shortcuts[shortcut];
    if (wanted) register(shortcut, run);
  }
}

// ── Daemon ────────────────────────────────────────────────────────────────────

const LOG_PATH = path.join(DATA_FOLDER, 'daemon.log');

/** Nothing is sent to the port before its owner is known to be the service just started. */
async function waitForService(child) {
  const { dialog } = require('electron');
  const whoAnswers = portWatch(API_PORT, child.pid);
  let strangerSince = 0;
  while (child === daemonProcess && !app.isQuitting) {
    const { answer, name = '' } = await whoAnswers().catch(error => {
      console.error('[service] The owner of the port is unknown:', error.message);
      return { answer: 'other' };
    });
    if (child !== daemonProcess || app.isQuitting) return;
    if (answer === 'ours') {
      serviceReady = true;
      connectToSSE();
      return;
    }
    if (answer === 'none') strangerSince = 0;
    else strangerSince ||= Date.now();
    // The service of a window that was just closed leaves the port by itself.
    if (strangerSince && Date.now() - strangerSince > 10000) {
      const { response } = await dialog.showMessageBox({ type: 'error', title: 'Reseen',
        message: t('Another program is using the address Reseen needs.'),
        detail: `${t('Close it, then restart Reseen. Your memory was not sent to it.')}\n\n${name} (port ${API_PORT})`.trim(),
        buttons: [t('Restart Reseen'), t('Close')] });
      if (response === 0) restartApp();
      return;
    }
    await new Promise(resolve => setTimeout(resolve, 300));
  }
}

function startDaemon() {
  let executable;
  let args = [];

  if (app.isPackaged) {
    const exeName   = process.platform === 'win32' ? 'reseen-daemon.exe' : 'reseen-daemon';
    executable = path.join(process.resourcesPath, exeName);
  } else {
    const daemonPath = path.join(__dirname, '..', 'daemon', 'main.py');
    const localPython = path.join(__dirname, '..', '.venv',
      process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python');
    executable = fs.existsSync(localPython) ? localPython : 'python';
    args = [daemonPath];
  }

  // The service watches this process, so that it never outlives the app, even after a crash.
  const child = daemonProcess = spawn(executable, args, { windowsHide: true,
    env: { ...process.env, RESEEN_DATA: DATA_FOLDER, RESEEN_PARENT_PID: String(process.pid), RESEEN_LAUNCH: 'stdin' } });
  // New for each service and never written anywhere: it travels through a private pipe.
  appKey = require('crypto').randomBytes(48).toString('base64url');
  daemonProcess.stdin.on('error', () => {});
  daemonProcess.stdin.write(`${JSON.stringify({ key: appKey, password: memoryPassword })}\n`);
  closedProcesses = new Set();
  closeToOthers();

  let said = '';   // its last lines name the cause when it cannot start
  const listen = (stream, show) => stream?.on('data', d => {
    said = (said + d).slice(-8000);
    show('[daemon]', d.toString().trim());
  });
  listen(daemonProcess.stdout, console.log);
  listen(daemonProcess.stderr, console.error);
  daemonProcess.on('error', error => {
    console.error(`[daemon] Could not start ${executable}: ${error.message}`);
    if (!app.isQuitting) require('electron').dialog.showMessageBox({
      type: 'error', title: 'Reseen',
      message: t('Reseen could not start its background service.'),
      detail: `${executable}\n${error.message}\n\n${t('Reinstall Reseen, then try again.')}`,
    });
  });

  // If daemon exits quickly it likely crashed — show a notification
  daemonProcess.on('exit', (code) => {
    if (child === daemonProcess) { daemonProcess = null; serviceReady = false; }   // another program may take the port now
    if (code === 79) {   // the memory is protected by a password
      const wrong = Boolean(memoryPassword);
      memoryPassword = '';
      if (!app.isQuitting) showPrompt({ kind: 'password', wrong });
      return;
    }
    if (code !== 0 && code !== null) {
      console.error(`[daemon] Exited with code ${code} — check ${LOG_PATH}`);
      // Show error dialog after a short delay to avoid startup noise
      setTimeout(() => { if (!app.isQuitting) explainStop(code, startupCause(code, said)); }, 3000);
    }
  });
  if (child.pid) waitForService(child);
}

/** The true cause, and what the person can do about it. */
async function explainStop(code, cause) {
  const { dialog, shell } = require('electron');
  const keyFile = path.join(DATA_FOLDER, 'recovery-key.txt');
  const tell = (message, detail, buttons) => dialog.showMessageBox({ type: 'error', title: 'Reseen', message, detail,
    ...(buttons && { buttons, defaultId: buttons.length - 1, cancelId: buttons.length - 1 }) });
  if (cause === 'locked') {   // the memory is there, but its key does not open here
    await tell(t('Your memory is locked.'), `${t('This Windows account cannot open it. Save your recovery key in this file, then start Reseen again. Nothing was deleted.')}\n\n${keyFile}`);
  } else if (cause === 'lost-key') {
    await tell(t('Your memory is locked.'), `${t('The file that holds its key is missing or damaged. Save your recovery key in this file, then start Reseen again. Nothing was deleted.')}\n\n${keyFile}`);
  } else if (cause === 'wrong-key') {
    await tell(t('Your memory is locked.'), `${t('The recovery key written in this file does not open it. Check it, then start Reseen again. Nothing was deleted.')}\n\n${keyFile}`);
  } else if (cause === 'newer') {
    await tell(t('Your memory was written by a newer version of Reseen.'), t('Nothing was changed. Install the latest version of Reseen to open it.'));
  } else if (cause === 'damaged') {
    const { response } = await tell(t('Your memory is damaged and cannot be opened.'),
      t('It was left as it is. If you saved a copy (.reseen file), Reseen can put the damaged memory aside, start empty and bring your copy back.'),
      [t('Put it aside and start empty'), t('Open the log'), t('Close')]);
    if (response === 0) putAside();
    if (response === 1) shell.openPath(LOG_PATH);
  } else {
    const { response } = await tell(t('The background service stopped (code {code}).', { code }),
      `${cause === 'port' ? t('Another program is using port {port}. Close it, then restart Reseen.', { port: API_PORT }) : t('Your memories stay on this computer. Restart Reseen, or open the log for details.')}\n\n${LOG_PATH}`,
      [t('Open the log'), t('Restart Reseen'), t('Close')]);
    if (response === 0) shell.openPath(LOG_PATH);
    if (response === 1) restartApp();
  }
}

/** The damaged memory keeps everything it has, under another name. Its copy is asked for at once. */
function putAside() {
  if (daemonProcess) return;
  try {
    fs.renameSync(DATA_FOLDER, `${DATA_FOLDER}-damaged-${new Date().toISOString().replace(/\D/g, '').slice(0, 14)}`);
  } catch (error) {
    explainStop(error.code || 1, 'unknown');
    return;
  }
  fs.mkdirSync(DATA_FOLDER, { recursive: true });
  startDaemon();
  whenReady().then(ready => { if (ready) createSettings('restore'); });
}

/** True once the service answers, false when it stopped instead. */
async function whenReady() {
  while (daemonProcess && !serviceReady && !app.isQuitting) await new Promise(resolve => setTimeout(resolve, 300));
  return serviceReady;
}

// The pages and the main process hold the key and show the memory: the service, which can speak to
// Windows, closes each of them to the other programs as soon as it exists.
let closedProcesses = new Set();
function closeToOthers() {
  if (process.platform !== 'win32' || !daemonProcess?.stdin?.writable) return;
  const added = app.getAppMetrics().map(({ pid }) => pid).filter(pid => pid && !closedProcesses.has(pid));
  if (!added.length) return;
  added.forEach(pid => closedProcesses.add(pid));
  daemonProcess.stdin.write(`${JSON.stringify({ close: added })}\n`);
}
app.on('web-contents-created', (_event, contents) => {
  contents.on('did-start-loading', closeToOthers);
  contents.on('did-finish-load', closeToOthers);
});
setInterval(closeToOthers, 15000).unref();   // the helpers of the browser engine start on their own

/** The packaged service is two processes: ending the first one alone leaves the other running. */
function stopDaemon() {
  const child = daemonProcess;
  daemonProcess = null;
  serviceReady = false;
  if (!child?.pid) return;
  child.removeAllListeners('exit');
  child.stdin?.end();   // the service leaves by itself; no other program may stop it from outside
  if (process.platform === 'win32') spawnSync('taskkill', ['/PID', String(child.pid), '/T', '/F'], { windowsHide: true });
  else child.kill();
}

// ── Questions that only the person can answer ─────────────────────────────────

function showPrompt(state) {
  promptState = state;
  if (promptWindow && !promptWindow.isDestroyed()) {
    promptWindow.webContents.reload();
    promptWindow.show();
    return;
  }
  promptWindow = new BrowserWindow({
    width: 460, height: state.kind === 'password' ? 270 : 330, frame: false, resizable: false,
    alwaysOnTop: true, show: false, title: 'Reseen',
    webPreferences: { preload: path.join(__dirname, 'preload.js'), contextIsolation: true, nodeIntegration: false, spellcheck: false },
  });
  promptWindow.loadFile(path.join(__dirname, 'src', 'prompt.html'));
  keepLocalPage(promptWindow);
  promptWindow.once('ready-to-show', () => promptWindow?.show());
  // Closed with Alt+F4: no answer is a refusal.
  promptWindow.on('closed', () => { promptWindow = null; answerPrompt(false); });
}

/** Programs that want to read the memory, one question at a time. */
async function askAboutPrograms() {
  if (promptState || app.isQuitting) return;
  try {
    const res = await apiFetch(`${API_BASE}/api/agents/programs`);
    const question = res.ok && (await res.json()).questions[0];
    if (question && safeQuestionId(question.id) && !promptState) showPrompt({ kind: 'program', question });
  } catch (_) { /* asked again at the next event */ }
}

async function answerPrompt(answer) {
  const state = promptState;
  if (!state || state.answered || app.isQuitting) return;
  state.answered = true;
  if (state.kind === 'password') {
    memoryPassword = typeof answer === 'string' ? answer.slice(0, 500) : '';
    promptState = null;
    promptWindow?.close();
    if (memoryPassword) startDaemon();
    else app.quit();
    return;
  }
  await apiFetch(`${API_BASE}/api/agents/programs/${safeQuestionId(state.question.id)}`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ allowed: answer === true }),
  }).catch(() => {});
  if (promptState === state) promptState = null;
  promptWindow?.close();
  setTimeout(askAboutPrograms, 300);
}

ipcMain.handle('prompt-state', event => (ipcAllowed(event, 'prompt-state') ? promptState : null));
ipcMain.handle('prompt-answer', (event, answer) => {
  if (ipcAllowed(event, 'prompt-answer')) return answerPrompt(answer);
});

// ── SSE client (real-time status from daemon) ─────────────────────────────────

let liveMessages = null;

function connectToSSE() {
  if (liveMessages || !serviceReady) return;
  const http = require('http');
  const req = liveMessages = http.get(`http://127.0.0.1:${API_PORT}/api/events`, {
    headers: { Authorization: `Bearer ${appKey}` },
  }, res => {
    res.on('error', () => {});
    if (res.statusCode !== 200) { res.resume(); return; }
    let buf = '';
    res.on('data', chunk => {
      buf += chunk.toString();
      const lines = buf.split('\n');
      buf = lines.pop(); // keep incomplete last line
      for (const line of lines) {
        if (!line.startsWith('data: ')) continue;
        try {
          const { type, data = {} } = JSON.parse(line.slice(6));
          if (type === 'connected' || type === 'agent_access') askAboutPrograms();
          if (type === 'capture' || type === 'status') {
            overlayWindow?.webContents.send('status-update', data);
            if (typeof data.private_mode === 'boolean') {
              updateTrayMenu(data.private_mode);
            }
          }
        } catch (_) {}
      }
    });
  });
  req.on('error', () => {});
  req.on('close', () => { liveMessages = null; setTimeout(connectToSSE, 2000); });
  req.setTimeout(0); // no timeout — persistent connection
}

// ── IPC ───────────────────────────────────────────────────────────────────────

ipcMain.on('get-appearance', event => {
  event.returnValue = rendererSurface(event.sender.id) ? appearance() : null;
});
// Reseen never captures itself: the keyboard goes back to the window used before, which is captured,
// and this one stays in view. Like dismiss(), since blur() would give it to any window kept on top.
ipcMain.on('look-behind', event => {
  if (!ipcAllowed(event, 'look-behind')) return;
  overlayWindow.minimize();
  overlayWindow.showInactive();
});
ipcMain.on('open-settings', (event, section) => { if (ipcAllowed(event, 'open-settings')) createSettings(section); });

// ── Auto-start (Windows registry via Electron) ────────────────────────────────
const LOGIN_ARGS = [...(app.isPackaged ? [] : [__dirname]), QUIET_START];

/** Earlier versions registered no silence: without this, the window would open at each sign-in. */
function quietAtLogin() {
  if (app.isPackaged && app.getLoginItemSettings().openAtLogin) app.setLoginItemSettings({ openAtLogin: true, args: LOGIN_ARGS });
}

ipcMain.on('toggle-startup', (event, enable) => {
  if (!ipcAllowed(event, 'toggle-startup') || typeof enable !== 'boolean') return;
  app.setLoginItemSettings({ openAtLogin: enable, args: LOGIN_ARGS });
});

ipcMain.handle('get-startup-enabled', event => {
  if (!ipcAllowed(event, 'get-startup-enabled')) return false;
  return app.getLoginItemSettings({ args: LOGIN_ARGS }).openAtLogin;
});

ipcMain.on('open-overlay-with-detail', (event, id) => {
  if (!ipcAllowed(event, 'open-overlay-with-detail') || !Number.isSafeInteger(id) || id < 1) return;
  showOverlay();
  overlayWindow?.webContents.send('open-detail', id);
});

ipcMain.on('share-capture', (event, id) => {
  if (ipcAllowed(event, 'share-capture') && Number.isSafeInteger(id) && id > 0) shareCapture(id);
});
ipcMain.on('hide-bar', event => { if (ipcAllowed(event, 'hide-bar')) hideShare(); });
ipcMain.on('resize-bar', (event, height) => {
  if (!ipcAllowed(event, 'resize-bar') || !Number.isFinite(height)) return;
  barBounds.height = Math.round(Math.min(Math.max(height, BAR_HEIGHT.min), BAR_HEIGHT.max));
  barWindow.setBounds(barBounds);
});


ipcMain.handle('get-api-base', () => API_BASE);
ipcMain.handle('get-extension-token', event => {
  if (!ipcAllowed(event, 'get-extension-token')) return '';
  return apiFetch(`${API_BASE}/api/settings/privacy/extension-key`).then(res => res.json()).then(({ key }) => key || '').catch(() => '');
});

/** How an agent starts Reseen's MCP program. */
function mcpLaunch() {
  if (app.isPackaged) return { command: path.join(process.resourcesPath, 'reseen-mcp.exe'), args: [], url: `${API_BASE}/mcp`,
    cli: [path.join(process.resourcesPath, 'reseen-cli.exe')] };
  const localPython = path.join(__dirname, '..', '.venv', 'Scripts', 'python.exe');
  const python = fs.existsSync(localPython) ? localPython : 'python';
  return {
    command: python,
    cli: [python, path.join(__dirname, '..', 'mcp', 'cli.py')],
    args: [path.join(__dirname, '..', 'mcp', 'server.py')],
    url: `${API_BASE}/mcp`,
  };
}

ipcMain.handle('list-agents', event => (ipcAllowed(event, 'list-agents') ? agentClients.list() : []));
ipcMain.handle('agent-configuration', (event, id, token) =>
  (ipcAllowed(event, 'agent-configuration') ? agentClients.configuration(id, mcpLaunch(), token) : null));
ipcMain.handle('connect-agent', (event, id, token) =>
  (ipcAllowed(event, 'connect-agent') ? agentClients.connect(id, mcpLaunch(), token) : { ok: false }));

ipcMain.handle('api-request', async (event, request) => {
  const { method, path: p, body } = request || {};
  if (event.senderFrame !== event.sender.mainFrame ||
      !authorizeApiRequest(rendererSurface(event.sender.id), method, p, body, sharedCapture)) {
    return { ok: false, status: 403, error: 'API operation unavailable in this window' };
  }
  try {
    const res = await apiFetch(`${API_BASE}${p}`, {
      method,
      headers: { 'Content-Type': 'application/json' },
      body:    body ? JSON.stringify(body) : undefined,
    });
    // Attempt JSON parse; fall back to text on malformed responses (e.g. 500 HTML body)
    let data = null;
    const ct = res.headers.get('content-type') || '';
    if (ct.includes('application/json')) {
      try { data = await res.json(); } catch (_) { data = null; }
    } else {
      // Non-JSON body (error page, plain text) — treat as failure
      await res.text().catch(() => {});
    }
    if (res.ok && method === 'POST' && p === '/api/settings/privacy/password') {
      memoryPassword = String(body?.new || '');
      // The memory gets its new key when the service starts: now, not at the next evening.
      if (memoryPassword) restartService();
    }
    const changed = body?.settings || {};
    if (res.ok && p === '/api/settings' && ('language' in changed || 'appearance' in changed)) {
      const { language = appearanceChoice.language, appearance: theme = appearanceChoice.appearance } = changed;
      applyAppearance({ language, appearance: theme });
    }
    return { ok: res.ok, status: res.status, data };
  } catch (e) {
    return { ok: false, error: e.message };
  }
});

ipcMain.handle('open-url', (event, value) => {
  if (!ipcAllowed(event, 'open-url')) return false;
  const url = safeExternalUrl(value);
  if (!url) return false;
  return require('electron').shell.openExternal(url);
});

/** Looks for the original of a saved file, and on request shows it in its folder or opens it at a page. */
ipcMain.handle('original-file', async (event, id, act, page) => {
  const nothing = { state: '', opens: false, others: [] };
  if (!ipcAllowed(event, 'original-file') || !Number.isSafeInteger(id) || id < 1) return nothing;
  try {
    // The path comes from the service, which has just checked that it is the same file. The page never sees it.
    const res = await apiFetch(`${API_BASE}/api/captures/${id}/original`);
    const { path: file, viewer, ...found } = res.ok ? originalFile(await res.json()) : nothing;
    const { shell } = require('electron');
    if (file && act === 'show') shell.showItemInFolder(file);
    if (act === 'open') found.opened = Boolean(file && found.opens) && await openDocument(file, page, viewer, where => shell.openPath(where));
    return found;
  } catch (_) { return nothing; }
});

ipcMain.on('open-language-settings', event => {
  if (ipcAllowed(event, 'open-language-settings')) require('electron').shell.openExternal('ms-settings:regionlanguage');
});

ipcMain.handle('open-daemon-log', event => {
  if (!ipcAllowed(event, 'open-daemon-log')) return false;
  require('electron').shell.openPath(LOG_PATH);
});

ipcMain.handle('shortcut-state', event => (ipcAllowed(event, 'shortcut-state') ? { ...shortcuts } : {}));
ipcMain.handle('extra-shortcuts', (event, wanted) => {
  if (!ipcAllowed(event, 'extra-shortcuts')) return;
  if (wanted === true) fs.writeFileSync(extraShortcutsFile(), '');
  else fs.rmSync(extraShortcutsFile(), { force: true });
  chooseExtraShortcuts(wanted === true);
});

function restartService() {
  return new Promise(resolve => {
    stopDaemon();
    // Give the process 1.5s to die before restarting
    setTimeout(() => {
      if (!app.isQuitting) startDaemon();
      resolve({ ok: true });
    }, 1500);
  });
}

ipcMain.handle('choose-folder', async event => {
  if (!ipcAllowed(event, 'choose-folder')) return '';
  const { canceled, filePaths } = await require('electron').dialog.showOpenDialog(settingsWindow, {
    title: t('Choose a folder to remember'), properties: ['openDirectory'] });
  return canceled ? '' : filePaths?.[0] || '';
});

ipcMain.handle('restart-daemon', event => (
  ipcAllowed(event, 'restart-daemon') ? restartService() : { ok: false }));

// ── A copy of the memory, and its return ──────────────────────────────────────
// The person points at the file here: a page never names a path, nor learns one it did not choose.

const COPY = [{ name: 'Reseen', extensions: ['reseen'] }];
let copyToRestore = '';

/** '' when the service accepted, or its code (api/routes/backup.py). */
async function askBackup(route, body) {
  try {
    const res = await apiFetch(`${API_BASE}/api/backup${route}`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
    if (res.ok) return '';
    const { detail } = await res.json();
    return typeof detail === 'string' ? detail : 'failed';
  } catch (_) { return 'silent'; }
}

ipcMain.handle('save-memory', async (event, current) => {
  if (!ipcAllowed(event, 'save-memory')) return { error: 'failed' };
  const { canceled, filePath } = await require('electron').dialog.showSaveDialog(settingsWindow, {
    title: t('Save a copy of my memory'), filters: COPY,
    defaultPath: path.join(app.getPath('documents'), `Reseen ${new Date().toLocaleDateString('sv')}.reseen`) });
  if (canceled || !filePath) return { canceled: true };
  const target = /\.reseen$/i.test(filePath) ? filePath : `${filePath}.reseen`;
  // Windows asked before replacing the file it was given, not one whose name was completed here.
  return { error: await askBackup('', { path: target, current: String(current || '').slice(0, 500), replace: target === filePath && fs.existsSync(target) }) };
});

ipcMain.handle('choose-memory', async event => {
  if (!ipcAllowed(event, 'choose-memory')) return '';
  const { canceled, filePaths } = await require('electron').dialog.showOpenDialog(settingsWindow, {
    title: t('Choose the copy of your memory'), filters: [{ ...COPY[0], extensions: ['reseen', 'remivue'] }], properties: ['openFile'] });
  if (canceled || !filePaths?.length) return '';
  copyToRestore = filePaths[0];
  return path.basename(copyToRestore);
});

ipcMain.handle('restore-memory', async (event, secret) => {
  if (!ipcAllowed(event, 'restore-memory') || !copyToRestore) return { error: 'failed' };
  const given = String(secret || '').slice(0, 500);
  // One field for both: whoever types should not have to say which one it is.
  let error = given.length <= 200 ? await askBackup('/restore', { path: copyToRestore, recovery_key: given }) : 'wrong-key';
  if (error === 'wrong-key') error = await askBackup('/restore', { path: copyToRestore, password: given });
  if (!error) finishRestore();
  return { error };
});

// ── The open file ─────────────────────────────────────────
// The person chooses the place here, after reading what the file is: a page can name neither a file nor a folder.
const OPEN_FILE = [{ name: 'JSONL', extensions: ['jsonl'] }];

async function askOpenMemory(method, route, body) {
  const res = await apiFetch(`${API_BASE}/api/open-memory${route}`, {
    method, headers: { 'Content-Type': 'application/json' }, ...(body && { body: JSON.stringify(body) }) });
  const data = await res.json();
  if (!res.ok) throw new Error(typeof data.detail === 'string' ? data.detail : 'failed');
  return data;
}

/** A large memory takes long: the window can close, and says how far it is when it is there. */
async function openMemoryDone(page) {
  for (;;) {
    const job = await askOpenMemory('GET', '');
    if (job.total && !page.isDestroyed?.()) page.send('open-memory-progress', Math.floor(job.done / job.total * 100));
    if (job.state === 'done') return job.result;
    if (job.state !== 'working') throw new Error(job.error || 'failed');
    await new Promise(resolve => setTimeout(resolve, 300));
  }
}

/** Runs one exchange with the person. The window stays while a system dialog is in front of it. */
async function withOpenFile(event, work) {
  const { dialog, BrowserWindow } = require('electron');
  const parent = BrowserWindow.fromWebContents(event.sender);
  const ask = async (message, detail, act) => (await dialog.showMessageBox(parent, {
    type: 'warning', title: 'Reseen', message, detail, buttons: [act, t('Cancel')], defaultId: 1, cancelId: 1, noLink: true })).response === 0;
  try {
    return await work(dialog, parent, ask) || { canceled: true };
  } catch (error) {
    return { error: String(error.message || 'failed') };
  }
}

ipcMain.handle('save-open-memory', (event, project) => {
  if (!ipcAllowed(event, 'save-open-memory') || !(project === null || Number.isSafeInteger(project) && project > 0)) return { error: 'failed' };
  return withOpenFile(event, async (dialog, parent, ask) => {
    const held = await askOpenMemory('GET', `/export${project ? `?project_id=${project}` : ''}`);
    if (!await ask(t('This file will not be encrypted.'), [
      t('Anyone who opens it can read what it holds: {n} captures and {m} approved memories, without pictures.', { n: held.observations, m: held.claims }),
      t('It is made to be read by another program. Once it is copied somewhere, Reseen cannot take it back.'),
      t('For a safe copy of your memory, choose Settings, Privacy instead: that one is encrypted.')].join('\n\n'), t('Choose where to save it'))) return null;
    const { canceled, filePath } = await dialog.showSaveDialog(parent, { title: t('Save as an open file'), filters: OPEN_FILE,
      defaultPath: path.join(app.getPath('documents'), `Reseen ${new Date().toLocaleDateString('sv')}.jsonl`) });
    if (canceled || !filePath) return null;
    const target = /\.jsonl$/i.test(filePath) ? filePath : `${filePath}.jsonl`;
    await askOpenMemory('POST', '/export', { path: target, project_id: project, replace: target === filePath && fs.existsSync(target) });
    return { result: await openMemoryDone(event.sender), saved: path.basename(target) };
  });
});

ipcMain.handle('bring-open-memory', event => {
  if (!ipcAllowed(event, 'bring-open-memory')) return { error: 'failed' };
  return withOpenFile(event, async (dialog, parent, ask) => {
    const { canceled, filePaths } = await dialog.showOpenDialog(parent, { title: t('Bring in an open file'), filters: OPEN_FILE, properties: ['openFile'] });
    if (canceled || !filePaths?.length) return null;
    const found = await askOpenMemory('POST', '/look', { path: filePaths[0] });
    const left = found.excluded + found.too_old + found.claims_left_out;
    if (!await ask(t('Bring in {n} captures and {m} approved memories?', { n: found.observations, m: found.claims }), [
      t('Only bring in a file you trust: what it holds will appear in your searches.'),
      found.already_here ? t('Already here, left as they are: {n}.', { n: found.already_here }) : '',
      found.deleted_here ? t('Deleted before, not brought back: {n}.', { n: found.deleted_here }) : '',
      left ? t('Left out by your privacy rules or your retention time: {n}.', { n: left }) : '',
      t('No agent receives access to it.')].filter(Boolean).join('\n\n'), t('Bring in'))) return null;
    await askOpenMemory('POST', '/import', { path: filePaths[0] });
    return { result: await openMemoryDone(event.sender) };
  });
});

const backupState = () => apiFetch(`${API_BASE}/api/backup`).then(res => res.json()).catch(() => null);

/** The return takes its place when the service starts. Goes on when Settings is closed. */
async function finishRestore() {
  let state;
  do {
    await new Promise(resolve => setTimeout(resolve, 500));
    state = await backupState();
  } while (state?.state === 'restoring' && !app.isQuitting);
  if (state?.state !== 'ready' || app.isQuitting) return;
  const expired = state.result?.expired || 0;
  copyToRestore = '';
  await restartService();
  if (!await whenReady() || (await backupState())?.at_start !== 'restored') return;   // Settings says why
  applyAppearance(Appearance.readChoice(CONFIG_PATH));
  settingsWindow?.close();
  if (expired) await require('electron').dialog.showMessageBox({ type: 'info', title: 'Reseen', message: t('Your memory is back.'),
    detail: t('{n} captures had passed the time you chose to keep them, so they were not brought back.', { n: expired }) });
  overlayWindow?.webContents.reload();
  showOverlay();
}

// ── Second instance ───────────────────────────────────────────────────────────

// Files are read once: an update made while Reseen stays open is used only after a restart.
const RUNNING_CODE = codeStamp();

function codeStamp() {
  const files = app.isPackaged ? [process.execPath, path.join(process.resourcesPath, 'app.asar'),
    path.join(process.resourcesPath, process.platform === 'win32' ? 'reseen-daemon.exe' : 'reseen-daemon')]
    : [__dirname, ...['daemon', 'api', 'api/routes'].map(folder => path.join(__dirname, '..', folder))].flatMap(folder => {
      try {
        return fs.readdirSync(folder).filter(name => /\.(js|py)$/.test(name)).map(name => path.join(folder, name));
      } catch (_) { return []; }
    });
  return files.map(file => { try { return `${file}:${fs.statSync(file).mtimeMs}`; } catch (_) { return file; } }).join('|');
}

function restartApp() {
  app.relaunch({ args: process.argv.slice(1).filter(arg => arg !== QUIET_START) });
  app.quit();
}

ipcMain.on('restart-app', event => { if (ipcAllowed(event, 'restart-app')) restartApp(); });

app.on('second-instance', () => {
  if (codeStamp() !== RUNNING_CODE) { restartApp(); return; }
  // The installed pages never change while the app runs: reloading them would only lose the search in progress.
  if (app.isPackaged) { showOverlay(); return; }
  // Reload all renderer windows so updated HTML/JS/CSS is picked up immediately
  if (overlayWindow && !overlayWindow.isDestroyed()) {
    overlayWindow.webContents.once('did-finish-load', () => {
      bringForward();
      overlayWindow.webContents.send('focus-search');
    });
    overlayWindow.webContents.reload();
  } else {
    toggleOverlay();
  }
});

// ── Lifecycle ─────────────────────────────────────────────────────────────────

app.whenReady().then(() => {
  // Earlier versions let the browser cache keep pictures of deleted captures.
  session.defaultSession.clearCache().catch(error => console.error('[cache]', error.message));
  session.defaultSession.webRequest.onBeforeSendHeaders(
    { urls: [`${API_BASE}/*`] },
    (details, callback) => {
      const surface = rendererSurface(details.webContentsId);
      if (serviceReady && authorizeImageRequest(surface, details.method, details.url)) {
        details.requestHeaders.Authorization = `Bearer ${appKey}`;
      }
      callback({ requestHeaders: details.requestHeaders });
    }
  );
  if (process.platform === 'darwin') app.dock.hide();
  tellTheme();
  nativeTheme.on('updated', () => applyAppearance());
  screen.on('display-metrics-changed', () => {
    for (const window of [overlayWindow, settingsWindow]) {
      if (window && !window.isDestroyed() && !window.isMaximized()) window.setBounds(insideScreen(window.getNormalBounds()));
    }
  });
  quietAtLogin();
  createTray();
  createOverlay();   // the window first: the person who started Reseen looks for it
  if (showAtStart) overlayWindow.once('ready-to-show', () => showOverlay());
  registerShortcuts();
  startDaemon();
  console.log('Reseen ready.');
});

app.on('window-all-closed', e => e.preventDefault());

app.on('before-quit', () => {
  app.isQuitting = true;
  stopDaemon();
  globalShortcut.unregisterAll();
});
