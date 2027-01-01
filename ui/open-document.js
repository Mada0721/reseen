/** Opens a document found again, at its page when the program that shows PDF files can. Never through a shell. */
const { spawn } = require('child_process');
const path = require('path');
const { pathToFileURL } = require('url');

const inAddress = (file, page) => [`${pathToFileURL(file).href}#page=${page}`];
const VIEWERS = {
  'msedge.exe': inAddress, 'chrome.exe': inAddress, 'brave.exe': inAddress, 'firefox.exe': inAddress,
  'acrobat.exe': (file, page) => ['/A', `page=${page}`, file],
  'acrord32.exe': (file, page) => ['/A', `page=${page}`, file],
  'sumatrapdf.exe': (file, page) => ['-page', String(page), file],
};

/** Arguments for this viewer, or null: the file is then opened as usual, at its first page. */
function atPage(file, page, viewer) {
  if (!Number.isSafeInteger(page) || page < 1 || page > 100000 || path.extname(file).toLowerCase() !== '.pdf' ||
      typeof viewer !== 'string' || !path.isAbsolute(viewer)) return null;
  const name = path.basename(viewer).toLowerCase();
  return Object.hasOwn(VIEWERS, name) ? VIEWERS[name](file, page) : null;
}

/** True once a program has the file. `openPath` is the ordinary way of Windows: a text says why it failed. */
async function openDocument(file, page, viewer, openPath, start = spawn) {
  const args = atPage(file, page, viewer);
  if (args) {
    const started = await new Promise(resolve => {
      const child = start(viewer, args, { shell: false, detached: true, stdio: 'ignore' });
      child.once('error', () => resolve(false));
      child.once('spawn', () => { child.unref(); resolve(true); });
    }).catch(() => false);
    if (started) return true;
  }
  return !await openPath(file);
}

module.exports = { atPage, openDocument };
