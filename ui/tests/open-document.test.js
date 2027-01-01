// The command given to each PDF program: a list of arguments, never a line for a shell.
const test = require('node:test');
const assert = require('node:assert/strict');
const { EventEmitter } = require('node:events');
const { atPage, openDocument } = require('../open-document');

const FILE = 'C:\\My papers\\100% & "x"#1.pdf'.replaceAll('"', "'");

test('each known program receives the page in its own way', () => {
  const at = (viewer, page = 7, file = FILE) => atPage(file, page, viewer);
  const address = ["file:///C:/My%20papers/100%25%20&%20'x'%231.pdf#page=7"];
  for (const name of ['msedge', 'chrome', 'brave', 'firefox']) assert.deepEqual(at(`C:\\a\\${name}.exe`), address);
  assert.deepEqual(at('C:\\a\\Acrobat.exe'), ['/A', 'page=7', FILE]);
  assert.deepEqual(at('C:\\a\\SumatraPDF.exe'), ['-page', '7', FILE]);
  for (const viewer of ['C:\\a\\cmd.exe', 'msedge.exe', '', null, 'C:\\a\\constructor']) assert.equal(at(viewer), null);
  for (const page of [0, -1, 1.5, '7', '7 /p', undefined, 1e9]) assert.equal(at('C:\\a\\Acrobat.exe', page === undefined ? null : page), null);
  assert.equal(at('C:\\a\\msedge.exe', 7, 'C:\\a.txt'), null);
});

test('a program that does not start leaves the file to Windows, and a refusal is said', async () => {
  const opened = [];
  const fails = () => { const child = new EventEmitter(); setImmediate(() => child.emit('error', new Error())); return child; };
  assert.equal(await openDocument(FILE, 2, 'C:\\a\\msedge.exe', async file => { opened.push(file); return ''; }, fails), true);
  assert.deepEqual(opened, [FILE]);
  assert.equal(await openDocument(FILE, null, '', async () => 'no program'), false);
});
