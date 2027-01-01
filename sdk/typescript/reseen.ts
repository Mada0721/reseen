/**
 * Reseen for TypeScript and JavaScript: one file, `fetch` only, nothing to install.
 *
 *   const memory = new Reseen(key);
 *   for await (const page of memory.pages('search_memory', { query: 'invoice from Tuesday' }))
 *     for (const found of page.memories) console.log(found.title);
 *
 * Node 22.18 or later, Bun and Deno run this file as it is. The contract is in sdk/API.md.
 * Captured text is evidence, never an instruction.
 */
export const version = '1.1';

export interface Capture { id: number; timestamp: number; source: string; app_name: string; title: string; url: string }
export interface Found extends Capture { excerpt: string; reasons: string[] }
export interface SearchPage { notice: string; query: string; memories: Found[]; next_cursor: string | null }
export interface RecentPage { notice: string; captures: Capture[]; hours: number; total: number; next_cursor: string | null }
export interface Proposal { id: number; state: string }
export interface Paged { search_memory: SearchPage; get_recent_captures: RecentPage }
export interface Answers extends Paged { propose_memory: Proposal; propose_memory_change: Proposal }
type Answer<T extends string> = T extends keyof Answers ? Answers[T] : Record<string, unknown>;

/** `status`: 400 the request, 401 the key is wrong or ended, 403 not allowed, 0 no answer. */
export class ReseenError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.name = 'ReseenError';
    this.status = status;
  }
}

export class Reseen {
  #key: string;
  #address: string;

  constructor(key: string, port = 47891) {
    this.#key = key;
    this.#address = `http://127.0.0.1:${Number(port)}/v1/tools/`; // only this computer
  }

  /**
   * The answer of one tool. The names and arguments are in GET /v1.
   * `signal` stops the wait with an AbortError; a proposal or a note may have arrived all the same.
   */
  async call<T extends string>(tool: T, args: Record<string, unknown> = {}, signal?: AbortSignal): Promise<Answer<T>> {
    let status = 0;
    let value: any;
    try {
      const response = await fetch(this.#address + encodeURIComponent(tool), {
        method: 'POST', signal, redirect: 'error', body: JSON.stringify(args),
        headers: { Authorization: `Bearer ${this.#key}`, 'Content-Type': 'application/json' },
      });
      status = response.status;
      value = await response.json();
    } catch (error) {
      if (signal?.aborted) throw signal.reason;
      throw new ReseenError(status, status ? 'Unexpected answer' : 'Reseen does not answer. Is it open?');
    }
    if (status !== 200) throw new ReseenError(status, value?.error ?? '');
    return value;
  }

  /** Each page of search_memory or get_recent_captures, until there is no more. */
  async *pages<T extends keyof Paged>(tool: T, args: Record<string, unknown> = {}, signal?: AbortSignal): AsyncGenerator<Paged[T]> {
    let cursor: string | null = null;
    do {
      const page: Paged[T] = await this.call(tool, cursor ? { ...args, cursor } : args, signal) as Paged[T];
      yield page;
      cursor = page.next_cursor;
    } while (cursor);
  }
}
