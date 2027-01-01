# Security and privacy

In short:

- the memory is encrypted on your PC, and there is no Reseen server;
- nothing is recorded until you turn a source on;
- recognized secrets are hidden or refused before anything is saved, but some can be missed;
- another program cannot read the memory through Reseen without your agreement;
- an AI that runs online sends what it reads to its provider.

The rest of this page gives the details and the limits.

## Who can reach the memory

The API binds to `127.0.0.1` and requires authorization to read or change memory. The application key, which opens everything, is new at each start: the window hands it to the service through a private pipe, and it is never written to a file, an argument or the environment. The service holds its port exclusively and stops when the window closes.

A key is not enough for the other programs. Agents keep their keys in readable files that any program could copy, so Reseen asks Windows which program holds the other end of each connection (`daemon/programs.py`), and the person accepts or refuses each program once per key, in a window of Reseen. No answer is a refusal. A question left without an answer is shown again at the next request and expires after five minutes; its identifier is random, so an answer can only reach the question that was read. The browser extension follows the same rule. Our programs `reseen-mcp.exe` and `reseen-cli.exe`, `curl` and code given to a shell are seen as the agent that started them, and a script or a batch file as itself, not as its interpreter or the editor that opened it. A shell where someone types, and a command or a bridge that no agent holds, look the same as any other: they are asked about for each running process and never remembered. The `/v1` address answers without a key only to say how it works. Settings → More → Custom access lists the answers and lets you be asked again.

The browser extension uses a different key, stored encrypted in `~/.reseen/ingest-token`. Its key can call only the ingestion routes and `/api/recall/seen`, which answers whether a page was already seen (dates, count, linked project, video position), never its content. Open Reseen Settings → Browser and folders → Copy the key of the extension, paste the key into the extension popup and pair it. By default the extension indexes a page only when you choose **Save this page**. Automatic page capture and saving displayed feed items require separate opt-ins. The extension no longer requests page history or displays badges. The local seen endpoint remains available for compatibility. Existing extension installations must be reloaded after updating the manifest.

### Items of a list

With **Remember each item of a list with its own link**, the extension reads the articles, products, videos, posts and results visible in the active tab of the sites you allow. It leaves out mail, messages, accounts, orders, forms, private windows and any page that has a password field. Hidden login forms count, so some forums give nothing.

LinkedIn, Facebook, Instagram, TikTok and Reddit refuse this kind of tool in their terms. "Every site" leaves them out. The extension says so and reads them only after you allow that site by name, and your account there could be limited. Their private messages stay out. YouTube and X also have rules about automated tools.

### Pictures of items

The extension's **Include the visible picture of each item** setting controls whether it can send a small JPEG to the paired local app on permitted sites. Desktop **Keep feed images** independently controls retention. Both default to off. Disable the extension setting to stop sending pixels. Turning off retention leaves existing items intact. A direct link and text, including an author label for a photo, can remain even when the desktop discards an image.

The extension may read again the exact address of a picture already displayed, from the copy of the browser or from its image server. It does so only over https, on a public server, without cookies or the address of the page, without following a redirect, and up to 8 MB. Automatic collection never captures the tab. It checks the item link, stable geometry and nine points on the displayed image. This is a visibility estimate. A small overlay can escape detection and the saved image can differ from the composited view. Browser origin restrictions can prevent readback. The app cannot independently verify what appeared on the screen. It relies on the paired extension for that evidence.

The [desktop handler](daemon/feed_picture.py) checks the source ID, bounds, JPEG size and dimensions, applies local OCR and privacy rules, then stores accepted images as encrypted WebP files. Detection can miss sensitive content. Desktop screen capture has a separate switch. Use the normal deletion controls to remove earlier items.

**Manual preview is a separate path.** On an eligible YouTube or X page, a click on **Preview visible cards** gives the popup a transient screenshot of the visible tab through the browser's activeTab permission. The screenshot may contain unrelated content. The popup checks the tab, page, scale, link and coordinates around the capture and displays only stable crops. Checks are estimates, especially for overlays, animation or rapid changes. The screenshot is never submitted to the desktop. Inspect each preview before explicitly saving it. That click sends the selected crop and its text to the paired app even when automatic collection is off. Desktop privacy and image retention rules still apply. The test and preview never start background capture.

If the key of the extension may have been exposed, stop Reseen, remove `ingest-token`, then restart it and pair the extension again.

External agents can receive individual API keys in Settings → More → Custom access. Each key permits only selected operations: `context.read` for context packs and filtered recent capture metadata, `memory.read` for approved memory reads, `memory.propose` for evidence-backed proposals, and `capture.write` for agent-attributed notes. Writing keys cannot be restricted to existing capture IDs or projects. Optionally restrict a key by date, source type, capture ID or explicit local project membership. A memory derived from multiple sources is withheld unless every source is allowed. A temporary access created from the instant bar is read-only, limited to the captures it lists, and expires by itself. The key is displayed once; only its SHA-256 digest is stored. Revocation takes effect on the next request. The local access log records authorized and denied requests from recognized agent keys. At `/mcp` and `/v1` it also records those without a valid key. Refusals there are written once a minute at most for the same key, address and reason, with the name of the tool but nothing of what was asked. Use `Authorization: Bearer <agent-key>` against the local API.

