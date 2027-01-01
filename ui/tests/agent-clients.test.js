const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const agents = require('../agent-clients');

const RUN = { command: 'C:\\Program Files\\Reseen\\é\\reseen-mcp.exe', args: ['a b'], cli: ['C:\\O M\\reseen-cli.exe'], url: 'http://127.0.0.1:47891/mcp' };
const TOKEN = 'oma_good-Key_1';

function computer(t) {
  const home = fs.mkdtempSync(path.join(os.tmpdir(), 'reseen-agents-'));
  t.after(() => fs.rmSync(home, { recursive: true, force: true }));
  const p = agents.places({ APPDATA: path.join(home, 'Roaming'), LOCALAPPDATA: path.join(home, 'Local') }, home);
  const file = (...parts) => path.join(home, ...parts);
  const write = (text, ...parts) => { fs.mkdirSync(path.dirname(file(...parts)), { recursive: true }); fs.writeFileSync(file(...parts), text); };
  return { p, file, write, read: (...parts) => fs.readFileSync(file(...parts), 'utf8') };
}

test('every agent has a configuration with the program, its arguments and the key', () => {
  for (const { id } of agents.list()) {
    const text = agents.configuration(id, RUN, TOKEN);
    for (const part of id === 'address' ? [RUN.url, `Bearer ${TOKEN}`] : id === 'any' ? ['http://127.0.0.1:47891/v1/tools/search_memory', `Bearer ${TOKEN}`, `"${RUN.cli[0]}" search`] : ['reseen-mcp.exe', 'a b', TOKEN]) assert.ok(text.includes(part), `${id}: ${part}`);
    assert.ok(agents.configuration(id, RUN).includes('PASTE_AGENT_KEY_HERE'), id);
  }
  assert.equal(JSON.parse(agents.configuration('vscode', RUN, TOKEN)).servers.reseen.type, 'stdio');
  assert.equal(JSON.parse(agents.configuration('other', RUN, TOKEN)).mcpServers.reseen.command, RUN.command);
  assert.equal(agents.configuration('nobody', RUN, TOKEN), null);
  assert.equal(agents.configuration('other', RUN, 'oma_"; rm'), null);
});

test('connecting keeps everything else, keeps a copy, and replaces an older key', async t => {
  const pc = computer(t);
  const before = '{\n    "theme": "dark",\n    "mcpServers": {"mine": {"command": "x"}}\n}';
  pc.write(before, '.cursor', 'mcp.json');
  assert.equal(agents.list(pc.p).find(a => a.id === 'cursor').installed, true);
  assert.equal(agents.list(pc.p).find(a => a.id === 'windsurf').installed, false);
  assert.equal((await agents.connect('cursor', RUN, 'oma_old', pc.p)).ok, true);
  assert.equal(pc.read('.cursor', 'mcp.json.reseen-backup'), before);
  assert.equal((await agents.connect('cursor', RUN, TOKEN, pc.p)).ok, true);
  const after = JSON.parse(pc.read('.cursor', 'mcp.json'));
  assert.equal(after.theme, 'dark');
  assert.deepEqual(after.mcpServers.mine, { command: 'x' });
  assert.equal(after.mcpServers.reseen.env.RESEEN_AGENT_TOKEN, TOKEN);
});

test('the TOML of ChatGPT and Codex keeps its other tables and comments', async t => {
  const pc = computer(t);
  const mine = 'model = "x" # mine\n\n[mcp_servers.other]\ncommand = "y"\n';
  pc.write(`${mine}\n[mcp_servers.reseen]\ncommand = "old"\n[mcp_servers.reseen.env]\nRESEEN_AGENT_TOKEN = "oma_old"\n\n[profiles.z]\nq = 1\n`, '.codex', 'config.toml');
  assert.equal((await agents.connect('chatgpt', RUN, TOKEN, pc.p)).ok, true);
  const text = pc.read('.codex', 'config.toml');
  assert.ok(text.startsWith(mine) && text.includes('[profiles.z]\nq = 1'));
  assert.equal(text.split('[mcp_servers.reseen]').length, 2);
  assert.ok(!text.includes('oma_old') && text.includes(TOKEN));
});

test('a file that cannot be changed safely is left as it was', async t => {
  const pc = computer(t);
  const files = { zed: ['Roaming', 'Zed', 'settings.json'], vscode: ['Roaming', 'Code', 'User', 'mcp.json'], chatgpt: ['.codex', 'config.toml'] };
  const texts = { zed: '// my notes\n{"a": 1}', vscode: '{"servers": []}', chatgpt: 'mcp_servers = { a = { command = "b" } }' };
  for (const [id, parts] of Object.entries(files)) {
    pc.write(texts[id], ...parts);
    const result = await agents.connect(id, RUN, TOKEN, pc.p);
    assert.equal(result.ok, false, id);
    assert.equal(result.file, pc.file(...parts));
    assert.equal(pc.read(...parts), texts[id]);
  }
  assert.deepEqual(await agents.connect('cursor', RUN, TOKEN, pc.p), { ok: false });
  assert.deepEqual(await agents.connect('goose', RUN, TOKEN, pc.p), { ok: false });
});

test('the Claude app of the Microsoft Store reads its own folder', async t => {
  const pc = computer(t);
  const store = ['Local', 'Packages', 'Claude_abc', 'LocalCache', 'Roaming', 'Claude'];
  pc.write('', ...store, 'x');
  assert.equal((await agents.connect('claude', RUN, TOKEN, pc.p)).file, pc.file(...store, 'claude_desktop_config.json'));
});
