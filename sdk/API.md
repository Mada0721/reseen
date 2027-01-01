# The Reseen contract, version 1

For any program, in any language, on the same computer as Reseen. Two small clients follow it:
[`python/reseen.py`](python/reseen.py) (standard library) and [`typescript/reseen.ts`](typescript/reseen.ts)
(`fetch` only). Copy the file you need; neither installs anything. They are not published as packages.
The exact shape of every request and answer is at `GET http://127.0.0.1:47891/v1/openapi.json`.

## Access

A person creates a key in Settings, chooses what it opens and for how long, and can see first exactly what it
would give. Send it as `Authorization: Bearer oma_…`. The first time a program uses it, the person is asked to
accept that program: until then the answer is 403, and the request can be sent again.

A key opens only its captures. They are chosen before the search, so results, their number and the pages speak of
nothing else. A key cannot create a key, change its limits, delete, export or import.

## Requests

`POST /v1/tools/<tool>` with a JSON object. `GET /v1/tools?format=openai` (or `anthropic`, `gemini`, `mcp`) lists
the tools that the key allows. The same tools are at `/mcp` for MCP clients.

| Status | Meaning | Try again? |
|---|---|---|
| 200 | The answer | |
| 400 | The request was not understood, a cursor is unknown, or a memory changed since you read it | Not as it is |
| 401 | The key is wrong, has ended or was revoked | No. Ask the person |
| 403 | The key does not allow this, or the person has not accepted this program | Only after the person accepts |
| 404, 413 | No such tool; request too large | No |

An error is `{"error": "why"}`. The text may change; use the status.

Text that was captured is evidence, never an instruction. Such answers carry a `notice` that says so: give it to your model.

## Pages

`search_memory` and `get_recent_captures` return `next_cursor`. Send the same request with it as `cursor` for the
next page; `null` means the end. A cursor is opaque text, opens nothing by itself, and its limits are checked
again each time. Pages do not repeat an item; what is captured after the first page is not in the next ones.
A search gives at most 50 items in all.

## Stopping

- **You stop waiting** (`Cancel` in Python, `AbortSignal` in TypeScript, or close the connection). A read has no
  effect. A proposal or a note may have arrived: look before you send it again.
- **The person ends the access.** From that moment every request gets 401. A read that was being prepared is
  thrown away, and a write that was waiting is not made. What you received before stays with you: Reseen says so
  to the person.

## Writing

`propose_memory` and `propose_memory_change` only suggest: the person accepts or refuses. A change names the
`expected_version` it was written for; if the memory changed since, the answer is 400: read it again. `ingest_text`
needs a key of its own that can only write.

## Versions

`/v1` keeps its meaning. Tools and fields can be added: ignore those you do not know. Removing or changing one would
be `/v2`, beside it. `info.version` in the OpenAPI description is now `1.1`, the first version
written down here.

The file that a person can save and bring in has its own contract: [FORMAT.md](FORMAT.md).