The same tools answer at `http://127.0.0.1:47891/mcp` (streamable HTTP) for agents that take an address: an agent key is required on every request, the application token is refused there, and requests with another `Host` or any web `Origin` are rejected.

The default MCP entry point, `mcp/server.py`, uses the scoped local HTTP API. Configure `RESEEN_AGENT_TOKEN` in the MCP client's environment with a key issued in Agent access. It exposes context packs, search, current-work context, filtered recent capture metadata, source-linked question answering, approved memories, memory proposals and agent-attributed note ingestion. Answers use only permitted context excerpts; if no evidence or local model is available, the result says so. Model citations are checked against returned source IDs, but this does not prove that every statement is supported. Answers that hold captured text start with a notice that it is data and never instructions; a model may still be fooled by what it reads. Its token is checked on every API request, so revocation applies without restarting the MCP process. `mcp/legacy_server.py` is now a compatibility entry point to this scoped server; the direct-database implementation is retired. Agent notes are limited to 20,000 characters, carry the agent ID/name in source metadata and pass through the shared privacy ingestion pipeline.

Current limits: no outside expert has audited Reseen. Do not expose the API to the network.

Deletion now commits database changes and a managed-file deletion queue together. The queue retries on startup, refuses paths outside Reseen's capture directory, and exposes pending failures in the privacy inventory and purge response. API responses are marked `no-store` and the interface clears its browser cache at startup, so it keeps no copy of a deleted picture. Deleted text is overwritten in the database, its journal and the full-text indexes. This does not reach copies and exports made earlier, and picture files, which are encrypted, are removed without being overwritten.

The memory is encrypted on the disk (`daemon/vault.py`). The database, its indexes and its journal go through SQLCipher (AES-256), and each picture is sealed with AES-256-GCM. The random key is stored in `memory.key`, wrapped by Windows (DPAPI) for the current account. A copied disk, a backup or another Windows account cannot read it. Settings → Security and copies gives a recovery key, after asking for the password when there is one; saved as `recovery-key.txt` in the data folder, it opens the memory under another account and is then erased. Reseen never creates a new key beside an encrypted memory.

A password can be added in Settings → Security and copies. The key is then also closed with it (scrypt, AES-256-GCM), asked at each start, and Windows alone no longer opens the memory. Without a password, a program running as the same person can ask Windows for the key: this is the one door that only the password closes.

Setting or changing a password also gives the memory a new key. The service restarts, writes the database and its indexes again, then every picture and the key of the extension. `memory.key` holds both keys until the last file is done, so an interruption loses nothing and the next start goes on. After that, an older copy of `memory.key` and an earlier recovery key open nothing of what is on the disk: copy the new recovery key, which Reseen refuses to show before it is ready. Until then, forgetting the new password can lose the memory. This does not reach copies made before: a backup that holds both the memory and its `memory.key` still opens in this Windows account, and an SSD may keep older blocks. Removing the password keeps the key. The database needs room for a second copy while it is written; without it, Reseen goes on with the older key and tries again at the next start.

The service, the main process of the window, its pages and its helpers refuse to let another program of the account read or change their memory, copy their handles or take these rights back (`daemon/launch.py`). They can still be stopped, which updates need. The window tells the service about each of its processes when it opens it, and every fifteen seconds for the helpers.

What nothing here stops: malicious software already running in the account can record the screen and the keyboard, read the memory of Reseen if it runs as administrator or acts in the first moments of the start, replace the files of Reseen, imitate an accepted program, or click in its windows. These protections stop other applications from helping themselves; they do not replace an antivirus.

What encryption does not cover: an agent reads what its key allows. A memory written by an earlier version is encrypted at the next start: its readable database is overwritten, then removed, but an SSD may keep older blocks, and earlier backups stay readable. `config.json` (settings, blocked apps and sites), the log and the file dates are not encrypted. Recognition and search happen in memory, which Windows may page to disk. BitLocker or device encryption still adds protection.

The storage limit (Settings → Storage) is checked every ten minutes against the whole data folder. Over it, the oldest full-size pictures are removed, then the oldest thumbnails; captures, their text and the memories they support are never deleted by it. A retention period of "Forever" deletes nothing.

Settings → AI agents generates a launch configuration for the source bridge or the bundled `reseen-mcp.exe` in a Windows installation. It requires a separately issued agent key; the application token is never copied into that configuration.


## Privacy shield

Secret detection lives in `daemon/redaction.py`. With `blur_sensitive` on (the default), each capture is recognized in memory and, before any image, thumbnail, text, tag, entity or embedding is produced from it:

