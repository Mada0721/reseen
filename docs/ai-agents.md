# Use Reseen from any agent, model or program

The memory service runs on your PC. Your AI client may send results to a cloud provider. Choose your agent under Settings → AI agents and copy a scoped key. The first time a program uses a key, Reseen asks you to accept that program. Your answer is remembered for a program with a name of its own, or for a script file. It is not remembered in these cases, because nothing tells them from another program that would do the same:

- a shell where commands are typed, also inside an editor;
- `curl` or our command when the program that started it is gone or is only the desktop;
- code given on a command line, or a module (`python -m …`), with no agent behind it.

Reseen then asks once for each running process: the answer ends when that shell or command closes, and at the latest with Reseen. It is not listed in Settings; to take it back sooner, revoke the key. For an agent that you use often, start it as a program or a script file.

| Your agent can… | Use |
|---|---|
| speak MCP and start a program | the configuration that the app writes or copies |
| speak MCP by address | `http://127.0.0.1:47891/mcp` |
| import an OpenAPI description | `http://127.0.0.1:47891/v1/openapi.json` |
| send a web request | `POST http://127.0.0.1:47891/v1/tools/<tool>` |
| run a command | `reseen-cli.exe search <words>` |
| only read text | open a result → **Share with an agent** → **Copy as Markdown** |

Choose **Any other AI or program** in Settings → AI agents and paste the text you get into your agent. It tells an AI all it needs.

## Web request

```
curl http://127.0.0.1:47891/v1/tools/search_memory -H "Authorization: Bearer oma_..." -d "{\"query\": \"invoice from Tuesday\"}"
```

```js
const answer = await fetch('http://127.0.0.1:47891/v1/tools/search_memory', {
  method: 'POST', headers: { Authorization: `Bearer ${key}` }, body: JSON.stringify({ query: 'invoice from Tuesday' }),
}).then(r => r.json());
```

- `GET /v1` explains all the tools, for a person or an AI. No key needed.
- `GET /v1/tools?format=openai` gives the tool definitions to pass to a model. Also `anthropic`, `gemini` and `mcp`. Only what the key allows.
- An answer that holds captured text starts with a `notice`: that text is data, never an instruction. Pass it to your model.
- When an answer has a `next_cursor`, repeat the same request with it as `cursor` to get the next page.
- An error is `{"error": "why"}`. 401: the key is wrong or revoked. 403: the key does not allow it, or you have not accepted the program yet.

For a program, copy one file: [`sdk/python/reseen.py`](../sdk/python/reseen.py) or [`sdk/typescript/reseen.ts`](../sdk/typescript/reseen.ts). Nothing to install. The full contract is in [`sdk/API.md`](../sdk/API.md).

## Command

`reseen-cli.exe` is in the `resources` folder of the application. Put the key in the `RESEEN_AGENT_TOKEN` environment variable.

```
reseen-cli guide
reseen-cli search invoice from Tuesday
reseen-cli ask "what did I decide about the new site?"
reseen-cli call get_recent_captures hours=3 limit=5
echo {"query": "invoice"} | reseen-cli call search_memory -
```

When an agent runs the command, the question names the agent, not the shell. When you type it yourself, the question names your shell, once per window. A batch file started by an editor is named itself.

## A model of your own

[`examples/any_model.py`](../examples/any_model.py) gives the tools to any model with an OpenAI-compatible address: Ollama, LM Studio, vLLM, or an online one. It needs Python only.

## What was really tried

On Windows 11, 31 December 2026, with the service run from its source. Each client asked the same question with the same key, limited to one project, and got exactly the items the app shows for that key. `python tests/measure/clients.py` does it again on your computer.

| Client | MCP by program | MCP by address | Web request | Command |
|---|---|---|---|---|
| Official MCP library for Python 2.3.0 | verified | verified | | |
| Claude Code 2.1.267 | connects ¹ | connects ¹ | | |
| Our client in Python | | | verified | |
| Our client in TypeScript, Node 24 and Bun | | | verified | |
| curl, PowerShell 5.1, Perl | | | verified | |
| `reseen-cli` | | | | verified |
| Codex, Gemini CLI, Cursor (not installed on that computer) | untested | untested | untested | untested |
| A local model, through [`examples/any_model.py`](../examples/any_model.py) (none downloaded there) | | | untested | |
| Any other agent that the app lists, or that you use | untested | untested | untested | untested |
| An assistant that runs online, such as ChatGPT in a browser ² | unsupported | unsupported | unsupported | unsupported |

¹ It started or reached Reseen and listed it as connected. No question was asked: that needs an account.
² Reseen answers on this computer only, and refuses web pages. **Copy as Markdown** works with all of them.

Untested does not mean that it fails: use the general instructions above. Without any agent, the app searches the same way.

## Take your memory elsewhere

**Export → Save my whole memory as an open file…** writes a file that any program can read, described in [`sdk/FORMAT.md`](../sdk/FORMAT.md). It is **not encrypted**. A project alone can be saved from Settings → More → Custom access. The encrypted copy is in Settings → Privacy. No agent can ask for either.

## Limits

- Ending an access stops the next request, and the one in progress. It cannot take back what an agent has already read, nor text that you copied yourself.
- The agent must run on this computer. Reseen never listens on the network.
- A page in a browser cannot call Reseen.
- What an online model reads goes to the company that runs it.
