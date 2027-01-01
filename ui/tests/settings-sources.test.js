const test = require('node:test');
const assert = require('node:assert/strict');
const { load } = require('./dom');

const settle = () => new Promise(resolve => setImmediate(resolve));
const omni = { listAgents: async () => [], agentConfiguration: async () => '', shortcutState: async () => ({}) };

test('the other sources are listed by the names people know', async () => {
  const connectors = [{ name: 'file', running: true }, { name: 'browser', available: true }, { name: 'novel' }];
  const { $ } = load('settings-extra.js', '0', { omni, setInterval() {}, API: { getSettings: async () => ({}), request: async () => null,
    getStatus: async () => ({ storage_mb: 1, total_captures: 0, today_captures: 0, connectors }) } });
  await settle();
  assert.equal($('connector-status-list').textContent, 'Files ActiveBrowser Offnovel Not installed');
});

test('a key limited to some sources says which ones', async () => {
  const replies = { '/api/agents': { agents: [{ id: 1, name: 'Helper', scopes: ['context.read'], source_types: ['browser', 'agent_note'] }] },
    '/api/projects': { projects: [] }, '/api/agents/access-log?limit=30': { events: [] }, '/api/agents/programs': { programs: [] } };
  const { module, $ } = load('agent-grants.js', 'AgentGrants', { API: { request: async (_method, path) => replies[path] } });
  await module.refresh();
  assert.match($('agent-grants').textContent, /Helper.*Search and read captures · Browser, Agent notes/);
});
