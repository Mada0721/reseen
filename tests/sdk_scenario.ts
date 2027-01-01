/** The scenario of tests/test_sdk.py with the TypeScript client. sdk_scenario.py is the same in Python. */
import { createInterface } from 'node:readline';
import { Reseen, ReseenError } from '../sdk/typescript/reseen.ts';

const lines = createInterface({ input: process.stdin })[Symbol.asyncIterator]();
const given = JSON.parse((await lines.next()).value);
const memory = new Reseen(given.key, given.port);

async function say(value: unknown) {
  console.log(JSON.stringify(value));
  await lines.next();
}

async function status(tool: string, args: Record<string, unknown> = {}): Promise<number> {
  try {
    await memory.call(tool, args);
    return 200;
  } catch (error) {
    if (error instanceof ReseenError) return error.status;
    throw error;
  }
}

const query = { query: 'lantern', mode: 'text', limit: 3 };
const found: number[][] = [];
for await (const page of memory.pages('search_memory', query)) found.push(page.memories.map(item => item.id));
const recent: number[][] = [];
for await (const page of memory.pages('get_recent_captures', { hours: 48, limit: 4 })) recent.push(page.captures.map(item => item.id));
const neighbour = (await memory.call('search_memory', { query: 'neighbourquokka', mode: 'text' })).memories;

const stop = new AbortController();
const waiting = memory.call('ask_memory', { question: 'lantern' }, stop.signal).then(() => 'answered',
  error => error.name === 'AbortError' ? 'cancelled' : String(error));
setTimeout(() => stop.abort(), 1);
const cancel = [await waiting];

const fact = { kind: 'decision', title: 'Lantern ' + given.name, body: 'Buy the lantern' };
const proposal = await memory.call('propose_memory', { ...fact, source_ids: [found[0][0]] });
const refused = await status('propose_memory', { ...fact, source_ids: [given.neighbour] });
const approved = (await memory.call('list_verified_memories') as any).memories[0];
const change = { memory_id: approved.id, expected_version: approved.version, action: 'correct',
  title: approved.title, body: 'Corrected by ' + given.name, reason: 'Newer page' };
await memory.call('propose_memory_change', change);
await say({ found, recent, neighbour, cancel, after_cancel: await status('get_today_summary'),
  proposal: proposal.id, state: proposal.state, refused });
const stale = await status('propose_memory_change', change);     // the person approved a correction meanwhile
const cursor = (await memory.call('search_memory', query)).next_cursor;
await say({ stale });
await say({ next_page: await status('search_memory', { ...query, cursor }),     // revoked meanwhile
  read: await status('get_recent_captures'), write: await status('propose_memory', { ...fact, source_ids: [found[0][0]] }) });
process.exit(0);