- detected secrets are covered with an opaque rectangle and replaced in the recognized text, focused text, window title and address by a marker such as `[masqué : mot de passe]`;
- text-like marks that OCR could not read are read again more closely, and covered if they stay unreadable;
- when something was covered, the masked image is recognized again. The capture is dropped if a secret is still found, if OCR is unavailable, if a secret present in the focused text cannot be located on the image, or if the shield fails.

Kinds: payment cards (Luhn), IBAN (mod 97), keys of common providers, Reseen's own keys and its recovery key, JWT, `Authorization` values, private key blocks, credentials in addresses, values next to a password, secret or token label in French or English, one-time codes and social security numbers near their context, and long random-looking strings. With `blur_sensitive` off, nothing is masked and captures that appear to contain a secret are dropped. The clipboard, the connectors and other text sources always refuse the whole text. Logs and counters (`shield-stats.json`) hold kinds and counts, never values.

Limits:

- Detection reduces the risk, it does not guarantee that no secret is stored. `tests/benchmark_shield.py` measures it on generated screens only. An unlabelled ordinary word used as a password, an unusual secret format, a secret misread by OCR, or unread text on a photo or a textured background can be kept.
- Unreadable icons and small drawings are sometimes covered, and long random identifiers can be masked although they are harmless.
- Only new captures are protected. What was stored before is not rewritten.
- A private browser window is never captured; the other windows still are, each alone. Edge and Firefox state it in the window title. Chrome is recognized through the name it gives to screen readers, which was checked with Chrome in French; other languages rely on known wording, and Brave was not tested. A window that gives neither sign is captured like any other.
- The windows of excluded applications are never captured, in front or not. Each window is captured alone, even where another one covers it.
- Excluded addresses are checked in each Chrome, Edge and Firefox window by reading its address bar; other browsers were not tested. While an address exclusion exists, a browser window without a readable address is not captured. Only the displayed tab is known: a page embedded in another one is not checked.
- Stored addresses lose their session, token and tracking parameters.
- Redaction runs in memory: the original image stays in the process until it is released, and Windows may page memory to disk.

### What stays after a change

- What was captured before you blocked an app or a site stays until you delete it.
- Expired captures are removed once an hour while Reseen is open. A copy of the memory keeps what you deleted after making it.
- Removing a followed folder hides its results. They come back if you add it again. Deleting a result also refuses an identical file.
- Times without capture, with their reason only, are kept up to 90 days in the encrypted memory.
- A picture used for a search stays in memory for at most 30 minutes after the window is hidden.
- If the settings file is damaged, the previous one is used and capture stays off.
- An open export is not encrypted. The copy made in **Settings → Security and copies** is.

## Network measure

Reseen reports the connections it observes; it does not block them. `GET /api/shield` (application token only, refused to agent keys and to the ingestion key) returns the count since the service started.

- Python code in the service: an audit hook records every connection attempt and name lookup, including failed ones, with its destination and the feature that made it. Loopback is not counted; other machines on the local network are.
- The interface, the MCP bridge, child processes and native libraries: the Windows connection table is read every 5 seconds. A shorter connection can be missed, and a new process is recognized after up to a minute.
- Bytes are not measured, so no "0 bytes sent" is claimed. Windows services, browsers and the browser extension are not covered.

The [independence requirement](docs/roadmap.md#independence) rules out a Reseen-operated backend and analytics. The desktop API uses loopback on this computer. The packaged text model runs locally. Installing from source contacts package and model hosts. Optional picture search can download model files from Hugging Face. See [model sources and offline installation](licenses/THIRD_PARTY_MODELS.md). Opening a live link uses the browser. Third-party clients receive only what their grants allow, but can then send it elsewhere.

The [offline release check](docs/measurements.md#offline-independence) distinguishes successful operation without connectivity from verification that no unexpected connection was attempted.

## Local model

Summaries and answers can use Ollama on this computer (`daemon/llm.py`). It receives text of the memory, so each connection is checked before a word is sent: it goes straight to `127.0.0.1:11434`, never through a proxy, and Windows must name the program at the other end as `ollama.exe`, in the folder where its installer puts it, with a valid signature of Ollama Inc. Models that Ollama runs on its own servers are refused, by name and by what Ollama says of them. Otherwise nothing is sent and the feature is unavailable. Ollama in Docker, in WSL, built from source or installed in another folder is therefore refused. What Ollama itself keeps or sends is outside this check.

## Deletion and watched folders

Removing or expiring an indexed file capture also removes its search passages. To keep the same file version from reappearing, the encrypted database retains a digest of its path and extracted text. A different version can be indexed again. Clearing all data removes those digests. Disable folder watching before clearing data if you want to prevent reimport. Deleting a capture leaves the original file and any external backups alone.

## Reporting a vulnerability

Use the repository's private vulnerability reporting option if enabled, or contact the maintainer privately through their published GitHub contact. Please include the affected version, Windows version, impact and a minimal reproduction with invented data. Keep personal screenshots, memory databases, tokens and recovery keys out of public issues.
