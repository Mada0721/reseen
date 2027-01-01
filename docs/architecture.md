# Architecture

Everything runs on one computer. Four parts talk to each other through an address that only this computer can reach, `127.0.0.1:47891`.

| Part | Folder | What it does | Built with |
| --- | --- | --- | --- |
| Service | `daemon/`, `api/` | Captures, reads, protects, stores and searches | Python, FastAPI |
| Application | `ui/` | Search, Timeline, Settings and the icon near the clock. Starts and stops the service | Electron, plain JavaScript |
| Browser extension | `browser-extension/` | Sends the pages and items of the sites you allow | Chrome and Edge, Manifest V3 |
| Agent access | `mcp/`, `sdk/` | Lets the AI agents you accept search the memory | MCP, HTTP, command line |

## From the screen to the memory

1. **See.** `capture.py` and `scroll.py` look at each window alone and follow what you scroll. Blocked apps and sites are left out first.
2. **Read.** The text comes from the window itself when it can be read, otherwise from the recognition built into Windows. Tesseract is an optional fallback.
3. **Protect.** `redaction.py` and `privacy.py` hide or refuse the secrets they recognize, before anything is saved.
4. **Keep.** `db.py` writes to SQLite, encrypted by SQLCipher. `vault.py` holds the key and encrypts each picture.
5. **Prepare.** While the computer rests, `vector_upkeep.py` and `visual_search.py` prepare the search by meaning and by picture.

Files and browser pages enter at step 3.

## Search

`recall.py` understands the sentence: words, date, app, “just after”. `find.py` combines exact words, close spellings and meaning. `visual_search.py` compares pictures. The models run on the processor with ONNX Runtime, and nothing is sent out.

Each vector is stored with the model that made it. A new model is prepared in the background while searching by words keeps working.

## Agents

Every request carries a key with limits: what it may read, from which sources and until when. `programs.py` asks Windows which program is calling, and the person accepts that program once. Limits apply before ranking, so a hidden item does not appear in the results. [Use it from an agent](ai-agents.md), [HTTP contract](../sdk/API.md), [open file format](../sdk/FORMAT.md).

## Rules for changes

- The database has a version. Never change a released migration in `db.py`: add the next one.
- Each result must lead to its source. Say when the source is gone, and never guess a link.
- What is forbidden is checked before collection, before storage and before an answer.
- Interface text is written in English and translated in French. Tests refuse missing translations.
- Some technical names still use the first name of the project, `reseen`. Existing memories and agents depend on them.
